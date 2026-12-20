"""Kurs mata uang ke rupiah (IDR).

Sumber : @fawazahmed0/currency-api (gratis, tanpa API key, ada fiat + kripto + TWD).
         Utama jsDelivr, cadangan currency-api.pages.dev (Cloudflare).
Cache  : memori + Redis (Upstash). Kurs tanggal lampau tidak pernah berubah, jadi disimpan permanen.
         Kurs terbaru disegarkan paling cepat tiap jam.
Aturan : - transaksi memakai kurs pada tanggal transaksi (pengeluaran lama tidak berubah tiap hari)
         - saldo akun memakai kurs terbaru
         - selalu pakai URL bertanggal, jangan "@latest" (jsDelivr menyimpan alias itu sampai 7 hari)
File berawalan "_" di folder api tidak dijadikan fungsi oleh Vercel.
"""
import json, threading, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timedelta, timezone

BASE = "IDR"
URLS = ("https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@{d}/v1/currencies/{c}.json",
        "https://{d}.currency-api.pages.dev/v1/currencies/{c}.json")
ALIAS = {"USDT": "USD", "USDC": "USD"}  # cadangan kalau kurs stablecoin aslinya gagal diambil
FIAT = {"USD", "CNY", "SGD", "CHF", "TWD", "EUR", "JPY", "GBP", "AUD", "MYR", "HKD", "KRW", "THB", "CAD", "NZD"}
LATEST_TTL = 3600          # detik
NEAR_DAYS = 10             # hari tetangga yang boleh dipakai kalau kurs hari itu tidak ada (akhir pekan, libur)
BUDGET = 6.0               # detik maksimal untuk mengambil kurs per request (Vercel punya batas waktu)


def _rate_from(data, code):
    v = (data.get(code.lower()) or {}).get(BASE.lower())
    v = float(v)
    return v if v > 0 else None


def http_rate(code, day):
    """IDR per 1 unit `code` pada tanggal `day` (YYYY-MM-DD). None kalau gagal."""
    for u in URLS:
        try:
            req = urllib.request.Request(u.format(d=day, c=code.lower()), headers={"User-Agent": "calvin-finance"})
            with urllib.request.urlopen(req, timeout=5) as r:
                return _rate_from(json.load(r), code)
        except Exception:
            continue
    return None


