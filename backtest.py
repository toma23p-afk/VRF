"""Backtest VRF na danych z Yahoo.

Warianty wejścia:
  POTW  – wejście po potwierdzeniu: wybicie max (LONG) / min (SHORT) świecy sygnałowej
          w ciągu CONFIRM_BARS sesji, po cenie wybicia (lub otwarcia przy luce).
  NEXT  – wejście na otwarciu sesji po świecy sygnałowej (bez potwierdzenia).
  SESJA – wejście w trakcie dnia sygnału (świece 1h), w chwili gdy wolumen od otwarcia
          przekroczy VOL_MULT × średnia z 20 poprzednich sesji i pozostałe warunki są
          spełnione na bieżącej świecy. SL za ekstremum dnia do tego momentu.
SL zawsze za ekstremum świecy sygnałowej. Wyjścia: cel 1R/2R/3R albo wyjście czasowe
po BT_TIME_EXIT sesjach (wariant "czas"). Gdy SL i cel w tej samej świecy -> liczymy SL
(konserwatywnie). Wynik w R (wielokrotność ryzyka), bez prowizji.

Porównanie trybów wolumenu:
  prev – średnia z 20 poprzednich sesji (bez dnia sygnału), sprawdzane po zamknięciu
  incl – średnia z 20 sesji łącznie z dniem sygnału, sprawdzane po zamknięciu
  SESJA – wczesny alert w trakcie sesji (dane 1h, tylko ~2 lata)

Użycie:  python backtest.py [GPW|USA|ALL]
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

import config as C
from vrf_core import add_indicators, detect, download

OUT = Path(__file__).parent / "results"
TARGETS = C.BT_TARGETS_R + ["czas"]


# ---------- symulacja wyjścia ----------
def exits(bars, entry, sl, sgn, start_k=0):
    """bars – DataFrame (High/Low/Close) od świecy wejścia; zwraca {R_x: wynik}."""
    risk = abs(entry - sl)
    res = {}
    last = min(start_k + C.BT_TIME_EXIT, len(bars) - 1)
    for tgt in TARGETS:
        tp = entry + sgn * tgt * risk if tgt != "czas" else None
        r = None
        for k in range(start_k, last + 1):
            h, l = bars["High"].iat[k], bars["Low"].iat[k]
            if (l <= sl) if sgn == 1 else (h >= sl):
                r = -1.0
                break
            if tp is not None and ((h >= tp) if sgn == 1 else (l <= tp)):
                r = float(tgt)
                break
        if r is None:
            r = (bars["Close"].iat[last] - entry) * sgn / risk
        res[f"R_{tgt}"] = r
    return res


def simulate(df, i, side, entry_mode):
    """Zwraca dict z wynikami dla sygnału na świecy dziennej i (tryby POTW/NEXT)."""
    sgn = 1 if side == 1 else -1
    sig_hi, sig_lo = df["High"].iat[i], df["Low"].iat[i]
    sl = sig_lo if sgn == 1 else sig_hi
    n = len(df)

    if entry_mode == "NEXT":
        j = i + 1
        if j >= n:
            return None
        entry = df["Open"].iat[j]
        if (entry - sl) * sgn <= 0:  # luka za SL
            return None
    else:  # POTW
        j, entry = None, None
        for k in range(i + 1, min(i + 1 + C.CONFIRM_BARS, n)):
            o, h, l = df["Open"].iat[k], df["High"].iat[k], df["Low"].iat[k]
            trig = sig_hi if sgn == 1 else sig_lo
            hit = h > trig if sgn == 1 else l < trig
            if hit:
                j = k
                entry = max(o, trig) if sgn == 1 else min(o, trig)
                break
            broken = l < sig_lo if sgn == 1 else h > sig_hi
            if broken:
                return None
        if j is None:
            return None

    risk = abs(entry - sl)
    if risk <= 0:
        return None
    return {"entry_date": df.index[j].date(), "entry": entry, "sl": sl,
            "risk_pct": risk / entry * 100, **exits(df.iloc[j:], entry, sl, sgn)}


def stats(s: pd.Series):
    if len(s) == 0:
        return {}
    wins, losses = s[s > 0], s[s <= 0]
    pf = wins.sum() / abs(losses.sum()) if losses.sum() != 0 else np.inf
    return {"transakcji": len(s), "trafność_%": round(len(wins) / len(s) * 100, 1),
            "śr_R": round(s.mean(), 3), "suma_R": round(s.sum(), 1),
            "profit_factor": round(pf, 2)}


# ---------- tryby dzienne (prev / incl) ----------
def daily_trades(frames, vol_mode):
    trades = []
    for t, df in frames.items():
        if len(df) < 60:
            continue
        d = detect(df, vol_mode)
        for i in np.flatnonzero(d["signal"].values != 0):
            side = int(d["signal"].iat[i])
            for mode in ("POTW", "NEXT"):
                r = simulate(d, i, side, mode)
                if r:
                    trades.append({"ticker": t, "signal_date": d.index[i].date(),
                                   "side": "LONG" if side == 1 else "SHORT", "tryb": mode,
                                   "wolumen": vol_mode, "key": bool(d["key"].iat[i]),
                                   "vol_ratio": round(d["vol_ratio"].iat[i], 2), **r})
    return pd.DataFrame(trades)


# ---------- tryb w trakcie sesji (świece 1h) ----------
def to_daily(h1: pd.DataFrame) -> pd.DataFrame:
    g = h1.groupby(h1.index.date)
    d = pd.DataFrame({"Open": g["Open"].first(), "High": g["High"].max(), "Low": g["Low"].min(),
                      "Close": g["Close"].last(), "Volume": g["Volume"].sum()})
    d.index = pd.to_datetime(d.index)
    return d


def intraday_trades(h1_frames):
    """Wejście w godzinie, w której warunki VRF są spełnione na niezamkniętej świecy dnia.
    Średnia wolumenu i świece dzienne budowane z danych 1h – spójnie z wolumenem godzinowym."""
    trades = []
    for t, h1 in h1_frames.items():
        h1 = h1[~h1.index.duplicated()]
        daily = to_daily(h1)
        if len(daily) < 60:
            continue
        ind = add_indicators(daily, "prev")
        days = list(daily.index)
        by_day = {d: g for d, g in h1.groupby(h1.index.date)}
        for di, day in enumerate(days):
            prev = ind.iloc[di]
            if np.isnan(prev["vol_sma_prev"]) or np.isnan(prev["prev_low_min"]):
                continue
            if not (prev["trend_down"] or prev["trend_up"]):
                continue
            bars = by_day[day.date()]
            cv, hi, lo = 0.0, -np.inf, np.inf
            for bi in range(len(bars)):
                b = bars.iloc[bi]
                cv += b["Volume"]
                hi, lo = max(hi, b["High"]), min(lo, b["Low"])
                last = b["Close"]
                if cv < C.VOL_MULT * prev["vol_sma_prev"] or hi <= lo:
                    continue
                pos = (last - lo) / (hi - lo)
                side = 0
                if prev["trend_down"] and lo <= prev["prev_low_min"] and pos >= C.CLOSE_POS:
                    side = 1
                elif prev["trend_up"] and hi >= prev["prev_high_max"] and pos <= 1 - C.CLOSE_POS:
                    side = -1
                if side == 0:
                    continue
                sgn = side
                entry, sl = last, (lo if sgn == 1 else hi)
                if abs(entry - sl) <= 0:
                    break
                # reszta dnia na świecach 1h, potem kolejne sesje na świecach dziennych
                rest = bars.iloc[bi + 1:][["High", "Low", "Close"]]
                fwd = daily.iloc[di + 1:][["High", "Low", "Close"]]
                path = pd.concat([rest, fwd])
                if len(path) == 0:
                    break
                # wyjście czasowe liczone w sesjach: przesuwamy limit o liczbę świec 1h z dnia wejścia
                n_rest = len(rest)
                saved = C.BT_TIME_EXIT
                C.BT_TIME_EXIT = saved + n_rest
                try:
                    res = exits(path, entry, sl, sgn, 0)
                finally:
                    C.BT_TIME_EXIT = saved
                trades.append({"ticker": t, "signal_date": day.date(),
                               "side": "LONG" if sgn == 1 else "SHORT", "tryb": "SESJA",
                               "wolumen": "sesja", "key": False,
                               "vol_ratio": round(cv / prev["vol_sma_prev"], 2),
                               "entry_date": day.date(), "entry": entry, "sl": sl,
                               "risk_pct": abs(entry - sl) / entry * 100, **res})
                break  # jeden sygnał na spółkę dziennie
    return pd.DataFrame(trades)


def summary_rows(tr, label_cols):
    rows = []
    for keys, g in tr.groupby(label_cols):
        keys = keys if isinstance(keys, tuple) else (keys,)
        for tgt in TARGETS:
            rows.append({**dict(zip(label_cols, keys)),
                         "wyjście": f"{tgt}R" if tgt != "czas" else f"czas {C.BT_TIME_EXIT}d",
                         **stats(g[f"R_{tgt}"])})
    return rows


def run(tickers, label):
    OUT.mkdir(exist_ok=True)
    frames = download(tickers, C.BT_PERIOD, auto_adjust=True)
    parts = []

    # 1) pełna tabela dla trybu z config.py (jak dotychczas)
    tr = daily_trades(frames, C.VOL_MODE)
    if tr.empty:
        print(f"{label}: brak transakcji")
        return ""
    tr.to_csv(OUT / f"trades_{label}.csv", index=False)
    rows = summary_rows(tr, ["tryb", "side"])
    for k, g in tr[tr.tryb == "POTW"].groupby("key"):
        rows.append({"tryb": "POTW", "side": "KEY" if k else "bez KEY", "wyjście": "2R", **stats(g["R_2"])})
    summ = pd.DataFrame(rows).rename(columns={"side": "strona"})
    summ.to_csv(OUT / f"summary_{label}.csv", index=False)
    parts.append(f"=== {label} | {C.BT_PERIOD} | {tr.ticker.nunique()} spółek | wolumen={C.VOL_MODE} ===\n"
                 + summ.to_string(index=False))

    # 2) porównanie prev vs incl (10 lat, cel 3R i czas)
    other = "incl" if C.VOL_MODE == "prev" else "prev"
    tr2 = daily_trades(frames, other)
    both = pd.concat([tr, tr2])
    cmp = pd.DataFrame(summary_rows(both, ["wolumen", "tryb", "side"]))
    cmp = cmp[cmp["wyjście"].isin(["3R", f"czas {C.BT_TIME_EXIT}d"])]
    cmp.to_csv(OUT / f"porownanie_wolumen_{label}.csv", index=False)
    parts.append(f"=== {label} | porównanie średniej wolumenu ({C.BT_PERIOD}) ===\n"
                 + cmp.rename(columns={"side": "strona"}).to_string(index=False))

    # 3) alert w trakcie sesji vs po zamknięciu – to samo okno ~2 lat
    h1 = download(tickers, C.BT_INTRADAY_PERIOD, interval="60m", auto_adjust=True)
    tri = intraday_trades(h1)
    if not tri.empty:
        start = tri["signal_date"].min()
        win = both[both["signal_date"] >= start]
        allw = pd.concat([win, tri])
        allw.to_csv(OUT / f"trades_sesja_{label}.csv", index=False)
        cmp2 = pd.DataFrame(summary_rows(allw, ["wolumen", "tryb", "side"]))
        cmp2 = cmp2[cmp2["wyjście"].isin(["2R", "3R"])]
        cmp2.to_csv(OUT / f"porownanie_sesja_{label}.csv", index=False)
        parts.append(f"=== {label} | w trakcie sesji vs po zamknięciu (od {start}, {tri.ticker.nunique()} spółek) ===\n"
                     + cmp2.rename(columns={"side": "strona"}).to_string(index=False))
    else:
        parts.append(f"=== {label} | w trakcie sesji: brak transakcji / brak danych 1h ===")

    txt = "\n\n".join(parts)
    (OUT / f"summary_{label}.txt").write_text(txt)
    print(txt)
    return txt


if __name__ == "__main__":
    which = (sys.argv[1] if len(sys.argv) > 1 else "GPW").upper()
    if which in ("GPW", "ALL"):
        run(C.GPW, "GPW")
    if which in ("USA", "ALL"):
        run(C.USA, "USA")
