"""Dane: Yahoo Finance (yfinance) z cache CSV + dane syntetyczne do testów."""
import os
import numpy as np
import pandas as pd

# Uwaga: aktualne składy indeksów => survivorship bias (spółki, które wypadły, są pominięte).
UNIVERSES = {
    "sp100": """AAPL ABBV ABT ACN ADBE AIG AMD AMGN AMT AMZN AVGO AXP BA BAC BK BKNG BLK BMY
        BRK-B C CAT CHTR CL CMCSA COF COP COST CRM CSCO CVS CVX DE DHR DIS DUK EMR FDX GD GE
        GILD GM GOOG GOOGL GS HD HON IBM INTC INTU ISRG JNJ JPM KO LIN LLY LMT LOW MA MCD MDLZ
        MDT MET META MMM MO MRK MS MSFT NEE NFLX NKE NOW NVDA ORCL PEP PFE PG PM PYPL QCOM RTX
        SBUX SCHW SO SPG T TGT TMO TMUS TSLA TXN UBER UNH UNP UPS USB V VZ WFC WMT XOM""".split(),
    "wig20": """ALE ALR BDX CCC CDR CPS DNP JSW KGH KRU KTY LPP MBK OPL PCO PEO PGE PKN PKO PZU
        SPL ZAB""".split(),
    "mwig40": """11B ACP APR ASB ATT BFT BHW BNP CAR CBF DOM DVL ECH ENA EAT GPP GPW HUG ING
        LWB MBR MIL NEU PEP PLW SNT TEN TPE TXT VRC WPL XTB""".split(),
    # kontrakty ciągłe Yahoo (rolowanie => luki w cenach; tylko orientacyjnie)
    "commodities": """GC=F SI=F HG=F PL=F PA=F CL=F BZ=F NG=F HO=F RB=F ZC=F ZW=F ZS=F
        KC=F SB=F CC=F CT=F LE=F HE=F""".split(),
    "indices": """^GSPC ^NDX ^DJI ^RUT ^GDAXI ^FTSE ^FCHI ^STOXX50E ^AEX ^IBEX ^SSMI
        ^N225 ^HSI ^AXJO ^KS11 ^BVSP ^GSPTSE WIG20.WA""".split(),
    "fx": """EURUSD=X GBPUSD=X USDJPY=X AUDUSD=X USDCAD=X USDCHF=X NZDUSD=X EURPLN=X
        USDPLN=X CHFPLN=X EURJPY=X GBPJPY=X EURGBP=X AUDJPY=X""".split(),
    "crypto": """BTC-USD ETH-USD XRP-USD LTC-USD BNB-USD ADA-USD DOGE-USD SOL-USD
        LINK-USD XLM-USD""".split(),
}
YAHOO_SUFFIX = {"wig20": ".WA", "mwig40": ".WA"}
# aktywa inne niż akcje: brak filtra rynku (koszyk mieszanych aktywów nie ma sensu)
# i niższe koszty (spread CFD/futures)
NON_EQUITY = {"commodities", "indices", "fx", "crypto"}
COSTS = {"fx": (0.0002, 0.0002), "indices": (0.0003, 0.0003),
         "commodities": (0.0005, 0.0005), "crypto": (0.001, 0.0005)}


def universe(name, tickers_file=None):
    if tickers_file:
        with open(tickers_file) as f:
            return [x.strip() for x in f.read().split() if x.strip()]
    suf = YAHOO_SUFFIX.get(name, "")
    return [t + suf for t in UNIVERSES[name]]


def load_yahoo(tickers, start="2010-01-01", cache_dir="data_cache", min_bars=300,
               interval="1d"):
    """interval: 1d (dzienne) albo 4h. Świece 4H składane są ze świec 1H Yahoo,
    które są dostępne tylko za ostatnie ~730 dni (wtedy `start` nie ma znaczenia)."""
    import yfinance as yf
    os.makedirs(cache_dir, exist_ok=True)
    intraday = interval != "1d"
    out = {}
    for t in tickers:
        fn = os.path.join(cache_dir, f"{t}_{interval}.csv" if intraday else f"{t}.csv")
        df = None
        if os.path.exists(fn):
            df = pd.read_csv(fn, index_col=0, parse_dates=True)
        else:
            try:
                if intraday:
                    df = yf.download(t, period="730d", interval="60m",
                                     auto_adjust=True, progress=False)
                else:
                    df = yf.download(t, start=start, auto_adjust=True, progress=False)
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
                df["Volume"] = df["Volume"].fillna(0)
                df = df.dropna()
                if intraday:
                    df = resample_hours(df, 4)
                df.to_csv(fn)
            except Exception as e:  # noqa
                print(f"  ! {t}: {e}")
                continue
        if not intraday:
            df = df[df.index >= pd.Timestamp(start)]
        df = df[(df["Close"] > 0) & (df["High"] >= df["Low"])]
        if len(df) >= min_bars:
            out[t] = df
        else:
            print(f"  ! {t}: za mało danych ({len(df)})")
    return out


