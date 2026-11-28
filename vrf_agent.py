"""Agent VRF – Wolumenowa Formacja Odwrócenia, alerty na Telegram i do Claude.

Uruchamiany co 15 min (GitHub Actions). W każdym przebiegu, osobno dla GPW i USA:
  1. Po zamknięciu sesji (raz dziennie) skanuje zamkniętą świecę dzienną -> alert "VRF".
  2. W trakcie kolejnych sesji pilnuje potwierdzenia (wybicie max/min świecy
     sygnałowej) -> alert "VRF POTW" z wejściem, SL i celami 1R/2R/3R.
  3. Sygnał wygasa po CONFIRM_BARS sesjach albo gdy cena przebije świecę w złą stronę.
  4. (INTRADAY_ALERTS) W trakcie sesji: wczesny alert "VRF wczesny", gdy wolumen od otwarcia
     przekroczy VOL_MULT × średnia z 20 poprzednich sesji, a pozostałe warunki są spełnione
     na bieżącej świecy. To ostrzeżenie – sygnał ostateczny przychodzi po zamknięciu.
Stan (oczekujące sygnały, daty skanów) trzymany w state/vrf_state.json.
Każdy alert dopisywany jest też do alerts/alerts.jsonl – stamtąd czyta je zadanie w Claude.
"""
import json
import os
import sys
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

import config as C
from vrf_core import add_indicators, detect, download as dl, intraday_check

STATE_FILE = Path(__file__).parent / "state" / "vrf_state.json"
ALERTS_FILE = Path(__file__).parent / "alerts" / "alerts.jsonl"
ALERTS_KEEP = 300  # tyle ostatnich alertów trzymamy w pliku
SCAN_DELAY_MIN = 25  # Yahoo ma ~15 min opóźnienia dla GPW


# ---------- pomocnicze ----------
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"scanned": {}, "pending": [], "early": {}}


def save_state(st):
    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(st, indent=2, ensure_ascii=False))


def log_alert(msg: str, kind: str):
    """Dopisuje alert do alerts/alerts.jsonl (czytane przez zaplanowane zadanie w Claude)."""
    ALERTS_FILE.parent.mkdir(exist_ok=True)
    lines = ALERTS_FILE.read_text().splitlines() if ALERTS_FILE.exists() else []
    plain = msg.replace("<b>", "").replace("</b>", "")
    lines.append(json.dumps({"ts": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                             "kind": kind, "text": plain}, ensure_ascii=False))
    ALERTS_FILE.write_text("\n".join(lines[-ALERTS_KEEP:]) + "\n")


def tg(msg: str, kind: str = "info"):
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    print(msg, "\n---")
    log_alert(msg, kind)
    if not C.TELEGRAM_ENABLED or not token or not chat:
        return
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": msg, "parse_mode": "HTML"}, timeout=20)
    except Exception as e:
        print("Telegram error:", e)


def hm(s):
    h, m = map(int, s.split(":"))
    return time(h, m)


def fmt(x):
    return f"{x:,.2f}".replace(",", " ")


def download(tickers, period):
    return dl(tickers, period)


def name(t):
    return t.replace(".WA", "")


# ---------- 1. skan po zamknięciu ----------
def eod_scan(market, cfg, st, today):
    frames = download(cfg["tickers"], "6mo")
    # wygaszanie: każda nowa zamknięta sesja zmniejsza licznik
    for p in st["pending"]:
        if p["market"] == market and p["date"] < today:
            p["bars_left"] -= 1
    expired = [p for p in st["pending"] if p["market"] == market and p["bars_left"] <= 0]
    for p in expired:
        print(f"Wygasł: {p['ticker']} {p['date']}")
    st["pending"] = [p for p in st["pending"] if p not in expired]

    hits = []
    for t, df in frames.items():
        if df.index[-1].date().isoformat() != today:
            continue  # brak dzisiejszej świecy (święto / brak danych)
        d = detect(df)
        row = d.iloc[-1]
        if row["signal"] == 0:
            continue
        side = "LONG" if row["signal"] == 1 else "SHORT"
        if side == "SHORT" and C.SHORT_MODE == "off":
            continue
        hits.append((t, side, row))
        if side == "SHORT" and C.SHORT_MODE == "info":
            continue  # tylko informacja, bez śledzenia potwierdzenia
        st["pending"].append({
            "market": market, "ticker": t, "side": side, "date": today,
            "high": float(row["High"]), "low": float(row["Low"]),
            "bars_left": C.CONFIRM_BARS,
        })

    for t, side, r in hits:
        trig = r["High"] if side == "LONG" else r["Low"]
        sl = r["Low"] if side == "LONG" else r["High"]
        arrow = "🟢" if side == "LONG" else "🔴"
        if side == "SHORT" and C.SHORT_MODE == "info":
            tg(kind="vrf", msg=f"ℹ️ VRF SHORT (info, bez POTW) – {name(t)}: wolumen {r['vol_ratio']:.1f}× średniej, "
               f"zamknięcie {fmt(r['Close'])}. W backteście GPW SHORT nie miał przewagi.")
            continue
        tg(kind="vrf", msg=f"{arrow} <b>VRF {side}</b> {'(KEY REVERSAL) ' if r['key'] else ''}– <b>{name(t)}</b>\n"
           f"Kulminacja wolumenu: {r['vol_ratio']:.1f}× średniej 20 sesji\n"
           f"Zamknięcie {fmt(r['Close'])} ({r['close_pos']*100:.0f}% zakresu świecy)\n"
           f"Czekam na potwierdzenie: {'wybicie powyżej' if side=='LONG' else 'zejście poniżej'} "
           f"{fmt(trig)} w ciągu {C.CONFIRM_BARS} sesji\nSL: {fmt(sl)}")
    print(f"{market}: skan {today}, sygnałów {len(hits)}")


