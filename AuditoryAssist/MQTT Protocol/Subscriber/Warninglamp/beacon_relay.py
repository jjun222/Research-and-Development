import machine
import time

import beacon_config as config


class Relay:
    def __init__(self):
        self.on_level = int(config.RELAY_ACTIVE_HIGH)
        self.off_level = 1 - self.on_level
        pin = machine.Pin(config.RELAY_CTRL_PIN, machine.Pin.OUT, value=self.off_level)
        self.write_level = pin.value
        self.output_on = False
        self.active = False
        self.started_at = 0
        self.ends_at = 0
        self.on_ms = 0
        self.period_ms = 1
        self.timer = None
        self.last_tick = time.ticks_ms()

    def set_output(self, on):
        if on != self.output_on:
            self.write_level(self.on_level if on else self.off_level)
            self.output_on = on

    def update(self, now):
        if not self.active:
            return
        if time.ticks_diff(now, self.ends_at) >= 0:
            self.active = False
            self.set_output(False)
            return
        elapsed = time.ticks_diff(now, self.started_at)
        self.set_output(elapsed % self.period_ms < self.on_ms)

    def tick(self, timer):
        # Only update the GPIO and small integer timer state in the IRQ.
        now = time.ticks_ms()
        self.last_tick = now
        self.update(now)

    def start_clock(self):
        timer = None
        try:
            timer = machine.Timer(-1)
            self.last_tick = time.ticks_ms()
            timer.init(period=config.TIMER_TICK_MS, mode=machine.Timer.PERIODIC,
                       callback=self.tick, hard=True)
        except (AttributeError, TypeError, ValueError, OSError, RuntimeError) as error:
            if timer is not None:
                timer.deinit()
            print("경광등 타이머 없음. 실행 루프로 제어:", error)
        else:
            self.timer = timer
            print("경광등 타이머 시작:", config.TIMER_TICK_MS, "ms")

    def start(self, duration_ms, on_ms, off_ms):
        irq = machine.disable_irq()
        try:
            self.started_at = time.ticks_ms()
            self.ends_at = time.ticks_add(self.started_at, duration_ms)
            self.on_ms = on_ms
            self.period_ms = on_ms + off_ms
            self.active = True
            self.set_output(True)
        finally:
            machine.enable_irq(irq)

    def stop(self):
        irq = machine.disable_irq()
        try:
            self.active = False
            self.write_level(self.off_level)
            self.output_on = False
        finally:
            machine.enable_irq(irq)

    def service(self):
        now = time.ticks_ms()
        if self.timer is None:
            self.update(now)
        elif time.ticks_diff(now, self.last_tick) >= config.TIMER_STALL_MS:
            self.close()
            print("경광등 타이머 응답 없음. 출력 정지 후 실행 루프로 전환")

    def close(self):
        self.stop()
        if self.timer is not None:
            self.timer.deinit()
            self.timer = None
