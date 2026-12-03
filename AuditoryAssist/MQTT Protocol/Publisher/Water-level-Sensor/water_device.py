import machine
import time

import water_config as config


def reset_cause():
    value = machine.reset_cause()
    for name in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET"):
        if getattr(machine, name, None) == value:
            return name
    return str(value)


def now_string():
    return "%04d-%02d-%02d %02d:%02d:%02d" % time.localtime()[:6]


class WaterSwitch:
    def __init__(self):
        self.pin = machine.Pin(config.WATER_PIN, machine.Pin.IN, machine.Pin.PULL_UP)
        self.wet = None
        self.wet_in_last_sample = False
        self.dry_windows = 0
        self.next_sample_at = time.ticks_ms()

    def sample(self, now):
        if time.ticks_diff(now, self.next_sample_at) < 0:
            return False

        low_count = 0
        for index in range(config.DEBOUNCE_SAMPLES):
            if index:
                time.sleep_ms(config.SAMPLE_SPACING_MS)
            if self.pin.value() == 0:
                low_count += 1
        self.next_sample_at = time.ticks_add(time.ticks_ms(), config.CHECK_INTERVAL_MS)

        previous = self.wet
        self.wet_in_last_sample = low_count >= config.DETECT_MIN_LOW
        if self.wet_in_last_sample:
            self.wet = True
            self.dry_windows = 0
        elif config.DEBOUNCE_SAMPLES - low_count >= config.CLEAR_MIN_HIGH:
            if self.wet is None:
                self.wet = False
            elif self.wet:
                self.dry_windows += 1
                if self.dry_windows >= config.CLEAR_CONFIRM_WINDOWS:
                    self.wet = False
                    self.dry_windows = 0
        else:
            self.dry_windows = 0

        if self.wet != previous:
            print("수위 센서:", "수위 감지" if self.wet else "정상", "| LOW", low_count)
        return True


class WaterLed:
    def __init__(self):
        try:
            self.pin = machine.Pin("LED", machine.Pin.OUT)
            self.pin.value(0)
        except (ValueError, OSError):
            self.pin = None
        self.on = False
        self.last_blink_at = time.ticks_ms()

    def service(self, wet, now):
        if self.pin is None:
            return
        if wet:
            on = True
            self.last_blink_at = now
        elif time.ticks_diff(now, self.last_blink_at) >= config.LED_BLINK_MS:
            on = not self.on
            self.last_blink_at = now
        else:
            return

        if on != self.on:
            self.pin.value(int(on))
            self.on = on
