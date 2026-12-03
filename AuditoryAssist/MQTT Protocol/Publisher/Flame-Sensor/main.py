import machine
import time

from flame_monitor import run


try:
    run()
except Exception as error:
    print("불꽃 센서 실행 오류:", error)
    time.sleep_ms(1000)
    machine.reset()
