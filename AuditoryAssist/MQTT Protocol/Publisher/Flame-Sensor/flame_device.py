import machine
import time

import flame_config as config


def reset_cause():
    value = machine.reset_cause()
    for name in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET"):
        if getattr(machine, name, None) == value:
            return name
    return str(value)


def now_string():
    return "%04d-%02d-%02d %02d:%02d:%02d" % time.localtime()[:6]


class FlameInput:
    def __init__(self):
        self.pin = machine.Pin(config.SENSOR_PIN, machine.Pin.IN, machine.Pin.PULL_UP)
        self.led = machine.Pin(config.LED_PIN, machine.Pin.OUT)
        try:
            self.onboard_led = machine.Pin("LED", machine.Pin.OUT)
        except (ValueError, OSError):
            self.onboard_led = None
        self.active = None
        self.candidate = None
        self.count = 0
        self.last_sample = time.ticks_add(time.ticks_ms(), -config.SAMPLE_MS)
        self.last_transition = None
        self.last_blink = time.ticks_ms()
        self.led_on = False
        self.set_led(False)

    def set_led(self, on):
        self.led_on = on
        self.led.value(int(on))
        if self.onboard_led is not None:
            self.onboard_led.value(int(on))

    def sample(self, now):
        elapsed = time.ticks_diff(now, self.last_sample)
        if elapsed < config.SAMPLE_MS:
            return False
        self.last_sample = now
        if elapsed > 3 * config.SAMPLE_MS:
            self.candidate = None
        active = self.pin.value() == 0
        if active != self.candidate:
            self.candidate = active
            self.count = 1
        elif self.count < config.STABLE_SAMPLES:
            self.count += 1

        if self.count < config.STABLE_SAMPLES or active == self.active:
            return False
        if self.last_transition is not None:
            if time.ticks_diff(now, self.last_transition) < config.MIN_TRANSITION_MS:
                return False
        self.active = active
        self.last_transition = now
        print("불꽃 센서:", "감지" if active else "정상")
        return True

    def update_led(self, now):
        if self.active:
            if not self.led_on:
                self.set_led(True)
        elif time.ticks_diff(now, self.last_blink) >= config.LED_BLINK_MS:
            self.set_led(not self.led_on)
            self.last_blink = now
