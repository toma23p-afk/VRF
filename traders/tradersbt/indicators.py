"""Wskaźniki techniczne (pandas, bez zależności zewnętrznych)."""
import numpy as np
import pandas as pd


def sma(s, n):
    return s.rolling(n, min_periods=n).mean()


def ema(s, n):
    return s.ewm(span=n, adjust=False, min_periods=n).mean()


def wilder(s, n):
    return s.ewm(alpha=1.0 / n, adjust=False, min_periods=n).mean()


def true_range(df):
    pc = df["Close"].shift(1)
    return pd.concat([df["High"] - df["Low"],
                      (df["High"] - pc).abs(),
                      (df["Low"] - pc).abs()], axis=1).max(axis=1)


def atr(df, n=20):
    return wilder(true_range(df), n)


def adx(df, n=14):
    """Zwraca (ADX, +DI, -DI) wg Wildera."""
    up = df["High"].diff()
    dn = -df["Low"].diff()
    pdm = up.where((up > dn) & (up > 0), 0.0)
    mdm = dn.where((dn > up) & (dn > 0), 0.0)
    tr = wilder(true_range(df), n)
    pdi = 100 * wilder(pdm, n) / tr
    mdi = 100 * wilder(mdm, n) / tr
    dx = 100 * (pdi - mdi).abs() / (pdi + mdi).replace(0, np.nan)
    return wilder(dx, n), pdi, mdi


def williams_r(df, n=10):
    hh = df["High"].rolling(n).max()
    ll = df["Low"].rolling(n).min()
    return -100 * (hh - df["Close"]) / (hh - ll).replace(0, np.nan)


def rsi(s, n=14):
    d = s.diff()
    up = wilder(d.clip(lower=0), n)
    dn = wilder(-d.clip(upper=0), n)
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def regression_momentum(close, n=90):
    """Clenow: roczne nachylenie regresji wykładniczej * R^2 (wektorowo)."""
    y = np.log(close)
    x = pd.Series(np.arange(len(close), dtype=float), index=close.index)
    mx = x.rolling(n).mean()
    my = y.rolling(n).mean()
    mxy = (x * y).rolling(n).mean()
    mxx = (x * x).rolling(n).mean()
    myy = (y * y).rolling(n).mean()
    varx = mxx - mx ** 2
    vary = (myy - my ** 2).clip(lower=1e-12)
    slope = (mxy - mx * my) / varx
    r2 = (slope ** 2 * varx / vary).clip(0, 1)
    annual = np.exp(slope) ** 252 - 1
    return annual * r2
