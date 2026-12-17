"""Skuteczność alertów agenta EMA 9/26 (Emalert, 4–22 paź 2026).

Moduły w sygnaly.csv:
  K – klasyczne sygnały EMA 9/26 (dotknięcie / przecięcie / zbliżenie, D1 i W1),
  L – „Cena × EMA26 (na żywo)” (H4/D1/W1), kierunek transakcji = kierunek TP z alertu,
  B – „Blisko EMA26 – bez dotknięcia”.
Reguły (jednakowe dla wszystkich):
  wejście = cena z alertu (B: cena wyliczona z „od ceny”, K bez cen: zamknięcie świecy sygnału),
  TP = EMA9 z alertu, SL = EMA26 ∓ 1×ATR14 (ATR liczony z danych na interwale sygnału),
  ocena od świecy następnej po świecy sygnału; gdy TP i SL w tej samej świecy – liczony SL,
  horyzont: H4 30 świec, D1 20 sesji, W1 10 tygodni; po horyzoncie wynik na zamknięciu.
Powtórki (ten sam instrument, interwał, świeca, kierunek) liczone raz – pierwszy alert.
"""
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf

D = Path(__file__).parent
HOR = {"H4": 30, "D1": 20, "W1": 10}


def ind(df):
    c = df["Close"]
    df["e9"] = c.ewm(span=9, adjust=False).mean()
    df["e26"] = c.ewm(span=26, adjust=False).mean()
    pc = c.shift()
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    return df


_cache = {}


