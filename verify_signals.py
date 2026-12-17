"""Weryfikacja skuteczności wszystkich wysłanych sygnałów (VRF, WYPRZEDANIE, TRADERS, INSIDE).

Źródła sygnałów:
  * alerts/*.jsonl – także wersje z całej historii gita (alerty z czasów Telegrama),
  * state/inside_state.json – zamknięte transakcje INSIDE sprzed logowania do jsonl.

Każdy sygnał jest odtwarzany regułami swojego agenta w dwóch trybach:
  1D – świece dzienne, jak liczy agent (gdy w jednej świecy padają dwa poziomy: wersja konserwatywna),
  4H – te same reguły, ale poziomy intraday (wejście stop, SL, cel) sprawdzane na świecach 4H
       (z 1h Yahoo, po 4 godziny od otwarcia sesji), więc wiadomo, co padło pierwsze.
       Reguły na zamknięciu (SMA5, SMA50, limit sesji) zawsze liczone na zamknięciu dnia.
Wynik: verify/raport.md i verify/wyniki.csv. Bez kosztów transakcyjnych.
"""
import json
import re
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import yfinance as yf
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import config as C
from inside_agent import INDICES, WIG20_SOURCES

ROOT = Path(__file__).parent
OUT = ROOT / "verify"
NUM = r"(\d{1,3}(?: \d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"


def num(s):
    return float(s.replace(" ", ""))


# ------------------------------------------------------------------ sygnały
def all_alert_lines(fname):
    """Linie pliku alertów z wersji bieżącej i wszystkich wersji w historii gita."""
    lines = set()
    p = ROOT / "alerts" / fname
    if p.exists():
        lines |= set(p.read_text().splitlines())
    try:
        revs = subprocess.run(["git", "log", "--format=%H", "--", f"alerts/{fname}"], cwd=ROOT,
                              capture_output=True, text=True).stdout.split()
        for r in revs:
            out = subprocess.run(["git", "show", f"{r}:alerts/{fname}"], cwd=ROOT,
                                 capture_output=True, text=True).stdout
            lines |= set(out.splitlines())
    except Exception as e:  # noqa
        print("git:", e)
    recs = []
    for l in lines:
        l = l.strip()
        if not l:
            continue
        try:
            recs.append(json.loads(l))
        except Exception:
            pass
    return sorted(recs, key=lambda d: d["ts"])


INSIDE_BY_NAME = {v[0]: k for k, v in INDICES.items()}
TZ = {"USA": "America/New_York", "GPW": "Europe/Warsaw"}


def local_date(ts, tz):
    return pd.Timestamp(ts).tz_convert(tz).strftime("%Y-%m-%d")


