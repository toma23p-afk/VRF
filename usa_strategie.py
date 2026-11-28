"""Porównanie WSZYSTKICH strategii Tomasza na akcjach z USA (lista USA z config.py).

Strategie (reguły jak w repozytoriach emaagent, WILL i VRF):
  EMA       – emaagent: EMA9/26, rozstaw >= 0,75 ATR w ostatnich 5 świecach, PIERWSZE dotknięcie EMA26;
              wejście na otwarciu następnej sesji, SL/TP w ATR, maks. N sesji
  EMA OPT   – WILL/ema_opt: trend D1 / W1 / D1+W1, zlecenie z limitem przy EMA26 (+bufor ATR) z poprzedniego
              zamknięcia, ponowne uzbrojenie po odjeździe >= 0,5 ATR, SL w ATR, TP w ATR lub brak,
              opcjonalne wyjście przy przecięciu EMA9/26, maks. 20 sesji
  WILL      – kanał EMA3 High/Low: zamknięcie poza EMA3 o > 50% rozstawu (powrót do średniej),
              wejście na zamknięciu, wyjście po H sesjach
  WILL MAX  – trend: EMA3 Low i High nad EMA26; wejście przy dotknięciu EMA3 Low (limit), wyjście po H sesjach
  KANAŁ     – wejście jak WILL MAX, wyjście przy dotknięciu EMA3 High (A: tylko cel, B: cel lub 10 sesji,
              C: cel lub zamknięcie po złej stronie EMA26)
  VRF       – Wolumenowa Formacja Odwrócenia (vrf_core.detect), wejście POTW lub NEXT, wyjście 1/2/3R lub czasowe
  VSA       – NS, TEST, SV, SC (long), ND, UT, BC (short); wejście na otwarciu, wyjście po H sesjach
  WYPRZEDANIE – CCI / BB / RSI30 / RSI2 / JEDEN / DWA, filtr trendu, SL, wyjście po H lub nad SMA5 (tylko long)

Metoda:
  - dane dzienne z Yahoo (skorygowane o dywidendy i splity), BT_PERIOD z config.py (10 lat)
  - koszt KOSZT_PCT za całą transakcję (wejście + wyjście)
  - TRAIN = sygnały do 2021 włącznie (tu wybierana jest najlepsza konfiguracja każdej strategii),
    TEST = 2022+ (ocena „na ślepo”)
  - przewaga = wynik transakcji minus zwykły dryf spółki w tym samym kierunku przez tyle samo sesji
    (w hossie prawie każdy LONG zarabia – liczy się to, co ponad dryf)
  - w obrębie jednej konfiguracji na spółce trzymana jest maks. jedna pozycja naraz

Użycie:  python usa_strategie.py [USA|SP100|WIG20|MWIG40]
Wynik:   results/strategie_<zbiór>.txt oraz CSV z konfiguracjami i transakcjami
"""
import sys
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd

import config as C
from vrf_core import detect as vrf_detect, download

OUT = Path(__file__).parent / "results"
KOSZT_PCT = 0.10     # nadpisywane wg zbioru w main()
SPLIT_YEAR = 2021
MIN_TRAIN = 100      # min. transakcji w TRAIN, by konfiguracja mogła wygrać


