import gc
import machine
import time
import sys
import ujson

import mood_config as config

from mood_lamp import (
    Lamp,
    NAMED_COLORS,
    RED,
    brightness_value,
    color_rgb
)

from mood_mqtt import Mqtt
from mood_wifi import Wifi


# ============================================================
# 재부팅 원인 확인
# ============================================================

def reset_cause():
    value = machine.reset_cause()

    for name in (
        "PWRON_RESET",
        "HARD_RESET",
        "WDT_RESET",
        "DEEPSLEEP_RESET",
        "SOFT_RESET"
    ):
        if getattr(machine, name, None) == value:
            return name

    return str(value)


# ============================================================
# Pico 내장 LED 부팅 표시
# ============================================================

def blink_boot_led():
    try:
        led = machine.Pin(
            "LED",
            machine.Pin.OUT
        )

    except (ValueError, OSError):
        return

    for _ in range(2):
        led.value(1)
        time.sleep_ms(100)

        led.value(0)
        time.sleep_ms(100)


# ============================================================
# 각 층 NeoPixel 출력 버퍼 확인
# ============================================================

def show_buffer(lamp, phase):
    try:
        # 각 층 첫 번째 픽셀의 RGB 데이터 확인
        # 실제 LED 수신 및 점등 여부를 확인하는 기능은 아니다.
        pixels = [
            (pin, layer[0])
            for pin, layer in zip(
                config.LAYER_PINS,
                lamp.layers
            )
        ]

        print(
            "[BUF]",
            phase,
            pixels
        )

    except Exception as error:
        print(
            "[BUF] read error",
            error
        )


# ============================================================
# 이벤트 지속 시간 처리
# ============================================================

def duration_ms(data, default):
    value = data.get(
        "duration_ms",
        default
    )

    try:
        if type(value) not in (int, str):
            return default

        value = int(value)

    except ValueError:
        return default

    return (
        min(value, config.EFFECT_MAX_MS)
        if value > 0
        else default
    )


# ============================================================
# 화재 이벤트 식별
# ============================================================

def fire_key(data):
    event_id = data.get("event_id")

    if (
        isinstance(event_id, str)
        and 0 < len(event_id) <= 96
    ):
        return event_id

    sent_at = data.get("ts_ms")

    if type(sent_at) is int and sent_at > 0:
        return sent_at

    return None


# ============================================================
# 무드등 실행 관리
# ============================================================

