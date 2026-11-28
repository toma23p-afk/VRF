"""Wyniki agentów wstecz, rok po roku – dokładnie reguły, na których działają agenci.

  WYPRZEDANIE USA    S&P 100: CCI(20) < -200 + trend W1, wejście na otwarciu, SL 3 ATR, wyjście nad SMA5 / 10 sesji
  WYPRZEDANIE GPW    mWIG40: CCI jak wyżej (pierwszeństwo) + RSI(2) < 10 nad SMA200, bez SL, wyjście nad SMA5 / 10 sesji
  VRF GPW / VRF USA  WIG20 / USA 50: VRF LONG, wejście po potwierdzeniu (POTW), SL za świecą sygnałową, cel 3R,
                     wyjście czasowe po 10 sesjach
Na spółce maks. jedna pozycja naraz. Koszt: USA 0,10%, GPW 0,25% na transakcję (wejście + wyjście).

Dwa sposoby liczenia:
  1. stała kwota 10 000 na każdą transakcję – suma zysków w roku (bez ograniczenia liczby pozycji),
  2. portfel 100 000: każda pozycja = 10% bieżącego kapitału, maks. 10 pozycji naraz
     (sygnał pomijany, gdy brak wolnego miejsca) – zwrot roczny portfela.
Odniesienie: kup i trzymaj wszystkie spółki zbioru po równo (średni zwrot roczny).

UWAGA: część ustawień (SL 3 ATR, RSI2 na mWIG40, wybór zbiorów) wybrano znając lata 2022+,
więc wyniki z tych lat są częściowo „w próbie” – realnie mogą być niższe.

Użycie:  python agenci_wstecz.py
"""
from pathlib import Path

import numpy as np
import pandas as pd

import config as C
from usa_strategie import indicators, arrays, trade
from vrf_core import detect as vrf_detect, download

OUT = Path(__file__).parent / "results"
STAKE = 10_000
START_CAP = 100_000
POS_FRAC = 0.10
MAX_POS = 10


def wyprzedanie_trades(frames, cost, rules):
    out = []
    for t, df in frames.items():
        if len(df) < 260:
            continue
        d = indicators(df)
        A = arrays(d)
        cci_ok = ((d["cci"] < -200) & (d["w1"] == 1)).values
        rsi_ok = ((d["rsi2"] < 10) & (d["Close"] > d["sma200"])).values
        atr, s5, cl = d["atr"].values, d["sma5"].values, A["_c"]
        n = len(cl)
        busy = -1
        for i in range(210, n - 1):
            if i < busy:   # nowy sygnał najwcześniej w dniu wyjścia (jak w agencie)
                continue
            rule = "CCI" if ("CCI" in rules and cci_ok[i]) else ("RSI2" if ("RSI2" in rules and rsi_ok[i]) else None)
            if rule is None or np.isnan(atr[i]):
                continue
            j = i + 1
            e = A["_o"][j]
            sl = e - 3.0 * atr[i] if rule == "CCI" else None
            k, x = trade(A, j, 1, e, sl, None, 10, lambda kk: cl[kk] > s5[kk])
            out.append({"ticker": t, "regula": rule, "wejscie": d.index[j], "wyjscie": d.index[k],
                        "zwrot_%": (x / e - 1) * 100 - cost})
            busy = k
    return pd.DataFrame(out)


def vrf_trades(frames, cost):
    out = []
    for t, df in frames.items():
        if len(df) < 100:
            continue
        v = vrf_detect(df[["Open", "High", "Low", "Close", "Volume"]], "prev")
        A = arrays(v)
        sig = v["signal"].values
        o, h, l = A["_o"], A["_h"], A["_l"]
        n = len(o)
        busy = -1
        for i in np.flatnonzero(sig == 1):
            if i < busy:
                continue
            sl, trig = l[i], h[i]
            for kk in range(i + 1, min(i + 1 + C.CONFIRM_BARS, n)):
                if h[kk] > trig:
                    e = max(o[kk], trig)
                    risk = e - sl
                    if risk <= 0:
                        break
                    k, x = trade(A, kk, 1, e, sl, e + 3 * risk, 10)
                    out.append({"ticker": t, "regula": "POTW 3R", "wejscie": v.index[kk], "wyjscie": v.index[k],
                                "zwrot_%": (x / e - 1) * 100 - cost})
                    busy = k
                    break
                if l[kk] < sl:
                    break
    return pd.DataFrame(out)


