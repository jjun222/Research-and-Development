#!/usr/bin/env python3
import json
import subprocess
import time
from http.server import HTTPServer
from pathlib import Path

from wifi_portal_ui import WifiSetupHandler, save_wifi_config


CONFIG_PATH = Path("/opt/nodered_wifi_portal/wifi_config.json")
WIFI_IFACE = "wlan0"
AP_SSID = "NodeRED-Setup"
AP_PASSWORD = "123456789"
AP_PROFILE = "NodeRED-Hotspot"
AP_IP = "10.42.0.1"
HTTP_PORT = 80

OFFLINE_SECONDS = 60
CHECK_SECONDS = 3
RETRY_SECONDS = 15


def nmcli(*args, wait=3, timeout=4, report=False, secret=""):
    label = " ".join(args[:3])
    try:
        result = subprocess.run(
            ["/usr/bin/nmcli", "--wait", str(wait), "--escape", "no", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        if report:
            print(f"nmcli 실패 ({label}): {type(error).__name__}")
        return None

    if result.returncode == 0:
        return result.stdout.rstrip("\n")

    if report:
        message = result.stderr.strip() or result.stdout.strip()
        if secret:
            message = message.replace(secret, "***")
        print(f"nmcli 실패 ({label}, 코드 {result.returncode}): {message}")
    return None


def wifi_snapshot():
    state_text = nmcli("-g", "GENERAL.STATE", "device", "show", WIFI_IFACE)
    state = (state_text or "").partition(" ")[0]
    if state != "100":
        return state, "", "", ""

    rows = nmcli("-t", "-f", "UUID,DEVICE", "connection", "show", "--active")
    for row in (rows or "").splitlines():
        uuid, _, device = row.partition(":")
        if device != WIFI_IFACE:
            continue

        mode = nmcli("-g", "802-11-wireless.mode", "connection", "show", "uuid", uuid)
        addresses = nmcli("-g", "IP4.ADDRESS", "device", "show", WIFI_IFACE)
        address = (addresses or "").partition("\n")[0].partition("/")[0]
        if not address or address == "--":
            return state, "", "", ""

        if mode == "ap":
            profile = nmcli("-g", "connection.id", "connection", "show", "uuid", uuid)
            return state, mode, profile, address

        if mode in ("infrastructure", "", "--"):
            return state, "infrastructure", "", address

    return state, "", "", ""


def load_credentials():
    try:
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        ssid = config["ssid"]
        password = config["password"]
        if isinstance(ssid, str) and ssid and isinstance(password, str) and password:
            return ssid, password
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        pass

    print("저장된 Wi-Fi 설정을 읽을 수 없습니다.")
    return None


def request_reconnect(state, deadline):
    # NetworkManager가 연결 중이면 진행 중인 시도를 기다린다.
    if state in ("40", "50", "60", "70", "80", "90"):
        return

    remaining = deadline - time.monotonic()
    if remaining <= 3:
        return

    credentials = load_credentials()
    if credentials is None:
        # 포털 설정이 없으면 Ubuntu에 저장된 프로필의 자동 연결을 허용한다.
        nmcli("device", "set", WIFI_IFACE, "autoconnect", "yes", timeout=min(4, remaining))
        return

    ssid, password = credentials
    wait = min(8, int(remaining) - 1)
    print(f"저장된 Wi-Fi 재연결 시도: {ssid}")
    nmcli(
        "device", "wifi", "connect", ssid, "password", password, "ifname", WIFI_IFACE,
        wait=wait, timeout=min(remaining, wait + 1), report=True, secret=password,
    )


def wait_until_setup():
    disconnected_at = None
    next_retry_at = 0.0
    print("Node-RED Wi-Fi 감시 시작")

    while True:
        state, mode, profile, address = wifi_snapshot()
        now = time.monotonic()

        if mode == "ap" and profile == AP_PROFILE:
            return address

        if mode == "infrastructure":
            if disconnected_at is not None:
                print(f"Wi-Fi 연결 복구: {address}")
            disconnected_at = None
            time.sleep(CHECK_SECONDS)
            continue

        if disconnected_at is None:
            disconnected_at = now
            next_retry_at = now
            print(f"Wi-Fi 미연결. {OFFLINE_SECONDS}초 동안 연결을 기다립니다.")

        deadline = disconnected_at + OFFLINE_SECONDS
        if now >= deadline:
            print(f"Wi-Fi {OFFLINE_SECONDS}초 미연결. 설정용 AP를 시작합니다.")
            return None

        if now >= next_retry_at:
            next_retry_at = now + RETRY_SECONDS
            request_reconnect(state, deadline)

        time.sleep(max(0.0, min(CHECK_SECONDS, deadline - time.monotonic())))


def start_hotspot():
    if nmcli("radio", "wifi", "on", report=True) is None:
        raise RuntimeError("Wi-Fi 라디오를 켜지 못했습니다.")

    settings = (
        "connection.autoconnect", "no",
        "802-11-wireless.mode", "ap",
        "802-11-wireless-security.key-mgmt", "wpa-psk",
        "802-11-wireless-security.psk", AP_PASSWORD,
        "ipv4.method", "shared",
        "ipv4.addresses", f"{AP_IP}/24",
        "ipv6.method", "disabled",
    )

    if nmcli("connection", "show", "id", AP_PROFILE) is None:
        result = nmcli(
            "connection", "add", "type", "wifi", "ifname", WIFI_IFACE,
            "con-name", AP_PROFILE, "ssid", AP_SSID, *settings,
            report=True, secret=AP_PASSWORD,
        )
    else:
        result = nmcli(
            "connection", "modify", "id", AP_PROFILE,
            "802-11-wireless.ssid", AP_SSID, *settings,
            report=True, secret=AP_PASSWORD,
        )

    if result is None:
        raise RuntimeError("설정용 AP 프로필을 저장하지 못했습니다.")

    result = nmcli(
        "connection", "up", "id", AP_PROFILE, "ifname", WIFI_IFACE,
        wait=20, timeout=22, report=True,
    )
    if result is None:
        raise RuntimeError("설정용 AP를 시작하지 못했습니다. nmcli 로그를 확인하세요.")

    _, mode, profile, address = wifi_snapshot()
    if mode != "ap" or profile != AP_PROFILE or not address:
        raise RuntimeError("설정용 AP의 이름 또는 IPv4 주소를 확인하지 못했습니다.")
    return address


class WifiPortalHandler(WifiSetupHandler):
    device_name = "Node-RED 서버"
    instructions = "중앙 서버가 연결된 네트워크의 Wi-Fi 이름과 비밀번호를 입력해 주세요."

    def save_credentials(self, ssid, password):
        save_wifi_config(CONFIG_PATH, ssid, password)
        print("Wi-Fi 설정 저장 완료")


def run_portal(address):
    with HTTPServer((address, HTTP_PORT), WifiPortalHandler) as server:
        server.saved = False
        print(f"설정용 AP {AP_SSID} 시작 완료. http://{address}/")
        while not server.saved:
            server.handle_request()

    print("3초 후 서버를 다시 시작합니다.")
    time.sleep(3)
    subprocess.run(["/usr/bin/systemctl", "reboot"], check=True)


def main():
    nmcli("radio", "wifi", "on", report=True)
    address = wait_until_setup()
    if address is None:
        address = start_hotspot()
    run_portal(address)


if __name__ == "__main__":
    main()
