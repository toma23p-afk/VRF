"""Agent WYPRZEDANIE – odbicie po mocnym wyprzedaniu w trendzie wzrostowym (LONG).

Reguła (zwycięzca backtestu usa_strategie.py, XI 2026):
  SYGNAŁ   CCI(20) < -200 na zamkniętej świecy dziennej
  FILTR    trend tygodniowy: EMA9 > EMA26 na ostatnim zamkniętym tygodniu
  WEJŚCIE  otwarcie następnej sesji
  SL       wejście − 3 × ATR(14) z dnia sygnału
  WYJŚCIE  zamknięcie nad SMA5 (odbicie zrobione) albo zamknięcie po 10 sesjach
  Jedna pozycja naraz na spółkę.

Uniwersum: S&P 100 i mWIG40 (config.py). Agent działa raz dziennie po zamknięciu każdego rynku:
  1. dla sygnałów z poprzedniej sesji zapisuje wejście (otwarcie dzisiejszej sesji),
  2. dla otwartych pozycji sprawdza SL, wyjście nad SMA5 i limit 10 sesji -> alert o wyjściu,
  3. szuka nowych sygnałów -> alert „kup jutro na otwarciu”.
Pozycje są wirtualne (agent nie handluje) – stan w state/wyprzedanie_state.json.
Alerty: alerts/wyprzedanie.jsonl (czyta je zadanie zaplanowane w Claude).

Użycie:  python wyprzedanie_agent.py [--scan]   (--scan: wymuś przebieg mimo godziny / wykonanego skanu)
"""
import json
import sys
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

import config as C
from usa_strategie import indicators
from vrf_core import download

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "state" / "wyprzedanie_state.json"
ALERTS_FILE = ROOT / "alerts" / "wyprzedanie.jsonl"
ALERTS_KEEP = 300
SCAN_DELAY_MIN = 25

CCI_MAX = -200
SL_ATR = 3.0
MAX_SESSIONS = 10

MARKETS = {
    "USA": {"tickers": C.SP100, "tz": "America/New_York", "close": "16:00", "cur": "$"},
    "GPW": {"tickers": [f"{t}.WA" for t in C.MWIG40], "tz": "Europe/Warsaw", "close": "17:05", "cur": "zł"},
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
                             "agent": "WYPRZEDANIE", "kind": kind, "text": msg}, ensure_ascii=False))
    ALERTS_FILE.write_text("\n".join(lines[-ALERTS_KEEP:]) + "\n")


def fmt(x):
    return f"{x:,.2f}".replace(",", " ")


def name(t):
    return t.replace(".WA", "")


def bar_on(d, day):
    """Wiersz świecy z danego dnia (ISO) albo None."""
    m = d.index.strftime("%Y-%m-%d") == day
    return d[m].iloc[0] if m.any() else None


