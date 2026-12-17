import time
from machine import Pin


# ============================================================
# 내장 LED 동작 시간 설정
# 단위 : ms
# ============================================================

# 연결 대기 중 1초마다 짧게 점멸
WAIT_ON = 200
WAIT_OFF = 800

# 연결 성공 시 0.5초 ON, 0.5초 OFF
HALF = 500

# 서로 다른 점멸 단계 사이 구분 시간
GAP = 600

# 정상 운영 중 LED 점등 시간
HEART_ON = 160

# 정상 운영 중 LED 점멸 주기
HEART_PERIOD = 3000


# ============================================================
# Raspberry Pi Pico 2 W 내장 LED 상태 관리
# ============================================================

class StatusLED:

    def __init__(self):

        # Pico 2 W 내장 LED 초기화
        self.pin = Pin("LED", Pin.OUT)

        self.pin.value(0)

        # 현재 LED 출력 상태
        self.level = 0

        # 현재 동작 모드
        self.mode = None

        # MQTT 연결 세션 번호
        self.session = 0

        # 남은 LED 상태 변경 횟수
        self.left = 0

        # 다음 LED 동작 시간
        self.due = time.ticks_ms()

    # ========================================================
    # 내장 LED 출력
    # ========================================================

    def _set(self, level):

        if level != self.level:
            self.pin.value(level)
            self.level = level

    # ========================================================
    # LED 상태 전환
    # ========================================================

    def _enter(self, mode, now, count=0):

        # 이전 LED 상태 초기화
        self._set(0)

        self.mode = mode

        # 1회 점멸은 ON과 OFF 두 단계로 구성
        self.left = count * 2

        # 성공 표시 이전 구분 시간 적용
        delay = GAP if count else 0

        # 정상 운영 상태에서는 3초 후 첫 점멸
        if mode == "RUN":
            delay = HEART_PERIOD

        self.due = time.ticks_add(
            now,
            delay
        )

        print("[LED]", mode)

    # ========================================================
    # MQTT 연결 상태 처리
    # ========================================================

    def _mqtt_stage(self, now, session):

        self.session = session

        if session:

            # MQTT 연결 및 구독 성공
            # 0.5초 ON / 0.5초 OFF 5회
            self._enter(
                "MQTT_OK",
                now,
                5
            )

        else:

            # MQTT 연결 또는 구독 대기
            self._enter(
                "MQTT_WAIT",
                now
            )

    # ========================================================
    # 외부 호출용 LED 상태 갱신
    # ========================================================

    def update(self, runtime):

        if self.pin is None:
            return

        try:
            self._step(
                time.ticks_ms(),
                runtime
            )

        except Exception as error:

            # 내장 LED 오류가 무드등 전체 기능에
            # 영향을 주지 않도록 상태 표시만 중단
            self.close()

            print(
                "[LED] disabled",
                error
            )

    # ========================================================
    # LED 동작 상태 및 점멸 시간 관리
    # ========================================================

    def _step(self, now, runtime):

        mqtt = runtime.mqtt
        lamp = runtime.lamp

        # MQTT 연결 세션 기본값
        session = 0

        # MQTT 연결 및 구독 승인 완료 여부 확인
        if (
            mqtt.client is not None
            and mqtt.sub_deadline is None
        ):
            session = mqtt.connection_id

        # ----------------------------------------------------
        # 1. Wi-Fi 연결 대기
        # ----------------------------------------------------

        if not runtime.wifi.connected:

            if self.mode != "WIFI_WAIT":

                self._enter(
                    "WIFI_WAIT",
                    now
                )

        # ----------------------------------------------------
        # 2. Wi-Fi 연결 성공
        # ----------------------------------------------------

        elif self.mode in (
            None,
            "WIFI_WAIT"
        ):

            # 0.5초 ON / 0.5초 OFF 3회
            self._enter(
                "WIFI_OK",
                now,
                3
            )

        # ----------------------------------------------------
        # 3. MQTT 연결 및 재연결 상태 확인
        # ----------------------------------------------------

        elif (
            self.mode != "WIFI_OK"
            and self.session != session
        ):

            self._mqtt_stage(
                now,
                session
            )

        # ----------------------------------------------------
        # 4. 무드등 소등 상태 확인
        # ----------------------------------------------------

        # 일반 운영 상태에서 NeoPixel이 소등되거나
        # 출력 색상이 검은색이면 내장 LED 정상 표시 중지
        if (
            self.mode == "RUN"
            and lamp.effect is None
        ):

            if (
                lamp.last_color is None
                or not any(lamp.last_color)
            ):

                self._set(0)

                self.due = time.ticks_add(
                    now,
                    HEART_PERIOD
                )

                return

        # ----------------------------------------------------
        # 5. 다음 LED 동작 시간 확인
        # ----------------------------------------------------

        if time.ticks_diff(
            now,
            self.due
        ) < 0:
            return

        # ----------------------------------------------------
        # 6. Wi-Fi 및 MQTT 연결 성공 표시
        # ----------------------------------------------------

        if self.mode in (
            "WIFI_OK",
            "MQTT_OK"
        ):

            if self.left:

                # 현재 LED 상태 반전
                self._set(
                    1 - self.level
                )

                self.left -= 1

                self.due = time.ticks_add(
                    now,
                    HALF
                )

            elif self.mode == "WIFI_OK":

                # Wi-Fi 성공 3회 점멸 완료
                # 이후 MQTT 연결 상태 확인

                self._mqtt_stage(
                    now,
                    session
                )

            else:

                # MQTT 성공 5회 점멸 완료
                # 정상 운영 상태 진입

                self._enter(
                    "RUN",
                    now
                )

            return

        # ----------------------------------------------------
        # 7. 연결 대기 및 정상 운영 점멸 처리
        # ----------------------------------------------------

        self._set(
            1 - self.level
        )

        if self.mode == "RUN":

            # 정상 운영 중 3초마다 짧게 점멸
            delay = (
                HEART_ON
                if self.level
                else HEART_PERIOD - HEART_ON
            )

        else:

            # Wi-Fi 또는 MQTT 연결 대기 중
            # 1초마다 짧게 점멸
            delay = (
                WAIT_ON
                if self.level
                else WAIT_OFF
            )

        self.due = time.ticks_add(
            now,
            delay
        )

    # ========================================================
    # 내장 LED 종료 처리
    # ========================================================

    def close(self):

        if self.pin is not None:

            try:
                self.pin.value(0)

            except Exception:
                pass

            self.pin = None