# ============================================================ wskaźniki
def indicators(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    o, h, l, c = d["Open"], d["High"], d["Low"], d["Close"]
    d["e9"] = c.ewm(span=9, adjust=False).mean()
    d["e26"] = c.ewm(span=26, adjust=False).mean()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    d["e3h"] = h.ewm(span=3, adjust=False).mean()
    d["e3l"] = l.ewm(span=3, adjust=False).mean()
    # trend tygodniowy z OSTATNIEGO ZAMKNIĘTEGO tygodnia
    w = c.resample("W-FRI").last().dropna()
    wt = np.sign(w.ewm(span=9, adjust=False).mean() - w.ewm(span=26, adjust=False).mean()).shift(1)
    d["w1"] = wt.reindex(d.index, method="ffill")
    d["sma5"] = c.rolling(5).mean()
    d["sma20"] = c.rolling(20).mean()
    d["sma200"] = c.rolling(200).mean()
    delta = c.diff()

    def rsi(n):
        up = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
        dn = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
        return 100 - 100 / (1 + up / dn)
    d["rsi14"], d["rsi2"] = rsi(14), rsi(2)
    tp = (h + l + c) / 3
    md = tp.rolling(20).apply(lambda x: np.abs(x - x.mean()).mean(), raw=True)
    d["cci"] = (tp - tp.rolling(20).mean()) / (0.015 * md)
    d["bb_lo"] = d["sma20"] - 2 * c.rolling(20).std()
    d["year"] = d.index.year
    d["ret1"] = c.pct_change()
    return d


# ============================================================ symulacja transakcji
def trade(d, j, side, entry, sl=None, tp=None, max_h=10, exit_close=None, same_bar=True):
    """Transakcja od świecy j (wejście po cenie entry w trakcie/na otwarciu świecy j).
    sl/tp – poziomy cenowe; exit_close(k) -> True = wyjście na zamknięciu świecy k.
    same_bar=False: SL/TP sprawdzane dopiero od następnej świecy (wejście na zamknięciu).
    Zwraca (indeks wyjścia, cena wyjścia)."""
    H, L, Cl = d["_h"], d["_l"], d["_c"]
    n = len(Cl)
    last = min(j + max_h - (1 if same_bar else 0), n - 1)
    start = j if same_bar else j + 1
    for k in range(start, last + 1):
        if sl is not None and ((L[k] <= sl) if side == 1 else (H[k] >= sl)):
            return k, sl
        if tp is not None and ((H[k] >= tp) if side == 1 else (L[k] <= tp)):
            return k, tp
        if exit_close is not None and k >= start and exit_close(k):
            return k, Cl[k]
    return last, Cl[last]


def record(out, d, t, cfg, j, k, side, entry, exit_px, sl=None):
    ret = side * (exit_px / entry - 1) * 100 - KOSZT_PCT
    hold = max(k - j, 1)
    r = side * (exit_px - entry) / abs(entry - sl) if sl is not None and entry != sl else np.nan
    out.append({"strategia": cfg[0], "konfiguracja": cfg[1], "strona": "LONG" if side == 1 else "SHORT",
                "ticker": t, "data": d["_idx"][j], "rok": d["_yr"][j], "sesji": hold,
                "zwrot_%": ret, "R": r})


def arrays(d):
    return {"_o": d["Open"].values, "_h": d["High"].values, "_l": d["Low"].values, "_c": d["Close"].values,
            "_idx": d.index.date, "_yr": d.index.year.values}


# ============================================================ strategie
def s_ema(t, d, A, out):
    """emaagent: pierwsze dotknięcie EMA26 po szerokim rozstawie, wejście na otwarciu następnej sesji."""
    sp = (d["e9"] - d["e26"]) / d["atr"]
    prev = sp.shift(1)
    wmax, wmin = prev.rolling(5).max(), prev.rolling(5).min()
    lo, hi, e26 = d["Low"], d["High"], d["e26"]
    lng = ((d["e9"] > e26) & (wmax >= 0.75) & (lo <= e26) & (lo.shift() > e26.shift())).values
    sht = ((d["e9"] < e26) & (wmin <= -0.75) & (hi >= e26) & (hi.shift() < e26.shift())).values
    atr = d["atr"].values
    for sl_a, tp_a, mh in product((1.0, 1.5, 2.0), (2.0, 3.0, None), (10, 20)):
        cfg = ("EMA", f"SL {sl_a} ATR | TP {tp_a or 'brak'} ATR | maks {mh}")
        for side, sig in ((1, lng), (-1, sht)):
            busy = -1
            for i in np.flatnonzero(sig):
                j = i + 1
                if i < 80 or j >= len(atr) or j <= busy:
                    continue
                e = A["_o"][j]
                sl = e - side * sl_a * atr[i]
                tp = e + side * tp_a * atr[i] if tp_a else None
                k, x = trade(A, j, side, e, sl, tp, mh)
                record(out, A, t, cfg, j, k, side, e, x, sl)
                busy = k


def s_ema_opt(t, d, A, out):
    """EMA OPT: limit przy EMA26 z poprzedniego zamknięcia, trend D1/W1, ponowne uzbrojenie po 0,5 ATR."""
    o, h, l, c = A["_o"], A["_h"], A["_l"], A["_c"]
    e26p, atrp = d["e26"].shift(1).values, d["atr"].shift(1).values
    d1p = np.sign(d["e9"] - d["e26"]).shift(1).values
    w1 = d["w1"].values
    cross = np.sign(d["e9"] - d["e26"]).values
    e26, atr = d["e26"].values, d["atr"].values
    n = len(c)
    for filt, buf in product(("D1", "W1", "D1+W1"), (0.0, 0.25)):
        # sygnały (niezależne od SL/TP): lista (j, strona, wejście)
        for side in (1, -1):
            trend = {"D1": d1p == side, "W1": w1 == side, "D1+W1": (d1p == side) & (w1 == side)}[filt]
            fills, armed = [], False
            for i in range(1, n):
                # uzbrojenie na podstawie zamknięcia poprzedniej sesji
                if side == 1 and c[i - 1] > e26[i - 1] + 0.5 * atr[i - 1]:
                    armed = True
                if side == -1 and c[i - 1] < e26[i - 1] - 0.5 * atr[i - 1]:
                    armed = True
                if i < 80 or not armed or not trend[i] or np.isnan(atrp[i]):
                    continue
                lim = e26p[i] + side * buf * atrp[i]
                if (side == 1 and l[i] <= lim) or (side == -1 and h[i] >= lim):
                    e = min(o[i], lim) if side == 1 else max(o[i], lim)
                    fills.append((i, e))
                    armed = False
            for sl_a, tp_a, tex in product((1.0, 1.5, 2.0, 3.0), (2.0, 3.0, None), (False, True)):
                cfg = ("EMA OPT", f"{filt} | bufor {buf} | SL {sl_a} | TP {tp_a or 'brak'} | wyjście przecięcie {'tak' if tex else 'nie'}")
                busy = -1
                for j, e in fills:
                    if j <= busy:
                        continue
                    sl = e - side * sl_a * atrp[j]
                    tp = e + side * tp_a * atrp[j] if tp_a else None
                    ex = (lambda k, s=side: cross[k] == -s) if tex else None
                    k, x = trade(A, j, side, e, sl, tp, 20, ex)
                    record(out, A, t, cfg, j, k, side, e, x, sl)
                    busy = k


def s_will(t, d, A, out):
    """WILL: zamknięcie poza kanałem EMA3 o > 50% rozstawu – wejście na zamknięciu (powrót do średniej)."""
    s = d["e3h"] - d["e3l"]
    lng = (d["Close"] < d["e3l"] - 0.5 * s).values
    sht = (d["Close"] > d["e3h"] + 0.5 * s).values
    for H in (1, 3, 5, 10):
        cfg = ("WILL", f"wyjście po {H} sesjach")
        for side, sig in ((1, lng), (-1, sht)):
            busy = -1
            for i in np.flatnonzero(sig):
                if i < 30 or i <= busy or i + 1 >= len(sig):
                    continue
                e = A["_c"][i]
                k, x = trade(A, i, side, e, max_h=H, same_bar=False)
                record(out, A, t, cfg, i, k, side, e, x)
                busy = k


def wmax_fills(d, A):
    el, eh, et = d["e3l"].shift(1).values, d["e3h"].shift(1).values, d["e26"].shift(1).values
    o, h, l = A["_o"], A["_h"], A["_l"]
    up = (el > et) & (eh > et)
    dn = (el < et) & (eh < et)
    fl = [(i, min(o[i], el[i])) for i in np.flatnonzero(up & (l <= el)) if i >= 60]
    fs = [(i, max(o[i], eh[i])) for i in np.flatnonzero(dn & (h >= eh)) if i >= 60]
    return fl, fs


def s_will_max(t, d, A, out):
    fl, fs = wmax_fills(d, A)
    for H in (1, 3, 5, 10):
        cfg = ("WILL MAX", f"wyjście po {H} sesjach")
        for side, fills in ((1, fl), (-1, fs)):
            busy = -1
            for j, e in fills:
                if j <= busy:
                    continue
                k, x = trade(A, j, side, e, max_h=H, same_bar=False)
                record(out, A, t, cfg, j, k, side, e, x)
                busy = k


def s_kanal(t, d, A, out):
    fl, fs = wmax_fills(d, A)
    o, h, l, c = A["_o"], A["_h"], A["_l"], A["_c"]
    ehp, elp = d["e3h"].shift(1).values, d["e3l"].shift(1).values
    e26 = d["e26"].values
    n = len(c)
    for var in ("A_cel", "B_cel_10sw", "C_cel_trend"):
        cfg = ("KANAŁ", var)
        mh = 10 if var == "B_cel_10sw" else 60
        for side, fills in ((1, fl), (-1, fs)):
            busy = -1
            for j, e in fills:
                if j <= busy:
                    continue
                k, x = None, None
                for kk in range(j + 1, min(j + mh, n - 1) + 1):
                    if side == 1 and h[kk] >= ehp[kk]:
                        k, x = kk, max(o[kk], ehp[kk])
                        break
                    if side == -1 and l[kk] <= elp[kk]:
                        k, x = kk, min(o[kk], elp[kk])
                        break
                    if var == "C_cel_trend" and ((side == 1 and c[kk] < e26[kk]) or (side == -1 and c[kk] > e26[kk])):
                        k, x = kk, c[kk]
                        break
                if k is None:
                    k = min(j + mh, n - 1)
                    x = c[k]
                record(out, A, t, cfg, j, k, side, e, x)
                busy = k


def s_vrf(t, d_raw, A, out):
    v = vrf_detect(d_raw[["Open", "High", "Low", "Close", "Volume"]], "prev")
    sig = v["signal"].values
    o, h, l = A["_o"], A["_h"], A["_l"]
    n = len(o)
    for i in np.flatnonzero(sig != 0):
        side = int(sig[i])
        sl = l[i] if side == 1 else h[i]
        # NEXT
        if i + 1 < n:
            e = o[i + 1]
            if (e - sl) * side > 0:
                risk = abs(e - sl)
                for ex in ("1R", "2R", "3R", "czas 5", "czas 10", "czas 15"):
                    tp = e + side * int(ex[0]) * risk if ex.endswith("R") else None
                    mh = int(ex.split()[1]) if ex.startswith("czas") else 10
                    k, x = trade(A, i + 1, side, e, sl, tp, mh)
                    record(out, A, t, ("VRF", f"NEXT | {ex}"), i + 1, k, side, e, x, sl)
        # POTW
        trig = h[i] if side == 1 else l[i]
        for kk in range(i + 1, min(i + 1 + C.CONFIRM_BARS, n)):
            if (side == 1 and h[kk] > trig) or (side == -1 and l[kk] < trig):
                e = max(o[kk], trig) if side == 1 else min(o[kk], trig)
                risk = abs(e - sl)
                for ex in ("1R", "2R", "3R", "czas 5", "czas 10", "czas 15"):
                    tp = e + side * int(ex[0]) * risk if ex.endswith("R") else None
                    mh = int(ex.split()[1]) if ex.startswith("czas") else 10
                    k, x = trade(A, kk, side, e, sl, tp, mh)
                    record(out, A, t, ("VRF", f"POTW | {ex}"), kk, k, side, e, x, sl)
                break
            if (side == 1 and l[kk] < sl) or (side == -1 and h[kk] > sl):
                break


def s_vsa(t, d, A, out):
    v, c, h, l = d["Volume"], d["Close"], d["High"], d["Low"]
    sp = h - l
    rs = sp / sp.rolling(20).mean()
    rv = v / v.rolling(20).mean()
    cl = (c - l) / sp
    upb, dnb = c > c.shift(1), c < c.shift(1)
    sma = c.rolling(50).mean()
    tu, td = c > sma, c < sma
    v2 = (v < v.shift(1)) & (v < v.shift(2))
    S = {
        ("NS", 1): tu & dnb & (rs < 0.8) & v2,
        ("TEST", 1): tu & (l < l.shift(1)) & (cl > 0.5) & (rv < 0.8) & (rs < 1.0),
        ("SV", 1): td & dnb & (rv > 2.0) & (cl > 0.4),
        ("SC", 1): td & (rs > 1.5) & (rv > 2.5) & (cl > 0.5) & (l < l.rolling(20).min().shift(1)),
        ("ND", -1): td & upb & (rs < 0.8) & v2,
        ("UT", -1): (h > h.shift(1)) & (cl < 0.33) & (rv > 1.5) & (rs > 1.2),
        ("BC", -1): tu & (rs > 1.5) & (rv > 2.5) & (cl < 0.5) & (h > h.rolling(20).max().shift(1)),
    }
    n = len(c)
    for (name, side), sig in S.items():
        idx = np.flatnonzero(sig.fillna(False).values)
        for H in (1, 3, 5, 10):
            cfg = ("VSA", f"{name} | wyjście po {H} sesjach")
            busy = -1
            for i in idx:
                j = i + 1
                if i < 60 or j >= n or j <= busy:
                    continue
                e = A["_o"][j]
                k, x = trade(A, j, side, e, max_h=H)
                record(out, A, t, cfg, j, k, side, e, x)
                busy = k


def s_wyprzedanie(t, d, A, out):
    c, r14 = d["Close"], d["rsi14"]
    E = {"CCI": d["cci"] < -200, "BB": c < d["bb_lo"], "RSI30": (r14 > 30) & (r14.shift() <= 30),
         "RSI2": d["rsi2"] < 10}
    E["JEDEN"] = E["CCI"] | E["BB"] | E["RSI30"]
    low20 = d["Low"] <= d["Low"].rolling(20).min()
    E["DWA"] = (E["CCI"].astype(int) + E["BB"].astype(int) + E["RSI30"].astype(int) + low20.astype(int)) >= 2
    F = {"brak": pd.Series(True, index=d.index), "SMA200": c > d["sma200"], "W1": d["w1"] == 1}
    atr, s5, cl = d["atr"].values, d["sma5"].values, A["_c"]
    n = len(cl)
    for (wej, es), (fn, fs) in product(E.items(), F.items()):
        idx = np.flatnonzero((es & fs).fillna(False).values)
        for sl_a, H, ex5 in product((None, 2.0, 3.0), (5, 10), (False, True)):
            cfg = ("WYPRZEDANIE", f"{wej} | filtr {fn} | SL {sl_a or 'brak'} | H {H} | wyjście>SMA5 {'tak' if ex5 else 'nie'}")
            busy = -1
            for i in idx:
                j = i + 1
                if i < 210 or j >= n or j <= busy:
                    continue
                e = A["_o"][j]
                sl = e - sl_a * atr[i] if sl_a else None
                ex = (lambda k: cl[k] > s5[k]) if ex5 else None
                k, x = trade(A, j, 1, e, sl, None, H, ex)
                record(out, A, t, cfg, j, k, 1, e, x, sl)
                busy = k


UNIVERSES = {
    "USA": (C.USA, 0.10),
    "SP100": (C.SP100, 0.10),
    "WIG20": (C.GPW, 0.25),
    "MWIG40": ([f"{t}.WA" for t in C.MWIG40], 0.25),
}
# zwycięzca z testu na 50 spółkach z USA (XI 2026)
WINNER = ("WYPRZEDANIE", "LONG", "CCI | filtr W1 | SL 2.0 | H 10 | wyjście>SMA5 tak")

STRATS = [s_ema, s_ema_opt, s_will, s_will_max, s_kanal, s_vsa, s_wyprzedanie]


# ============================================================ statystyki
def drift_table(frames):
    """Średni dzienny zwrot spółki osobno w TRAIN i TEST (do liczenia przewagi nad dryfem)."""
    rows = {}
    for t, d in frames.items():
        r = d["Close"].pct_change() * 100
        rows[(t, "TRAIN")] = r[d.index.year <= SPLIT_YEAR].mean()
        rows[(t, "TEST")] = r[d.index.year > SPLIT_YEAR].mean()
    return rows


def stats(g):
    r = g["zwrot_%"]
    wins, losses = r[r > 0], r[r <= 0]
    pf = wins.sum() / abs(losses.sum()) if losses.sum() != 0 else np.inf
    ex = g["przewaga_%"]
    t_stat = ex.mean() / (ex.std(ddof=1) / np.sqrt(len(ex))) if len(ex) > 2 and ex.std() > 0 else np.nan
    return pd.Series({"n": len(r), "trafność_%": round(len(wins) / len(r) * 100, 1),
                      "śr_zwrot_%": round(r.mean(), 3), "PF": round(pf, 2),
                      "przewaga_%": round(ex.mean(), 3), "t": round(t_stat, 1),
                      "śr_sesji": round(g["sesji"].mean(), 1),
                      "przewaga_na_sesję_%": round(ex.mean() / g["sesji"].mean(), 3)})


def main():
    global KOSZT_PCT
    label = (sys.argv[1] if len(sys.argv) > 1 else "USA").upper()
    tickers, KOSZT_PCT = UNIVERSES[label]
    OUT.mkdir(exist_ok=True)
    raw = download(tickers, C.BT_PERIOD, auto_adjust=True)
    drift = drift_table(raw)
    out = []
    for t, df in raw.items():
        if len(df) < 400:
            continue
        d = indicators(df)
        A = arrays(d)
        for f in STRATS:
            f(t, d, A, out)
        s_vrf(t, df, A, out)
        print(f"{t}: {len(out)} transakcji łącznie")
    tr = pd.DataFrame(out)
    tr["okres"] = np.where(tr["rok"] <= SPLIT_YEAR, "TRAIN", "TEST")
    side_sgn = np.where(tr["strona"] == "LONG", 1, -1)
    tr["dryf_%"] = [drift[(t, o)] for t, o in zip(tr["ticker"], tr["okres"])]
    tr["przewaga_%"] = tr["zwrot_%"] - side_sgn * tr["dryf_%"] * tr["sesji"]

    keys = ["strategia", "strona", "konfiguracja", "okres"]
    allst = tr.groupby(keys).apply(stats).reset_index()
    wide = allst.pivot_table(index=["strategia", "strona", "konfiguracja"], columns="okres").reset_index()
    wide.columns = [f"{a}_{b}" if b else a for a, b in wide.columns]
    wide.to_csv(OUT / f"konfiguracje_{label}.csv", index=False)

    # najlepsza konfiguracja w każdej strategii i stronie – wybór WYŁĄCZNIE na TRAIN
    best = []
    for (s, side), g in wide.groupby(["strategia", "strona"]):
        g = g[g["n_TRAIN"] >= MIN_TRAIN]
        if g.empty:
            continue
        b = g.sort_values("przewaga_na_sesję_%_TRAIN", ascending=False).iloc[0]
        best.append(b)
    best = pd.DataFrame(best)
    cols = ["strategia", "strona", "konfiguracja",
            "n_TRAIN", "trafność_%_TRAIN", "śr_zwrot_%_TRAIN", "PF_TRAIN", "przewaga_%_TRAIN",
            "n_TEST", "trafność_%_TEST", "śr_zwrot_%_TEST", "PF_TEST", "przewaga_%_TEST", "t_TEST",
            "śr_sesji_TEST", "przewaga_na_sesję_%_TEST"]
    best = best[cols].sort_values("przewaga_na_sesję_%_TEST", ascending=False)
    best.to_csv(OUT / f"najlepsze_{label}.csv", index=False)

    # transakcje najlepszych konfiguracji
    sel = tr.merge(best[["strategia", "strona", "konfiguracja"]], on=["strategia", "strona", "konfiguracja"])
    sel.to_csv(OUT / f"transakcje_najlepsze_{label}.csv", index=False)

    # roczne wyniki (TEST) najlepszych
    yearly = sel[sel.okres == "TEST"].groupby(["strategia", "strona", "rok"])["przewaga_%"].mean().unstack().round(2)

    # konfiguracje stabilne: przewaga > 0 w TRAIN i w TEST, min. 100 transakcji w każdym okresie
    stab = wide[(wide["n_TRAIN"] >= 100) & (wide["n_TEST"] >= 100)
                & (wide["przewaga_%_TRAIN"] > 0) & (wide["przewaga_%_TEST"] > 0)
                & (wide["t_TRAIN"] >= 2) & (wide["t_TEST"] >= 2)].copy()
    stab = stab.sort_values("przewaga_na_sesję_%_TEST", ascending=False)[cols].head(25)
    vrf_long = wide[(wide.strategia == "VRF") & (wide.strona == "LONG")][cols]
    win = wide[(wide.strategia == WINNER[0]) & (wide.strona == WINNER[1]) & (wide.konfiguracja == WINNER[2])][cols]
    wtr = tr[(tr.strategia == WINNER[0]) & (tr.strona == WINNER[1]) & (tr.konfiguracja == WINNER[2])]
    wyear = wtr.groupby("rok").agg(n=("zwrot_%", "size"), trafnosc=("zwrot_%", lambda r: round((r > 0).mean() * 100, 1)),
                                   sr_zwrot=("zwrot_%", "mean"), przewaga=("przewaga_%", "mean")).round(2)
    # stabilność sąsiednich ustawień: rodzina WYPRZEDANIE z CCI, wszystkie filtry/SL/H
    fam = wide[(wide.strategia == "WYPRZEDANIE") & wide.konfiguracja.str.startswith("CCI")][cols]
    fam = fam.sort_values("przewaga_%_TEST", ascending=False)

    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    pd.set_option("display.max_colwidth", 80)
    short = best.rename(columns=lambda x: x.replace("_TRAIN", "_TR").replace("_TEST", "_TE"))
    txt = (f"=== {label} | {raw.__len__()} spółek | {C.BT_PERIOD} | koszt {KOSZT_PCT}% | TRAIN <= {SPLIT_YEAR} < TEST ===\n"
           "Najlepsza konfiguracja każdej strategii (wybór na TRAIN), posortowane wg przewagi na sesję w TEST:\n"
           + short.to_string(index=False)
           + "\n\nPrzewaga nad dryfem w TEST wg lat (%, średnio na transakcję):\n" + yearly.to_string()
           + "\n\nKONFIGURACJE STABILNE (przewaga > 0 i t >= 2 w TRAIN i w TEST, n >= 100 w każdym):\n"
           + (stab.rename(columns=lambda x: x.replace("_TRAIN", "_TR").replace("_TEST", "_TE")).to_string(index=False) if len(stab) else "brak")
           + f"\n\nZWYCIĘZCA Z USA ({WINNER[2]}) na tym zbiorze:\n"
           + win.rename(columns=lambda x: x.replace("_TRAIN", "_TR").replace("_TEST", "_TE")).to_string(index=False)
           + "\n\nZwycięzca wg lat (cały okres):\n" + wyear.to_string()
           + "\n\nRodzina WYPRZEDANIE/CCI – wszystkie ustawienia, wg przewagi w TEST:\n"
           + fam.rename(columns=lambda x: x.replace("_TRAIN", "_TR").replace("_TEST", "_TE")).to_string(index=False)
           + "\n\nVRF LONG – wszystkie warianty:\n"
           + vrf_long.rename(columns=lambda x: x.replace("_TRAIN", "_TR").replace("_TEST", "_TE")).to_string(index=False))
    (OUT / f"strategie_{label}.txt").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
