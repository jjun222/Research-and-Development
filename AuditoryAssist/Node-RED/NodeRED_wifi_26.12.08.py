#!/usr/bin/env python3
import json
import os
import subprocess
import threading
import time
from http.server import HTTPServer

from wifi_portal_ui import WifiSetupHandler, save_wifi_config


CONFIG_PATH = "/opt/nodered_wifi_portal/wifi_config.json"

AP_SSID = "NodeRED-Setup"
AP_PASSWORD = "123456789"
WIFI_IFACE = "wlan0"
HTTP_PORT = 80

NM_READY_TIMEOUT = 45
SSID_WAIT_TIMEOUT = 120
CONNECT_RETRIES = 3
CONNECT_WAIT_EACH = 25
SCAN_INTERVAL = 5

HOTSPOT_CONN_NAME = "NodeRED-Hotspot"


def run_cmd(cmd, check=False):
    """nmcli 명령을 실행하고, 비밀번호를 제거한 출력만 기록한다."""
    safe_cmd = list(cmd)
    secrets = set()
    for index, arg in enumerate(cmd[:-1]):
        if arg == "password":
            secret = cmd[index + 1]
            if secret:
                secrets.add(secret)
                safe_cmd[index + 1] = "***"

    def redact(message):
        for secret in sorted(secrets, key=len, reverse=True):
            message = message.replace(secret, "***")
        return message

    print("[CMD]", redact(" ".join(safe_cmd)))
    try:
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=check,
        )
        if result.stdout:
            print("[OUT]", redact(result.stdout.strip()))
        if result.stderr:
            print("[ERR]", redact(result.stderr.strip()))
        return result
    except subprocess.CalledProcessError as error:
        print("[ERR] 명령 실행 실패 (returncode={})".format(error.returncode))
        return None
    except Exception as error:
        print("[ERR] run_cmd 예외:", redact(str(error)))
        return None


def wait_nm_ready(timeout_sec=NM_READY_TIMEOUT):
    start = time.time()
    while time.time() - start < timeout_sec:
        res = run_cmd(["nmcli", "-t", "-f", "RUNNING", "general"])
        out = (res.stdout or "").strip().lower() if res else ""
        if out == "running":
            print("✅ NetworkManager RUNNING")
            return True
        print("⏳ NetworkManager 대기 중...")
        time.sleep(2)

    print("⚠️ NetworkManager 준비 타임아웃. 계속 진행합니다.")
    return False


def get_wifi_state_and_conn():
    result = run_cmd(["nmcli", "-t", "-f", "DEVICE,STATE,CONNECTION", "dev"])
    if not result or not result.stdout:
        return None, None

    for line in result.stdout.strip().splitlines():
        parts = line.split(":")
        if len(parts) < 2:
            continue
        dev = parts[0]
        state = parts[1]
        conn = parts[2] if len(parts) >= 3 else ""
        if dev == WIFI_IFACE:
            return state.strip(), (conn or "").strip()

    return None, None


def is_wifi_connected():
    state, conn = get_wifi_state_and_conn()
    if not state:
        return False

    if not state.startswith("connected"):
        return False

    if conn in ("Hotspot", HOTSPOT_CONN_NAME) or conn == AP_SSID:
        return False

    return True


def wait_for_ssid(target_ssid, timeout_sec=SSID_WAIT_TIMEOUT):
    start = time.time()
    while time.time() - start < timeout_sec:
        run_cmd(["nmcli", "dev", "wifi", "rescan", "ifname", WIFI_IFACE])
        res = run_cmd(["nmcli", "-t", "-f", "SSID", "dev", "wifi", "list", "ifname", WIFI_IFACE])

        ssids = set()
        if res and res.stdout:
            for line in res.stdout.splitlines():
                ssid = line.strip()
                if ssid:
                    ssids.add(ssid)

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
        return None

    try:
        with open(CONFIG_PATH, "r") as file:
            return json.load(file)
    except Exception as error:
        print("⚠️ wifi_config.json 로드 실패:", error)
        return None


