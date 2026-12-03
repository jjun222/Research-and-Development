import machine
import select
import socket
import time
import ubinascii
import ujson

from simple import MQTTClient, MQTTException

import vib_config as config
from vib_mqtt_rx import Receiver, read_publish, subscribe_packet


def broadcast_addresses(station):
    ip, mask = station.ifconfig()[:2]
    octets = zip(ip.split("."), mask.split("."))
    subnet = ".".join(str(int(ip_byte) | (255 ^ int(mask_byte))) for ip_byte, mask_byte in octets)
    return ("255.255.255.255",) if subnet == "255.255.255.255" else ("255.255.255.255", subnet)


class Mqtt:
    def __init__(self, wifi):
        self.wifi = wifi
        self.on_message = None
        self.client = None
        self.receiver = None
        self.connection_id = 0
        self.address = None
        self.discovery = None
        self.discovery_poll = None
        self.discovery_until = None
        self.ready_at = time.ticks_ms()
        self.next_ping = None
        self.reply_deadline = None
        self.sub_deadline = None
        self.use_hint = True
        self.topics = (config.TOPIC_CMD_THIS.encode(), config.TOPIC_CMD_ALL.encode(), config.TOPIC_REQ.encode())

    def close_client(self):
        if self.client is not None:
            sock = self.client.sock
            self.client = None
            self.receiver = None
            if sock is not None:
                sock.close()
        self.reply_deadline = None
        self.sub_deadline = None

    def close_discovery(self):
        if self.discovery is not None:
            self.discovery.close()
            self.discovery = None
            self.discovery_poll = None
            self.discovery_until = None

    def connect(self, address, now):
        host, port = address
        client_id = b"PICO_" + ubinascii.hexlify(machine.unique_id())
        self.client = MQTTClient(client_id, host, port=port, keepalive=config.KEEPALIVE_SEC)
        will = {"id": config.DEVICE_ID, "name": config.DEVICE_ID, "type": "subscriber",
                "status": "offline", "ts": time.time()}
        self.client.set_last_will(config.TOPIC_STATUS.encode(), ujson.dumps(will).encode(), retain=True)
        try:
            self.client.connect(timeout=config.MQTT_SOCKET_TIMEOUT_SEC)
            self.receiver = Receiver(self.client.sock)
            self.client.sock.write(subscribe_packet(1, self.topics))
        except (OSError, ValueError, AssertionError, IndexError, MQTTException) as error:
            print("MQTT 연결 실패:", host, port, error)
            self.close_client()
            self.address = None
            return
        self.address = address
        self.sub_deadline = time.ticks_add(time.ticks_ms(), config.MQTT_RESPONSE_MS)

    def handle_frame(self, header, packet, now):
        if header == 0x90 and self.sub_deadline is not None:
            if len(packet) != 2 + len(self.topics) or packet[:2] != b"\x00\x01":
                raise ValueError("invalid MQTT SUBACK")
            if any(code not in (0, 1) for code in packet[2:]):
                raise ValueError("MQTT subscription rejected")
            self.sub_deadline = None
            self.connection_id += 1
            self.next_ping = time.ticks_add(now, config.PING_MS)
            print("MQTT 연결 및 구독 완료:", self.address)
        elif header == 0xD0 and not packet:
            self.reply_deadline = None
        elif header & 0xF0 == 0x30:
            topic, payload, packet_id = read_publish(header, packet)
            self.on_message(topic, payload, bool(header & 1))
            if packet_id is not None and self.client is not None:
                self.client.sock.write(b"\x40\x02" + packet_id)
        else:
            raise ValueError("unexpected MQTT packet")

    def service_session(self, now):
        for header, body in self.receiver.frames():
            self.handle_frame(header, body, time.ticks_ms())
            if self.client is None:
                return

        now = time.ticks_ms()
        if self.sub_deadline is not None:
            if time.ticks_diff(now, self.sub_deadline) >= 0:
                raise OSError("MQTT SUBACK timeout")
            return
        if self.reply_deadline is not None:
            if time.ticks_diff(now, self.reply_deadline) >= 0:
                raise OSError("MQTT PINGRESP timeout")
            return
        if time.ticks_diff(now, self.next_ping) >= 0:
            self.client.ping()
            self.reply_deadline = time.ticks_add(now, config.MQTT_RESPONSE_MS)
            self.next_ping = time.ticks_add(now, config.PING_MS)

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
            try:
                self.service_session(now)
            except (OSError, ValueError) as error:
                print("MQTT 수신 또는 응답 오류:", error)
                self.close_client()
                self.ready_at = time.ticks_add(time.ticks_ms(), config.MQTT_RETRY_MS)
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
            self.ready_at = time.ticks_add(now, config.MQTT_RETRY_MS)

    def publish(self, topic, payload, retain=False):
        if self.client is None:
            return False
        try:
            self.client.publish(topic.encode(), ujson.dumps(payload).encode(), retain=retain, qos=0)
            return True
        except OSError as error:
            print("MQTT 전송 오류:", topic, error)
            self.close_client()
            self.ready_at = time.ticks_add(time.ticks_ms(), config.MQTT_RETRY_MS)
            return False
