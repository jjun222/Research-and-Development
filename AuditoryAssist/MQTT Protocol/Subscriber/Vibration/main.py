import machine
import time

from vib_runtime import run


try:
    run()
except KeyboardInterrupt:
    print("진동 장치 실행 중지")
except Exception as error:
    print("진동 장치 실행 오류:", error)
    time.sleep_ms(1000)
    machine.reset()
