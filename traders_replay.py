"""Powtórka agenta TRADERS na historii: jakie alerty agent wysłałby od początku roku.

Używa tej samej logiki co traders_agent.py (process_group), ale na świeżym stanie,
bez zapisu do state/ ani alerts/. Wyniki: traders/sygnaly_<rok>/.

Użycie:  python traders_replay.py [--od 2026-01-01]
"""
import argparse
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

import traders_agent as A


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--od", default=f"{datetime.now().year}-01-01")
    args = ap.parse_args()
    start = args.od
    out_dir = A.ROOT / "traders" / f"sygnaly_{start[:4]}"
    out_dir.mkdir(parents=True, exist_ok=True)

    log = []
    A.alert = lambda msg, kind: log.append({"kind": kind, "text": msg})
    A.CATCHUP_MAX = 100000
    last_day = (datetime.fromisoformat(start) - timedelta(days=1)).date().isoformat()
    st = {"scanned": {g: last_day for g in A.GROUPS}, "signals": [], "positions": [], "closed": []}
    now = datetime.now(ZoneInfo("UTC"))
    for group, cfg in A.GROUPS.items():
        cut = A.cutoff(cfg, now)
        frames = A.download(cfg["tickers"], period="3y")
        n0 = len(log)
        A.process_group(group, cfg, st, frames, cut)
        for r in log[n0:]:
            r["group"] = group

    # alerty
    rows = []
    for r in log:
        first = r["text"].split("\n")[0]
        m = re.search(r"\[(.+?)\] – (.+?) \(", first)
        dates = re.findall(r"\((\d{4}-\d{2}-\d{2})\)", r["text"])
        rows.append({"data": dates[-1] if dates else "", "grupa": r["group"], "rodzaj": r["kind"],
                     "strategia": m.group(1) if m else "", "instrument": m.group(2) if m else "",
                     "tekst": r["text"].replace("\n", " | ")})
    al = pd.DataFrame(rows)
    al.to_csv(out_dir / "alerty.csv", index=False)

    # transakcje (zamknięte + otwarte)
    tr = [{**c, "status": "zamknięta"} for c in st["closed"]] + \
         [{**p, "status": "otwarta"} for p in st["positions"]]
    td = pd.DataFrame(tr)
    if len(td):
        td = td.drop(columns=[c for c in ("checked", "pending_exit") if c in td], errors="ignore")
        td = td.sort_values("signal_date")
    td.to_csv(out_dir / "transakcje.csv", index=False)

    # podsumowanie
    L = [f"# Agent TRADERS – powtórka od {start} (stan na {now:%Y-%m-%d %H:%M} UTC)", ""]
    kup = al[al["rodzaj"] == "kup"] if len(al) else al
    L.append(f"Sygnałów KUP: **{len(kup)}**, anulowanych: "
             f"{int((al['rodzaj'] == 'anulowany').sum()) if len(al) else 0}, "
             f"zamkniętych transakcji: {len(st['closed'])}, otwartych pozycji: {len(st['positions'])}")
    L.append("")
    if len(kup):
        L += ["## Sygnały KUP wg strategii i rynku", "", "| Strategia | Rynek | Sygnały |", "|---|---|---|"]
        for (s, g), n in kup.groupby(["strategia", "grupa"]).size().items():
            L.append(f"| {s} | {g} | {n} |")
        L += ["", "## Sygnały KUP wg miesiąca", "", "| Miesiąc | Sygnały |", "|---|---|"]
        for mth, n in kup.groupby(kup["data"].str[:7]).size().items():
            L.append(f"| {mth} | {n} |")
    cl = pd.DataFrame(st["closed"])
    if len(cl):
        L += ["", "## Zamknięte transakcje (wynik bez kosztów)", "",
              "| Strategia | Transakcje | Zyskowne | Śr. wynik % | Suma % |", "|---|---|---|---|---|"]
        for s, g in cl.groupby("strategy"):
            L.append(f"| {s} | {len(g)} | {int((g['ret_pct'] > 0).sum())} | "
                     f"{g['ret_pct'].mean():+.2f} | {g['ret_pct'].sum():+.2f} |")
    (out_dir / "podsumowanie.md").write_text("\n".join(L) + "\n")
    print("\n".join(L))
    (out_dir / "stan.json").write_text(json.dumps(st, indent=1, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
