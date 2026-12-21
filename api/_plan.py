# Isi limit bulanan dan target di sini (Rupiah, tanpa titik). 0 = belum diatur.
PLAN = {
    "debts": [{"type": "piutang", "name": n, "amount": v, "note": k} for n, v, k in
              [("Manto", 5_000_000, ""), ("Ricky", 50_000, "Uang turnamen"), ("Galvin", 50_000, "Uang turnamen")]],
    "budgets": {k: 0 for k in ["外出就餐", "非必需食品", "饮用水", "请客", "护肤与个护", "洗衣", "日用品", "话费",
                               "学费", "学习用品", "家用汇款", "游戏比赛", "休假", "服装鞋履", "数码电器"]},
    "pots": [{"name": n, "accounts": [], "amounts": {}} for n in ["Dana darurat", "Liquid harian", "Investasi"]],
    "targets": [{"name": "Dana darurat", "amount": 0, "accounts": ["SeaBank"], "deadline": "2027-12"}],
}
