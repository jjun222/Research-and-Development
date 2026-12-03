import gc
import machine
import time
import ujson

import vib_config as config
from vib_motor import Motor
from vib_mqtt import Mqtt
from vib_wifi import Wifi


def reset_cause():
    value = machine.reset_cause()
    for name in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET"):
        if getattr(machine, name, None) == value:
            return name
    return str(value)


def interval(value, minimum, maximum):
    if type(value) not in (int, str):
        raise ValueError("시간 값은 정수여야 합니다")
    value = int(value)
    if value <= 0:
        raise ValueError("시간 값은 양수여야 합니다")
    return min(max(value, minimum), maximum)


def intensity_value(value):
    if type(value) not in (int, float, str):
        raise ValueError("강도 값 형식 오류")
    value = float(value)
    if not 0.0 <= value <= 1.0:
        raise ValueError("강도는 0~1이어야 합니다")
    return value


class Runtime:
    def __init__(self, motor, led, wifi, cause):
        self.motor = motor
        self.led = led
        self.led_until = None
        self.wifi = wifi
        self.cause = cause
        self.mqtt = Mqtt(wifi)
        self.mqtt.on_message = self.on_message
        self.command_topics = (config.TOPIC_CMD_THIS.encode(), config.TOPIC_CMD_ALL.encode())
        self.registry_topic = config.TOPIC_REQ.encode()
        self.recent = []

    def log(self, level, message, **fields):
        print("[%s][%s]" % (config.DEVICE_ID, level), message, fields)
        record = {
            "id": config.DEVICE_ID, "type": "subscriber", "level": level,
            "msg": message, "ts": int(time.time()),
        }
        record.update(fields)
        self.mqtt.publish(config.TOPIC_LOG, record)

    def publish_hello(self):
        ip = self.wifi.station.ifconfig()[0] if self.wifi.connected else ""
        self.mqtt.publish(config.TOPIC_HELLO, {
            "id": config.DEVICE_ID, "name": config.DEVICE_ID, "type": "subscriber",
            "ip": ip, "ts": int(time.time()),
        }, retain=True)

    def publish_status(self, reason):
        self.mqtt.publish(config.TOPIC_STATUS, {
            "id": config.DEVICE_ID, "name": config.DEVICE_ID, "type": "subscriber",
            "status": "online", "reason": reason, "ts": int(time.time()),
            "reset_cause": self.cause,
        }, retain=True)

    def is_repeat(self, command, data, now):
        event_id = data.get("event_id")
        if not isinstance(event_id, str) or not 0 < len(event_id) <= 96:
            event_id = data.get("ts_ms")
            if type(event_id) is not int or event_id <= 0:
                return False

        self.recent = [
            (key, stamp) for key, stamp in self.recent
            if 0 <= time.ticks_diff(now, stamp) < config.RECENT_COMMANDS_MS
        ]
        key = (command, event_id)
        if any(previous == key for previous, _ in self.recent):
            return True
        if len(self.recent) >= config.RECENT_COMMANDS_SIZE:
            self.recent.pop(0)
        self.recent.append((key, now))
        return False

    def pulse_led(self, now):
        if self.led is not None:
            self.led.value(1)
            self.led_until = time.ticks_add(now, 80)

    def service_led(self, now):
        if self.led_until is not None and time.ticks_diff(now, self.led_until) >= 0:
            self.led.value(0)
            self.led_until = None

    def on_message(self, topic, payload, retained=False):
        if topic == self.registry_topic:
            self.publish_hello()
            return
        if topic not in self.command_topics or retained:
            return

        try:
            data = ujson.loads(payload.decode("utf-8"))
            if not isinstance(data, dict):
                return
            command = data.get("command", "")
            if not isinstance(command, str):
                return
            command = command.strip()
            if command == "vibrate_fire_alert":
                kind = "fire"
                duration = interval(data.get("duration_ms", config.FIRE_DURATION_MS),
                                    config.MOTOR_TICK_MS, config.MAX_FIRE_MS)
                on_ms = interval(data.get("on_ms", config.FIRE_ON_MS),
                                 2 * config.MOTOR_TICK_MS, config.MAX_PHASE_MS)
                off_ms = interval(data.get("off_ms", config.FIRE_OFF_MS),
                                  2 * config.MOTOR_TICK_MS, config.MAX_PHASE_MS)
                intensity = intensity_value(data.get("intensity", config.FIRE_INTENSITY))
            elif command == "vibrate_once":
                kind = "once"
                duration = interval(data.get("ms", config.ONCE_DURATION_MS),
                                    config.MOTOR_TICK_MS, config.MAX_ONCE_MS)
                on_ms, off_ms = duration, 0
                intensity = intensity_value(data.get("intensity", config.ONCE_INTENSITY))
            elif command != "vibrate_stop":
                return
        except (TypeError, ValueError, OverflowError) as error:
            self.log("warn", "invalid vibration command", error=str(error))
            return

        now = time.ticks_ms()
        if self.is_repeat(command, data, now):
            return

        if command == "vibrate_stop":
            self.motor.stop()
            self.pulse_led(now)
            self.log("info", "vibration stopped")
        elif intensity == 0:
            self.log("info", "zero-intensity start skipped")
        elif self.motor.start(kind, duration, on_ms, off_ms):
            self.pulse_led(now)
            self.log("info", "vibration started", command=command,
                     duration_ms=duration, on_ms=on_ms, off_ms=off_ms)
        else:
            self.log("debug", "single vibration skipped during fire")


