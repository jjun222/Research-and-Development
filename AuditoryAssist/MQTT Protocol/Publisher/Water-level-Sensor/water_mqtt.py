import select
import socket
import time
import ujson

from simple import MQTTClient, MQTTException

import water_config as config


def broadcast_addresses(station):
    ip, mask = station.ifconfig()[:2]
    octets = zip(ip.split("."), mask.split("."))
    subnet = ".".join(str(int(ip_byte) | (255 ^ int(mask_byte))) for ip_byte, mask_byte in octets)
    return ("255.255.255.255",) if subnet == "255.255.255.255" else ("255.255.255.255", subnet)


class Mqtt:
    def __init__(self, wifi):
        self.wifi = wifi
        self.client = None
        self.connection_id = 0
        self.address = None
        self.discovery = None
        self.discovery_poll = None
        self.discovery_until = None
        self.ready_at = time.ticks_ms()
        self.next_ping = None
        self.use_hint = True

    def close_client(self):
        if self.client is not None:
            sock = self.client.sock
            self.client = None
            if sock is not None:
                sock.close()

    def close_discovery(self):
        if self.discovery is not None:
            self.discovery.close()
            self.discovery = None
            self.discovery_poll = None
            self.discovery_until = None

    def connect(self, address, now):
        host, port = address
        self.client = MQTTClient(
            config.MQTT_CLIENT_ID.encode(), host, port=port, keepalive=config.KEEPALIVE_SEC
        )
        try:
            self.client.connect(timeout=config.MQTT_SOCKET_TIMEOUT_SEC)
        except (OSError, ValueError, AssertionError, IndexError, MQTTException) as error:
            print("MQTT 연결 실패:", host, port, error)
            self.close_client()
            self.address = None
            return

        self.address = address
        self.connection_id += 1
        self.next_ping = time.ticks_add(now, config.PING_MS)
        print("MQTT 연결 완료:", host, port)

    def start_discovery(self, now):
        self.discovery = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.discovery.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            self.discovery.setblocking(False)
            self.discovery_poll = select.poll()
            self.discovery_poll.register(self.discovery, select.POLLIN)
            self.discovery_until = time.ticks_add(now, config.DISCOVERY_TIMEOUT_MS)
            for address in broadcast_addresses(self.wifi.station):
                try:
                    self.discovery.sendto(b"MQTT_DISCOVER", (address, config.DISCOVERY_PORT))
                except OSError as error:
                    print("Broker 검색 전송 실패:", address, error)
        except (OSError, ValueError) as error:
            print("Broker 검색 시작 실패:", error)
            self.close_discovery()

    def discovery_result(self):
        if not self.discovery_poll.poll(0):
            return None
        try:
            data, source = self.discovery.recvfrom(512)
            if source[1] != config.DISCOVERY_PORT:
                return None
            reply = ujson.loads(data.decode("utf-8"))
            host = reply.get("ip")
            port = reply.get("port", config.MQTT_PORT)
            if isinstance(host, str) and host and type(port) is int and 0 < port <= 65535:
                return host, port
        except (OSError, ValueError, AttributeError):
            pass
        return None

    def service(self, now):
        if not self.wifi.connected:
            self.close_client()
            self.close_discovery()
            self.address = None
            self.use_hint = True
            self.ready_at = now
            return

        if self.client is not None:
            if time.ticks_diff(now, self.next_ping) >= 0:
                try:
                    self.client.ping()
                    if self.client.sock.read(2) != b"\xd0\x00":
                        raise OSError("Invalid MQTT PINGRESP")
                    self.next_ping = time.ticks_add(now, config.PING_MS)
                except OSError as error:
                    print("MQTT keepalive 실패:", error)
                    self.close_client()
                    self.ready_at = time.ticks_ms()
            return

        if self.discovery is not None:
            if time.ticks_diff(now, self.discovery_until) >= 0:
                self.close_discovery()
                if config.DEFAULT_BROKER_IP:
                    self.connect((config.DEFAULT_BROKER_IP, config.MQTT_PORT), now)
                else:
                    print("MQTT Broker 자동 검색 시간 초과")
                self.use_hint = True
                self.ready_at = time.ticks_add(time.ticks_ms(), config.MQTT_RETRY_MS)
                return
            result = self.discovery_result()
            if result is not None:
                self.close_discovery()
                self.connect(result, now)
                self.use_hint = True
                self.ready_at = time.ticks_add(time.ticks_ms(), config.MQTT_RETRY_MS)
            return

        if time.ticks_diff(now, self.ready_at) < 0:
            return
        if self.use_hint or self.address is not None:
            self.use_hint = False
            address = self.address or self.wifi.broker_hint()
            if address:
                self.connect(address, now)
                return

        self.start_discovery(now)
        if self.discovery is None:
            self.use_hint = True
            self.ready_at = time.ticks_add(time.ticks_ms(), config.MQTT_RETRY_MS)

    def publish(self, topic, payload):
        if self.client is None:
            return False
        try:
            self.client.publish(topic.encode(), ujson.dumps(payload).encode(), retain=False, qos=0)
            return True
        except OSError as error:
            print("MQTT 전송 오류:", topic, error)
            self.close_client()
            self.ready_at = time.ticks_add(time.ticks_ms(), config.MQTT_RETRY_MS)
            return False
