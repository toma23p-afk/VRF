"""Portfelowy silnik backtestu (dzienne świece, bez look-ahead).

Kontrakt strategii: dla każdego tickera funkcja zwraca DataFrame z kolumnami
(wyliczonymi WYŁĄCZNIE z danych do świecy t włącznie):
  entry        bool   – sygnał na świecy t, zlecenie na świecę t+1
  entry_stop   float  – poziom zlecenia stop-buy na t+1 (NaN = kupno po otwarciu t+1)
  entry_offset float  – alternatywa: stop-buy = Open(t+1) + offset (Larry Williams)
  stop         float  – początkowy stop (cena absolutna)            } jedno z dwóch
  stop_dist    float  – stop = cena wejścia - stop_dist               }
  target       float  – cel (cena absolutna, opcjonalnie)
  exit         bool   – wyjście po otwarciu t+1
  trail        float  – poziom trailing stopu obowiązujący od t+1 (stop tylko rośnie)
  score        float  – ranking, gdy sygnałów jest więcej niż wolnych miejsc
Meta strategii: max_hold (sesje), bailout (wyjście na pierwszym zyskownym otwarciu).
"""
from dataclasses import dataclass, field
import numpy as np
import pandas as pd

COLS = ["entry", "entry_stop", "entry_offset", "stop", "stop_dist",
        "target", "exit", "trail", "score"]


@dataclass
class Config:
    capital: float = 100_000.0
    risk_per_trade: float = 0.01     # 1% kapitału ryzykowane na transakcję
    max_positions: int = 10
    max_position_pct: float = 0.20   # maks. 20% kapitału w jednej pozycji
    commission: float = 0.001        # 0,1% za stronę
    slippage: float = 0.0005         # 0,05% za stronę
    market_filter: bool = False      # nowe wejścia tylko gdy indeks > SMA200
    margin: bool = False             # CFD/futures: pozycja nie ograniczona gotówką (dźwignia)


@dataclass
class Result:
    name: str
    equity: pd.Series
    trades: pd.DataFrame
    metrics: dict = field(default_factory=dict)


def _panel(data, signals, short_signals=None):
    """Wyrównanie wszystkich tickerów do wspólnego kalendarza -> macierze (T, N)."""
    tickers = sorted(signals)
    idx = pd.DatetimeIndex(sorted(set().union(*[data[t].index for t in tickers])))
    P = {}
    for c in ["Open", "High", "Low", "Close"]:
        P[c] = np.column_stack([data[t][c].reindex(idx).to_numpy(float) for t in tickers])
    for side, sigs in ((1, signals), (-1, short_signals)):
        for c in COLS:
            cols = []
            for t in tickers:
                if sigs is None or c not in sigs[t]:
                    s = pd.Series(False if c in ("entry", "exit") else np.nan, index=idx)
                else:
                    s = sigs[t][c].reindex(idx)
                cols.append(s.fillna(False).to_numpy(bool) if c in ("entry", "exit")
                            else s.to_numpy(float))
            P[(side, c)] = np.column_stack(cols)
    return idx, tickers, P


