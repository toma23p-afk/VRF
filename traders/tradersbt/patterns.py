"""Formacje świecowe jako strategie dla silnika engine.py (LONG; SHORT = short_version).

Każda formacja liczona jest w wersji wzrostowej. Wersja spadkowa to lustrzane odbicie
(strategies.short_version): młot <-> spadająca gwiazda, odwrócony młot <-> wisielec,
objęcie hossy <-> objęcie bessy, gwiazda poranna <-> wieczorna, przenikanie <-> zasłona
ciemnej chmury, trzech żołnierzy <-> trzy wrony, doji ważka <-> doji nagrobek.

Kontekst (filtr):
  odwrócenia – dołek formacji jest najniższym minimum z ostatnich 10 świec
               i RSI14 w trakcie formacji spadł poniżej 40 (dla SHORT: szczyt i RSI > 60),
  kontynuacje – zamknięcie nad SMA50 i SMA50 rośnie (dla SHORT: pod spadającą SMA50).
Wejście: otwarcie następnej świecy albo stop-buy nad maksimum formacji (pin bar,
doji, inside bar). Stop: minimum formacji - 0,1 x ATR14. Cel: 2R. Maks. 10 świec.
"""
import numpy as np
import pandas as pd
from .indicators import sma, atr, rsi
from .strategies import _n, _frame

TARGET_R = 2.0
MAX_HOLD = 10      # w świecach (przeliczane przez _n przy --periods scaled)


def _parts(df):
    o, h, l, c = df["Open"], df["High"], df["Low"], df["Close"]
    body = (c - o).abs()
    rng = (h - l).replace(0, np.nan)
    upper = h - np.maximum(o, c)
    lower = np.minimum(o, c) - l
    avg_body = body.rolling(_n(20)).mean().shift(1)
    return o, h, l, c, body, rng, upper, lower, avg_body


def _reversal_ctx(df, k):
    """Dołek formacji (k świec) = minimum z 10 świec i RSI14 < 40 w trakcie formacji."""
    l = df["Low"]
    pat_low = l.rolling(k).min()
    at_low = pat_low <= l.rolling(_n(10)).min()
    oversold = rsi(df["Close"], _n(14)).rolling(k).min() < 40
    return at_low & oversold


def _trend_ctx(df):
    c = df["Close"]
    s = sma(c, _n(50))
    return (c > s) & (s > s.shift(_n(10)))


def _signals(df, entry, k, entry_stop=None, score=None):
    """entry: bool; k: liczba świec formacji (stop pod ich minimum)."""
    a = atr(df, _n(14))
    stop = df["Low"].rolling(k).min() - 0.1 * a
    ref = df["Close"] if entry_stop is None else entry_stop
    s = _frame(df)
    s["entry"] = entry.fillna(False) & a.notna() & (ref > stop)
    if entry_stop is not None:
        s["entry_stop"] = entry_stop
    s["stop"] = stop
    s["target"] = ref + TARGET_R * (ref - stop)
    s["score"] = -rsi(df["Close"], _n(14))
    return s


# ---------- odwrócenia 2-3 świece ----------
def bullish_engulfing(df):
    """Objęcie hossy: spadkowa świeca, potem wzrostowa, której korpus obejmuje poprzedni."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    o1, c1 = o.shift(1), c.shift(1)
    e = (c1 < o1) & (c > o) & (o <= c1) & (c >= o1) & (body > body.shift(1))
    return _signals(df, e & _reversal_ctx(df, 2), 2)


def morning_star(df):
    """Gwiazda poranna: długa spadkowa, mały korpus, wzrostowa zamykająca się nad połową pierwszej."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    o2, c2, b2, b1 = o.shift(2), c.shift(2), body.shift(2), body.shift(1)
    e = ((c2 < o2) & (b2 > ab) & (b1 < 0.3 * b2) & (c > o)
         & (c > (o2 + c2) / 2))
    return _signals(df, e & _reversal_ctx(df, 3), 3)


def bullish_harami(df):
    """Harami hossy: długa spadkowa, potem mała wzrostowa w jej korpusie."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    o1, c1, b1 = o.shift(1), c.shift(1), body.shift(1)
    e = (c1 < o1) & (b1 > ab) & (c > o) & (o >= c1) & (c <= o1) & (body < 0.6 * b1)
    return _signals(df, e & _reversal_ctx(df, 2), 2)


def piercing(df):
    """Przenikanie: długa spadkowa, potem wzrostowa otwarta nie wyżej niż poprzednie
    zamknięcie i zamknięta powyżej połowy (ale poniżej otwarcia) poprzedniego korpusu."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    o1, c1, b1 = o.shift(1), c.shift(1), body.shift(1)
    e = ((c1 < o1) & (b1 > ab) & (c > o) & (o <= c1)
         & (c > (o1 + c1) / 2) & (c < o1))
    return _signals(df, e & _reversal_ctx(df, 2), 2)


