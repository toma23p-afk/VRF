"""Wykrywanie Wolumenowej Formacji Odwrócenia (VRF) – wspólne dla agenta i backtestu."""
import time as _time

import numpy as np
import pandas as pd
import yfinance as yf

import config as C


def add_indicators(df: pd.DataFrame, vol_mode: str | None = None) -> pd.DataFrame:
    vol_mode = vol_mode or C.VOL_MODE
    df = df.copy()
    df["ema_f"] = df["Close"].ewm(span=C.EMA_FAST, adjust=False).mean()
    df["ema_s"] = df["Close"].ewm(span=C.EMA_SLOW, adjust=False).mean()
    # średnia wolumenu z poprzednich sesji (bez bieżącej świecy) – używana też w trakcie sesji
    df["vol_sma_prev"] = df["Volume"].shift(1).rolling(C.VOL_SMA).mean()
    if vol_mode == "incl":
        # średnia z 20 ostatnich sesji łącznie z dniem sygnału
        df["vol_sma"] = df["Volume"].rolling(C.VOL_SMA).mean()
    else:
        df["vol_sma"] = df["vol_sma_prev"]
    df["vol_ratio"] = df["Volume"] / df["vol_sma"]
    rng = (df["High"] - df["Low"]).replace(0, np.nan)
    df["close_pos"] = (df["Close"] - df["Low"]) / rng
    df["prev_low_min"] = df["Low"].shift(1).rolling(C.EXTREME_LOOKBACK).min()
    df["prev_high_max"] = df["High"].shift(1).rolling(C.EXTREME_LOOKBACK).max()
    below = (df["Close"] < df["ema_s"]).astype(int)
    above = (df["Close"] > df["ema_s"]).astype(int)
    df["n_below"] = below.shift(1).rolling(C.TREND_LOOKBACK).sum()
    df["n_above"] = above.shift(1).rolling(C.TREND_LOOKBACK).sum()
    # trend przed świecą (wyłącznie dane z poprzednich sesji)
    df["trend_down"] = (df["ema_f"].shift(1) < df["ema_s"].shift(1)) & (df["n_below"] >= C.TREND_MIN)
    df["trend_up"] = (df["ema_f"].shift(1) > df["ema_s"].shift(1)) & (df["n_above"] >= C.TREND_MIN)
    return df


def detect(df: pd.DataFrame, vol_mode: str | None = None) -> pd.DataFrame:
    """Dodaje kolumny: signal (+1 LONG / -1 SHORT / 0), key (key reversal)."""
    df = add_indicators(df, vol_mode)
    vol_ok = df["vol_ratio"] >= C.VOL_MULT

    long_ = df["trend_down"] & vol_ok & (df["Low"] <= df["prev_low_min"]) & (df["close_pos"] >= C.CLOSE_POS)
    short = df["trend_up"] & vol_ok & (df["High"] >= df["prev_high_max"]) & (df["close_pos"] <= 1 - C.CLOSE_POS)

    df["signal"] = 0
    df.loc[long_, "signal"] = 1
    df.loc[short, "signal"] = -1
    key_long = (df["Low"] < df["Low"].shift(1)) & (df["Close"] > df["Close"].shift(1))
    key_short = (df["High"] > df["High"].shift(1)) & (df["Close"] < df["Close"].shift(1))
    df["key"] = ((df["signal"] == 1) & key_long) | ((df["signal"] == -1) & key_short)
    return df


def intraday_check(prev: pd.Series, vol: float, high: float, low: float, last: float) -> int:
    """Warunki VRF na niezamkniętej świecy dnia.

    prev – wiersz z add_indicators dla dnia sygnału (kolumny liczone z poprzednich sesji),
    vol/high/low/last – wolumen od otwarcia, max, min i bieżąca cena.
    Zwraca +1 (LONG), -1 (SHORT) albo 0.
    """
    sma = prev["vol_sma_prev"]
    if not sma or np.isnan(sma) or high <= low:
        return 0
    if vol < C.VOL_MULT * sma:
        return 0
    pos = (last - low) / (high - low)
    if prev["trend_down"] and low <= prev["prev_low_min"] and pos >= C.CLOSE_POS:
        return 1
    if prev["trend_up"] and high >= prev["prev_high_max"] and pos <= 1 - C.CLOSE_POS:
        return -1
    return 0


def clean(df: pd.DataFrame) -> pd.DataFrame:
    """Normalizuje ramkę z yfinance (MultiIndex kolumn, braki, zerowy wolumen)."""
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna()
    return df[df["Volume"] > 0]


def download(tickers, period, interval="1d", auto_adjust=False, tries=3):
    """Pobiera notowania po kolei (bez wątków – unika błędu 'database is locked' w yfinance)
    i ponawia próbę dla spółek, których nie udało się pobrać."""
    out = {}
    missing = list(tickers)
    for attempt in range(tries):
        for t in list(missing):
            try:
                df = yf.download(t, period=period, interval=interval, auto_adjust=auto_adjust,
                                 progress=False, threads=False)
                df = clean(df)
                if len(df):
                    out[t] = df
                    missing.remove(t)
            except Exception as e:
                print(f"{t}: błąd pobierania ({e})")
        if not missing:
            break
        _time.sleep(3 * (attempt + 1))
    if missing:
        print("Nie pobrano:", ", ".join(missing))
    return out