class Runtime:

    def __init__(self, lamp, wifi, cause):
        self.lamp = lamp
        self.wifi = wifi
        self.cause = cause

        self.mqtt = Mqtt(wifi)
        self.mqtt.on_message = self.on_message

        self.results = []
        self.recent_fires = []

    def ip(self):
        return (
            self.wifi.station.ifconfig()[0]
            if self.wifi.connected
            else ""
        )

    def log(self, level, message, **fields):
        print(
            "[%s][%s]" % (
                config.DEVICE_ID,
                level
            ),
            message,
            fields
        )

        payload = {
            "id": config.DEVICE_ID,
            "type": "subscriber",
            "level": level,
            "msg": message,
            "ts": time.time(),
        }

        payload.update(fields)

        self.mqtt.publish(
            config.TOPIC_LOG,
            payload
        )

    def publish_status(self, reason):
        self.mqtt.publish(
            config.TOPIC_STATUS,
            {
                "id": config.DEVICE_ID,
                "name": config.DEVICE_ID,
                "type": "subscriber",
                "status": "online",
                "reason": reason,
                "ts": time.time(),
                "ip": self.ip(),
                "reset_cause": self.cause,
            },
            retain=True
        )

    def publish_hello(self):
        self.mqtt.publish(
            config.TOPIC_HELLO,
            {
                "id": config.DEVICE_ID,
                "name": config.DEVICE_ID,
                "type": "subscriber",
                "ip": self.ip(),
                "ts": time.time(),
            },
            retain=True
        )

    def mood_result(self, request_id, status):
        if request_id is not None:
            self.mqtt.publish(
                config.TOPIC_RESULT,
                {
                    "request_id": request_id,
                    "device_id": config.DEVICE_ID,
                    "status": status,
                }
            )

    # ========================================================
    # 앱 무드등 색상 및 밝기 설정
    # ========================================================

    def set_mood(self, data, now):
        request_id = data.get("request_id")

        if (
            not isinstance(request_id, str)
            or len(request_id) != 36
        ):
            request_id = None

        # 동일 요청 중복 처리 방지
        if request_id is not None:
            for previous_id, previous_status in self.results:
                if request_id == previous_id:

                    print(
                        "[APP] duplicate",
                        previous_status
                    )

                    self.mood_result(
                        request_id,
                        previous_status
                    )

                    return

        # 화재 경보 진행 중 색상 변경 차단
        if self.lamp.fire_active(now):
            status = "blocked_fire"

        else:
            try:
                rgb = color_rgb(
                    data.get("color") or "#FFFFFF"
                )

                level = brightness_value(
                    data.get(
                        "brightness",
                        config.DEFAULT_BRIGHTNESS
                    )
                )

            except (
                AttributeError,
                TypeError,
                ValueError
            ):
                status = "invalid_setting"

            else:
                # 새 요청은 기존 색상과 동일하더라도
                # 전체 층에 데이터를 다시 전송한다.
                self.lamp.last_color = None

                status = self.lamp.apply_mood(
                    rgb,
                    level,
                    now
                )

        # 실제 앱 명령 처리 결과 확인
        print(
            "[APP] set_mood",
            status,
            "rgb",
            self.lamp.mood_rgb,
            "brightness",
            self.lamp.brightness
        )

        # 현재 LED 버퍼 데이터 확인
        show_buffer(
            self.lamp,
            "set_mood"
        )

        if request_id is not None:
            if len(self.results) >= config.RESULT_CACHE_SIZE:
                self.results.pop(0)

            self.results.append(
                (request_id, status)
            )

        self.mood_result(
            request_id,
            status
        )

    # ========================================================
    # 화재 확정 처리
    # ========================================================

    def fire(self, data, now):
        key = fire_key(data)

        if key is not None:
            self.recent_fires = [
                (old, stamp)
                for old, stamp in self.recent_fires
                if 0 <= time.ticks_diff(
                    now,
                    stamp
                ) < config.FIRE_CACHE_MS
            ]

            if any(
                old == key
                for old, _ in self.recent_fires
            ):
                return

            if len(self.recent_fires) >= config.FIRE_CACHE_SIZE:
                self.recent_fires.pop(0)

            self.recent_fires.append(
                (key, now)
            )

        self.lamp.start_effect(
            "fire",
            RED,
            duration_ms(
                data,
                config.FIRE_DEFAULT_MS
            ),
            now
        )

    # ========================================================
    # 수신 명령 처리
    # ========================================================

    def apply_command(self, command, data, now):

        # 화재 확정 명령
        if command in (
            "fire_confirmed",
            "red_blink"
        ):
            self.fire(data, now)
            return

        # 앱 무드등 설정 명령
        if command == "set_mood":
            self.set_mood(data, now)
            return

        # 화재 경보 중 다른 이벤트 차단
        if self.lamp.fire_active(now):
            return

        sensor = data.get("sensor_id")

        # 불꽃, CO, 가스 센서
        if command in (
            "fire_warning",
            "yellow_flash"
        ):
            default = (
                "#8300FD"
                if sensor in (
                    "gas_sensor_pico",
                    "mq7_sensor_pico"
                )
                else "#FD6A00"
            )

            data.setdefault(
                "color",
                default
            )

            command = "hex_flash"

        # 수위 및 초인종 센서
        elif (command, sensor) in (
            (
                "purple_blink_3s",
                "water_level_1"
            ),
            (
                "brown_blink_3s",
                "doorbell_1"
            )
        ):
            data["color"] = (
                "#0045FD"
                if sensor == "water_level_1"
                else "#00FD05"
            )

            data["duration_ms"] = config.FLASH_DEFAULT_MS

            command = "hex_flash"

        # 지정 색상 출력
        if command == "hex_flash":
            try:
                rgb = color_rgb(
                    data.get("color") or "#FFFFFF"
                )

            except (
                AttributeError,
                TypeError,
                ValueError
            ):
                rgb = NAMED_COLORS["white"]

            self.lamp.start_effect(
                "flash",
                rgb,
                duration_ms(
                    data,
                    config.FLASH_DEFAULT_MS
                ),
                now
            )

        # 기존 점멸 명령 처리
        elif command.endswith("_blink_3s"):
            color = NAMED_COLORS.get(
                command[:-9],
                NAMED_COLORS["white"]
            )

            self.lamp.start_effect(
                "blink",
                color,
                3000,
                now
            )

        # 소등 명령
        elif command in (
            "off",
            "black"
        ):
            self.lamp.turn_off(now)

        else:
            self.log(
                "warn",
                "unknown cmd",
                cmd=command[:48]
            )

    # ========================================================
    # MQTT 메시지 수신
    # ========================================================

    def on_message(self, topic, payload):

        # 장치 등록 요청
        if topic == config.TOPIC_REQ.encode():
            self.publish_hello()
            return

        # 무드등 명령 토픽 확인
        if topic not in (
            config.TOPIC_CMD_THIS.encode(),
            config.TOPIC_CMD_ALL.encode()
        ):
            return

        try:
            raw = payload.decode(
                "utf-8"
            ).strip()

            data = (
                ujson.loads(raw)
                if raw[:1] in ("{", "[")
                else {"text": raw}
            )

            if not isinstance(data, dict):
                return

            value = (
                data.get("command")
                or data.get("text", "")
            )

            if not isinstance(value, str):
                return

            command = value.strip()

            if not command:
                return

        except ValueError:
            return

        now = time.ticks_ms()

        self.apply_command(
            command,
            data,
            now
        )

        self.log(
            "debug",
            "cmd recv",
            topic=topic.decode(),
            cmd=command[:48]
        )