def portfolio(tr):
    """Portfel: 10% kapitału na pozycję, maks. 10 pozycji. Zwraca kapitał na koniec każdego roku."""
    if tr.empty:
        return pd.Series(dtype=float)
    tr = tr.sort_values("wejscie").reset_index(drop=True)
    cash, open_pos, equity_by_year = START_CAP, [], {}
    events = sorted(set(tr["wejscie"]) | set(tr["wyjscie"]))
    by_entry = tr.groupby("wejscie")
    last_year = None
    for day in events:
        # zamknięcia
        still = []
        for p in open_pos:
            if p["wyjscie"] <= day:
                cash += p["kwota"] * (1 + p["zwrot_%"] / 100)
            else:
                still.append(p)
        open_pos = still
        eq = cash + sum(p["kwota"] for p in open_pos)
        if last_year is not None and day.year != last_year:
            equity_by_year[last_year] = eq
        last_year = day.year
        # otwarcia
        if day in by_entry.groups:
            for _, r in by_entry.get_group(day).iterrows():
                if len(open_pos) >= MAX_POS:
                    break
                kwota = min(POS_FRAC * eq, cash)
                if kwota <= 0:
                    break
                cash -= kwota
                open_pos.append({"kwota": kwota, "wyjscie": r["wyjscie"], "zwrot_%": r["zwrot_%"]})
    equity_by_year[last_year] = cash + sum(p["kwota"] * (1 + p["zwrot_%"] / 100) for p in open_pos)
    return pd.Series(equity_by_year)


def buy_hold(frames):
    rets = []
    for t, df in frames.items():
        y = df["Close"].resample("YE").last()
        r = y.pct_change() * 100
        first = df["Close"].iloc[0]
        r.iloc[0] = (y.iloc[0] / first - 1) * 100
        r.index = r.index.year
        rets.append(r.rename(t))
    return pd.concat(rets, axis=1).mean(axis=1)


def report(label, tr, frames):
    if tr.empty:
        return f"=== {label} ===\nbrak transakcji"
    tr = tr.copy()
    tr["rok"] = pd.to_datetime(tr["wejscie"]).dt.year
    tr["zysk_stala_kwota"] = STAKE * tr["zwrot_%"] / 100
    g = tr.groupby("rok")
    tab = pd.DataFrame({
        "transakcji": g.size(),
        "trafność_%": g["zwrot_%"].apply(lambda r: (r > 0).mean() * 100).round(1),
        "śr_zwrot_%": g["zwrot_%"].mean().round(2),
        "zysk_przy_10k_na_transakcję": g["zysk_stala_kwota"].sum().round(0),
    })
    eq = portfolio(tr)
    prev = pd.Series([START_CAP] + list(eq.values[:-1]), index=eq.index)
    tab["portfel_zwrot_%"] = ((eq / prev - 1) * 100).round(1)
    tab["portfel_kapitał"] = eq.round(0)
    tab["kup_i_trzymaj_%"] = buy_hold(frames).reindex(tab.index).round(1)
    tot = pd.DataFrame({"transakcji": [len(tr)], "trafność_%": [round((tr["zwrot_%"] > 0).mean() * 100, 1)],
                        "śr_zwrot_%": [round(tr["zwrot_%"].mean(), 2)],
                        "zysk_przy_10k_na_transakcję": [round(tr["zysk_stala_kwota"].sum())],
                        "portfel_zwrot_%": [round((eq.iloc[-1] / START_CAP - 1) * 100, 1)],
                        "portfel_kapitał": [round(eq.iloc[-1])], "kup_i_trzymaj_%": [np.nan]}, index=["RAZEM"])
    tab = pd.concat([tab, tot])
    by_rule = ""
    if tr["regula"].nunique() > 1:
        by_rule = "\n" + tr.groupby(["rok", "regula"]).size().unstack(fill_value=0).to_string()
    tr.to_csv(OUT / f"wstecz_{label.replace(' ', '_')}.csv", index=False)
    return f"=== {label} ===\n" + tab.to_string() + by_rule


def main():
    OUT.mkdir(exist_ok=True)
    pd.set_option("display.width", 220)
    sp = download(C.SP100, C.BT_PERIOD, auto_adjust=True)
    mw = download([f"{t}.WA" for t in C.MWIG40], C.BT_PERIOD, auto_adjust=True)
    w20 = download(C.GPW, C.BT_PERIOD, auto_adjust=True)
    us50 = {t: sp[t] for t in C.USA if t in sp}
    us50.update(download([t for t in C.USA if t not in sp], C.BT_PERIOD, auto_adjust=True))
    parts = [
        report("WYPRZEDANIE USA (S&P 100, CCI)", wyprzedanie_trades(sp, 0.10, ["CCI"]), sp),
        report("WYPRZEDANIE GPW (mWIG40, CCI + RSI2)", wyprzedanie_trades(mw, 0.25, ["CCI", "RSI2"]), mw),
        report("VRF GPW (WIG20, LONG POTW 3R)", vrf_trades(w20, 0.25), w20),
        report("VRF USA (USA 50, LONG POTW 3R)", vrf_trades(us50, 0.10), us50),
    ]
    txt = (f"Portfel: start {START_CAP:,}, pozycja {POS_FRAC:.0%} kapitału, maks. {MAX_POS} pozycji. "
           f"Stała kwota: {STAKE:,} na transakcję. Rok = rok wejścia.\n\n" + "\n\n".join(parts))
    (OUT / "strategie_agenci_wstecz.txt").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
