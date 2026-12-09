"""Strategie inspirowane metodami znanych traderów.

To są publicznie opisane, uproszczone i skwantyfikowane wersje reguł –
nie oryginalne (często nieujawnione) systemy tych osób.
Każda funkcja: df (OHLCV jednego tickera) -> DataFrame sygnałów (patrz engine.py).
"""
import numpy as np
import pandas as pd
from .indicators import sma, ema, atr, adx, williams_r

# Liczba świec na jedną sesję dzienną, przez którą mnożone są okresy wskaźników.
# 1.0 = parametry jak na świecach dziennych (domyślnie). Ustawiane przez set_bar_scale():
# dla świec 4H z --periods scaled np. 2 (GPW, USA) albo 6 (FX, krypto), żeby SMA50 nadal
# oznaczała ~50 sesji, a maksimum 52 tyg. – rok. Z --periods same okresy liczone są w świecach.
BAR_SCALE = 1.0


def set_bar_scale(k):
    global BAR_SCALE
    BAR_SCALE = float(k)


def _n(x):
    """Okres podany w sesjach -> liczba świec przy bieżącej skali."""
    return max(1, int(round(x * BAR_SCALE)))


def _frame(df):
    return pd.DataFrame(index=df.index)


def _vol_ok(v, mult):
    """Potwierdzenie wolumenem; dla aktywów bez wolumenu (FX, część indeksów) pomijane."""
    avg = sma(v, _n(50)).shift(1)
    return (v > mult * avg) | (avg.fillna(0) <= 0)


def _mom(df, n=126):
    # wersja odporna na znak – działa też na zanegowanych cenach (short_version)
    c0 = df["Close"].shift(_n(n))
    return (df["Close"] - c0) / c0.abs()


def minervini_sepa(df, base_len=15, max_base_depth=0.12, vol_mult=1.5,
                   max_stop=0.08, target_pct=None):
    """Mark Minervini – Trend Template + wybicie z ciasnej konsolidacji (VCP).
    Trend Template: C>SMA50>SMA150>SMA200, SMA200 rośnie od miesiąca,
    C >= 1,3 x minimum 52 tyg., C w granicach 25% od maksimum 52 tyg.
    Wejście: zamknięcie nad szczytem bazy przy wolumenie > 1,5 x średnia 50.
    Stop: dołek bazy, nie dalej niż 8% (u Minerviniego maks. 7-8%).
    Wyjście: zamknięcie poniżej SMA50."""
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    s50, s150, s200 = sma(c, _n(50)), sma(c, _n(150)), sma(c, _n(200))
    lo52, hi52 = l.rolling(_n(252)).min(), h.rolling(_n(252)).max()
    template = ((c > s50) & (s50 > s150) & (s150 > s200) & (s200 > s200.shift(_n(21)))
                & (c >= 1.3 * lo52) & (c >= 0.75 * hi52))
    base_hi = h.rolling(_n(base_len)).max().shift(1)
    base_lo = l.rolling(_n(base_len)).min().shift(1)
    tight = (base_hi - base_lo) / base_hi < max_base_depth
    vol_ok = _vol_ok(v, vol_mult)
    s = _frame(df)
    s["entry"] = template & tight & (c > base_hi) & vol_ok
    s["stop"] = np.maximum(base_lo, c * (1 - max_stop))
    s["target"] = c * (1 + target_pct) if target_pct else np.nan
    s["exit"] = c < s50
    s["score"] = _mom(df)
    return s


def oneil_canslim(df, vol_mult=1.4, stop_pct=0.08, target_pct=0.25):
    """William O'Neil – technika CAN SLIM: wybicie na nowe maksimum 52 tyg.
    na wolumenie min. +40% powyżej średniej, zamknięcie w górnej połowie świecy.
    Zasady wyjścia: stop -8% (twarda reguła O'Neila), realizacja zysku +20-25%,
    wyjście przy zamknięciu poniżej SMA50."""
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    prior_hi = h.rolling(_n(252)).max().shift(1)
    s = _frame(df)
    s["entry"] = ((c > prior_hi) & _vol_ok(v, vol_mult)
                  & ((c - l) / (h - l).replace(0, np.nan) > 0.5) & (c > sma(c, _n(200))))
    s["stop_dist"] = c * stop_pct
    s["target"] = c * (1 + target_pct)
    s["exit"] = c < sma(c, _n(50))
    s["score"] = _mom(df)
    return s


def turtle_seykota(df, entry_n=55, exit_n=20, atr_n=20, stop_atr=2.0):
    """Ed Seykota / Turtle System 2 (Dennis) – trend following, tylko LONG.
    Stop-buy nad 55-dniowym maksimum, stop początkowy 2N (N = ATR20),
    wyjście przy przebiciu 20-dniowego minimum (trailing)."""
    h, l = df["High"], df["Low"]
    n = atr(df, _n(atr_n))
    lvl = h.rolling(_n(entry_n)).max()
    s = _frame(df)
    s["entry"] = lvl.notna() & n.notna()
    s["entry_stop"] = lvl
    s["stop"] = lvl - stop_atr * n
    s["trail"] = l.rolling(_n(exit_n)).min()
    s["score"] = _mom(df)
    return s


