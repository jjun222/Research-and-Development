#!/usr/bin/env python3
import json
import os
import subprocess
import time
from http.server import HTTPServer

from wifi_portal_ui import WifiSetupHandler, save_wifi_config


CONFIG_PATH = "/home/mqtt/MQTTpr/wifi_config.json"

NM_READY_TIMEOUT = 45
SSID_WAIT_TIMEOUT = 120
CONNECT_RETRIES = 3
CONNECT_WAIT_EACH = 25
SCAN_INTERVAL = 5

AP_SSID = "MQTTBroker_Setup"
AP_PW = "12345678"
WIFI_IFACE = "wlan0"
HTTP_PORT = 80


def run(cmd):
    """subprocess.run 래퍼 (로그 출력용)"""
    print("+", " ".join(cmd))
    return subprocess.run(cmd, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True)


def wait_nmcli_ready(timeout_sec=NM_READY_TIMEOUT):
    start = time.time()
    while time.time() - start < timeout_sec:
        res = run(["nmcli", "-t", "-f", "RUNNING", "general"])
        out = (res.stdout or "").strip().lower()
        if out == "running":
            print("✅ NetworkManager RUNNING")
            return True
        print("⏳ NetworkManager 대기 중...")
        time.sleep(2)

    print("⚠️ NetworkManager 가 준비되지 않았지만 계속 진행합니다.")
    return False


def is_wifi_connected():
    res = run(["nmcli", "-t", "-f", "DEVICE,STATE,CONNECTION", "device"])
    out = res.stdout or ""
    print("nmcli device 상태:\n", out)
    for line in out.splitlines():
        parts = line.split(":")
        if len(parts) >= 2 and parts[0] == WIFI_IFACE:
            state = parts[1]
            if state.startswith("connected"):
                print("✅ wlan0 상태: connected")
                return True

    print("❌ wlan0 상태: connected 아님")
    return False


def wait_for_ssid(target_ssid, timeout_sec=SSID_WAIT_TIMEOUT):
    start = time.time()
    while time.time() - start < timeout_sec:
        run(["nmcli", "dev", "wifi", "rescan", "ifname", WIFI_IFACE])
        res = run(["nmcli", "-t", "-f", "SSID", "dev", "wifi", "list", "ifname", WIFI_IFACE])
        ssids = {line.strip() for line in (res.stdout or "").splitlines() if line.strip()}

        if target_ssid in ssids:
            print(f"✅ SSID 발견: {target_ssid}")
            return True

        elapsed = int(time.time() - start)
        print(f"⏳ SSID 스캔 대기 중... {elapsed}/{timeout_sec}초")
        time.sleep(SCAN_INTERVAL)

    print(f"❌ SSID 미발견(타임아웃): {target_ssid}")
    return False


def load_config():
    if not os.path.exists(CONFIG_PATH):
        print("⚠️ wifi_config.json 없음")
        return None

    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as file:
            cfg = json.load(file)
        ssid = (cfg.get("ssid") or "").strip()
        password = (cfg.get("password") or "").strip()
        if not ssid or not password:
            print("⚠️ config에 ssid/password 값이 비어 있음")
            return None
        print(f"📄 config 읽음: ssid={ssid}")
        return {"ssid": ssid, "password": password}
    except Exception as error:
        print("❌ config 읽기 오류:", error)
        return None


def try_connect_wifi_from_config():
    cfg = load_config()
    if not cfg:
        return False

    ssid = cfg["ssid"]
    password = cfg["password"]

    wait_nmcli_ready()
    run(["nmcli", "radio", "wifi", "on"])

    print(f"🔎 SSID 스캔 대기 시작: {ssid} (최대 {SSID_WAIT_TIMEOUT}초)")
    if not wait_for_ssid(ssid, timeout_sec=SSID_WAIT_TIMEOUT):
        print("❌ SSID가 안 보여서 연결 시도 불가 → AP 모드로 전환 예정")
        return False

    for attempt in range(1, CONNECT_RETRIES + 1):
        print(f"📡 Wi-Fi 연결 시도 {attempt}/{CONNECT_RETRIES}: SSID={ssid}")
        res = run([
            "nmcli", "dev", "wifi", "connect", ssid,
            "password", password,
            "ifname", WIFI_IFACE,
        ])
        print(res.stdout)

        waited = 0
        while waited < CONNECT_WAIT_EACH:
            if is_wifi_connected():
                print("✅ Wi-Fi 연결 성공 (config 기반)")
                return True
            time.sleep(SCAN_INTERVAL)
            waited += SCAN_INTERVAL
            print(f"⏳ Wi-Fi 연결 확인 대기 중... {waited}/{CONNECT_WAIT_EACH}초")

        run(["nmcli", "dev", "wifi", "rescan", "ifname", WIFI_IFACE])

    print("❌ Wi-Fi 연결 실패 (재시도 소진) → AP 모드로 전환 예정")
    return False


def start_hotspot():
    print("⚠️ Wi-Fi 연결 실패 → AP(핫스팟) 모드로 전환")

    wait_nmcli_ready()
    run(["nmcli", "radio", "wifi", "on"])

    res = run([
        "nmcli", "dev", "wifi", "hotspot",
        "ifname", WIFI_IFACE,
        "ssid", AP_SSID,
        "password", AP_PW,
    ])
    print(res.stdout)
    print("📶 AP SSID =", AP_SSID)
    print("📌 폰/노트북에서 이 AP에 접속한 뒤, 브라우저에서 http://10.42.0.1 접속")
    print(f"🔗 웹 포털 포트: {HTTP_PORT}")


class WifiConfigHandler(WifiSetupHandler):
    device_name = "중앙 서버 (MQTT)"
    instructions = "센서와 출력 장치를 연결할 Wi-Fi의 이름과 비밀번호를 입력해 주세요."

    def save_credentials(self, ssid, password):
        save_wifi_config(CONFIG_PATH, ssid, password)
        print("Wi-Fi 설정 저장 완료")

    def after_save(self):
        print("3초 후 서버를 다시 시작합니다.")
        os.system("sleep 3 && reboot &")


def run_config_portal():
    start_hotspot()
    server_addr = ("0.0.0.0", HTTP_PORT)
    httpd = HTTPServer(server_addr, WifiConfigHandler)
    print(f"🌐 설정 포털 시작: http://0.0.0.0:{HTTP_PORT}")
    httpd.serve_forever()


def main():
    if try_connect_wifi_from_config():
        return

    run_config_portal()


if __name__ == "__main__":
    main()
