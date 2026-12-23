"""Notowania dzienne WIG20, mWIG40, sWIG80, WIG od końca 2025 (stooq, zapas: Yahoo ETF)."""
import io, requests, pandas as pd
UA = {"User-Agent": "Mozilla/5.0"}
out = {}
for s in ["wig20", "mwig40", "swig80", "wig"]:
    try:
        t = requests.get(f"https://stooq.pl/q/d/l/?s={s}&d1=20251215&d2=20261231&i=d", headers=UA, timeout=30).text
        df = pd.read_csv(io.StringIO(t))
        out[s] = df.set_index(df.columns[0])[df.columns[4]]
        print(s, len(df))
    except Exception as e:
        print(s, "błąd", e, t[:100] if 't' in dir() else "")
if len(out) < 3:
    import yfinance as yf
    for s, y in {"wig20": "ETFBW20TR.WA", "mwig40": "ETFBM40TR.WA", "swig80": "ETFBS80TR.WA"}.items():
        if s not in out:
            c = yf.download(y, start="2025-12-15", auto_adjust=True, progress=False)["Close"].squeeze()
            out[s + "_etf"] = c.rename(index=lambda d: d.strftime("%Y-%m-%d")); print(s, "ETF", len(c))
df = pd.DataFrame(out)
print("CSVSTART"); print(df.to_csv()); print("CSVEND")
