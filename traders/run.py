"""Uruchomienie: python run.py --universe sp100 --start 2012-01-01
Opcje: --universe sp100|wig20|mwig40|synthetic, --tickers plik.txt, --strategies A,B,
       --risk 0.01, --max-pos 10, --commission 0.001, --out wyniki,
       --interval 1d|4h (4h: świece z danych 1H Yahoo, tylko ostatnie ~2 lata),
       --periods same|scaled (4h: okresy w świecach jak na D1 albo przeliczone na sesje)"""
import argparse
from dataclasses import replace
from tradersbt import data as D
from tradersbt.engine import Config, run, Result, metrics
from tradersbt.indicators import sma
from tradersbt.rotation import run_clenow
from tradersbt.strategies import STRATEGIES, short_version, set_bar_scale, _n
from tradersbt import report
from tradersbt.patterns import CANDLE_STRATEGIES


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
    ap.add_argument("--interval", default="1d", choices=["1d", "4h"])
    ap.add_argument("--set", default="traders", choices=["traders", "candles"],
                    help="traders: strategie traderów; candles: formacje świecowe (każda osobno)")
    ap.add_argument("--periods", default="same", choices=["same", "scaled"],
                    help="same: SMA50 = 50 świec; scaled: SMA50 = 50 sesji (np. 100 świec 4H na GPW)")
    a = ap.parse_args()

    intraday = a.interval != "1d"
    if a.universe == "synthetic":
        data = D.synthetic_intraday() if intraday else D.synthetic()
    else:
        tick = D.universe(a.universe, a.tickers)
        print(f"Pobieram {len(tick)} tickerów ({a.interval})...")
        data = D.load_yahoo(tick, start=a.start, interval=a.interval)
    print(f"Dane: {len(data)} tickerów")
    if not data:
        raise SystemExit("Brak danych")
    scale = D.bars_per_session(data) if (intraday and a.periods == "scaled") else 1.0
    set_bar_scale(scale)
    if intraday:
        first = min(d.index[0] for d in data.values())
        print(f"Interwał {a.interval}, okresy: {a.periods} (świec na sesję: {scale:g}), "
              f"dane od {first:%Y-%m-%d}")
    bench = D.equal_weight_index(data)
    market_ok = bench > sma(bench, _n(200))
    cfg = Config(risk_per_trade=a.risk, max_positions=a.max_pos, commission=a.commission)
    non_equity = a.universe in D.NON_EQUITY
    if non_equity and a.universe in D.COSTS:
        cm, sl = D.COSTS[a.universe]
        cfg = replace(cfg, commission=cm, slippage=sl)
    if non_equity:   # CFD: wielkość pozycji wg ryzyka, maks. 100% kapitału nominalnie na pozycję
        cfg = replace(cfg, margin=True, max_position_pct=1.0)

    registry = CANDLE_STRATEGIES if a.set == "candles" else STRATEGIES
    if a.strategies == "all":
        names = list(registry) + ([] if intraday or a.set == "candles" else ["Clenow_Momentum"])
    else:
        names = a.strategies.split(",")
    results = []
    for name in names:
        print(f"-> {name}")
        if name == "Clenow_Momentum":
            results.append(run_clenow(data, cfg, market_ok if not non_equity
                                      else market_ok | True))
            continue
        fn, opts = registry[name]
        c = replace(cfg, **{k: v for k, v in opts.items() if hasattr(cfg, k)})
        if non_equity:
            c = replace(c, market_filter=False)
        sig = {t: fn(df) for t, df in data.items()}
        meta = getattr(fn, "meta", {})
        kw = dict(max_hold=_n(meta["max_hold"]) if meta.get("max_hold") else None, bailout=meta.get("bailout", False),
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
    title = (f"Backtest formacji świecowych – {a.universe}" if a.set == "candles"
             else f"Backtest strategii traderów – {a.universe}")
    if intraday:
        title += f" – {a.interval}, okresy {a.periods}"
    tab = report.write(results, bench, a.out, title)
    print(report.fmt(tab).to_string())
    print(f"\nRaport: {a.out}/report.html")


if __name__ == "__main__":
    main()
