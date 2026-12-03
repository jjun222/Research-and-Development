from array import array

import machine
import time

import button_config as config


def reset_cause():
    cause = machine.reset_cause()
    for name in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET"):
        if getattr(machine, name, None) == cause:
            return name
    return str(cause)


def now_string(seconds=None):
    parts = time.localtime() if seconds is None else time.localtime(seconds)
    return "%04d-%02d-%02d %02d:%02d:%02d" % parts[:6]


def press_timestamp(age_ms):
    time_ns = getattr(time, "time_ns", None)
    if time_ns is not None:
        return now_string((time_ns() - age_ms * 1000000) // 1000000000)
    return now_string(int(time.time()) - age_ms // 1000)


class ButtonInput:
    def __init__(self):
        pin = machine.Pin(config.BUTTON_PIN, machine.Pin.IN, machine.Pin.PULL_UP)
        self.read_pin = pin.value
        self.raw = self.read_pin()
        self.stable_raw = self.raw
        now = time.ticks_ms()
        self.raw_since = now
        self.last_sample_at = now
        self.next_press_at = None

        # One entry marks the boundary between the reader and the writer.
        self.buffer_size = config.MAX_PENDING_BUTTON_EVENTS + 1
        self.press_ticks = array("I", [0] * self.buffer_size)
        self.head = 0
        self.tail = 0
        self.overflow = False
        self.timer = None

    def start(self):
        timer = None
        try:
            timer = machine.Timer(-1)
            timer.init(
                period=config.BUTTON_POLL_MS,
                mode=machine.Timer.PERIODIC,
                callback=self._sample,
                hard=True,
            )
        except (AttributeError, TypeError, ValueError, OSError, RuntimeError) as error:
            if timer is not None:
                timer.deinit()
            print("초인종 입력: 루프 폴링으로 전환", error)
            return
        self.timer = timer
        print("초인종 입력: 타이머 폴링", config.BUTTON_POLL_MS, "ms")

    def stop(self):
        if self.timer is not None:
            self.timer.deinit()
            self.timer = None

    def service(self, now):
        if self.timer is None and time.ticks_diff(now, self.last_sample_at) >= config.BUTTON_POLL_MS:
            self._sample(None)

    def _sample(self, _):
        # Hard timer callback. Only sample GPIO and write into preallocated storage.
        now = time.ticks_ms()
        elapsed = time.ticks_diff(now, self.last_sample_at)
        self.last_sample_at = now
        raw = self.read_pin()

        if self.next_press_at is not None and time.ticks_diff(now, self.next_press_at) >= 0:
            self.next_press_at = None
        if raw != self.raw or elapsed > 3 * config.BUTTON_POLL_MS:
            self.raw = raw
            self.raw_since = now
            return
        if raw == self.stable_raw or time.ticks_diff(now, self.raw_since) < config.BUTTON_STABLE_MS:
            return

        self.stable_raw = raw
        if raw != 0 or self.next_press_at is not None:
            return

        self.next_press_at = time.ticks_add(now, config.BUTTON_EVENT_GAP_MS)
        next_head = (self.head + 1) % self.buffer_size
        if next_head == self.tail:
            self.tail = (self.tail + 1) % self.buffer_size
            self.overflow = True
        self.press_ticks[self.head] = now
        self.head = next_head

    def pop_press(self):
        irq_state = machine.disable_irq()
        try:
            if self.tail == self.head:
                return None
            pressed_at = self.press_ticks[self.tail]
            self.tail = (self.tail + 1) % self.buffer_size
            return pressed_at
        finally:
            machine.enable_irq(irq_state)

    def take_overflow(self):
        irq_state = machine.disable_irq()
        try:
            overflow = self.overflow
            self.overflow = False
            return overflow
        finally:
            machine.enable_irq(irq_state)


class ButtonLed:
    def __init__(self):
        try:
            self.pin = machine.Pin("LED", machine.Pin.OUT)
            self.pin.value(0)
        except (ValueError, OSError):
            self.pin = None
        self.on = False
        self.last_blink_at = time.ticks_ms()
        self.press_until = None

    def flash_press(self, now):
        self.press_until = time.ticks_add(now, config.PRESS_LED_MS)

    def service(self, now):
        if self.pin is None:
            return
        previous = self.on
        if self.press_until is not None:
            self.on = time.ticks_diff(now, self.press_until) < 0
            if not self.on:
                self.press_until = None
                self.last_blink_at = now
        elif time.ticks_diff(now, self.last_blink_at) >= config.IDLE_LED_BLINK_MS:
            self.on = not self.on
            self.last_blink_at = now
        if self.on != previous:
            self.pin.value(int(self.on))
