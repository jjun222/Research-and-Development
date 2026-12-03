import gc
import machine
import time

import water_config as config
from water_device import WaterLed, WaterSwitch, now_string, reset_cause
from water_mqtt import Mqtt
from water_wifi import Wifi


def publish_status(mqtt, wet, reason, uptime_ms, cause):
    state = "online" if wet is None else ("alarm" if wet else "normal")
    return mqtt.publish(config.STATUS_TOPIC, {
        "id": config.MQTT_CLIENT_ID,
        "type": "publisher",
        "device_type": "water_sensor",
        "online": True,
        "wifi": True,
        "mqtt": True,
        "ip": mqtt.wifi.station.ifconfig()[0],
        "state": state,
        "value": None if wet is None else int(wet),
        "reason": reason,
        "ts": now_string(),
        "publisher_uptime_ms": uptime_ms,
        "publisher_reset_cause": cause,
    })


def run():
    previous_tick = time.ticks_ms()
    cause = reset_cause()
    print("BOOT START | Water level |", cause)
    time.sleep_ms(config.BOOT_SETTLE_MS)

    sensor = WaterSwitch()
    led = WaterLed()
    wifi = Wifi()
    mqtt = Mqtt(wifi)
    try:
        watchdog = machine.WDT(timeout=config.WDT_MS)
    except (ValueError, OSError) as error:
        print("WDT 시작 실패:", error)
        watchdog = None

    print("수위 센서 모니터링 시작 | GP%d, Active-Low" % config.WATER_PIN)
    uptime_ms = 0
    pending_event = None
    retry_at = None
    waiting_for_sample = False
    status_reason = None
    last_connection_id = 0
    next_status_at = time.ticks_ms()
    next_gc_at = time.ticks_add(next_status_at, config.GC_MS)

    while True:
        if watchdog is not None:
            watchdog.feed()

        wifi.service(time.ticks_ms())
        mqtt.service(time.ticks_ms())
        now = time.ticks_ms()

        if mqtt.connection_id != last_connection_id:
            last_connection_id = mqtt.connection_id
            waiting_for_sample = True
            status_reason = "mqtt_connected"

        previous_wet = sensor.wet
        sampled = sensor.sample(now)
        now = time.ticks_ms()
        uptime_ms += time.ticks_diff(now, previous_tick)
        previous_tick = now
        if sampled:
            waiting_for_sample = False
        if sensor.wet != previous_wet:
            status_reason = "state_change"
            retry_at = None
            if sensor.wet:
                pending_event = {
                    "sensor_id": config.MQTT_CLIENT_ID,
                    "event": "water_detected",
                    "status": "ABNORMAL",
                    "value": 1,
                    "timestamp": now_string(),
                    "publisher_uptime_ms": uptime_ms,
                    "publisher_reset_cause": cause,
                    "priority_class": "routine",
                }
            else:
                pending_event = None

        led.service(sensor.wet, now)

        if retry_at is not None and time.ticks_diff(now, retry_at) >= 0:
            retry_at = None
        if (
            pending_event is not None and mqtt.client is not None
            and not waiting_for_sample and sensor.wet_in_last_sample and retry_at is None
        ):
            if mqtt.publish(config.MQTT_TOPIC, pending_event):
                pending_event = None
                print("수위 감지 MQTT 전송:", config.MQTT_TOPIC)
            else:
                retry_at = time.ticks_add(time.ticks_ms(), config.EVENT_RETRY_MS)

        now = time.ticks_ms()
        if (
            mqtt.client is not None and not waiting_for_sample
            and (status_reason is not None or time.ticks_diff(now, next_status_at) >= 0)
        ):
            if publish_status(mqtt, sensor.wet, status_reason or "heartbeat", uptime_ms, cause):
                status_reason = None
                next_status_at = time.ticks_add(time.ticks_ms(), config.STATUS_HEARTBEAT_MS)

        if time.ticks_diff(now, next_gc_at) >= 0:
            gc.collect()
            next_gc_at = time.ticks_add(now, config.GC_MS)
        time.sleep_ms(5)
