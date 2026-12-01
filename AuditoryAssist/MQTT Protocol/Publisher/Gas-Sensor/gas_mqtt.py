import gc
import machine
import time
import ujson
from simple import MQTTClient

import gas_config as settings
import gas_device as device
import gas_wifi as wifi


client = None
publish_success_count = 0
publish_fail_streak = 0
last_publish_ok_ms = time.ticks_ms()


def record_publish_success():
    global publish_success_count, publish_fail_streak, last_publish_ok_ms
    publish_success_count += 1
    publish_fail_streak = 0
    last_publish_ok_ms = time.ticks_ms()


def record_publish_failure():
    global publish_fail_streak
    publish_fail_streak += 1
    print("⚠️ publish 실패 누적:", publish_fail_streak)
    if publish_fail_streak >= settings.MAX_PUBLISH_FAIL_STREAK:
        hard_recover("repeated publish failures")


def check_publish_silence(now_ms):
    if time.ticks_diff(now_ms, last_publish_ok_ms) >= settings.MAX_PUBLISH_SILENCE_MS:
        hard_recover("publish silence timeout")


def close_mqtt_client():
    global client
    try:
        if client is not None:
            try:
                if hasattr(client, "sock") and client.sock is not None:
                    try:
                        client.sock.close()
                    except Exception:
                        pass
                    client.sock = None
            except Exception:
                pass

            try:
                client.disconnect()
            except Exception:
                pass
    except Exception:
        pass

    client = None
    gc.collect()


def _mqtt_connect_once():
    global client, publish_success_count

    close_mqtt_client()
    gc.collect()

    client = MQTTClient(settings.MQTT_CLIENT_ID, wifi.MQTT_BROKER, keepalive=settings.KEEPALIVE_SEC)
    client.connect(timeout=settings.SOCKET_TIMEOUT_SEC)

    publish_success_count = 0
    print("✅ MQTT 연결 완료 (broker =", wifi.MQTT_BROKER, ")")
    device.blink_n(5)

    publish_device_status(state="online", value=None, reason="mqtt_connected")
    return True


def mqtt_connect():
    if not wifi.ensure_mqtt_broker():
        print("❌ MQTT 연결 실패: Broker IP 없음")
        close_mqtt_client()
        return False

    old_broker = wifi.MQTT_BROKER

    try:
        return _mqtt_connect_once()

    except Exception as e:
        print("❌ MQTT 연결 실패:", e)
        close_mqtt_client()

        # 저장된 broker가 오래된 값일 수 있으므로 config broker를 무시하고 discovery로 한 번 더 보정한다.
        if wifi.rediscover_mqtt_broker() and wifi.MQTT_BROKER != old_broker:
            print("🔎 새 MQTT Broker 발견 → 재시도:", wifi.MQTT_BROKER)
            try:
                return _mqtt_connect_once()
            except Exception as e2:
                print("❌ 새 Broker MQTT 연결 실패:", e2)
                close_mqtt_client()

        # 다음 재시도에서 config/discovery를 다시 수행하도록 비운다.
        wifi.MQTT_BROKER = ""
        return False


def mqtt_ping():
    if client is None:
        return False
    try:
        client.ping()
        return True
    except Exception as e:
        print("⚠️ ping 실패:", e)
        return False


def mqtt_reconnect_with_backoff(deadline_ms=None):
    backoff = 0.5

    for attempt in range(settings.MQTT_RECONNECT_MAX):
        if deadline_ms is not None and time.ticks_diff(time.ticks_ms(), deadline_ms) >= 0:
            return False
        device.feed_wdt()
        print("🔁 MQTT 재연결 시도", attempt + 1, "(free mem =", gc.mem_free(), ")")

        close_mqtt_client()
        gc.collect()
        wifi.reset_wifi_interface()

        if not wifi.wifi_ensure():
            time.sleep(backoff)
            backoff = min(backoff * 2, 5)
            continue

        if mqtt_connect():
            print("✅ MQTT 재연결 성공")
            return True

        time.sleep(backoff)
        backoff = min(backoff * 2, 5)

    print("🚫 MQTT 재연결 포기")
    return False


