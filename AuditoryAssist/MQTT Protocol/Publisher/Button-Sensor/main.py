import machine
import time

from button_monitor import run


try:
    run()
except Exception as error:
    print("초인종 실행 오류:", error)
    time.sleep_ms(1000)
    machine.reset()
