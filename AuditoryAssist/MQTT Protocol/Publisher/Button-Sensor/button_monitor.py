import gc
import machine
import time

import button_config as config
from button_device import ButtonInput, ButtonLed, now_string, press_timestamp, reset_cause
from button_mqtt import Mqtt
from button_wifi import Wifi


def publish_status(mqtt, cause, uptime_ms, state, value, reason):
    return mqtt.publish(config.STATUS_TOPIC, {
        "id": config.MQTT_CLIENT_ID,
        "type": "publisher",
        "device_type": "button_sensor",
        "online": True,
        "wifi": True,
        "mqtt": True,
        "ip": mqtt.wifi.station.ifconfig()[0],
        "state": state,
        "value": value,
        "reason": reason,
        "ts": now_string(),
        "publisher_uptime_ms": uptime_ms,
        "publisher_reset_cause": cause,
    })


def monitor(button, led, previous_tick, cause):
    wifi = Wifi()
    mqtt = Mqtt(wifi)
    try:
        watchdog = machine.WDT(timeout=config.WDT_MS)
    except (ValueError, OSError) as error:
        print("WDT 시작 실패:", error)
        watchdog = None

    uptime_ms = 0
    pending = []
    last_connection_id = 0
    next_send_at = None
    next_status_at = time.ticks_ms()
    next_gc_at = time.ticks_add(next_status_at, config.GC_MS)

    while True:
        if watchdog is not None:
            watchdog.feed()
        now = time.ticks_ms()
        uptime_ms += time.ticks_diff(now, previous_tick)
        previous_tick = now

        button.service(now)
        if button.take_overflow():
            print("초인종 입력 버퍼가 가득 차 가장 오래된 입력을 삭제했습니다.")

        while True:
            pressed_at = button.pop_press()
            if pressed_at is None:
                break
            observed_at = time.ticks_ms()
            age_ms = time.ticks_diff(observed_at, pressed_at)
            pressed_uptime = uptime_ms + time.ticks_diff(pressed_at, now)
            if len(pending) >= config.MAX_PENDING_BUTTON_EVENTS:
                pending.pop(0)
                print("초인종 전송 대기열이 가득 차 가장 오래된 이벤트를 삭제했습니다.")
            payload = {
                "sensor_id": config.MQTT_CLIENT_ID,
                "event": "button_pressed",
                "status": "pressed",
                "value": 1,
                "timestamp": press_timestamp(age_ms),
                "publisher_uptime_ms": pressed_uptime,
                "publisher_reset_cause": cause,
                "priority_class": "routine",
            }
            pending.append((pressed_at, payload))
            led.flash_press(observed_at)
            print("초인종 버튼 눌림 | 대기:", len(pending))

        led.service(time.ticks_ms())
        wifi.service(time.ticks_ms())
        mqtt.service(time.ticks_ms())

        if mqtt.client is not None and mqtt.connection_id != last_connection_id:
            last_connection_id = mqtt.connection_id
            publish_status(mqtt, cause, uptime_ms, "online", None, "mqtt_connected")
            next_status_at = time.ticks_add(time.ticks_ms(), config.STATUS_HEARTBEAT_MS)

        now = time.ticks_ms()
        while pending and time.ticks_diff(now, pending[0][0]) >= config.PENDING_EVENT_MAX_AGE_MS:
            pending.pop(0)
            print("초인종 보류 이벤트 만료")
        if next_send_at is not None and time.ticks_diff(now, next_send_at) >= 0:
            next_send_at = None

        if mqtt.client is not None and pending and next_send_at is None:
            pressed_at, payload = pending[0]
            if mqtt.publish(config.MQTT_TOPIC, payload):
                pending.pop(0)
                print("초인종 MQTT 전송:", config.MQTT_TOPIC, "| 대기:", len(pending))
                age_ms = time.ticks_diff(now, pressed_at)
                reason = "pending_event" if age_ms >= config.BUTTON_EVENT_GAP_MS else "event"
                publish_status(mqtt, cause, uptime_ms, "triggered", 1, reason)
            next_send_at = time.ticks_add(time.ticks_ms(), config.BUTTON_EVENT_GAP_MS)

        if mqtt.client is not None and time.ticks_diff(now, next_status_at) >= 0:
            publish_status(mqtt, cause, uptime_ms, "normal", None, "heartbeat")
            next_status_at = time.ticks_add(time.ticks_ms(), config.STATUS_HEARTBEAT_MS)

        if time.ticks_diff(now, next_gc_at) >= 0:
            gc.collect()
            next_gc_at = time.ticks_add(now, config.GC_MS)
        time.sleep_ms(5)


def run():
    boot_at = time.ticks_ms()
    cause = reset_cause()
    print("BOOT START | Doorbell |", cause)
    time.sleep_ms(config.BOOT_SETTLE_MS)

    button = ButtonInput()
    led = ButtonLed()
    button.start()
    print("초인종 버튼 모니터링 시작 | GP%d, Active-Low" % config.BUTTON_PIN)
    try:
        monitor(button, led, boot_at, cause)
    finally:
        button.stop()
