"""Backtest formacji świecowych na indeksach – same formacje, bez filtrów trendu.

Uruchomienie:  python run.py --start 2005-01-01 --split 2019-01-01 --out wyniki
               python run.py --universe synthetic        (test działania kodu)

Formacje (świeca dzienna, zamknięta; L = long, S = short):
  ENGULF   objęcie hossy/bessy: korpus obejmuje cały korpus poprzedniej świecy o przeciwnym kolorze
  HAMMER   młot (L) / spadająca gwiazda (S): cień >= 2x korpus, drugi cień <= 0,3x korpus
  PIN      pin bar: dolny (L) / górny (S) cień >= 2/3 zakresu świecy
  STAR     gwiazda poranna (L) / wieczorna (S): duża świeca, mały korpus (<30% śr.), świeca
           przeciwna zamykająca się za połową korpusu pierwszej
  INSIDE   inside bar: wybicie świecy-matki górą (L) lub dołem (S) – tylko wejście B
  SOLDIERS trzech białych żołnierzy (L) / trzy czarne wrony (S)
  DOJI     doji (korpus < 10% zakresu) na 20-sesyjnym minimum (L) / maksimum (S)

Wejścia:
  A  otwarcie następnej sesji
  B  zlecenie stop na wybicie high (L) / low (S) formacji, ważne 2 sesje
Stop zawsze za ekstremum formacji. Wyjścia: H1/H3/H5/H10 – zamknięcie N-tej sesji od wejścia
(stop aktywny), T2R – cel 2R albo stop, najpóźniej po 10 sesjach. SL i cel w tej samej świecy
=> liczony SL. Koszty jak w traders/ dla indeksów (0,03% + 0,03% poślizgu na stronę).

BAZA: każda świeca traktowana jak sygnał (stop za jej ekstremum) – punkt odniesienia w R.
Przewaga %: średni zwrot formacji bez stopu w kierunku sygnału po 5 sesjach minus średni
zwrot ze wszystkich dni danego indeksu w tym samym kierunku.
"""
import argparse
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "traders"))
from tradersbt import data as D  # noqa: E402

COST = 0.0003 + 0.0003           # na stronę: prowizja/spread + poślizg (jak traders/ dla indeksów)
HORIZONS = (1, 3, 5, 10)
EXCESS_H = 5
MIN_RISK_ATR = 0.2             # pomijamy wejścia ze stopem bliżej niż 0,2 x ATR14 (R bez sensu)
NAMES = {
    ("ENGULF", 1): "Objęcie hossy", ("ENGULF", -1): "Objęcie bessy",
    ("HAMMER", 1): "Młot", ("HAMMER", -1): "Spadająca gwiazda",
    ("PIN", 1): "Pin bar L", ("PIN", -1): "Pin bar S",
    ("STAR", 1): "Gwiazda poranna", ("STAR", -1): "Gwiazda wieczorna",
    ("INSIDE", 1): "Inside bar L", ("INSIDE", -1): "Inside bar S",
    ("SOLDIERS", 1): "3 białych żołnierzy", ("SOLDIERS", -1): "3 czarne wrony",
    ("DOJI", 1): "Doji na minimum", ("DOJI", -1): "Doji na maksimum",
    ("BAZA", 1): "BAZA L", ("BAZA", -1): "BAZA S",
}


