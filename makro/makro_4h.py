"""Reakcja DAX i indeksów USA na ważne dane makro na świecach 4H.

Dane: świece 1h z Yahoo (ok. 2 lata), łączone w świece 4H czasu polskiego (0, 4, 8, 12, 16, 20).
  ^GDAXI – DAX kasowy (9:00–17:30), ES=F / NQ=F – futures na S&P 500 i Nasdaq 100 (prawie całą dobę).
Porównanie: świece z publikacją kontra te same godziny w dniach bez ważnych danych.

Użycie:  python makro/makro_4h.py [--out makro/wyniki] [--bez-pobierania]
"""
import argparse
import time
from pathlib import Path

import numpy as np
import pandas as pd

TZ = "Europe/Warsaw"
START = "2025-01-01"  # od kiedy jest lista publikacji; wcześniej nie da się odróżnić zwykłych dni
TICKERS = {"DAX": "^GDAXI", "S&P 500": "ES=F", "Nasdaq 100": "NQ=F"}

# (godzina lokalna, strefa, daty). Daty 2025 uwzględniają opóźnienia po shutdownie w USA.
# ISM 2026: pierwszy dzień roboczy miesiąca (styczeń: 5.01).
EVENTS = {
    "Inflacja USA": ("08:30", "America/New_York", """
        2025-01-15 2025-02-12 2025-03-12 2025-04-10 2025-05-13 2025-06-11 2025-07-15 2025-08-12
        2025-09-11 2025-10-24 2025-12-18
        2026-01-13 2026-02-13 2026-03-11 2026-04-10 2026-05-12 2026-06-10 2026-07-14 2026-08-12
        2026-09-11 2026-10-14 2026-11-10 2026-12-10"""),
    "Rynek pracy USA": ("08:30", "America/New_York", """
        2025-01-10 2025-02-07 2025-03-07 2025-04-04 2025-05-02 2025-06-06 2025-07-03 2025-08-01
        2025-09-05 2025-11-20 2025-12-16
        2026-01-09 2026-02-11 2026-03-06 2026-04-03 2026-05-08 2026-06-05 2026-07-02 2026-08-07
        2026-09-04 2026-10-02 2026-11-06 2026-12-04"""),
    "ISM przemysł USA": ("10:00", "America/New_York", """
        2025-01-03 2025-02-03 2025-03-03 2025-04-01 2025-05-01 2025-06-02 2025-07-01 2025-08-01
        2025-09-02 2025-10-01 2025-11-03 2025-12-01
        2026-01-05 2026-02-02 2026-03-02 2026-04-01 2026-05-01 2026-06-01 2026-07-01 2026-08-03
        2026-09-01 2026-10-01 2026-11-02 2026-12-01"""),
    "Fed": ("14:00", "America/New_York", """
        2025-01-29 2025-03-19 2025-05-07 2025-06-18 2025-07-30 2025-09-17 2025-10-29 2025-12-10
        2026-01-28 2026-03-18 2026-04-29 2026-06-17 2026-07-29 2026-09-16 2026-10-28 2026-12-09"""),
    "EBC": ("14:15", "Europe/Berlin", """
        2025-01-30 2025-03-06 2025-04-17 2025-06-05 2025-07-24 2025-09-11 2025-10-30 2025-12-18
        2026-02-05 2026-03-19 2026-04-30 2026-06-11 2026-07-23 2026-09-10 2026-10-29 2026-12-17"""),
}


