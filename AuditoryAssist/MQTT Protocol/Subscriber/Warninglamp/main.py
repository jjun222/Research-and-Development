import machine
import time

try:
    from beacon_runtime import run

    run()
except KeyboardInterrupt:
    print("경광등 실행 중지")
except ImportError as error:
    print("경광등 파일 또는 라이브러리 누락:", error)
except Exception as error:
    print("경광등 실행 오류:", error)
    time.sleep_ms(1000)
    machine.reset()
