#!/usr/bin/env python3
"""Update index.html from the sheet's "site" tab (published as CSV).

  update_catalog.py update    the "Update catalog" button: prices, stock, sim/não, discounts, remarks, combos
  update_catalog.py snapshot  after someone else replaces index.html: remember the stock it was built with

The site can hold fewer units than the sheet (e.g. only what is listed on Cardmarket), so stock moves by the
change since the last run: 2 fewer in the sheet = 2 fewer on the site. If "Qtd à venda" is lower than the
stock, the site gets exactly that number.
products.json: "rows" = names in the sheet, "items" = the site's variants fed by those rows,
"price_row" = that variant's own price row, when variants cost different amounts.
"""
import csv, datetime, hashlib, io, json, os, re, sys, urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE, STATE, HIST = (os.path.join(HERE, p) for p in ("../index.html", "state.json", "price_history.csv"))
NOW = datetime.datetime.now(ZoneInfo("Europe/Lisbon")).date()
TODAY = NOW.isoformat()
notes = []

def num(s):
    s = re.sub(r"[^\d.,-]", "", str(s or ""))
    if "," in s and "." in s: s = s.replace(",", "")
    try: return float(s.replace(",", "."))
    except ValueError: return 0.0

def feed():
    src = os.environ.get("SHEET_CSV") or open(os.path.join(HERE, "sheet_url.txt"), encoding="utf-8").read().strip()
    if not src: sys.exit("The sheet link is missing: paste it in tools/sheet_url.txt")
    if src.startswith("https://docs.google.com/"):
        text = urllib.request.urlopen(src, timeout=60).read().decode("utf-8")
    elif src.startswith("http"): sys.exit("The sheet link must start with https://docs.google.com/")
    else: text = open(src, encoding="utf-8").read()
    rows = list(csv.reader(io.StringIO(text)))
    if not rows or rows[0][:3] != ["produto", "stock", "preco"]:
        sys.exit("This link is not the 'site' tab as CSV. Nothing was changed.")
    prods, combos = {}, []
    for r in rows[1:]:
        r += [""] * (20 - len(r))
        if r[0].strip():
            p = dict(stock=num(r[1]), price=num(r[2]), pct=num(r[3]), until=r[4].strip(), sale=num(r[5]), note=r[6].strip())
            sell = num(r[7]) if r[7].strip() else None  # "Qtd à venda": blank = no limit
            p["limit"] = sell is not None and sell < p["stock"]
            if p["limit"]: p["stock"] = sell
            if "%" not in r[3] and 0 < p["pct"] < 1: p["pct"] *= 100
            old = prods.get(r[0].strip())
            if old: old["stock"] += p["stock"]; old["limit"] |= p["limit"]; old["price"] = old["price"] or p["price"]
            else: prods[r[0].strip()] = p
        if r[8].strip():
            parts = [(r[i].strip(), max(1, int(num(r[i + 1])))) for i in (9, 11, 13, 15) if r[i].strip()]
            combos.append(dict(n=r[8].strip(), parts=parts, p=num(r[17]), u=r[18].strip(), o=r[19].strip()))
    if len(prods) < 10: sys.exit(f"Only {len(prods)} products in the sheet: something is wrong. Nothing was changed.")
    return prods, combos

def grab(t, name): return json.loads(re.search(rf"const {name} = (.*?);\n", t).group(1))
def put(t, name, v): return re.sub(rf"const {name} = .*?;\n", lambda m: f"const {name} = {json.dumps(v, ensure_ascii=False)};\n", t, count=1)
def key(i): return " | ".join((i["s"], i["t"], i["x"]))
def digest(items): return hashlib.sha256(json.dumps([[key(i), i["q"], i["p"]] for i in items]).encode()).hexdigest()
def save_state(prods, items):
    json.dump({"items": digest(items), "stock": {k: v["stock"] for k, v in prods.items()}}, open(STATE, "w", encoding="utf-8"), ensure_ascii=False, indent=0)