def try_connect_from_config(timeout_sec=CONNECT_WAIT_EACH):
    wait_nm_ready()

    if is_wifi_connected():
        print("✅ 이미 Wi-Fi 연결 상태입니다.")
        return True

    cfg = load_config()
    if not cfg:
        print("⚠️ wifi_config.json 없음 또는 파싱 실패")
        return False

    ssid = cfg.get("ssid", "").strip()
    password = cfg.get("password", "").strip()
    if not ssid or not password:
        print("⚠️ config에 ssid/password 없음")
        return False

    run_cmd(["nmcli", "radio", "wifi", "on"])
    stop_ap()

    print(f"🔎 SSID 스캔 대기 시작: {ssid} (최대 {SSID_WAIT_TIMEOUT}초)")
    if not wait_for_ssid(ssid, timeout_sec=SSID_WAIT_TIMEOUT):
        print("❌ SSID가 안 보여서 연결 시도 불가")
        return False

    for attempt in range(1, CONNECT_RETRIES + 1):
        print(f"📡 Wi-Fi 연결 시도 {attempt}/{CONNECT_RETRIES} → SSID='{ssid}'")
        run_cmd(["nmcli", "dev", "disconnect", WIFI_IFACE])

        res = run_cmd([
            "nmcli", "dev", "wifi", "connect", ssid,
            "password", password,
            "ifname", WIFI_IFACE,
        ])

        start = time.time()
        while time.time() - start < timeout_sec:
            if is_wifi_connected():
                print("✅ Wi-Fi 연결 성공")
                return True
            time.sleep(SCAN_INTERVAL)

        run_cmd(["nmcli", "dev", "wifi", "rescan", "ifname", WIFI_IFACE])

        if res and res.returncode != 0:
            print("❌ nmcli connect 실패(returncode != 0). 다음 재시도 진행...")

    print("❌ Wi-Fi 연결 실패 (재시도 소진)")
    return False


def start_ap():
    wait_nm_ready()

    print("📶 AP 모드 시작 시도...")
    run_cmd(["nmcli", "dev", "disconnect", WIFI_IFACE])
    run_cmd(["nmcli", "radio", "wifi", "on"])
    run_cmd([
        "nmcli", "dev", "wifi", "hotspot",
        "ifname", WIFI_IFACE,
        "con-name", HOTSPOT_CONN_NAME,
        "ssid", AP_SSID,
        "password", AP_PASSWORD,
    ])

    print("📶 AP 모드 시작 완료 (SSID: {})".format(AP_SSID))
    print("➡ 폰/노트북에서 Wi-Fi '{}' 접속 후, 브라우저에서 http://10.42.0.1 열기".format(AP_SSID))


def stop_ap():
    print("📶 AP 모드 종료 시도...")
    run_cmd(["nmcli", "connection", "down", HOTSPOT_CONN_NAME])
    run_cmd(["nmcli", "connection", "down", "Hotspot"])


class WifiPortalHandler(WifiSetupHandler):
    device_name = "Node-RED 서버"
    instructions = "중앙 서버가 연결된 네트워크의 Wi-Fi 이름과 비밀번호를 입력해 주세요."

    def save_credentials(self, ssid, password):
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        save_wifi_config(CONFIG_PATH, ssid, password)
        print("Wi-Fi 설정 저장 완료")

    def after_save(self):
        def reboot_later():
            time.sleep(3)
            stop_ap()
            os.system("reboot")

        threading.Thread(target=reboot_later, daemon=True).start()


def run_portal_server():
    server = HTTPServer(("0.0.0.0", HTTP_PORT), WifiPortalHandler)
    print(f"🌐 Wi-Fi 설정 포털 실행 중: 0.0.0.0:{HTTP_PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def main():
    if try_connect_from_config():
        print("✅ Wi-Fi 연결 OK, 포털 모드로 가지 않고 종료합니다.")
        return

    start_ap()
    run_portal_server()


if __name__ == "__main__":
    main()
