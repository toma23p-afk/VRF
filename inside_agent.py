"""Agent INSIDE BAR – wybicie inside bara górą na indeksach (LONG).

Reguła (zwycięzca backtestu candles/run.py, XII 2026: lepszy od bazy na 18/18 indeksach,
2005–2018 i 2019–2026):
  SYGNAŁ   zamknięta świeca dzienna mieści się w całości w poprzedniej (świecy-matce):
           High < High matki i Low > Low matki
  WEJŚCIE  zlecenie stop kupna na High matki, ważne 2 kolejne sesje
           (luka w górę => wejście po otwarciu)
  ANULUJ   wybicie Low matki (także razem z High w jednej sesji), albo brak wybicia przez 2 sesje
  SL       Low matki
  CEL      2R od ceny wejścia; jeśli nie padnie – wyjście na zamknięciu 10. sesji
  Pomijane sygnały ze stopem bliżej niż 0,2 × ATR(14). Jedna pozycja/zlecenie naraz na indeks.
  SL i cel w tej samej świecy => liczony SL (jak w backteście).

Agent przetwarza po kolei wszystkie zamknięte sesje od ostatniego przebiegu, więc spóźnione
lub pominięte uruchomienia GitHub Actions nie gubią sygnałów. Pozycje są wirtualne.
Stan: state/inside_state.json. Alerty: alerts/inside.jsonl (czyta je zadanie zaplanowane w Claude).

Użycie:  python inside_agent.py
Pierwszy przebieg dla indeksu przelicza po cichu ostatnie sesje i zgłasza tylko aktywne zlecenia.
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import yfinance as yf

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "state" / "inside_state.json"
ALERTS_FILE = ROOT / "alerts" / "inside.jsonl"
ALERTS_KEEP = 300
CLOSE_DELAY_MIN = 25
ORDER_SESSIONS = 2
MAX_SESSIONS = 10
TARGET_R = 2.0
MIN_RISK_ATR = 0.2
CATCHUP_SESSIONS = 5

# ticker Yahoo -> (nazwa, strefa czasowa, godzina zamknięcia sesji)
INDICES = {
    "^GSPC": ("S&P 500", "America/New_York", "16:00"),
    "^NDX": ("Nasdaq 100", "America/New_York", "16:00"),
    "^DJI": ("Dow Jones", "America/New_York", "16:00"),
    "^RUT": ("Russell 2000", "America/New_York", "16:00"),
    "^GSPTSE": ("TSX", "America/Toronto", "16:00"),
    "^BVSP": ("Bovespa", "America/Sao_Paulo", "18:00"),
    "^GDAXI": ("DAX", "Europe/Berlin", "17:30"),
    "^FCHI": ("CAC 40", "Europe/Paris", "17:30"),
    "^STOXX50E": ("Euro Stoxx 50", "Europe/Berlin", "17:30"),
    "^AEX": ("AEX", "Europe/Amsterdam", "17:30"),
    "^IBEX": ("IBEX 35", "Europe/Madrid", "17:30"),
    "^SSMI": ("SMI", "Europe/Zurich", "17:30"),
    "^FTSE": ("FTSE 100", "Europe/London", "16:30"),
    "WIG20": ("WIG20", "Europe/Warsaw", "17:05"),
    "^N225": ("Nikkei 225", "Asia/Tokyo", "15:30"),
    "^HSI": ("Hang Seng", "Asia/Hong_Kong", "16:10"),
    "^AXJO": ("ASX 200", "Australia/Sydney", "16:10"),
    "^KS11": ("KOSPI", "Asia/Seoul", "15:30"),
}
# Yahoo nie ma już notowań indeksu WIG20 – próbujemy po kolei; ETF to tylko zastępstwo
WIG20_SOURCES = ["WIG20.WA", "^WIG20", "ETFBW20TR.WA"]


# ---------------------------------------------------------------- dane
def fetch(sym, period="6mo"):
    for attempt in range(3):
        try:
            df = yf.download(sym, period=period, interval="1d", auto_adjust=False,
                             progress=False, threads=False)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df[["Open", "High", "Low", "Close"]].dropna()
            df = df[(df["High"] >= df["Low"]) & (df["Close"] > 0)]
            if len(df) > 30:
                return df
        except Exception as e:  # noqa
            print(f"{sym}: błąd pobierania ({e})")
    return None


def load(ticker):
    if ticker != "WIG20":
        return fetch(ticker), ticker
    for sym in WIG20_SOURCES:
        df = fetch(sym)
        if df is not None:
            return df, sym
    return None, None


def closed_bars(df, tz, close):
    """Tylko zamknięte sesje: dzisiejsza świeca liczy się dopiero po zamknięciu + opóźnienie."""
    now = datetime.now(ZoneInfo(tz))
    h, m = map(int, close.split(":"))
    done = now >= now.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(minutes=CLOSE_DELAY_MIN)
    last_ok = now.date() if done else now.date() - timedelta(days=1)
    return df[df.index.date <= last_ok]


def atr14(df):
    pc = df["Close"].shift(1)
    tr = pd.concat([df["High"] - df["Low"], (df["High"] - pc).abs(), (df["Low"] - pc).abs()], axis=1).max(axis=1)
    return tr.rolling(14).mean()


# ---------------------------------------------------------------- stan i alerty
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"checked": {}, "orders": {}, "positions": {}, "closed": []}


def save_state(st):
    STATE_FILE.parent.mkdir(exist_ok=True)
    st["closed"] = st["closed"][-200:]
    STATE_FILE.write_text(json.dumps(st, indent=2, ensure_ascii=False))


SILENT = False


def alert(msg, kind):
    print(msg, "\n---")
    if SILENT:
        return
    ALERTS_FILE.parent.mkdir(exist_ok=True)
    lines = ALERTS_FILE.read_text().splitlines() if ALERTS_FILE.exists() else []
    lines.append(json.dumps({"ts": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                             "agent": "INSIDE", "kind": kind, "text": msg}, ensure_ascii=False))
    ALERTS_FILE.write_text("\n".join(lines[-ALERTS_KEEP:]) + "\n")


def fmt(x):
    return f"{x:,.2f}".replace(",", " ")


# ---------------------------------------------------------------- logika jednej sesji
def close_pos(st, t, p, day, px, reason):
    r = (px - p["entry"]) / (p["entry"] - p["sl"])
    ret = (px / p["entry"] - 1) * 100
    icon = "🔴" if reason == "SL" else ("✅" if r > 0 else "⚪")
    alert(f"{icon} INSIDE WYJŚCIE – {p['name']}: {reason}\n"
          f"Wejście {fmt(p['entry'])} ({p['entry_date']}) → wyjście {fmt(px)} ({day})\n"
          f"Wynik: {r:+.2f}R ({ret:+.2f}%, bez kosztów)", "wyjscie")
    st["closed"].append({**p, "ticker": t, "exit_date": day, "exit": px, "reason": reason,
                         "R": round(r, 2), "ret_pct": round(ret, 2)})
    del st["positions"][t]


def manage_pos(st, t, b, day, entry_bar):
    """Stop, cel i limit sesji dla otwartej pozycji na świecy b."""
    p = st["positions"][t]
    o, h, l, c = (float(b[k]) for k in ("Open", "High", "Low", "Close"))
    if l <= p["sl"]:
        close_pos(st, t, p, day, p["sl"] if entry_bar else min(o, p["sl"]), "SL")
    elif h >= p["target"]:
        close_pos(st, t, p, day, p["target"] if entry_bar else max(o, p["target"]), f"cel {TARGET_R:g}R")
    elif p["sessions"] >= MAX_SESSIONS:
        close_pos(st, t, p, day, c, f"limit {MAX_SESSIONS} sesji")


def step(st, t, name, src, df, i, atr):
    b = df.iloc[i]
    day = df.index[i].strftime("%Y-%m-%d")
    o, h, l, c = (float(b[k]) for k in ("Open", "High", "Low", "Close"))
    note = "" if src in ("WIG20.WA", "^WIG20") or t != "WIG20" else f" [dane: ETF {src} – stosuj odległości %]"

    # 1) otwarta pozycja
    if t in st["positions"]:
        st["positions"][t]["sessions"] += 1
        manage_pos(st, t, b, day, entry_bar=False)

    # 2) zlecenie oczekujące
    elif t in st["orders"]:
        od = st["orders"][t]
        od["sessions"] += 1
        if l <= od["sl"]:
            why = ("wybite oba końce świecy-matki" if h >= od["trigger"]
                   else f"wybicie dołem (pod {fmt(od['sl'])})")
            alert(f"⚪ INSIDE ANULOWANY – {name}: w sesji {day} {why}. Usuń zlecenie kupna "
                  f"{fmt(od['trigger'])}.{note}", "anulowany")
            del st["orders"][t]
        elif h >= od["trigger"]:
            entry = max(o, od["trigger"])
            risk = entry - od["sl"]
            p = {"name": name, "signal_date": od["signal_date"], "entry_date": day, "entry": entry,
                 "sl": od["sl"], "target": entry + TARGET_R * risk, "sessions": 1}
            del st["orders"][t]
            st["positions"][t] = p
            alert(f"✅ INSIDE WEJŚCIE – {name}: zlecenie wykonane {day} po {fmt(entry)}"
                  f"{' (luka nad poziomem)' if o > od['trigger'] else ''}\n"
                  f"SL {fmt(p['sl'])} (−{risk / entry * 100:.2f}%), cel {TARGET_R:g}R {fmt(p['target'])} "
                  f"(+{TARGET_R * risk / entry * 100:.2f}%), wyjście najpóźniej na zamknięciu "
                  f"{MAX_SESSIONS}. sesji{note}", "wejscie")
            manage_pos(st, t, b, day, entry_bar=True)
        elif od["sessions"] >= ORDER_SESSIONS:
            alert(f"⚪ INSIDE WYGASŁ – {name}: brak wybicia {fmt(od['trigger'])} przez {ORDER_SESSIONS} sesje. "
                  f"Usuń zlecenie.{note}", "anulowany")
            del st["orders"][t]

    # 3) nowy sygnał na tej świecy (tylko gdy indeks wolny)
    if t in st["positions"] or t in st["orders"] or i < 15:
        return
    mh, ml = float(df["High"].iloc[i - 1]), float(df["Low"].iloc[i - 1])
    if not (h < mh and l > ml):
        return
    risk = mh - ml
    a = float(atr.iloc[i])
    if np.isnan(a) or risk < MIN_RISK_ATR * a:
        return
    st["orders"][t] = {"name": name, "signal_date": day, "trigger": mh, "sl": ml, "sessions": 0}
    up = (mh / c - 1) * 100
    alert(f"🟢 INSIDE ZLECENIE – {name}\n"
          f"Inside bar {day}: świeca w zakresie poprzedniej ({fmt(ml)}–{fmt(mh)}), zamknięcie {fmt(c)}\n"
          f"Kup stop: {fmt(mh)} (+{up:.2f}% od zamknięcia), ważne {ORDER_SESSIONS} sesje\n"
          f"SL: {fmt(ml)} (−{risk / mh * 100:.2f}% od wejścia), cel {TARGET_R:g}R ≈ {fmt(mh + TARGET_R * risk)} "
          f"(+{TARGET_R * risk / mh * 100:.2f}%)\n"
          f"Anuluj, jeśli cena zejdzie pod {fmt(ml)} (także gdy w tej samej sesji padnie {fmt(mh)}).{note}",
          "zlecenie")


def main():
    global SILENT
    st = load_state()
    fresh = []
    for t, (name, tz, close) in INDICES.items():
        df, src = load(t)
        if df is None:
            print(f"{name}: brak danych")
            continue
        df = closed_bars(df, tz, close)
        atr = atr14(df)
        days = df.index.strftime("%Y-%m-%d")
        last = st["checked"].get(t)
        if last is None:
            # pierwszy przebieg: przelicz po cichu ostatnie sesje, by odtworzyć zlecenia/pozycje
            new = list(range(max(16, len(df) - 15), len(df)))
            SILENT = True
            fresh.append(t)
        else:
            new = [i for i in range(max(16, len(df) - CATCHUP_SESSIONS), len(df)) if days[i] > last]
        for i in new:
            step(st, t, name, src, df, i, atr)
        SILENT = False
        st["checked"][t] = days[-1]
        print(f"{name} ({src}): ostatnia sesja {days[-1]}, przetworzone sesje {len(new)}, "
              f"{'pozycja' if t in st['positions'] else 'zlecenie' if t in st['orders'] else '-'}")
    for t in fresh:
        # pozycji odtworzonych po cichu nikt nie dostał w alercie – nie śledzimy ich
        st["positions"].pop(t, None)
        if t in st["orders"]:
            od = st["orders"][t]
            alert(f"🟢 INSIDE ZLECENIE (aktywne) – {od['name']}: kup stop {fmt(od['trigger'])}, "
                  f"SL {fmt(od['sl'])}, sygnał {od['signal_date']}, ważne jeszcze "
                  f"{ORDER_SESSIONS - od['sessions']} sesje", "zlecenie")
    save_state(st)


if __name__ == "__main__":
    main()
