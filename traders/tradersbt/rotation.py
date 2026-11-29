"""Andreas Clenow – „Stocks on the Move” (rotacja momentum, tylko LONG).

Reguły (wg książki, uproszczone):
- ranking: roczne nachylenie regresji wykładniczej z 90 sesji x R^2,
- wykluczenie: kurs < SMA100 lub luka > 15% w ostatnich 90 sesjach,
- kupujemy górne 20% rankingu, wielkość pozycji wg ATR (risk parity, 0,1% kapitału / ATR20),
- nowe zakupy tylko gdy indeks > SMA200,
- przegląd co tydzień (sprzedaż tego, co wypadło z rankingu), korekta wielkości co 2 tygodnie.
Zlecenia z sygnału na zamknięciu realizowane po otwarciu następnej sesji.
"""
import numpy as np
import pandas as pd
from .indicators import sma, atr, regression_momentum
from .engine import Result, metrics


def run_clenow(data, cfg, market_ok, mom_n=90, top_frac=0.2, risk_factor=0.001,
               rebalance_every=5, resize_every=10, gap_max=0.15):
    tickers = sorted(data)
    idx = pd.DatetimeIndex(sorted(set().union(*[data[t].index for t in tickers])))
    O = np.column_stack([data[t]["Open"].reindex(idx).to_numpy(float) for t in tickers])
    C = np.column_stack([data[t]["Close"].reindex(idx).to_numpy(float) for t in tickers])
    score, ok, A = [], [], []
    for t in tickers:
        df = data[t]
        c = df["Close"]
        gap = (df["Open"] / c.shift(1) - 1).abs().rolling(mom_n).max()
        score.append(regression_momentum(c, mom_n).reindex(idx).to_numpy(float))
        ok.append(((c > sma(c, 100)) & (gap < gap_max)).reindex(idx).fillna(False).to_numpy(bool))
        A.append(atr(df, 20).reindex(idx).to_numpy(float))
    S, OK, A = np.column_stack(score), np.column_stack(ok), np.column_stack(A)
    mkt = market_ok.reindex(idx).ffill().fillna(False).to_numpy(bool)
    T, N = C.shape
    n_top = max(1, int(N * top_frac))
    cash, shares = cfg.capital, np.zeros(N)
    entry_px, entry_dt = np.full(N, np.nan), [None] * N
    equity = np.full(T, np.nan)
    last = np.full(N, np.nan)
    orders = None          # docelowa liczba akcji do realizacji jutro
    trades = []
    sl, cm = cfg.slippage, cfg.commission

    for t in range(T):
        if orders is not None:
            for j in range(N):
                tgt = orders[j]
                if np.isnan(tgt) or np.isnan(O[t, j]) or tgt == shares[j]:
                    continue
                d = tgt - shares[j]
                if d > 0:
                    px = O[t, j] * (1 + sl)
                    if not cfg.margin:
                        d = min(d, int(cash / (px * (1 + cm))))
                    if d <= 0:
                        continue
                    cash -= d * px * (1 + cm)
                    if shares[j] == 0:
                        entry_px[j], entry_dt[j] = px, idx[t]
                    else:
                        entry_px[j] = (entry_px[j] * shares[j] + px * d) / (shares[j] + d)
                    shares[j] += d
                else:
                    px = O[t, j] * (1 - sl)
                    cash += -d * px * (1 - cm)
                    if tgt == 0:
                        trades.append(dict(ticker=tickers[j], entry_date=entry_dt[j],
                                           exit_date=idx[t], entry=entry_px[j], exit=px,
                                           shares=shares[j],
                                           pnl=shares[j] * (px * (1 - cm) - entry_px[j] * (1 + cm)),
                                           ret=px / entry_px[j] - 1, r=np.nan,
                                           bars=np.nan, reason="rotation"))
                    shares[j] += d
            orders = None
        v = ~np.isnan(C[t])
        last[v] = C[t, v]
        eq = cash + np.nansum(shares * last)
        equity[t] = eq

        if t % rebalance_every == 0 and t > 0:
            sc = np.where(OK[t] & v, S[t], np.nan)
            ranked = [j for j in np.argsort(-np.nan_to_num(sc, nan=-np.inf)) if not np.isnan(sc[j])]
            top = set(ranked[:n_top])
            new = np.full(N, np.nan)
            for j in np.where(shares > 0)[0]:
                if j not in top:
                    new[j] = 0
                elif t % resize_every == 0 and A[t, j] > 0:
                    new[j] = int(eq * risk_factor / A[t, j])
            if mkt[t]:
                budget = cash + np.nansum(np.where(new == 0, shares * last, 0))
                for j in ranked[:n_top]:
                    if shares[j] > 0 or np.isnan(A[t, j]) or A[t, j] <= 0:
                        continue
                    q = int(min(eq * risk_factor / A[t, j], eq * cfg.max_position_pct / C[t, j]))
                    if q * C[t, j] > budget and not cfg.margin:
                        break
                    new[j] = q
                    budget -= q * C[t, j]
            orders = new

    for j in np.where(shares > 0)[0]:
        trades.append(dict(ticker=tickers[j], entry_date=entry_dt[j], exit_date=idx[-1],
                           entry=entry_px[j], exit=last[j], shares=shares[j],
                           pnl=shares[j] * (last[j] - entry_px[j]), ret=last[j] / entry_px[j] - 1,
                           r=np.nan, bars=np.nan, reason="end"))
    eq = pd.Series(equity, index=idx).ffill()
    tr = pd.DataFrame(trades)
    return Result("Clenow_Momentum", eq, tr, metrics(eq, tr, cfg.capital))
