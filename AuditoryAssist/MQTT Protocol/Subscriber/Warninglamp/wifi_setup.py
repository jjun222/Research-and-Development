import machine
import network
import select
import socket
import time


HEAD = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>기기 Wi-Fi 설정</title>
<style>
*{box-sizing:border-box}
body{margin:0;background:#f6f4fa;color:#211b2b;font:1rem/1.55 system-ui,sans-serif}
main{max-width:32rem;margin:0 auto;padding:clamp(1rem,5vw,2rem)}
section{background:#fff;border:1px solid #e0d9ec;border-radius:1.25rem;padding:clamp(1.1rem,5vw,1.65rem)}
h1{font-size:1.65rem;line-height:1.25;margin:0 0 .55rem;letter-spacing:-.025em}
p{margin:0 0 .85rem}
.device{color:#513b83;font-weight:700;margin-bottom:.45rem}
.hint{color:#574e63;font-size:.94rem}
label{display:block;font-weight:700;margin:1.05rem 0 .32rem}
input:not([type=checkbox]){width:100%;min-height:3.25rem;padding:.65rem .8rem;border:1px solid #81758f;border-radius:.65rem;background:#fff;color:inherit;font:inherit}
input:focus-visible,button:focus-visible,a:focus-visible{outline:3px solid #5e439b;outline-offset:3px}
.show{display:flex;align-items:center;gap:.58rem;min-height:2.75rem;margin:0;font-weight:500;width:fit-content}
.show[hidden]{display:none}
.show input{width:1.18rem;height:1.18rem;margin:0;accent-color:#563c94}
button,a.back{display:block;width:100%;min-height:3.25rem;padding:.72rem 1rem;margin:1rem 0 0;border:0;border-radius:.68rem;background:#563c94;color:#fff;font:inherit;font-weight:700;text-align:center}
a.back{text-decoration:none}
.error{background:#fff1f0;color:#812b30;border-left:4px solid #aa4148;padding:.65rem .8rem;border-radius:.4rem}
.footer{margin:.85rem 0 0}
</style>
</head>
<body><main><section>
"""

FORM = """<h1>기기 Wi-Fi 설정</h1>
<p>중앙 서버가 연결된 네트워크의 Wi-Fi 이름과 비밀번호를 입력해 주세요.</p>
<p class="hint" id="wifi-hint">이 기기는 2.4 GHz Wi-Fi에 연결할 수 있어요.</p>
<form method="post" action="/save" autocomplete="off">
<label for="ssid">Wi-Fi 이름</label>
<input id="ssid" name="ssid" required autocapitalize="none" spellcheck="false" aria-describedby="wifi-hint">
<label for="pw">Wi-Fi 비밀번호</label>
<input id="pw" name="pw" type="password" required autocapitalize="none" spellcheck="false">
<label class="show" id="show-row" hidden><input type="checkbox" id="show">비밀번호 표시</label>
<button type="submit">Wi-Fi 저장</button>
</form>
<p class="hint footer">저장한 뒤 기기가 다시 시작해 같은 네트워크에서 중앙 서버를 찾습니다.</p>
<script>
const show=document.getElementById('show');
const password=document.getElementById('pw');
show.addEventListener('change',function(){password.type=show.checked?'text':'password';});
document.getElementById('show-row').hidden=false;
</script>
"""

SAVED = """<h1>Wi-Fi 정보를 저장했어요</h1>
<p>기기가 잠시 뒤 다시 시작해 입력한 Wi-Fi에 연결을 시도합니다.</p>
<p>이 화면과 설정용 Wi-Fi 연결이 끊기면 휴대폰을 평소 Wi-Fi에 다시 연결해 주세요.</p>
<p class="hint">연결에 실패해 설정용 Wi-Fi가 다시 나타나면 Wi-Fi 이름과 비밀번호를 확인해 주세요.</p>
"""

END = "</section></main></body></html>"
MAX_HEADER = 4096
MAX_BODY = 1024
HEX = b"0123456789abcdefABCDEF"


def decode_value(value):
    value = value.replace(b"+", b" ")
    parts = value.split(b"%")
    decoded = bytearray(parts[0])
    for part in parts[1:]:
        if len(part) < 2 or part[0] not in HEX or part[1] not in HEX:
            raise ValueError("입력값을 읽을 수 없어요. 다시 입력해 주세요.")
        decoded.append(int(part[:2], 16))
        decoded.extend(part[2:])
    try:
        return decoded.decode("utf-8")
    except UnicodeError:
        raise ValueError("입력값을 읽을 수 없어요. 다시 입력해 주세요.")


def credentials(body):
    fields = {}
    for pair in body.split(b"&"):
        key, sep, value = pair.partition(b"=")
        if sep and key in (b"ssid", b"pw"):
            fields[key] = decode_value(value)
    ssid = fields.get(b"ssid", "")
    password = fields.get(b"pw", "")
    if not 1 <= len(ssid.encode("utf-8")) <= 32:
        raise ValueError("Wi-Fi 이름을 확인해 주세요. UTF-8 기준 최대 32바이트까지 입력할 수 있어요.")
    if not password:
        raise ValueError("Wi-Fi 비밀번호를 입력해 주세요.")
    if any(mark in ssid or mark in password for mark in ("\0", "\r", "\n")):
        raise ValueError("Wi-Fi 이름과 비밀번호에 줄바꿈이나 제어 문자가 있는지 확인해 주세요.")
    return ssid, password


def receive(client, size, deadline):
    if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
        raise ValueError("요청 시간이 지났어요. 다시 시도해 주세요.")
    chunk = client.recv(size)
    if not chunk:
        raise ValueError("요청이 중간에 끊겼어요. 다시 시도해 주세요.")
    return chunk


def read_request(client):
    deadline = time.ticks_add(time.ticks_ms(), 1500)
    request = bytearray()
    while True:
        request.extend(receive(client, 512, deadline))
        split = request.find(b"\r\n\r\n")
        if split >= 0 and split <= MAX_HEADER:
            break
        if len(request) >= MAX_HEADER + 4:
            raise ValueError("요청이 너무 커요. 페이지를 다시 열어 주세요.")

    lines = bytes(request[:split]).split(b"\r\n")
    first = lines[0].split()
    if len(first) != 3:
        raise ValueError("요청을 읽을 수 없어요. 페이지를 다시 열어 주세요.")
    method, path, _ = first
    if (method, path) != (b"POST", b"/save"):
        return method, path, None

    length = None
    for line in lines[1:]:
        key, sep, value = line.partition(b":")
        if sep and key.lower() == b"content-length":
            raw = value.strip()
            if length is not None or not raw or len(raw) > 4 or not raw.isdigit():
                raise ValueError("요청을 읽을 수 없어요. 다시 저장해 주세요.")
            length = int(raw)
    if length is None or not 0 < length <= MAX_BODY:
        raise ValueError("입력값의 길이를 확인하고 다시 저장해 주세요.")

    offset = split + 4
    while len(request) - offset < length:
        remaining = length - (len(request) - offset)
        request.extend(receive(client, min(512, remaining), deadline))
    return method, path, bytes(request[offset:offset + length])


def escape_html(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def respond(client, status, body=""):
    payload = body.encode("utf-8")
    header = (
        "HTTP/1.1 %s\r\nContent-Type: text/html; charset=utf-8\r\n"
        "Content-Length: %d\r\nCache-Control: no-store\r\nConnection: close\r\n\r\n"
        % (status, len(payload))
    )
    client.write(header.encode())
    if payload:
        client.write(payload)


class SetupPortal:
    def __init__(self, ap, save_config, config, device_name):
        self.save_config = save_config
        self.device_name = escape_html(device_name)
        self.reset_at = None
        security = getattr(network.WLAN, "SEC_WPA_WPA2", None)
        if security is None:
            ap.config(essid=config.AP_SSID, password=config.AP_PW)
        else:
            ap.config(essid=config.AP_SSID, password=config.AP_PW, security=security)
        ap.active(True)

        self.server = socket.socket()
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind(socket.getaddrinfo("0.0.0.0", 80)[0][-1])
        self.server.listen(1)
        self.server.setblocking(False)
        self.poll = select.poll()
        self.poll.register(self.server, select.POLLIN)
        print("AP 모드 시작:", config.AP_SSID, ap.ifconfig()[0])

    def page(self, content):
        return HEAD + '<p class="device">' + self.device_name + "</p>" + content + END

    def handle(self, client):
        try:
            method, path, body = read_request(client)
            if body is not None:
                ssid, password = credentials(body)
        except ValueError as error:
            message = '<p class="error" role="alert">' + escape_html(str(error)) + "</p>"
            respond(client, "400 Bad Request", self.page(message + FORM))
            return

        if body is None:
            if method == b"GET" and path == b"/favicon.ico":
                respond(client, "204 No Content")
            elif method == b"GET":
                respond(client, "200 OK", self.page(FORM))
            else:
                respond(client, "405 Method Not Allowed")
            return

        if self.reset_at is not None:
            respond(client, "200 OK", self.page(SAVED))
            return
        try:
            self.save_config(ssid, password)
        except (OSError, ValueError) as error:
            print("Wi-Fi 설정 저장 실패:", type(error).__name__)
            message = '<p class="error" role="alert">저장하지 못했어요. 잠시 뒤 다시 시도해 주세요.</p>'
            respond(client, "500 Internal Server Error", self.page(message + FORM))
            return

        self.reset_at = time.ticks_add(time.ticks_ms(), 3000)
        respond(client, "200 OK", self.page(SAVED))

    def service(self, now):
        if self.reset_at is not None and time.ticks_diff(now, self.reset_at) >= 0:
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
            client.settimeout(0.5)
            self.handle(client)
        except OSError:
            # 브라우저가 연결을 닫거나 응답 시간이 지나면 다음 요청을 받는다.
            pass
        finally:
            client.close()