def serve(runtime):
    try:
        watchdog = machine.WDT(timeout=config.WDT_MS)
    except (ValueError, OSError) as error:
        watchdog = None
        print("WDT 시작 실패:", error)

    motor = runtime.motor
    mqtt = runtime.mqtt
    wifi = runtime.wifi
    connection_id = 0
    next_heartbeat = time.ticks_ms()
    next_gc = time.ticks_add(next_heartbeat, config.GC_MS)
    while True:
        if watchdog is not None:
            watchdog.feed()
        motor.service()
        wifi.service(time.ticks_ms())
        if motor.timer is None and motor.kind is not None and (not wifi.connected or mqtt.client is None):
            motor.stop()
        mqtt.service(time.ticks_ms())
        motor.service()
        now = time.ticks_ms()
        runtime.service_led(now)

        if mqtt.connection_id != connection_id:
            connection_id = mqtt.connection_id
            runtime.publish_status("mqtt_connected")
            runtime.publish_hello()
            next_heartbeat = time.ticks_add(time.ticks_ms(), config.HEARTBEAT_MS)
        elif mqtt.client is not None and mqtt.sub_deadline is None:
            if time.ticks_diff(now, next_heartbeat) >= 0:
                runtime.publish_status("heartbeat")
                runtime.publish_hello()
                next_heartbeat = time.ticks_add(time.ticks_ms(), config.HEARTBEAT_MS)

        if time.ticks_diff(now, next_gc) >= 0:
            gc.collect()
            next_gc = time.ticks_add(now, config.GC_MS)
        time.sleep_ms(config.LOOP_MS)


def run():
    motor = Motor()
    led = None
    try:
        try:
            led = machine.Pin("LED", machine.Pin.OUT, value=0)
            for _ in range(2):
                led.value(1)
                time.sleep_ms(100)
                led.value(0)
                time.sleep_ms(100)
        except (ValueError, OSError):
            led = None

        cause = reset_cause()
        print("진동 장치 시작:", config.DEVICE_ID, cause)
        time.sleep_ms(config.BOOT_SETTLE_MS)
        motor.start_clock()
        serve(Runtime(motor, led, Wifi(), cause))
    finally:
        motor.close()
        if led is not None:
            led.value(0)
