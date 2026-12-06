"""Agent TRADERS – skaner strategii Minerviniego (SEPA) i O'Neila (CAN SLIM) na żywo.

Reguły są te same co w backteście traders/ (tradersbt/strategies.py):
  MINERVINI SEPA  Trend Template (C > SMA50 > SMA150 > SMA200, SMA200 rośnie od miesiąca,
                  C >= 1,3 x min. 52 tyg., C >= 0,75 x maks. 52 tyg.) + wybicie z ciasnej bazy
                  15 sesji (głębokość < 12%) przy wolumenie > 1,5 x średnia 50 sesji.
                  SL: dołek bazy, nie dalej niż 8% pod zamknięciem. Wyjście: zamknięcie pod SMA50.
  O'NEIL CAN SLIM Nowe maksimum 52 tyg. przy wolumenie > 1,4 x średnia 50 sesji, zamknięcie
                  w górnej połowie świecy i nad SMA200.
                  SL: wejście − 8%. Cel: +25% od zamknięcia z dnia sygnału. Wyjście: zamknięcie pod SMA50.
  WEJŚCIE         otwarcie następnej sesji (jak w backteście).
  FILTR RYNKU     akcje (WIG20, S&P 100): nowe sygnały tylko, gdy indeks równoważony z koszyka
                  jest nad SMA200. Surowce, indeksy i FX: bez filtra.
  Tylko LONG. Dla instrumentów bez wolumenu (FX, część indeksów) warunek wolumenu jest pomijany.

Agent nie zależy od godziny uruchomienia: przy każdym przebiegu przetwarza wszystkie
zamknięte sesje od ostatniego skanu (maks. CATCHUP_MAX sesji wstecz), więc opóźnione albo
pominięte uruchomienia GitHub Actions nie gubią sygnałów.

Pozycje są wirtualne (agent nie handluje) – stan w state/traders_state.json.
Alerty: alerts/traders.jsonl (czyta je zadanie zaplanowane w Claude), kind = kup / wyjscie / anulowany.

Użycie:  python traders_agent.py
"""
import json
import sys
import time as _time
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import config as C

ROOT = Path(__file__).parent
sys.path.insert(0, str(ROOT / "traders"))
from tradersbt.data import UNIVERSES, equal_weight_index  # noqa: E402
from tradersbt.indicators import sma  # noqa: E402
from tradersbt.strategies import minervini_sepa, oneil_canslim  # noqa: E402

STATE_FILE = ROOT / "state" / "traders_state.json"
ALERTS_FILE = ROOT / "alerts" / "traders.jsonl"
ALERTS_KEEP = 300
SCAN_DELAY_MIN = 25   # akcje: świeca dnia liczy się jako zamknięta 25 min po końcu sesji
CATCHUP_MAX = 5       # maks. tyle zaległych sesji nadrabiamy w jednym przebiegu

STRATS = {
    "Minervini SEPA": minervini_sepa,
    "O'Neil CAN SLIM": oneil_canslim,
}

# equity=True: akcje (filtr rynku, sesja z godziną zamknięcia). Dla pozostałych za zamkniętą
# uznajemy świecę z dnia wcześniejszego niż dziś (UTC) – rynki 24h / różne strefy czasowe.
GROUPS = {
    "GPW": {"tickers": C.GPW, "equity": True, "tz": "Europe/Warsaw", "close": "17:05", "cur": "zł"},
    "USA": {"tickers": C.SP100, "equity": True, "tz": "America/New_York", "close": "16:00", "cur": "$"},
    "SUROWCE": {"tickers": UNIVERSES["commodities"], "equity": False, "cur": ""},
    "INDEKSY": {"tickers": UNIVERSES["indices"], "equity": False, "cur": ""},
    "FX": {"tickers": UNIVERSES["fx"], "equity": False, "cur": ""},
}