def collect():
    sigs = []
    # VRF
    for d in all_alert_lines("alerts.jsonl"):
        if d["kind"] != "vrf":
            continue
        t = d["text"]
        m = re.search(r"VRF (LONG|SHORT)(?: \(KEY REVERSAL\))? – (\S+)", t)
        tr = re.search(r"wybicie (?:powyżej|poniżej) " + NUM, t)
        sl = re.search(r"SL: " + NUM, t)
        if not (m and tr and sl):
            continue
        name = m.group(2)
        mkt = "USA" if name in C.SP100 else "GPW"
        sigs.append({"agent": "VRF", "name": name, "ticker": name if mkt == "USA" else f"{name}.WA",
                     "side": m.group(1), "signal_date": None, "ts": d["ts"], "tz": TZ[mkt],
                     "entry_type": "stop", "trigger": num(tr.group(1)), "sl": num(sl.group(1)),
                     "valid": C.CONFIRM_BARS if hasattr(C, "CONFIRM_BARS") else 3,
                     "cancel_same_bar": True, "targets_R": [1, 2, 3], "time_exit": 10,
                     "source": "alert"})
    # WYPRZEDANIE
    for d in all_alert_lines("wyprzedanie.jsonl"):
        if d["kind"] != "kup":
            continue
        t = d["text"]
        m = re.search(r"\[(\w+)\] – (\S+) \((USA|GPW)\)", t)
        if not m:
            continue
        rule, name, mkt = m.groups()
        off = re.search(r"wejście − " + NUM, t)
        sigs.append({"agent": "WYPRZEDANIE", "strategy": rule, "name": name,
                     "ticker": name if mkt == "USA" else f"{name}.WA", "signal_date": None,
                     "ts": d["ts"], "tz": TZ[mkt], "entry_type": "open",
                     "sl_offset": num(off.group(1)) if off else None, "close_rule": "sma5",
                     "time_exit": 10, "source": "alert"})
    # TRADERS
    for d in all_alert_lines("traders.jsonl"):
        if d["kind"] != "kup":
            continue
        t = d["text"]
        m = re.search(r"\[(.+?)\] – (.+) \((GPW|USA|FX|SUROWCE|INDEKSY)\)\n", t)
        dt = re.search(r"\((\d{4}-\d{2}-\d{2})\)\. Kupno", t)
        if not (m and dt):
            continue
        strat, name, grp = m.groups()
        inner = re.search(r"\((.+)\)$", name)
        if inner:
            tick = inner.group(1)
        elif grp == "GPW":
            tick = f"{name}.WA"
        elif grp == "FX":
            tick = f"{name}=X"
        else:
            tick = name
        s = {"agent": "TRADERS", "strategy": strat, "name": f"{name} ({grp})", "ticker": tick,
             "signal_date": dt.group(1), "entry_type": "open", "close_rule": "sma50_next_open",
             "time_exit": None, "source": "alert"}
        if strat.startswith("Minervini"):
            s["sl_abs"] = num(re.search(r"SL: " + NUM, t).group(1))
        else:
            s["sl_pct"] = 0.08
        tg = re.search(r"Cel: " + NUM, t)
        s["target_abs"] = num(tg.group(1)) if tg else None
        sigs.append(s)
    # INSIDE
    seen = set()
    for d in all_alert_lines("inside.jsonl"):
        if d["kind"] != "zlecenie":
            continue
        t = d["text"]
        m = re.search(r"INSIDE ZLECENIE(?: \(aktywne\))? – (.+?)(?:\n|:)", t)
        dt = re.search(r"(?:Inside bar|sygnał) (\d{4}-\d{2}-\d{2})", t)
        tr = re.search(r"[Kk]up stop:? " + NUM, t)
        sl = re.search(r"SL:? " + NUM, t)
        if not (m and dt and tr and sl):
            continue
        key = (m.group(1).strip(), dt.group(1))
        if key in seen:
            continue
        seen.add(key)
        sigs.append(inside_sig(key[0], key[1], num(tr.group(1)), num(sl.group(1)), "alert"))
    # INSIDE – zamknięte transakcje z pliku stanu, których nie ma w alertach (okres Telegrama)
    st = ROOT / "state" / "inside_state.json"
    if st.exists():
        for c in json.loads(st.read_text()).get("closed", []):
            key = (c["name"], c["signal_date"])
            if key in seen:
                continue
            seen.add(key)
            s = inside_sig(c["name"], c["signal_date"], c["entry"], c["sl"], "stan agenta (Telegram)")
            s["agent_result"] = f'{c["reason"]} {c["ret_pct"]:+.2f}% ({c["R"]:+.1f}R)'
            sigs.append(s)
    return sigs


def inside_sig(name, sdate, trig, sl, source):
    return {"agent": "INSIDE", "name": name, "ticker": INSIDE_BY_NAME.get(name, name),
            "signal_date": sdate, "entry_type": "stop", "trigger": trig, "sl": sl, "valid": 2,
            "cancel_same_bar": True, "targets_R": [2], "time_exit": 10, "side": "LONG",
            "source": source}


# ------------------------------------------------------------------ dane
_cache = {}


def _dl(sym, interval, period):
    for _ in range(3):
        try:
            df = yf.download(sym, period=period, interval=interval, auto_adjust=False,
                             progress=False, threads=False)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            df = df[["Open", "High", "Low", "Close"]].dropna()
            df = df[(df["High"] >= df["Low"]) & (df["Close"] > 0)]
            if len(df):
                return df
        except Exception as e:  # noqa
            print(f"{sym} {interval}: {e}")
    return None


def session_close(ticker):
    """Strefa i godzina zamknięcia sesji – niezamknięta dzisiejsza świeca nie wchodzi do reguł."""
    if ticker in INDICES:
        return INDICES[ticker][1], INDICES[ticker][2]
    if ticker.endswith(".WA"):
        return "Europe/Warsaw", "17:05"
    if ticker.endswith("=X"):
        return "UTC", "21:00"
    if ticker.endswith("=F"):
        return "America/New_York", "17:00"
    return "America/New_York", "16:00"


