import errno
import network
import os
import time
import ujson

import button_config as config
from button_portal import SetupPortal


def save_wifi_config(ssid, password, broker=None):
    if not isinstance(ssid, str) or not ssid or not isinstance(password, str) or not password:
        raise ValueError("SSID와 비밀번호를 확인하세요")
    data = {"ssid": ssid, "password": password}
    if broker:
        data["broker"] = broker
    temp_path = config.CONFIG_PATH + ".tmp"
    with open(temp_path, "w") as file:
        file.write(ujson.dumps(data))
    os.rename(temp_path, config.CONFIG_PATH)
    print("Wi-Fi 설정 저장 완료")


def load_wifi_config():
    try:
        with open(config.CONFIG_PATH, "r") as file:
            data = ujson.loads(file.read())
    except OSError as error:
        if not error.args or error.args[0] != errno.ENOENT:
            print("Wi-Fi 설정 파일 읽기 실패:", error)
        return None
    except ValueError:
        print("Wi-Fi 설정 파일 JSON 오류")
        return None

    if isinstance(data, dict):
        ssid = data.get("ssid")
        password = data.get("password")
        if isinstance(ssid, str) and ssid and isinstance(password, str) and password:
            return data
    print("Wi-Fi 설정 파일의 SSID 또는 비밀번호 항목을 확인하세요")
    return None


class Wifi:
    def __init__(self):
        self.station = network.WLAN(network.STA_IF)
        self.ap = network.WLAN(network.AP_IF)
        self.ap.active(False)
        self.station.active(False)
        self.options = []
        saved = load_wifi_config()
        if saved:
            self.options.append(saved)
        if config.WIFI_SSID and config.WIFI_PASSWORD:
            self.options.append({"ssid": config.WIFI_SSID, "password": config.WIFI_PASSWORD})

        self.portal = None
        self.ready_at = time.ticks_ms()
        self.join_deadline = None
        self.radio_ready = False
        self.connected = False
        self.ever_connected = False
        self.option_index = 0

    def broker_hint(self):
        if self.connected:
            broker = self.options[self.option_index].get("broker")
            if isinstance(broker, str) and broker.strip():
                return broker.strip(), config.MQTT_PORT
        return None

    def service(self, now):
        if self.portal is not None:
            self.portal.service(now)
            return
        if not self.options:
            self.start_portal()
            return

        if self.station.isconnected():
            if not self.connected:
                print("Wi-Fi 연결 완료:", self.station.ifconfig()[0])
                self.connected = True
                self.ever_connected = True
                self.join_deadline = None
            return

        if self.connected:
            print("Wi-Fi 연결 끊김")
            self.connected = False
            self.ready_at = now

        if self.join_deadline is not None:
            status = self.station.status()
            wrong_password = status == getattr(network, "STAT_WRONG_PASSWORD", -999)
            if not wrong_password and time.ticks_diff(now, self.join_deadline) < 0:
                return
            print("Wi-Fi 연결 실패. WLAN.status():", status)
            self.next_option(now)
            return

        if time.ticks_diff(now, self.ready_at) < 0:
            return

        if not self.radio_ready:
            self.station.active(True)
            self.radio_ready = True
            self.ready_at = time.ticks_add(now, config.WIFI_RADIO_SETTLE_MS)
            return

        selected = self.options[self.option_index]
        print("Wi-Fi 연결 시도")
        try:
            self.station.connect(selected["ssid"], selected["password"])
        except (OSError, ValueError) as error:
            print("Wi-Fi 연결 요청 실패:", error)
            self.next_option(now)
            return
        self.join_deadline = time.ticks_add(time.ticks_ms(), config.WIFI_JOIN_TIMEOUT_MS)

    def next_option(self, now):
        self.station.active(False)
        self.radio_ready = False
        self.join_deadline = None
        self.option_index += 1
        if self.option_index == len(self.options):
            self.option_index = 0
            if not self.ever_connected:
                self.start_portal()
                return
        self.ready_at = time.ticks_add(now, config.WIFI_RETRY_MS)

    def start_portal(self):
        self.station.active(False)
        self.portal = SetupPortal(self.ap, save_wifi_config)
