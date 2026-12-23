"""Portfel momentum 12-1 (Jegadeesh–Titman): stopa zwrotu od t-12 mies. do t-1 mies.
(pomijamy ostatni miesiąc). Osobno GPW i USA, top N spółek, równe wagi.

Uniwersa:
  USA – tickery z arkusza USA_III_2026 (momentum/usa_tickers.txt)
  GPW – lista akcji z biznesradar.pl / stooq (+ WIG20 i mWIG40 z config.py jako zapas)
Filtr płynności: mediana obrotu z 60 sesji i minimalna cena.
"""
import argparse, json, re, sys, time
from pathlib import Path
import numpy as np, pandas as pd, requests, yfinance as yf

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
SKIP, LOOK = 21, 252          # 1 miesiąc i 12 miesięcy sesji


def gpw_tickers():
    found = set()
    try:
        for page in range(1, 6):
            url = "https://www.biznesradar.pl/gielda/akcje_gpw" + (f",{page}" if page > 1 else "")
            html = requests.get(url, headers=UA, timeout=30).text
            new = set(re.findall(r">([A-Z0-9]{2,4}) \(", html))
            if not new - found and page > 1:
                break
            found |= new
        print(f"biznesradar: {len(found)} tickerów")
    except Exception as e:
        print("biznesradar błąd:", e)
    if len(found) < 100:
        try:
            for p in range(1, 12):
                html = requests.get(f"https://stooq.pl/t/?i=513&v=0&l={p}", headers=UA, timeout=30).text
                found |= {s.upper() for s in re.findall(r'q/\?s=([a-z0-9]{2,4})"', html)}
            print(f"po stooq: {len(found)} tickerów")
        except Exception as e:
            print("stooq błąd:", e)
    try:
        import config
        found |= set(config.WIG20) | set(config.MWIG40)
    except Exception as e:
        print("config:", e)
    return sorted(found)


def prices(tickers, chunk=150):
    closes, vols = {}, {}
    for i in range(0, len(tickers), chunk):
        part = tickers[i:i + chunk]
        df = None
        for attempt in range(3):
            try:
                df = yf.download(part, period="15mo", interval="1d", auto_adjust=True,
                                 group_by="ticker", threads=True, progress=False)
                break
            except Exception as e:
                print("retry", e); time.sleep(5)
        if df is None:
            continue
        for t in part:
            try:
                sub = df[t] if isinstance(df.columns, pd.MultiIndex) else df
                c, v = sub["Close"].dropna(), sub["Volume"]
                if len(c) > 30:
                    closes[t], vols[t] = c, v
            except Exception:
                pass
        print(f"  pobrano {min(i + chunk, len(tickers))}/{len(tickers)}, z danymi: {len(closes)}")
    return closes, vols


def rank(closes, vols, min_px, min_turn, n):
    rows = []
    for t, c in closes.items():
        if len(c) < LOOK + 5:
            continue
        v = vols[t].reindex(c.index).fillna(0)
        turn = float((c * v).tail(60).median())
        px = float(c.iloc[-1])
        if px < min_px or turn < min_turn:
            continue
        p1, p12 = float(c.iloc[-1 - SKIP]), float(c.iloc[-1 - LOOK])
        if p12 <= 0:
            continue
        rows.append(dict(ticker=t, mom12_1=p1 / p12 - 1, ret_1m=px / p1 - 1, ret_12m=px / p12 - 1,
                         cena=px, obrot_mln=turn / 1e6, data_t1=str(c.index[-1 - SKIP].date()),
                         data_t12=str(c.index[-1 - LOOK].date())))
    df = pd.DataFrame(rows).sort_values("mom12_1", ascending=False)
    return df, df.head(n)


def bench(sym):
    c, _ = prices([sym])
    if sym not in c or len(c[sym]) < LOOK + 5:
        return None
    s = c[sym]
    return dict(ticker=sym, mom12_1=float(s.iloc[-1 - SKIP] / s.iloc[-1 - LOOK] - 1),
                ret_1m=float(s.iloc[-1] / s.iloc[-1 - SKIP] - 1),
                ret_12m=float(s.iloc[-1] / s.iloc[-1 - LOOK] - 1))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=10)
    ap.add_argument("--out", default="momentum/wyniki")
    a = ap.parse_args()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    res = {}
    cfgs = {
        "USA": dict(tick=[t.strip().replace(".", "-") for t in (HERE / "usa_tickers.txt").read_text().split() if t.strip()],
                    suffix="", min_px=5.0, min_turn=20e6, bench="SPY"),
        "GPW": dict(tick=gpw_tickers(), suffix=".WA", min_px=1.0, min_turn=1e6, bench="ETFBW20TR.WA"),
    }
    md = [f"# Momentum 12-1 – top {a.n} (stan {pd.Timestamp.now(tz='Europe/Warsaw'):%Y-%m-%d %H:%M})\n"]
    for rynek, k in cfgs.items():
        ticks = [t + k["suffix"] for t in k["tick"]]
        print(f"\n== {rynek}: {len(ticks)} tickerów")
        c, v = prices(ticks)
        full, top = rank(c, v, k["min_px"], k["min_turn"], a.n)
        b = bench(k["bench"])
        full.to_csv(out / f"ranking_{rynek}.csv", index=False)
        res[rynek] = dict(universe=len(ticks), with_data=len(c), po_filtrze=len(full),
                          top=top.to_dict("records"), benchmark=b,
                          avg=dict(mom12_1=float(top.mom12_1.mean()), ret_1m=float(top.ret_1m.mean()),
                                   ret_12m=float(top.ret_12m.mean())))
        md.append(f"\n## {rynek} (uniwersum {len(ticks)}, z danymi {len(c)}, po filtrze płynności {len(full)})\n")
        md.append(top.to_markdown(index=False, floatfmt=".3f"))
        md.append(f"\nŚrednia top: {json.dumps(res[rynek]['avg'])}\nBenchmark: {json.dumps(b)}\n")
    (out / "momentum.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    txt = "\n".join(md)
    (out / "momentum.md").write_text(txt)
    print("\n" + txt)
    print("JSONSTART" + json.dumps(res, ensure_ascii=False) + "JSONEND")


if __name__ == "__main__":
    main()