def drop_unfinished(d, ticker):
    tz, close = session_close(ticker)
    now = datetime.now(ZoneInfo(tz))
    h, m = map(int, close.split(":"))
    finished = now >= now.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(minutes=25)
    today = now.strftime("%Y-%m-%d")
    live = None
    if len(d) and d.index[-1] >= today and not finished:
        live = (d.index[-1], float(d["Close"].iloc[-1]))
        d = d.iloc[:-1]
    return d, live


def data(ticker):
    if ticker in _cache:
        return _cache[ticker]
    syms = WIG20_SOURCES if ticker == "WIG20" else [ticker]
    res = (None, None, None, None)
    for sym in syms:
        d = _dl(sym, "1d", "1y")
        if d is None:
            continue
        h = _dl(sym, "1h", "6mo")
        h4 = {}
        if h is not None:
            for day, g in h.groupby(h.index.strftime("%Y-%m-%d")):
                g = g.sort_index()
                grp = np.arange(len(g)) // 4
                agg = g.groupby(grp).agg({"Open": "first", "High": "max", "Low": "min", "Close": "last"})
                h4[day] = (list(agg.itertuples(index=False)), list(g.itertuples(index=False)))
        d.index = d.index.strftime("%Y-%m-%d")
        d = d[~d.index.duplicated(keep="last")]
        d, live = drop_unfinished(d, ticker)
        d = d.copy()
        d["sma5"] = d["Close"].rolling(5).mean()
        d["sma50"] = d["Close"].rolling(50).mean()
        h4 = {k: v for k, v in h4.items() if k <= d.index[-1]}
        res = (d, h4, sym, live)
        break
    _cache[ticker] = res
    return res


# ------------------------------------------------------------------ symulacja
_opens = {}


def _dl_open(ticker, day):
    """Otwarcie trwającej sesji (z 1h), gdy dzienna świeca jest jeszcze niezamknięta."""
    sym = data(ticker)[2]
    df = _dl(sym, "1d", "5d")
    df.index = df.index.strftime("%Y-%m-%d")
    return df.loc[day, "Open"] if day in df.index else np.nan


class Bar:
    def __init__(self, o, h, l, c):
        self.Open, self.High, self.Low, self.Close = o, h, l, c


def subbars(day, row, h4, mode):
    """Kolejne części sesji: 1D -> jedna świeca, 4H -> świece 4h (1h jako dogrywka)."""
    daily = Bar(row.Open, row.High, row.Low, row.Close)
    if mode == "1D" or day not in h4:
        return [daily], None
    bars4, bars1 = h4[day]
    return [Bar(b.Open, b.High, b.Low, b.Close) for b in bars4], [Bar(b.Open, b.High, b.Low, b.Close) for b in bars1]


