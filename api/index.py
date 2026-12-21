import hashlib, hmac, json, os, re, sys, time, urllib.parse, urllib.request
from http.server import BaseHTTPRequestHandler

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _dash
import _demo
from _plan import PLAN

PASSWORD = os.environ.get("APP_PASSWORD", "")
TOKEN = os.environ.get("WALLET_API_TOKEN", "").strip()
SECRET = os.environ.get("SESSION_SECRET", "")  # opsional; ganti nilainya untuk mencabut semua sesi
TZ = float(os.environ.get("TZ_OFFSET", "9"))
KV_URL = os.environ.get("KV_REST_API_URL") or os.environ.get("UPSTASH_REDIS_REST_URL")
KV_TOK = os.environ.get("KV_REST_API_TOKEN") or os.environ.get("UPSTASH_REDIS_REST_TOKEN")
AGE = 7 * 86400
CACHE = {}
_dash.STORAGE = bool(KV_URL and KV_TOK)

LOGIN = """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="theme-color" content="#eef2f9" media="(prefers-color-scheme: light)"><meta name="theme-color" content="#07090f" media="(prefers-color-scheme: dark)">
<title>Calvin Finance</title><style>
:root{color-scheme:light dark;--bg:#eef2f9;--card:#fff;--tx:#111827;--mut:#5b6474;--line:#d8deea}
@media(prefers-color-scheme:dark){:root{--bg:#07090f;--card:#141823;--tx:#f5f5f7;--mut:#9aa3b5;--line:#2b3244}}
*{box-sizing:border-box;margin:0}
body{font:16px -apple-system,system-ui,sans-serif;color:var(--tx);min-height:100dvh;display:grid;place-items:center;padding:20px;
background:radial-gradient(circle at 15% 10%,rgba(10,132,255,.28),transparent 45%),radial-gradient(circle at 90% 90%,rgba(48,209,88,.2),transparent 45%),var(--bg)}
main{width:100%;max-width:380px;background:var(--card);border:1px solid var(--line);border-radius:28px;padding:32px 26px;box-shadow:0 24px 60px rgba(0,0,0,.18)}
svg{display:block;width:100%;height:64px;margin-bottom:20px}
h1{font-size:28px;letter-spacing:-.03em}
p{color:var(--mut);margin:6px 0 22px;font-size:14px}
input,button,a{font:inherit;width:100%;min-height:50px;border-radius:99px;border:1px solid var(--line)}
input{padding:0 16px;background:transparent;color:inherit}
button{margin-top:12px;background:#0A72E8;border:0;color:#fff;font-weight:600;cursor:pointer}
a{display:flex;align-items:center;justify-content:center;margin-top:12px;color:var(--tx);text-decoration:none;font-weight:500}
input:focus-visible,button:focus-visible,a:focus-visible{outline:3px solid #0A84FF;outline-offset:2px}
</style><main>
<svg viewBox="0 0 320 64" preserveAspectRatio="none" aria-hidden="true"><path d="M2 56C40 52 55 36 90 40S145 52 180 30S240 34 268 20S300 10 318 6" fill="none" stroke="#0A84FF" stroke-width="4" stroke-linecap="round"/></svg>
<h1>Calvin Finance</h1><p>MSG</p>
<form method="post" action="/login"><input type="password" name="password" placeholder="Password" aria-label="Password" autocomplete="current-password" enterkeyhint="go" required><button>Masuk</button></form>
<a href="/demo">Lihat demo dengan data dummy</a></main>
<script>
(function(){var f=document.querySelector('form'),m=document.querySelector('main'),s=m.querySelector('svg'),p=s.querySelector('path');
if(matchMedia('(prefers-reduced-motion:reduce)').matches)return;
f.addEventListener('submit',function(e){e.preventDefault();var btn=f.querySelector('button');btn.disabled=true;
var t0=Date.now(),body=new URLSearchParams(new FormData(f)).toString();
fetch('/login',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:body,redirect:'manual'}).then(function(r){
 if(r.type!=='opaqueredirect'&&r.status!==0){return r.text().then(function(h){document.open();document.write(h);document.close()})}
 var b=s.getBoundingClientRect(),o=document.createElementNS('http://www.w3.org/2000/svg','svg');
 o.setAttribute('viewBox','0 0 320 64');o.setAttribute('preserveAspectRatio','none');
 o.innerHTML='<defs><linearGradient id="lf" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2F8CFF" stop-opacity=".4"/><stop offset="1" stop-color="#2F8CFF" stop-opacity="0"/></linearGradient></defs><path id="la" d="'+p.getAttribute('d')+'L318 64L2 64Z" fill="url(#lf)" opacity="0" style="transition:opacity .6s .25s"/><path d="'+p.getAttribute('d')+'" fill="none" stroke="#0A84FF" stroke-width="4" stroke-linecap="round" vector-effect="non-scaling-stroke"/>';
 o.style.cssText='position:fixed;z-index:9;left:'+b.left+'px;top:'+b.top+'px;width:'+b.width+'px;height:'+b.height+'px;margin:0;transition:all .75s cubic-bezier(.3,.8,.2,1)';
 document.body.appendChild(o);m.style.transition='opacity .35s';m.style.opacity=0;o.getBoundingClientRect();
 o.style.left='0';o.style.top='28vh';o.style.width='100vw';o.style.height='44vh';o.querySelector('#la').setAttribute('opacity','1');
 setTimeout(function(){location.replace('/')},Math.max(0,850-(Date.now()-t0)))
}).catch(function(){f.submit()})})})();
</script>"""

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
                d = json.loads(v)
                d.setdefault("debts", PLAN["debts"])  # plan lama belum punya daftar utang
                return d
        except Exception:
            pass
    return PLAN