# ---------- 2. potwierdzenia w trakcie sesji ----------
def check_confirmations(market, st, today):
    pend = [p for p in st["pending"] if p["market"] == market and p["date"] < today]
    if not pend:
        return
    frames = download(sorted({p["ticker"] for p in pend}), "5d")
    done = []
    for p in pend:
        df = frames.get(p["ticker"])
        if df is None or df.index[-1].date().isoformat() != today:
            continue
        bar = df.iloc[-1]
        hi, lo, last = float(bar["High"]), float(bar["Low"]), float(bar["Close"])
        if p["side"] == "LONG":
            confirmed, broken = hi > p["high"], lo < p["low"]
            entry, sl = p["high"], p["low"]
        else:
            confirmed, broken = lo < p["low"], hi > p["high"]
            entry, sl = p["low"], p["high"]
        r = abs(entry - sl)
        if confirmed and not broken:
            sgn = 1 if p["side"] == "LONG" else -1
            k = C.MAIN_TARGET_R
            others = " | ".join(f"{x}R {fmt(entry+sgn*x*r)}" for x in (1, 2, 3) if x != k)
            tg(kind="potw", msg=f"✅ <b>VRF POTW {p['side']}</b> – <b>{name(p['ticker'])}</b> (świeca z {p['date']})\n"
               f"Wejście: {fmt(entry)} | teraz {fmt(last)}\nSL: {fmt(sl)} (ryzyko {r/entry*100:.1f}%)\n"
               f"🎯 <b>Cel {k}R: {fmt(entry+sgn*k*r)}</b>\nPośrednie: {others}")
            done.append(p)
        elif broken:
            tg(kind="anulowany", msg=f"⚪ VRF anulowany – {name(p['ticker'])} ({p['side']}, {p['date']}): "
               f"cena przebiła świecę sygnałową w złą stronę")
            done.append(p)
    st["pending"] = [p for p in st["pending"] if p not in done]


# ---------- 4. wczesny alert w trakcie sesji ----------
def intraday_scan(market, cfg, st, today):
    early = st.setdefault("early", {})
    sent = early.get(market, {})
    if sent.get("date") != today:
        sent = {"date": today, "tickers": []}
    frames = download(cfg["tickers"], "6mo")
    n = 0
    for t, df in frames.items():
        if t in sent["tickers"] or df.index[-1].date().isoformat() != today:
            continue
        d = add_indicators(df)
        row = d.iloc[-1]
        bar = df.iloc[-1]
        side = intraday_check(row, float(bar["Volume"]), float(bar["High"]),
                              float(bar["Low"]), float(bar["Close"]))
        if side == 0 or (side == -1 and C.SHORT_MODE == "off"):
            continue
        ratio = float(bar["Volume"]) / float(row["vol_sma_prev"])
        label = "LONG" if side == 1 else "SHORT"
        tg(kind="wczesny", msg=f"⏳ <b>VRF wczesny {label}</b> – <b>{name(t)}</b>\n"
           f"Wolumen od otwarcia: {ratio:.1f}× średniej z 20 poprzednich sesji\n"
           f"Cena {fmt(float(bar['Close']))}, zakres dnia {fmt(float(bar['Low']))}–{fmt(float(bar['High']))}\n"
           f"Świeca jeszcze otwarta – sygnał ostateczny po zamknięciu sesji.")
        sent["tickers"].append(t)
        n += 1
    early[market] = sent
    print(f"{market}: skan w trakcie sesji, wczesnych alertów {n}")


# ---------- main ----------
def main():
    st = load_state()
    force = "--scan" in sys.argv  # ręczny skan ostatniej świecy
    for market, cfg in C.MARKETS.items():
        tz = ZoneInfo(cfg["tz"])
        now = datetime.now(tz)
        if now.weekday() >= 5:
            continue
        today = now.date().isoformat()
        o, c = hm(cfg["open"]), hm(cfg["close"])
        in_session = o <= now.time() <= c
        after_close = now >= datetime.combine(now.date(), c, tz) + timedelta(minutes=SCAN_DELAY_MIN)

        if in_session:
            check_confirmations(market, st, today)
            if C.INTRADAY_ALERTS:
                intraday_scan(market, cfg, st, today)
        if (after_close or force) and st["scanned"].get(market) != today:
            check_confirmations(market, st, today)  # domknięcie dnia przed skanem
            eod_scan(market, cfg, st, today)
            st["scanned"][market] = today
    save_state(st)


if __name__ == "__main__":
    main()
