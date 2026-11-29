"""Uruchomienie: python run.py --universe sp100 --start 2012-01-01
Opcje: --universe sp100|wig20|mwig40|synthetic, --tickers plik.txt, --strategies A,B,
       --risk 0.01, --max-pos 10, --commission 0.001, --out wyniki"""
import argparse
from dataclasses import replace
from tradersbt import data as D
from tradersbt.engine import Config, run, Result, metrics
from tradersbt.indicators import sma
from tradersbt.rotation import run_clenow
from tradersbt.strategies import STRATEGIES, short_version
from tradersbt import report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", default="sp100")
    ap.add_argument("--tickers")
    ap.add_argument("--start", default="2012-01-01")
    ap.add_argument("--strategies", default="all")
    ap.add_argument("--risk", type=float, default=0.01)
    ap.add_argument("--max-pos", type=int, default=10)
    ap.add_argument("--commission", type=float, default=0.001)
    ap.add_argument("--out", default="wyniki")
    ap.add_argument("--sides", default="auto", help="long | both | auto (both poza akcjami)")
    a = ap.parse_args()

    if a.universe == "synthetic":
        data = D.synthetic()
    else:
        tick = D.universe(a.universe, a.tickers)
        print(f"Pobieram {len(tick)} tickerów...")
        data = D.load_yahoo(tick, start=a.start)
    print(f"Dane: {len(data)} tickerów")
    bench = D.equal_weight_index(data)
    market_ok = bench > sma(bench, 200)
    cfg = Config(risk_per_trade=a.risk, max_positions=a.max_pos, commission=a.commission)
    non_equity = a.universe in D.NON_EQUITY
    if non_equity and a.universe in D.COSTS:
        cm, sl = D.COSTS[a.universe]
        cfg = replace(cfg, commission=cm, slippage=sl)
    if non_equity:   # CFD: wielkość pozycji wg ryzyka, maks. 100% kapitału nominalnie na pozycję
        cfg = replace(cfg, margin=True, max_position_pct=1.0)

    names = list(STRATEGIES) + ["Clenow_Momentum"] if a.strategies == "all" else a.strategies.split(",")
    results = []
    for name in names:
        print(f"-> {name}")
        if name == "Clenow_Momentum":
            results.append(run_clenow(data, cfg, market_ok if not non_equity
                                      else market_ok | True))
            continue
        fn, opts = STRATEGIES[name]
        c = replace(cfg, **{k: v for k, v in opts.items() if hasattr(cfg, k)})
        if non_equity:
            c = replace(c, market_filter=False)
        sig = {t: fn(df) for t, df in data.items()}
        meta = getattr(fn, "meta", {})
        kw = dict(max_hold=meta.get("max_hold"), bailout=meta.get("bailout", False),
                  market_ok=market_ok if c.market_filter else None)
        both = a.sides == "both" or (a.sides == "auto" and non_equity)
        if both and opts.get("short"):
            # porównanie: tylko LONG vs LONG+SHORT
            results.append(run(data, sig, name + "_L", c, **kw))
            sfn = short_version(fn)
            ssig = {t: sfn(df) for t, df in data.items()}
            results.append(run(data, sig, name + "_LS", c, short_signals=ssig, **kw))
            results.append(run(data, {t: x.assign(entry=False) for t, x in sig.items()},
                               name + "_S", c, short_signals=ssig, **kw))
        else:
            results.append(run(data, sig, name, c, **kw))
    bh = bench * cfg.capital
    results.append(Result("KupTrzymaj_EW", bh, bh.iloc[:0].to_frame(), metrics(bh, [], cfg.capital)))
    tab = report.write(results, bench, a.out, f"Backtest strategii traderów – {a.universe}")
    print(report.fmt(tab).to_string())
    print(f"\nRaport: {a.out}/report.html")


if __name__ == "__main__":
    main()