def run(data, signals, name, cfg=Config(), max_hold=None, bailout=False,
        market_ok=None, short_signals=None):
    """Long (signals) i opcjonalnie short (short_signals, poziomy w cenach rzeczywistych:
    entry_stop = sell-stop, stop powyżej wejścia, trail obniża stop, target poniżej)."""
    idx, tickers, P = _panel(data, signals, short_signals)
    O, H, L, C = P["Open"], P["High"], P["Low"], P["Close"]
    T, N = C.shape
    mkt = (np.ones(T, bool) if market_ok is None
           else market_ok.reindex(idx).ffill().fillna(False).to_numpy(bool))

    cash = cfg.capital
    pos = {}            # j -> dict(side, shares, entry, stop, target, bars, pending_exit, date)
    trades = []
    equity = np.full(T, np.nan)
    last_close = np.full(N, np.nan)
    pending = []        # [(j, side)] z poprzedniej świecy
    eq_prev = cfg.capital
    sl, cm = cfg.slippage, cfg.commission

    def close_pos(j, price, t, reason):
        nonlocal cash
        p = pos.pop(j)
        d = p["side"]
        px = price * (1 - d * sl)              # long sprzedaje niżej, short odkupuje wyżej
        cash += d * p["shares"] * px - p["shares"] * px * cm
        pnl = p["shares"] * (d * (px - p["entry"]) - (px + p["entry"]) * cm)
        trades.append(dict(ticker=tickers[j], side="L" if d > 0 else "S",
                           entry_date=p["date"], exit_date=idx[t],
                           entry=p["entry"], exit=px, shares=p["shares"], pnl=pnl,
                           ret=d * (px / p["entry"] - 1),
                           r=d * (px - p["entry"]) / p["risk"] if p["risk"] > 0 else np.nan,
                           bars=p["bars"], reason=reason))

    for t in range(T):
        # 1) zarządzanie otwartymi pozycjami
        for j in list(pos):
            o, h, l = O[t, j], H[t, j], L[t, j]
            if np.isnan(o):
                continue
            p = pos[j]
            d, st, tg = p["side"], p["stop"], p["target"]
            if p["pending_exit"]:
                close_pos(j, o, t, p["pending_exit"]); continue
            if bailout and p["bars"] >= 1 and d * (o - p["entry"]) > 0:
                close_pos(j, o, t, "bailout"); continue
            if d * (o - st) <= 0:
                close_pos(j, o, t, "stop_gap"); continue
            if (l <= st) if d > 0 else (h >= st):
                close_pos(j, st, t, "stop"); continue
            if not np.isnan(tg):
                if d * (o - tg) >= 0:
                    close_pos(j, o, t, "target"); continue
                if (h >= tg) if d > 0 else (l <= tg):
                    close_pos(j, tg, t, "target"); continue

        # 2) realizacja zleceń z poprzedniej świecy
        if pending and t > 0:
            for j, d in pending:
                if len(pos) >= cfg.max_positions:
                    break
                if j in pos or np.isnan(O[t, j]):
                    continue
                o, h, l, c = O[t, j], H[t, j], L[t, j], C[t, j]
                es, eo = P[(d, "entry_stop")][t - 1, j], P[(d, "entry_offset")][t - 1, j]
                if not np.isnan(eo):
                    es = o + d * eo
                if np.isnan(es):
                    raw = o
                elif d > 0:
                    if h < es:
                        continue
                    raw = max(o, es)
                else:
                    if l > es:
                        continue
                    raw = min(o, es)
                fill = raw * (1 + d * sl)
                st = P[(d, "stop")][t - 1, j]
                if np.isnan(st):
                    sd = P[(d, "stop_dist")][t - 1, j]
                    st = fill - d * sd if not np.isnan(sd) else np.nan
                if np.isnan(st) or d * (fill - st) <= 0:
                    continue
                risk_sh = abs(fill - st)
                shares = int(min(eq_prev * cfg.risk_per_trade / risk_sh,
                                 eq_prev * cfg.max_position_pct / fill,
                                 np.inf if cfg.margin else cash / (fill * (1 + cm))))
                if shares <= 0:
                    continue
                cash += -d * shares * fill - shares * fill * cm
                pos[j] = dict(side=d, shares=shares, entry=fill, stop=st, risk=risk_sh,
                              target=P[(d, "target")][t - 1, j], bars=0,
                              pending_exit=None, date=idx[t])
                # stop na tej samej świecy. Zlecenie po otwarciu: ekstremum jest po wejściu.
                # Zlecenie stop w trakcie sesji: zakładamy ścieżkę O->bliższe ekstremum->dalsze->C.
                hit = (l <= st) if d > 0 else (h >= st)
                if hit:
                    intraday = not np.isnan(es) and raw != o
                    adverse_first = ((o - l) < (h - o)) if d > 0 else ((h - o) < (o - l))
                    if not intraday or not adverse_first or d * (c - st) <= 0:
                        close_pos(j, st, t, "stop_same_day")
        pending = []

        # 3) wycena i aktualizacja na zamknięciu
        valid = ~np.isnan(C[t])
        last_close[valid] = C[t, valid]
        equity[t] = cash + sum(p["side"] * p["shares"] * last_close[j] for j, p in pos.items())
        eq_prev = equity[t]
        for j, p in pos.items():
            if np.isnan(C[t, j]):
                continue
            d = p["side"]
            p["bars"] += 1
            tr = P[(d, "trail")][t, j]
            if not np.isnan(tr):
                p["stop"] = max(p["stop"], tr) if d > 0 else min(p["stop"], tr)
            if P[(d, "exit")][t, j]:
                p["pending_exit"] = "signal"
            elif max_hold and p["bars"] >= max_hold:
                p["pending_exit"] = "time"

        # 4) nowe sygnały -> zlecenia na jutro (wg score malejąco, long i short razem)
        if len(pos) < cfg.max_positions:
            cand, scores = [], []
            for d in (1, -1):
                if d > 0 and not mkt[t]:
                    continue
                for j in np.where(P[(d, "entry")][t] & valid)[0]:
                    if j not in pos:
                        cand.append((j, d))
                        sc = P[(d, "score")][t, j]
                        scores.append(-np.inf if np.isnan(sc) else sc)
            if cand:
                pending = [cand[k] for k in np.argsort(-np.array(scores), kind="stable")]

    for j in list(pos):
        close_pos(j, last_close[j], T - 1, "end")
    eq = pd.Series(equity, index=idx).ffill()
    tr = pd.DataFrame(trades)
    return Result(name, eq, tr, metrics(eq, tr, cfg.capital))


def metrics(eq, trades, capital):
    eq = eq.dropna()
    if len(eq) < 2:
        return {}
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    total = eq.iloc[-1] / capital - 1
    cagr = (eq.iloc[-1] / capital) ** (1 / years) - 1 if years > 0 and eq.iloc[-1] > 0 else np.nan
    # Sharpe/Sortino z dziennych zwrotów (dla świec 4H equity próbkowane na koniec dnia)
    rets = eq.groupby(eq.index.normalize()).last().pct_change().dropna()
    sharpe = rets.mean() / rets.std() * np.sqrt(252) if rets.std() > 0 else np.nan
    down = rets[rets < 0].std()
    sortino = rets.mean() / down * np.sqrt(252) if down and down > 0 else np.nan
    dd = eq / eq.cummax() - 1
    mdd = dd.min()
    m = dict(CAGR=cagr, TotalReturn=total, MaxDD=mdd, Sharpe=sharpe, Sortino=sortino,
             MAR=cagr / abs(mdd) if mdd < 0 else np.nan, Trades=len(trades))
    if len(trades):
        w = trades[trades.pnl > 0]
        lo = trades[trades.pnl <= 0]
        m.update(WinRate=len(w) / len(trades),
                 ProfitFactor=w.pnl.sum() / abs(lo.pnl.sum()) if len(lo) and lo.pnl.sum() != 0 else np.nan,
                 AvgR=trades.r.mean(), AvgBars=trades.bars.mean(),
                 AvgWin=w.ret.mean() if len(w) else np.nan,
                 AvgLoss=lo.ret.mean() if len(lo) else np.nan)
    return m
