"""Konfiguracja agenta VRF (Wolumenowa Formacja Odwrócenia)."""

# --- Uniwersum (tylko instrumenty z prawdziwym wolumenem: akcje) ---
# WIG20 – sprawdź aktualny skład po każdej rewizji GPW (marzec/czerwiec/wrzesień/grudzień)
# CCC -> MDV (Modivo, od 19.02.2026), SPL -> EBP (Erste Bank Polska, od 28.04.2026)
WIG20 = [
    "ALE", "ALR", "BDX", "CDR", "DNP", "EBP", "KGH", "KRU", "KTY", "LPP",
    "MBK", "MDV", "PCO", "PEO", "PGE", "PKN", "PKO", "PZU", "TPE", "ZAB",
]
GPW = [f"{t}.WA" for t in WIG20]

USA = [
    "AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX",
    "JPM", "BAC", "XOM", "CVX", "LLY", "UNH", "WMT", "COST", "ORCL", "PLTR",
    "MSTR", "RIVN", "HOOD", "COIN",
    # rozszerzenie (XI 2026): duże, płynne spółki z różnych sektorów
    "BRK-B", "V", "MA", "JNJ", "PG", "HD", "KO", "PEP", "MRK", "ABBV",
    "CRM", "ADBE", "INTC", "QCOM", "CSCO", "DIS", "NKE", "BA", "CAT", "GS",
    "MS", "PFE", "T", "VZ", "UBER", "MU",
]

# S&P 100 (skład po rewizji z 6.03.2026: +MU, LRCX, AMAT, GEV; −PYPL, AIG, MET, TGT)
SP100 = [
    "AAPL", "ABBV", "ABT", "ACN", "ADBE", "AMAT", "AMD", "AMGN", "AMT", "AMZN", "AVGO", "AXP", "BA", "BAC",
    "BK", "BKNG", "BLK", "BMY", "BRK-B", "C", "CAT", "CHTR", "CL", "CMCSA", "COF", "COP", "COST", "CRM",
    "CSCO", "CVS", "CVX", "DE", "DHR", "DIS", "DUK", "EMR", "F", "FDX", "GD", "GE", "GEV", "GILD", "GM",
    "GOOGL", "GS", "HD", "HON", "IBM", "INTC", "INTU", "ISRG", "JNJ", "JPM", "KO", "LIN", "LLY", "LMT",
    "LOW", "LRCX", "MA", "MCD", "MDLZ", "MDT", "META", "MMM", "MO", "MRK", "MS", "MSFT", "MU", "NEE",
    "NFLX", "NKE", "NOW", "NVDA", "ORCL", "PEP", "PFE", "PG", "PLTR", "PM", "QCOM", "RTX", "SBUX",
    "SCHW", "SO", "SPG", "T", "TMO", "TMUS", "TSLA", "TXN", "UBER", "UNH", "UNP", "UPS", "USB", "V",
    "VZ", "WFC", "WMT", "XOM",
]

# mWIG40 – skład z listopada 2026 (sprawdź po rewizjach GPW)
MWIG40 = [
    "ABE", "ACP", "APR", "ASB", "ASE", "ATT", "BFT", "BHW", "BNP", "CAR", "CBF", "CPS", "CRI", "DIA",
    "DOM", "DVL", "EAT", "ENA", "GPP", "GPW", "ING", "JSW", "LBW", "MBR", "MIL", "MRB", "MUR", "NEU",
    "NWG", "OPL", "PEP", "PXM", "RBW", "SNT", "TEN", "TXT", "VOX", "VRC", "WPL", "XTB",
]

MARKETS = {
    # godziny lokalne sesji, strefa czasowa, opóźnienie danych Yahoo (min)
    "GPW": {"tickers": GPW, "tz": "Europe/Warsaw", "open": "09:00", "close": "17:05"},
    "USA": {"tickers": USA, "tz": "America/New_York", "open": "09:30", "close": "16:00"},
}

# --- Parametry formacji ---
VOL_SMA = 20            # średnia wolumenu z N sesji
VOL_MULT = 2.0          # wolumen świecy >= VOL_MULT * średnia
# Sposób liczenia średniej wolumenu:
#   "prev" – średnia z 20 poprzednich sesji, bez dnia sygnału (wersja pierwotna)
#   "incl" – średnia z 20 ostatnich sesji łącznie z dniem sygnału (ostrzejszy próg)
VOL_MODE = "prev"
# Wczesny alert w trakcie sesji: wolumen od otwarcia >= VOL_MULT * średnia z 20 poprzednich
# sesji i pozostałe warunki spełnione na bieżącej (niezamkniętej) świecy.
INTRADAY_ALERTS = True
CLOSE_POS = 0.60        # LONG: zamknięcie w górnych 40% zakresu (>= 0.60); SHORT: <= 0.40
EXTREME_LOOKBACK = 10   # świeca robi najniższy dołek / najwyższy szczyt z N sesji
EMA_FAST = 9
EMA_SLOW = 26
TREND_LOOKBACK = 10     # trend przed świecą: min. TREND_MIN z ostatnich N zamknięć po złej stronie EMA26
TREND_MIN = 6
CONFIRM_BARS = 3        # potwierdzenie: wybicie max/min świecy sygnałowej w ciągu N sesji

# --- Alerty agenta ---
TELEGRAM_ENABLED = False  # False: alerty tylko do alerts/alerts.jsonl (czyta je zadanie w Claude)
# Backtest GPW 10 lat: LONG ma przewagę, SHORT ~0. Domyślnie tylko LONG.
SHORT_MODE = "off"      # "off" – brak alertów SHORT | "info" – sam alert, bez POTW | "full" – jak LONG
MAIN_TARGET_R = 3       # główny cel w alercie POTW

# --- Backtest ---
BT_PERIOD = "10y"
BT_TIME_EXIT = 10       # wyjście czasowe po N sesjach
BT_TARGETS_R = [1, 2, 3]
BT_INTRADAY_PERIOD = "730d"   # Yahoo daje świece 1h maks. za ~2 lata