def ptj_200(df, stop_atr=3.0):
    """Paul Tudor Jones – „nic dobrego nie dzieje się poniżej średniej 200-dniowej”.
    Pozycja LONG tylko powyżej SMA200, wyjście przy zamknięciu poniżej.
    Ranking wejść wg 6-miesięcznego momentum, stop awaryjny 3 x ATR."""
    c = df["Close"]
    s200 = sma(c, _n(200))
    s = _frame(df)
    s["entry"] = (c > s200) & (s200 > s200.shift(_n(20)))
    s["stop_dist"] = stop_atr * atr(df, _n(20))
    s["exit"] = c < s200
    s["score"] = _mom(df)
    return s


def williams_vol_breakout(df, k=0.6, wr_n=10, wr_level=-80, stop_mult=1.0):
    """Larry Williams – wybicie zmienności: stop-buy = Open + k x zakres wczoraj,
    tylko w trendzie wzrostowym (C > SMA50) i po korekcie (%R < -80 w ostatnich 3 dniach).
    Stop = 1 x wczorajszy zakres poniżej wejścia, wyjście na pierwszym
    zyskownym otwarciu (bailout Williamsa) lub po 5 sesjach."""
    c = df["Close"]
    rng = df["High"] - df["Low"]
    wr = williams_r(df, _n(wr_n))
    s = _frame(df)
    s["entry"] = (c > sma(c, _n(50))) & (wr.rolling(_n(3)).min() < wr_level)
    s["entry_offset"] = k * rng
    s["stop_dist"] = stop_mult * rng
    s["score"] = -wr
    return s


williams_vol_breakout.meta = dict(max_hold=5, bailout=True)


def raschke_holy_grail(df, adx_min=30, ema_n=20, max_bars=10):
    """Linda Raschke – „Holy Grail”: silny trend (ADX14 > 30 i rośnie, +DI > -DI),
    korekta do EMA20 (Low dotyka EMA). Stop-buy nad maksimum świecy dotknięcia,
    stop pod jej minimum, cel = ostatnie 20-dniowe maksimum, maks. 10 sesji."""
    h, l = df["High"], df["Low"]
    e = ema(df["Close"], _n(ema_n))
    a, pdi, mdi = adx(df, _n(14))
    s = _frame(df)
    s["entry"] = (a > adx_min) & (a > a.shift(_n(3))) & (pdi > mdi) & (l <= e) & (h > e)
    s["entry_stop"] = h
    s["stop"] = l
    s["target"] = h.rolling(_n(20)).max()
    s["score"] = a
    # cel musi być powyżej wejścia, inaczej brak sensu transakcji
    es = s["entry_stop"]
    bad = s["target"] <= es + 0.005 * es.abs()
    s.loc[bad, "target"] = (es + 0.05 * es.abs())[bad]
    return s


raschke_holy_grail.meta = dict(max_hold=10)


def user_ema_9_26(df):
    """Punkt odniesienia: Twoja reguła EMA9/EMA26 – LONG gdy EMA9 > EMA26,
    wejście przy dotknięciu EMA26, wyjście gdy EMA9 < EMA26."""
    c, l = df["Close"], df["Low"]
    e9, e26 = ema(c, _n(9)), ema(c, _n(26))
    s = _frame(df)
    s["entry"] = (e9 > e26) & (l <= e26) & (c > e26)
    s["stop_dist"] = 2 * atr(df, _n(20))
    s["exit"] = e9 < e26
    s["score"] = _mom(df)
    return s


def short_version(fn):
    """Lustrzana wersja SHORT: reguły LONG liczone na zanegowanych cenach
    (High' = -Low, Low' = -High), a poziomy przeliczone z powrotem na ceny rzeczywiste.
    Średnie, ATR, kanały Donchiana, ADX, %R są symetryczne, więc reguły są identyczne."""
    def wrapped(df):
        m = pd.DataFrame({"Open": -df["Open"], "High": -df["Low"], "Low": -df["High"],
                          "Close": -df["Close"], "Volume": df["Volume"]}, index=df.index)
        s = fn(m)
        for c in ("entry_stop", "stop", "target", "trail"):
            if c in s:
                s[c] = -s[c]
        return s
    wrapped.meta = getattr(fn, "meta", {})
    wrapped.__name__ = fn.__name__ + "_short"
    return wrapped


# short=True -> strategia ma wersję SHORT (włączaną dla aktywów innych niż akcje)
STRATEGIES = {
    "Minervini_SEPA": (minervini_sepa, dict(market_filter=True)),
    "ONeil_CANSLIM": (oneil_canslim, dict(market_filter=True)),
    "Turtle_Seykota": (turtle_seykota, dict(short=True)),
    "PTJ_200": (ptj_200, dict(short=True)),
    "Williams_VolBreakout": (williams_vol_breakout, dict(short=True)),
    "Raschke_HolyGrail": (raschke_holy_grail, dict(short=True)),
    "EMA_9_26_(Tomasz)": (user_ema_9_26, dict(short=True)),
}
