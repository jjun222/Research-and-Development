import machine
import time

from water_monitor import run


try:
    run()
except Exception as error:
    print("수위 센서 실행 오류:", error)
    time.sleep_ms(1000)
    machine.reset()
