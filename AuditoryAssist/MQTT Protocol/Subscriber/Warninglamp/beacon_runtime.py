import gc
import machine
import time
import ujson

import beacon_config as config
from beacon_relay import Relay


def reset_cause():
    cause = machine.reset_cause()
    for name in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET"):
        if getattr(machine, name, None) == cause:
            return name
    return str(cause)


def interval(value, minimum, maximum):
    if type(value) not in (int, str):
        raise ValueError("시간 값은 정수여야 합니다")
    value = int(value)
    if not minimum <= value <= maximum:
        raise ValueError("시간 범위는 %d~%dms입니다" % (minimum, maximum))
    return value


class Runtime:
    def __init__(self, relay, led, wifi, mqtt, cause):
        self.relay = relay
        self.led = led
        self.led_on = False
        self.wifi = wifi
        self.mqtt = mqtt
        self.cause = cause
        self.command_topic = config.TOPIC_CMD.encode()
        self.registry_topic = config.TOPIC_REQ.encode()
        self.recent = []
        self.mqtt.on_message = self.on_message

    def log(self, level, message, **fields):
        print("[%s][%s]" % (config.DEVICE_ID, level), message, fields)
        record = {"id": config.DEVICE_ID, "type": "subscriber", "level": level,
                  "msg": message, "ts": int(time.time())}
        record.update(fields)
        self.mqtt.publish(config.TOPIC_LOG, record)

    def publish_hello(self):
        ip = self.wifi.station.ifconfig()[0] if self.wifi.connected else ""
        self.mqtt.publish(config.TOPIC_HELLO, {
            "id": config.DEVICE_ID, "name": config.DEVICE_ID, "type": "subscriber",
            "ip": ip, "ts": int(time.time()), "relay_pin": config.RELAY_CTRL_PIN,
        }, retain=True)

    def publish_status(self, reason):
        self.mqtt.publish(config.TOPIC_STATUS, {
            "id": config.DEVICE_ID, "name": config.DEVICE_ID, "type": "subscriber",
            "status": "online", "reason": reason, "ts": int(time.time()),
            "reset_cause": self.cause, "relay_pin": config.RELAY_CTRL_PIN,
            "relay_active_high": config.RELAY_ACTIVE_HIGH,
        }, retain=True)

    def is_repeat(self, command, data):
        identity = data.get("event_id")
        if not isinstance(identity, str) or not 0 < len(identity) <= 96:
            identity = data.get("ts_ms")
            if type(identity) is not int or identity <= 0:
                return False
        now = time.ticks_ms()
        self.recent = [
            (key, stamp) for key, stamp in self.recent
            if 0 <= time.ticks_diff(now, stamp) < config.RECENT_COMMANDS_MS
        ]
        key = (command, identity)
        if any(old == key for old, _ in self.recent):
            return True
        if len(self.recent) >= config.RECENT_COMMANDS_SIZE:
            self.recent.pop(0)
        self.recent.append((key, now))
        return False

    def on_message(self, topic, payload, retained=False):
        if topic == self.registry_topic:
            self.publish_hello()
            return
        if topic != self.command_topic or retained:
            return
        try:
            raw = payload.decode("utf-8").strip()
            data = ujson.loads(raw) if raw[:1] in ("{", "[") else {"text": raw}
            if not isinstance(data, dict):
                return
            value = data.get("command") or data.get("text", "")
            if not isinstance(value, str):
                return
            command = value.strip()
            if command == "beacon_fire_alert":
                duration = interval(data.get("duration_ms", config.FIRE_DURATION_MS),
                                    1, config.MAX_FIRE_MS)
                on_ms = interval(data.get("on_ms", config.FIRE_ON_MS),
                                 config.MIN_PHASE_MS, config.MAX_FIRE_MS)
                off_ms = interval(data.get("off_ms", config.FIRE_OFF_MS),
                                  config.MIN_PHASE_MS, config.MAX_FIRE_MS)
            elif command != "beacon_stop":
                self.log("warn", "unknown beacon command", command=command[:48])
                return
        except (TypeError, ValueError, OverflowError) as error:
            self.log("warn", "invalid beacon command", error=str(error))
            return

        if self.is_repeat(command, data):
            return
        if command == "beacon_stop":
            self.relay.stop()
            self.log("info", "beacon stopped")
        else:
            self.relay.start(duration, on_ms, off_ms)
            self.log("info", "beacon started", duration_ms=duration, on_ms=on_ms, off_ms=off_ms)

    def service_led(self):
        on = self.relay.output_on
        if self.led is not None and on != self.led_on:
            self.led.value(1 if on else 0)
            self.led_on = on


def serve(runtime):
    try:
        watchdog = machine.WDT(timeout=config.WDT_MS)
    except (ValueError, OSError) as error:
        watchdog = None
        print("WDT 시작 실패:", error)

    relay, wifi, mqtt = runtime.relay, runtime.wifi, runtime.mqtt
    connection_id = 0
    next_heartbeat = time.ticks_ms()
    next_gc = time.ticks_add(next_heartbeat, config.GC_MS)
    while True:
        if watchdog is not None:
            watchdog.feed()
        relay.service()
        wifi.service(time.ticks_ms())
        mqtt.service(time.ticks_ms())
        if relay.timer is None and relay.active and (not wifi.connected or mqtt.client is None):
            relay.stop()
        relay.service()
        runtime.service_led()

        now = time.ticks_ms()
        if mqtt.connection_id != connection_id:
            connection_id = mqtt.connection_id
            runtime.publish_status("mqtt_connected")
            runtime.publish_hello()
            runtime.log("info", "mqtt connected")
            next_heartbeat = time.ticks_add(now, config.HEARTBEAT_MS)
        elif mqtt.client is not None and mqtt.sub_deadline is None:
            if time.ticks_diff(now, next_heartbeat) >= 0:
                runtime.publish_status("heartbeat")
                runtime.publish_hello()
                next_heartbeat = time.ticks_add(now, config.HEARTBEAT_MS)

        if time.ticks_diff(now, next_gc) >= 0:
            gc.collect()
            next_gc = time.ticks_add(now, config.GC_MS)
        time.sleep_ms(config.LOOP_MS)


def run():
    relay = Relay()
    led = None
    try:
        from beacon_mqtt import Mqtt
        from beacon_wifi import Wifi

        try:
            led = machine.Pin("LED", machine.Pin.OUT, value=0)
            for _ in range(2):
                led.value(1)
                time.sleep_ms(80)
                led.value(0)
                time.sleep_ms(80)
        except (ValueError, OSError):
            led = None

        cause = reset_cause()
        print("경광등 시작:", config.DEVICE_ID, cause, "GP%d" % config.RELAY_CTRL_PIN)
        time.sleep_ms(config.BOOT_SETTLE_MS)
        relay.start_clock()
        wifi = Wifi()
        serve(Runtime(relay, led, wifi, Mqtt(wifi), cause))
    finally:
        relay.close()
        if led is not None:
            led.value(0)