# ---------------------------------------------------------------- wykrywanie formacji
def detect(df):
    """Zwraca listę sygnałów: (pattern, side, i, stop, trigger). side=0 => oba kierunki (inside)."""
    O, H, L, C = (df[c].to_numpy(float) for c in ("Open", "High", "Low", "Close"))
    n = len(df)
    body = np.abs(C - O)
    rng = H - L
    up = H - np.maximum(O, C)
    dn = np.minimum(O, C) - L
    avgb = pd.Series(body).rolling(20).mean().shift(1).to_numpy()
    bull, bear = C > O, C < O
    lo20 = pd.Series(L).rolling(20).min().to_numpy()
    hi20 = pd.Series(H).rolling(20).max().to_numpy()
    sig = []

    def add(name, mask, side, k):          # k = liczba świec formacji
        for i in np.flatnonzero(mask):
            if i < 20:
                continue
            lo, hi = L[i - k + 1:i + 1].min(), H[i - k + 1:i + 1].max()
            if side == 1:
                sig.append((name, 1, i, lo, hi))
            else:
                sig.append((name, -1, i, hi, lo))

    sh = lambda a, k: np.r_[np.full(k, np.nan if a.dtype.kind == "f" else False), a[:-k]]
    O1, C1, b1, bull1, bear1 = sh(O, 1), sh(C, 1), sh(body, 1), sh(bull, 1), sh(bear, 1)
    O2, C2, bull2, bear2 = sh(O, 2), sh(C, 2), sh(bull, 2), sh(bear, 2)
    b2, up1, up2, dn1, dn2 = sh(body, 2), sh(up, 1), sh(up, 2), sh(dn, 1), sh(dn, 2)
    avgb2 = sh(avgb, 2)
    with np.errstate(invalid="ignore"):
        # objęcie
        add("ENGULF", bear1 & bull & (O <= C1) & (C >= O1) & (body > b1), 1, 2)
        add("ENGULF", bull1 & bear & (O >= C1) & (C <= O1) & (body > b1), -1, 2)
        # młot / spadająca gwiazda
        add("HAMMER", (body > 0) & (dn >= 2 * body) & (up <= 0.3 * body), 1, 1)
        add("HAMMER", (body > 0) & (up >= 2 * body) & (dn <= 0.3 * body), -1, 1)
        # pin bar
        add("PIN", (rng > 0) & (dn >= 2 / 3 * rng), 1, 1)
        add("PIN", (rng > 0) & (up >= 2 / 3 * rng), -1, 1)
        # gwiazda poranna / wieczorna (świece i-2, i-1, i)
        small1 = sh(body, 1) < 0.3 * sh(avgb, 1)
        add("STAR", bear2 & (b2 > avgb2) & small1 & bull & (C > (O2 + C2) / 2), 1, 3)
        add("STAR", bull2 & (b2 > avgb2) & small1 & bear & (C < (O2 + C2) / 2), -1, 3)
        # trzech żołnierzy / trzy wrony
        big = body >= 0.5 * avgb
        big1, big2 = sh(big, 1), sh(big, 2)
        s = (bull & bull1 & bull2 & big & big1 & big2 & (C > C1) & (C1 > C2)
             & (O >= O1) & (O <= C1) & (O1 >= O2) & (O1 <= C2)
             & (up <= 0.3 * body) & (up1 <= 0.3 * b1) & (up2 <= 0.3 * b2))
        add("SOLDIERS", s, 1, 3)
        w = (bear & bear1 & bear2 & big & big1 & big2 & (C < C1) & (C1 < C2)
             & (O <= O1) & (O >= C1) & (O1 <= O2) & (O1 >= C2)
             & (dn <= 0.3 * body) & (dn1 <= 0.3 * b1) & (dn2 <= 0.3 * b2))
        add("SOLDIERS", w, -1, 3)
        # doji na ekstremum
        doji = (rng > 0) & (body < 0.1 * rng)
        add("DOJI", doji & (L <= lo20), 1, 1)
        add("DOJI", doji & (H >= hi20), -1, 1)
        # inside bar – oba kierunki, rozstrzyga wybicie świecy-matki
        H1_, L1_ = sh(H, 1), sh(L, 1)
        for i in np.flatnonzero((H < H1_) & (L > L1_)):
            if i >= 20:
                sig.append(("INSIDE", 0, i, (L[i - 1], H[i - 1]), None))
    return sig


# ---------------------------------------------------------------- symulacja jednej transakcji
def walk(H_, L_, O_, C_, e, side, entry, stop, n):
    """Od świecy wejścia e: wyniki (cena wyjścia) dla H1..H10 i T2R. Stop aktywny."""
    risk = (entry - stop) * side
    tgt = entry + side * 2 * risk
    res = {}
    stopped = None
    t2r = None
    last = min(e + max(HORIZONS), n) - 1
    for j in range(e, last + 1):
        if stopped is None:
            hit_stop = (L_[j] <= stop) if side == 1 else (H_[j] >= stop)
            if hit_stop:
                px = stop if j == e else (min(O_[j], stop) if side == 1 else max(O_[j], stop))
                stopped = px
                if t2r is None:
                    t2r = px
            elif t2r is None:
                hit_t = (H_[j] >= tgt) if side == 1 else (L_[j] <= tgt)
                if hit_t:
                    t2r = tgt if j == e else (max(O_[j], tgt) if side == 1 else min(O_[j], tgt))
        k = j - e + 1
        if k in HORIZONS:
            res[f"H{k}"] = stopped if stopped is not None else C_[j]
    if e + max(HORIZONS) - 1 > n - 1:          # za mało danych do końca – pomijamy
        return None
    res["T2R"] = t2r if t2r is not None else res["H10"]
    out = {}
    for k, px in res.items():
        pnl = (px - entry) * side - COST * (entry + px)
        out[k] = pnl / risk
    out["risk_pct"] = risk / entry
    return out


