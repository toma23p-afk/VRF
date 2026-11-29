import base64
import io
import os
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

PCT = ["CAGR", "TotalReturn", "MaxDD", "WinRate", "AvgWin", "AvgLoss"]


def table(results):
    df = pd.DataFrame({r.name: r.metrics for r in results}).T
    order = ["CAGR", "MaxDD", "MAR", "Sharpe", "Sortino", "TotalReturn", "Trades",
             "WinRate", "ProfitFactor", "AvgR", "AvgWin", "AvgLoss", "AvgBars"]
    return df[[c for c in order if c in df]].sort_values("MAR", ascending=False)


def fmt(df):
    f = df.copy().astype(object)
    for c in df:
        f[c] = [("" if pd.isna(x) else f"{x:.1%}" if c in PCT else
                 f"{int(x)}" if c == "Trades" else f"{x:.2f}") for x in df[c]]
    return f


def _png(fig):
    b = io.BytesIO()
    fig.savefig(b, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(b.getvalue()).decode()


def write(results, bench, out_dir, title):
    os.makedirs(out_dir, exist_ok=True)
    tab = table(results)
    tab.to_csv(os.path.join(out_dir, "metrics.csv"))
    for r in results:
        if len(r.trades):
            r.trades.to_csv(os.path.join(out_dir, f"trades_{r.name}.csv"), index=False)
    eqs = pd.concat({r.name: r.equity for r in results}, axis=1).ffill()
    eqs.to_csv(os.path.join(out_dir, "equity.csv"))

    fig, ax = plt.subplots(2, 1, figsize=(11, 8), sharex=True,
                           gridspec_kw=dict(height_ratios=[3, 1.3]))
    for c in eqs:
        ax[0].plot(eqs.index, eqs[c] / eqs[c].dropna().iloc[0], lw=1.2, label=c)
        ax[1].plot(eqs.index, eqs[c] / eqs[c].cummax() - 1, lw=0.9)
    if bench is not None:
        b = bench.reindex(eqs.index).ffill()
        ax[0].plot(b.index, b / b.dropna().iloc[0], "k--", lw=1, label="Indeks (EW)")
    ax[0].set_yscale("log"); ax[0].legend(fontsize=8, ncol=2); ax[0].grid(alpha=.3)
    ax[0].set_title("Kapitał (skala log, start = 1)")
    ax[1].set_title("Obsunięcie"); ax[1].grid(alpha=.3)
    chart = _png(fig)

    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:1100px;margin:24px auto;padding:0 12px}}
table{{border-collapse:collapse;font-size:13px}}td,th{{border:1px solid #ddd;padding:4px 8px;text-align:right}}
th:first-child,td:first-child{{text-align:left}}img{{max-width:100%}}</style></head><body>
<h1>{title}</h1>{fmt(tab).to_html()}<p>Sortowanie wg MAR (CAGR / maks. obsunięcie).</p>
<img src="data:image/png;base64,{chart}"></body></html>"""
    with open(os.path.join(out_dir, "report.html"), "w") as f:
        f.write(html)
    return tab
