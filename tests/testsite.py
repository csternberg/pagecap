"""Local test site for pagecap, on http://127.0.0.1:8765. Stop it with Ctrl+C.

Test credentials only: tester / test-pass-123.

/tallN        page N pixels high: red band on top, lazy green image, blue band at the bottom
/bandsN       page N pixels high in 1000 px bands; band i is rgb(i%256, i*7%256, 100)
/basic        needs HTTP authentication
/private      redirects to a login form until logged in
/settings     behind the login, has a password form that pagecap must not submit
/autologin    logs the browser in without a form (for testing -m)
/slowimg      a green image that takes 40 s the first time it is asked for, 1 s after that
/rich         text, a link, and a picture with text in it (needs Pillow): for --text, --ocr, --pdf
/botcheck     a bot check for headless browsers (user agent with HeadlessChrome), else /tall1000
/forbidden    answers 403
/download     a file download instead of a page
"""

import base64
import struct
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

USER, PASSWORD = "tester", "test-pass-123"
slow_asked = set()


def solid_png(rgb, size=100):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    rows = (b"\x00" + bytes(rgb) * size) * size
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def page(height):
    # red top band, lazy green image near the bottom, blue band at the very end
    return (f"<!doctype html><body style='margin:0'><div style='height:100px;background:red'>Top</div>"
            f"<div style='height:{height - 300}px'>Middle text</div>"
            "<img loading=lazy src=/green.png style='display:block' width=100 height=100>"
            "<div style='height:100px;background:blue'></div></body>")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, kind="text/html", headers=()):
        body = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        for key, value in headers:
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/green.png":
            time.sleep(1)
            self.reply(200, solid_png((0, 255, 0)), "image/png")
        elif path == "/botcheck":
            if "HeadlessChrome" in self.headers.get("User-Agent", ""):
                self.reply(200, "<h1>Performing security verification</h1><p>This website uses a "
                                "security service to protect against malicious bots.</p>")
            else:
                self.reply(200, page(1000))
        elif path == "/rich":
            self.reply(200, "<!doctype html><body style='margin:20px;font-family:sans-serif'>"
                            "<h1>Rich page</h1><p>Plain paragraph text.</p>"
                            "<p><a href='/tall1000'>A link to tall1000</a></p>"
                            "<img src=/words.png alt='' width=400 height=100>"
                            "<p>After the picture.</p></body>")
        elif path == "/words.png":
            from PIL import Image, ImageDraw, ImageFont
            import io
            picture = Image.new("RGB", (400, 100), "white")
            ImageDraw.Draw(picture).text((10, 25), "HELLO OCR 12345", fill="black",
                                         font=ImageFont.load_default(size=40))
            data = io.BytesIO()
            picture.save(data, "PNG")
            self.reply(200, data.getvalue(), "image/png")
        elif path.startswith("/slowimg"):
            # the image is added after the load event, so that the page itself loads at once
            self.reply(200, "<body style='margin:0'><div style='height:200px;background:red'></div>"
                            "<div id=here style='height:100px'></div>"
                            "<div style='height:100px;background:blue'></div>"
                            "<script>addEventListener('load', () => { const img = new Image();"
                            "img.src = '/slow.png'; img.width = img.height = 100;"
                            "document.getElementById('here').appendChild(img); })</script>")
        elif path == "/slow.png":
            if "x" not in slow_asked:
                slow_asked.add("x")
                time.sleep(40)
            self.reply(200, solid_png((0, 255, 0)), "image/png")
        elif path.startswith("/bands"):
            self.reply(200, "<body style='margin:0'>" + "".join(
                f"<div style='height:1000px;background:rgb({i % 256},{i * 7 % 256},100)'></div>"
                for i in range(int(path[6:]) // 1000)))
        elif path.startswith("/tall"):
            self.reply(200, page(int(path[5:] or 5000)))
        elif path == "/basic":
            token = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
            if self.headers.get("Authorization") == token:
                self.reply(200, page(2000))
            else:
                self.reply(401, "denied", headers=[("WWW-Authenticate", 'Basic realm="t"')])
        elif path == "/private":
            if "session=ok" in self.headers.get("Cookie", ""):
                self.reply(200, page(3000))
            else:
                self.reply(302, "", headers=[("Location", "/login")])
        elif path == "/autologin":
            self.reply(302, "", headers=[("Location", "/tall1000"), ("Set-Cookie", "session=ok; Path=/")])
        elif path == "/download":
            self.reply(200, "x", "application/octet-stream", [("Content-Disposition", "attachment; filename=x.bin")])
        elif path == "/forbidden":
            self.reply(403, "no")
        elif path == "/settings":
            if "session=ok" in self.headers.get("Cookie", ""):
                self.reply(200, "<form method=post action=/changed><input type=text name=n>"
                                "<input type=password name=current><button>Change</button></form>")
            else:
                self.reply(302, "", headers=[("Location", "/login")])
        elif path == "/login":
            self.reply(200, "<form method=post action=/login><input type=text name=user>"
                            "<input type=password name=pw><button>Log in</button></form>")
        else:
            self.reply(404, "not found")

    def do_POST(self):
        if self.path == "/changed":
            print("SETTINGS FORM WAS SUBMITTED", flush=True)
        data = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        if data.get("user") == [USER] and data.get("pw") == [PASSWORD]:
            self.reply(302, "", headers=[("Location", "/welcome"), ("Set-Cookie", "session=ok; Path=/")])
        else:
            self.reply(302, "", headers=[("Location", "/login")])


ThreadingHTTPServer(("127.0.0.1", 8765), Handler).serve_forever()