def raw_ret(C_, entry, e, side, h, n):
    """Zwrot bez stopu od ceny wejścia do zamknięcia h-tej sesji (od świecy wejścia)."""
    j = e + h - 1
    if j >= n:
        return np.nan
    return side * (C_[j] / entry - 1)


def simulate(df, signals, ticker):
    O, H, L, C = (df[c].to_numpy(float) for c in ("Open", "High", "Low", "Close"))
    n = len(df)
    idx = df.index
    tr = np.maximum(H - L, np.maximum(np.abs(H - np.r_[C[0], C[:-1]]), np.abs(L - np.r_[C[0], C[:-1]])))
    atr = pd.Series(tr).rolling(14).mean().to_numpy()
    rows = []
    for name, side, i, stop, trig in signals:
        # ---- wejście A: otwarcie następnej sesji
        if side != 0 and i + 1 < n:
            e = i + 1
            entry = O[e]
            if (entry - stop) * side >= MIN_RISK_ATR * atr[i]:
                r = walk(H, L, O, C, e, side, entry, stop, n)
                if r:
                    r.update(pattern=name, side=side, entry_type="A", date=idx[i], ticker=ticker,
                             raw=raw_ret(C, entry, e, side, EXCESS_H, n))
                    rows.append(r)
        # ---- wejście B: stop na wybicie formacji, ważne 2 sesje
        if side == 0:
            lo, hi = stop
            cands = [(1, hi, lo), (-1, lo, hi)]
        else:
            cands = [(side, trig, stop)]
        filled = None
        for j in range(i + 1, min(i + 3, n)):
            hits = [(s, t, st) for s, t, st in cands
                    if (H[j] >= t if s == 1 else L[j] <= t)]
            if len(hits) == 2:                  # inside bar: oba wybicia w jednej świecy – pomijamy
                break
            if hits:
                s, t, st = hits[0]
                entry = max(O[j], t) if s == 1 else min(O[j], t)
                filled = (s, j, entry, st)
                break
        if filled:
            s, j, entry, st = filled
            if (entry - st) * s >= MIN_RISK_ATR * atr[i]:
                r = walk(H, L, O, C, j, s, entry, st, n)
                if r:
                    r.update(pattern=name, side=s, entry_type="B", date=idx[i], ticker=ticker,
                             raw=raw_ret(C, entry, j, s, EXCESS_H, n))
                    rows.append(r)
    return rows


def baseline_signals(df):
    L, H = df["Low"].to_numpy(float), df["High"].to_numpy(float)
    out = []
    for i in range(20, len(df)):
        out.append(("BAZA", 1, i, L[i], H[i]))
        out.append(("BAZA", -1, i, H[i], L[i]))
    return out


# ---------------------------------------------------------------- statystyki
def max_dd(r):
    eq = np.cumsum(r)
    return float((np.maximum.accumulate(np.r_[0, eq])[1:] - eq).max()) if len(r) else 0.0


def stats(g, col):
    r = g.sort_values("date")[col].to_numpy()
    wins, losses = r[r > 0].sum(), -r[r < 0].sum()
    return dict(n=len(r), win=100 * (r > 0).mean(), avgR=r.mean(),
                PF=wins / losses if losses > 0 else np.inf, sumR=r.sum(), maxDD_R=max_dd(r))


def summarize(trades, base_raw, split):
    trades = trades.copy()
    trades["okres"] = np.where(trades["date"] < pd.Timestamp(split), "IS", "OOS")
    # przewaga %: zwrot formacji po EXCESS_H sesjach minus średnia dzienna baza danego indeksu/kierunku
    key = list(zip(trades["ticker"], trades["side"], trades["okres"], trades["entry_type"]))
    trades["excess"] = trades["raw"] - np.array([base_raw.get(k, np.nan) for k in key])
    out = []
    for (p, s, et, per), g in trades.groupby(["pattern", "side", "entry_type", "okres"]):
        for col in [f"H{h}" for h in HORIZONS] + ["T2R"]:
            st = stats(g, col)
            ex = g["excess"].dropna()
            t = ex.mean() / ex.std(ddof=1) * np.sqrt(len(ex)) if len(ex) > 2 and ex.std() > 0 else np.nan
            out.append(dict(formacja=NAMES[(p, s)], pattern=p, side=s, wejscie=et, okres=per,
                            wyjscie=col, **st, avg_risk_pct=100 * g["risk_pct"].mean(),
                            przewaga_pct=100 * ex.mean(), t_stat=t))
    return pd.DataFrame(out), trades