NAMES = {
    "GC=F": "złoto", "SI=F": "srebro", "HG=F": "miedź", "PL=F": "platyna", "PA=F": "pallad",
    "CL=F": "ropa WTI", "BZ=F": "ropa Brent", "NG=F": "gaz ziemny", "HO=F": "olej opałowy",
    "RB=F": "benzyna", "ZC=F": "kukurydza", "ZW=F": "pszenica", "ZS=F": "soja", "KC=F": "kawa",
    "SB=F": "cukier", "CC=F": "kakao", "CT=F": "bawełna", "LE=F": "bydło", "HE=F": "wieprzowina",
    "^GSPC": "S&P 500", "^NDX": "Nasdaq 100", "^DJI": "Dow Jones", "^RUT": "Russell 2000",
    "^GDAXI": "DAX", "^FTSE": "FTSE 100", "^FCHI": "CAC 40", "^STOXX50E": "Euro Stoxx 50",
    "^AEX": "AEX", "^IBEX": "IBEX 35", "^SSMI": "SMI", "^N225": "Nikkei 225", "^HSI": "Hang Seng",
    "^AXJO": "ASX 200", "^KS11": "KOSPI", "^BVSP": "Bovespa", "^GSPTSE": "TSX", "WIG20.WA": "WIG20",
}


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"scanned": {}, "signals": [], "positions": [], "closed": []}


def save_state(st):
    STATE_FILE.parent.mkdir(exist_ok=True)
    st["closed"] = st["closed"][-200:]
    STATE_FILE.write_text(json.dumps(st, indent=2, ensure_ascii=False))


def alert(msg, kind):
    print(msg, "\n---")
    ALERTS_FILE.parent.mkdir(exist_ok=True)
    lines = ALERTS_FILE.read_text().splitlines() if ALERTS_FILE.exists() else []
    lines.append(json.dumps({"ts": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                             "agent": "TRADERS", "kind": kind, "text": msg}, ensure_ascii=False))
    ALERTS_FILE.write_text("\n".join(lines[-ALERTS_KEEP:]) + "\n")


def fmt(x):
    if abs(x) < 10:
        return f"{x:,.4f}".replace(",", " ")
    return f"{x:,.2f}".replace(",", " ")


def name(t):
    if t in NAMES:
        return f"{NAMES[t]} ({t})"
    return t.replace(".WA", "").replace("=X", "")


def download(tickers, period="2y", tries=3):
    """Pobiera dzienne świece po kolei z ponowieniem. Zerowy wolumen zostaje (FX, indeksy)."""
    import yfinance as yf
    out, missing = {}, list(tickers)
    for attempt in range(tries):
        for t in list(missing):
            try:
                df = yf.download(t, period=period, auto_adjust=True, progress=False, threads=False)
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                df = df[["Open", "High", "Low", "Close", "Volume"]].copy()
                df["Volume"] = df["Volume"].fillna(0)
                df = df.dropna()
                df = df[(df["Close"] > 0) & (df["High"] >= df["Low"])]
                if len(df):
                    out[t] = df
                    missing.remove(t)
            except Exception as e:  # noqa: BLE001
                print(f"{t}: błąd pobierania ({e})")
        if not missing:
            break
        _time.sleep(3 * (attempt + 1))
    if missing:
        print("Nie pobrano:", ", ".join(missing))
    return out


def cutoff(cfg, now_utc):
    """Data (ISO) ostatniej świecy, którą uznajemy za zamkniętą."""
    if not cfg["equity"]:
        return (now_utc.date() - timedelta(days=1)).isoformat()
    tz = ZoneInfo(cfg["tz"])
    now = now_utc.astimezone(tz)
    h, m = map(int, cfg["close"].split(":"))
    closed = now >= datetime.combine(now.date(), time(h, m), tz) + timedelta(minutes=SCAN_DELAY_MIN)
    return (now.date() if closed else now.date() - timedelta(days=1)).isoformat()


def details(strat, df, i):
    """Opis sygnału, SL i cel dla świecy i (indeks pozycyjny)."""
    c, h, l, v = df["Close"], df["High"], df["Low"], df["Volume"]
    avg50 = sma(v, 50).shift(1).iloc[i]
    vol_txt = (f"wolumen {v.iloc[i] / avg50:.1f}× średniej 50 sesji"
               if avg50 and avg50 > 0 else "wolumen: brak danych (warunek pominięty)")
    if strat == "Minervini SEPA":
        base_hi = h.rolling(15).max().shift(1).iloc[i]
        base_lo = l.rolling(15).min().shift(1).iloc[i]
        return (f"Trend Template spełniony, wybicie z ciasnej bazy 15 sesji "
                f"(szczyt {fmt(base_hi)}, dołek {fmt(base_lo)}), {vol_txt}")
    prior_hi = h.rolling(252).max().shift(1).iloc[i]
    return f"Nowe maksimum 52 tyg. (poprzednie {fmt(prior_hi)}), {vol_txt}, zamknięcie nad SMA200"


