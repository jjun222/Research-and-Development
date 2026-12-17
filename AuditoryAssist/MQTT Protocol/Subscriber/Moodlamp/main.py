import gc
import machine
import sys
import time

import mood_config as config
import mood_runtime as rt

from mood_lamp import Lamp
from mood_wifi import Wifi


# ============================================================
# 내장 LED 초기화
# ============================================================

def open_led():

    try:
        from mood_status_led import StatusLED

        return StatusLED()

    except Exception as error:

        # 내장 LED 초기화 오류가 발생하더라도
        # 기존 무드등 기능은 계속 실행
        print(
            "[LED] unavailable",
            error
        )

        return None


# ============================================================
# 무드등 메인 실행 함수
# ============================================================

def run():

    # --------------------------------------------------------
    # 1. 재부팅 원인 확인
    # --------------------------------------------------------

    cause = rt.reset_cause()

    print(
        "[BOOT] status-1",
        config.DEVICE_ID,
        cause
    )

    print(
        "[LED] pins",
        config.LAYER_PINS,
        "count",
        config.PIXELS_PER_LAYER,
        "limit",
        config.MAX_OUTPUT_LEVEL
    )

    # --------------------------------------------------------
    # 2. NeoPixel 초기화
    # --------------------------------------------------------

    lamp = Lamp()

    # 기존 복구본의 버퍼 확인 함수 사용
    show = getattr(
        rt,
        "show_buffer",
        None
    )

    # 최초 초기 색상 출력
    lamp.render(
        time.ticks_ms()
    )

    if show:
        show(
            lamp,
            "boot"
        )

    # --------------------------------------------------------
    # 3. 부팅 안정화 대기
    # --------------------------------------------------------

    cold = cause in (
        "PWRON_RESET",
        "HARD_RESET",
        "WDT_RESET"
    )

    delay = (
        config.COLD_BOOT_MS
        if cold
        else config.SOFT_BOOT_MS
    )

    print(
        "[BOOT] wait ms",
        delay
    )

    time.sleep_ms(delay)

    # --------------------------------------------------------
    # 4. 부팅 안정화 후 NeoPixel 전체 재출력
    # --------------------------------------------------------

    lamp.last_color = None

    lamp.render(
        time.ticks_ms()
    )

    if show:
        show(
            lamp,
            "after_wait"
        )

    # --------------------------------------------------------
    # 5. 기존 Wi-Fi 및 MQTT 실행 객체 초기화
    # --------------------------------------------------------

    runtime = rt.Runtime(
        lamp,
        Wifi(),
        cause
    )

    # --------------------------------------------------------
    # 6. 내장 LED 상태 표시 초기화
    # --------------------------------------------------------

    led = open_led()

    try:

        # ----------------------------------------------------
        # 7. Watchdog 초기화
        # ----------------------------------------------------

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

        # ----------------------------------------------------
        # 8. MQTT 및 메모리 관리 초기값
        # ----------------------------------------------------

        connection_id = 0

        next_heartbeat = time.ticks_ms()

        next_gc = time.ticks_add(
            next_heartbeat,
            config.GC_MS
        )

        # ====================================================
        # 메인 반복 실행
        # ====================================================

        while True:

            # ------------------------------------------------
            # Watchdog 갱신
            # ------------------------------------------------

            if watchdog is not None:
                watchdog.feed()

            # ------------------------------------------------
            # NeoPixel 현재 출력 상태 갱신
            # ------------------------------------------------

            lamp.render(
                time.ticks_ms()
            )

            # ------------------------------------------------
            # Wi-Fi 연결 및 재연결 관리
            # ------------------------------------------------

            runtime.wifi.service(
                time.ticks_ms()
            )

            # ------------------------------------------------
            # MQTT 연결 및 명령 수신 관리
            # ------------------------------------------------

            runtime.mqtt.service(
                time.ticks_ms()
            )

            now = time.ticks_ms()

            # ------------------------------------------------
            # MQTT 수신 이후 NeoPixel 상태 갱신
            # ------------------------------------------------

            lamp.render(now)

            # ------------------------------------------------
            # MQTT 최초 연결 및 재연결 완료 처리
            # ------------------------------------------------

            if (
                runtime.mqtt.connection_id
                != connection_id
            ):

                connection_id = (
                    runtime.mqtt.connection_id
                )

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

            # ------------------------------------------------
            # MQTT Heartbeat 처리
            # ------------------------------------------------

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

            # ------------------------------------------------
            # Pico 2 W 내장 LED 상태 표시
            # ------------------------------------------------

            if led is not None:

                led.update(runtime)

            # ------------------------------------------------
            # 메모리 정리
            # ------------------------------------------------

            if time.ticks_diff(
                now,
                next_gc
            ) >= 0:

                gc.collect()

                next_gc = time.ticks_add(
                    now,
                    config.GC_MS
                )

            # ------------------------------------------------
            # 기존 메인 루프 실행 주기 유지
            # ------------------------------------------------

            time.sleep_ms(
                config.LOOP_MS
            )

    finally:

        # 프로그램 중지 또는 오류 발생 시
        # 내장 LED 소등
        if led is not None:
            led.close()


# ============================================================
# 프로그램 시작 및 오류 복구
# ============================================================

try:

    run()

except Exception as error:

    # 상세 오류 위치 출력
    sys.print_exception(error)

    time.sleep_ms(1000)

    # Pico 재부팅
    machine.reset()
