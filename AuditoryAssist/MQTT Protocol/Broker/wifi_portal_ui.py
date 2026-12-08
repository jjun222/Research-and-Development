import json
import os
from html import escape
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from stat import S_IMODE
from tempfile import NamedTemporaryFile
from urllib.parse import parse_qs


STYLE = """
*{box-sizing:border-box}
body{
  margin:0;background:#f6f4fa;color:#221b2d;
  font:1rem/1.55 "Noto Sans KR",system-ui,sans-serif;word-break:keep-all;
}
main{width:min(100%,30rem);margin:0 auto;padding:clamp(1rem,5vw,2rem)}
.card{
  padding:clamp(1.125rem,5vw,1.75rem);border:1px solid #e0d9ec;
  border-radius:1.25rem;background:#fff;box-shadow:0 8px 28px #3522560c;
}
h1{margin:0 0 .65rem;font-size:clamp(1.55rem,5.6vw,1.9rem);line-height:1.25}
p{margin:0 0 .8rem}
.device{color:#523882;font-size:.95rem;font-weight:750;margin-bottom:.4rem}
.hint{color:#554d61;font-size:.94rem}
.field{margin-top:1.15rem}
.field label{display:block;margin-bottom:.32rem;font-weight:700}
.field input{
  display:block;width:100%;min-height:3.25rem;padding:.7rem .85rem;border:1px solid #80748f;
  border-radius:.7rem;background:#fff;color:inherit;font:inherit;
}
:focus-visible{outline:3px solid #6646a2;outline-offset:3px}
.show{
  display:flex;align-items:center;gap:.65rem;width:fit-content;
  min-height:2.75rem;margin:.15rem 0 .25rem;
}
.show[hidden]{display:none}
.show input{width:1.2rem;height:1.2rem;margin:0;accent-color:#563c94}
button{
  width:100%;min-height:3.25rem;margin-top:1rem;padding:.7rem 1rem;
  border:0;border-radius:.7rem;background:#563c94;color:#fff;font:inherit;
  font-weight:750;cursor:pointer;
}
button:hover{background:#47317c}
.after{margin:.75rem 0 0}
.error{
  padding:.7rem .8rem;border-left:4px solid #a33546;border-radius:.45rem;
  background:#fff1f2;color:#7e2436;
}
"""

FORM = """
<form method="post" action="/save" autocomplete="off">
  <div class="field">
    <label for="ssid">Wi-Fi 이름</label>
    <input id="ssid" name="ssid" value="{ssid}" required
           autocapitalize="none" spellcheck="false">
  </div>
  <div class="field">
    <label for="pw">Wi-Fi 비밀번호</label>
    <input id="pw" name="pw" type="password" required
           autocapitalize="none" spellcheck="false">
  </div>
  <label class="show" id="show-row" hidden>
    <input type="checkbox" id="show-password" aria-controls="pw">비밀번호 표시
  </label>
  <button type="submit" aria-describedby="after-save">Wi-Fi 저장</button>
</form>
<p class="hint after" id="after-save">저장하면 서버가 다시 시작됩니다.</p>
<script>
  const show = document.getElementById('show-password');
  const password = document.getElementById('pw');
  show.addEventListener('change', () => {{
    password.type = show.checked ? 'text' : 'password';
  }});
  show.dispatchEvent(new Event('change'));
  document.getElementById('show-row').hidden = false;
</script>
"""


def save_wifi_config(config_path, ssid, password):
    destination = Path(config_path).resolve()
    try:
        previous = destination.stat()
    except FileNotFoundError:
        previous = None

    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=destination.parent,
            prefix=f".{destination.name}.", delete=False,
        ) as stream:
            temporary = Path(stream.name)
            if previous is not None:
                current = os.fstat(stream.fileno())
                if (current.st_uid, current.st_gid) != (previous.st_uid, previous.st_gid):
                    os.fchown(stream.fileno(), previous.st_uid, previous.st_gid)
                os.fchmod(stream.fileno(), S_IMODE(previous.st_mode))
            json.dump({"ssid": ssid, "password": password}, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class WifiSetupHandler(BaseHTTPRequestHandler):
    timeout = 10
    max_form_bytes = 4096
    device_name = ""
    instructions = ""
    root_only = False

    def send_page(self, status, title, content):
        page = (
            '<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{escape(title)} · {escape(self.device_name)}</title>'
            f'<style>{STYLE}</style></head><body><main><section class="card">'
            f'<p class="device">{escape(self.device_name)}</p>'
            f'<h1>{escape(title)}</h1>{content}</section></main></body></html>'
        ).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(page)

    def send_form(self, status=200, error="", ssid=""):
        notice = f'<p class="error" role="alert">{escape(error)}</p>' if error else ""
        content = (
            f'<p>{escape(self.instructions)}</p>'
            + notice
            + FORM.format(ssid=escape(ssid, quote=True))
        )
        self.send_page(status, "Wi-Fi 설정", content)

    def send_saved(self):
        self.send_page(
            200,
            "Wi-Fi 정보를 저장했어요",
            "<p>서버가 잠시 뒤 다시 시작해 입력한 Wi-Fi에 연결을 시도합니다.</p>"
            "<p>설정용 Wi-Fi가 끊기면 휴대폰을 원래 사용하던 Wi-Fi에 다시 연결해 주세요.</p>"
            '<p class="hint">설정용 Wi-Fi가 다시 나타나면 입력한 정보를 확인한 뒤 다시 저장해 주세요.</p>',
        )

    def clean_credentials(self, ssid, password):
        return ssid.strip(), password.strip()

    def do_GET(self):
        path = self.path.partition("?")[0]
        if path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        elif path == "/save":
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        elif self.root_only and path != "/":
            self.send_error(404)
        elif getattr(self.server, "saved", False):
            self.send_saved()
        else:
            self.send_form()

    def do_POST(self):
        if self.path != "/save":
            self.send_error(404)
            return
        if getattr(self.server, "saved", False):
            self.send_saved()
            return

        ssid = ""
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= self.max_form_bytes:
                raise ValueError("입력 내용을 읽지 못했어요. 다시 입력해 주세요.")
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("요청이 중간에 끊겼어요. 다시 시도해 주세요.")
            form = parse_qs(raw.decode("utf-8"), errors="strict", max_num_fields=16)
            ssid = form.get("ssid", [""])[0]
            password = form.get("pw", [""])[0]
        except (ValueError, TimeoutError):
            self.send_form(400, "입력 내용을 읽지 못했어요. 다시 입력해 주세요.")
            return

        try:
            ssid, password = self.clean_credentials(ssid, password)
            if not ssid or not password:
                raise ValueError("Wi-Fi 이름과 비밀번호를 모두 입력해 주세요.")
        except ValueError as error:
            self.send_form(400, str(error), ssid)
            return

        try:
            self.save_credentials(ssid, password)
        except OSError as error:
            print("Wi-Fi 설정 저장 실패:", type(error).__name__)
            self.send_form(500, "설정을 저장하지 못했어요. 잠시 뒤 다시 시도해 주세요.", ssid)
            return

        self.server.saved = True
        try:
            self.send_saved()
        finally:
            self.after_save()

    def save_credentials(self, ssid, password):
        raise NotImplementedError

    def after_save(self):
        # 동기 방식으로 동작하는 포털은 서버 루프가 저장 완료를 감지한다.
        pass
