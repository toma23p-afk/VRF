"""Backtest: odbicie od EMA26 w trendzie wzrostowym (EMA9 > EMA26) z potwierdzeniem wolumenem na 1h.

Wersje:
  A (1h)    – EMA9/EMA26 liczone na świecach 1h; świeca 1h dotyka EMA26 (1h).
  B (dzień) – EMA9/EMA26 na świecach dziennych (wartości z poprzedniej sesji);
              świeca 1h dotyka dziennej EMA26.
Świeca sygnałowa (1h): dołek <= EMA26, zamknięcie > EMA26, zamknięcie > otwarcie.
Wolumen: wolumen świecy / średnia z 20 poprzednich sesji dla TEJ SAMEJ godziny
(neutralizuje wysoki wolumen na otwarciu i zamknięciu). Filtry: brak, >=1.5x, >=2x.
Maks. jeden sygnał na spółkę dziennie (pierwszy).
Wejście: otwarcie następnej świecy 1h. SL: dołek świecy sygnałowej.
Wyjścia: cel 1R/2R/3R albo zamknięcie po EXIT_SESSIONS sesjach. SL i cel w tej samej
świecy -> SL (konserwatywnie). Wynik w R, bez prowizji.

Użycie:  python ema26_backtest.py [GPW|USA|ALL]
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import config as C
from vrf_core import download

OUT = Path(__file__).parent / "results"
EXIT_SESSIONS = 5
VOL_FILTERS = [0.0, 1.5, 2.0]
TARGETS = [1, 2, 3, "czas"]


def prepare(h1: pd.DataFrame) -> pd.DataFrame:
    h1 = h1[~h1.index.duplicated()].copy()
    h1["date"] = h1.index.date
    h1["slot"] = h1.index.strftime("%H:%M")
    # EMA na 1h
    h1["ema9_h"] = h1["Close"].ewm(span=C.EMA_FAST, adjust=False).mean()
    h1["ema26_h"] = h1["Close"].ewm(span=C.EMA_SLOW, adjust=False).mean()
    # wolumen vs średnia z 20 poprzednich sesji dla tej samej godziny
    h1["vol_avg"] = h1.groupby("slot")["Volume"].transform(lambda v: v.shift(1).rolling(20, min_periods=15).mean())
    h1["vol_ratio"] = h1["Volume"] / h1["vol_avg"]
    # EMA dzienne z poprzedniej sesji
    g = h1.groupby("date")
    d = pd.DataFrame({"Close": g["Close"].last()})
    d["ema9_d"] = d["Close"].ewm(span=C.EMA_FAST, adjust=False).mean().shift(1)
    d["ema26_d"] = d["Close"].ewm(span=C.EMA_SLOW, adjust=False).mean().shift(1)
    h1 = h1.join(d[["ema9_d", "ema26_d"]], on="date")
    # numer sesji (do wyjścia czasowego)
    dates = sorted(h1["date"].unique())
    h1["sess"] = h1["date"].map({x: i for i, x in enumerate(dates)})
    return h1


def simulate(h1, j, sl):
    """Wejście na otwarciu świecy j; zwraca {R_x}."""
    entry = h1["Open"].iat[j]
    risk = entry - sl
    if risk <= 0:
        return None
    last_sess = h1["sess"].iat[j] + EXIT_SESSIONS
    hi, lo, cl, ss = h1["High"].values, h1["Low"].values, h1["Close"].values, h1["sess"].values
    end = j
    while end + 1 < len(h1) and ss[end + 1] <= last_sess:
        end += 1
    res = {"entry": entry, "sl": sl, "risk_pct": risk / entry * 100}
    for tgt in TARGETS:
        tp = entry + tgt * risk if tgt != "czas" else None
        r = None
        for k in range(j, end + 1):
            if lo[k] <= sl:
                r = -1.0
                break
            if tp is not None and hi[k] >= tp:
                r = float(tgt)
                break
        if r is None:
            r = (cl[end] - entry) / risk
        res[f"R_{tgt}"] = r
    return res


def trades_for(t, h1):
    out = []
    o, c, l = h1["Open"].values, h1["Close"].values, h1["Low"].values
    for version in ("A (1h)", "B (dzień)"):
        if version.startswith("A"):
            trend = (h1["ema9_h"] > h1["ema26_h"]).values
            level = h1["ema26_h"].values
        else:
            trend = (h1["ema9_d"] > h1["ema26_d"]).values
            level = h1["ema26_d"].values
        sig = trend & (l <= level) & (c > level) & (c > o)
        vr = h1["vol_ratio"].values
        for vf in VOL_FILTERS:
            ok = sig & (vr >= vf) if vf > 0 else sig & ~np.isnan(vr)
            used_dates = set()
            for i in np.flatnonzero(ok):
                if i + 1 >= len(h1):
                    continue
                dt = h1["date"].iat[i]
                if dt in used_dates:
                    continue
                used_dates.add(dt)
                r = simulate(h1, i + 1, l[i])
                if r:
                    out.append({"ticker": t, "wersja": version,
                                "wolumen": "bez filtra" if vf == 0 else f">={vf}x",
                                "czas_sygnalu": h1.index[i], "vol_ratio": round(vr[i], 2), **r})
    return out


def stats(s: pd.Series):
    wins, losses = s[s > 0], s[s <= 0]
    pf = wins.sum() / abs(losses.sum()) if losses.sum() != 0 else np.inf
    return {"transakcji": len(s), "trafność_%": round(len(wins) / len(s) * 100, 1),
            "śr_R": round(s.mean(), 3), "suma_R": round(s.sum(), 1), "profit_factor": round(pf, 2)}


def run(tickers, label):
    OUT.mkdir(exist_ok=True)
    frames = download(tickers, C.BT_INTRADAY_PERIOD, interval="60m", auto_adjust=True)
    rows = []
    for t, h1 in frames.items():
        if len(h1) < 300:
            continue
        rows += trades_for(t, prepare(h1))
    tr = pd.DataFrame(rows)
    if tr.empty:
        print(f"{label}: brak transakcji")
        return ""
    tr.to_csv(OUT / f"trades_ema26_{label}.csv", index=False)
    summ = []
    for (v, w), g in tr.groupby(["wersja", "wolumen"], sort=False):
        for tgt in TARGETS:
            summ.append({"wersja": v, "wolumen": w,
                         "wyjście": f"{tgt}R" if tgt != "czas" else f"czas {EXIT_SESSIONS}s",
                         **stats(g[f"R_{tgt}"])})
    summ = pd.DataFrame(summ)
    summ.to_csv(OUT / f"summary_ema26_{label}.csv", index=False)
    start = pd.to_datetime(tr["czas_sygnalu"]).min().date()
    txt = (f"=== EMA26 odbicie | {label} | od {start} | {tr.ticker.nunique()} spółek ===\n"
           + summ.to_string(index=False))
    (OUT / f"summary_ema26_{label}.txt").write_text(txt)
    print(txt)
    return txt


if __name__ == "__main__":
    which = (sys.argv[1] if len(sys.argv) > 1 else "GPW").upper()
    if which in ("GPW", "ALL"):
        run(C.GPW, "GPW")
    if which in ("USA", "ALL"):
        run(C.USA, "USA")