def history():
    h = {}
    if os.path.exists(HIST):
        for r in csv.DictReader(open(HIST, encoding="utf-8")): h[(r["data"], r["produto"])] = (float(r["preco_normal"]), float(r["preco_final"]))
    return h
def save_history(h):
    cut = (NOW - datetime.timedelta(days=200)).isoformat()
    with open(HIST, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n"); w.writerow(["data", "produto", "preco_normal", "preco_final"])
        for (d, k), (n, p) in sorted(h.items()):
            if d >= cut: w.writerow([d, k, f"{n:.2f}", f"{p:.2f}"])
def reference(h, k, normal):
    """Our lowest price in the 30 days before the discount began (DL 70/2007)."""
    mine = sorted((d, n, f) for (d, p), (n, f) in h.items() if p == k and d < TODAY)
    start = TODAY
    for d, n, f in reversed(mine):
        if f < n: start = d
        else: break
    lo = (datetime.date.fromisoformat(start) - datetime.timedelta(days=30)).isoformat()
    return min([normal] + [f for d, n, f in mine if lo <= d < start])
def log_prices(h, items):
    for i in items:
        final = i["d"] if i.get("d") and i.get("u", "") >= TODAY else i["p"]
        old = h.get((TODAY, key(i)))
        h[(TODAY, key(i))] = (i["p"], min(final, old[1]) if old else final)

def spread(its, diff):
    """Several variants on one sheet row: take from the fullest, add to the emptiest."""
    for _ in range(abs(diff)):
        i = max(its, key=lambda i: i["q"]) if diff < 0 else min(its, key=lambda i: i["q"])
        if diff < 0 and i["q"] <= 0: break
        i["q"] += 1 if diff > 0 else -1

def main():
    prods, combos = feed()
    t = open(PAGE, encoding="utf-8").read()
    items, h = grab(t, "ITEMS"), history()
    if sys.argv[1] == "snapshot":
        save_state(prods, items); log_prices(h, items); save_history(h); return
    groups = json.load(open(os.path.join(HERE, "products.json"), encoding="utf-8"))
    state = json.load(open(STATE, encoding="utf-8")) if os.path.exists(STATE) else {}
    before = state.get("stock", {})
    if state.get("items") != digest(items):
        before = {k: v["stock"] for k, v in prods.items()}
        notes.append("The site was changed another way since the last update, so stock numbers were left as they are this time.")
    by, out, byrow = {key(i): i for i in items}, {}, {}
    for g in groups:
        shown = [r for r in g["rows"] if r in prods]
        for r in g["rows"]: byrow[r] = g
        total = int(sum(prods[r]["stock"] for r in shown))
        if not shown or total <= 0: continue
        its = [by.get(key(i)) or {**{k: v for k, v in i.items() if k != "price_row"}, "q": 0} for i in g["items"]]
        own = {key(i): i["price_row"] for i in g["items"] if i.get("price_row")}
        if not any(i["q"] for i in its): spread(its, total)
        else:
            diff = total - int(sum(before.get(r, 0) for r in g["rows"]))
            limited = any(prods[r]["limit"] for r in shown)
            if limited: diff = total - sum(i["q"] for i in its)  # a limit he typed is the exact number for the site
            spread(its, diff)
            if diff and len(its) > 1: notes.append(f"{', '.join(shown)}: {diff:+d} units, but the sheet doesn't say which variant. The site now has " + ", ".join(f"{i['q']} {i['x']}" for i in its) + ".")
            over = sum(i["q"] for i in its) - total
            if over > 0: spread(its, -over)
        ps = [prods[r]["price"] for r in shown if prods[r]["price"]]
        if len(set(ps)) > 1 and not own: notes.append(f"{', '.join(shown)}: different prices in the sheet, used the highest.")
        src = next((prods[r] for r in shown if prods[r]["pct"]), None)
        note = next((prods[r]["note"] for r in shown if prods[r]["note"]), "")
        for i in its:
            if i["q"] <= 0: continue
            price = (prods.get(own.get(key(i)), {}).get("price") or i.get("p")) if own else max(ps, default=0)
            if price:
                if price > i.get("p", 0): i.pop("m", None)
                i["p"] = round(price, 2)
            if not i.get("p"): notes.append(f"{key(i)}: no price, not shown."); continue
            for k in ("d", "r", "u"): i.pop(k, None)
            if note != i.get("o", i.get("oe", "")): i.pop("oe", None); i.pop("o", None)
            if note and not i.get("o"): i["o"] = note
            if src:
                new, ref = src["sale"] or round(i["p"] * (1 - src["pct"] / 100), 2), reference(h, key(i), i["p"])
                if not re.fullmatch(r"\d{4}-\d\d-\d\d", src["until"]) or src["until"] < TODAY: notes.append(f"{key(i)}: discount without a valid end date, not shown.")
                elif new < ref: i.update(d=new, r=ref, u=src["until"])
                else: i["p"] = new; notes.append(f"{key(i)}: already this cheap in the last 30 days, shown without a discount tag.")
            out[key(i)] = i
    for r in prods:
        if r not in byrow and prods[r]["stock"] > 0: notes.append(f"{r}: new on the site, needs a photo and set first. Ask Claude to add it.")
    final = [out.pop(key(i)) for i in items if key(i) in out] + list(out.values())
    if len(final) < len(items) * 0.6: sys.exit(f"The site would drop from {len(items)} to {len(final)} products. Nothing was changed. Check the sheet.")
    idx, live = {key(i): n for n, i in enumerate(final)}, []
    for c in combos:
        parts, why, remark = [], None, c["o"]
        for r, n in c["parts"]:
            have = sorted([idx[key(i)] for i in byrow.get(r, {"items": []})["items"] if key(i) in idx], key=lambda k: -final[k]["q"])
            if not have: why = f"{r} is not on the site"; break
            if len(have) == n: parts += [[k, 1] for k in have]
            else:
                parts.append([have[0], n])
                if len(have) > 1: remark = remark or "Variante à escolha, conforme stock"
        if not why:
            apart = sum((final[k].get("d") or final[k]["p"]) * n for k, n in parts)
            q = min(final[k]["q"] // n for k, n in parts)
            why = "ended" if c["u"] and c["u"] < TODAY else "no stock" if q < 1 else "no price" if not c["p"] else "saves nothing" if c["p"] >= apart else None
        if why: notes.append(f"Combo {c['n']} not shown: {why}."); continue
        x = {"n": c["n"], "i": parts, "p": round(c["p"], 2), "q": q}
        if c["u"]: x["u"] = c["u"]
        if remark: x["o"] = remark
        if remark == "Variante à escolha, conforme stock": x["oe"] = "Your choice of variant, subject to stock"
        live.append(x)
    order = grab(t, "ORDER")
    for i in final:
        if i["s"] not in order: order.insert(order.index("Tins"), i["s"])
    t = put(put(put(t, "ITEMS", final), "COMBOS", live), "ORDER", order)
    t = re.sub(r'(<span data-i18n="stock"></span> <span>)[^<]*', lambda m: m.group(1) + NOW.strftime("%d/%m/%Y"), t, count=1)
    open(PAGE, "w", encoding="utf-8").write(t)
    save_state(prods, final); log_prices(h, final); save_history(h)
    report = [f"{len(final)} products and {len(live)} combos on the site."] + ["- " + n for n in dict.fromkeys(notes)]
    print("\n".join(report))
    if os.environ.get("GITHUB_STEP_SUMMARY"): open(os.environ["GITHUB_STEP_SUMMARY"], "a").write("\n".join(report) + "\n")

if __name__ == "__main__": main()
