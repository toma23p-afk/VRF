"""Siatka wariantów TP/SL dla alertów EMA 9/26 (te same sygnały co weryfikuj.py).

SL = EMA26 ∓ k×ATR14, k ∈ {0.5, 1.0, 1.5}
TP = EMA9 z alertu  albo  wejście ± m×ryzyko, m ∈ {1, 1.5, 2}
Zbiór sygnałów stały dla wszystkich wariantów: EMA9 jeszcze przed ceną i wejście przed SL przy k=0.5.
Horyzont H4 30 / D1 20 / W1 10 świec; TP i SL w jednej świecy = SL; bez kosztów.
"""
from pathlib import Path

import pandas as pd

import weryfikuj as W

D = Path(__file__).parent
SLK = [0.5, 1.0, 1.5]
TPM = ["EMA9", 1.0, 1.5, 2.0]


def przygotuj(r):
    df = W.data(r["tick"], r["iv"])
    if df is None:
        return None
    ts = pd.Timestamp(r["bar"].replace("T", " ") + (":00" if "T" in r["bar"] else ""))
    pos = df.index.searchsorted(ts, side="right") - 1
    if pos < 0:
        return None
    row = df.iloc[pos]
    sgn = 1 if r["dir"] == "L" else -1
    e9 = r["e9"] if pd.notna(r["e9"]) else row["e9"]
    e26 = r["e26"] if pd.notna(r["e26"]) else row["e26"]
    if r["mod"] == "B":
        entry = e9 - r["od"] if sgn == 1 else e9 + r["od"]
    elif pd.notna(r["price"]):
        entry = r["price"]
    else:
        entry = row["Close"]
    atr = row["atr"]
    if (e9 - entry) * sgn <= 0 or (entry - (e26 - sgn * 0.5 * atr)) * sgn <= 0:
        return None
    nxt = df.iloc[pos + 1: pos + 1 + W.HOR[r["iv"]]]
    if nxt.empty:
        return None
    if r["mod"] == "L":
        kat = "korekta" if (sgn == 1 and r["x"] == "d") or (sgn == -1 and r["x"] == "u") else "powrot"
    else:
        kat = r["typ"] if r["mod"] == "K" else "blisko"
    return dict(mod=r["mod"], iv=r["iv"], kat=kat, sgn=sgn, entry=entry, e9=e9, e26=e26, atr=atr,
                ema_flat=abs(e9 - e26) / e26 < 0.001, nxt=nxt)


def symuluj(p, k, m):
    sgn, entry = p["sgn"], p["entry"]
    sl = p["e26"] - sgn * k * p["atr"]
    if abs(entry - sl) < 0.25 * p["atr"]:          # minimalny stop 0.25 ATR od wejścia
        sl = entry - sgn * 0.25 * p["atr"]
    risk = abs(entry - sl)
    tp = p["e9"] if m == "EMA9" else entry + sgn * m * risk
    for _, b in p["nxt"].iterrows():
        hit_sl = b["Low"] <= sl if sgn == 1 else b["High"] >= sl
        hit_tp = b["High"] >= tp if sgn == 1 else b["Low"] <= tp
        if hit_sl:
            return "SL", -1.0, (sl - entry) / entry * 100 * sgn
        if hit_tp:
            return "TP", abs(tp - entry) / risk, abs(tp - entry) / entry * 100
    px = p["nxt"]["Close"].iloc[-1]
    return "otwarta", (px - entry) * sgn / risk, (px - entry) / entry * 100 * sgn


def main():
    s = pd.read_csv(D / "sygnaly.csv", dtype={"x": str, "typ": str})
    s["x"] = s["x"].fillna("")
    s["typ"] = s["typ"].fillna("")
    s = s.drop_duplicates(subset=["mod", "tick", "iv", "bar", "x", "dir"], keep="first")
    prep = [p for p in (przygotuj(r) for r in s.to_dict("records")) if p]
    rows = []
    for i, p in enumerate(prep):
        for k in SLK:
            for m in TPM:
                w, R, pct = symuluj(p, k, m)
                rows.append(dict(id=i, mod=p["mod"], iv=p["iv"], kat=p["kat"], flat=p["ema_flat"],
                                 SL=k, TP=str(m), wynik=w, R=R, pct=pct))
    df = pd.DataFrame(rows)
    df.to_csv(D / "siatka_wyniki.csv", index=False)

    def piv(sub, tytul):
        g = sub.groupby(["SL", "TP"]).agg(n=("R", "size"), TP_pct=("wynik", lambda x: round((x == "TP").mean() * 100)),
                                           sr_R=("R", "mean"), med_R=("R", "median"), sr_pct=("pct", "mean"),
                                           suma_pct=("pct", "sum")).round(2).reset_index()
        return [f"### {tytul}", g.to_markdown(index=False), ""]

    grupy = {
        "Wszystkie": df,
        "K (klasyczne) – D1": df[(df["mod"] == "K") & (df.iv == "D1")],
        "K (klasyczne) – W1": df[(df["mod"] == "K") & (df.iv == "W1")],
        "L (na żywo) – H4": df[(df["mod"] == "L") & (df.iv == "H4")],
        "L (na żywo) – D1": df[(df["mod"] == "L") & (df.iv == "D1")],
        "L (na żywo) – W1": df[(df["mod"] == "L") & (df.iv == "W1")],
        "L – tylko korekty, bez EMA9≈EMA26, bez W1": df[(df["mod"] == "L") & (df.kat == "korekta") & (~df.flat) & (df.iv != "W1")],
        "B (blisko EMA26)": df[df["mod"] == "B"],
    }
    md = ["# EMA 9/26 – siatka wariantów TP/SL", "",
          f"Sygnałów w zbiorze: {len(prep)} (stały dla każdego wariantu). sr_R = średni wynik w R (ryzyko = wejście→SL), "
          "sr_pct = średni wynik w % ceny (ranking wg sr_pct). Minimalny stop 0.25 ATR od wejścia. Bez kosztów.", ""]
    for t, sub in grupy.items():
        md += piv(sub, t)
    # najlepszy wariant w każdej grupie
    md += ["## Najlepszy wariant w grupie (min. 10 sygnałów)", ""]
    best = []
    for t, sub in grupy.items():
        g = sub.groupby(["SL", "TP"]).agg(n=("R", "size"), sr_R=("R", "mean"), sr_pct=("pct", "mean")).reset_index()
        g = g[g.n >= 10]
        if g.empty:
            continue
        b = g.sort_values("sr_pct", ascending=False).iloc[0]
        best.append(dict(grupa=t, n=int(b.n), SL=b.SL, TP=b.TP, sr_R=round(b.sr_R, 2), sr_pct=round(b.sr_pct, 2)))
    md.append(pd.DataFrame(best).to_markdown(index=False))
    (D / "siatka.md").write_text("\n".join(md))
    print("\n".join(md))


if __name__ == "__main__":
    main()