def data(tick, iv):
    k = (tick, iv)
    if k in _cache:
        return _cache[k]
    t = yf.Ticker(tick)
    if iv == "H4":
        h = t.history(start="2026-07-01", end="2026-12-18", interval="1h", auto_adjust=False)
        if h.empty:
            _cache[k] = None
            return None
        h.index = h.index.tz_convert("UTC").tz_localize(None)
        df = h.resample("4h", origin="epoch").agg(
            {"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()
    else:
        d = t.history(start="2025-01-01", end="2026-12-18", interval="1d", auto_adjust=False)
        if d.empty:
            _cache[k] = None
            return None
        d.index = pd.to_datetime(d.index.date)
        d = d[["Open", "High", "Low", "Close"]].dropna()
        if iv == "W1":
            d = d.resample("W-MON", label="left", closed="left").agg(
                {"Open": "first", "High": "max", "Low": "min", "Close": "last"}).dropna()
        df = d
    df = ind(df)
    _cache[k] = df
    return df


def ocen(r):
    out = dict(r)
    df = data(r["tick"], r["iv"])
    if df is None:
        out["wynik"] = "brak danych"
        return out
    ts = pd.Timestamp(r["bar"].replace("T", " ") + (":00" if "T" in r["bar"] else ""))
    pos = df.index.searchsorted(ts, side="right") - 1
    if pos < 0:
        out["wynik"] = "brak danych"
        return out
    row = df.iloc[pos]
    out["bar_dane"] = str(df.index[pos])
    sgn = 1 if r["dir"] == "L" else -1
    e9 = r["e9"] if pd.notna(r["e9"]) else row["e9"]
    e26 = r["e26"] if pd.notna(r["e26"]) else row["e26"]
    if r["mod"] == "B":
        entry = e9 - r["od"] if sgn == 1 else e9 + r["od"]
    elif pd.notna(r["price"]):
        entry = r["price"]
    else:
        entry = row["Close"]
    atr = row["atr"]
    tp = e9
    sl = e26 - sgn * atr
    out.update(entry=entry, tp=tp, sl=sl, atr_pct=atr / entry * 100)
    flagi = []
    if (tp - entry) * sgn <= 0:
        flagi.append("TP_za_cena")
    if (entry - sl) * sgn <= 0:
        flagi.append("SL_za_cena")
    if abs(e9 - e26) / e26 < 0.001:
        flagi.append("EMA9~EMA26")
    out["flagi"] = ",".join(flagi)
    if r["mod"] == "L":
        out["kat"] = "korekta" if (sgn == 1 and r["x"] == "d") or (sgn == -1 and r["x"] == "u") else "powrot"
    else:
        out["kat"] = r["typ"] if r["mod"] == "K" else "blisko"
    if "TP_za_cena" in flagi or "SL_za_cena" in flagi:
        out["wynik"] = "pominiety"
        return out
    nxt = df.iloc[pos + 1: pos + 1 + HOR[r["iv"]]]
    if nxt.empty:
        out["wynik"] = "brak danych"
        return out
    res, n = None, 0
    for _, b in nxt.iterrows():
        n += 1
        hit_sl = b["Low"] <= sl if sgn == 1 else b["High"] >= sl
        hit_tp = b["High"] >= tp if sgn == 1 else b["Low"] <= tp
        if hit_sl:
            res, px = "SL", sl
            break
        if hit_tp:
            res, px = "TP", tp
            break
    if res is None:
        res, px = "otwarta", nxt["Close"].iloc[-1]
    out["wynik"] = res
    out["swiec"] = n
    out["ret_pct"] = (px - entry) / entry * 100 * sgn
    out["ryzyko_pct"] = abs(entry - sl) / entry * 100
    out["R"] = out["ret_pct"] / out["ryzyko_pct"]
    out["tp_dist_pct"] = abs(tp - entry) / entry * 100
    return out


def tabela(df, kol):
    rows = []
    for k, g in df.groupby(kol, dropna=False):
        n = len(g)
        rows.append({"grupa": " / ".join(map(str, k if isinstance(k, tuple) else (k,))), "n": n,
                     "TP %": round((g.wynik == "TP").mean() * 100), "SL %": round((g.wynik == "SL").mean() * 100),
                     "otwarte %": round((g.wynik == "otwarta").mean() * 100),
                     "śr. wynik %": round(g.ret_pct.mean(), 2), "mediana %": round(g.ret_pct.median(), 2),
                     "śr. R": round(g.R.mean(), 2), "śr. odl. do TP %": round(g.tp_dist_pct.mean(), 2),
                     "śr. ryzyko %": round(g.ryzyko_pct.mean(), 2)})
    t = pd.DataFrame(rows)
    return t.to_markdown(index=False)


def main():
    s = pd.read_csv(D / "sygnaly.csv", dtype={"x": str, "typ": str})
    s["x"] = s["x"].fillna("")
    s["typ"] = s["typ"].fillna("")
    n_all = len(s)
    s = s.drop_duplicates(subset=["mod", "tick", "iv", "bar", "x", "dir"], keep="first")
    wyn = pd.DataFrame([ocen(r) for r in s.to_dict("records")])
    wyn.to_csv(D / "wyniki.csv", index=False)
    ok = wyn[wyn.wynik.isin(["TP", "SL", "otwarta"])].copy()
    pom = wyn[wyn.wynik == "pominiety"]
    brak = wyn[wyn.wynik == "brak danych"]
    md = ["# EMA 9/26 – skuteczność alertów 4–22 paź 2026", "",
          f"Alertów w logu: {n_all}, unikalnych: {len(s)}, ocenionych: {len(ok)}, "
          f"pominiętych (TP lub SL już za ceną w chwili alertu): {len(pom)}, bez danych: {len(brak)}.", "",
          "TP = EMA9 z alertu, SL = EMA26 ∓ 1 ATR14, horyzont H4 30 / D1 20 / W1 10 świec, TP+SL w jednej świecy = SL.", "",
          "## Razem wg modułu", tabela(ok, ["mod"]), "",
          "## Moduł × interwał", tabela(ok, ["mod", "iv"]), "",
          "## Klasyczne (K) wg typu", tabela(ok[ok["mod"] == "K"], ["kat"]), "",
          "## Klasyczne (K) wg kierunku", tabela(ok[ok["mod"] == "K"], ["dir"]), "",
          "## Na żywo (L): korekta vs powrót", tabela(ok[ok["mod"] == "L"], ["kat", "iv"]), "",
          "## Flaga EMA9≈EMA26", tabela(ok.assign(f=ok.flagi.fillna("").str.contains("EMA9")), ["mod", "f"]), "",
          "## Pominięte wg modułu", pom.groupby(["mod", "flagi"]).size().to_frame("n").to_markdown(), "",
          "## Bez danych", ", ".join(sorted(set(brak.tick + " " + brak.iv))) or "–", "",
          "## Klasyczne – lista", ok[ok["mod"] == "K"][["tick", "iv", "bar", "dir", "kat", "entry", "tp", "sl", "wynik", "swiec", "ret_pct", "R"]]
          .round(2).to_markdown(index=False)]
    (D / "raport.md").write_text("\n".join(md))
    print("\n".join(md))


if __name__ == "__main__":
    main()
