import hashlib, hmac, json, os, re, sys, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _dash
import _demo
from _plan import PLAN

PASSWORD = os.environ.get("APP_PASSWORD", "")
TOKEN = os.environ.get("WALLET_API_TOKEN", "").strip()
TZ = float(os.environ.get("TZ_OFFSET", "9"))
KV_URL = os.environ.get("KV_REST_API_URL") or os.environ.get("UPSTASH_REDIS_REST_URL")
KV_TOK = os.environ.get("KV_REST_API_TOKEN") or os.environ.get("UPSTASH_REDIS_REST_TOKEN")
AGE = 7 * 86400
CACHE = {}
_dash.STORAGE = bool(KV_URL and KV_TOK)

LOGIN = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Login</title><style>:root{color-scheme:light dark}body{font:16px system-ui;max-width:320px;margin:20vh auto;padding:0 20px}
input,button{font:inherit;width:100%;box-sizing:border-box;padding:12px;margin-top:10px;border-radius:10px;border:1px solid #888}</style>
<h2>Finance Dashboard</h2><p>MSG</p><form method="post" action="/login">
<input type="password" name="password" placeholder="Password" required autofocus><button>Masuk</button></form>
<p style="text-align:center;margin-top:20px"><a href="/demo">Lihat demo dengan data dummy</a></p>"""


def kv(*cmd):
    req = urllib.request.Request(KV_URL, data=json.dumps(list(cmd)).encode(), headers={
        "Authorization": "Bearer " + KV_TOK, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r).get("result")


def load_plan():
    if _dash.STORAGE:
        try:
            v = kv("GET", "plan")
            if v:
                return json.loads(v)
        except Exception:
            pass
    return PLAN


_dash.load_plan = load_plan


def clean_plan(d):
    num = lambda v: max(0, min(int(float(v)), 10**12))
    b = {str(k)[:60]: num(v) for k, v in list(d.get("budgets", {}).items())[:80]}
    t = []
    for x in list(d.get("targets", []))[:10]:
        dl = str(x.get("deadline", ""))
        if not re.fullmatch(r"(\d{4}-\d{2})?", dl):
            raise ValueError("Format tenggat salah")
        t.append(dict(name=str(x["name"])[:60], amount=num(x["amount"]), deadline=dl,
                      accounts=[str(a)[:60] for a in x.get("accounts", [])][:20]))
    pots = [dict(name=str(x["name"])[:60], accounts=[str(a)[:60] for a in x.get("accounts", [])][:30],
                 amounts={str(k)[:60]: num(v) for k, v in list(x.get("amounts", {}).items())[:30]}) for x in list(d.get("pots", []))[:8]]
    return dict(budgets=b, targets=t, pots=pots, monthly=num(d.get("monthly", 0)))


def sign(exp):
    return hmac.new((PASSWORD + TOKEN).encode(), exp.encode(), hashlib.sha256).hexdigest()


class handler(BaseHTTPRequestHandler):
    def send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        body = body.encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Cache-Control", "no-store"), ("X-Robots-Tag", "noindex"),
                     ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                     ("Referrer-Policy", "no-referrer"), ("Content-Length", str(len(body))), *headers):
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

    def route(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        return "/" + q.get("p", [u.path.lstrip("/")])[0], q

    def demo(self):
        return "demo=1" in [p.strip() for p in self.headers.get("Cookie", "").split(";")]

    def body(self):
        return self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 20000)).decode()

    def do_POST(self):
        path, _ = self.route()
        if path == "/api/plan":
            if self.demo():  # demo tidak boleh menimpa data asli
                return self.send(403, '{"error":"Mode demo"}', "application/json")
            if not self.authed():
                return self.send(401, '{"error":"Belum login"}', "application/json")
            if not _dash.STORAGE:
                return self.send(503, '{"error":"Database belum tersambung"}', "application/json")
            try:
                kv("SET", "plan", json.dumps(clean_plan(json.loads(self.body())), ensure_ascii=False))
                return self.send(200, '{"ok":true}', "application/json")
            except Exception as e:
                return self.send(400, json.dumps({"error": str(e)}), "application/json")
        given = urllib.parse.parse_qs(self.body()).get("password", [""])[0]
        if len(PASSWORD) >= 12 and hmac.compare_digest(given.encode(), PASSWORD.encode()):
            exp = str(int(time.time()) + AGE)
            cookie = f"s={exp}.{sign(exp)}; Path=/; Max-Age={AGE}; HttpOnly; Secure; SameSite=Strict"
            return self.send(303, "", headers=(("Location", "/"), ("Set-Cookie", cookie),
                                              ("Set-Cookie", "demo=; Path=/; Max-Age=0")))
        time.sleep(2)
        self.send(401, LOGIN.replace("MSG", "Password salah."))

    def do_GET(self):
        path, q = self.route()
        if path == "/demo":
            return self.send(303, "", headers=(("Location", "/"), ("Set-Cookie", "demo=1; Path=/; Max-Age=3600; HttpOnly; SameSite=Strict")))
        if self.demo():  # semua yang di bawah ini hanya data dummy
            if path == "/logout":
                return self.send(303, "", headers=(("Location", "/"), ("Set-Cookie", "demo=; Path=/; Max-Age=0")))
            if path != "/api/data":
                return self.send(200, _dash.TEMPLATE)
            data = _dash.build(*_demo.data(TZ), TZ, _demo.PLAN)
            data.update(fetched=time.time(), demo=True)
            return self.send(200, json.dumps(data), "application/json")
        if len(PASSWORD) < 12 or not TOKEN:
            return self.send(500, "Atur WALLET_API_TOKEN dan APP_PASSWORD (minimal 12 karakter) di Vercel, lalu Redeploy.")
        if not self.authed():
            return self.send(401, LOGIN.replace("MSG", "Masukkan password."))
        if path == "/logout":
            return self.send(303, "", headers=(("Location", "/"), ("Set-Cookie", "s=; Path=/; Max-Age=0; HttpOnly; Secure")))
        if path != "/api/data":
            return self.send(200, _dash.TEMPLATE)
        try:
            age = time.time() - CACHE.get("at", 0)
            if age > 300 or ("refresh" in q and age > 30):  # tombol Refresh dibatasi 30 detik
                CACHE.update(raw=[_dash.fetch("accounts", TOKEN), _dash.fetch("categories", TOKEN),
                                  _dash.fetch_records(TOKEN)], at=time.time())
            data = _dash.build(*CACHE["raw"], TZ)  # dibangun ulang tiap request, jadi limit baru langsung tampil
            data["fetched"] = CACHE["at"]
            self.send(200, json.dumps(data), "application/json")
        except BaseException as e:
            self.send(500, json.dumps({"error": str(e)}), "application/json")
