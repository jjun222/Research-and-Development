import gc
import machine
import time

import gas_monitor as monitor
import gas_mqtt as mqtt


def main():
    while True:
        try:
            monitor.run_loop()
        except Exception as e:
            print("💥 main loop 예외:", e)
            mqtt.close_mqtt_client()
            gc.collect()
            time.sleep(2)
            machine.reset()


main()
