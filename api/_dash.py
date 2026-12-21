#!/usr/bin/env python3
"""Dashboard keuangan lokal dari Wallet by BudgetBakers (REST API).

Jalankan:
  1. Buat file .env di folder ini, isi satu baris:  WALLET_API_TOKEN=token_kamu
     (atau: export WALLET_API_TOKEN=token_kamu)
  2. python wallet_dashboard.py
  3. Browser terbuka di http://localhost:8765

Opsi: --demo (data contoh)  --port 9000  --tz 8  --no-browser
Hanya butuh Python 3.8+, tanpa library tambahan. Server hanya aktif di komputer ini,
token tidak pernah dikirim ke browser.
"""
import argparse, json, os, random, re, sys, threading, time, urllib.error, urllib.parse, urllib.request, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from calendar import monthrange
from collections import Counter, defaultdict
from _logos import LOGOS
from datetime import date, datetime, timedelta, timezone

try:
    import _fx  # kurs mata uang ke rupiah (api/_fx.py)
except ImportError:
    _fx = None
FX = None  # diisi api/index.py (dengan cache Redis); kalau kosong dibuat otomatis tanpa Redis
CRYPTO = {"BTC", "ETH", "USDT", "USDC", "BNB", "SOL", "XRP", "ADA", "DOGE", "LTC", "TRX", "DOT", "TON"}


def get_fx():
    global FX
    if FX is None and _fx:
        FX = _fx.FX()
    return FX

BASE = "https://rest.budgetbakers.com/wallet/v1/api/"
TRANSFER_CAT = "5c5c4e21-00c8-8000-8000-000000000000"
# Record penyesuaian nilai aset (snapshot bulanan): dihitung di net worth, tapi bukan pemasukan/pengeluaran
# Tandai di Wallet lewat label (atau nama kategori) persis salah satu kata ini
LOAN_WORDS = {"pinjaman", "loan", "utang", "hutang", "piutang", "借款", "借贷", "贷款"}
REFUND_WORDS = {"refund", "refunds", "reimburse", "reimbursement", "pengembalian", "退款", "报销"}
PAYLATER = re.compile(r"pay\s?later|\bspay|kredivo|akulaku", re.I)
BAYAR = re.compile(r"bayar|tagihan|cicil|lunas|pelunasan|还款", re.I)
PIUTANG_AKUN = re.compile(r"piutang|应收", re.I)
ADJ_CATS = {"Kenaikan nilai aset", "Penurunan nilai aset"}
FETCH_FROM = date(2025, 9, 1)  # data Wallet mulai Okt 2025, tidak perlu tarik lebih jauh
STORAGE = False  # diisi api/index.py kalau database tersambung
SAVINGS_START = (2026, 12)  # Month Wallet tracking began
NEED = {"need", "needs", "kebutuhan", "需要", "必需"}
WANT = {"want", "wants", "keinginan", "想要"}


# ---------- ambil data ----------
def fetch(path, token, extra=None):
    out, offset = [], 0
    while True:
        q = urllib.parse.urlencode([("limit", 100), ("offset", offset)] + list(extra or []))
        req = urllib.request.Request(f"{BASE}{path}?{q}", headers={
            "Authorization": f"Bearer {token}", "Accept": "application/json"})
        for _ in range(4):
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    d = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code in (409, 429):  # sync awal / rate limit: tunggu lalu ulang
                    time.sleep(5 if e.code == 409 else 10)  # total tunggu dibatasi
                    continue
                raise RuntimeError(f"HTTP {e.code} on /{path}: {e.read()[:200].decode(errors='ignore')}")
        else:
            raise RuntimeError(f"Failed to fetch /{path} after several attempts.")
        items = d.get(path)
        if items is None:
            items = next((v for v in d.values() if isinstance(v, list)), [])
        items = [x for x in items if isinstance(x, dict)]
        out += items
        print(f"  /{path}: {len(out)}", end="\r")
        total_n = d.get("total")
        if not items:
            print(); return out
        if d.get("nextOffset") is not None:
            offset = d["nextOffset"]
        else:
            offset += len(items)
            if (total_n is not None and offset >= total_n) or (total_n is None and len(items) < 20):
                print(); return out


def fetch_records(token):
    """API Wallet hanya mengembalikan ~90 hari terakhir kalau tanpa filter tanggal, dan membatasi
    lebar rentang. Jadi tarik per jendela 180 hari, mundur sampai 5 tahun, lalu gabungkan."""
    today = datetime.now(timezone.utc).replace(tzinfo=None).date()
    end = today + timedelta(days=2)
    seen, out, empty = set(), [], 0
    for _ in range(11):
        start = end - timedelta(days=180)
        items = fetch("records", token, [("recordDate", f"gte.{start.isoformat()}"),
                                         ("recordDate", f"lt.{end.isoformat()}")])
        new = [r for r in items if r.get("id") not in seen]
        for r in new: seen.add(r.get("id"))
        out += new
        empty = empty + 1 if not new else 0
        if empty >= 2 or start <= FETCH_FROM: break
        end = start
    return out


# ---------- data contoh ----------
def demo():
    random.seed(7)
    cats = {n: f"c{i}" for i, n in enumerate(["餐饮", "超市买菜", "交通", "娱乐", "订阅", "房租", "购物", "医疗", "工资"])}
    cat_list = [{"id": v, "name": k} for k, v in cats.items()]
    spec = [("SeaBank", 6.2e6, "General"), ("BCA", 3.1e6, "General"), ("BRI", 0.9e6, "General"),
            ("Bank Jago", 1.4e6, "General"), ("iwip", 0.6e6, "General"), ("比特币", 2e6, "Investment")]
    accs, recs, now = [], [], datetime.now(timezone.utc)
    for i, (n, init, t) in enumerate(spec):
        accs.append({"id": f"a{i}", "name": n, "accountType": t, "currencyCode": "IDR", "archived": False,
                     "excludeFromStats": False, "isInvestmentAccount": t == "Investment", "_init": init})
    for mb in range(13):
        base = (now.replace(day=1) - timedelta(days=30 * mb))
        y, m = base.year, base.month
        days = monthrange(y, m)[1]
        recs.append(rec("a0", 8.5e6, y, m, min(25, days), cats["工资"], "Gaji", []))
        recs.append(rec("a0", -1.5e6, y, m, 3, cats["房租"], "Kos", ["need"]))
        for _ in range(random.randint(28, 42)):
            n, w = random.choice([("餐饮", 55e3), ("超市买菜", 120e3), ("交通", 30e3), ("娱乐", 90e3),
                                  ("订阅", 60e3), ("购物", 220e3), ("医疗", 150e3)])
            amt = -round(random.uniform(.4, 1.8) * w, -3)
            lab = ["want"] if n in ("娱乐", "购物", "订阅") else ["need"]
            recs.append(rec(random.choice(["a0", "a1", "a3", "a4"]), amt, y, m, random.randint(1, days),
                            cats[n], random.choice(["Indomaret", "Alfamart", "Gojek", "Resto GNC 8", "Netflix", "Tokopedia"]), lab))
    recs = [r for r in recs if r["recordDate"] <= now.strftime("%Y-%m-%dT%H:%M:%SZ")]
    for a in accs:
        s = sum(r["amount"]["value"] for r in recs if r["accountId"] == a["id"])
        a["balance"] = {"currentBalance": a.pop("_init") + s}
    return accs, cat_list, recs


def rec(acc, amt, y, m, d, cat, name, labels):
    return {"accountId": acc, "amount": {"value": amt, "currencyCode": "IDR"}, "categoryId": cat,
            "counterParty": name, "recordDate": f"{y}-{m:02d}-{d:02d}T05:00:00Z",
            "labels": [{"name": l} for l in labels]}


# ---------- anggaran, kebocoran, target ----------
DEFAULT_PLAN = {
    "_cara_isi": "Isi limit bulanan (Rupiah, tanpa titik). 0 = belum diatur. '休假' menghitung semua '休假·...'. Simpan, lalu klik Refresh.",
    "budgets": {k: 0 for k in ["外出就餐", "非必需食品", "饮用水", "请客", "护肤与个护", "洗衣", "日用品", "话费",
                               "学费", "学习用品", "家用汇款", "游戏比赛", "休假", "服装鞋履", "数码电器"]},
    "pots": [{"name": n, "accounts": [], "amounts": {}} for n in ["Dana darurat", "Liquid harian", "Investasi"]],
    "targets": [{"name": "Dana darurat", "amount": 0, "accounts": ["SeaBank"], "deadline": "2027-12"}],
}


def load_plan():
    p = os.path.join(HERE, "budget.json")
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_PLAN, f, ensure_ascii=False, indent=2)
    with open(p, encoding="utf-8") as f:
        return json.load(f)


def plan_data(R, accounts, now, plan=None):
    plan = plan or load_plan()
    cur = now.year * 12 + now.month
    share = now.day / monthrange(now.year, now.month)[1]
    ex = [r for r in R if not r["tr"] and (r["v"] < 0 or r["rf"])]
    mk = lambda r: r["d"].year * 12 + r["d"].month
    this = [r for r in ex if mk(r) == cur]
    spent = defaultdict(float)
    for r in this:
        spent[r["cat"]] += -r["v"]

    budgets = []
    for name, limit in plan.get("budgets", {}).items():
        v = sum(x for c, x in spent.items() if c == name or c.startswith(name + "·"))
        v = max(v, 0)
        if limit > 0 or v > 0:
            budgets.append(dict(name=name, limit=limit, spent=v, pace=share))
    budgets.sort(key=lambda b: (-(b["spent"] / b["limit"] if b["limit"] > 0 else 0), -b["spent"]))

    lim = [b for b in budgets if b["limit"] > 0]
    L_, S_ = sum(b["limit"] for b in lim), sum(b["spent"] for b in lim)
    days_left = monthrange(now.year, now.month)[1] - now.day + 1  # hari ini ikut dihitung
    allow = dict(limit=L_, spent=S_, left=L_ - S_, days=days_left,
                 perday=max(L_ - S_, 0) / days_left, avg=S_ / max(now.day, 1))

    leaks = []
    first_full = SAVINGS_START[0] * 12 + SAVINGS_START[1]
    past = sorted({mk(r) for r in ex if max(cur - 3, first_full) <= mk(r) < cur})
    for c, v in spent.items():
        if past:
            avg = sum(-r["v"] for r in ex if r["cat"] == c and mk(r) in past) / len(past)
            extra = v - avg * share
            if avg > 0 and v > avg * share * 1.25 and extra >= 20000:
                leaks.append(dict(name=c, why=f"Running above the {len(past)}-month average pace", v=extra))
        small = [-r["v"] for r in this if r["cat"] == c and 0 < -r["v"] <= 50000]
        if len(small) >= 4:
            leaks.append(dict(name=c, why=f"{len(small)} small purchases (50k or less) this month", v=sum(small)))
    leaks.sort(key=lambda x: -x["v"])

    bal = {a["name"]: a["value"] for a in accounts}
    targets = []
    for t in plan.get("targets", []):
        if t.get("amount", 0) <= 0:
            continue
        have = sum(bal.values()) if "*" in t.get("accounts", []) else sum(bal.get(n, 0) for n in t.get("accounts", []))
        left, per = max(t["amount"] - have, 0), None
        if t.get("deadline"):
            y, m = map(int, t["deadline"].split("-")[:2])
            months = y * 12 + m - cur
            per = left / months if months > 0 else left
        targets.append(dict(logo=next((u for rx, u in LOGOS if "darurat" in rx and re.search(rx, t["name"], re.I)), ""), name=t["name"], amount=t["amount"], have=have, per=per,
                            deadline=t.get("deadline", ""), missing=[n for n in t.get("accounts", []) if n != "*" and n not in bal]))
    left_bal, pots = {n: max(v, 0) for n, v in bal.items()}, []
    src = plan.get("pots", [])
    parts = [{} for _ in src]
    for i, p in enumerate(src):  # nominal tetap dulu
        for n, amt in p.get("amounts", {}).items():
            if n in left_bal:
                take = min(amt, left_bal[n])
                left_bal[n] -= take
                parts[i][n] = take
    for i, p in enumerate(src):  # lalu sisa saldo
        for n in p.get("accounts", []):
            if left_bal.get(n, 0) > 0:
                parts[i][n] = parts[i].get(n, 0) + left_bal[n]
                left_bal[n] = 0
    for p, pt in zip(src, parts):
        short = [n for n, amt in p.get("amounts", {}).items() if amt > pt.get(n, 0)]
        pots.append(dict(name=p["name"], value=sum(pt.values()), short=short,
                         parts=[dict(name=n, value=v) for n, v in pt.items() if v > 0]))
    unassigned = sum(left_bal.values())
    return dict(pots=pots, unassigned=unassigned, budgets=budgets, allow=allow, leaks=leaks[:6], targets=targets, history=len(past), raw=plan, storage=STORAGE)


# ---------- hitung ----------
def build(accs, cats, recs, tz, plan=None):
    # akun "Utang" di Wallet itu Shopee PayLater
    accs = [dict(a, name="Shopee PayLater") if re.fullmatch(r"(akun )?h?utang", a["name"].strip(), re.I) else a for a in accs]
    off = timedelta(hours=tz)
    now = datetime.now(timezone.utc).replace(tzinfo=None) + off
    cmap = {c["id"]: c.get("name", "?") for c in cats}
    kmap = {c["id"]: str(c.get("cardinality") or "").lower() for c in cats}  # need / want / must dari kategori
    cur = "IDR"  # semua angka dashboard dalam rupiah; mata uang lain dikonversi lewat api/_fx.py
    fx = get_fx()
    aname = {a["id"]: a["name"] for a in accs}
    live = {a["id"]: a for a in accs if not a.get("archived") and not a.get("excludeFromStats")}
    acur = {i: (a.get("currencyCode") or cur).upper() for i, a in live.items()}

    P = []  # record mentah: (record, tanggal lokal, mata uang asli, nilai asli)
    for r in recs:
        if r.get("accountId") not in live:
            continue
        amt = r["amount"]
        c = ((amt.get("currencyCode") if isinstance(amt, dict) else None) or acur[r["accountId"]]).upper()
        d = datetime.fromisoformat(r["recordDate"].replace("Z", "+00:00")).replace(tzinfo=None) + off
        P.append((r, d, c, amt["value"] if isinstance(amt, dict) else amt))

    foreign = ({c for c in acur.values()} | {p[2] for p in P}) - {cur}
    if fx and foreign:
        fx.prepare({(c, d.date()) for _, d, c, _v in P if c != cur}, foreign)
    rate_now = lambda c: 1.0 if c == cur else (fx.latest(c) if fx else None)
    rate_on = lambda c, day: 1.0 if c == cur else (fx.on(c, day) if fx else None)
    missing = sorted(c for c in foreign if rate_now(c) is None)  # tanpa kurs: tidak dihitung, tapi diberi catatan
    use = {i: a for i, a in live.items() if acur[i] not in missing}

    R = []
    for r, d, c, vo in P:
        if r.get("accountId") not in use or c in missing:
            continue
        v, vn = vo * rate_on(c, d.date()), vo * rate_now(c)  # v: kurs hari transaksi, vn: kurs hari ini (untuk net worth)
        cobj = r.get("category") if isinstance(r.get("category"), dict) else {}
        cid = r.get("categoryId") or cobj.get("id")
        cname = cmap.get(cid) or cobj.get("name")
        tr = bool(r.get("transfer")) or cid == TRANSFER_CAT or cname in ADJ_CATS
        labs = {(l.get("name") or "").lower() for l in (r.get("labels") or [])}
        names = labs | {(cname or "").lower()}
        loan = not tr and bool(names & LOAN_WORDS)  # bukan arus kas, tetap memengaruhi saldo
        # belanja pakai paylater = pengeluaran biasa, bukan pinjaman (walau kategorinya "utang")
        if loan and vo < 0:
            teks = " ".join([r.get("counterParty") or "", r.get("note") or "", *labs])
            if PAYLATER.search(aname[r["accountId"]]) or (PAYLATER.search(teks) and not BAYAR.search(teks)):
                loan = False
        rf = not tr and not loan and vo > 0 and bool(names & REFUND_WORDS)  # mengurangi pengeluaran
        tr = tr or loan
        card = kmap.get(cid) or str(cobj.get("cardinality") or "").lower()
        if card in ("need", "must"): labs.add("need")
        elif card == "want": labs.add("want")
        R.append(dict(loan=loan, rf=rf, id=r.get("id") or f"{r['accountId']}:{r['recordDate']}:{vo}", v=v, vn=vn, vo=vo, ccy=c,
                      rt=(v / vo if vo else rate_on(c, d.date())), d=d, tr=tr,
                      acc=r["accountId"], cat=cmap.get(cid) or cobj.get("name") or "Uncategorized",
                      who=r.get("counterParty") or r.get("note") or cmap.get(cid, "?"),
                      orang=(r.get("counterParty") or r.get("note") or "").strip(),
                      note=r.get("note") or "", labs=labs))

    def bal(a):
        b = a.get("balance") or {}
        return float(b.get("currentBalance", 0) or 0) * rate_now(acur.get(a["id"], cur))

    total = sum(bal(a) for a in use.values())

    def kind(a):
        s = f"{a['name']} {a.get('accountType','')}".lower()
        if re.search(r"btc|bitcoin|比特币|usdt|crypto|kripto|eth", s) or acur.get(a["id"]) in CRYPTO: return "Crypto"
        if a.get("isInvestmentAccount") or "invest" in s: return "Investments"
        return "Cash & bank"

    accounts = sorted([dict(name=a["name"], value=bal(a), kind=kind(a), logo=next((u for rx, u in LOGOS if re.search(rx, a["name"], re.I)), "")) for a in use.values()], key=lambda x: -x["value"])
    kinds = defaultdict(float)
    for a in accounts: kinds[a["kind"]] += a["value"]

    # utang & piutang: pinjaman dijumlahkan per nama. Uang keluar > masuk = dia utang ke kita, sebaliknya kita yang utang
    akun_piutang = {a["name"] for a in accounts if a["value"] > 0 and PIUTANG_AKUN.search(a["name"])}
    orang = defaultdict(list)
    for r in sorted(R, key=lambda x: x["d"]):
        if r["loan"] and aname[r["acc"]] not in akun_piutang:
            orang[r["orang"].casefold()].append(r)
    piutang = [dict(name=a["name"], amount=a["value"], akun=True, items=[]) for a in accounts if a["name"] in akun_piutang]
    utang = [dict(name=a["name"], amount=-a["value"], akun=True, items=[]) for a in accounts if a["value"] <= -1]
    for rs in orang.values():
        net = sum(r["v"] for r in rs)
        if abs(net) < 1:  # sudah lunas
            continue
        (piutang if net < 0 else utang).append(dict(
            name=rs[-1]["orang"], amount=abs(net), akun=False,
            items=[dict(date=r["d"].date().isoformat(), v=r["v"], account=aname[r["acc"]],
                        note=r["note"] if r["note"] != r["orang"] else "") for r in reversed(rs)]))
    isi = [x for x in (plan or load_plan()).get("debts", []) if x.get("amount", 0) > 0]  # diisi lewat tombol Edit
    nama = {x["name"].casefold() for x in isi}
    akun_utang = {x["name"].casefold() for x in utang if x["akun"]}
    saldo = sum(x["amount"] for x in piutang if x["akun"])
    punya_piutang = any(x["type"] == "piutang" for x in isi)
    piutang = [x for x in piutang if x["name"].casefold() not in nama and not (punya_piutang and (x["akun"] or not x["name"]))]
    utang = [x for x in utang if x["akun"] or x["name"].casefold() not in nama]
    for x in isi:
        if x["type"] == "piutang" or x["name"].casefold() not in akun_utang:
            (piutang if x["type"] == "piutang" else utang).append(
                dict(name=x["name"], amount=x["amount"], akun=False, ket=x.get("note", ""), items=[]))
    sisa = saldo - sum(x["amount"] for x in isi if x["type"] == "piutang")
    if punya_piutang and sisa >= 1:
        piutang.append(dict(name="Belum dirinci", amount=sisa, akun=True, items=[]))
    debts = dict(piutang=sorted(piutang, key=lambda x: -x["amount"]), utang=sorted(utang, key=lambda x: -x["amount"]))

    def madd(y, m, k):
        i = y * 12 + m - 1 + k
        return i // 12, i % 12 + 1

    cy, cm = now.year, now.month
    months = [madd(cy, cm, k) for k in range(-11, 1)]
    ML = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    networth = []
    print(f"  [cek] akun: {len(use)}, record terbaca: {len(R)} dari {len(recs)} "
          f"({min((r['d'] for r in R), default=None)} s/d {max((r['d'] for r in R), default=None)})")
    first_d = min((r["d"] for r in R), default=now)
    k0 = min(first_d.year * 12 + first_d.month - 1, cy * 12 + cm - 1)
    nw_months = [(i // 12, i % 12 + 1) for i in range(k0, cy * 12 + cm)]
    for (y, m) in nw_months:
        ny, nm = madd(y, m, 1)
        end = datetime(ny, nm, 1)
        after = sum(r["vn"] for r in R if r["d"] >= end) if (y, m) != (cy, cm) else 0
        lbl = ML[m - 1] if y == cy else f"{ML[m - 1]} {str(y)[2:]}"
        networth.append(dict(l=lbl, v=total - after, g=None))
    for i in range(1, len(networth)):
        networth[i]["g"] = networth[i]["v"] - networth[i - 1]["v"]

    inc, exp = defaultdict(float), defaultdict(float)
    for r in R:
        if r["tr"]: continue
        k = (r["d"].year, r["d"].month)
        if r["v"] > 0 and not r["rf"]: inc[k] += r["v"]
        else: exp[k] += -r["v"]
    monthly = [dict(l=ML[m - 1], inc=inc[(y, m)], exp=exp[(y, m)]) for (y, m) in months]

    # kategori yang dikeluarkan dari savings rate (bawaan: 家用汇款). Plan boleh menimpa lewat "savex".
    pl = plan or load_plan()
    savex = [str(x) for x in pl["savex"]] if isinstance(pl.get("savex"), list) else ["家用汇款"]
    in_ex = lambda c: any(c == n or c.startswith(n + "·") for n in savex)
    exx = defaultdict(float)
    for r in R:
        if not r["tr"] and (r["v"] < 0 or r["rf"]) and in_ex(r["cat"]):
            exx[(r["d"].year, r["d"].month)] += -r["v"]

    ys = sorted({k[0] for k, v in list(inc.items()) + list(exp.items()) if v > 0})
    monthly_y = {str(y): [dict(l=ML[m - 1], inc=inc.get((y, m), 0), exp=exp.get((y, m), 0)) for m in range(1, 13)] for y in ys}

    cur_k, prev_k = months[-1], months[-2]
    cx = defaultdict(float); px = defaultdict(float); acc_x = defaultdict(float)
    nw = defaultdict(float); who = defaultdict(float); tops = []
    ndays = monthrange(cy, cm)[1]
    pdays = monthrange(*prev_k)[1]
    cd, pd = [0.0] * ndays, [0.0] * pdays
    for r in R:
        if r["tr"] or (r["v"] >= 0 and not r["rf"]): continue
        k, a = (r["d"].year, r["d"].month), -r["v"]
        if k == cur_k:
            cx[r["cat"]] += a; acc_x[aname[r["acc"]]] += a; who[r["who"]] += a; cd[r["d"].day - 1] += a
            if a > 0: tops.append(dict(d=f"{r['d'].day} {ML[r['d'].month-1]}", n=r["who"], c=r["cat"], v=a))
            if r["labs"] & NEED: nw["need"] += a
            elif r["labs"] & WANT: nw["want"] += a
            else: nw["other"] += a
        elif k == prev_k:
            px[r["cat"]] += a; pd[r["d"].day - 1] += a
    cum = lambda xs, n: [sum(xs[:i + 1]) for i in range(n)]
    today = now.day
    I, E = inc[cur_k], exp[cur_k]
    pn = networth[-2]["v"] if len(networth) > 1 else None  # None = belum ada pembanding
    start_i = min(SAVINGS_START[0] * 12 + SAVINGS_START[1] - 1, cy * 12 + cm - 1)
    rate_months = []
    for i in range(start_i, cy * 12 + cm):
        ry, rm = i // 12, i % 12 + 1
        ri, rexp = inc[(ry, rm)], exp[(ry, rm)]
        rx = min(exx[(ry, rm)], rexp)
        rate_months.append(dict(l=f"{ML[rm-1]} {ry}", short=f"{ML[rm-1]} '{str(ry)[2:]}",
                                v=(ri - rexp) / ri if ri > 0 else None, inc=ri, exp=rexp,
                                ex=rx, exp2=rexp - rx, v2=(ri - (rexp - rx)) / ri if ri > 0 else None))
    rate = rate_months[-1]["v"] if rate_months else None
    return dict(
        plan=plan_data(R, accounts, now, plan),
        cur=cur, month=f"{['January','February','March','April','May','June','July','August','September','October','November','December'][cm-1]} {cy}",
        updated=now.strftime("%d/%m/%Y %H:%M"), total=total, prevTotal=pn, networth=networth,
        debts=debts, accounts=accounts, kinds=[dict(name=k, value=v) for k, v in kinds.items()],
        inc=I, exp=E, rate=rate, rates=rate_months, savex=savex, years=ys, monthlyY=monthly_y, monthly=monthly,
        cats=[dict(name=k, v=v, p=px.get(k, 0)) for k, v in sorted(cx.items(), key=lambda x: -x[1]) if v > 0],
        prevOnly=[dict(name=k, v=0, p=v) for k, v in px.items() if k not in cx],
        cum=cum(cd, today), prevCum=cum(pd, pdays), days=ndays, today=today,
        avg=E / max(today, 1), proj=E / max(today, 1) * ndays,
        tops=sorted(tops, key=lambda x: -x["v"])[:8],
        byAcc=[dict(name=k, value=v) for k, v in sorted(acc_x.items(), key=lambda x: -x[1])],
        needwant=dict(nw) if (nw["need"] or nw["want"]) else None,
        who=[dict(name=k, value=v) for k, v in sorted(who.items(), key=lambda x: -x[1])[:6]],
        expenses=[dict(id=r["id"], date=r["d"].date().isoformat(), name=r["who"], category=r["cat"],
                       account=aname[r["acc"]], note=r["note"], amount=-abs(r["v"]) if r["rf"] else abs(r["v"]),
                       type="loan" if r["loan"] else "refund" if r["rf"] else "adjustment" if r["cat"] in ADJ_CATS else "transfer" if r["tr"] else "income" if r["v"] > 0 else "expense",
                       **({"ccy": r["ccy"], "orig": abs(r["vo"]), "rate": r["rt"]} if r["ccy"] != cur else {}))
                  for r in sorted(R, key=lambda x: x["d"], reverse=True)],
        fx=dict(base=cur, rates={c: rate_now(c) for c in sorted(foreign) if c not in missing}, missing=missing,
                asof=fx.asof if fx else None, approx=fx.approx if fx else 0, pending=fx.pending if fx else 0) if foreign else None,
        ledgerCategories=sorted({r["cat"] for r in R}),
        expenseCategories=sorted({r["cat"] for r in R if not r["tr"] and r["v"] < 0}),
        expenseAccounts=sorted({aname[r["acc"]] for r in R}),
    )


HERE = os.path.dirname(os.path.abspath(__file__))
ST = {"data": None}
LOCK = threading.Lock()


def get_token():
    t = os.environ.get("WALLET_API_TOKEN", "").strip()
    p = os.path.join(HERE, ".env")
    if not t and os.path.exists(p):
        for ln in open(p, encoding="utf-8"):
            k, _, v = ln.strip().partition("=")
            if k.strip() == "WALLET_API_TOKEN":
                t = v.strip().strip("\"'")
    return t


def get_data(a, refresh):
    """Pertama kali: pakai raw.json kalau ada (instan). Tombol Perbarui: tarik ulang dari Wallet."""
    with LOCK:
        if ST["data"] and not refresh:
            return ST["data"]
        raw_path = os.path.join(HERE, a.raw)
        if a.demo:
            raw, at = demo(), time.time()
        elif not refresh and os.path.exists(raw_path):
            raw, at = json.load(open(raw_path, encoding="utf-8")), os.path.getmtime(raw_path)
        else:
            tok = get_token()
            if not tok:
                raise RuntimeError("Wallet token is missing. Create a .env file with WALLET_API_TOKEN=your_token")
            print("Mengambil data dari Wallet...")
            raw = [fetch("accounts", tok), fetch("categories", tok), fetch_records(tok)]
            json.dump(raw, open(raw_path, "w", encoding="utf-8"))
            at = time.time()
        d = build(*raw, a.tz)
        d["fetched"] = at
        ST["data"] = d
        return d


class H(BaseHTTPRequestHandler):
    a = None

    def log_message(self, *x):
        pass

    def reply(self, code, body, ctype):
        b = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.headers.get("Host", "").split(":")[0] not in ("localhost", "127.0.0.1"):
            return self.reply(403, "Forbidden", "text/plain")
        u = urllib.parse.urlparse(self.path)
        if u.path == "/":
            return self.reply(200, TEMPLATE, "text/html; charset=utf-8")
        if u.path == "/api/data":
            try:
                d = get_data(self.a, "refresh" in urllib.parse.parse_qs(u.query))
                return self.reply(200, json.dumps(d, ensure_ascii=False), "application/json; charset=utf-8")
            except (Exception, SystemExit) as e:
                return self.reply(500, json.dumps({"error": str(e)}), "application/json")
        self.reply(404, "Not found", "text/plain")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="pakai data contoh")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--tz", type=float, default=8, help="selisih jam dari UTC (WITA = 8)")
    ap.add_argument("--raw", default="raw.json", help="cache data mentah dari Wallet")
    ap.add_argument("--no-browser", action="store_true")
    a = ap.parse_args()
    H.a = a
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), H)  # hanya bisa diakses dari komputer ini
    url = f"http://localhost:{a.port}"
    print(f"Dashboard jalan di {url}  (Ctrl+C untuk berhenti)")
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nBerhenti.")


