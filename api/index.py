import hashlib, hmac, json, os, sys, time, urllib.parse
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _dash
from _plan import PLAN

_dash.load_plan = lambda: PLAN
PASSWORD = os.environ.get("APP_PASSWORD", "")
TOKEN = os.environ.get("WALLET_API_TOKEN", "").strip()
TZ = float(os.environ.get("TZ_OFFSET", "9"))
AGE = 7 * 86400
CACHE = {}

LOGIN = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Login</title><style>:root{color-scheme:light dark}body{font:16px system-ui;max-width:320px;margin:20vh auto;padding:0 20px}
input,button{font:inherit;width:100%;box-sizing:border-box;padding:12px;margin-top:10px;border-radius:10px;border:1px solid #888}</style>
<h2>Finance Dashboard</h2><p>MSG</p><form method="post" action="/login">
<input type="password" name="password" placeholder="Password" required autofocus><button>Masuk</button></form>"""


def sign(exp):
    return hmac.new((PASSWORD + TOKEN).encode(), exp.encode(), hashlib.sha256).hexdigest()


class handler(BaseHTTPRequestHandler):
    def send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        body = body.encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Cache-Control", "no-store"), ("Content-Length", str(len(body))), *headers):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def authed(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == "s":
                exp, _, sig = v.partition(".")
                return exp.isdigit() and int(exp) > time.time() and hmac.compare_digest(sig.encode(), sign(exp).encode())
        return False

    def do_POST(self):
        n = min(int(self.headers.get("Content-Length") or 0), 2000)
        given = urllib.parse.parse_qs(self.rfile.read(n).decode()).get("password", [""])[0]
        if len(PASSWORD) >= 12 and hmac.compare_digest(given.encode(), PASSWORD.encode()):
            exp = str(int(time.time()) + AGE)
            cookie = f"s={exp}.{sign(exp)}; Path=/; Max-Age={AGE}; HttpOnly; Secure; SameSite=Strict"
            return self.send(303, "", headers=(("Location", "/"), ("Set-Cookie", cookie)))
        time.sleep(2)
        self.send(401, LOGIN.replace("MSG", "Password salah."))

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        path = "/" + q.get("p", [u.path.lstrip("/")])[0]
        if len(PASSWORD) < 12 or not TOKEN:
            return self.send(500, "Atur WALLET_API_TOKEN dan APP_PASSWORD (minimal 12 karakter) di Vercel, lalu Redeploy.")
        if not self.authed():
            return self.send(401, LOGIN.replace("MSG", "Masukkan password."))
        if path != "/api/data":
            return self.send(200, _dash.TEMPLATE)
        try:
            if "refresh" in q or time.time() - CACHE.get("at", 0) > 300:
                raw = [_dash.fetch("accounts", TOKEN), _dash.fetch("categories", TOKEN), _dash.fetch_records(TOKEN)]
                data = _dash.build(*raw, TZ)
                data["fetched"] = time.time()
                CACHE.update(at=time.time(), data=data)
            self.send(200, json.dumps(CACHE["data"]), "application/json")
        except BaseException as e:
            self.send(500, json.dumps({"error": str(e)}), "application/json")