# ============================================================
# 오류 상세 출력
# ============================================================

def run():
    try:
        _run()

    except Exception as error:
        sys.print_exception(error)
        raise


# ============================================================
# 메인 실행 함수
# ============================================================

def _run():

    cause = reset_cause()

    print(
        "[BOOT] recovery-1",
        config.DEVICE_ID,
        cause
    )

    # 현재 실제로 불러온 LED 설정 확인
    print(
        "[LED] pins",
        getattr(config, "LAYER_PINS", None),
        "count",
        getattr(config, "PIXELS_PER_LAYER", None),
        "limit",
        getattr(config, "MAX_OUTPUT_LEVEL", None)
    )

    # 무드등 객체 초기화
    lamp = Lamp()

    # 최초 초기 색상 출력
    lamp.render(
        time.ticks_ms()
    )

    # 초기 LED 데이터 확인
    show_buffer(
        lamp,
        "boot"
    )

    # Pico 내장 LED 부팅 표시
    blink_boot_led()

    # 기존 부팅 안정화 시간 유지
    cold = cause in (
        "PWRON_RESET",
        "HARD_RESET",
        "WDT_RESET"
    )

    boot_delay = (
        config.COLD_BOOT_MS
        if cold
        else config.SOFT_BOOT_MS
    )

    print(
        "[BOOT] wait ms",
        boot_delay
    )

    time.sleep_ms(boot_delay)

    # 부팅 안정화 시간이 지난 후
    # 세 층에 초기 색상 데이터를 한 번 더 전송
    lamp.last_color = None

    lamp.render(
        time.ticks_ms()
    )

    show_buffer(
        lamp,
        "after_wait"
    )

    # Wi-Fi 및 MQTT 초기화
    runtime = Runtime(
        lamp,
        Wifi(),
        cause
    )

    # Watchdog 초기화
    try:
        watchdog = machine.WDT(
            timeout=config.WDT_MS
        )

    except (ValueError, OSError) as error:
        watchdog = None

        print(
            "WDT 시작 실패:",
            error
        )

    connection_id = 0

    next_heartbeat = time.ticks_ms()

    next_gc = time.ticks_add(
        next_heartbeat,
        config.GC_MS
    )

    # ========================================================
    # 메인 반복 실행
    # ========================================================

    while True:

        # Watchdog 갱신
        if watchdog is not None:
            watchdog.feed()

        # 현재 LED 상태 갱신
        lamp.render(
            time.ticks_ms()
        )

        # Wi-Fi 연결 관리
        runtime.wifi.service(
            time.ticks_ms()
        )

        # MQTT 연결 및 명령 수신
        runtime.mqtt.service(
            time.ticks_ms()
        )

        now = time.ticks_ms()

        # 수신된 명령의 LED 출력 상태 갱신
        lamp.render(now)

        # MQTT 연결 완료 및 재연결 처리
        if runtime.mqtt.connection_id != connection_id:
            connection_id = runtime.mqtt.connection_id

            runtime.publish_status(
                "mqtt_connected"
            )

            runtime.publish_hello()

            runtime.log(
                "info",
                "mqtt connected"
            )

            next_heartbeat = time.ticks_add(
                now,
                config.HEARTBEAT_MS
            )

        elif (
            runtime.mqtt.client is not None
            and runtime.mqtt.sub_deadline is None
        ):
            if time.ticks_diff(
                now,
                next_heartbeat
            ) >= 0:

                runtime.publish_status(
                    "heartbeat"
                )

                runtime.publish_hello()

                next_heartbeat = time.ticks_add(
                    time.ticks_ms(),
                    config.HEARTBEAT_MS
                )

        # 메모리 정리
        if time.ticks_diff(
            now,
            next_gc
        ) >= 0:

            gc.collect()

            next_gc = time.ticks_add(
                now,
                config.GC_MS
            )

        # 기존 메인 루프 대기 시간
        time.sleep_ms(
            config.LOOP_MS
        )