def simulate(s, mode, target_R=None):
    d, h4, src, live = data(s["ticker"])
    r = {"mode": mode, "status": "brak danych", "src": src}
    if d is None:
        return r
    sdate = s["signal_date"]
    if sdate is None:   # sesja sygnału = ostatnia sesja nie późniejsza niż data alertu (czas giełdy)
        ld = local_date(s["ts"], s["tz"])
        prev = [x for x in d.index if x <= ld]
        if not prev:
            return r
        sdate = prev[-1]
        s["signal_date"] = sdate
    after = [x for x in d.index if x > sdate]
    flags = []
    entry = entry_day = None
    sl = target = None
    i0 = None

    # ---------- wejście
    if s["entry_type"] == "open":
        if not after:
            if live and live[0] > sdate:   # wejście na dzisiejszym otwarciu, sesja trwa
                entry_day = live[0]
                entry = float(_dl_open(s["ticker"], live[0]))
            else:
                return {**r, "status": "czeka na wejście"}
        else:
            entry_day = after[0]
            entry = float(d.loc[entry_day, "Open"])
        if s.get("sl_abs") is not None:
            sl = s["sl_abs"]
        elif s.get("sl_pct"):
            sl = entry * (1 - s["sl_pct"])
        elif s.get("sl_offset"):
            sl = entry - s["sl_offset"]
        target = s.get("target_abs")
        if s["agent"] == "TRADERS" and entry <= sl:
            return {**r, "status": "anulowany (otwarcie pod SL)", "entry_day": entry_day}
        i0 = 0
        start_sub = 0
    else:
        trig, sl = s["trigger"], s["sl"]
        risk = trig - sl
        R = target_R or s["targets_R"][-1]
        window = after[:s["valid"]]
        for day in window:
            row = d.loc[day]
            subs, ones = subbars(day, row, h4, mode)
            for k, b in enumerate(subs):
                up, dn = b.High >= trig, b.Low <= sl
                if up and dn:
                    first = None
                    if mode == "4H" and ones:   # dogrywka na świecach 1h tej części sesji
                        first = first_touch(ones[k * 4:(k + 1) * 4], trig, sl)
                    if mode == "1D" or first is None:
                        flags.append(f"{day}: wybicie i SL w tej samej świecy")
                        return {**r, "status": "anulowany", "cancel_day": day, "flags": flags}
                    if first == "sl":
                        return {**r, "status": "anulowany", "cancel_day": day, "flags": flags}
                    entry, entry_day, start_sub = max(b.Open, trig), day, k
                    break
                if dn:
                    return {**r, "status": "anulowany", "cancel_day": day}
                if up:
                    entry, entry_day, start_sub = max(b.Open, trig), day, k
                    break
            if entry is not None:
                break
        if entry is None:
            if len(window) < s["valid"]:
                return {**r, "status": f"czeka na wybicie (zostało {s['valid'] - len(window)} sesji)"}
            return {**r, "status": "wygasł (brak wybicia)"}
        if s["agent"] == "INSIDE":
            risk = entry - sl          # agent liczy cel od faktycznego wejścia
            target = entry + R * risk
        else:
            target = trig + R * risk   # VRF: cele z alertu POTW (od poziomu wybicia)
        i0 = 0

    # ---------- prowadzenie pozycji
    days = [x for x in d.index if x >= entry_day]
    if not days:   # wejście dziś, sesja jeszcze trwa
        if live:
            return {**done(r, s, entry, entry_day, live[1], f"{live[0]} (sesja trwa)", "otwarta", sl, 0.0, 0.0, flags),
                    "status": "otwarta"}
        return {**r, "status": "czeka na wejście"}
    mfe = mae = 0.0
    sessions = 0
    pending_exit = False
    for n, day in enumerate(days):
        row = d.loc[day]
        sessions += 1
        subs, ones = subbars(day, row, h4, mode)
        if n == 0:
            subs = subs[start_sub:] if s["entry_type"] == "stop" else subs
        if pending_exit:   # TRADERS: sprzedaż na otwarciu po zamknięciu pod SMA50
            return done(r, s, entry, entry_day, float(row.Open), day, "zamknięcie pod SMA50 → otwarcie", sl, mfe, mae, flags)
        for k, b in enumerate(subs):
            first_bar = (n == 0 and k == 0)
            mfe = max(mfe, (b.High / entry - 1) * 100)
            mae = min(mae, (b.Low / entry - 1) * 100)
            hit_sl = sl is not None and b.Low <= sl
            hit_tg = target is not None and b.High >= target
            if hit_sl and hit_tg:
                first = None
                if mode == "4H" and ones and not (n == 0 and s["entry_type"] == "stop" and k == 0):
                    first = first_touch(ones[(k + (start_sub if n == 0 else 0)) * 4:][:4], target, sl)
                if first == "up":
                    return done(r, s, entry, entry_day, target if first_bar else max(b.Open, target), day,
                                "cel", sl, mfe, mae, flags)
                flags.append(f"{day}: SL i cel w tej samej świecy – liczony SL")
            if hit_sl:
                px = sl if first_bar else min(b.Open, sl)
                return done(r, s, entry, entry_day, px, day, "SL", sl, mfe, mae, flags)
            if hit_tg:
                px = target if first_bar else max(b.Open, target)
                return done(r, s, entry, entry_day, px, day, "cel", sl, mfe, mae, flags)
        c = float(row.Close)
        rule = s.get("close_rule")
        if rule == "sma5" and c > float(row.sma5):
            return done(r, s, entry, entry_day, c, day, "zamknięcie nad SMA5", sl, mfe, mae, flags)
        if rule == "sma50_next_open" and c < float(row.sma50):
            pending_exit = True
            continue
        if s.get("time_exit") and sessions >= s["time_exit"]:
            return done(r, s, entry, entry_day, c, day, f"limit {s['time_exit']} sesji", sl, mfe, mae, flags)
    last, px = days[-1], float(d.loc[days[-1], "Close"])
    if live:   # wycena otwartej pozycji po bieżącej cenie (sesja jeszcze trwa)
        last, px = f"{live[0]} (sesja trwa)", live[1]
    res = done(r, s, entry, entry_day, px, last, "otwarta", sl, mfe, mae, flags)
    res["status"] = "otwarta"
    if pending_exit:
        res["reason"] = "otwarta – sprzedaż na najbliższym otwarciu (zamknięcie pod SMA50)"
    return res


