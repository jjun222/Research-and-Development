import gc
import machine
import time

import gas_config as settings


gas_sensor = machine.ADC(settings.GAS_SENSOR_PIN)
led = machine.Pin(settings.LED_PIN, machine.Pin.OUT)

try:
    onboard_led = machine.Pin("LED", machine.Pin.OUT)
except Exception:
    onboard_led = None

wdt = None
BOOT_TICKS_MS = time.ticks_ms()
filter_history = []


def now_str():
    return "%04d-%02d-%02d %02d:%02d:%02d" % time.localtime()[:6]


def uptime_ms():
    return time.ticks_diff(time.ticks_ms(), BOOT_TICKS_MS)


def reset_cause_name():
    cause = machine.reset_cause()
    mapping = {}
    for name in ("PWRON_RESET", "HARD_RESET", "WDT_RESET", "DEEPSLEEP_RESET", "SOFT_RESET"):
        if hasattr(machine, name):
            mapping[getattr(machine, name)] = name
    return mapping.get(cause, str(cause))


def get_boot_settle_ms():
    cause = reset_cause_name()
    if cause in ("PWRON_RESET", "HARD_RESET", "WDT_RESET"):
        return settings.COLD_BOOT_SETTLE_MS
    return settings.SOFT_BOOT_SETTLE_MS


def pre_boot_stabilize():
    wait_ms = get_boot_settle_ms()
    if wait_ms <= 0:
        return

    print("⏳ 초기 전원 안정화 대기:", wait_ms // 1000, "초")
    end_ms = time.ticks_add(time.ticks_ms(), wait_ms)
    last_log_sec = -1

    while time.ticks_diff(end_ms, time.ticks_ms()) > 0:
        remain_ms = time.ticks_diff(end_ms, time.ticks_ms())
        remain_sec = max(0, remain_ms // 1000)
        if remain_sec != last_log_sec:
            print("⏳ 부팅 안정화 중... 남은 시간:", remain_sec, "초")
            last_log_sec = remain_sec
        time.sleep_ms(250)


def set_led(v):
    val = 1 if v else 0
    led.value(val)
    if onboard_led is not None:
        onboard_led.value(val)


def blink_once(on_ms=80, off_ms=80):
    set_led(True)
    time.sleep_ms(on_ms)
    set_led(False)
    time.sleep_ms(off_ms)


def blink_n(n, on_ms=80, off_ms=80):
    for _ in range(n):
        blink_once(on_ms, off_ms)


def start_watchdog():
    global wdt
    try:
        wdt = machine.WDT(timeout=settings.WDT_TIMEOUT_MS)
        print("🛡️ WDT 시작:", settings.WDT_TIMEOUT_MS, "ms")
    except Exception as e:
        wdt = None
        print("⚠️ WDT 시작 실패:", e)


def feed_wdt():
    try:
        if wdt is not None:
            wdt.feed()
    except Exception:
        pass


def maybe_gc(last_gc_ms):
    now = time.ticks_ms()
    if time.ticks_diff(now, last_gc_ms) >= settings.GC_INTERVAL_MS:
        gc.collect()
        return now
    return last_gc_ms


def short_gap(ms=settings.PUBLISH_GAP_MS):
    feed_wdt()
    gc.collect()
    time.sleep_ms(ms)
    feed_wdt()


def read_median_sample():
    vals = []
    for _ in range(settings.FILTER_SAMPLES):
        feed_wdt()
        vals.append(gas_sensor.read_u16())
        time.sleep_ms(settings.FILTER_DELAY_MS)
    vals.sort()
    return vals[len(vals) // 2]


def read_filtered_adc():
    raw = gas_sensor.read_u16()
    median_v = read_median_sample()

    if not settings.FAULT_MIN_VALID < median_v < settings.FAULT_MAX_VALID:
        # 포화·범위 밖 값이 이후 정상 샘플의 평균에 섞이지 않게 한다.
        filter_history.clear()
        return raw, median_v, median_v

    filter_history.append(median_v)
    if len(filter_history) > settings.AVG_WINDOW:
        filter_history.pop(0)

    avg_v = sum(filter_history) // len(filter_history)
    return raw, median_v, avg_v