def event_times() -> pd.DataFrame:
    rows = []
    for name, (hhmm, tz, days) in EVENTS.items():
        for d in days.split():
            rows.append((name, pd.Timestamp(f"{d} {hhmm}", tz=tz).tz_convert(TZ)))
    ev = pd.DataFrame(rows, columns=["dane", "czas"]).sort_values("czas", ignore_index=True)
    ev["swieca"] = ev["czas"].map(lambda t: t.normalize() + pd.Timedelta(hours=t.hour // 4 * 4)
                                  if t.normalize().utcoffset() == t.utcoffset()
                                  else t.replace(hour=t.hour // 4 * 4, minute=0))
    return ev


def fetch(ticker: str, tries: int = 4) -> pd.DataFrame:
    import yfinance as yf
    for k in range(tries):
        try:
            df = yf.download(ticker, period="729d", interval="1h", auto_adjust=False,
                             progress=False, threads=False)
            if len(df):
                if isinstance(df.columns, pd.MultiIndex):
                    df.columns = df.columns.get_level_values(0)
                df = df[["Open", "High", "Low", "Close"]].dropna()
                if df.index.tz is None:
                    df.index = df.index.tz_localize("UTC")
                df.index = df.index.tz_convert(TZ)
                df.index.name = "czas"
                return df
        except Exception as e:  # sieć / limit Yahoo – próbujemy ponownie
            print(f"{ticker}: próba {k + 1} – {e}")
        time.sleep(10 * (k + 1))
    raise SystemExit(f"Brak danych 1h dla {ticker}")


def to_4h(h1: pd.DataFrame) -> pd.DataFrame:
    key = [t.replace(hour=t.hour // 4 * 4, minute=0, second=0, microsecond=0) for t in h1.index]
    g = h1.groupby(pd.DatetimeIndex(key, name="swieca"))
    o = g.agg(Open=("Open", "first"), High=("High", "max"), Low=("Low", "min"), Close=("Close", "last"))
    o["n"] = g.size()
    o["ret"] = 100 * (o.Close / o.Open - 1)
    o["zakres"] = 100 * (o.High / o.Low - 1)
    o["nast"] = o.ret.shift(-1)                              # kolejna świeca 4H
    o["luka_nast"] = 100 * (o.Open.shift(-1) / o.Close - 1)  # luka do kolejnej świecy
    return o


def table(df: pd.DataFrame) -> str:
    cols = [str(c) for c in df.columns]
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join("–" if isinstance(v, float) and np.isnan(v) else str(v) for v in r) + " |"
            for r in df.itertuples(index=False)]
    return "\n".join(out)


def med(x):
    x = pd.Series(x).dropna()
    return round(float(x.abs().median()), 2) if len(x) else np.nan


def analyse(bars: dict, ev: pd.DataFrame):
    dax, spx, ndx = bars["DAX"], bars["S&P 500"], bars["Nasdaq 100"]
    J = pd.DataFrame({"DAX": dax.ret, "S&P 500": spx.ret, "Nasdaq 100": ndx.ret})
    ev_days = {t.normalize() for t in ev.czas}
    quiet = pd.Series([t.normalize() not in ev_days for t in J.index], index=J.index)
    first, last = J.dropna().index[[0, -1]]
    ev = ev[(ev.swieca >= first) & (ev.swieca <= last)]
    rows, det, cont = [], [], []
    for name, g in ev.groupby("dane", sort=False):
        hrs = sorted({t.hour for t in g.swieca})
        b = J[quiet & J.index.hour.isin(hrs)]
        e = J.reindex(pd.DatetimeIndex(g.swieca))
        two = e[["DAX", "S&P 500"]].dropna()
        q2 = b[["DAX", "S&P 500"]].dropna()
        rows.append({
            "Dane": name, "Świeca": "/".join(f"{h}–{h + 4}" for h in hrs), "Liczba": len(e.dropna(how="all")),
            "DAX ruch %": med(e.DAX), "DAX zwykle %": med(b.DAX),
            "S&P ruch %": med(e["S&P 500"]), "S&P zwykle %": med(b["S&P 500"]),
            "Nasdaq ruch %": med(e["Nasdaq 100"]), "Nasdaq zwykle %": med(b["Nasdaq 100"]),
            "Korelacja DAX–S&P": round(two.corr().iloc[0, 1], 2) if len(two) > 4 else np.nan,
            "Korelacja zwykle": round(q2.corr().iloc[0, 1], 2) if len(q2) > 4 else np.nan,
        })
        for lab, o in bars.items():
            z = o.reindex(pd.DatetimeIndex(g.swieca)).dropna(subset=["ret", "nast"])
            z = z[z.ret != 0]
            s = np.sign(z.ret)
            if len(z):
                cont.append({"Dane": name, "Indeks": lab, "Liczba": len(z),
                             "Kontynuacja %": round(100 * float((s == np.sign(z.nast)).mean())),
                             "Śr. wynik z kierunkiem %": round(float((s * z.nast).mean()), 2),
                             "Mediana %": round(float((s * z.nast).median()), 2)})
        for t, c in zip(g.czas, g.swieca):
            r = {"dane": name, "czas": t.strftime("%Y-%m-%d %H:%M"), "swieca": c.strftime("%H:%M")}
            for lab, o in bars.items():
                if c in o.index:
                    r[lab], r[lab + " nast"] = round(o.ret[c], 2), round(o.nast[c], 2)
            det.append(r)
    # Fed: decyzja po zamknięciu Xetry – liczymy lukę i pierwszą godzinę kolejnej sesji w dziennym ujęciu
    d_close = dax.Close.groupby(dax.index.normalize()).last()
    d_open = dax.Open.groupby(dax.index.normalize()).first()
    fed = []
    for t in ev[ev.dane == "Fed"].czas:
        p = d_close[d_close.index <= t.normalize()]
        n = d_close[d_close.index > t.normalize()]
        if len(p) and len(n):
            fed.append((100 * (d_open[n.index[0]] / p.iloc[-1] - 1), 100 * (n.iloc[0] / d_open[n.index[0]] - 1)))
    gaps = (100 * (d_open / d_close.shift(1) - 1)).dropna()
    sess = (100 * (d_close / d_open - 1)).dropna()
    fed = pd.DataFrame(fed, columns=["luka", "sesja"])
    return pd.DataFrame(rows), pd.DataFrame(cont), pd.DataFrame(det), (fed, gaps, sess), (first, last)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="makro/wyniki")
    ap.add_argument("--bez-pobierania", action="store_true", help="użyj zapisanych świec 1h")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    bars = {}
    for lab, tk in TICKERS.items():
        f = out / f"h1_{tk.strip('^').replace('=', '')}.csv.gz"
        if a.bez_pobierania:
            h1 = pd.read_csv(f)
            h1.index = pd.DatetimeIndex(pd.to_datetime(h1.pop("czas"), utc=True)).tz_convert(TZ)
        else:
            h1 = fetch(tk)
            h1.round(2).to_csv(f)
        print(lab, tk, len(h1), h1.index[0], h1.index[-1])
        bars[lab] = to_4h(h1[h1.index >= pd.Timestamp(START, tz=TZ)])
    summ, cont, det, (fed, gaps, sess), (d0, d1) = analyse(bars, event_times())
    det.to_csv(out / "zdarzenia.csv", index=False)
    md = ["# Dane makro a DAX i indeksy USA – świece 4H", "",
          f"Okres: {d0:%Y-%m-%d} – {d1:%Y-%m-%d}. Ruch = mediana |zamknięcie/otwarcie − 1| świecy 4H z publikacją "
          "(czas polski). „Zwykle” = te same godziny w dniach bez ważnych danych.", "",
          "## Świeca z publikacją", "", table(summ), "",
          "## Następna świeca 4H: czy ruch jest kontynuowany", "",
          "Wynik z kierunkiem = zwrot kolejnej świecy, gdy gramy zgodnie ze świecą z danymi (bez kosztów).", "",
          table(cont), "", "## DAX na sesji po decyzji Fed", ""]
    if len(fed):
        md += [f"- Zdarzeń: {len(fed)}",
               f"- Luka na otwarciu: {med(fed.luka)}% (zwykle {med(gaps)}%)",
               f"- Ruch od otwarcia do zamknięcia: {med(fed.sesja)}% (zwykle {med(sess)}%)"]
    (out / "makro_4h.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print("\n".join(md))


if __name__ == "__main__":
    main()