def first_touch(bars, up_level, dn_level):
    for b in bars:
        u, dn = b.High >= up_level, b.Low <= dn_level
        if u and dn:
            return None
        if u:
            return "up"
        if dn:
            return "sl"
    return None


def done(r, s, entry, eday, px, xday, reason, sl, mfe, mae, flags):
    ret = (px / entry - 1) * 100
    R = (px - entry) / (entry - sl) if sl is not None and entry > sl else None
    return {**r, "status": "zamknięta", "entry": entry, "entry_day": eday, "exit": px, "exit_day": xday,
            "reason": reason, "ret": ret, "R": R, "mfe": mfe, "mae": mae, "flags": flags}


# ------------------------------------------------------------------ raport
def fmt(x, d=None):
    if d is None:
        d = 4 if isinstance(x, (int, float)) and abs(x) < 10 else 2
    return "–" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:,.{d}f}".replace(",", " ")


def pct(x):
    return "–" if x is None else f"{x:+.2f}%"


def cell(res):
    st = res["status"]
    if st in ("zamknięta", "otwarta"):
        base = f"{pct(res['ret'])}" + (f" ({res['R']:+.2f}R)" if res.get("R") is not None else "")
        why = res["reason"] if st == "zamknięta" else res.get("reason", "otwarta")
        return f"{base} – {why} {res['exit_day']}" + (" ⚠" if res.get("flags") else "")
    return st


def stats(rows, mode):
    closed = [x[mode] for x in rows if x[mode]["status"] == "zamknięta"]
    opened = [x[mode] for x in rows if x[mode]["status"] == "otwarta"]
    if not closed and not opened:
        return None
    rets = [c["ret"] for c in closed]
    Rs = [c["R"] for c in closed if c.get("R") is not None]
    wins = sum(1 for x in rets if x > 0)
    return {"n": len(closed), "wins": wins, "winrate": wins / len(closed) * 100 if closed else None,
            "sum": sum(rets), "avg": np.mean(rets) if rets else None, "sumR": sum(Rs) if Rs else None,
            "avgwin": np.mean([x for x in rets if x > 0]) if wins else None,
            "avgloss": np.mean([x for x in rets if x <= 0]) if len(rets) > wins else None,
            "open": len(opened), "open_sum": sum(o["ret"] for o in opened)}


