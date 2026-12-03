import gc
import machine
import time

import flame_config as config
from flame_device import FlameInput, now_string, reset_cause
from flame_mqtt import Mqtt
from flame_wifi import Wifi


def run():
    previous_tick = time.ticks_ms()
    uptime_ms = 0
    cause = reset_cause()
    print("BOOT START | Flame sensor |", cause)
    time.sleep_ms(config.BOOT_SETTLE_MS)

    sensor = FlameInput()
    wifi = Wifi()
    mqtt = Mqtt(wifi)
    try:
        watchdog = machine.WDT(timeout=config.WDT_MS)
    except (ValueError, OSError) as error:
        print("WDT 시작 실패:", error)
        watchdog = None

    print("불꽃 센서 모니터링 시작 | GP%d, Active-Low" % config.SENSOR_PIN)
    pending_event = None
    event_deadline = None
    next_event_at = None
    status_reason = None
    next_status_at = time.ticks_ms()
    next_gc_at = time.ticks_add(time.ticks_ms(), config.GC_MS)
    last_connection_id = 0

    while True:
        if watchdog is not None:
            watchdog.feed()
        now = time.ticks_ms()
        uptime_ms += time.ticks_diff(now, previous_tick)
        previous_tick = now

        if sensor.sample(now):
            status_reason = "state_change"
            next_status_at = now
            if sensor.active:
                pending_event = {
                    "sensor_id": config.MQTT_CLIENT_ID,
                    "event": "shz_detected",
                    "status": "불꽃 감지!",
                    "value": 1,
                    "raw_active_low": 0,
                    "reason": "state_change",
                    "timestamp": now_string(),
                    "publisher_uptime_ms": uptime_ms,
                    "publisher_reset_cause": cause,
                    "priority_class": "emergency",
                }
                event_deadline = time.ticks_add(now, config.EVENT_MAX_AGE_MS)
                next_event_at = now
            else:
                pending_event = None
        sensor.update_led(now)
        wifi.service(now)
        mqtt.service(time.ticks_ms())
        now = time.ticks_ms()

        if mqtt.connection_id != last_connection_id:
            last_connection_id = mqtt.connection_id
            status_reason = "mqtt_connected"
            next_status_at = now

        if pending_event is not None:
            if time.ticks_diff(now, event_deadline) >= 0:
                pending_event = None
                print("지난 불꽃 감지 이벤트 만료. 현재 센서 상태 보고는 계속됩니다.")
            elif mqtt.client is not None and time.ticks_diff(now, next_event_at) >= 0:
                if mqtt.publish(config.MQTT_TOPIC, pending_event):
                    pending_event = None
                    print("불꽃 감지 MQTT 전송:", config.MQTT_TOPIC)
                else:
                    next_event_at = time.ticks_add(time.ticks_ms(), config.EVENT_RETRY_MS)

        if (
            sensor.active is not None and mqtt.client is not None
            and time.ticks_diff(now, next_status_at) >= 0
        ):
            payload = {
                "id": config.MQTT_CLIENT_ID,
                "type": "publisher",
                "device_type": "flame_sensor",
                "online": True,
                "wifi": True,
                "mqtt": True,
                "ip": wifi.station.ifconfig()[0],
                "state": "alarm" if sensor.active else "normal",
                "value": int(sensor.active),
                "reason": status_reason or "heartbeat",
                "ts": now_string(),
                "publisher_uptime_ms": uptime_ms,
                "publisher_reset_cause": cause,
            }
            if mqtt.publish(config.STATUS_TOPIC, payload):
                status_reason = None
                next_status_at = time.ticks_add(time.ticks_ms(), config.STATUS_HEARTBEAT_MS)
            else:
                next_status_at = time.ticks_add(time.ticks_ms(), config.STATUS_RETRY_MS)

        if time.ticks_diff(now, next_gc_at) >= 0:
            gc.collect()
            next_gc_at = time.ticks_add(now, config.GC_MS)
        time.sleep_ms(5)