def resample_hours(df, hours=4):
    """Świece 1H -> świece N-godzinne liczone od początku sesji danego dnia
    (GPW 9:00-13:00, 13:00-17:00; USA 9:30-13:30, 13:30-16:00; FX/krypto 6 świec na dobę).
    Grupowanie w czasie lokalnym giełdy, wynikowy indeks w UTC bez strefy (czas otwarcia świecy)."""
    idx = df.index
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    day = idx.normalize()
    first = pd.Series(idx, index=idx).groupby(day).transform("min")
    bucket = (pd.Series(idx, index=idx) - first) // pd.Timedelta(hours=hours)
    b = bucket.to_numpy(int)
    # ostatnia świeca dnia złożona z jednej świecy 1H (np. aukcja zamknięcia GPW o 17:00)
    # dołączana do poprzedniej, żeby nie tworzyć sztucznej, krótkiej świecy
    cnt = pd.Series(1, index=idx).groupby([day, b]).transform("sum").to_numpy()
    last = pd.Series(b, index=idx).groupby(day).transform("max").to_numpy()
    b = np.where((b == last) & (cnt == 1) & (b > 0), b - 1, b)
    key = [day, b]
    df = df.set_axis(idx)
    g = df.groupby(key)
    out = pd.DataFrame({"Open": g["Open"].first(), "High": g["High"].max(),
                        "Low": g["Low"].min(), "Close": g["Close"].last(),
                        "Volume": g["Volume"].sum()})
    start = pd.Series(idx, index=idx).groupby(key).min()
    out.index = pd.DatetimeIndex(start.dt.tz_convert("UTC").dt.tz_localize(None).to_numpy())
    return out.sort_index()


def bars_per_session(data):
    """Mediana liczby świec na dzień (1 dla danych dziennych)."""
    import numpy as np
    m = [d.groupby(d.index.normalize()).size().median() for d in data.values()]
    return float(np.median(m)) if m else 1.0


def synthetic(n_tickers=40, years=12, seed=7):
    """Losowe ceny z reżimami trendu (tylko do testów działania kodu)."""
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2012-01-02", periods=252 * years)
    mkt = rng.normal(0.0003, 0.01, len(idx))
    out = {}
    for i in range(n_tickers):
        drift = np.repeat(rng.normal(0.0004, 0.0015, len(idx) // 120 + 1), 120)[:len(idx)]
        r = drift + 0.9 * mkt + rng.normal(0, 0.015, len(idx))
        c = 50 * np.exp(np.cumsum(r))
        o = c * np.exp(rng.normal(0, 0.005, len(idx)))
        h = np.maximum(o, c) * np.exp(np.abs(rng.normal(0, 0.008, len(idx))))
        l = np.minimum(o, c) * np.exp(-np.abs(rng.normal(0, 0.008, len(idx))))
        v = rng.lognormal(13, 0.4, len(idx)) * (1 + 3 * (np.abs(r) > 0.03))
        out[f"SYN{i:02d}"] = pd.DataFrame(dict(Open=o, High=h, Low=l, Close=c, Volume=v), index=idx)
    return out


def synthetic_intraday(n_tickers=40, days=500, seed=7, hours=4):
    """Losowe świece 1H w sesji 9:00-17:00 (Europe/Warsaw) złożone do świec N-godzinnych
    (tylko do testów działania kodu i funkcji resample_hours)."""
    rng = np.random.default_rng(seed)
    days_idx = pd.bdate_range("2025-01-02", periods=days)
    idx = pd.DatetimeIndex([d + pd.Timedelta(hours=h) for d in days_idx for h in range(9, 17)]
                           ).tz_localize("Europe/Warsaw")
    n = len(idx)
    mkt = rng.normal(0.0001, 0.0035, n)
    out = {}
    for i in range(n_tickers):
        drift = np.repeat(rng.normal(0.00015, 0.0005, n // 400 + 1), 400)[:n]
        r = drift + 0.9 * mkt + rng.normal(0, 0.005, n)
        c = 50 * np.exp(np.cumsum(r))
        o = np.r_[c[0], c[:-1]] * np.exp(rng.normal(0, 0.001, n))
        h = np.maximum(o, c) * np.exp(np.abs(rng.normal(0, 0.003, n)))
        l = np.minimum(o, c) * np.exp(-np.abs(rng.normal(0, 0.003, n)))
        v = rng.lognormal(11, 0.4, n) * (1 + 3 * (np.abs(r) > 0.012))
        df = pd.DataFrame(dict(Open=o, High=h, Low=l, Close=c, Volume=v), index=idx)
        out[f"SYN{i:02d}"] = resample_hours(df, hours)
    return out


def equal_weight_index(data):
    rets = pd.concat({t: d["Close"].pct_change() for t, d in data.items()}, axis=1)
    return (1 + rets.mean(axis=1).fillna(0)).cumprod()
