import errno
import machine
import neopixel
import os
import time
import ujson

import mood_config as config


BLACK = (0, 0, 0)
RED = (255, 0, 0)
NAMED_COLORS = {
    "red": RED,
    "yellow": (255, 255, 0),
    "green": (0, 255, 0),
    "blue": (0, 0, 255),
    "purple": (128, 0, 128),
    "brown": (165, 42, 42),
    "white": (255, 255, 255),
    "black": BLACK,
}


def color_rgb(color):
    text = color.strip()
    if text.startswith("#"):
        text = text[1:]
    if len(text) != 6 or any(c not in "0123456789abcdefABCDEF" for c in text):
        raise ValueError("invalid RGB color")
    return (int(text[:2], 16), int(text[2:4], 16), int(text[4:], 16))


def brightness_value(value):
    if type(value) not in (str, int):
        raise ValueError("invalid brightness")
    level = int(value)
    if not 0 <= level <= 255:
        raise ValueError("invalid brightness")
    return level


def scaled_color(color, level):
    red, green, blue = color
    return (red * level // 255, green * level // 255, blue * level // 255)


def load_settings():
    try:
        with open(config.MOOD_PATH, "r") as file:
            data = ujson.loads(file.read())
        return color_rgb(data["color"]), brightness_value(data["brightness"]), True
    except OSError as error:
        if not error.args or error.args[0] != errno.ENOENT:
            print("무드등 설정 읽기 실패:", error)
    except (AttributeError, KeyError, TypeError, ValueError):
        print("무드등 설정 파일 형식 오류")
    return config.DEFAULT_MOOD_RGB, config.DEFAULT_BRIGHTNESS, False


def save_settings(color, level):
    temp_path = config.MOOD_PATH + ".tmp"
    with open(temp_path, "w") as file:
        file.write(ujson.dumps({"color": "#%02X%02X%02X" % color, "brightness": level}))
    os.rename(temp_path, config.MOOD_PATH)


class Lamp:
    def __init__(self):
        self.output_limit = config.MAX_OUTPUT_LEVEL
        if type(self.output_limit) is not int or not 1 <= self.output_limit <= 255:
            raise ValueError("MAX_OUTPUT_LEVEL must be 1..255")

        self.layers = []
        for pin in config.LAYER_PINS:
            data_pin = machine.Pin(pin, machine.Pin.OUT, value=0)
            self.layers.append(neopixel.NeoPixel(data_pin, config.PIXELS_PER_LAYER))

        saved_rgb, saved_brightness, has_saved = load_settings()
        self.saved_settings = (saved_rgb, saved_brightness) if has_saved else None
        if config.START_WITH_DEFAULT_MOOD:
            self.mood_rgb = config.DEFAULT_MOOD_RGB
            self.brightness = config.DEFAULT_BRIGHTNESS
        else:
            self.mood_rgb, self.brightness = saved_rgb, saved_brightness
        self.off = False
        self.effect = None
        self.last_color = None

    def base(self):
        return BLACK if self.off else scaled_color(self.mood_rgb, self.brightness)

    def output(self, color):
        if color == self.last_color:
            return
        self.last_color = None
        # 0은 꺼짐으로 유지하고, 양수 채널은 낮은 밝기에서도 최소 1을 보낸다.
        physical = tuple((channel * self.output_limit + 254) // 255 for channel in color)
        for layer in self.layers:
            layer.fill(physical)
            layer.write()
        # 중간에 쓰기가 실패하면 다음 render에서 세 층 모두 다시 보낸다.
        self.last_color = color

    def apply_mood(self, rgb, level, now):
        try:
            self.output(scaled_color(rgb, level))
            if (rgb, level) != self.saved_settings:
                save_settings(rgb, level)
        except (OSError, RuntimeError, ValueError) as error:
            print("무드등 적용 또는 저장 실패:", error)
            try:
                self.render(now)
            except (OSError, RuntimeError, ValueError):
                print("이전 무드등 표시 복구 실패")
            return "write_failed"
        self.mood_rgb, self.brightness = rgb, level
        self.saved_settings = (rgb, level)
        self.off = False
        self.effect = None
        return "applied"

    def start_effect(self, kind, color, duration_ms, now):
        end = time.ticks_add(now, duration_ms)
        if kind == "fire" and self.fire_active(now):
            _, _, started, previous_end = self.effect
            if time.ticks_diff(end, previous_end) > 0:
                self.effect = (kind, color, started, end)
        else:
            self.effect = (kind, color, now, end)
        self.render(now)

    def fire_active(self, now):
        return (
            self.effect is not None and self.effect[0] == "fire"
            and time.ticks_diff(self.effect[3], now) > 0
        )

    def turn_off(self, now):
        self.effect = None
        self.off = True
        self.render(now)

    def render(self, now):
        base = self.base()
        if self.effect is None:
            self.output(base)
            return
        kind, color, started, end = self.effect
        if time.ticks_diff(now, end) >= 0:
            self.effect = None
            self.output(base)
            return
        if kind == "flash":
            self.output(scaled_color(color, self.brightness))
            return

        even_phase = (time.ticks_diff(now, started) // config.BLINK_STEP_MS) % 2 == 0
        if kind == "fire":
            # 평상시 색이 밝은 빨강이면 빨강과 소등을 번갈아 표시한다.
            if base[0] >= 200 and base[1] <= 30 and base[2] <= 30:
                base = BLACK
            self.output(RED if even_phase else base)
        else:
            self.output(base if even_phase else scaled_color(color, self.brightness))