def process_market(market, cfg, st, today):
    cur = cfg["cur"]
    frames = download(cfg["tickers"], "2y", auto_adjust=False)
    data = {t: indicators(df) for t, df in frames.items() if len(df) > 220}

    # 1) wejścia dla sygnałów z poprzednich sesji
    for s in [s for s in st["signals"] if s["market"] == market]:
        d = data.get(s["ticker"])
        if d is None:
            continue
        after = d[d.index.strftime("%Y-%m-%d") > s["date"]]
        if after.empty:
            continue  # jeszcze brak kolejnej sesji
        b = after.iloc[0]
        entry = float(b["Open"])
        pos = {"market": market, "ticker": s["ticker"], "signal_date": s["date"],
               "entry_date": after.index[0].strftime("%Y-%m-%d"), "entry": entry,
               "sl": entry - SL_ATR * s["atr"], "sessions": 0}
        st["positions"].append(pos)
        st["signals"].remove(s)

    # 2) zarządzanie otwartymi pozycjami (wszystkie sesje od wejścia do dziś, po kolei)
    for p in [p for p in st["positions"] if p["market"] == market]:
        d = data.get(p["ticker"])
        if d is None:
            continue
        rows = d[(d.index.strftime("%Y-%m-%d") >= p["entry_date"])
                 & (d.index.strftime("%Y-%m-%d") > p.get("checked", "0000"))]
        for idx, b in rows.iterrows():
            day = idx.strftime("%Y-%m-%d")
            p["sessions"] += 1   # dzień wejścia = sesja 1 (jak w backteście)
            reason, px = None, None
            if float(b["Low"]) <= p["sl"]:
                reason, px = "SL", min(float(b["Open"]), p["sl"]) if day != p["entry_date"] else p["sl"]
            elif float(b["Close"]) > float(b["sma5"]):
                reason, px = "odbicie (zamknięcie nad SMA5)", float(b["Close"])
            elif p["sessions"] >= MAX_SESSIONS:
                reason, px = f"limit {MAX_SESSIONS} sesji", float(b["Close"])
            p["checked"] = day
            if reason:
                ret = (px / p["entry"] - 1) * 100
                icon = "🔴" if reason == "SL" else ("✅" if ret > 0 else "⚪")
                alert(f"{icon} WYPRZEDANIE WYJŚCIE – {name(p['ticker'])}: {reason}\n"
                      f"Wejście {fmt(p['entry'])} {cur} ({p['entry_date']}) → wyjście {fmt(px)} {cur} ({day})\n"
                      f"Wynik: {ret:+.2f}% (bez kosztów)", "wyjscie")
                st["closed"].append({**p, "exit_date": day, "exit": px, "reason": reason, "ret_pct": round(ret, 2)})
                st["positions"].remove(p)
                break

    # 3) nowe sygnały z dzisiejszej zamkniętej świecy
    busy = {p["ticker"] for p in st["positions"]} | {s["ticker"] for s in st["signals"]}
    hits = 0
    for t, d in data.items():
        if t in busy:
            continue
        b = bar_on(d, today)
        if b is None:
            continue
        if not (b["cci"] < CCI_MAX and b["w1"] == 1) or np.isnan(b["atr"]):
            continue
        close, atr = float(b["Close"]), float(b["atr"])
        st["signals"].append({"market": market, "ticker": t, "date": today, "atr": atr})
        hits += 1
        alert(f"🟢 WYPRZEDANIE KUP – {name(t)} ({market})\n"
              f"CCI(20) {b['cci']:.0f} (< {CCI_MAX}), trend tygodniowy wzrostowy (EMA9 > EMA26)\n"
              f"Zamknięcie {fmt(close)} {cur}. Kupno na otwarciu następnej sesji.\n"
              f"SL: wejście − {fmt(SL_ATR * atr)} {cur} (3 ATR) ≈ {fmt(close - SL_ATR * atr)} {cur} przy wejściu po cenie zamknięcia\n"
              f"Wyjście: pierwsze zamknięcie nad SMA5 (dziś {fmt(float(b['sma5']))}) albo po {MAX_SESSIONS} sesjach",
              "kup")
    print(f"{market}: {today} – nowych sygnałów {hits}, otwartych pozycji "
          f"{sum(p['market'] == market for p in st['positions'])}")


def main():
    st = load_state()
    force = "--scan" in sys.argv
    for market, cfg in MARKETS.items():
        tz = ZoneInfo(cfg["tz"])
        now = datetime.now(tz)
        today = now.date().isoformat()
        h, m = map(int, cfg["close"].split(":"))
        after_close = now >= datetime.combine(now.date(), time(h, m), tz) + timedelta(minutes=SCAN_DELAY_MIN)
        if not force and (now.weekday() >= 5 or not after_close or st["scanned"].get(market) == today):
            continue
        if force and now.weekday() >= 5:
            # w weekend: ostatnia sesja = piątek
            today = (now.date() - timedelta(days=now.weekday() - 4)).isoformat()
        process_market(market, cfg, st, today)
        st["scanned"][market] = today
    save_state(st)


if __name__ == "__main__":
    main()