TEMPLATE = r'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<meta name="theme-color" content="#f2f2f7" media="(prefers-color-scheme: light)">
<meta name="theme-color" content="#07090F" media="(prefers-color-scheme: dark)">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Finance">
<title>Finance Dashboard</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Noto+Sans+SC:wght@400;500;600;700&display=swap">
<style>
:root{color-scheme:light dark;--bg:#f2f2f7;--tx:#1d1d1f;--tx2:rgba(60,60,67,.74);--tx3:rgba(60,60,67,.3);--card:rgba(255,255,255,.62);--cardb:rgba(255,255,255,.85);--hi:rgba(255,255,255,.95);--sep:rgba(60,60,67,.12);--sh:0 1px 2px rgba(0,0,0,.04),0 14px 44px rgba(40,50,110,.09);--nav:rgba(242,242,247,.72);--segbg:rgba(120,120,128,.14);--segon:#fff;--tipbg:rgba(255,255,255,.8);--pos:#13803a;--neg:#c8203d;--m1:rgba(10,132,255,.17);--m2:rgba(191,90,242,.13);--m3:rgba(48,209,200,.16);--track:rgba(120,120,128,.16);--glow:.5;--warn:#a15c00}
@media(prefers-color-scheme:dark){:root{--bg:#050507;--tx:#f5f5f7;--tx2:rgba(235,235,245,.6);--tx3:rgba(235,235,245,.28);--card:rgba(40,40,46,.5);--cardb:rgba(255,255,255,.1);--hi:rgba(255,255,255,.17);--sep:rgba(255,255,255,.1);--sh:0 1px 2px rgba(0,0,0,.3),0 22px 54px rgba(0,0,0,.45);--nav:rgba(5,5,7,.62);--segbg:rgba(118,118,128,.28);--segon:#636366;--tipbg:rgba(52,52,58,.78);--pos:#32d74b;--neg:#ff6b81;--m1:rgba(10,132,255,.3);--m2:rgba(94,92,230,.28);--m3:rgba(48,209,200,.14);--track:rgba(118,118,128,.28);--glow:.14;--warn:#ffb340}}
*{box-sizing:border-box;margin:0}
html{background:var(--bg)}
body{font-family:-apple-system,BlinkMacSystemFont,"SF Pro Display","SF Pro Text","Inter","Segoe UI",system-ui,sans-serif;color:var(--tx);font-size:15px;line-height:1.4;font-variant-numeric:tabular-nums;-webkit-font-smoothing:antialiased;min-height:100vh}
.mesh{position:fixed;inset:0;z-index:-1;background:radial-gradient(900px 620px at 6% -8%,var(--m1),transparent 62%),radial-gradient(760px 560px at 98% 2%,var(--m2),transparent 62%),radial-gradient(900px 640px at 55% 112%,var(--m3),transparent 62%)}
.bar{position:sticky;top:0;z-index:30;background:var(--nav);backdrop-filter:blur(28px) saturate(180%);-webkit-backdrop-filter:blur(28px) saturate(180%);border-bottom:.5px solid var(--sep);padding-top:env(safe-area-inset-top)}
.in{max-width:1160px;margin:0 auto;padding:0 22px}
.bar .in{display:flex;align-items:center;justify-content:space-between;height:52px;gap:12px}
.bar b{font-size:17px;font-weight:600;letter-spacing:-.01em}
.bar span{color:var(--tx2);font-size:13px}
.ib{display:inline-flex;align-items:center;justify-content:center;min-height:44px;gap:8px;border:0;background:var(--segbg);color:var(--tx);border-radius:99px;padding:7px 14px 7px 11px;font:inherit;font-size:13px;font-weight:500;cursor:pointer}
.ib svg{width:15px;height:15px}.ib.spin svg{animation:sp 1s linear infinite}
@keyframes sp{to{transform:rotate(360deg)}}
:focus-visible{outline:2px solid #0a84ff;outline-offset:2px;border-radius:8px}
main{padding-bottom:max(48px,env(safe-area-inset-bottom))}
.hd{padding:30px 0 20px}.hd h1{font-size:34px;font-weight:700;letter-spacing:-.034em;line-height:1.1}.hd p{color:var(--tx2);margin-top:4px}
.grid{display:grid;grid-template-columns:repeat(12,1fr);gap:16px}
.s4{grid-column:span 4}.s5{grid-column:span 5}.s6{grid-column:span 6}.s7{grid-column:span 7}.s8{grid-column:span 8}.s12{grid-column:span 12}
@media(max-width:920px){.s4,.s5,.s6,.s7,.s8,.s12{grid-column:span 12}}
.g{position:relative;border-radius:28px;padding:22px 24px 24px;background:var(--card);backdrop-filter:blur(40px) saturate(190%);-webkit-backdrop-filter:blur(40px) saturate(190%);border:1px solid var(--cardb);box-shadow:inset 0 1px 0 var(--hi),var(--sh);min-width:0}
.g::after{content:"";position:absolute;inset:0;border-radius:inherit;pointer-events:none;background:radial-gradient(420px circle at var(--mx,70%) var(--my,-40%),rgba(255,255,255,var(--glow)),transparent 62%)}
.g>*{position:relative;z-index:1}
.g h2{font-size:15px;font-weight:600;color:var(--tx2);letter-spacing:-.01em;margin-bottom:14px}
.top{display:flex;justify-content:space-between;align-items:center;gap:8px 10px;margin-bottom:6px;flex-wrap:wrap}.top h2{margin:0;white-space:nowrap}
.big{font-size:clamp(40px,6.2vw,64px);font-weight:700;letter-spacing:-.04em;line-height:1.04}
.big.mask{font-weight:300;color:var(--tx3);letter-spacing:.14em}
.sub{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-top:8px;color:var(--tx2)}
.chip{padding:3px 10px;border-radius:99px;font-size:13px;font-weight:600;background:var(--segbg)}
.up{color:var(--pos)}.dn{color:var(--neg)}
.tabs{position:relative;display:grid;grid-template-columns:1fr 1fr;width:min(100%,380px);padding:3px;margin:16px auto 18px;border-radius:15px;background:var(--segbg);box-shadow:inset 0 0 0 .5px var(--sep);-webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px)}
.tabs::before{content:"";position:absolute;top:3px;bottom:3px;left:3px;width:calc(50% - 3px);border-radius:12px;background:var(--segon);box-shadow:0 0 0 .5px rgba(0,0,0,.06),0 2px 8px rgba(0,0,0,.16),inset 0 .5px 0 var(--hi);transform:translateX(calc(var(--i,0)*100%));transition:transform .36s cubic-bezier(.3,1.3,.5,1)}
.tabs button{position:relative;z-index:1;min-height:44px;border:0;background:none;font:inherit;font-size:15px;font-weight:600;letter-spacing:-.011em;color:var(--tx2);border-radius:12px;cursor:pointer;transition:color .2s}.tabs button.on{color:var(--tx)}.tabs button:focus-visible{outline:2px solid #0A84FF;outline-offset:1px}
@media(prefers-reduced-motion:reduce){.tabs::before{transition:none}}
.pill{display:flex;gap:2px;width:fit-content;max-width:100%;margin:10px 0 2px;padding:3px;border-radius:99px;background:var(--segbg);box-shadow:inset 0 0 0 .5px var(--sep)}
.pill button{min-height:44px;padding:0 18px;border:0;border-radius:99px;background:none;font:inherit;font-size:13px;font-weight:600;white-space:nowrap;color:var(--tx2);cursor:pointer;transition:background .3s,color .3s,box-shadow .3s}
.pill button.on{background:var(--segon);color:var(--tx);box-shadow:0 0 0 .5px rgba(0,0,0,.06),0 2px 8px rgba(0,0,0,.16),inset 0 .5px 0 var(--hi)}.pill button:focus-visible{outline:2px solid #0A84FF;outline-offset:1px}
@media(max-width:380px){.pill button{padding:0 12px;font-size:12px}}
@media(prefers-reduced-motion:reduce){.pill button{transition:none}}
.srd{display:flex;justify-content:center;min-height:30px;margin-top:6px}.srd .chip{font-size:12px}
.mini .exr{color:var(--tx2)}
.pm label.sxl,.sxl{display:flex;width:100%;align-items:center;gap:12px;min-height:44px;font-size:15px;border-top:.5px solid var(--sep);cursor:pointer}.pm .sxl input{width:22px;min-height:22px;flex:none;padding:0;accent-color:#0A84FF}
#lgm{position:absolute;right:0;top:calc(100% + 8px);z-index:90;min-width:250px;padding:6px;border-radius:16px;background:var(--cardb);border:.5px solid var(--sep);box-shadow:0 12px 40px rgba(0,0,0,.28);-webkit-backdrop-filter:saturate(180%) blur(24px);backdrop-filter:saturate(180%) blur(24px)}#lgm[hidden]{display:none}
#lgm button{display:grid;grid-template-columns:1fr 20px;grid-template-rows:auto auto;column-gap:10px;width:100%;min-height:52px;padding:8px 12px;border:0;border-radius:11px;background:none;color:var(--tx);font:inherit;text-align:left;cursor:pointer}#lgm button:hover,#lgm button:focus-visible{background:var(--segbg)}
#lgm b{font-size:15px;font-weight:600}#lgm small{grid-column:1;color:var(--tx2);font-size:12px}#lgm button::after{content:"";grid-column:2;grid-row:1/3;align-self:center;width:6px;height:11px;border:solid #0A84FF;border-width:0 2.5px 2.5px 0;transform:rotate(45deg) scale(0);transition:transform .15s}#lgm button.on::after{transform:rotate(45deg) scale(1)}
.seg{display:inline-flex;padding:2px;border-radius:9px;background:var(--segbg)}
.seg button{border:0;background:none;min-height:44px;padding:4px 14px;border-radius:7px;font:inherit;font-size:13px;font-weight:500;color:var(--tx2);cursor:pointer}
.seg button.on{background:var(--segon);color:var(--tx);box-shadow:0 1px 4px rgba(0,0,0,.14)}
svg{display:block;width:100%;height:auto;overflow:visible}
.ch{margin-top:10px}.ax{fill:var(--tx2);font-size:11px;font-weight:500}.gl{stroke:var(--sep);stroke-width:1;stroke-dasharray:2 5}
.xl{stroke:var(--tx3);stroke-width:1;opacity:0}.xd{fill:#fff;stroke:#0a84ff;stroke-width:3;opacity:0}
.draw{stroke-dasharray:1;stroke-dashoffset:1;animation:dr 1.3s cubic-bezier(.3,.7,.2,1) .15s forwards}
.fade{opacity:0;animation:fd 1s ease .5s forwards}
@keyframes dr{to{stroke-dashoffset:0}}@keyframes fd{to{opacity:1}}
.seg1{transition:opacity .15s,stroke-width .15s}
@media(hover:hover){.donut:hover .seg1{opacity:.4}.donut .seg1:hover{opacity:1;stroke-width:18}}
.leg{list-style:none;padding:0;display:grid;gap:10px;font-size:14px}
.leg li{display:grid;grid-template-columns:10px minmax(70px,190px) minmax(40px,1fr) 56px 96px;gap:14px;align-items:center}.lb{display:block;height:8px;border-radius:9px;background:var(--track);overflow:hidden}.lb u{display:block;height:100%;border-radius:9px}.leg{gap:14px;font-size:15px}.chips2{display:flex;gap:8px;margin:0 0 16px;flex-wrap:wrap}.ib.on{background:var(--tx);color:var(--bg)}@media(max-width:520px){.leg li{grid-template-columns:10px 1fr 52px 84px}.lb{display:none}}
.leg i{width:10px;height:10px;border-radius:50%}.leg b{font-weight:600}
.leg em{font-style:normal;color:var(--tx2);min-width:60px;text-align:right}
.split{display:grid;grid-template-columns:230px 1fr;gap:40px;align-items:center}.s6 .split{grid-template-columns:152px 1fr;gap:22px}
@media(max-width:520px){.split,.s6 .split{grid-template-columns:minmax(0,1fr)}.donut{max-width:180px;margin:0 auto}}
.dc1{fill:var(--tx);font-size:17px;font-weight:700;letter-spacing:-.02em}.dc2{fill:var(--tx2);font-size:8.5px}
.mini{display:grid;grid-template-columns:1fr auto;gap:9px 12px;margin-top:16px;padding-top:14px;border-top:.5px solid var(--sep);font-size:14px;color:var(--tx2)}
.mini b{color:var(--tx);font-weight:600;text-align:right}
.ratelegend{display:flex;flex-wrap:wrap;justify-content:center;gap:7px 13px;margin-top:3px;color:var(--tx2);font-size:11px}.ratelegend span{display:flex;align-items:center;gap:5px}.ratelegend i{display:inline-block;width:8px;height:8px;border-radius:50%}
.nwdetail{display:grid;grid-template-columns:1fr 1fr;gap:10px 18px;padding:14px 2px 10px;border-bottom:.5px solid var(--sep)}.nwdetail small{display:block;color:var(--tx2);font-size:12px}.nwdetail strong{display:block;font-size:17px;font-weight:650;margin-top:2px}
.ratescroll{overflow-x:auto;overscroll-behavior-x:contain;margin-top:12px;padding-bottom:4px}.ratescroll svg{display:block;height:auto}.ratebar{cursor:pointer}.ratebar.selected .rate-cell,.ratebar:focus-visible .rate-cell{fill:var(--hi);stroke:var(--tx3);stroke-width:1}.ratetarget{stroke:var(--tx2);stroke-width:1;stroke-dasharray:3 4}.ratelabel{fill:var(--tx2);font-size:10px}.ratemonth{fill:var(--tx2);font-size:9px}
.row{display:grid;grid-template-columns:minmax(64px,.9fr) 1.6fr 74px;gap:12px;align-items:center;margin-bottom:13px;font-size:14px}
.row small{display:block;font-size:12px}
.bartr{height:8px;border-radius:99px;background:var(--track);overflow:hidden}
.bartr u{display:block;height:100%;border-radius:99px;background:linear-gradient(90deg,#0a84ff,#64d2ff)}
.tx{display:grid;grid-template-columns:50px 1fr auto;gap:12px;padding:11px 0;border-top:.5px solid var(--sep);align-items:center}
.tx:first-of-type{border-top:0;padding-top:0}.tx span{color:var(--tx2);font-size:13px;font-weight:500}.tx p{color:var(--tx2);font-size:13px}
.filters{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px;margin:16px 0}
.filters input,.filters select,.ledger button{min-height:44px;font:inherit;color:var(--tx);background:var(--segbg);border:1px solid var(--sep);border-radius:12px;padding:10px 12px;min-width:0}
.ledgerbar{display:flex;justify-content:space-between;align-items:center;gap:12px;color:var(--tx2);font-size:13px;margin:10px 0}
.ledgerrows{overflow:auto}.ledgerhead,.ledgerrow{display:grid;grid-template-columns:110px minmax(150px,1.5fr) minmax(120px,1fr) minmax(110px,1fr) auto;gap:12px;align-items:center;padding:11px 4px;border-top:.5px solid var(--sep)}
.ledgerhead{color:var(--tx2);font-size:12px;font-weight:600}.ledgerrow{font-size:14px}.ledgerrow small{display:block;color:var(--tx2);font-size:12px}.ledgerrow b{white-space:nowrap;text-align:right}
.ledgerbar{flex-wrap:wrap}.pages{flex-wrap:wrap;display:flex;gap:8px;align-items:center}.pages button:disabled{opacity:.45}
@media(max-width:760px){.filters{grid-template-columns:repeat(2,minmax(0,1fr))}.ledgerhead{display:none}.ledgerrow{grid-template-columns:1fr auto;gap:5px 12px}.ledgerrow .lmeta{grid-column:1}.ledgerrow b{grid-column:2;grid-row:1/3}.ledgerrow .lcat{grid-column:1}}
.nw{display:flex;height:12px;border-radius:99px;overflow:hidden;gap:3px;margin:4px 0 16px}.nw u{display:block;height:100%;border-radius:3px}
.bud{display:grid;grid-template-columns:repeat(auto-fill,minmax(128px,1fr));gap:8px}.bt{display:flex;flex-direction:column;gap:4px;padding:10px 11px;border-radius:14px;background:var(--segbg);font-size:13px;min-width:0}.bt .bn{font-weight:600;overflow-wrap:anywhere;line-height:1.25}.bt .bartr{height:5px}.bt small{font-size:12px}.blr{filter:blur(6px);-webkit-user-select:none;user-select:none}.budmore{margin-top:12px}.budmore summary{display:flex;align-items:center;gap:8px;min-height:44px;cursor:pointer;list-style:none;color:var(--tx2);font-size:13px}.budmore summary::-webkit-details-marker{display:none}.budmore summary::after{content:'›';font-size:18px;transition:transform .2s}.budmore[open] summary::after{transform:rotate(90deg)}.budmore .bud{margin-top:4px}
.slim{padding:6px 24px}.lk summary,.lkn{display:flex;align-items:center;gap:12px;min-height:44px;cursor:pointer;list-style:none}.lkn{cursor:default}.lk summary::-webkit-details-marker{display:none}.lk span{color:var(--tx2);font-size:13px}.lk em{margin-left:auto;font-style:normal;color:var(--tx2)}.lk[open] em{visibility:hidden}.lkr{display:flex;justify-content:space-between;gap:12px;padding:9px 0;border-top:.5px solid var(--sep)}.lkr small{display:block;color:var(--tx2);font-size:12px}
.tgs{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}.tg{padding:16px;border-radius:20px;background:var(--segbg)}.tgh{display:flex;justify-content:space-between;gap:8px;font-weight:600}.tgh small{color:var(--tx2);font-weight:400}.tg strong{display:block;font-size:36px;letter-spacing:-.03em;margin:6px 0}.tg .bartr{height:10px;margin-bottom:12px}.tg dl{display:grid;grid-template-columns:1fr auto;gap:4px 10px;font-size:14px}.tg dt{color:var(--tx2)}.tg dd{font-weight:600;text-align:right}
.g h3{font-size:13px;color:var(--tx2);margin:18px 0 10px}.g h2+h3{margin-top:0}
.pa{border-top:.5px solid var(--sep);padding:12px 0}.pa>b{display:flex;justify-content:space-between;gap:10px;margin-bottom:8px}.pf{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px}.pm .pf label{display:block;margin:0;font-size:12px;color:var(--tx2)}.pm select{min-height:44px;font:inherit;color:var(--tx);background:var(--bg);border:1px solid var(--sep);border-radius:10px;padding:8px;width:100%}
.allow{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:12px 24px;margin:6px 0 16px;padding-bottom:16px;border-bottom:.5px solid var(--sep)}.allow small{display:block;color:var(--tx2);font-size:13px}.allow strong{display:block;font-size:26px;font-weight:700;letter-spacing:-.03em;margin:2px 0}
.ledger summary{display:flex;align-items:center;gap:12px;min-height:44px;cursor:pointer;list-style:none}.ledger summary::-webkit-details-marker{display:none}.ledger summary h2{margin:0}.ledger summary span{color:var(--tx2);font-size:13px}.ledger summary em{margin-left:auto;font-style:normal;color:var(--tx2)}.ledger details[open] summary em{visibility:hidden}.ledger details[open] summary{margin-bottom:4px}
.empty,.load{color:var(--tx2);padding:40px 0;text-align:center}
.err{max-width:560px;margin:60px auto}.err h2{color:var(--tx);font-size:19px}.err p{color:var(--tx2);margin:8px 0}.err code{background:var(--segbg);padding:2px 7px;border-radius:6px;font-size:13px}
.errnote{padding:12px 16px;margin:0 0 14px;border-radius:12px;background:rgba(255,55,95,.12);color:var(--neg);font-size:13px;overflow-wrap:anywhere}
.pm input{min-height:44px;font:inherit;color:var(--tx);background:var(--segbg);border:1px solid var(--sep);border-radius:10px;padding:8px 10px;min-width:0;width:100%}.pm h2{margin:16px 0 10px}.hint{color:var(--tx2);font-size:13px;margin:8px 0}.pr{display:grid;grid-template-columns:1fr 150px;gap:10px;align-items:center;margin-bottom:8px}.pm label{display:inline-flex;gap:6px;align-items:center;min-height:44px;margin:0 12px 0 0;font-size:14px}.pm label input{width:auto}
#tip{position:fixed;left:0;top:0;pointer-events:none;z-index:60;padding:9px 13px;border-radius:14px;background:var(--tipbg);backdrop-filter:blur(26px) saturate(190%);-webkit-backdrop-filter:blur(26px) saturate(190%);border:1px solid var(--cardb);box-shadow:0 14px 36px rgba(0,0,0,.2);font-size:13px;opacity:0;transition:opacity .12s;transform:translate(-50%,-112%);white-space:nowrap}
#tip small{display:block;color:var(--tx2);font-size:12px}#tip b{display:block;font-weight:600;font-size:14px}
@media(max-width:560px){#upd{display:none}}
@media(max-width:520px){.nwdetail{grid-template-columns:1fr}}
@media(prefers-reduced-motion:reduce){.draw,.fade{animation:none;stroke-dashoffset:0;opacity:1}.ib.spin svg{animation:none}}
/* rapikan di HP */
.big{font-size:clamp(26px,8.4vw,64px);overflow-wrap:anywhere}
.g strong,.g b,.g dd{overflow-wrap:anywhere}
.tg,.tgs>*,.nwdetail>*{min-width:0}
@media(max-width:520px){.g{padding:18px 16px 20px;border-radius:22px}.leg li{grid-template-columns:10px minmax(0,1fr) auto auto;gap:8px}.leg li>*{min-width:0;overflow-wrap:anywhere}.leg em{min-width:0}}
@media(max-width:360px){.leg{font-size:13px}.bar .in{gap:6px}.ib{padding-left:9px;padding-right:9px}}
/* v11: savings toggle di tengah, semua menu bulat penuh, font Apple untuk Mandarin */
#srx{margin-left:auto;margin-right:auto}
.tabs,.tabs::before,.tabs button,.seg,.seg button,.filters input,.filters select,.ledger button,.pm input{border-radius:99px}
.filters input,.filters select,.ledger button,.pm input{padding-left:16px;padding-right:16px}
#lgm{border-radius:24px}#lgm button{border-radius:18px;padding-left:16px;padding-right:16px}
.alvb{background:none;color:var(--tx2);padding:7px 16px;text-decoration:underline;text-underline-offset:4px;text-decoration-color:var(--tx3)}
html:lang(zh-CN) body{font-family:-apple-system,BlinkMacSystemFont,"SF Pro Text","PingFang SC","Hiragino Sans GB","Noto Sans SC","Microsoft YaHei",sans-serif}
html:lang(zh-CN) body *{letter-spacing:0}
html:lang(zh-CN) .big.mask{letter-spacing:.14em}

/* ===== v13: warna, tipografi, tangki, animasi ===== */
:root{--ok:#30D158;--wn:#FF9F0A;--bd:#FF453A}
@media(prefers-color-scheme:dark){:root{--bg:#07090F;--card:rgba(20,23,32,.8);--tx2:rgba(235,235,245,.76);--tx3:rgba(235,235,245,.36);--pos:#30D158;--neg:#FF453A;--warn:#FF9F0A;--m1:rgba(47,140,255,.3);--m2:rgba(125,122,255,.22);--m3:rgba(103,212,255,.12)}}
.mesh{transition:background .8s}
body[data-mood=warn]{--m1:rgba(255,159,10,.26);--m2:rgba(255,120,60,.16);--m3:rgba(255,159,10,.1)}
body[data-mood=bad]{--m1:rgba(255,69,58,.3);--m2:rgba(255,100,80,.18);--m3:rgba(255,69,58,.1)}
.big{font-size:clamp(40px,9vw,80px);font-weight:700;letter-spacing:-.045em;font-variant-numeric:tabular-nums}
.g h2,.g small,.hint,.sub{color:var(--tx2)}
.blr{filter:blur(7px);-webkit-user-select:none;user-select:none;display:inline-block;transition:filter .35s}
.blrs{filter:blur(4px)}.sweep .blr{animation:swp .6s ease both}
@keyframes swp{from{filter:blur(0)}to{filter:blur(7px)}}
.tank{display:grid;grid-template-columns:minmax(240px,340px) 1fr;gap:28px 40px;align-items:center}
@media(max-width:760px){.tank{grid-template-columns:1fr}}
.tk{position:relative;width:100%;max-width:340px;margin:0 auto;aspect-ratio:240/320}
.tk svg{position:absolute;inset:0;width:100%;height:100%}
.tkn{position:absolute;left:0;right:0;top:50%;transform:translateY(-50%);text-align:center;pointer-events:none;text-shadow:0 2px 18px rgba(0,0,0,.45);color:#fff}
.tkn strong{display:block;font-size:clamp(22px,4.6vw,34px);font-weight:700;letter-spacing:-.04em;line-height:1}
.tkn small{display:block;margin-top:6px;color:rgba(255,255,255,.85)!important;font-size:12px;font-weight:600;letter-spacing:.02em}
#wv{transition:transform 1s cubic-bezier(.3,.8,.3,1)}
.w1{animation:wv1 7s linear infinite}.w2{animation:wv2 11s linear infinite}
@keyframes wv1{to{transform:translateX(-120px)}}@keyframes wv2{to{transform:translateX(120px)}}
.tkinfo p{margin:6px 0;color:var(--tx2)}.tkinfo .st{display:inline-block;padding:4px 12px;border-radius:99px;font-size:13px;font-weight:600;color:#07090F}
.dbars{display:flex;align-items:flex-end;gap:3px;height:92px;margin-top:6px}
.dbars i{flex:1;min-height:3px;border-radius:3px;background:var(--track);display:block;transition:height .6s cubic-bezier(.3,.8,.3,1),background .3s}
.dbars i.f{background:#2F8CFF}.dbars i.mx{background:#67D4FF}.dbars i.td{box-shadow:0 0 0 1.5px var(--tx3)}
.dax{display:flex;justify-content:space-between;font-size:11px;color:var(--tx2);margin-top:4px}
.buy{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:14px 0 4px}
.buy label{font-weight:600;font-size:15px}
.buy input,.bf input{font:inherit;color:var(--tx);background:var(--segbg);border:1px solid var(--sep);border-radius:99px;padding:0 16px;min-height:44px;min-width:0;flex:1}
.bf{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}.bf[hidden]{display:none}
.tgr{display:block;margin-top:12px;font-size:13px;color:var(--tx2)}.tgr input{width:100%;accent-color:#2F8CFF;min-height:32px}
.tgr b{color:var(--tx)}
.donut .seg1{cursor:pointer}.donut.hasf .seg1:not(.sel){opacity:.28}.donut .seg1.sel{stroke-width:18}.chipf{display:inline-flex;align-items:center;gap:6px;margin:0 0 10px;padding:6px 6px 6px 14px;border-radius:99px;background:var(--segbg);font-size:13px;font-weight:600}.chipf button{min-height:30px;border:0;border-radius:99px;background:var(--track);color:var(--tx);padding:0 10px;font:inherit;cursor:pointer}
#cmdk{position:fixed;inset:0;z-index:95;background:rgba(0,0,0,.5);display:flex;justify-content:center;align-items:flex-start;padding:12vh 16px}#cmdk[hidden]{display:none}
#cmdk>div{width:100%;max-width:560px;border-radius:24px;background:var(--cardb);backdrop-filter:blur(30px);-webkit-backdrop-filter:blur(30px);border:1px solid var(--sep);box-shadow:0 30px 80px rgba(0,0,0,.5);overflow:hidden;background-color:var(--bg)}
#cmdk input{width:100%;min-height:56px;border:0;border-bottom:1px solid var(--sep);background:none;color:var(--tx);font:inherit;font-size:17px;padding:0 20px;outline:0}
#cmdk .rs{max-height:50vh;overflow:auto}#cmdk .rr{display:grid;grid-template-columns:62px 1fr auto;gap:10px;padding:10px 20px;border-top:.5px solid var(--sep);font-size:14px;align-items:center}#cmdk .rr small{display:block;color:var(--tx2)}
.cf{position:fixed;width:7px;height:7px;border-radius:2px;pointer-events:none;z-index:99}
.od{display:inline-block;height:1em;line-height:1;overflow:hidden;vertical-align:bottom}.oc{display:flex;flex-direction:column}.oc i{font-style:normal;height:1em;line-height:1;display:block}
.xfade{animation:xf .5s ease both}@keyframes xf{from{opacity:.0;transform:scale(1.02)}to{opacity:1}}
@media(prefers-reduced-motion:reduce){.w1,.w2{animation:none}#wv,.dbars i{transition:none}.sweep .blr,.xfade{animation:none}}
/* ===== v14: perbaikan dan UX HP ===== */
html{-webkit-text-size-adjust:100%;text-size-adjust:100%}
body{min-height:100vh;min-height:100dvh;-webkit-tap-highlight-color:transparent}
button,.ib,summary,select,.tabs button,.pill button,.seg button,#lgm button{touch-action:manipulation}
.in{padding-left:max(22px,env(safe-area-inset-left));padding-right:max(22px,env(safe-area-inset-right))}
.lgw{position:relative}.bar .ib{white-space:nowrap}
#lgm{background:var(--bg);-webkit-backdrop-filter:none;backdrop-filter:none}.sqb{width:44px;min-width:44px;padding:0}
.big{white-space:nowrap;overflow-wrap:normal}
.buy label{flex:1 0 100%}
.bud{grid-template-columns:repeat(auto-fit,minmax(140px,1fr))}
.tkn{left:50%;right:auto;width:max-content;max-width:88%;transform:translate(-50%,-50%);padding:10px 18px 11px;border-radius:20px;background:rgba(7,9,15,.68);border:1px solid rgba(255,255,255,.14);text-shadow:none;-webkit-backdrop-filter:blur(14px) saturate(160%);backdrop-filter:blur(14px) saturate(160%)}
.tkn strong{font-size:clamp(24px,6.4vw,34px);white-space:nowrap}
.tk svg>rect:last-of-type{stroke:var(--tx3)}.tk svg line{stroke:var(--tx3)}
.ch,.dbars{touch-action:pan-y}
.dbars i{position:relative}.dbars i::before{content:"";position:absolute;left:-1px;right:-1px;bottom:0;top:-92px}
.pm{overscroll-behavior:contain;-webkit-overflow-scrolling:touch}
body:has(#pm){overflow:hidden}
.g>.act{position:sticky;bottom:0;z-index:2;display:flex;gap:10px;justify-content:flex-end;margin-top:14px;padding:16px 0 calc(6px + env(safe-area-inset-bottom));background:linear-gradient(to bottom,transparent,var(--bg) 30%)}
@media(hover:none){.ib{transition:transform .12s,background .2s}.ib:active{transform:scale(.95)}}
@media(max-width:760px){input,select,textarea{font-size:16px!important}.tk{max-width:min(100%,250px)}.tank{grid-template-columns:minmax(0,1fr)}.tank>*{min-width:0}}
@media(max-width:400px){.top h2{white-space:normal}}
@media(max-width:560px){
 .bar .in{gap:8px}.bar .in>div{gap:4px!important}
 .bar .ib{font-size:0;gap:0;padding:0;width:44px;min-width:44px}
 .bar .ib svg{width:20px;height:20px}.bar .ib span{display:none}
 .lgw{position:static}
 #lgm{position:absolute;left:auto;right:12px;top:calc(100% + 6px);width:min(320px,calc(100vw - 24px));min-width:0}
 #cmdk{padding:max(10px,env(safe-area-inset-top)) 10px}#cmdk .rs{max-height:min(50vh,380px)}
}
@media(max-width:520px){.in{padding-left:max(16px,env(safe-area-inset-left));padding-right:max(16px,env(safe-area-inset-right))}}
@media(max-width:350px){.bar b{display:none}}
@media(max-width:640px){
 main{padding-bottom:calc(96px + env(safe-area-inset-bottom))}
 .tabs{position:fixed;left:0;right:0;bottom:max(12px,env(safe-area-inset-bottom));z-index:25;width:min(calc(100% - 32px),380px);margin:0 auto;background:linear-gradient(var(--segbg),var(--segbg)),var(--bg);box-shadow:inset 0 0 0 .5px var(--sep),0 10px 34px rgba(0,0,0,.28);transition:transform .25s,opacity .25s}
 @supports (background:color-mix(in srgb,red,blue)){.tabs{background:linear-gradient(var(--segbg),var(--segbg)),color-mix(in srgb,var(--bg) 88%,transparent)}}
 body:has(input:focus,select:focus,textarea:focus) .tabs{transform:translateY(160%);opacity:0;pointer-events:none}
 .hd{padding-top:20px}
}
@media(max-height:520px) and (orientation:landscape){.tank{grid-template-columns:minmax(140px,210px) 1fr;gap:16px 28px}.tk{max-width:min(100%,calc((100vh - 150px)*.75))}.hd{padding:14px 0 10px}.hd h1{font-size:28px}}

.dbars,[data-bud]{cursor:pointer}[data-bud]:hover{filter:brightness(1.12)}.ic{font-style:normal}
#dtl{position:fixed;inset:0;z-index:60;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;padding:16px}
#dtl .dbox{position:relative;width:100%;max-width:440px;max-height:82vh;overflow:auto;background:var(--bg);color:var(--tx);border:1px solid var(--sep);border-radius:22px;padding:20px}
#dtl h3{margin:0 40px 6px 0;font-size:15px}#dtl strong{font-size:28px}#dtl p{color:var(--tx2);font-size:13px;margin:4px 0 12px}
#dtl .dx{position:absolute;top:14px;right:14px;border:0;border-radius:50%;width:32px;height:32px;background:var(--sep);color:var(--tx);cursor:pointer}
#dtl ul{list-style:none;margin:0;padding:0}#dtl li{display:flex;gap:12px;align-items:center;padding:10px 0;border-top:1px solid var(--sep)}
#dtl li i{font-style:normal;font-size:20px;width:40px;height:40px;flex:none;display:grid;place-items:center;border-radius:12px;background:var(--sep)}
#dtl li div{flex:1;min-width:0;overflow-wrap:anywhere}#dtl small{display:block;color:var(--tx2);font-size:12px}#dtl li span{text-align:right;white-space:nowrap;font-weight:600}
@media(max-width:520px){#dtl{align-items:flex-end;padding:0}#dtl .dbox{border-radius:22px 22px 0 0;padding-bottom:calc(20px + env(safe-area-inset-bottom))}}
.tabs{grid-template-columns:repeat(4,1fr)}.tabs::before{width:calc(25% - 1.5px)}.tabs button{font-size:13px;min-width:0}
.dg{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:24px}.dg strong{display:block;font-size:22px;margin:4px 0 8px}.dr{display:flex;justify-content:space-between;align-items:center;gap:12px;padding:10px 0;border-top:1px solid var(--sep)}.dg summary{cursor:pointer;list-style:none}.dg small{display:block;color:var(--tx2);font-size:12px}.dg b{white-space:nowrap}.dg ul{list-style:none;padding:0 0 8px 12px;margin:0}.dg li{display:flex;justify-content:space-between;gap:12px;padding:6px 0;font-size:13px}.lg{flex:none;width:40px;height:40px;display:grid;place-items:center;font-style:normal;font-weight:700}.lg img{width:40px;height:40px;object-fit:contain;border-radius:8px}.tgh img{width:22px;height:22px;object-fit:contain;border-radius:50%;vertical-align:-5px;margin-right:6px}.pos .ln{flex:1;min-width:0}.mix{display:flex;gap:3px;height:10px;margin-bottom:14px}.mix u{border-radius:6px;min-width:4px}.wal{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px}.wc{min-width:0;padding:12px;border-radius:18px;border:1px solid color-mix(in srgb,var(--c) 40%,transparent);background:linear-gradient(145deg,color-mix(in srgb,var(--c) 26%,transparent),color-mix(in srgb,var(--c) 5%,transparent) 70%)}.wc.top1{grid-column:span 2}.wc header{display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:18px}.av{flex:none;width:48px;height:48px;border-radius:50%;overflow:hidden;display:grid;place-items:center;font-style:normal;font-size:23px;font-weight:700;background:color-mix(in srgb,var(--c) 22%,transparent);box-shadow:0 0 0 2px color-mix(in srgb,var(--c) 60%,transparent),0 6px 18px color-mix(in srgb,var(--c) 35%,transparent)}.av img{object-fit:contain}.wc em{font-style:normal;font-size:12px;color:var(--tx2)}.wc span{display:block;font-size:13px;color:var(--tx2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.wc b{display:block;font-size:clamp(13px,3.9vw,17px);letter-spacing:-.02em;font-variant-numeric:tabular-nums;overflow-wrap:anywhere}.wc.top1 b{font-size:24px}.wal{grid-template-columns:repeat(auto-fill,minmax(148px,1fr));grid-auto-rows:1fr}.wc{display:flex;flex-direction:column;align-items:center;text-align:center;position:relative;padding:34px 10px 16px}.wc header{display:block;margin-bottom:12px}.wc em{position:absolute;top:10px;right:10px}.wc span{max-width:100%}.wc b{margin-top:2px}.g.ledger{order:-1}.g[hidden]{display:none!important}.pos{display:flex;gap:12px;justify-content:space-between;flex-wrap:wrap}.pos small{display:block;color:var(--tx2);font-size:12px}.pos.acc{flex-wrap:nowrap;align-items:center;padding:10px 0;border-top:1px solid var(--sep)}
</style></head><body>
<div class="mesh"></div>
<div class="bar"><div class="in"><b>Finance</b><div style="display:flex;align-items:center;gap:12px"><span id="upd"></span><button class="ib sqb" id="sq" aria-label="Search transactions"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/></svg></button><span class="lgw"><button class="ib" id="lg" aria-haspopup="menu" aria-expanded="false" aria-label="Language"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.6 2.7 3.9 5.7 3.9 9s-1.3 6.3-3.9 9c-2.6-2.7-3.9-5.7-3.9-9S9.4 5.7 12 3z"/></svg><span data-notr></span></button><div id="lgm" role="menu" hidden data-notr><button role="menuitemradio" data-lang="zh"><b>中文</b><small>全中文 · Full Mandarin</small></button><button role="menuitemradio" data-lang="en"><b>English</b><small>Full English</small></button><button role="menuitemradio" data-lang="id"><b>English + Indonesia</b><small>English menus, Indonesian names</small></button></div></span><button class="ib" id="hd"></button><a class="ib" id="lo" href="/logout" aria-label="Logout" style="display:none;text-decoration:none"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/></svg>Logout</a><button class="ib" id="rf" aria-label="Refresh data from Wallet"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>Refresh</button></div></div></div>
<main class="in"><div id="app"><div class="load">Loading Wallet data…</div></div></main>
<div id="tip"></div>
<div id="cmdk" hidden role="dialog" aria-modal="true" aria-label="Search transactions"><div><input id="cmdq" type="search" placeholder="Search transactions…" aria-label="Search transactions" autocomplete="off"><div class="rs" id="cmdr"></div></div></div>
<script>
let TAB=['budget','tx','wealth'].includes(location.hash.slice(1))?location.hash.slice(1):'home',DM=null,LT='expense',LOPEN=false,D,N=0,first=true,HIDE=true,ledgerPage=0,NW_SELECTED=null,SR_SELECTED=null,SR_EX=false,SR_SHOW=null,SR_RAF=0;const PAGE_SIZE=50,SAVINGS_TARGET=.8;try{SR_EX=localStorage.getItem('srx')==='1'}catch(e){}try{HIDE=localStorage.getItem('hide')!=='0'}catch(e){}
const $=s=>document.querySelector(s);
const idr=n=>HIDE?'\u2063Rp 8.888.888\u2063':new Intl.NumberFormat('id-ID',{style:'currency',currency:D.cur,maximumFractionDigits:0}).format(n);
const sh=n=>{if(HIDE)return'\u20638,8 jt\u2063';const a=Math.abs(n),s=n<0?'−':'',f=x=>x.toFixed(1).replace('.',',').replace(',0','');return a>=1e9?s+f(a/1e9)+' M':a>=1e6?s+f(a/1e6)+' jt':a>=1e3?s+Math.round(a/1e3)+' rb':s+Math.round(a)};
const pc=x=>{const p=x*100;return String(Math.abs(p)<10&&p%1?p.toFixed(1):Math.round(p)).replace('.',',')+'%'};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const PAL=['#2F8CFF','#67D4FF','#7D7AFF','#A78BFA','#4A6FE3','#8FB8FF','#C4B5FD','#5B6478'];
const topN=(a,n)=>{a=a.filter(x=>x.value>0).sort((x,y)=>y.value-x.value);if(a.length<=n)return a;return a.slice(0,n-1).concat({name:'Lainnya',value:a.slice(n-1).reduce((s,x)=>s+x.value,0)})};
const smooth=p=>p.map((q,i)=>i?`C${(p[i-1][0]+q[0])/2} ${p[i-1][1]} ${(p[i-1][0]+q[0])/2} ${q[1]} ${q[0]} ${q[1]}`:`M${q[0]} ${q[1]}`).join('');
const grid=(lo,hi,y,x0,x1,lx)=>[1,2,3].map(i=>{const t=lo+(hi-lo)*i/4;return `<line class="gl" x1="${x0}" x2="${x1}" y1="${y(t)}" y2="${y(t)}"/>${HIDE?'':`<text class="ax" x="${lx}" y="${y(t)+4}">${sh(t)}</text>`}`}).join('');
const hit=(x,w,H,tip,cx,cy)=>`<rect x="${x}" y="0" width="${w}" height="${H}" fill="transparent" data-tip="${esc(tip)}"${cx!=null?` data-cx="${cx}" data-cy="${cy}"`:''}/>`;

const mix=(a,b,t)=>{const c=s=>[parseInt(s.slice(1,3),16),parseInt(s.slice(3,5),16),parseInt(s.slice(5,7),16)];const x=c(a),y=c(b);return '#'+x.map((v,i)=>Math.round(v+(y[i]-v)*Math.max(0,Math.min(1,t))).toString(16).padStart(2,'0')).join('')};
function savingsColor(v){if(v==null)return '#8E8E93';if(v>=SAVINGS_TARGET)return '#16A34A';if(v>=.6)return mix('#F59E0B','#22C55E',(v-.6)/.2);if(v>=0)return mix('#DC2626','#F59E0B',v/.6);return mix('#991B1B','#DC2626',Math.max(0,1+v/.4))}

function nwDetail(i){const p=D.networth[i],prev=i>0?D.networth[i-1]:null,pct=prev&&prev.v?pc(p.g/Math.abs(prev.v)):null,change=p.g==null?'No prior month':`${p.g>=0?'+':'−'}${idr(Math.abs(p.g))}${pct==null?'':' · '+pct}`;return `<div><small>${esc(p.l)} · estimated closing value</small><strong>${idr(p.v)}</strong></div><div><small>Change vs. ${prev?esc(prev.l):'previous month'}</small><strong class="${p.g==null?'':p.g>=0?'up':'dn'}">${change}</strong></div>`}
function area(n){const pts=D.networth.slice(-n),offset=D.networth.length-pts.length,W=CW()||760,H=W<520?Math.round(Math.max(190,W*.62)):270,L=6,R=W<520?64:58,T=16,B=30,step=(W-L-R)/Math.max(pts.length-1,1),xs=i=>L+i*step,v=pts.map(p=>p.v),hi=Math.max(...v,1)*1.08,y=a=>T+(1-a/hi)*(H-T-B),P=pts.map((p,i)=>[xs(i),y(p.v)]),d=P.map((q,i)=>`${i?'L':'M'}${q[0]} ${q[1]}`).join(''),bot=H-B,selected=NW_SELECTED!=null&&NW_SELECTED>=offset?Math.min(NW_SELECTED,offset+pts.length-1):offset+pts.length-1;NW_SELECTED=selected;const every=pts.length>12?Math.ceil(pts.length/6):pts.length>7?2:1;
 const labels=pts.map((p,i)=>(i===0||i===pts.length-1||i%every===0)?`<text class="ax" x="${xs(i)}" y="${H-8}" text-anchor="middle">${esc(p.l)}</text>`:'').join('');
 return `<svg viewBox="0 0 ${W} ${H}" class="ch" role="group" aria-label="Monthly asset value, linear scale starting at zero"><defs><linearGradient id="af" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#0A84FF" stop-opacity=".32"/><stop offset="1" stop-color="#0A84FF" stop-opacity="0"/></linearGradient><linearGradient id="al" gradientUnits="userSpaceOnUse" x1="0" x2="${W}" y1="0" y2="0"><stop offset="0" stop-color="#64D2FF"/><stop offset=".55" stop-color="#0A84FF"/><stop offset="1" stop-color="#5E5CE6"/></linearGradient></defs>${grid(0,hi,y,L,W-R+4,W-R+12)}<line class="gl" x1="${L}" x2="${W-R}" y1="${bot}" y2="${bot}"/><path class="fade" d="${d}L${P[P.length-1][0]} ${bot}L${P[0][0]} ${bot}Z" fill="url(#af)"/><path class="draw" pathLength="1" d="${d}" fill="none" stroke="url(#al)" stroke-width="3.2" stroke-linecap="round"/>${labels}<line class="sl" y1="${T}" y2="${bot}" stroke="var(--tx3)" stroke-width="1" opacity="0"/><circle class="sd" r="6" fill="#fff" stroke="#2F8CFF" stroke-width="3" opacity="0"/>${pts.map((p,i)=>{const idx=offset+i,x0=pts.length===1?L:i===0?L:xs(i)-step/2,w=pts.length===1?W-R-L:i===0?step/2:i===pts.length-1?step/2:step;return `<rect x="${x0}" y="0" width="${w}" height="${H}" fill="transparent" data-nw-index="${idx}" data-cx="${xs(i)}" data-cy="${y(p.v)}" tabindex="0" role="button" aria-label="${esc(p.l)}: ${idr(p.v)}; select for monthly change"/>`}).join('')}</svg><div id="nwdetail" class="nwdetail">${nwDetail(selected)}</div>`}
function selectNW(i){if(!D||i<0||i>=D.networth.length)return;NW_SELECTED=i;const el=$('#nwdetail');if(el)el.innerHTML=nwDetail(i);
 const b=$('#bn');if(b&&!ROLLING){b.textContent=idr(D.networth[i].v);fitBig()}
 const r=document.querySelector(`#nw [data-nw-index="${i}"]`),l=document.querySelector('#nw .sl'),d=document.querySelector('#nw .sd');if(r&&l&&d){l.setAttribute('x1',r.dataset.cx);l.setAttribute('x2',r.dataset.cx);d.setAttribute('cx',r.dataset.cx);d.setAttribute('cy',r.dataset.cy);l.style.opacity=d.style.opacity=1}}
let ROLLING=false,ROLL=false;
document.addEventListener('pointerout',e=>{if(e.pointerType!=='mouse'||!D)return;const f=e.target.closest&&e.target.closest('#nw');if(f&&!(e.relatedTarget&&e.relatedTarget.closest&&e.relatedTarget.closest('#nw'))){selectNW(D.networth.length-1);const l=document.querySelector('#nw .sl'),d=document.querySelector('#nw .sd');if(l)l.style.opacity=d.style.opacity=0}});

let AL=0;
const POTC=['#2F8CFF','#67D4FF','#7D7AFF','#A78BFA','#4A6FE3','#8FB8FF','#C4B5FD','#5B6478'];
const KL={'Cash & bank':'Cash','Investments':'Stocks','Crypto':'Crypto'};
let AV=0;try{AV=+localStorage.getItem('alv')||0}catch(e){}
function byKind(items){const m={};items.forEach(x=>{const a=D.accounts.find(z=>z.name===x.name),k=KL[a&&a.kind]||'Cash';m[k]=(m[k]||0)+x.value});return Object.entries(m).map(([name,value])=>({name,value}))}
const isInv=p=>!!p&&/^(investasi|investment|投资)/i.test(p.name),alItems=(a,p)=>AV&&isInv(p)?byKind(a):a;
function alv(){return `<div style="display:flex;justify-content:center;margin-top:8px"><button class="ib alvb" data-alv="${AV?0:1}">${AV?'By account':'By category'}</button></div>`}
function alHtml(){const P=D.plan,tot=D.total||1,pots=P.pots.filter(p=>p.parts.length||p.short.length);if(AL>pots.length)AL=0;
 const tabs=`<div class="chips2"><button class="ib${AL?'':' on'}" data-al="0">All assets</button>${pots.map((p,i)=>`<button class="ib${AL==i+1?' on':''}" data-al="${i+1}">${esc(p.name)}</button>`).join('')}</div>`;
 if(AL){const p=pots[AL-1];
  return tabs+`<div class="sub" style="margin-bottom:16px"><span class="chip">${idr(p.value)}</span><span class="chip">${pc(p.value/tot)} of total assets</span></div>`+(p.short.length?`<p class="errnote">Balance is lower than the amount set for: ${esc(p.short.join(', '))}</p>`:'')+(p.parts.length?donut(topN(alItems(p.parts,p),6),[sh(p.value),'in pot'])+(isInv(p)?alv():''):'<p class="empty">No balance in this pot.</p>')}
 const ps=pots.concat(P.unassigned>0&&pots.length?[{name:'Unassigned',value:P.unassigned}]:[]);
 return tabs+(pots.length?`<div style="display:flex;gap:3px;height:16px;margin-bottom:12px">${ps.map((p,i)=>`<u style="width:${Math.max(p.value,0)/tot*100}%;background:${POTC[i%8]};border-radius:6px"></u>`).join('')}</div><div class="sub" style="margin-bottom:20px">${ps.map((p,i)=>`<span class="chip"><b style="color:${POTC[i%8]}">●</b> ${esc(p.name)} ${pc(Math.max(p.value,0)/tot)}</span>`).join('')}</div>`:'<p class="empty" style="margin-bottom:12px">Tap Edit pots to split your balances into pots.</p>')+donut(topN(D.accounts.map(a=>({name:a.name,value:a.value})),6),[sh(D.total),'total'],pots.length?(()=>{const m={};pots.forEach((q,i)=>q.parts.forEach(x=>{if(!m[x.name]||x.value>m[x.name][1])m[x.name]=[POTC[i%8],x.value]}));return it=>m[it.name]?m[it.name][0]:POTC[pots.length%8]})():null)}
let XB=0;function setXF(n){XF=n||null;const sel=$('#lcat');if($('#xb'))$('#xb').innerHTML=xbHtml();if(!sel)return;LT='expense';$('#ltype').value='expense';sel.value=XF&&[...sel.options].some(o=>o.value===XF)?XF:'';ledgerPage=0;if(XF){$('#ldet').open=true;LOPEN=true}renderLedger();if(XF)$('#ldet').scrollIntoView({behavior:CALM()?'auto':'smooth',block:'start'})}
function xbHtml(){const all=D.cats.map(c=>({name:c.name,value:c.v})),tt=all.reduce((s,x)=>s+x.value,0),big=all.length>1&&all[0].value/tt>.5,items=XB&&big?all.slice(1):all,tot=items.reduce((s,x)=>s+x.value,0);
 return (big?`<div class="chips2"><button class="ib${XB?'':' on'}" data-xb="0">All spending</button><button class="ib${XB?' on':''}" data-xb="1">Without ${esc(all[0].name)}</button></div>`:'')+(filt0()?`<div class="chipf"><span>${esc(XF)}</span><button data-xf="" aria-label="Clear filter">✕</button></div>`:'')+donut(topN(items,6),[sh(tot),'this month'],null,true)}
const filt0=()=>!!XF;
let XF=null;
function donut(items,c,f,filt){const col=(it,i)=>(f&&f(it))||(it.name==='Lainnya'?'#5B6478':PAL[i%7]),t=items.reduce((s,x)=>s+x.value,0),mxv=Math.max(...items.map(x=>x.value),1),R=54,C=2*Math.PI*R;let o=0;
 const arcs=items.map((it,i)=>{const l=it.value/t*C,g=items.length>1?3:0,s=`<circle class="seg1${filt&&XF===it.name?' sel':''}"${filt&&it.name!=='Lainnya'?` data-cat="${esc(it.name)}" tabindex="0" role="button" aria-label="${esc(it.name)}"`:''} cx="70" cy="70" r="${R}" fill="none" stroke="${col(it,i)}" stroke-width="14" stroke-dasharray="${Math.max(l-g,.1)} ${C}" stroke-dashoffset="${-o}" transform="rotate(-90 70 70)" data-tip="${esc(`<small>${it.name}</small><b>${idr(it.value)} · ${pc(it.value/t)}</b>`)}"/>`;o+=l;return s}).join('');
 return `<div class="split"><svg viewBox="0 0 140 140" class="donut${filt&&XF?' hasf':''}"><circle cx="70" cy="70" r="${R}" fill="none" stroke="var(--track)" stroke-width="14"/>${arcs}<text x="70" y="69" text-anchor="middle" class="dc1">${c[0]}</text><text x="70" y="84" text-anchor="middle" class="dc2">${c[1]}</text></svg>
 <ul class="leg">${items.map((it,i)=>`<li><i style="background:${col(it,i)}"></i><span>${esc(it.name)}</span><span class="lb"><u style="width:${Math.max(it.value,0)/mxv*100}%;background:${col(it,i)}"></u></span><b>${pc(it.value/t)}</b><em>${sh(it.value)}</em></li>`).join('')}</ul></div>`}

let YR=null;
function ieHtml(){const Y=D.years||[],multi=Y.length>1;if(multi&&!Y.includes(YR))YR=Y[Y.length-1];
 return `<div class="top"><h2>Income and expenses · ${multi?YR:'12 months'}</h2>${multi?`<div class="pill" style="margin:0">${Y.map(y=>`<button data-yr="${y}" aria-pressed="${y===YR}" class="${y===YR?'on':''}">${y}</button>`).join('')}</div>`:''}</div>${bars()}`}
function bars(){const Y=D.years||[],m=Y.length>1&&D.monthlyY[YR]?D.monthlyY[YR]:D.monthly,W=CW()||640,H=W<520?Math.round(Math.max(190,W*.62)):260,L=6,R=W<520?60:50,T=14,B=30,gw=(W-L-R)/m.length,bw=Math.min(15,gw/3),mx=Math.max(...m.flatMap(x=>[x.inc,x.exp]),1)*1.12,y=v=>T+(1-v/mx)*(H-T-B),bot=H-B;
 return `<svg viewBox="0 0 ${W} ${H}" class="ch"><defs><linearGradient id="bi" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#30D158"/><stop offset="1" stop-color="#63E6A0"/></linearGradient><linearGradient id="be" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FF375F"/><stop offset="1" stop-color="#FF8A9B"/></linearGradient></defs>${grid(0,mx,y,L,W-R+4,W-R+12)}
 ${m.map((x,i)=>{const c=L+gw*i+gw/2,rt=x.inc>0?pc((x.inc-x.exp)/x.inc):'–',rr=(v,f,xx)=>v>0?`<rect x="${xx}" y="${y(v)}" width="${bw}" height="${Math.max(bot-y(v),3)}" rx="${bw/2.6}" fill="url(#${f})"/>`:'';
 const none=!(x.inc>0||x.exp>0);
 return (none?`<rect x="${c-bw/2}" y="${bot-3}" width="${bw}" height="3" rx="1.5" fill="var(--track)" opacity=".7"/>`:rr(x.inc,'bi',c-bw-2)+rr(x.exp,'be',c+2))+(gw<26&&i%2?'':`<text class="ax" x="${c}" y="${H-8}" text-anchor="middle">${x.l}</text>`)+hit(c-gw/2,gw,H,none?`<small>${x.l}</small><b>No data yet</b>`:`<small><span>${x.l}</span> · <span>savings rate ${rt}</span></small><b class="up"><span>Income</span> ${idr(x.inc)}</b><b class="dn"><span>Expenses</span> ${idr(x.exp)}</b>`)}).join('')}</svg>
 <div class="sub" style="font-size:13px"><span><b class="up">●</b> Income</span><span><b class="dn">●</b> Expenses</span></div>`}

function cumul(){const W=460,H=250,L=6,R=48,T=14,B=28,n=D.days,pr=D.prevCum,cu=D.cum,mx=Math.max(...pr,...cu,1)*1.1,x=i=>L+i*(W-L-R)/(n-1),y=v=>T+(1-v/mx)*(H-T-B),bot=H-B,pl=a=>a.map((v,i)=>`${i?'L':'M'}${x(i)} ${y(v)}`).join(''),last=cu.length-1,st=(W-L-R)/(n-1);
 return `<svg viewBox="0 0 ${W} ${H}" class="ch"><defs><linearGradient id="cf" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#FF375F" stop-opacity=".25"/><stop offset="1" stop-color="#FF375F" stop-opacity="0"/></linearGradient></defs>${grid(0,mx,y,L,W-R+4,W-R+10)}
 <path d="${pl(pr)}" fill="none" stroke="var(--tx3)" stroke-width="2" stroke-linecap="round"/><path class="fade" d="${pl(cu)}L${x(last)} ${bot}L${x(0)} ${bot}Z" fill="url(#cf)"/><path class="draw" pathLength="1" d="${pl(cu)}" fill="none" stroke="#FF375F" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>
 <line class="xl" y1="${T}" y2="${bot}"/><circle class="xd" r="5.5" style="stroke:#FF375F"/><circle cx="${x(last)}" cy="${y(cu[last])}" r="5" fill="#fff" stroke="#FF375F" stroke-width="3"/>
 <text class="ax" x="${L}" y="${H-8}">1</text><text class="ax" x="${W-R}" y="${H-8}" text-anchor="end">${n}</text>
 ${cu.map((v,i)=>hit(x(i)-st/2,st,H,`<small>Day ${i+1}</small><b>${idr(v)}</b>${pr[i]!=null?`<small>Last month ${idr(pr[i])}</small>`:''}`,x(i),y(v))).join('')}</svg>
 <div class="sub" style="font-size:13px;margin-top:2px"><span><b class="dn">●</b> This month</span><span style="color:var(--tx3)">━</span><span>Last month</span></div>`}

function ring(r){const R=58,C=2*Math.PI*R,p=r==null?0:Math.max(0,Math.min(1,r)),tx=80+R*Math.cos(SAVINGS_TARGET*2*Math.PI-Math.PI/2),ty=80+R*Math.sin(SAVINGS_TARGET*2*Math.PI-Math.PI/2);
 return `<svg viewBox="0 0 160 160" role="img" aria-label="Savings rate ${r==null?'not available':Math.round(r*100)+' percent'}, 80 percent target" style="max-width:176px;margin:2px auto 0"><circle cx="80" cy="80" r="${R}" fill="none" stroke="var(--track)" stroke-width="14"/><circle cx="80" cy="80" r="${R}" fill="none" stroke="${savingsColor(r)}" stroke-width="14" stroke-linecap="round" stroke-dasharray="${p*C} ${C}" transform="rotate(-90 80 80)" class="draw" pathLength="${C}" style="stroke-dasharray:${p*C} ${C};stroke-dashoffset:0;animation:none"/><circle cx="${tx}" cy="${ty}" r="4.5" fill="var(--bg)" stroke="var(--tx2)" stroke-width="2"/><text x="80" y="87" text-anchor="middle" style="fill:var(--tx);font-size:33px;font-weight:700;letter-spacing:-.03em">${r==null?'–':Math.round(r*100)+'%'}</text><text x="80" y="105" text-anchor="middle" class="dc2">80% TARGET</text></svg>`}
function spark(selected,r){const W=Math.max(280,r.length*54),H=140,cell=W/r.length,bw=Math.min(23,cell*.48),base=92,maxUp=48;
 return `<div class="ratescroll"><svg viewBox="0 0 ${W} ${H}" style="width:${W}px" role="group" aria-label="Monthly savings rates since December 2026"><line class="ratetarget" x1="0" x2="${W}" y1="${base-maxUp*SAVINGS_TARGET}" y2="${base-maxUp*SAVINGS_TARGET}"/>${r.map((x,i)=>{const c=cell*i+cell/2,v=x.v,neg=v!=null&&v<0,h=v==null?2:neg?Math.max(3,Math.min(Math.abs(v),.4)/.4*20):Math.max(3,Math.min(v,1)*maxUp),y=neg?base:base-h,label=v==null?'—':pc(v),fill=savingsColor(v);return `<g class="ratebar ${i===selected?'selected':''}" data-rate-index="${i}" tabindex="0" role="button" aria-label="${esc(x.l)} savings rate: ${v==null?'no income':pc(v)}"><rect class="rate-cell" x="${cell*i+2}" y="0" width="${cell-4}" height="${H}" rx="9" fill="transparent"/><rect x="${c-bw/2}" y="${y}" width="${bw}" height="${h}" rx="${bw/2}" fill="${fill}"/><text class="ratelabel" x="${c}" y="${neg?base+h+12:Math.max(13,y-6)}" text-anchor="middle">${label}</text><text class="ratemonth" x="${c}" y="130" text-anchor="middle">${esc(x.short)}</text></g>`}).join('')}</svg></div><div class="ratelegend"><span><i style="background:#16A34A"></i>80%+ · target</span><span><i style="background:linear-gradient(90deg,#22C55E,#F59E0B)"></i>60–79%</span><span><i style="background:linear-gradient(90deg,#F59E0B,#DC2626)"></i>0–59%</span><span><i style="background:#991B1B"></i>Deficit</span><span><i style="background:var(--track)"></i>No income</span></div>`}
function srEx(){return !!(D&&D.savex&&D.savex.length)&&SR_EX}
function srView(){const e=srEx();return (D.rates||[]).map(x=>({l:x.l,short:x.short,inc:x.inc,exp:e?x.exp2:x.exp,ex:x.ex||0,v:e?x.v2:x.v}))}
function srShell(){const n=D.savex||[],on=srEx(),lab=n.length===1?'Without '+n[0]:'Without '+n.length+' categories';
 return `<div class="top"><h2 id="srt"></h2></div>${n.length?`<div class="pill" id="srx" role="group" aria-label="Savings rate basis"><button data-srx="0" aria-pressed="${!on}" class="${on?'':'on'}">All</button><button data-srx="1" aria-pressed="${on}" class="${on?'on':''}">${esc(lab)}</button></div>`:''}<div id="savingsContent"></div>`}
function savingsMarkup(){const rs=SR_SHOW||(SR_SHOW=srView()),idx=rs.length?Math.max(0,Math.min(SR_SELECTED==null?rs.length-1:SR_SELECTED,rs.length-1)):0,m=rs[idx]||{l:'No month data',v:null,inc:0,exp:0,ex:0},net=m.inc-m.exp,e=srEx(),base=D.rates[idx]&&D.rates[idx].v,dl=e&&m.v!=null&&base!=null?Math.round((m.v-base)*100):0,status=m.v==null?'No income recorded':m.v<0?'Deficit this month':m.v>=SAVINGS_TARGET?'80% target reached':m.v>=.6?'Approaching the 80% target':'Below the 80% target';SR_SELECTED=idx;SR_TITLE=`Savings rate · ${m.l} · 80% target`;
 return `${ring(m.v)}<p style="text-align:center;color:var(--tx2);font-size:13px;margin-top:6px">${status}</p><div class="srd">${dl>0?`<span class="chip up">+${dl} pts vs. all spending</span>`:''}</div>${rs.length>1?spark(idx,rs):''}<div class="mini"><span>Income</span><b>${idr(m.inc)}</b><span>Expenses</span><b>${idr(m.exp)}</b>${e?`<span class="exr">Excluded: ${D.savex.map(esc).join(', ')}</span><b class="exr">${idr(m.ex)}</b>`:''}<span>Net savings</span><b style="color:${net>=0?savingsColor(m.v):'#DC2626'}">${net<0?'−':''}${idr(Math.abs(net))}</b></div>`}
let SR_TITLE='';
function renderSavings(){const el=$('#savingsContent');if(!el)return;const first=SR_SELECTED==null,old=el.querySelector('.ratescroll')?.scrollLeft||0;el.innerHTML=savingsMarkup();const sc=el.querySelector('.ratescroll');if(sc)sc.scrollLeft=first?sc.scrollWidth:old;const h=$('#srt');if(h&&h.dataset.k!==SR_TITLE){h.dataset.k=SR_TITLE;h.textContent=SR_TITLE}}
/* tween savings rate: ring, angka, dan batang bergerak halus dari nilai lama ke nilai baru */
function srTo(to,anim){cancelAnimationFrame(SR_RAF);const from=SR_SHOW,calm=matchMedia('(prefers-reduced-motion:reduce)').matches;
 if(!anim||calm||!from||from.length!==to.length){SR_SHOW=to;renderSavings();return}
 const t0=performance.now(),T=620,L=(a,b,k)=>a==null||b==null?(k<1?a:b):a+(b-a)*k;
 const f=t=>{const k=Math.min(1,(t-t0)/T),e=1-Math.pow(1-k,3);SR_SHOW=to.map((x,i)=>({...x,v:L(from[i].v,x.v,e),exp:L(from[i].exp,x.exp,e),ex:L(from[i].ex,x.ex,e)}));renderSavings();if(k<1)SR_RAF=requestAnimationFrame(f)};SR_RAF=requestAnimationFrame(f)}
function setSrx(on){if(on===SR_EX)return;SR_EX=on;try{localStorage.setItem('srx',on?'1':'0')}catch(e){}
 const g=$('#srx');if(g)[...g.children].forEach((b,i)=>{const a=(i===1)===on;b.classList.toggle('on',a);b.setAttribute('aria-pressed',a)})
 srTo(srView(),true)}
function selectRate(i){if(!D||!D.rates[i])return;SR_SELECTED=i;renderSavings()}

const etaOf=(left,v)=>{if(left<=0)return 'Reached';if(!v)return '–';const n=Math.ceil(left/v),d=new Date();d.setDate(1);d.setMonth(d.getMonth()+n);return `Reached around ${d.toLocaleDateString('en-US',{month:'short',year:'numeric'})} (${n} month${n>1?'s':''})`};
function slider(t,i){const left=Math.max(t.amount-t.have,0),base=t.per!=null?t.per:left/12,step=100000,mx=Math.max(Math.ceil(left/3/1e6)*1e6,Math.ceil(base*2/1e6)*1e6,5e6),v=Math.min(mx,Math.max(step,Math.round(base/step)*step));
 return `<label class="tgr">Save per month: <b id="sv${i}">${idr(v)}</b><input type="range" min="${step}" max="${mx}" step="${step}" value="${v}" data-slide="${i}" data-left="${left}" aria-label="Save per month"></label><p class="hint" id="se${i}">${etaOf(left,v)}</p>`}
function planMarkup(){const P=D.plan,
 rk=b=>{const p=b.limit?b.spent/b.limit:0;return !b.limit?2:p>1?0:p>b.pace+.1?1:2},
 bs=[...P.budgets].sort((a,b)=>rk(a)-rk(b)||(b.limit?b.spent/b.limit:0)-(a.limit?a.spent/a.limit:0)),
 bcell=b=>{const p=b.limit?b.spent/b.limit:0,st=!b.limit?['No limit','var(--tx2)']:p>1?['Over limit','var(--neg)']:p>b.pace+.1?['Too fast','var(--warn)']:['On track','var(--pos)'];
  return `<div class="bt" data-bud="${esc(b.name)}" tabindex="0" role="button"><span class="bn">${ico({category:b.name})} ${esc(b.name)}</span><div class="bartr"><u style="width:${Math.min(p,1)*100}%;background:${st[1]}"></u></div><span>${sh(b.spent)}${b.limit?' / '+sh(b.limit):''}</span><small style="color:${st[1]}">${st[0]}${b.limit?' '+pc(p):''}</small></div>`},
 bud=bs.filter(b=>rk(b)<2).map(bcell).join(''),rest=bs.filter(b=>rk(b)>=2),
 lt=P.leaks.reduce((s,l)=>s+l.v,0),
 leak=P.leaks.length?`<details class="lk"><summary><b>Spending leaks</b><span>${P.leaks.length} found, ${sh(lt)}</span><em>View ›</em></summary>${P.leaks.map(l=>`<div class="lkr"><div>${esc(l.name)}<small>${esc(l.why)}</small></div><b>${idr(l.v)}</b></div>`).join('')}</details>`:`<div class="lk"><div class="lkn"><b>Spending leaks</b><span>None this month</span></div></div>`,
 tg=P.targets.map((t,i)=>{const p=t.have/t.amount,done=p>=1;
  return `<div class="tg"><div class="tgh"><span>${t.logo?`<img src="${t.logo}" alt="">`:""}${esc(t.name)}</span><small>${t.deadline?'by '+esc(t.deadline):'no deadline'}</small></div><strong${done?' class="up"':''}>${pc(p)}</strong><div class="bartr"><u style="width:${Math.min(p,1)*100}%"></u></div>${!done?slider(t,i):''}<dl><dt>Saved</dt><dd>${idr(t.have)}</dd><dt>Target</dt><dd>${idr(t.amount)}</dd><dt>${done?'Status':'Remaining'}</dt><dd>${done?'Reached':idr(t.amount-t.have)}</dd>${!done&&t.per!=null?`<dt>Needed per month</dt><dd>${idr(t.per)}</dd>`:''}</dl>${t.missing.length?`<small class="dn">Account not found: ${esc(t.missing.join(', '))}</small>`:''}</div>`}).join('');
 PLT=`<section class="g s12"><div class="top"><h2>Targets</h2><button class="ib" data-edit="targets">Edit targets</button></div>${tg?`<div class="tgs">${tg}</div>`:'<p class="empty">Tap Edit targets to add one.</p>'}</section>`;
 return `<section class="g s12"><div class="top"><h2>Budget control, this month</h2><button class="ib" data-edit="limits">Edit limits</button></div>${P.budgets.length?(bud?`<div class="bud">${bud}</div>`:'<p class="empty">Nothing is over limit or running fast.</p>')+(rest.length?`<details class="budmore"><summary>${rest.length} more categories</summary><div class="bud">${rest.map(bcell).join('')}</div></details>`:''):'<p class="empty">Tap Edit limits to set monthly limits.</p>'}</section><section class="g s12 slim">${leak}</section>`}
let PLT='';

const TABS=['home','budget','tx','wealth'];
const TABN=()=>[['home',L2('Summary','概览')],['budget',L2('Budget','预算')],['tx',L2('Transactions','流水')],['wealth',L2('Wealth','资产')]];
const tabOf=e=>e.dataset.p||(e.matches('.ledger')?'tx':e.querySelector('#mb,.dbars,#xb,[data-edit=limits]')?'budget':e.querySelector('#alloc,[data-edit=targets]')?'wealth':'home');
const sumBal=f=>D.accounts.filter(f).reduce((a,b)=>a+b.value,0);
const posHtml=()=>`<section class="g s12" data-p="home"><div class="pos">${[[L2('Assets','总资产'),sumBal(a=>a.value>0)],[L2('Debt','负债'),-sumBal(a=>a.value<0)],[L2('Liquid cash','流动资金'),sumBal(a=>a.value>0&&a.kind==='Cash & bank')]].map(([l,v])=>`<div><small>${l}</small><b>${idr(v)}</b></div>`).join('')}</div></section>`;
const debtHtml=()=>{const d=D.debts;if(!d)return'';
 const blur=HIDE?'blr':'',tgl=s=>s.slice(8)+'/'+s.slice(5,7)+'/'+s.slice(0,4);
 const row=(x,piu)=>{const nm=`<span class="${blur}">${esc(x.name||L2('No name','未填写姓名'))}</span>`,amt=`<b class="${piu?'up':'dn'}">${idr(x.amount)}</b>`;
  if(x.ket!==undefined)return `<div class="dr"><div>${nm}<small>${esc(x.ket)}</small></div>${amt}</div>`;
  if(x.akun)return `<div class="dr"><div>${nm}<small>${L2('Account balance','账户余额')}</small></div>${amt}</div>`;
  return `<details><summary class="dr"><div>${nm}<small>${x.items.length} ${L2('records · tap for details','条记录 · 点击查看')}</small></div>${amt}</summary><ul>${x.items.map(i=>`<li><div>${i.v<0?L2('Money out','支出'):L2('Money in','收入')} · ${tgl(i.date)}<small class="${blur}">${esc([i.account,i.note].filter(Boolean).join(' · '))}</small></div><span>${idr(Math.abs(i.v))}</span></li>`).join('')}</ul></details>`};
 const col=(judul,ket,list,piu)=>`<div><h3>${judul}</h3><p class="hint">${ket}</p><strong>${idr(list.reduce((s,x)=>s+x.amount,0))}</strong>${list.map(x=>row(x,piu)).join('')||`<p class="empty">${L2('Nothing outstanding.','没有未结清款项。')}</p>`}</div>`;
 return `<section class="g s12" data-p="home" data-notr><div class="top"><h2>${L2('Utang & piutang','借贷明细')}</h2><button class="ib" data-edit="debts">${L2('Edit','编辑')}</button></div><div class="dg">${col('Piutang',L2('Who owes you','别人欠你'),d.piutang,true)}${col('Utang',L2('What you owe','你欠别人'),d.utang,false)}</div></section>`};
const ACC=[[/bbca|\bbca\b/i,'#0060AF'],[/bmri|mandiri/i,'#F5B301'],[/bri/i,'#00529C'],[/seabank/i,'#EA5F00'],[/jago/i,'#FFAD00'],[/darurat/i,'#008577'],[/iwip/i,'#7AC143'],[/emas|gold/i,'#FFC233'],[/bitcoin|btc|比特币/i,'#F7931A'],[/stockbit|saham/i,'#30B46C'],[/deposito/i,'#7D7AFF'],[/reksa/i,'#2FB8C6']];
const accCol=a=>a.value<0?'#FF453A':(ACC.find(r=>r[0].test(a.name))||[0,'#2F8CFF'])[1];
const FIT=[[/bbca|bmri/i,'100%'],[/\bbca\b/i,'74%','#0060AF'],[/bri/i,'66%','#00529C'],[/seabank/i,'86%'],[/iwip/i,'86%','#141a26']];
const accIco=a=>{const f=FIT.find(r=>r[0].test(a.name))||[0,'100%'];return a.logo?`<i class="av"${f[2]?` style="background:${f[2]}"`:''}><img src="${a.logo}" alt="" style="width:${f[1]};height:${f[1]}"></i>`:`<i class="av" aria-hidden="true">${[[/emas|gold/i,'🥇'],[/saham|股/i,'📈'],[/reksa/i,'📊'],[/deposito/i,'🏦'],[/piutang/i,'🤝'],[/paylater/i,'🧾'],[/cash|tunai|现金/i,'💵']].find(r=>r[0].test(a.name))?.[1]||esc(a.name.slice(0,1).toUpperCase())}</i>`};
const accHtml=()=>{const pos=D.accounts.filter(a=>a.value>0),tot=pos.reduce((s,a)=>s+a.value,0)||1;
 return `<section class="g s12" data-p="wealth"><h2>${L2('Accounts','账户')}</h2><div class="mix" aria-hidden="true">${pos.map(a=>`<u style="flex:${a.value} 1 0;background:${accCol(a)}"></u>`).join('')}</div><div class="wal">${D.accounts.map(a=>`<article class="wc" style="--c:${accCol(a)}"><header>${accIco(a)}<em>${a.value<0?L2('Debt','负债'):pc(a.value/tot)}</em></header><span>${esc(a.name)}</span><b>${idr(a.value)}</b></article>`).join('')}</div></section>`};
function tabs(){return `<div class="tabs" role="tablist" style="--i:${TABS.indexOf(TAB)}">${TABN().map(([k,l])=>`<button role="tab" aria-selected="${TAB===k}" data-tab="${k}" class="${TAB===k?'on':''}">${l}</button>`).join('')}</div>${D.demo?'<p class="hint">Demo mode, all numbers are made up. Tap Logout to exit.</p>':''}`}
const fmtN=v=>v?new Intl.NumberFormat('id-ID').format(v):'';
const moodOf=(lim,spent)=>{const p=lim?spent/lim:0,pace=D.today/D.days;return !lim?'ok':(p>=1||(p>=.9&&pace<.85))?'bad':p>pace+.1?'warn':'ok'};
const MOODC={ok:'var(--ok)',warn:'var(--wn)',bad:'var(--bd)'},MOODT={ok:'On track',warn:'Too fast',bad:'Critical'};
const WAVE='M-120 0q30-10 60 0t60 0t60 0t60 0t60 0t60 0t60 0t60 0V420H-120Z';
function tankSvg(){return `<svg viewBox="0 0 240 320" role="img" aria-label="Budget tank"><defs><clipPath id="tkc"><rect x="20" y="10" width="200" height="300" rx="46"/></clipPath><linearGradient id="tkg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".14"/><stop offset="1" stop-color="#fff" stop-opacity=".03"/></linearGradient></defs><rect x="20" y="10" width="200" height="300" rx="46" fill="url(#tkg)"/><g clip-path="url(#tkc)"><g id="tkw" style="color:var(--ok)"><g id="wv" style="transform:translateY(312px)"><g transform="translate(-40 6)"><path class="w2" d="${WAVE}" fill="currentColor" opacity=".42"/></g><path class="w1" d="${WAVE}" fill="currentColor" opacity=".92"/></g></g></g>${[.25,.5,.75].map(t=>`<line x1="20" x2="36" y1="${10+300*(1-t)}" y2="${10+300*(1-t)}" stroke="rgba(255,255,255,.3)" stroke-width="2" stroke-linecap="round"/>`).join('')}<rect x="20" y="10" width="200" height="300" rx="46" fill="none" stroke="rgba(255,255,255,.3)" stroke-width="2"/></svg>`}
function pdText(left,days){return `About ${idr(Math.max(left,0)/days)} per day for ${days} day${days>1?'s':''}, today included.`}
function tkSet(left,lim){const f=lim?Math.max(0,Math.min(1,left/lim)):0,y=10+300*(1-f)+(f>0?0:4),mood=moodOf(lim,lim-left),wv=$('#wv'),w=$('#tkw'),c=$('#tks');
 if(wv)wv.style.transform=`translateY(${y}px)`;if(w)w.style.color=MOODC[mood];if(c){c.textContent=MOODT[mood];c.style.background=MOODC[mood]}
 const v=$('#tkv');if(v)v.textContent=idr(Math.max(left,0));const l=$('#tkl');if(l)l.textContent=left<0?'over budget':'left to spend'}
function tkInit(){const tk=$('#tk');if(!tk)return;const lim=+tk.dataset.lim,left=+tk.dataset.left;if(CALM())tkSet(left,lim);else{const wv=$('#wv');wv.style.transition='none';wv.style.transform='translateY(312px)';wv.getBoundingClientRect();wv.style.transition='';requestAnimationFrame(()=>requestAnimationFrame(()=>tkSet(left,lim)))}}
function tkPreview(){const tk=$('#tk');if(!tk)return;const lim=+tk.dataset.lim,left=+tk.dataset.left,days=+tk.dataset.days,x=num($('#buy').value),l2=left-x;
 tkSet(l2,lim);$('#tkd').textContent=pdText(l2,days);
 $('#buyr').textContent=!x?'':l2<0?'This puts you over the monthly budget.':`If I buy this: ${idr(l2)} left, ${idr(l2/days)} per day.`}
function applyMood(){let m='ok';if(D){const lim=(D.demo&&DM!=null?DM:D.plan.raw.monthly)||0;m=moodOf(lim,D.exp)}document.body.dataset.mood=m}
function limHint(lim){const s=D.plan.budgets.reduce((a,b)=>a+(b.limit||0),0);if(!lim||!s)return'';
 return s>lim?`<p class="hint" style="color:var(--neg)">⚠️ ${L2('Category limits exceed the monthly budget by','分类限额超出每月预算')} ${idr(s-lim)}</p>`:`<p class="hint">${L2('Not yet allocated to a category:','尚未分配到分类：')} ${idr(lim-s)}</p>`}
function leftHtml(){const lim=(D.demo&&DM!=null?DM:D.plan.raw.monthly)||0,left=lim-D.exp,days=D.days-D.today+1,p=lim?D.exp/lim:0,mood=moodOf(lim,D.exp),
 daily=D.cum.map((v,i)=>v-(i?D.cum[i-1]:0)),mxv=Math.max(...daily,1),mxi=daily.indexOf(Math.max(...daily)),mon=D.month.split(' ')[0],
 bars=Array.from({length:D.days},(_,i)=>i<daily.length?`<i class="${daily[i]>0?'f':''}${i===mxi&&daily[i]>0?' mx':''}${i===daily.length-1?' td':''}" style="height:${Math.max(daily[i]/mxv*100,3)}%" data-day="${i+1}" data-tip="${esc(`<small>${i+1} ${mon}</small><b>${idr(daily[i])}</b>`)}"></i>`:'<i></i>').join('');
 return `<div class="hd"><h1>Left to spend</h1><p>${D.month}</p></div><div class="grid"><section class="g s12"><div class="top"><h2>Monthly budget</h2><button class="ib" id="mbe" aria-expanded="${lim?'false':'true'}">Edit budget</button></div>
 ${lim?`<div class="tank"><div class="tk" id="tk" data-lim="${lim}" data-left="${left}" data-days="${days}">${tankSvg()}<div class="tkn"><strong id="tkv">${idr(Math.max(left,0))}</strong><small id="tkl">${left<0?'over budget':'left to spend'}</small></div></div>
 <div class="tkinfo"><span class="st" id="tks" style="background:${MOODC[mood]}">${MOODT[mood]}</span><p>Spent ${idr(D.exp)} of ${idr(lim)} (${pc(p)})</p><p id="tkd">${left>0?pdText(left,days):'Nothing left for this month.'}</p>
 <div class="buy"><label for="buy">Kalau gua beli ini…</label><input id="buy" inputmode="numeric" placeholder="1.500.000" autocomplete="off"></div><p class="hint" id="buyr" aria-live="polite"></p></div></div>`:`<p class="empty">Set one total for the month to see the tank. Spent so far: ${idr(D.exp)}</p>`}
 <div class="bf" id="mbf"${lim?' hidden':''}><input id="mb" inputmode="numeric" aria-label="Monthly budget" value="${HIDE?'':fmtN(lim)}" placeholder="18.000.000"><button class="ib" id="mbs">Save budget</button></div>${limHint(lim)}<p id="mberr" style="color:var(--neg);font-size:13px"></p></section>
 ${lim?`<section class="g s12"><h2>Daily spending</h2><div class="dbars">${bars}</div><div class="dax"><span>1</span><span>${D.days}</span></div>${daily[mxi]>0?`<p class="hint">Heaviest day: ${mxi+1} ${mon} · ${idr(daily[mxi])}</p>`:''}</section>`:''}</div>`}
async function saveMonthly(){const v=num($('#mb').value);if(!v)return $('#mberr').textContent='Enter an amount above 0.';
 if(D.demo){DM=v;return render()}
 try{const r=await fetch('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({...D.plan.raw,monthly:v})});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);await load(false)}catch(e){$('#mberr').textContent='Failed to save: '+e.message}}
function render(){
 applyMood();
 const budgetSec=leftHtml().replace(/^[\s\S]*?<div class="grid">/,'').replace(/<\/div>\s*$/,'');
 const dlt=D.total-D.prevTotal,dp=D.prevTotal?dlt/Math.abs(D.prevTotal):0,
 cats=D.cats.concat(D.prevOnly).sort((a,b)=>Math.max(b.v,b.p)-Math.max(a.v,a.p)).slice(0,7),cm=Math.max(...cats.map(c=>c.v),1),
 nwt=D.needwant?Object.values(D.needwant).reduce((a,b)=>a+b,0):0,nwv=k=>(D.needwant&&D.needwant[k])||0,
 kinds=topN(D.kinds,4),dir=dlt>=0?'up':'dn',sg=dlt>=0?'+':'−';
 $('#upd').textContent=(D.stale?L2('Old data, last updated ','旧数据，更新于 '):'Updated ')+new Date(D.fetched*1000).toLocaleTimeString('en-US',{hour:'2-digit',minute:'2-digit'});
 const PM=planMarkup();
 $('#app').innerHTML=tabs()+`<div class="hd"><h1>${TABN()[TABS.indexOf(TAB)][1]}</h1><p>${D.month}</p></div><div class="grid">${budgetSec}
<section class="g s8"><div class="top"><h2>Net worth</h2><div class="seg" id="seg">${[3,6,12,0].map(n=>`<button data-n="${n}" class="${n==N?'on':''}">${n?n+' mo':'All'}</button>`).join('')}</div></div>
 <div class="big" id="bn">${idr(D.total)}</div>
 <div class="sub">${D.prevTotal==null?`<span>${L2('No earlier month to compare yet','暂无上月数据可比较')}</span>`:`<span class="chip ${dir}">${dlt>=0?'▲':'▼'} ${HIDE?'':sg+sh(Math.abs(dlt))+' · '}${sg}${pc(Math.abs(dp))}</span><span>vs. previous month-end</span>`}</div>${D.fx&&D.fx.missing&&D.fx.missing.length?`<p class="hint" style="color:var(--neg)">⚠️ ${L2('Net worth is incomplete, no rate for','净资产不完整，缺少汇率：')} ${esc(D.fx.missing.join(', '))}</p>`:''}${fxNote()}${D.fx&&Object.keys(D.fx.rates||{}).length?`<p class="hint">${L2('Past months are estimates using today’s exchange rates.','过去月份按今日汇率估算。')}</p>`:''}<div id="nw">${area(N)}</div></section>
<section class="g s4">${srShell()}</section>${posHtml()}${debtHtml()}${PLT}${accHtml()}
<section class="g s12"><div class="top"><h2>Asset allocation</h2><button class="ib" data-edit="pots">Edit pots</button></div><div id="alloc">${alHtml()}</div></section>
<section class="g s12"><h2>Expense breakdown · this month</h2><div id="xb">${D.cats.length?xbHtml():'<p class="empty">No expenses this month.</p>'}</div></section>
<section class="g s12"><div id="ie">${ieHtml()}</div></section>
<section class="g s12" data-p="tx"><h2>Largest expenses · this month</h2>${D.tops.map(t=>`<div class="tx"><span>${esc(t.d)}</span><div><span class="${HIDE?'blr':''}">${esc(t.n)}</span><p>${esc(t.c)}</p></div><b>${idr(t.v)}</b></div>`).join('')||'<p class="empty">No transactions this month.</p>'}</section>
<section class="g s12" data-p="budget"><h2>Spending this month</h2><h3>By account</h3>${D.byAcc.length?donut(topN(D.byAcc,6),[sh(D.exp),'this month']):'<p class="empty">No data available.</p>'}<h3>${D.needwant?'Needs and wants':'Top merchants'}</h3>${D.needwant?`<div class="nw"><u style="width:${nwv('need')/nwt*100}%;background:#2F8CFF"></u><u style="width:${nwv('want')/nwt*100}%;background:#A78BFA"></u><u style="width:${nwv('other')/nwt*100}%;background:var(--track)"></u></div><ul class="leg">${[['Needs','need','#2F8CFF'],['Wants','want','#A78BFA'],['Unlabeled','other','#5B6478']].map(([a,k,c])=>`<li><i style="background:${c}"></i><span>${a}</span><b>${pc(nwv(k)/nwt)}</b><em>${sh(nwv(k))}</em></li>`).join('')}</ul>`:`<ul class="leg">${D.who.map((w,i)=>`<li><i style="background:${PAL[i]}"></i><span>${esc(w.name)}</span><b></b><em>${sh(w.value)}</em></li>`).join('')}</ul>`}</section>
${PM}
<section class="g s12 ledger"><details id="ldet"${LOPEN?' open':''}><summary><h2>All transactions</h2><span>${D.expenses.length.toLocaleString('en-US')} records</span><em>View ›</em></summary><div class="filters"><select id="ltype" aria-label="Transaction type">${[['expense','Expenses'],['income','Income'],['transfer','Transfers & adjustments'],['all','All types']].map(([v,l])=>`<option value="${v}"${v===LT?' selected':''}>${l}</option>`).join('')}</select><input id="lfq" type="search" placeholder="Search merchant or note…" aria-label="Search transactions"><input id="lfrom" type="date" aria-label="From date"><input id="lto" type="date" aria-label="To date"><select id="lcat"><option value="">All categories</option>${D.ledgerCategories.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('')}</select><select id="lacc"><option value="">All accounts</option>${D.expenseAccounts.map(x=>`<option value="${esc(x)}">${esc(x)}</option>`).join('')}</select></div><div id="ledgerbody"></div></details></section></div>`;
 document.querySelectorAll('#app .grid>section').forEach(e=>e.hidden=tabOf(e)!==TAB);if(TAB==='tx')$('#ldet').open=true;tkInit();bindLedger();renderLedger();cancelAnimationFrame(SR_RAF);{const v=srView();if(first)SR_SHOW=v.map(x=>({...x,v:x.v==null?null:0,exp:0,ex:0}));else SR_SHOW=v;renderSavings();if(first)srTo(v,true)}$('#ldet').ontoggle=e=>{LOPEN=e.target.open};
 $('#seg').onclick=e=>{if(e.target.dataset.n===undefined)return;const n=+e.target.dataset.n;N=n;$('#nw').innerHTML=area(N);[...$('#seg').children].forEach(b=>b.classList.toggle('on',+b.dataset.n===N))};
 if((first||ROLL)&&!HIDE&&!CALM())odo($('#bn'),idr(D.total));ROLL=false;celebrate();
 first=false}

function filteredExpenses(){const q=$('#lfq').value.trim().toLocaleLowerCase(),from=$('#lfrom').value,to=$('#lto').value,cat=$('#lcat').value,acc=$('#lacc').value;return D.expenses.filter(x=>(!q||`${x.name} ${x.note} ${x.category} ${x.account}`.toLocaleLowerCase().includes(q))&&(!from||x.date>=from)&&(!to||x.date<=to)&&(!cat||x.category===cat)&&(!acc||x.account===acc)&&(LT==='all'||(x.type==="adjustment"||x.type==="loan"?"transfer":x.type==="refund"?"expense":x.type)===LT))}
function fxo(x){if(HIDE)return'\u2063'+x.ccy+' 8.888\u2063';return x.ccy+' '+new Intl.NumberFormat('en-US',{maximumFractionDigits:x.orig<1?8:2}).format(x.orig)}
function fxNote(){const f=D.fx;if(!f)return'';const k=Object.keys(f.rates||{}),p=[];if(k.length)p.push(`<span>Converted to IDR</span> <span>${esc(k.join(', '))}</span>`+(f.asof?` <span>· rates</span> <span>${esc(f.asof)}</span>`:''));if(f.approx)p.push('<span>Some transactions use the rate of the nearest available day.</span>');if(f.pending)p.push('<span>Some historical rates are still loading, refresh in a moment.</span>');if(f.missing&&f.missing.length)p.push(`<span class="dn">No rate for</span> <span class="dn">${esc(f.missing.join(', '))}</span><span class="dn">: excluded.</span>`);return p.length?`<p class="hint" id="fxn">${p.join(' · ')}</p>`:''}
function renderLedger(){const rows=filteredExpenses(),pages=Math.max(1,Math.ceil(rows.length/PAGE_SIZE));ledgerPage=Math.min(ledgerPage,pages-1);const start=ledgerPage*PAGE_SIZE,shown=rows.slice(start,start+PAGE_SIZE);$('#ledgerbody').innerHTML=`<div class="ledgerbar"><span>${rows.length.toLocaleString('en-US')} transactions · ${rows.length?`${start+1}–${Math.min(start+PAGE_SIZE,rows.length)}`:'0'}${LT!=='all'&&rows.length?' · total '+idr(rows.reduce((s,x)=>s+x.amount,0)):''}</span><div class="pages"><button id="lprev" ${ledgerPage===0?'disabled':''}>Previous</button><span>${ledgerPage+1}/${pages}</span><button id="lnext" ${ledgerPage>=pages-1?'disabled':''}>Next</button><button id="lexport">Download CSV</button></div></div>${shown.length?`<div class="ledgerrows"><div class="ledgerhead"><span>Date</span><span>Transaction</span><span>Category</span><span>Account</span><span>Amount</span></div>${shown.map(x=>`<div class="ledgerrow"><span class="lmeta">${esc(x.date)}</span><span class="${HIDE?'blr':''}"><i class="ic" aria-hidden="true">${ico(x)}</i> ${esc(x.name)}${x.note&&x.note!==x.name?`<small>${esc(x.note)}</small>`:''}</span><span class="lcat">${esc(x.category)}${x.type==='refund'?' · Refund':x.type==='loan'?' · Loan':''}</span><span>${esc(x.account)}</span><b class="${x.type==='income'?'up':''}">${x.type==='income'?'+':''}${idr(x.amount)}${x.ccy?`<small>${fxo(x)}</small>`:''}</b></div>`).join('')}</div>`:'<p class="empty">No transactions match these filters.</p>'}`;$('#lprev').onclick=()=>{ledgerPage--;renderLedger()};$('#lnext').onclick=()=>{ledgerPage++;renderLedger()};$('#lexport').onclick=()=>downloadExpenses(rows)}
function bindLedger(){['lfq','lfrom','lto','lcat','lacc','ltype'].forEach(id=>$('#'+id).addEventListener(id==='lfq'?'input':'change',()=>{if(id==='ltype')LT=$('#ltype').value;ledgerPage=0;renderLedger()}))}
function downloadExpenses(rows){const cell=(v,isText=false)=>{let s=String(v??'');if(isText&&/^\s*[=+\-@]/.test(s))s="'"+s;return '"'+s.replace(/"/g,'""')+'"'},csv=['Date,Merchant,Category,Account,Note,Type,Amount,Original amount,Currency,Rate to IDR',...rows.map(x=>[x.date,x.name,x.category,x.account,x.note,x.type,x.amount,x.orig??'',x.ccy??'',x.rate??''].map((v,i)=>cell(v,i<6)).join(','))].join('\r\n'),blob=new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download='expense-history.csv';a.click();URL.revokeObjectURL(url)}

async function load(refresh){const b=$('#rf');b.classList.add('spin');b.disabled=true;
 try{const r=await fetch('/api/data'+(refresh?'?refresh=1':''));const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);if(j.demo&&!D)HIDE=false,syncHide();D=j;if(refresh){SR_SELECTED=null;NW_SELECTED=null;ROLL=true}render();if(TAB==='left'&&refresh)tkInit()}
 catch(e){if(!D)$('#app').innerHTML=`<section class="g err"><h2>Unable to load data</h2><p>${esc(e.message)}</p><p>Check the <code>.env</code> file or <code>WALLET_API_TOKEN</code> environment variable, then click Refresh.</p></section>`;else{const n=document.createElement('div');n.className='errnote';n.setAttribute('role','status');n.textContent='Refresh failed: '+e.message;$('#app').prepend(n)}}
 b.classList.remove('spin');b.disabled=false}
$('#rf').onclick=()=>load(true);
const EYE='<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>';
function syncHide(){const b=$('#hd');b.setAttribute('aria-pressed',HIDE);b.setAttribute('aria-label',HIDE?'Show amounts':'Hide amounts');
 b.innerHTML=`<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round">${EYE}${HIDE?'<path d="M3 3l18 18"/>':''}</svg>${HIDE?'Show':'Hide'}`}
$('#hd').onclick=()=>{HIDE=!HIDE;try{localStorage.setItem('hide',HIDE?'1':'0')}catch(e){}syncHide();document.getElementById('tip').style.opacity=0;if(D){render();if(HIDE&&!CALM())sweepHide()}};
syncHide();

const tip=$('#tip');

/* ---- v13: blur untuk mode hide ---- */
const BLRE=/\u2063([^\u2063]*)\u2063/g;
const blurify=s=>String(s).replace(BLRE,'<span class=blr>$1</span>');
let blBusy=false;
function blurTree(root){if(!root||blBusy)return;const r0=root.nodeType===3?root.parentNode:root;if(!r0||!r0.isConnected)return;blBusy=true;try{const w=document.createTreeWalker(r0,4),L=[];let n;while(n=w.nextNode())if(n.nodeValue.indexOf('\u2063')>-1&&!(n.parentNode.closest&&n.parentNode.closest('script,style,textarea,input,[data-nobl]')))L.push(n);
 L.forEach(n=>{if(n.parentNode instanceof SVGElement){n.nodeValue=n.nodeValue.replace(/\u2063/g,'');n.parentNode.classList.add('blrs');return}const f=document.createDocumentFragment(),t=n.nodeValue;let i=0,m;BLRE.lastIndex=0;while(m=BLRE.exec(t)){if(m.index>i)f.appendChild(document.createTextNode(t.slice(i,m.index)));const s=document.createElement('span');s.className='blr';s.textContent=m[1];f.appendChild(s);i=m.index+m[0].length}if(i<t.length)f.appendChild(document.createTextNode(t.slice(i)));n.parentNode.replaceChild(f,n)})}finally{blBusy=false}}
new MutationObserver(ms=>{if(blBusy)return;const L=[];for(const m of ms){m.addedNodes.forEach(n=>L.push(n));if(m.type==='characterData')L.push(m.target)}setTimeout(()=>L.forEach(blurTree),0)}).observe(document.body,{childList:true,subtree:true,characterData:true});
function sweepHide(){document.body.classList.add('sweep');document.querySelectorAll('.blr').forEach(e=>e.style.animationDelay=Math.round(e.getBoundingClientRect().left/innerWidth*380)+'ms');setTimeout(()=>document.body.classList.remove('sweep'),1100)}
const CALM=()=>matchMedia('(prefers-reduced-motion:reduce)').matches;
const tg=e=>e.pointerType==='touch'?(document.elementFromPoint(e.clientX,e.clientY)||e.target):e.target;
const showTip=e=>{
 document.querySelectorAll('.xl,.xd').forEach(n=>n.style.opacity=0);
 const T0=tg(e),t=T0.closest&&T0.closest('[data-tip]');
 if(!t){tip.style.opacity=0;return}
 tip.innerHTML=blurify(t.dataset.tip);tip.style.opacity=1;let x=e.clientX,y=e.clientY-(e.pointerType==='touch'?28:6);
 if(t.dataset.cx){const s=t.ownerSVGElement,r=s.getBoundingClientRect(),k=r.width/s.viewBox.baseVal.width,cx=+t.dataset.cx,cy=+t.dataset.cy,l=s.querySelector('.xl'),d=s.querySelector('.xd');
  l.setAttribute('x1',cx);l.setAttribute('x2',cx);d.setAttribute('cx',cx);d.setAttribute('cy',cy);l.style.opacity=d.style.opacity=1;x=r.left+cx*k;y=r.top+cy*k-12}
 x=Math.max(80,Math.min(innerWidth-80,x));tip.style.left=x+'px';tip.style.top=y+'px'};
let tipT=0;document.addEventListener('pointermove',showTip);document.addEventListener('pointerdown',e=>{clearTimeout(tipT);showTip(e)});
const tipOff=e=>{if(e.pointerType==='mouse')return;clearTimeout(tipT);tipT=setTimeout(()=>{tip.style.opacity=0;document.querySelectorAll('.xl,.xd').forEach(n=>n.style.opacity=0)},1600)};
document.addEventListener('pointerup',tipOff);document.addEventListener('pointercancel',tipOff);document.addEventListener('pointerleave',e=>{if(e.pointerType==='mouse')tip.style.opacity=0});
document.addEventListener('pointermove',e=>{if(e.pointerType!=='touch')return;const n=tg(e).closest&&tg(e).closest('[data-nw-index]');if(n)selectNW(+n.dataset.nwIndex)});
document.addEventListener('pointermove',e=>{const c=e.target.closest&&e.target.closest('.g');if(c){const r=c.getBoundingClientRect();c.style.setProperty('--mx',e.clientX-r.left+'px');c.style.setProperty('--my',e.clientY-r.top+'px')}});
document.addEventListener('pointerover',e=>{const n=e.target.closest&&e.target.closest('[data-nw-index]');if(n)selectNW(+n.dataset.nwIndex)});
document.addEventListener('click',e=>{const n=e.target.closest&&e.target.closest('[data-nw-index]');if(n)selectNW(+n.dataset.nwIndex)});
document.addEventListener('focusin',e=>{const n=e.target.closest&&e.target.closest('[data-nw-index]');if(n)selectNW(+n.dataset.nwIndex)});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'&&e.key!==' ')return;const n=e.target.closest&&e.target.closest('[data-nw-index]');if(n){e.preventDefault();selectNW(+n.dataset.nwIndex)}});
document.addEventListener('click',e=>{const r=e.target.closest&&e.target.closest('[data-rate-index]');if(r)selectRate(+r.dataset.rateIndex)});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'&&e.key!==' ')return;const r=e.target.closest&&e.target.closest('[data-rate-index]');if(r){e.preventDefault();selectRate(+r.dataset.rateIndex)}});
if(!/^(localhost|127\.)/.test(location.hostname))$('#lo').style.display='';

/* ---- v13: odometer, konfeti, Ctrl+K, shortcut H ---- */
function odo(el,str){if(!el)return;if(CALM()||HIDE){el.textContent=str;return}el.textContent='';el.setAttribute('aria-label',str);let i=0;
 [...str].forEach(ch=>{if(/\d/.test(ch)){const w=document.createElement('span');w.className='od';w.setAttribute('aria-hidden','true');const c=document.createElement('span');c.className='oc';c.innerHTML=[0,1,2,3,4,5,6,7,8,9].map(d=>`<i>${d}</i>`).join('');w.appendChild(c);el.appendChild(w);c.getBoundingClientRect();c.style.transition=`transform ${.8+i*.06}s cubic-bezier(.2,.8,.2,1)`;c.style.transform=`translateY(${-(+ch)*10}%)`;i++}else el.appendChild(document.createTextNode(ch))})}
function burst(x,y){if(CALM())return;const C=['#2F8CFF','#67D4FF','#7D7AFF','#A78BFA','#30D158'];for(let i=0;i<30;i++){const e=document.createElement('i');e.className='cf';e.style.left=x+'px';e.style.top=y+'px';e.style.background=C[i%C.length];document.body.appendChild(e);const a=Math.random()*Math.PI*2,v=90+Math.random()*150;e.animate([{transform:'translate(0,0) rotate(0)',opacity:1},{transform:`translate(${Math.cos(a)*v}px,${Math.sin(a)*v+70}px) rotate(${Math.random()*540}deg)`,opacity:0}],{duration:1100+Math.random()*500,easing:'cubic-bezier(.2,.7,.3,1)'}).onfinish=()=>e.remove()}}
function celebrate(){if(!D||!D.plan)return;D.plan.targets.forEach((t,i)=>{if(t.have<t.amount)return;const k='cf:'+t.name+':'+t.amount;let seen=false;try{seen=localStorage.getItem(k)}catch(e){}if(seen)return;try{localStorage.setItem(k,'1')}catch(e){}const c=document.querySelectorAll('.tg')[i];if(c){const r=c.getBoundingClientRect();burst(r.left+r.width/2,r.top+r.height/2)}})}
function openCmd(){const m=$('#cmdk');m.hidden=false;const q=$('#cmdq');q.value='';cmdRes();q.focus()}
function closeCmd(){$('#cmdk').hidden=true}
function cmdRes(){if(!D)return;const q=$('#cmdq').value.trim().toLocaleLowerCase(),rows=D.expenses.filter(x=>!q||`${x.name} ${x.note} ${x.category} ${x.account}`.toLocaleLowerCase().includes(q)).slice(0,30);
 $('#cmdr').innerHTML=rows.length?rows.map(x=>`<div class="rr"><span>${esc(x.date.slice(5))}</span><div><span class="${HIDE?'blr':''}">${esc(x.name)}</span><small>${esc(x.category)} · ${esc(x.account)}</small></div><b class="${x.type==='income'?'up':''}">${x.type==='income'?'+':''}${idr(x.amount)}</b></div>`).join(''):'<p class="empty">No transactions match these filters.</p>'}
function cmdGo(){const q=$('#cmdq').value.trim();closeCmd();if(TAB!=='tx'){TAB='tx';render()}LT='all';$('#ltype').value='all';$('#lfq').value=q;$('#lcat').value='';ledgerPage=0;$('#ldet').open=true;LOPEN=true;renderLedger();$('#ldet').scrollIntoView({behavior:CALM()?'auto':'smooth',block:'start'})}
$('#cmdq').addEventListener('input',cmdRes);
$('#cmdk').addEventListener('click',e=>{if(e.target.id==='cmdk')closeCmd()});
document.addEventListener('keydown',e=>{
 if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='k'){e.preventDefault();$('#cmdk').hidden?openCmd():closeCmd();return}
 if(e.key==='Escape'&&!$('#cmdk').hidden){closeCmd();return}
 if(e.key==='Enter'&&e.target.id==='cmdq'){e.preventDefault();cmdGo();return}
 const t=e.target,typing=t&&(/^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName)||t.isContentEditable);
 if(!typing&&!e.ctrlKey&&!e.metaKey&&!e.altKey&&e.key.toLowerCase()==='h'&&$('#cmdk').hidden&&!$('#pm')){e.preventDefault();$('#hd').click()}});
let PL=null,MODE='limits';
const num=v=>Math.max(0,Math.round(+String(v).replace(/[^0-9]/g,'')||0));
function readPlan(){const all=q=>[...document.querySelectorAll('#pm '+q)];
 if(MODE==='limits')all('[data-b]').forEach(i=>{PL.b[i.dataset.b]=num(i.value)});
 if(MODE==='pots'){PL.p=all('[data-pn]').map(i=>({name:i.value.trim(),accounts:[],amounts:{}}));
  all('[data-amt]').forEach(i=>{const n=num(i.value);if(n&&PL.p[i.dataset.i])PL.p[i.dataset.i].amounts[i.dataset.amt]=n});
  all('[data-rest]').forEach(s=>{if(s.value!==''&&PL.p[s.value])PL.p[s.value].accounts.push(s.dataset.rest)})}
 if(MODE==='savex')PL.x=all('[data-sx]').filter(i=>i.checked).map(i=>i.dataset.sx);
  if(MODE==='debts')PL.d=all('[data-d]').map(el=>Object.fromEntries(['type','name','amount','note'].map(f=>{const v=el.querySelector(`[data-f=${f}]`).value.trim();return[f,f==='amount'?num(v):v]})));
 if(MODE==='targets')PL.t=all('[data-t]').map(el=>({name:el.querySelector('[data-f=name]').value.trim(),amount:num(el.querySelector('[data-f=amount]').value),deadline:el.querySelector('[data-f=deadline]').value,accounts:[...el.querySelectorAll('[data-a]:checked')].map(c=>c.dataset.a)}))}
function limitsForm(){return `<p class="hint">Monthly limit in Rupiah. Leave empty for no limit.</p>${[...new Set([...Object.keys(PL.b),...D.expenseCategories])].map(n=>`<div class="pr"><span>${esc(n)}</span><input inputmode="numeric" data-b="${esc(n)}" value="${fmtN(PL.b[n])}"></div>`).join('')}`}
function potsForm(){return `<p class="hint">Type how much of each account belongs to each pot. "Rest goes to" takes whatever is left.</p><h3>Pot names</h3>${PL.p.map((p,i)=>`<div class="pr"><input data-pn placeholder="Pot name" value="${esc(p.name||'')}"><button class="ib" data-pdel="${i}">Remove</button></div>`).join('')}<p><button class="ib" id="ppadd">+ Add pot</button></p><h3>Split each account</h3>${D.accounts.map(a=>`<div class="pa"><b><span>${esc(a.name)}</span><span>${idr(a.value)}</span></b><div class="pf">${PL.p.map((p,i)=>`<label>${esc(p.name||'New pot')}<input inputmode="numeric" placeholder="0" data-amt="${esc(a.name)}" data-i="${i}" value="${fmtN((p.amounts||{})[a.name])}"></label>`).join('')}<label>Rest goes to<select data-rest="${esc(a.name)}"><option value="">Unassigned</option>${PL.p.map((p,i)=>`<option value="${i}" ${(p.accounts||[]).includes(a.name)?'selected':''}>${esc(p.name||'New pot')}</option>`).join('')}</select></label></div></div>`).join('')}`}
function savexForm(){const sel=new Set(PL.x),all=[...new Set([...D.cats.map(c=>c.name),...D.expenseCategories,...PL.x])];
 return `<p class="hint">Tick the categories that are obligations rather than spending choices, like family remittance. The Without button leaves them out of expenses when the savings rate is calculated.</p>${all.map(n=>`<label class="sxl"><input type="checkbox" data-sx="${esc(n)}"${sel.has(n)?' checked':''}>${esc(n)}</label>`).join('')}`}
function targetsForm(){const box=(t,v,l)=>`<label><input type="checkbox" data-a="${esc(v)}" ${(t.accounts||[]).includes(v)?'checked':''}>${esc(l)}</label>`;
 return `${PL.t.map((t,i)=>`<div data-t class="pa"><div class="pr"><input data-f="name" placeholder="Target name" value="${esc(t.name||'')}"><input data-f="amount" inputmode="numeric" placeholder="Amount" value="${fmtN(t.amount)}"></div><div class="pr"><input data-f="deadline" type="month" value="${esc(t.deadline||'')}"><button class="ib" data-del="${i}">Remove</button></div><p class="hint">Accounts counted</p>${box(t,'*','Total assets')}${D.accounts.map(a=>box(t,a.name,a.name)).join('')}</div>`).join('')}<p><button class="ib" id="padd">+ Add target</button></p>`}
function debtsForm(){return `<p class="hint">Isi siapa yang ngutang ke kamu (piutang) dan kamu ngutang ke siapa (utang). Hapus kalau sudah lunas.</p>${PL.d.map((x,i)=>`<div data-d class="pa"><div class="pr"><select data-f="type" aria-label="Jenis"><option value="piutang">Piutang (dia ngutang ke saya)</option><option value="utang"${x.type==='utang'?' selected':''}>Utang (saya ngutang)</option></select><input data-f="name" placeholder="Nama" value="${esc(x.name||'')}"></div><div class="pr"><input data-f="amount" inputmode="numeric" placeholder="Nominal" value="${fmtN(x.amount)}"><input data-f="note" placeholder="Keterangan" value="${esc(x.note||'')}"><button class="ib" data-ddel="${i}">Hapus</button></div></div>`).join('')}<p><button class="ib" id="dadd">+ Tambah</button></p>`}
function planModal(){let m=$('#pm');if(!m){m=document.createElement('div');m.id='pm';m.className='pm';document.body.appendChild(m)}
 const [title,form]={limits:['Monthly limits',limitsForm],pots:['Asset pots',potsForm],targets:['Targets',targetsForm],savex:['Exclude from savings rate',savexForm],debts:['Utang & piutang',debtsForm]}[MODE];
 m.style.cssText='position:fixed;inset:0;z-index:80;background:rgba(0,0,0,.55);overflow:auto;padding:max(16px,env(safe-area-inset-top)) 12px';
 m.innerHTML=`<div class="g" style="max-width:640px;margin:0 auto;background:var(--bg)"><div class="top"><h2>${title}</h2></div>${D.plan.storage?'':'<p class="errnote">Database is not connected yet, so changes cannot be saved.</p>'}${form()}<p id="perr" style="color:var(--neg);font-size:13px;margin-top:10px"></p><div class="act"><button class="ib" id="pcancel">Cancel</button><button class="ib" id="psave" ${D.plan.storage&&!D.demo?'':'disabled'} style="background:#0A84FF;color:#fff">Save</button></div></div>`}
async function savePlan(){readPlan();const b=$('#psave');b.disabled=true;try{const r=await fetch('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({monthly:D.plan.raw.monthly||0,budgets:PL.b,targets:PL.t.filter(t=>t.name&&t.amount>0),pots:PL.p.filter(p=>p.name),savex:PL.x,debts:MODE==='debts'?PL.d.filter(x=>x.name&&x.amount>0):(D.plan.raw.debts||[])})});const j=await r.json();if(!r.ok)throw new Error(j.error||r.status);$('#pm').remove();await load(false)}catch(e){$('#perr').textContent='Failed to save: '+e.message;b.disabled=false}}
document.addEventListener('click',e=>{const s=e.target.closest&&e.target.closest('#xb [data-cat]');if(s)setXF(XF===s.dataset.cat?null:s.dataset.cat)});
document.addEventListener('keydown',e=>{if(e.key!=='Enter'&&e.key!==' ')return;const s=e.target.closest&&e.target.closest('#xb [data-cat]');if(s){e.preventDefault();setXF(XF===s.dataset.cat?null:s.dataset.cat)}});
document.addEventListener('input',e=>{const t=e.target;if(t.dataset&&t.dataset.slide!==undefined){const v=+t.value,i=t.dataset.slide;$('#sv'+i).textContent=idr(v);$('#se'+i).textContent=etaOf(+t.dataset.left,v);return}if(t.id==='mb'||t.id==='buy'||(t.closest&&t.closest('#pm')&&t.getAttribute('inputmode')==='numeric')){const v=num(t.value);t.value=v?fmtN(v):''}if(t.id==='buy')tkPreview()});
document.addEventListener('click',e=>{const t=e.target.closest&&e.target.closest('button');if(!t)return;
 if(t.dataset.tab){const o=TAB;if(t.dataset.tab===o){scrollTo({top:0,behavior:CALM()?'auto':'smooth'});return}if(navigator.vibrate)try{navigator.vibrate(6)}catch(e){}TAB=t.dataset.tab;history.replaceState(null,'','#'+TAB);render();scrollTo(0,0);const el=$('.tabs');if(el&&o!==TAB){el.style.setProperty('--i',TABS.indexOf(o));el.offsetWidth;el.style.setProperty('--i',TABS.indexOf(TAB))}}else if(t.id==='mbs')saveMonthly();else if(t.id==='mbe'){const f=$('#mbf'),o=f.hidden;f.hidden=!o;t.setAttribute('aria-expanded',o);if(o)$('#mb').focus()}
 else if(t.dataset.srx!==undefined)setSrx(t.dataset.srx==='1');
 else if(t.hasAttribute('data-edit')){MODE=t.dataset.edit;const r=D.plan.raw;PL={d:JSON.parse(JSON.stringify(r.debts||[])),x:[...(D.savex||[])],b:{...r.budgets},t:JSON.parse(JSON.stringify(r.targets||[])),p:JSON.parse(JSON.stringify((r.pots&&r.pots.length)?r.pots:['Dana darurat','Liquid harian','Investasi'].map(n=>({name:n,accounts:[],amounts:{}}))))};planModal()}
 else if(t.dataset.yr!==undefined){YR=+t.dataset.yr;$('#ie').innerHTML=ieHtml()}else if(t.dataset.alv!==undefined){AV=+t.dataset.alv;try{localStorage.setItem('alv',AV)}catch(e){}$('#alloc').innerHTML=alHtml()}else if(t.dataset.al!==undefined){AL=+t.dataset.al;$('#alloc').innerHTML=alHtml()}else if(t.dataset.xf!==undefined){setXF(null)}else if(t.dataset.xb!==undefined){XB=+t.dataset.xb;$('#xb').innerHTML=xbHtml()}else if(t.id==='ppadd'){readPlan();PL.p.push({name:'',accounts:[],amounts:{}});planModal()}else if(t.dataset.pdel!==undefined){readPlan();PL.p.splice(+t.dataset.pdel,1);planModal()}else if(t.id==='padd'){readPlan();PL.t.push({name:'',amount:0,deadline:'',accounts:[]});planModal()}
 else if(t.id==='dadd'){readPlan();PL.d.push({type:'piutang',name:'',amount:0,note:''});planModal()}else if(t.dataset.ddel!==undefined){readPlan();PL.d.splice(+t.dataset.ddel,1);planModal()}
  else if(t.dataset.del!==undefined){readPlan();PL.t.splice(+t.dataset.del,1);planModal()}
 else if(t.id==='pcancel')$('#pm').remove();else if(t.id==='psave')savePlan()});
/* ---- language: zh (full Mandarin) | en (full English) | id (English menus, Indonesian names) ---- */
const NM=[['股票','Stocks','Saham'],['外出就餐','Dining out','Makan di luar'],['非必需食品','Non-essential food','Makanan non-pokok'],['饮用水','Drinking water','Air minum'],['请客','Treats','Traktir'],['护肤与个护','Skincare & personal care','Perawatan diri'],['洗衣','Laundry','Laundry'],['日用品','Daily essentials','Kebutuhan harian'],['话费','Phone credit','Pulsa'],['学费','Tuition','Uang kuliah'],['学习用品','Study supplies','Perlengkapan kuliah'],['家用汇款','Family remittance','Kiriman keluarga'],['游戏比赛','Game tournaments','Turnamen game'],['服装鞋履','Clothing & shoes','Baju & sepatu'],['数码电器','Gadgets & electronics','Gadget & elektronik'],['医疗健康','Health','Kesehatan'],['银行手续费','Bank fees','Biaya admin bank'],['休假·请朋友','Time off · Treat friends','Cuti · Traktir teman'],['休假·请家人','Time off · Treat family','Cuti · Traktir keluarga'],['休假·伴手礼','Time off · Souvenirs','Cuti · Oleh-oleh'],['休假·机场餐饮','Time off · Airport meals','Cuti · Makan di bandara'],['休假·餐饮','Time off · Meals','Cuti · Makan'],['休假·购物','Time off · Shopping','Cuti · Belanja'],['休假·交通','Time off · Transport','Cuti · Transportasi'],['休假·其他','Time off · Other','Cuti · Lainnya'],['休假','Time off','Cuti'],['快递与邮寄','Shipping & mail','Ongkir & kirim paket'],['数字订阅','Digital subscriptions','Langganan digital'],['超市买菜','Groceries','Belanja bahan makanan'],['人情往来','Social obligations','Hubungan sosial'],['游戏与应用','Games & apps','Game & aplikasi'],['电影与活动','Movies & events','Film & acara'],['通讯数码','Communication & digital','Komunikasi & digital'],['宽带网络','Internet','Internet'],['保险与BPJS','Insurance & BPJS','Asuransi & BPJS'],['分期与利息','Installments & interest','Cicilan & bunga'],['税费','Taxes','Pajak'],['罚款','Fines','Denda'],['金融费用','Financial fees','Biaya keuangan'],['咖啡与零食','Coffee & snacks','Kopi & camilan'],['餐饮','Food & drinks','Makanan & minuman'],['居住','Housing','Tempat tinggal'],['房屋维修','Home repairs','Perbaikan rumah'],['房租','Rent','Sewa'],['房贷(KPR)','Mortgage (KPR)','KPR'],['水电燃气','Utilities','Listrik, air & gas'],['物业与服务','Property services','Layanan hunian'],['出售物品','Sales','Penjualan barang'],['利息与股息','Interest & dividends','Bunga & dividen'],['工资','Salary','Gaji'],['收入','Income','Pemasukan'],['红包与礼物','Gifts received','Hadiah & angpao'],['退款与返现','Refunds & cashback','Refund & cashback'],['加班费与津贴','Overtime & allowances','Lembur & tunjangan'],['奖金与THR','Bonus & THR','Bonus & THR'],['投资收益','Investment gains','Hasil investasi'],['股票股息','Stock dividends','Dividen saham'],['投资亏损','Investment losses','Rugi investasi'],['投资','Investments','Investasi'],['兴趣爱好','Hobbies','Hobi'],['宗教与公益','Religion & charity','Ibadah & amal'],['教育与课程','Education','Pendidikan'],['烟酒','Tobacco & alcohol','Rokok & alkohol'],['理发与美容','Haircut & beauty','Cukur & salon'],['生活娱乐','Entertainment','Hiburan'],['运动健身','Sports & fitness','Olahraga'],['家居用品','Home goods','Perabot rumah'],['礼物','Gifts','Hadiah'],['购物','Shopping','Belanja'],['交通','Transport','Transportasi'],['公共交通','Public transport','Transportasi umum'],['公务出差','Business trips','Dinas'],['网约车与摩的','Ride-hailing & ojek','Ojol'],['长途出行','Long trips','Perjalanan jauh'],['保养维修','Vehicle maintenance','Servis kendaraan'],['停车与过路费','Parking & tolls','Parkir & tol'],['油费','Fuel','Bensin'],['车贷分期','Vehicle loan','Cicilan kendaraan'],['车辆保险','Vehicle insurance','Asuransi kendaraan'],['车辆','Vehicle','Kendaraan'],['翻译兼职','Translation side job','Kerja sampingan penerjemah'],['其他','Other','Lainnya'],['资产增值','Asset value gain','Kenaikan nilai aset'],['资产减值','Asset value loss','Penurunan nilai aset'],['BCA 账户','BCA account','Rekening BCA'],['BRI 账户','BRI account','Rekening BRI'],['IWIP 卡','IWIP card','Kartu IWIP'],['另一个 BRI','Other BRI','BRI lainnya'],['应付','Payables','Utang'],['应收','Receivables','Piutang'],['应急基金','Emergency fund','Dana darurat'],['比特币','Bitcoin','Bitcoin'],['现金','Cash','Uang tunai'],['无明细月度差额','Unitemized monthly difference','Selisih bulan tanpa rincian'],['日常流动资金','Daily liquid cash','Liquid harian'],['未分配','Unassigned','Belum dikelompokkan']];
const SRCX=new Set(['Stocks','Dana darurat','Liquid harian','Investasi','Lainnya','Kenaikan nilai aset','Penurunan nilai aset','Selisih bulan tanpa rincian','Unassigned']),SRC={};
NM.forEach((t,i)=>{SRC[t[0]]=i;[t[1],t[2]].forEach(x=>{if(SRCX.has(x))SRC[x]=i})});
const NRE=new RegExp(Object.keys(SRC).sort((a,b)=>b.length-a.length).map(k=>k.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')).join('|'),'g'),LI={zh:0,en:1,id:2};
const MN='Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec'.split(' '),MF='January February March April May June July August September October November December'.split(' '),mi=a=>MN.indexOf(a.slice(0,3))+1,MR=MN.join('|'),MFR=MF.join('|');
const ZE={'Some transactions use the rate of the nearest available day.':'部分交易使用了最近一天的汇率。','Converted to IDR':'已换算为印尼盾','· rates':'· 汇率','Some historical rates are still loading, refresh in a moment.':'部分历史汇率仍在加载，请稍后刷新。','No rate for':'缺少汇率：',': excluded.':'（已排除）','Kalau gua beli ini…':'如果我买这个…','On track':'正常','Too fast':'偏快','Critical':'告急','over budget':'已超支','left to spend':'本月可花','Edit budget':'编辑预算','Monthly budget':'每月预算','This puts you over the monthly budget.':'这笔会让本月超出预算。','Daily spending':'每日支出','Set one total for the month to see the tank. Spent so far:':'设定月度总额即可看到水箱。','Budget tank':'预算水箱','No data yet':'暂无数据','Nothing is over limit or running fast.':'没有超限或偏快的分类。','in pot':'池内金额','Cash':'现金','By category':'按分类','Income and expenses · 12 months':'收支 · 12个月','Excluded from savings rate':'从储蓄率中排除','Exclude from savings rate':'从储蓄率中排除','Savings rate basis':'储蓄率口径','Tap Edit to leave a category, like family remittance, out of the savings rate.':'点击编辑，可将某个分类（如家用汇款）排除在储蓄率之外。','Tick the categories that are obligations rather than spending choices, like family remittance. The Without button leaves them out of expenses when the savings rate is calculated.':'勾选属于义务性支出而非消费选择的分类，如家用汇款。点击“不含”按钮后，计算储蓄率时将不计入这些支出。','Finance':'财务','Hide':'隐藏','Show':'显示','Logout':'退出登录','Refresh':'刷新','Left to spend':'本月可花','Overview':'总览','Over budget by':'已超支','You can still spend':'你还可以花','Monthly budget':'每月预算','One total in Rupiah, no categories needed.':'设定一个印尼盾总额，无需分类。','Save budget':'保存预算','Total assets':'总资产','3 mo':'3个月','6 mo':'6个月','12 mo':'12个月','All':'全部','vs. previous month-end':'较上月末','Income':'收入','Expenses':'支出','Net savings':'净储蓄','Asset allocation':'资产配置','Edit pots':'编辑资金池','All assets':'全部资产','total':'总计','this month':'本月','Investments':'投资','Cash & bank':'现金与银行','Crypto':'加密货币','Expense breakdown · this month':'支出构成 · 本月','All spending':'全部支出','Income and expenses · 12 months':'收支 · 12个月','Largest expenses · this month':'本月最大支出','Spending this month':'本月支出','By account':'按账户','Needs and wants':'必需与想要','Needs':'必需','Wants':'想要','Unlabeled':'未标注','Top merchants':'主要商家','Budget control, this month':'预算控制 · 本月','Edit limits':'编辑限额','Edit targets':'编辑目标','Edit':'编辑','Spending leaks':'支出漏洞','View ›':'查看 ›','Targets':'目标','Saved':'已存','Target':'目标额','Remaining':'还差','Reached':'已达成','Needed per month':'每月需存','Status':'状态','Transfers & adjustments':'转账与调整','All types':'全部类型','All categories':'全部分类','All accounts':'全部账户','All transactions':'全部交易','Previous':'上一页','Next':'下一页','Download CSV':'下载 CSV','Date':'日期','Transaction':'交易','Category':'分类','Account':'账户','Amount':'金额','Last month':'上月','No limit':'未设限','No income':'无收入','No income recorded':'暂无收入记录','No month data':'暂无月度数据','No prior month':'暂无上月数据','None this month':'本月暂无','Nothing left for this month.':'本月已无余额。','No data available.':'暂无数据。','No expenses this month.':'本月暂无支出。','No transactions this month.':'本月暂无交易。','No transactions match these filters.':'没有符合筛选条件的交易。','Deficit':'赤字','Deficit this month':'本月赤字','Below the 80% target':'低于80%目标','Approaching the 80% target':'接近80%目标','Asset pots':'资金池','Monthly limits':'月度限额','Pot names':'资金池名称','Remove':'删除','+ Add pot':'+ 添加资金池','+ Add target':'+ 添加目标','Split each account':'拆分每个账户','Rest goes to':'余额归入','Accounts counted':'计入的账户','New pot':'新资金池','No balance in this pot.':'此资金池暂无余额。','Cancel':'取消','Save':'保存','Unable to load data':'无法加载数据','Loading Wallet data…':'正在加载 Wallet 数据…','Enter an amount above 0.':'请输入大于 0 的金额。','Demo mode, all numbers are made up. Tap Logout to exit.':'演示模式，所有数字均为虚构。点击“退出登录”即可退出。','Database is not connected yet, so changes cannot be saved.':'数据库尚未连接，无法保存更改。','Monthly limit in Rupiah. Leave empty for no limit.':'以印尼盾设定每月限额，留空表示不设限。','Tap Edit limits to set monthly limits.':'点击“编辑限额”设置每月限额。','Tap Edit pots to split your balances into pots.':'点击“编辑资金池”来划分你的余额。','Tap Edit targets to add one.':'点击“编辑目标”添加目标。','Search merchant or note…':'搜索商家或备注…','Hide amounts':'隐藏金额','Show amounts':'显示金额','Refresh data from Wallet':'从 Wallet 刷新数据','Search transactions':'搜索交易','Transaction type':'交易类型','From date':'起始日期','To date':'截止日期','Pot name':'资金池名称','Target name':'目标名称','Check the ':'请检查 ','Language':'语言','Monthly asset value, linear scale starting at zero':'每月资产价值，线性刻度从零开始','Type how much of each account belongs to each pot. "Rest goes to" takes whatever is left.':'输入每个账户分配给各资金池的金额。“余额归入”会接收剩余部分。'},
ZP=[[/^If I buy this: (.+) left, (.+) per day\.$/,(m,a,b)=>`买了之后：剩 ${a}，每天可花 ${b}。`],[/^Heaviest day: (\d+) (\w+) · (.+)$/,(m,d,mo,v)=>`花得最多的一天：${d}日 · ${v}`],[/^(.+) of total assets$/,(m,a)=>`占总资产 ${a}`],[/^Income and expenses · (\d{4})$/,(m,y)=>`收支 · ${y}年`],[/^Without (\d+) categories$/,(m,n)=>`不含 ${n} 个分类`],[/^Excluded: (.+)$/,(m,a)=>'已排除：'+a],[/^\+(\d+) pts vs\. all spending$/,(m,n)=>`比全部支出口径高 ${n} 个百分点`],[/^(Investments|Cash & bank|Crypto) (.+)$/,(m,a,b)=>({'Investments':'投资','Cash & bank':'现金与银行','Crypto':'加密货币'})[a]+' '+b],[new RegExp('^('+MR+')( \\d{2})?: (.+); select for monthly change$'),(m,a,y,v)=>`${y?'20'+y.trim()+'年':''}${mi(a)}月：${v}；点击查看月度变化`],[/^Savings rate (\d+) percent, (\d+) percent target$/,(m,a,b)=>`储蓄率 ${a}%，目标 ${b}%`],[/^Updated (.+)$/,(m,a)=>'更新于 '+a],[new RegExp('^('+MR+') (\\d{2})$'),(m,a,y)=>`20${y}年${mi(a)}月`],[new RegExp('^(\\d{1,2}) ('+MR+')$'),(m,d,a)=>`${mi(a)}月${d}日`],[new RegExp('^('+MFR+') (\\d{4})$'),(m,a,y)=>`${y}年${mi(a)}月`],[new RegExp('^('+MR+') · estimated closing value$'),(m,a)=>`${mi(a)}月 · 预计期末价值`],[new RegExp('^Change vs\\. ('+MR+')$'),(m,a)=>`较${mi(a)}月变化`],[new RegExp('^Savings rate · ('+MR+') (\\d{4}) · (\\d+)% target$'),(m,a,y,t)=>`储蓄率 · ${y}年${mi(a)}月 · 目标${t}%`],[new RegExp('^('+MR+')$'),(m,a)=>mi(a)+'月'],[/^(\d+)% TARGET$/,(m,n)=>`目标 ${n}%`],[/^(\d+)% target reached$/,(m,n)=>`已达成${n}%目标`],[/^Spent (.+) of (.+) \((.+)\)$/,(m,a,b,c)=>`已花 ${a}，预算 ${b}（${c}）`],[/^About (.+) per day for (\d+) days?, today included\.$/,(m,a,n)=>`约每天 ${a}，共 ${n} 天（含今天）。`],[/^Without (.+)$/,(m,a)=>'不含'+a],[/^Too fast (.+)$/,(m,a)=>'偏快 '+a],[/^On track (.+)$/,(m,a)=>'正常 '+a],[/^Over limit (.+)$/,(m,a)=>'已超限 '+a],[/^(\d+) found, (.+)$/,(m,n,a)=>`发现 ${n} 项，${a}`],[/^(\d+) small purchases \(50k or less\) this month$/,(m,n)=>`本月 ${n} 笔小额消费（5万以下）`],[/^by (\S+)$/,(m,a)=>'截至 '+a],[/^(\d+) records$/,(m,n)=>n+' 笔记录'],[/^(\d+) transactions · (.+) · total (.+)$/,(m,n,a,b)=>`${n} 笔交易 · ${a} · 合计 ${b}`],[/^Failed to save: (.+)$/,(m,a)=>'保存失败：'+a],[/^Refresh failed: (.+)$/,(m,a)=>'刷新失败：'+a],[/^savings rate (.+)$/,(m,a)=>'储蓄率 '+a],[/^(\d+) more categories$/,(m,n)=>`另外 ${n} 个分类`]];
let LANG='id';try{const l=localStorage.getItem('lang');if(['zh','en','id'].includes(l))LANG=l}catch(e){}
function trStr(s){const lead=(s.match(/^\s*/)||[''])[0],trail=(s.match(/\s*$/)||[''])[0],c=s.trim();if(!c)return s;let o=c;
 if(LANG==='zh'){if(ZE[c]!==undefined)o=ZE[c];else{for(const [re,f] of ZP){const m=c.match(re);if(m){o=f(...m);break}}}o=o.replace(/(\d)\s?jt\b/g,'$1 条').replace(/(\d)\s?rb\b/g,'$1 千')}
 return lead+o.replace(NRE,m=>NM[SRC[m]][LI[LANG]])+trail}
const TXO=new WeakMap(),ATO=new Map(),AT=['placeholder','aria-label','title'];
function trText(n){if(n.parentNode&&n.parentNode.closest&&n.parentNode.closest('[data-notr],script,style'))return;const r=TXO.get(n),orig=r&&n.nodeValue===r.out?r.orig:n.nodeValue,out=trStr(orig);if(out!==n.nodeValue)n.nodeValue=out;TXO.set(n,{orig,out})}
function trAttrs(e){if(e.closest&&e.closest('[data-notr]'))return;for(const a of AT){const v=e.getAttribute&&e.getAttribute(a);if(v==null)continue;const k=ATO.get(e)||{},r=k[a],orig=r&&v===r.out?r.orig:v,out=trStr(orig);if(out!==v)e.setAttribute(a,out);k[a]={orig,out};ATO.set(e,k)}}
function trTree(root){if(root.nodeType===3)return trText(root);if(root.nodeType!==1)return;if(root.hasAttribute&&root.hasAttribute('data-notr'))return;trAttrs(root);const w=document.createTreeWalker(root,5);let n;while(n=w.nextNode()){n.nodeType===3?trText(n):trAttrs(n)}}
let trBusy=false;new MutationObserver(ms=>{if(trBusy)return;trBusy=true;try{for(const m of ms){if(m.type==='characterData')trText(m.target);else if(m.type==='attributes')trAttrs(m.target);else m.addedNodes.forEach(trTree)}}finally{trBusy=false}}).observe(document.body,{childList:true,subtree:true,characterData:true,attributes:true,attributeFilter:AT});
function setLang(l){LANG=l;try{localStorage.setItem('lang',l)}catch(e){}document.documentElement.lang=l==='zh'?'zh-CN':'en';trBusy=true;try{trTree(document.body)}finally{trBusy=false}syncLang();if(D)render()}
function syncLang(){const b=$('#lg');if(b)b.querySelector('span').textContent={zh:'中文',en:'EN',id:'EN · ID'}[LANG];document.querySelectorAll('#lgm button').forEach(x=>{const on=x.dataset.lang===LANG;x.setAttribute('aria-checked',on);x.classList.toggle('on',on)})}
function lgMenu(open){const m=$('#lgm'),b=$('#lg');m.hidden=!open;b.setAttribute('aria-expanded',open)}
$('#lg').onclick=e=>{e.stopPropagation();lgMenu($('#lgm').hidden)};
document.querySelectorAll('#lgm button').forEach(x=>x.onclick=()=>{lgMenu(false);setLang(x.dataset.lang)});
document.addEventListener('click',e=>{if(!e.target.closest('#lgm,#lg'))lgMenu(false)});document.addEventListener('keydown',e=>{if(e.key==='Escape')lgMenu(false)});
document.documentElement.lang=LANG==='zh'?'zh-CN':'en';syncLang();trTree(document.body);
/* ---- v14: HP (lebar grafik, angka besar muat, tombol cari) ---- */
const CW=()=>{const m=document.querySelector('main');if(!m||innerWidth>920)return 0;const cs=getComputedStyle(m),cp=innerWidth<=520?16:24;return Math.max(250,Math.floor(m.clientWidth-parseFloat(cs.paddingLeft)-parseFloat(cs.paddingRight)-2*cp-2))};
function fitBig(){document.querySelectorAll('.big').forEach(e=>{e.style.fontSize='';const w=e.clientWidth,sw=e.scrollWidth;if(w>0&&sw>w+1){const fs=parseFloat(getComputedStyle(e).fontSize);e.style.fontSize=Math.max(22,Math.floor(fs*w/sw*.97))+'px'}})}
{const r0=render;render=function(){r0();fitBig()}}
let RW=innerWidth,RT=0;addEventListener('resize',()=>{clearTimeout(RT);RT=setTimeout(()=>{if(!D||Math.abs(innerWidth-RW)<24)return;RW=innerWidth;const a=$('#nw');if(a)a.innerHTML=area(N);const ie=$('#ie');if(ie)ie.innerHTML=ieHtml();fitBig()},150)});
$('#sq').onclick=()=>{$('#cmdk').hidden?openCmd():closeCmd()};
load(false);

/* ---- ikon pengeluaran + detail saat diklik ---- */
const ICONS=[
['👟',/鞋|\b(sepatu|sandal|sneakers?|shoes?)\b/],['👕',/衣|裤|\b(baju|kaos|celana|jaket|kemeja|clothes|shirt)\b/],
['🧴',/护肤|个护|洗面|防晒|洗发|\b(skincare|sunscreen|sabun|shampoo|facial|serum|parfum)\b/],['💇',/理发|\b(potong rambut|barber|haircut)\b/],
['☕',/咖啡|奶茶|\b(kopi|coffee|boba|teh|janji jiwa|starbucks)\b/],['🥤',/水|饮料|\b(aqua|milku|minum(an)?|air mineral|drink)\b/],
['🍗',/鸡|\b(ayam|chicken|kfc)\b/],['🍜',/面条|米粉|\b(mie|bakso|ramen|soto)\b/],['🍿',/零食|非必需食品|\b(snack|jajan|cemilan|roti|es krim)\b/],
['🎁',/请客|礼物|红包|\b(traktir|kado|hadiah|gift)\b/],['🍽️',/外出就餐|餐|饭|食|\b(makan|nasi|resto|warung|food|lunch|dinner)\b/],
['⛽',/加油|汽油|\b(bensin|pertalite|pertamax|fuel)\b/],['🛵',/打车|交通|\b(ojek|gojek|grab|maxim|parkir|transport)\b/],['✈️',/机票|旅行|\b(tiket|pesawat|hotel|travel)\b/],
['📱',/话费|流量|手机|\b(pulsa|kuota|internet|wifi|hp|phone)\b/],['💻',/数码|电脑|\b(laptop|mouse|keyboard|charger|headset|earphone)\b/],
['🎮',/游戏|比赛|\b(game|steam|top ?up|diamond)\b/],['🎬',/电影|娱乐|订阅|\b(bioskop|netflix|spotify|youtube)\b/],
['💊',/药|医|健康|\b(obat|apotek|dokter|klinik|vitamin)\b/],['📚',/书|学|课|考试|\b(buku|kuliah|kursus|ukt|hsk|tocfl)\b/],
['🧻',/日用|\b(tisu|deterjen|alfamart|indomaret)\b/],['🏠',/家用|房|住|水电|\b(kos|sewa|listrik|rumah)\b/],
['💸',/汇款|转账|手续费|\b(transfer|admin|fee)\b/],['💰',/工资|收入|\b(gaji|salary)\b/]];
function ico(x){if(x.type==='refund')return'↩️';if(x.type==='loan')return'🤝';for(const t of [x.name+' '+(x.note||''),x.category||'']){const l=t.toLowerCase(),h=ICONS.find(r=>r[1].test(l));if(h)return h[0]}return x.type==='income'?'💰':x.type==='transfer'?'🔁':'🛒'}
let DTL_BACK=null;
const L2=(en,zh)=>LANG==='zh'?zh:en;
function dtlClose(){const m=$('#dtl');if(!m)return;m.remove();if(DTL_BACK&&DTL_BACK.isConnected)DTL_BACK.focus()}
function dtlOpen(title,total,stats,rows,showDate){
  dtlClose();DTL_BACK=document.activeElement;tip.style.opacity=0;
  const m=document.createElement('div');m.id='dtl';m.dataset.notr='';
  const list=[...rows].sort((a,b)=>showDate?b.date.localeCompare(a.date):b.amount-a.amount);
  m.innerHTML=`<div class="dbox" role="dialog" aria-modal="true" aria-label="${esc(title)}"><button class="dx" aria-label="${L2('Close','关闭')}">✕</button><h3>${esc(title)}</h3><strong>${idr(total)}</strong><p>${stats}</p>${list.length?`<ul>${list.map(x=>`<li><i>${ico(x)}</i><div><b>${esc(x.name)}</b><small>${esc([showDate?x.date.slice(8)+'/'+x.date.slice(5,7):x.category,x.account,x.note!==x.name?x.note:''].filter(Boolean).join(' · '))}</small></div><span>${idr(x.amount)}${x.ccy?`<small>${esc(fxo(x))}</small>`:''}</span></li>`).join('')}</ul>`:`<p>${L2('No spending here.','这里没有支出。')}</p>`}</div>`;
  document.body.appendChild(m);m.querySelector('.dx').focus();
}
const monthKey=()=>D.updated.slice(6,10)+'-'+D.updated.slice(3,5);
const sum=r=>r.reduce((s,x)=>s+x.amount,0);
function dayDetail(n){
  const key=monthKey()+'-'+String(n).padStart(2,'0'),r=D.expenses.filter(x=>(x.type==='expense'||x.type==='refund')&&x.date===key),t=sum(r);
  const avg=D.exp/Math.max(D.today,1),big=[...r].sort((a,b)=>b.amount-a.amount)[0];
  let st=`${r.length} ${L2(r.length===1?'transaction':'transactions','笔交易')}`;
  if(t&&avg)st+=` · ${t/avg<.1?'<0.1':(t/avg).toFixed(1)}× ${L2('your daily average','日均支出')}`;
  if(big&&big.amount>0&&t>0&&r.length>1)st+=`<br>${L2('Largest','最大一笔')}: ${esc(big.name)} (${pc(big.amount/t)})`;
  dtlOpen(n+' '+D.month,t,st,r,false);
}
function budDetail(name){
  const b=D.plan.budgets.find(z=>z.name===name);if(!b)return;
  const r=D.expenses.filter(x=>(x.type==='expense'||x.type==='refund')&&x.date.startsWith(monthKey())&&(x.category===name||x.category.startsWith(name+'·')));
  let st=`${r.length} ${L2(r.length===1?'transaction':'transactions','笔交易')}`;
  if(b.limit)st+=` · ${L2('limit','限额')} ${idr(b.limit)} · ${b.spent>b.limit?L2('over by','超出'):L2('left','剩余')} ${idr(Math.abs(b.limit-b.spent))}`;
  dtlOpen(name,b.spent,st,r,true);
}
document.addEventListener('click',e=>{
  const t=e.target;if(!t.closest)return;
  if(t.id==='dtl'||t.closest('.dx'))return dtlClose();
  const bars=t.closest('.dbars');
  if(bars){const c=[...bars.children].find(i=>{const r=i.getBoundingClientRect();return e.clientX>=r.left-2&&e.clientX<=r.right+2});if(c&&c.dataset.day)dayDetail(+c.dataset.day);return}
  const b=t.closest('[data-bud]');if(b)budDetail(b.dataset.bud);
});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape')dtlClose();
  const b=e.target.closest&&e.target.closest('[data-bud]');if(b&&(e.key==='Enter'||e.key===' ')){e.preventDefault();budDetail(b.dataset.bud)}
});
</script></body></html>
'''

if __name__ == "__main__":
    main()