# ---------- jednoświecowe ----------
def hammer(df):
    """Młot: dolny cień >= 2 x korpus, górny cień <= 0,3 x korpus+, korpus w górnej 1/3."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    e = ((lo >= 2 * body) & (up <= np.maximum(0.3 * body, 0.1 * rng))
         & (body > 0.05 * rng))
    return _signals(df, e & _reversal_ctx(df, 1), 1)


def inverted_hammer(df):
    """Odwrócony młot: górny cień >= 2 x korpus, mały dolny cień, na dołku.
    (Lustro: wisielec na szczycie.)"""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    e = ((up >= 2 * body) & (lo <= np.maximum(0.3 * body, 0.1 * rng))
         & (body > 0.05 * rng))
    return _signals(df, e & _reversal_ctx(df, 1), 1)


def dragonfly_doji(df):
    """Doji ważka: korpus <= 10% zakresu, dolny cień >= 60% zakresu. Wejście stop-buy nad maksimum.
    (Lustro: doji nagrobek.)"""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    e = (body <= 0.1 * rng) & (lo >= 0.6 * rng)
    return _signals(df, e & _reversal_ctx(df, 1), 1, entry_stop=h)


def doji(df):
    """Doji (korpus <= 10% zakresu) na dołku – wejście dopiero na wybiciu maksimum doji."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    e = body <= 0.1 * rng
    return _signals(df, e & _reversal_ctx(df, 1), 1, entry_stop=h)


# ---------- pin bar ----------
def pin_bar(df):
    """Pin bar: dolny cień >= 2/3 zakresu, zamknięcie w górnej 1/3, zakres > średni,
    minimum świecy niższe od minimów 10 poprzednich. Wejście stop-buy nad maksimum."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    avg_rng = (df["High"] - df["Low"]).rolling(_n(20)).mean().shift(1)
    e = (lo >= 2 / 3 * rng) & ((c - l) >= 2 / 3 * rng) & (rng > avg_rng)
    return _signals(df, e & _reversal_ctx(df, 1), 1, entry_stop=h)


# ---------- kontynuacje ----------
def three_soldiers(df):
    """Trzech białych żołnierzy w trendzie wzrostowym: 3 wzrostowe świece, każde zamknięcie
    wyżej, otwarcie w korpusie poprzedniej, zamknięcie w górnej 1/3 świecy."""
    o, h, l, c, body, rng, up, lo, ab = _parts(df)
    bull = (c > o) & ((c - l) >= 2 / 3 * rng) & (body > 0.5 * ab)
    e = (bull & bull.shift(1) & bull.shift(2)
         & (c > c.shift(1)) & (c.shift(1) > c.shift(2))
         & (o >= o.shift(1)) & (o <= c.shift(1))
         & (o.shift(1) >= o.shift(2)) & (o.shift(1) <= c.shift(2)))
    return _signals(df, e & _trend_ctx(df), 3)


def inside_bar_breakout(df):
    """Inside bar w trendzie: świeca w zakresie poprzedniej (matki). Stop-buy nad maksimum
    matki, stop pod jej minimum."""
    h, l = df["High"], df["Low"]
    e = (h < h.shift(1)) & (l > l.shift(1))
    return _signals(df, e & _trend_ctx(df), 2, entry_stop=h.shift(1))


for _f in (bullish_engulfing, morning_star, bullish_harami, piercing, hammer, inverted_hammer,
           dragonfly_doji, doji, pin_bar, three_soldiers, inside_bar_breakout):
    _f.meta = dict(max_hold=MAX_HOLD)

# nazwa: (funkcja, opcje) – short=True => liczona też wersja SHORT (lustrzana)
CANDLE_STRATEGIES = {
    "Objecie": (bullish_engulfing, dict(short=True)),
    "Gwiazda": (morning_star, dict(short=True)),
    "Harami": (bullish_harami, dict(short=True)),
    "Przenikanie": (piercing, dict(short=True)),
    "Mlot": (hammer, dict(short=True)),
    "OdwroconyMlot": (inverted_hammer, dict(short=True)),
    "DojiWazka": (dragonfly_doji, dict(short=True)),
    "Doji": (doji, dict(short=True)),
    "PinBar": (pin_bar, dict(short=True)),
    "TrzechZolnierzy": (three_soldiers, dict(short=True)),
    "InsideBar": (inside_bar_breakout, dict(short=True)),
}