def process_group(group, cfg, st, frames, cut):
    cur = cfg["cur"]
    cur_s = f" {cur}" if cur else ""
    # wyłącznie zamknięte świece
    data = {t: df[df.index.strftime("%Y-%m-%d") <= cut] for t, df in frames.items()}
    data = {t: df for t, df in data.items() if len(df) > 260}
    if not data:
        print(f"{group}: brak danych")
        return
    sigs = {(s, t): STRATS[s](df) for t, df in data.items() for s in STRATS}
    sma50 = {t: sma(df["Close"], 50) for t, df in data.items()}
    if cfg["equity"]:
        bench = equal_weight_index(data)
        mkt = (bench > sma(bench, 200)).to_dict()
        mkt = {k.strftime("%Y-%m-%d"): bool(v) for k, v in mkt.items()}
    else:
        mkt = None

    all_days = sorted({d for df in data.values() for d in df.index.strftime("%Y-%m-%d")})
    last = st["scanned"].get(group)
    days = [d for d in all_days if last is None or d > last]
    days = days[-1:] if last is None else days[-CATCHUP_MAX:]
    if not days:
        print(f"{group}: brak nowych zamkniętych sesji (ostatnia {last})")
        return

    for day in days:
        # 1) wejścia dla sygnałów z poprzednich sesji – otwarcie dnia `day`
        for s in [s for s in st["signals"] if s["group"] == group and s["date"] < day]:
            df = data.get(s["ticker"])
            if df is None:
                continue
            m = df.index.strftime("%Y-%m-%d") == day
            if not m.any():
                continue
            b = df[m].iloc[0]
            st["signals"].remove(s)
            entry = float(b["Open"])
            stop = s["stop"] if s.get("stop") is not None else entry * (1 - s["stop_pct"])
            if entry <= stop:
                alert(f"⚪ TRADER ANULOWANY [{s['strategy']}] – {name(s['ticker'])} ({group}): "
                      f"otwarcie {fmt(entry)}{cur_s} ({day}) na lub poniżej SL {fmt(stop)}{cur_s} – brak wejścia",
                      "anulowany")
                continue
            p = {"group": group, "ticker": s["ticker"], "strategy": s["strategy"], "signal_date": s["date"],
                 "entry_date": day, "entry": entry, "stop": stop, "target": s.get("target"),
                 "checked": None, "pending_exit": None}
            st["positions"].append(p)

        # 2) zarządzanie pozycjami na świecy `day`
        for p in [p for p in st["positions"] if p["group"] == group]:
            df = data.get(p["ticker"])
            if df is None or (p["checked"] and p["checked"] >= day):
                continue
            m = df.index.strftime("%Y-%m-%d") == day
            if not m.any():
                continue
            i = int(np.flatnonzero(m)[0])
            b = df.iloc[i]
            o, h, l, c = (float(b[k]) for k in ("Open", "High", "Low", "Close"))
            p["checked"] = day
            reason, px, silent = None, None, False
            if p["pending_exit"]:
                reason, px, silent = p["pending_exit"], o, True   # alert poszedł dzień wcześniej
            elif day != p["entry_date"] and o <= p["stop"]:
                reason, px = "SL (luka na otwarciu)", o
            elif l <= p["stop"]:
                reason, px = "SL", p["stop"]
            elif p["target"] and day != p["entry_date"] and o >= p["target"]:
                reason, px = "cel +25% (luka na otwarciu)", o
            elif p["target"] and h >= p["target"]:
                reason, px = "cel +25%", p["target"]
            if reason:
                ret = (px / p["entry"] - 1) * 100
                if not silent:
                    icon = "🔴" if reason.startswith("SL") else "✅"
                    alert(f"{icon} TRADER WYJŚCIE [{p['strategy']}] – {name(p['ticker'])} ({group}): {reason}\n"
                          f"Wejście {fmt(p['entry'])}{cur_s} ({p['entry_date']}) → wyjście {fmt(px)}{cur_s} ({day})\n"
                          f"Wynik: {ret:+.2f}% (bez kosztów)", "wyjscie")
                st["closed"].append({**p, "exit_date": day, "exit": px, "reason": reason, "ret_pct": round(ret, 2)})
                st["positions"].remove(p)
                continue
            # zamknięcie pod SMA50 -> sprzedaż na otwarciu następnej sesji
            s50 = float(sma50[p["ticker"]].iloc[i])
            if c < s50:
                p["pending_exit"] = f"zamknięcie pod SMA50 ({day})"
                ret = (c / p["entry"] - 1) * 100
                icon = "✅" if ret > 0 else "⚪"
                alert(f"{icon} TRADER WYJŚCIE [{p['strategy']}] – {name(p['ticker'])} ({group}): zamknięcie pod SMA50\n"
                      f"Zamknięcie {fmt(c)}{cur_s} < SMA50 {fmt(s50)}{cur_s} ({day}). "
                      f"Sprzedaż na otwarciu następnej sesji.\n"
                      f"Wejście {fmt(p['entry'])}{cur_s} ({p['entry_date']}), wynik na dzisiejszym zamknięciu: "
                      f"{ret:+.2f}% (bez kosztów)", "wyjscie")

        # 3) nowe sygnały z zamkniętej świecy `day`
        if mkt is not None and not mkt.get(day, False):
            print(f"{group}: {day} – filtr rynku: indeks koszyka pod SMA200, bez nowych sygnałów")
            continue
        busy = {(p["strategy"], p["ticker"]) for p in st["positions"]} | \
               {(s["strategy"], s["ticker"]) for s in st["signals"]}
        hits = 0
        for (strat, t), sg in sigs.items():
            if (strat, t) in busy:
                continue
            df = data[t]
            m = df.index.strftime("%Y-%m-%d") == day
            if not m.any():
                continue
            i = int(np.flatnonzero(m)[0])
            if not bool(sg["entry"].iloc[i]):
                continue
            close = float(df["Close"].iloc[i])
            rec = {"group": group, "ticker": t, "strategy": strat, "date": day}
            if strat == "Minervini SEPA":
                rec["stop"] = float(sg["stop"].iloc[i])
                sl_txt = f"SL: {fmt(rec['stop'])}{cur_s} (dołek bazy, maks. 8% pod zamknięciem)"
                tg_txt = "Cel: brak – wyjście przy zamknięciu pod SMA50"
            else:
                rec["stop_pct"] = 0.08
                rec["target"] = float(sg["target"].iloc[i])
                sl_txt = f"SL: wejście − 8% ≈ {fmt(close * 0.92)}{cur_s} przy wejściu po cenie zamknięcia"
                tg_txt = (f"Cel: {fmt(rec['target'])}{cur_s} (+25% od zamknięcia) albo wyjście "
                          f"przy zamknięciu pod SMA50")
            st["signals"].append(rec)
            hits += 1
            alert(f"🟢 TRADER KUP [{strat}] – {name(t)} ({group})\n"
                  f"{details(strat, df, i)}\n"
                  f"Zamknięcie {fmt(close)}{cur_s} ({day}). Kupno na otwarciu następnej sesji.\n"
                  f"{sl_txt}\n{tg_txt} (dziś SMA50 {fmt(float(sma50[t].iloc[i]))}{cur_s})",
                  "kup")
        print(f"{group}: {day} – nowych sygnałów {hits}, otwartych pozycji "
              f"{sum(p['group'] == group for p in st['positions'])}")

    st["scanned"][group] = days[-1]


def main():
    st = load_state()
    now = datetime.now(ZoneInfo("UTC"))
    for group, cfg in GROUPS.items():
        cut = cutoff(cfg, now)
        if st["scanned"].get(group, "") >= cut:
            print(f"{group}: sesja {cut} już sprawdzona")
            continue
        frames = download(cfg["tickers"])
        process_group(group, cfg, st, frames, cut)
    save_state(st)


if __name__ == "__main__":
    main()