class FX:
    def __init__(self, kv=None, fetch=http_rate, budget=BUDGET):
        self.kv, self.fetch, self.budget = kv, fetch, budget
        self.hist = {}      # {kode: {"YYYY-MM-DD": kurs}}
        self.last = {}      # {kode: (kurs, epoch, "YYYY-MM-DD")}
        self.loaded = set()
        self.fail = {}      # {(kode, tanggal): epoch} percobaan yang gagal; tidak diulang selama 1 jam
        self.lock = threading.Lock()
        self.approx = 0     # jumlah transaksi yang memakai kurs perkiraan (tetangga / terbaru)
        self.pending = 0    # jumlah (mata uang, tanggal) yang belum sempat diambil
        self.asof = None

    # ---------- penyimpanan ----------
    def _key(self, c): return f"fx:{c}"

    def _load(self, c):
        if c in self.loaded:
            return
        self.loaded.add(c)
        self.hist.setdefault(c, {})
        if not self.kv:
            return
        try:
            flat = self.kv("HGETALL", self._key(c)) or []
            for k, v in zip(flat[::2], flat[1::2]):
                if k == "L":
                    r, ts, ds = v.split("|")
                    self.last[c] = (float(r), float(ts), ds)
                else:
                    self.hist[c][k] = float(v)
        except Exception:
            pass

    def _save(self, c, pairs):
        if not self.kv or not pairs:
            return
        items = list(pairs.items())
        try:
            for i in range(0, len(items), 100):
                args = [x for kv_ in items[i:i + 100] for x in kv_]
                self.kv("HSET", self._key(c), *args)
        except Exception:
            pass

    # ---------- pengambilan ----------
    def _ok(self, c, r):
        """Penjaga sederhana: tolak angka yang jelas salah skala."""
        if r is None or r <= 0:
            return False
        ref = self.last.get(c)
        if ref:
            lo, hi = (0.6, 1.6) if c in FIAT else (0.05, 20)
            if not lo <= r / ref[0] <= hi:
                return False
        if c in ALIAS and ALIAS[c] in self.last:
            if abs(r / self.last[ALIAS[c]][0] - 1) > 0.1:  # stablecoin harus dekat USD
                return False
        return True

    def _fetch_latest(self, c):
        today = datetime.now(timezone.utc).date()
        for back in range(4):  # file hari ini kadang belum terbit
            d = (today - timedelta(days=back)).isoformat()
            r = self.fetch(c, d)
            if r is not None and (c in self.last and self._ok(c, r) or c not in self.last and r > 0):
                with self.lock:
                    self.last[c] = (r, time.time(), d)
                return c, d, r
        return None

    def _fetch_day(self, c, d):
        r = self.fetch(c, d)
        if self._ok(c, r):
            with self.lock:
                self.hist[c][d] = r
            return c, d, r
        self.fail[(c, d)] = time.time()
        return None

    def prepare(self, needs, codes):
        """needs: {(kode, date)} untuk transaksi; codes: semua kode asing (untuk kurs terbaru/saldo)."""
        t0 = time.time()
        self.approx = self.pending = 0
        codes = {c for c in codes if c != BASE}
        codes |= {ALIAS[c] for c in codes if c in ALIAS}
        needs = {(c, d.isoformat() if hasattr(d, "isoformat") else d) for c, d in needs if c != BASE}
        needs |= {(ALIAS[c], d) for c, d in needs if c in ALIAS}
        for c in codes | {c for c, _ in needs}:
            self._load(c)
        pool = ThreadPoolExecutor(max_workers=12)
        try:
            # tahap 1: kurs terbaru (dipakai juga oleh penjaga)
            old = [c for c in codes if c not in self.last or time.time() - self.last[c][1] > LATEST_TTL]
            fs = [pool.submit(self._fetch_latest, c) for c in old]
            wait(fs, timeout=max(0.5, self.budget * 0.5))
            for f in fs:
                if f.done() and f.result():
                    c, d, r = f.result()
                    self._save(c, {"L": f"{r}|{time.time()}|{d}"})
            # tahap 2: kurs historis yang belum ada
            todo = sorted((c, d) for c, d in needs if d not in self.hist.get(c, {})
                          and time.time() - self.fail.get((c, d), 0) > 3600)
            fs = [pool.submit(self._fetch_day, c, d) for c, d in todo]
            wait(fs, timeout=max(0.5, self.budget - (time.time() - t0)))
            new = {}
            for f in fs:
                if f.done() and f.result():
                    c, d, r = f.result()
                    new.setdefault(c, {})[d] = r
            for c, p in new.items():
                self._save(c, p)
        finally:
            pool.shutdown(wait=False, cancel_futures=True)
        # pending = belum sempat dicoba (kehabisan waktu). Yang sudah dicoba dan gagal ditangani kurs tetangga.
        self.pending = sum(1 for c, d in needs if d not in self.hist.get(c, {}) and (c, d) not in self.fail
                           and c not in ALIAS and self.latest(c) is not None)
        ds = [v[2] for c, v in self.last.items() if c in codes]
        self.asof = min(ds) if ds else None

    # ---------- pencarian ----------
    def latest(self, c):
        c = c.upper()
        if c == BASE:
            return 1.0
        if c in self.last:
            return self.last[c][0]
        if c in ALIAS and ALIAS[c] in self.last:
            return self.last[ALIAS[c]][0]
        return None

    def on(self, c, day):
        c = c.upper()
        if c == BASE:
            return 1.0
        d = day.isoformat() if hasattr(day, "isoformat") else day
        h = self.hist.get(c, {})
        if d in h:
            return h[d]
        base = date.fromisoformat(d)
        for k in range(1, NEAR_DAYS + 1):          # tetangga: mundur dulu, lalu maju
            for s in (-k, k):
                v = h.get((base + timedelta(days=s)).isoformat())
                if v:
                    self.approx += 1
                    return v
        if c in ALIAS:
            return self.on(ALIAS[c], day)
        self.approx += 1
        return self.latest(c)
