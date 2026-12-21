# Data dummy untuk mode demo. Tidak menyentuh token Wallet maupun database.
import random
from calendar import monthrange
from datetime import datetime, timedelta, timezone

from _dash import rec

# (nama akun, saldo sekarang, tipe)  total sekitar Rp1,28 miliar
ACCOUNTS = [("BCA", 86.4e6, "General"), ("SeaBank", 142.7e6, "General"), ("BRI", 23.9e6, "General"),
            ("Bank Jago", 31.2e6, "General"), ("iwip", 4.8e6, "General"), ("Deposito", 350e6, "Investment"),
            ("Reksadana", 238.5e6, "Investment"), ("Saham", 196.3e6, "Investment"), ("Emas", 128e6, "Investment"),
            ("比特币", 81.6e6, "Investment")]
# (kategori, cardinality, kali per bulan, rata-rata, nama transaksi)
SPEND = [("外出就餐", "want", 9, 165e3, ["Resto GNC 8", "Warung Seafood", "KFC"]),
         ("非必需食品", "want", 12, 48e3, ["Indomaret", "Alfamart", "Kopi Kenangan"]),
         ("饮用水", "need", 4, 25e3, ["Galon"]), ("请客", "want", 2, 450e3, ["Traktir tim"]),
         ("护肤与个护", "need", 2, 180e3, ["Guardian"]), ("洗衣", "need", 4, 45e3, ["Laundry"]),
         ("日用品", "need", 3, 140e3, ["Alfamidi"]), ("话费", "need", 1, 250e3, ["Telkomsel"]),
         ("游戏比赛", "want", 3, 120e3, ["Steam"]), ("服装鞋履", "want", 1, 650e3, ["Uniqlo"]),
         ("数码电器", "want", 1, 900e3, ["Tokopedia"])]
PLAN = {
    "monthly": 18_000_000,
    "budgets": {"外出就餐": 2_000_000, "非必需食品": 800_000, "请客": 1_500_000, "家用汇款": 7_000_000, "游戏比赛": 500_000},
    "pots": [{"name": "Dana darurat", "accounts": ["SeaBank", "Deposito"], "amounts": {}},
             {"name": "Liquid harian", "accounts": ["BCA", "BRI", "Bank Jago", "iwip"], "amounts": {}},
             {"name": "Investasi", "accounts": ["Reksadana", "Saham", "Emas", "比特币"], "amounts": {}}],
    "targets": [{"name": "Dana darurat", "amount": 600_000_000, "accounts": ["SeaBank", "Deposito"], "deadline": "2027-12"},
                {"name": "DP rumah", "amount": 400_000_000, "accounts": ["Reksadana"], "deadline": "2028-06"}],
}


def data(tz):
    rnd = random.Random(2026)
    now = datetime.now(timezone.utc) + timedelta(hours=tz)
    cats = [{"id": n, "name": n, "cardinality": c} for n, c, *_ in SPEND]
    cats += [{"id": "家用汇款", "name": "家用汇款", "cardinality": "must"}, {"id": "工资", "name": "工资"},
             {"id": "翻译兼职", "name": "翻译兼职"}]
    accs = [{"id": n, "name": n, "accountType": t, "currencyCode": "IDR", "isInvestmentAccount": t == "Investment",
             "balance": {"currentBalance": v}} for n, v, t in ACCOUNTS]
    recs = []
    for back in range(12, -1, -1):
        y, m = divmod(now.year * 12 + now.month - 1 - back, 12)
        m += 1
        days = monthrange(y, m)[1]

        def add(acc, amt, day, cat, name):
            if back or day <= now.day:
                recs.append(rec(acc, round(amt, -3), y, m, day, cat, name, []))

        add("BCA", 32e6 * rnd.uniform(.98, 1.04), 1, "工资", "Gaji iwip")
        add("SeaBank", rnd.uniform(3e6, 9e6), 10, "翻译兼职", "Proyek terjemahan")
        add("BCA", -6e6, 2, "家用汇款", "Kirim ke rumah")
        for cat, _, n, avg, names in SPEND:
            for _i in range(n):
                add(rnd.choice(["BCA", "Bank Jago", "iwip"]), -avg * rnd.uniform(.6, 1.4),
                    rnd.randint(1, days), cat, rnd.choice(names))
    # contoh utang & piutang
    for amt, day, name in [(-1_500_000, 3, "Andi"), (500_000, 12, "Andi"), (-750_000, 8, "Rina"), (2_000_000, 5, "Budi")]:
        recs.append(rec("BCA", amt, now.year, now.month, min(day, now.day), "请客", name, ["pinjaman"]))
    return accs, cats, recs