def maybe_rotate_mqtt():
    global publish_success_count
    if publish_success_count >= settings.FORCE_ROTATE_AFTER_PUBLISHES:
        print("♻️ 정기 MQTT 회전 실행 (publish count =", publish_success_count, ")")
        if mqtt_reconnect_with_backoff():
            publish_success_count = 0


def hard_recover(reason="unknown"):
    print("♻️ 하드 복구 실행:", reason)
    device.blink_n(4, 120, 120)
    close_mqtt_client()
    wifi.reset_wifi_interface()
    time.sleep(2)
    machine.reset()


def publish_json(topic, obj, deadline_ms=None):
    msg = ujson.dumps(obj)
    if isinstance(msg, str):
        msg = msg.encode()

    backoff = 0.5

    for attempt in range(4):
        if deadline_ms is not None and time.ticks_diff(time.ticks_ms(), deadline_ms) >= 0:
            return False
        device.feed_wdt()

        if not wifi.wifi_ensure():
            time.sleep(backoff)
            backoff = min(backoff * 2, 5)
            continue

        if client is None and not mqtt_reconnect_with_backoff(deadline_ms):
            time.sleep(backoff)
            backoff = min(backoff * 2, 5)
            continue

        try:
            gc.collect()
            if settings.DEBUG_PUBLISH:
                print("➡️ publish start:", topic, "try=", attempt + 1, "len=", len(msg), "free=", gc.mem_free())

            # Wi-Fi 또는 MQTT 복구에 시간이 걸릴 수 있으므로 발행 직전에 다시 확인한다.
            if deadline_ms is not None and time.ticks_diff(time.ticks_ms(), deadline_ms) >= 0:
                return False
            client.publish(topic, msg)

            if settings.DEBUG_PUBLISH:
                print("✅ publish done :", topic)

            record_publish_success()
            maybe_rotate_mqtt()
            return True

        except Exception as e:
            print("❗ publish 실패[%d]:" % (attempt + 1), e)
            close_mqtt_client()
            gc.collect()
            time.sleep(backoff)
            backoff = min(backoff * 2, 5)

    record_publish_failure()
    return False


def publish_device_status(state="normal", value=None, reason="heartbeat"):
    payload = {
        "id": settings.MQTT_CLIENT_ID,
        "type": "publisher",
        "device_type": "gas_sensor",
        "online": True,
        "wifi": (wifi.wlan is not None and wifi.wlan.isconnected()),
        "mqtt": (client is not None),
        "ip": wifi.get_ip(),
        "state": state,
        "value": value,
        "reason": reason,
        "ts": device.now_str(),
        "publisher_uptime_ms": int(device.uptime_ms()),
        "publisher_reset_cause": device.reset_cause_name(),
    }
    return publish_json(settings.STATUS_TOPIC, payload)


def send_status(
    value,
    is_fire,
    reason="heartbeat",
    raw_value=None,
    median_value=None,
    deadline_ms=None,
):
    payload = {
        "sensor_id": settings.MQTT_CLIENT_ID,
        "event": "gas_detected",
        "status": "화재 감지!" if is_fire else "정상",
        "value": int(value),
        "raw_value": int(raw_value) if raw_value is not None else None,
        "median_value": int(median_value) if median_value is not None else None,
        "reason": reason,
        "timestamp": device.now_str(),
        "publisher_uptime_ms": int(device.uptime_ms()),
        "publisher_reset_cause": device.reset_cause_name(),
        "priority_class": settings.PRIORITY_EMERGENCY if is_fire else settings.PRIORITY_ROUTINE,
    }

    print(
        "📤 상태 전송:",
        "🔥 화재 감지!" if is_fire else "✅ 정상",
        "(filtered=%d, raw=%s, median=%s, reason=%s)" %
        (int(value), str(raw_value), str(median_value), reason)
    )

    device.blink_once(40, 40)
    ok = publish_json(settings.MQTT_TOPIC, payload, deadline_ms)
    if not ok:
        print("❌ 상태 publish 최종 실패")
    return ok
