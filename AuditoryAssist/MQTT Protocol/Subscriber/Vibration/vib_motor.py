import machine
import time

import vib_config as config


class Motor:
    def __init__(self):
        self.in1 = machine.Pin(config.IN1_PIN, machine.Pin.OUT, value=0)
        self.in2 = machine.Pin(config.IN2_PIN, machine.Pin.OUT, value=0)
        self.in3 = machine.Pin(config.IN3_PIN, machine.Pin.OUT, value=0)
        self.in4 = machine.Pin(config.IN4_PIN, machine.Pin.OUT, value=0)
        self._write_in2 = self.in2.value
        self._write_in3 = self.in3.value
        self.timer = None
        self.last_timer_tick = time.ticks_ms()
        self.kind = None
        self.started_at = 0
        self.ends_at = 0
        self.on_ms = 0
        self.cycle_ms = 1
        self.output_on = False

    def start_clock(self):
        timer = None
        try:
            timer = machine.Timer(-1)
            self.last_timer_tick = time.ticks_ms()
            timer.init(
                period=config.MOTOR_TICK_MS,
                mode=machine.Timer.PERIODIC,
                callback=self._clock_tick,
                hard=True,
            )
        except (AttributeError, TypeError, ValueError, OSError, RuntimeError) as error:
            if timer is not None:
                timer.deinit()
            print("진동 제어 타이머 없음. 실행 루프로 제어:", error)
        else:
            self.timer = timer
            print("진동 제어 타이머 시작:", config.MOTOR_TICK_MS, "ms")

    def _drive(self, on):
        if self.output_on == on:
            return
        self._write_in2(1 if on else 0)
        self._write_in3(1 if on else 0)
        self.output_on = on

    def _clock_tick(self, timer):
        # The hard IRQ only reads ticks and updates GPIO with small integers.
        now = time.ticks_ms()
        self.last_timer_tick = now
        self._update(now)

    def _update(self, now):
        if self.kind is None:
            return
        if time.ticks_diff(now, self.ends_at) >= 0:
            self.kind = None
            self._drive(False)
            return
        elapsed = time.ticks_diff(now, self.started_at)
        self._drive(elapsed % self.cycle_ms < self.on_ms)

    def service(self):
        now = time.ticks_ms()
        if self.timer is None:
            self._update(now)
        elif time.ticks_diff(now, self.last_timer_tick) >= config.MOTOR_TIMER_STALL_MS:
            self.close()
            print("진동 타이머 응답 없음. 출력 정지 후 실행 루프로 전환")

    def start(self, kind, duration_ms, on_ms, off_ms):
        irq = machine.disable_irq()
        try:
            now = time.ticks_ms()
            end = time.ticks_add(now, duration_ms)
            fire_active = self.kind == "fire" and time.ticks_diff(now, self.ends_at) < 0
            if fire_active:
                if kind != "fire":
                    return False
                if time.ticks_diff(end, self.ends_at) > 0:
                    self.ends_at = end
                return True
            self.started_at = now
            self.ends_at = end
            self.on_ms = on_ms
            self.cycle_ms = on_ms + off_ms
            self.kind = kind
            self._drive(True)
            return True
        finally:
            machine.enable_irq(irq)

    def stop(self):
        irq = machine.disable_irq()
        try:
            self.kind = None
            self._write_in2(0)
            self._write_in3(0)
            self.output_on = False
        finally:
            machine.enable_irq(irq)

    def close(self):
        self.stop()
        if self.timer is not None:
            self.timer.deinit()
            self.timer = None
