import gc
import time

import co_config as settings
import co_device as device
import co_mqtt as mqtt
import co_wifi as wifi


ADC_LOG_INTERVAL_MS = 1_000
recovery_fail_count = 0


def run_loop():
    global recovery_fail_count

    print("====================================")
    print("🚀 BOOT START")
    print("🧾 reset cause =", device.reset_cause_name())
    print("🧠 free mem before gc =", gc.mem_free())
    gc.collect()
    print("🧠 free mem after  gc =", gc.mem_free())
    print("====================================")

    device.set_led(False)
    device.blink_n(2)
    device.pre_boot_stabilize()

    wifi.startup_wifi_or_portal()

    while not mqtt.mqtt_connect():
        time.sleep(5)

    device.start_watchdog()

    print("📍 MQ7 센서 모니터링 시작")
    print("⏳ 예열 시작: %d초" % (settings.WARMUP_MS // 1000))

    boot_ms = time.ticks_ms()
    t_ping = time.ticks_ms()
    t_led = time.ticks_ms()
    t_last_report = time.ticks_ms()
    t_last_warmup_log = time.ticks_ms()
    t_last_adc_log = time.ticks_add(boot_ms, -ADC_LOG_INTERVAL_MS)
    t_last_status = time.ticks_ms()
    t_last_gc = time.ticks_ms()

    led_state = False
    current_fire_state = None
    last_sent_state = None
    state_changed_ms = boot_ms
    last_state_attempt_ms = None

    fault_active = False
    fault_bad_count = 0
    fault_good_count = 0

    while True:
        device.feed_wdt()
        now = time.ticks_ms()
        t_last_gc = device.maybe_gc(t_last_gc)
        mqtt.check_publish_silence(now)

        if time.ticks_diff(now, t_ping) >= settings.PING_INTERVAL_MS:
            ok_wifi = wifi.wifi_ensure()
            ok_mqtt = mqtt.mqtt_ping() if ok_wifi else False

            if (not ok_wifi) or (not ok_mqtt):
                if not mqtt.mqtt_reconnect_with_backoff():
                    recovery_fail_count += 1
                    print("⚠️ 복구 실패 누적:", recovery_fail_count)
                    if recovery_fail_count >= settings.MAX_RECOVERY_FAILS:
                        mqtt.hard_recover("mq7 wifi/mqtt stuck")
                else:
                    recovery_fail_count = 0
            else:
                recovery_fail_count = 0

            t_ping = now

        if time.ticks_diff(now, boot_ms) < settings.WARMUP_MS:
            if time.ticks_diff(now, t_led) >= settings.WARMUP_LED_MS:
                led_state = not led_state
                device.set_led(led_state)
                t_led = now

            if time.ticks_diff(now, t_last_warmup_log) >= settings.WARMUP_LOG_MS:
                remain = max(0, (settings.WARMUP_MS - time.ticks_diff(now, boot_ms)) // 1000)
                print("⏳ 예열 중... 남은 시간:", remain, "초")
                t_last_warmup_log = now

            if time.ticks_diff(now, t_last_status) >= settings.WARMUP_STATUS_MS:
                mqtt.publish_device_status(state="warming_up", value=None, reason="heartbeat")
                t_last_status = now

            time.sleep_ms(50)
            continue

        if time.ticks_diff(now, t_led) >= settings.LED_BLINK_MS:
            led_state = not led_state
            device.set_led(led_state)
            t_led = now

        raw_value, median_value, mq7_value = device.read_filtered_adc()
        now = time.ticks_ms()

        invalid_reading = (
            not settings.FAULT_MIN_VALID < median_value < settings.FAULT_MAX_VALID
            or not settings.FAULT_MIN_VALID < mq7_value < settings.FAULT_MAX_VALID
        )
        if invalid_reading:
            fault_bad_count += 1
            fault_good_count = 0
        else:
            fault_good_count += 1
            fault_bad_count = 0

        fault_started = not fault_active and fault_bad_count >= settings.FAULT_CONSEC_BAD
        if fault_started:
            fault_active = True
            print("⚠️ 센서 이상 감지:", mq7_value, raw_value, median_value)

        if fault_active and fault_good_count >= settings.FAULT_CONSEC_GOOD:
            fault_active = False
            t_last_status = time.ticks_add(now, -settings.STATUS_HEARTBEAT_MS)
            print("✅ 센서 이상 해제")

        if time.ticks_diff(now, t_last_adc_log) >= ADC_LOG_INTERVAL_MS:
            quality = "valid"
            if fault_active:
                quality = "fault"
            elif invalid_reading:
                quality = "suspect"
            print(
                "📈 CO ADC raw=%d median=%d filtered=%d quality=%s"
                % (raw_value, median_value, mq7_value, quality)
            )
            t_last_adc_log = now

        if fault_active and (
            fault_started or time.ticks_diff(now, t_last_status) >= settings.STATUS_HEARTBEAT_MS
        ):
            reason = "state_change" if fault_started else "heartbeat"
            mqtt.publish_device_status(state="fault", value=mq7_value, reason=reason)
            t_last_status = time.ticks_ms()

        # 이상 확정 횟수와 별개로 의심 샘플은 정상·위험 판정에 사용하지 않는다.
        if invalid_reading or fault_active:
            time.sleep_ms(100)
            continue

        previous_fire_state = current_fire_state
        if current_fire_state is None:
            current_fire_state = (mq7_value >= settings.THRESHOLD_HIGH)
        else:
            if current_fire_state:
                if mq7_value <= settings.THRESHOLD_LOW:
                    current_fire_state = False
            else:
                if mq7_value >= settings.THRESHOLD_HIGH:
                    current_fire_state = True

        if current_fire_state != previous_fire_state:
            state_changed_ms = now
            last_state_attempt_ms = None

        if current_fire_state != last_sent_state:
            retry_due = (
                last_state_attempt_ms is None
                or time.ticks_diff(now, last_state_attempt_ms) >= settings.STATE_RETRY_INTERVAL_MS
            )
            if retry_due:
                last_state_attempt_ms = now
                reason = "state_change"
                deadline_ms = None
                if current_fire_state:
                    alarm_deadline = time.ticks_add(state_changed_ms, settings.ALARM_EVENT_MAX_AGE_MS)
                    if time.ticks_diff(now, alarm_deadline) < 0:
                        deadline_ms = alarm_deadline
                    else:
                        # 위험이 지속 중임을 보고하되, 지난 감지를 새 전환으로 보내지 않는다.
                        reason = "heartbeat"

                if mqtt.send_status(
                    mq7_value, current_fire_state, reason, raw_value, median_value, deadline_ms
                ):
                    last_sent_state = current_fire_state
                    t_last_report = time.ticks_ms()
                    device.short_gap()
                    if mqtt.publish_device_status(
                        state="alarm" if current_fire_state else "normal",
                        value=mq7_value,
                        reason=reason,
                    ):
                        t_last_status = time.ticks_ms()

        elif time.ticks_diff(now, t_last_report) >= settings.HEARTBEAT_MS:
            mqtt.send_status(mq7_value, current_fire_state, "heartbeat", raw_value, median_value)
            t_last_report = now

        if time.ticks_diff(now, t_last_status) >= settings.STATUS_HEARTBEAT_MS:
            device.short_gap()
            mqtt.publish_device_status(
                state="alarm" if current_fire_state else "normal",
                value=mq7_value,
                reason="heartbeat"
            )
            t_last_status = now

        time.sleep_ms(100)
