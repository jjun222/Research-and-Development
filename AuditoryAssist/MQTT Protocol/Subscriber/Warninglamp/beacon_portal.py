import sys
import time

import beacon_config as config
from wifi_setup import SetupPortal as WifiSetupPortal


class SetupPortal(WifiSetupPortal):
    def __init__(self, ap, save_config):
        super().__init__(ap, save_config, config, "경광등")
        print("[Beacon AP] HTTP 서버 준비:", ap.ifconfig()[0], "port 80")

    def handle(self, client):
        started = time.ticks_ms()
        print("[Beacon AP] HTTP 요청 처리 시작")
        try:
            super().handle(client)
        except OSError as error:
            elapsed = time.ticks_diff(time.ticks_ms(), started)
            print("[Beacon AP] HTTP 소켓 오류:", error, "| 경과 ms:", elapsed)
            raise
        except Exception as error:
            print("[Beacon AP] HTTP 처리 예외")
            sys.print_exception(error)
            raise
        else:
            elapsed = time.ticks_diff(time.ticks_ms(), started)
            print("[Beacon AP] HTTP 요청 처리 종료 | 경과 ms:", elapsed)