def per_ticker(trades, col="T2R"):
    rows = []
    for (p, s, et, tk), g in trades.groupby(["pattern", "side", "entry_type", "ticker"]):
        st = stats(g, col)
        rows.append(dict(formacja=NAMES[(p, s)], wejscie=et, ticker=tk, n=st["n"],
                         win=st["win"], avgR=st["avgR"], PF=st["PF"]))
    return pd.DataFrame(rows)


def md_table(df, cols, fmt):
    head = "| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n"
    body = ""
    for _, r in df.iterrows():
        body += "| " + " | ".join(fmt.get(c, "{}").format(r[c]) for c in cols) + " |\n"
    return head + body


def load_wig20(start):
    """Yahoo nie ma już WIG20.WA – próbujemy stooq, potem ETF Beta WIG20TR (od 2017)."""
    import io
    import requests
    try:
        txt = requests.get("https://stooq.pl/q/d/l/?s=wig20&i=d", timeout=30,
                           headers={"User-Agent": "Mozilla/5.0"}).text
        df = pd.read_csv(io.StringIO(txt))
        df = df.rename(columns={"Data": "Date", "Otwarcie": "Open", "Najwyzszy": "High",
                                "Najnizszy": "Low", "Zamkniecie": "Close"})
        df["Date"] = pd.to_datetime(df["Date"])
        df = df.set_index("Date")[["Open", "High", "Low", "Close"]].astype(float)
        df = df[df.index >= pd.Timestamp(start)]
        if len(df) > 300:
            print(f"  WIG20 ze stooq: {len(df)} sesji")
            return df
        print(f"  ! WIG20 stooq: brak danych ({txt[:80]!r})")
    except Exception as e:  # noqa
        print(f"  ! WIG20 stooq: {e}")
    d = D.load_yahoo(["ETFBW20TR.WA"], start=start)
    if d:
        print("  WIG20 zastąpiony ETF ETFBW20TR.WA")
        return d["ETFBW20TR.WA"]
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default="indices")
    ap.add_argument("--start", default="2005-01-01")
    ap.add_argument("--split", default="2019-01-01")
    ap.add_argument("--out", default="wyniki")
    a = ap.parse_args()

    if a.universe == "synthetic":
        data = D.synthetic(n_tickers=6, years=20)
        split = str(list(data.values())[0].index[len(list(data.values())[0]) * 2 // 3].date())
    else:
        tick = D.universe(a.universe)
        print(f"Pobieram {len(tick)} indeksów od {a.start}...")
        data = D.load_yahoo(tick, start=a.start)
        if a.universe == "indices" and "WIG20.WA" not in data:
            w = load_wig20(a.start)
            if w is not None:
                data["WIG20"] = w
        split = a.split
    print(f"Dane: {len(data)} instrumentów")
    os.makedirs(a.out, exist_ok=True)

    all_rows, base_rows = [], []
    for tk, df in data.items():
        df = df[["Open", "High", "Low", "Close"]].dropna()
        df = df[(df["High"] > df["Low"])]
        sig = detect(df)
        all_rows += simulate(df, sig, tk)
        base_rows += simulate(df, baseline_signals(df), tk)
        print(f"  {tk}: {len(df)} sesji ({df.index[0].date()}–{df.index[-1].date()}), {len(sig)} formacji")

    trades = pd.DataFrame(all_rows)
    base = pd.DataFrame(base_rows)
    base["okres"] = np.where(base["date"] < pd.Timestamp(split), "IS", "OOS")
    base_raw = base.groupby(["ticker", "side", "okres", "entry_type"])["raw"].mean().to_dict()

    summ, trades = summarize(pd.concat([trades, base], ignore_index=True), base_raw, split)
    summ.to_csv(os.path.join(a.out, "podsumowanie.csv"), index=False, sep=";", decimal=",")
    trades[trades["pattern"] != "BAZA"].to_csv(os.path.join(a.out, "transakcje.csv"),
                                               index=False, sep=";", decimal=",")
    pt = per_ticker(trades[trades["pattern"] != "BAZA"])
    pt.to_csv(os.path.join(a.out, "per_indeks_T2R.csv"), index=False, sep=";", decimal=",")

    # ---- skrót: T2R, IS vs OOS obok siebie
    rep = []
    for wej in ("A", "B"):
        s = summ[(summ["wyjscie"] == "T2R") & (summ["wejscie"] == wej)]
        piv = s.pivot_table(index=["formacja", "pattern", "side"], columns="okres",
                            values=["n", "win", "avgR", "PF", "przewaga_pct", "t_stat"])
        piv.columns = [f"{v}_{p}" for v, p in piv.columns]
        piv = piv.reset_index().sort_values(["pattern", "side"])
        rep.append((wej, piv))
        piv.to_csv(os.path.join(a.out, f"skrot_T2R_wejscie_{wej}.csv"), index=False, sep=";", decimal=",")

    cols = ["formacja", "n_IS", "win_IS", "avgR_IS", "PF_IS", "przewaga_pct_IS", "t_stat_IS",
            "n_OOS", "win_OOS", "avgR_OOS", "PF_OOS", "przewaga_pct_OOS", "t_stat_OOS"]
    f2 = "{:.2f}"
    fmt = {c: f2 for c in cols}
    fmt.update({"formacja": "{}", "n_IS": "{:.0f}", "n_OOS": "{:.0f}",
                "win_IS": "{:.0f}", "win_OOS": "{:.0f}", "przewaga_pct_IS": "{:+.2f}",
                "przewaga_pct_OOS": "{:+.2f}", "t_stat_IS": "{:+.1f}", "t_stat_OOS": "{:+.1f}"})
    md = (f"# Formacje świecowe – indeksy ({len(data)}), IS < {split} <= OOS\n\n"
          "Wyjście T2R (cel 2R / stop / max 10 sesji). Przewaga % = zwrot po 5 sesjach bez stopu "
          "minus średni zwrot BAZY (każda świeca jako sygnał) przy tym samym typie wejścia (t-stat zawyżony: sygnały na skorelowanych indeksach).\n")
    for wej, piv in rep:
        md += f"\n## Wejście {wej}\n\n" + md_table(piv[cols], cols, fmt)
    # ---- rozbicie na indeksy dla kandydatów (wejście B, T2R)
    tr = trades[trades["entry_type"] == "B"]
    for p, sd in (("INSIDE", 1), ("ENGULF", 1)):
        g = tr[(tr["pattern"] == p) & (tr["side"] == sd)]
        rows = []
        for tk, gt in g.groupby("ticker"):
            b = tr[(tr["pattern"] == "BAZA") & (tr["side"] == sd) & (tr["ticker"] == tk)]
            r = dict(indeks=tk.replace("^", ""))
            for per in ("IS", "OOS"):
                x = gt[gt["okres"] == per]
                if len(x):
                    st = stats(x, "T2R")
                    r.update({f"n_{per}": st["n"], f"avgR_{per}": st["avgR"], f"PF_{per}": st["PF"],
                              f"vsBAZA_{per}": st["avgR"] - b[b["okres"] == per]["T2R"].mean()})
                else:
                    r.update({f"n_{per}": 0, f"avgR_{per}": np.nan, f"PF_{per}": np.nan,
                              f"vsBAZA_{per}": np.nan})
            rows.append(r)
        t = pd.DataFrame(rows).sort_values("vsBAZA_OOS", ascending=False)
        t.to_csv(os.path.join(a.out, f"indeksy_{p}_L_B.csv"), index=False, sep=";", decimal=",")
        c2 = ["indeks", "n_IS", "avgR_IS", "PF_IS", "vsBAZA_IS", "n_OOS", "avgR_OOS", "PF_OOS", "vsBAZA_OOS"]
        f3 = {c: "{:+.2f}" for c in c2}
        f3.update({"indeks": "{}", "n_IS": "{:.0f}", "n_OOS": "{:.0f}", "PF_IS": "{:.2f}", "PF_OOS": "{:.2f}"})
        md += f"\n## Per indeks: {NAMES[(p, sd)]}, wejście B, T2R (vsBAZA = avgR minus avgR bazy L)\n\n"
        md += md_table(t, c2, f3)
    with open(os.path.join(a.out, "podsumowanie.md"), "w") as f:
        f.write(md)
    print(md)


if __name__ == "__main__":
    main()
