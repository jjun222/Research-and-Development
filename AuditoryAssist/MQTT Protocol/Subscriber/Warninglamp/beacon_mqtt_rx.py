import select
import struct

import beacon_config as config


def subscribe_packet(packet_id, topics):
    body = struct.pack("!H", packet_id)
    for topic in topics:
        body += struct.pack("!H", len(topic)) + topic + b"\x01"
    remaining = len(body)
    length = bytearray()
    while remaining >= 128:
        length.append((remaining & 127) | 128)
        remaining >>= 7
    length.append(remaining)
    return b"\x82" + bytes(length) + body


def read_publish(header, packet):
    qos = (header >> 1) & 3
    if qos not in (0, 1) or len(packet) < 2:
        raise ValueError("invalid MQTT PUBLISH")
    topic_length = (packet[0] << 8) | packet[1]
    end = 2 + topic_length
    if not topic_length or len(packet) < end + 2 * qos:
        raise ValueError("truncated MQTT PUBLISH")
    packet_id = packet[end:end + 2] if qos else None
    if packet_id == b"\x00\x00":
        raise ValueError("invalid MQTT packet identifier")
    return packet[2:end], packet[end + 2 * qos:], packet_id


class Receiver:
    def __init__(self, sock):
        self.sock = sock
        self.poller = select.poll()
        self.poller.register(sock, select.POLLIN)
        self.buffer = b""

    def next_frame(self):
        if len(self.buffer) < 2:
            return None
        length = 0
        for index in range(1, 5):
            if index >= len(self.buffer):
                return None
            value = self.buffer[index]
            length |= (value & 127) << (7 * (index - 1))
            if not value & 128:
                break
        else:
            raise ValueError("invalid MQTT remaining length")

        if length > config.MAX_MQTT_BODY:
            raise ValueError("MQTT packet too large")
        start = index + 1
        end = start + length
        if len(self.buffer) < end:
            return None
        header = self.buffer[0]
        body = self.buffer[start:end]
        self.buffer = self.buffer[end:]
        return header, body

    def frames(self):
        read_done = False
        for _ in range(8):
            frame = self.next_frame()
            if frame is None:
                if read_done or not self.poller.poll(0):
                    return
                chunk = self.sock.recv(512)
                if not chunk:
                    raise OSError("MQTT disconnected")
                self.buffer += chunk
                read_done = True
                frame = self.next_frame()
                if frame is None:
                    return
            yield frame
