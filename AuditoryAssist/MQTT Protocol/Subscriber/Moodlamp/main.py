import machine
import time

from mood_runtime import run


try:
    run()
except Exception as error:
    print("무드등 실행 오류:", error)
    time.sleep_ms(1000)
    machine.reset()