def main():
    OUT.mkdir(exist_ok=True)
    sigs = collect()
    print(f"Sygnałów: {len(sigs)}")
    for s in sigs:
        if s["signal_date"] is None:
            d = data(s["ticker"])[0]
            if d is not None:
                ld = local_date(s["ts"], s["tz"])
                prev = [x for x in d.index if x <= ld]
                live = data(s["ticker"])[3]
                s["signal_date"] = live[0] if live and live[0] <= ld and (not prev or live[0] > prev[-1]) else (prev[-1] if prev else None)
    rows = []
    for s in sigs:
        if s["agent"] == "VRF":   # VRF: trzy warianty celu, główny 3R (jak w alercie POTW)
            for R in s["targets_R"]:
                rows.append({"sig": {**s, "variant": f"cel {R}R"}, "1D": simulate(s, "1D", R), "4H": simulate(s, "4H", R)})
        else:
            rows.append({"sig": s, "1D": simulate(s, "1D"), "4H": simulate(s, "4H")})

    # CSV
    recs = []
    for x in rows:
        s = x["sig"]
        for mode in ("1D", "4H"):
            r = x[mode]
            recs.append({"agent": s["agent"], "strategia": s.get("strategy") or s.get("variant", ""), "instrument": s["name"],
                         "ticker": r.get("src") or s["ticker"], "sygnal": s["signal_date"], "zrodlo": s["source"],
                         "tryb": mode, "status": r["status"], "wejscie_data": r.get("entry_day"), "wejscie": r.get("entry"),
                         "wyjscie_data": r.get("exit_day"), "wyjscie": r.get("exit"), "powod": r.get("reason"),
                         "wynik_pct": r.get("ret"), "wynik_R": r.get("R"), "max_zysk_pct": r.get("mfe"),
                         "max_strata_pct": r.get("mae"), "uwagi": "; ".join(r.get("flags", [])),
                         "wynik_agenta": s.get("agent_result", "")})
    pd.DataFrame(recs).to_csv(OUT / "wyniki.csv", index=False)

    # Markdown
    L = ["# Weryfikacja sygnałów VRF / WYPRZEDANIE / TRADERS / INSIDE", "",
         f"Wygenerowano: {pd.Timestamp.now(tz='Europe/Warsaw'):%Y-%m-%d %H:%M} (czas warszawski). Dane: Yahoo Finance. "
         "Wyniki w % od ceny wejścia, bez kosztów. **1D** – świece dzienne (dwa poziomy w jednej świecy → wersja "
         "konserwatywna, jak u agentów). **4H** – poziomy intraday sprawdzane na świecach 4H (dogrywka na 1h), "
         "reguły zamknięcia (SMA5, SMA50, limit sesji) na zamknięciu dnia. ⚠ – niejednoznaczna kolejność w świecy.", ""]
    L += ["## Podsumowanie (transakcje zamknięte)", "",
          "| Agent | Tryb | Zamknięte | Zyskowne | Skuteczność | Suma % | Średnio % | Śr. zysk | Śr. strata | Suma R | Otwarte | Otwarte suma % |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    groups = {}
    for x in rows:
        a = x["sig"]["agent"]
        if a == "VRF" and x["sig"]["variant"] != "cel 3R":
            continue   # do podsumowania wariant główny
        groups.setdefault(a, []).append(x)
    groups["RAZEM"] = [x for a in list(groups) for x in groups[a]]
    for a, xs in groups.items():
        for mode in ("1D", "4H"):
            st = stats(xs, mode)
            if not st:
                L.append(f"| {a} | {mode} | 0 | – | – | – | – | – | – | – | 0 | – |")
                continue
            L.append(f"| {a} | {mode} | {st['n']} | {st['wins']} | {fmt(st['winrate'], 0)}% | {pct(st['sum'])} | "
                     f"{pct(st['avg'])} | {pct(st['avgwin'])} | {pct(st['avgloss'])} | {fmt(st['sumR'], 2)} | "
                     f"{st['open']} | {pct(st['open_sum']) if st['open'] else '–'} |")
    L.append("")
    for a in ("VRF", "WYPRZEDANIE", "TRADERS", "INSIDE"):
        xs = [x for x in rows if x["sig"]["agent"] == a]
        if not xs:
            continue
        L += [f"## {a}", "", "| Sygnał | Instrument | Strategia | Źródło | Wejście (1D) | Wynik 1D | Wynik 4H | Max zysk / max strata (4H) |",
              "|---|---|---|---|---|---|---|---|"]
        for x in sorted(xs, key=lambda x: (x["sig"]["signal_date"] or "", x["sig"]["name"])):
            s, r1, r4 = x["sig"], x["1D"], x["4H"]
            ent = f"{fmt(r1['entry'])} ({r1['entry_day']})" if r1.get("entry") else "–"
            ex = f"{pct(r4.get('mfe'))} / {pct(r4.get('mae'))}" if r4.get("entry") else "–"
            src = s["source"] + (f": {s['agent_result']}" if s.get("agent_result") else "")
            L.append(f"| {s['signal_date']} | {s['name']} | {s.get('strategy') or s.get('variant', '')} | {src} | {ent} | "
                     f"{cell(r1)} | {cell(r4)} | {ex} |")
        L.append("")
    notes = [f"- {x['sig']['name']} {x['sig']['signal_date']} ({m}): {f}" for x in rows for m in ("1D", "4H")
             for f in x[m].get("flags", [])]
    if notes:
        L += ["## Uwagi", ""] + sorted(set(notes)) + [""]
    md = "\n".join(L)
    (OUT / "raport.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