_dash.load_plan = load_plan

import _fx
_dash.FX = _fx.FX(kv if _dash.STORAGE else None)  # kurs ke rupiah, di-cache di Redis kalau tersambung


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
    out = dict(budgets=b, targets=t, pots=pots, monthly=num(d.get("monthly", 0)))
    out["debts"] = [dict(type="utang" if x.get("type") == "utang" else "piutang", name=str(x["name"])[:60],
                         amount=num(x["amount"]), note=str(x.get("note", ""))[:80]) for x in list(d.get("debts", []))[:60]]
    if isinstance(d.get("savex"), list):  # daftar kosong = tidak ada yang dikeluarkan
        out["savex"] = list(dict.fromkeys(str(a)[:60] for a in d["savex"]))[:40]
    return out


def sign(exp):
    return hmac.new((SECRET + PASSWORD + TOKEN).encode(), exp.encode(), hashlib.sha256).hexdigest()


CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


def too_many(ip):
    """Maksimal 10 percobaan login per IP per 15 menit. Perlu KV; kalau KV mati, hanya jeda 2 detik yang berlaku."""
    if not _dash.STORAGE:
        return False
    try:
        n = int(kv("INCR", "login:" + ip))
        if n == 1:
            kv("EXPIRE", "login:" + ip, 900)
        return n > 10
    except Exception:
        return False


class handler(BaseHTTPRequestHandler):
    def send(self, code, body, ctype="text/html; charset=utf-8", headers=()):
        body = body.encode()
        self.send_response(code)
        for k, v in (("Content-Type", ctype), ("Cache-Control", "no-store"), ("X-Robots-Tag", "noindex"),
                     ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff"),
                     ("Referrer-Policy", "no-referrer"),
                     ("Content-Security-Policy", CSP), ("Strict-Transport-Security", "max-age=31536000"), ("Content-Length", str(len(body))), *headers):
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
        return self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 40000)).decode()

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
                new = json.dumps(clean_plan(json.loads(self.body())), ensure_ascii=False)
                old = kv("GET", "plan")
                if old:  # simpan 20 versi terakhir
                    kv("LPUSH", "plan:history", old)
                    kv("LTRIM", "plan:history", 0, 19)
                kv("SET", "plan", new)
                return self.send(200, '{"ok":true}', "application/json")
            except Exception as e:
                print("plan error:", type(e).__name__)
                return self.send(400, '{"error":"Gagal menyimpan"}', "application/json")
        ip = self.headers.get("X-Forwarded-For", "?").split(",")[0].strip()[:45]
        if too_many(ip):
            return self.send(429, LOGIN.replace("MSG", "Terlalu banyak percobaan. Coba lagi 15 menit."))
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
            stale = False
            if age > 300 or ("refresh" in q and age > 30):  # tombol Refresh dibatasi 30 detik
                try:
                    CACHE.update(raw=[_dash.fetch("accounts", TOKEN), _dash.fetch("categories", TOKEN),
                                      _dash.fetch_records(TOKEN)], at=time.time())
                except Exception as e:
                    if "raw" not in CACHE:
                        raise
                    stale = True
                    print("wallet error:", str(e).split(":")[0])
            data = _dash.build(*CACHE["raw"], TZ)  # dibangun ulang tiap request, jadi limit baru langsung tampil
            data.update(fetched=CACHE["at"], stale=stale)
            self.send(200, json.dumps(data), "application/json")
        except Exception as e:
            print("data error:", type(e).__name__, str(e).split(":")[0])
            self.send(500, '{"error":"Gagal mengambil data. Coba lagi."}', "application/json")
