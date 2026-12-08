import network
import os
import socket
import time
import ujson

if __name__ == "co_wifi":
    import co_config as settings
    import co_device as device
    DEVICE_NAME = "일산화탄소 센서"
elif __name__ == "gas_wifi":
    import gas_config as settings
    import gas_device as device
    DEVICE_NAME = "가스 센서"
else:
    raise ImportError("Save as co_wifi.py or gas_wifi.py")


wlan = None
MQTT_BROKER = ""


def get_ip():
    try:
        if wlan is not None and wlan.isconnected():
            return wlan.ifconfig()[0]
    except Exception:
        pass
    return ""


def load_wifi_config():
    if settings.CONFIG_PATH not in os.listdir():
        return None
    try:
        with open(settings.CONFIG_PATH, "r") as f:
            return ujson.loads(f.read())
    except Exception as e:
        print("⚠️ config load 실패:", e)
        return None


def save_wifi_config(ssid, pw, broker_ip=None):
    cfg = {"ssid": ssid, "password": pw}
    if broker_ip:
        cfg["broker"] = broker_ip
    temp_path = settings.CONFIG_PATH + ".tmp"
    with open(temp_path, "w") as f:
        f.write(ujson.dumps(cfg))
    os.rename(temp_path, settings.CONFIG_PATH)
    print("Wi-Fi 설정 저장 완료")


def reset_wifi_interface():
    global wlan
    try:
        if wlan is None:
            wlan = network.WLAN(network.STA_IF)

        wlan.active(False)
        time.sleep_ms(300)
        wlan.active(True)
        time.sleep_ms(settings.WIFI_POST_RESET_WAIT_MS)
    except Exception as e:
        print("⚠️ Wi-Fi 인터페이스 리셋 실패:", e)


def try_connect_wifi(ssid, pw):
    global wlan

    if not ssid or not pw:
        return False

    network.WLAN(network.AP_IF).active(False)

    if wlan is None:
        wlan = network.WLAN(network.STA_IF)

    try:
        wlan.disconnect()
    except Exception:
        pass

    reset_wifi_interface()

    print("📡 Wi-Fi 연결 시도:", ssid)
    try:
        wlan.connect(ssid, pw)
    except Exception as e:
        print("❌ wlan.connect 실패:", e)
        return False

    attempt = 0
    while not wlan.isconnected() and attempt < settings.WIFI_RETRY_MAX:
        device.feed_wdt()
        attempt += 1
        if attempt == 1 or (attempt % 5 == 0):
            print("📶 Wi-Fi 연결 대기 중...", attempt, "/", settings.WIFI_RETRY_MAX)
        time.sleep_ms(settings.WIFI_RETRY_WAIT_MS)

    if not wlan.isconnected():
        print("❌ Wi-Fi 연결 실패")
        return False

    print("✅ Wi-Fi 연결 완료:", wlan.ifconfig())
    time.sleep_ms(settings.POST_WIFI_CONNECT_SETTLE_MS)
    device.blink_n(3)
    return True


def discover_mqtt_broker(timeout_ms=settings.DISCOVERY_TIMEOUT_MS):
    """
    UDP Discovery로 MQTT Broker IP를 찾는다.
    판단서버가 UDP 30303에서 MQTT_DISCOVER 요청에 응답해야 한다.

    실패해도 예외를 밖으로 던지지 않고 None을 반환한다.
    중앙 서버와 센서 사이에 UDP broadcast가 전달되어야 한다.
    """
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(timeout_ms / 1000)

        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except Exception:
            pass

        s.sendto(b"MQTT_DISCOVER", ("255.255.255.255", settings.DISCOVERY_PORT))
        data, addr = s.recvfrom(512)

        try:
            s.close()
        except Exception:
            pass

        info = ujson.loads(data.decode())
        ip = info.get("ip") or ""
        port = int(info.get("port", 1883))

        if ip:
            print("✅ MQTT Broker discovery 성공:", ip, port, "from", addr)
            return ip

    except Exception as e:
        print("⚠️ MQTT Broker discovery 실패:", e)

    try:
        if s is not None:
            s.close()
    except Exception:
        pass

    return None


def resolve_broker_from_config(cfg=None):
    """
    Broker 결정 순서:
    1. wifi_config.json의 broker
    2. UDP Discovery
    3. DEFAULT_BROKER_IP, 현재는 빈 값
    """
    broker = ""

    try:
        if cfg:
            broker = (cfg.get("broker") or "").strip()
    except Exception:
        broker = ""

    if broker:
        print("📌 config broker 사용:", broker)
        return broker

    discovered = discover_mqtt_broker()
    if discovered:
        return discovered

    if settings.DEFAULT_BROKER_IP:
        print("📌 DEFAULT_BROKER_IP 사용:", settings.DEFAULT_BROKER_IP)
        return settings.DEFAULT_BROKER_IP

    print("⚠️ MQTT Broker를 찾지 못했습니다.")
    return ""


def ensure_mqtt_broker():
    """
    MQTT 연결 직전에 Broker가 비어 있으면 discovery를 다시 시도한다.
    """
    global MQTT_BROKER

    if MQTT_BROKER:
        return True

    MQTT_BROKER = resolve_broker_from_config(load_wifi_config())
    return bool(MQTT_BROKER)


def rediscover_mqtt_broker():
    """
    저장된 broker가 오래되었을 수 있을 때 config broker를 무시하고 discovery만 다시 시도한다.
    """
    global MQTT_BROKER

    discovered = discover_mqtt_broker()
    if discovered:
        MQTT_BROKER = discovered
        return True

    return False


def connect_wifi_from_config():
    global MQTT_BROKER

    cfg = load_wifi_config()
    if cfg:
        ssid = cfg.get("ssid")
        pw = cfg.get("password")
        if ssid and pw and try_connect_wifi(ssid, pw):
            MQTT_BROKER = resolve_broker_from_config(cfg)

            if MQTT_BROKER:
                print("🌐 config로 Wi-Fi 연결 OK, broker =", MQTT_BROKER)
            else:
                print("⚠️ Wi-Fi 연결은 성공했지만 MQTT Broker를 찾지 못했습니다. MQTT 연결 루프에서 재시도합니다.")

            # Wi-Fi가 연결되면 MQTT 연결 루프에서 중앙 서버 검색을 재시도한다.
            return True

    if settings.WIFI_SSID and settings.WIFI_PASSWORD and try_connect_wifi(settings.WIFI_SSID, settings.WIFI_PASSWORD):
        MQTT_BROKER = resolve_broker_from_config(None)

        if MQTT_BROKER:
            print("🌐 기본 설정으로 Wi-Fi 연결 OK, broker =", MQTT_BROKER)
        else:
            print("⚠️ 기본 Wi-Fi 연결은 성공했지만 MQTT Broker를 찾지 못했습니다. MQTT 연결 루프에서 재시도합니다.")

        return True

    return False


def wifi_ensure():
    if wlan is None or (not wlan.isconnected()):
        print("⚠️ Wi-Fi 미연결 감지 → 재연결")
        return connect_wifi_from_config()
    return True


def start_config_portal():
    from wifi_setup import SetupPortal

    network.WLAN(network.STA_IF).active(False)
    ap = network.WLAN(network.AP_IF)
    portal = SetupPortal(ap, save_wifi_config, settings, DEVICE_NAME)
    while True:
        device.feed_wdt()
        portal.service(time.ticks_ms())
        time.sleep_ms(20)


def startup_wifi_or_portal():
    if connect_wifi_from_config():
        return True
    print("⚠️ Wi-Fi 접속 실패 → AP 모드 진입")
    start_config_portal()
    return False
