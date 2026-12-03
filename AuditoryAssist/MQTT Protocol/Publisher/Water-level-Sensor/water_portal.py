import machine
import network
import select
import socket
import time

import water_config as config


FORM = """<!doctype html><html lang="ko"><meta charset="utf-8">
<title>수위 센서 Wi-Fi 설정</title><h2>수위 센서 Wi-Fi 설정</h2>
<form method="post" action="/save">
<label>SSID <input name="ssid" required></label><br>
<label>Wi-Fi 비밀번호 <input type="password" name="pw" required></label><br>
<label>Broker IP <input name="broker"></label><br>
<p>Broker IP를 비우면 자동으로 검색합니다.</p>
<button type="submit">저장</button></form></html>"""
SAVED = '<meta charset="utf-8">저장되었습니다. 3초 후 재부팅합니다.'
BAD_REQUEST = '<meta charset="utf-8">SSID와 비밀번호를 확인하고 다시 저장하세요.'
MAX_REQUEST_BYTES = 4096


def decode_form_value(value):
    decoded = bytearray()
    index = 0
    while index < len(value):
        byte = value[index]
        if byte == 37:  # %
            if index + 2 >= len(value):
                raise ValueError("Incomplete form escape")
            decoded.append(int(value[index + 1:index + 3], 16))
            index += 3
            continue
        decoded.append(32 if byte == 43 else byte)  # + represents a space
        index += 1
    return decoded.decode("utf-8")


def read_request(client):
    request = b""
    deadline = time.ticks_add(time.ticks_ms(), 1500)
    while len(request) < MAX_REQUEST_BYTES and time.ticks_diff(deadline, time.ticks_ms()) > 0:
        chunk = client.recv(min(512, MAX_REQUEST_BYTES - len(request)))
        if not chunk:
            break
        request += chunk
        split = request.find(b"\r\n\r\n")
        if split == -1:
            continue
        header = request[:split].split(b"\r\n")
        if not header[0].startswith(b"POST /save "):
            return None
        length = None
        for line in header[1:]:
            parts = line.split(b":", 1)
            if len(parts) == 2 and parts[0].lower() == b"content-length":
                length = int(parts[1].strip())
                break
        if length is None or not 0 < length <= MAX_REQUEST_BYTES - split - 4:
            break
        if len(request) >= split + 4 + length:
            data = request[split + 4:split + 4 + length]
            fields = {}
            for pair in data.split(b"&"):
                parts = pair.split(b"=", 1)
                if len(parts) == 2:
                    fields[parts[0]] = decode_form_value(parts[1])
            return fields
    raise ValueError("Incomplete or oversized HTTP request")


def respond(client, page, status="200 OK"):
    body = page.encode("utf-8")
    header = (
        "HTTP/1.1 %s\r\nContent-Type: text/html; charset=utf-8\r\n"
        "Content-Length: %d\r\nConnection: close\r\nCache-Control: no-store\r\n\r\n"
        % (status, len(body))
    )
    client.write(header.encode() + body)


class SetupPortal:
    def __init__(self, ap, save_config):
        self.save_config = save_config
        self.reset_at = None
        security = getattr(network.WLAN, "SEC_WPA_WPA2", None)
        if security is None:
            ap.config(essid=config.AP_SSID, password=config.AP_PW)
        else:
            ap.config(
                essid=config.AP_SSID, password=config.AP_PW, security=security
            )
        ap.active(True)

        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(("0.0.0.0", 80))
        self.server.listen(1)
        self.server.setblocking(False)
        self.poll = select.poll()
        self.poll.register(self.server, select.POLLIN)
        print("AP 모드 시작:", config.AP_SSID, ap.ifconfig()[0])

    def service(self, now):
        if self.reset_at is not None:
            if time.ticks_diff(now, self.reset_at) >= 0:
                self.server.close()
                machine.reset()
            return
        if not self.poll.poll(0):
            return

        try:
            client, _ = self.server.accept()
        except OSError:
            return

        try:
            client.settimeout(1)
            try:
                fields = read_request(client)
                if fields is None:
                    respond(client, FORM)
                    return
                self.save_config(
                    fields.get(b"ssid", ""),
                    fields.get(b"pw", ""),
                    fields.get(b"broker", "").strip(),
                )
            except ValueError:
                respond(client, BAD_REQUEST, "400 Bad Request")
                return

            self.reset_at = time.ticks_add(time.ticks_ms(), 3000)
            respond(client, SAVED)
        except OSError as error:
            print("설정 포털 요청 처리 오류:", error)
        finally:
            client.close()
