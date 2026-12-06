"""Backtest 5: 15-min  EMA(9) x EMA(20) cross  +  session VWAP  +  RSI 50  (Nifty 50 / Sensex, intraday).

BUY  : EMA9 crosses ABOVE EMA20 on a 15-min candle, that candle CLOSES ABOVE the session VWAP and RSI(14) > 50
       -> entry at the OPEN of the next candle.
SELL : exact opposite (EMA9 crosses BELOW EMA20, close BELOW VWAP, RSI < 50).
EXIT : the NEXT opposite cross (BUY exits on the next down-cross, SELL on the next up-cross). The cross is known only when its candle
       closes, so the exit is filled at the OPEN of the following candle (BT5_EXIT_AT = "next_open") or at that cross candle's close
       ("close"). A cross that also meets the opposite entry rules flips the position (exit and new entry at the same open).
       Intraday only: whatever is still open is closed at the last candle's close of the day. No stop loss (the opposite cross is the stop).

Three variants run on the same data so you can see what the filters add:
  1) EMA 9/20 cross + VWAP + RSI        <- the rule asked for
  2) EMA 9/20 cross only (no VWAP / RSI) <- baseline, do the filters help?
  3) MACD(9,20,9) line x signal + VWAP + RSI  <- in case "MACD 9/20" meant the MACD indicator and not the two EMAs

VWAP: volume-weighted session VWAP from the 1-min bars (cumulative from 09:15 to the END of the candle). Index data usually has no volume,
then it falls back to the cumulative average of the typical price (high+low+close)/3 - a VWAP proxy.
P&L (Rs) = points x BACKTEST_DELTA x lot - BACKTEST_COST_PER_TRADE (ATM option proxy; premium / theta / spread NOT modelled).

Run: SCAN_MODE=backtest4 with BT5_CROSS_ONLY = True in config.py (see backtest_combo.run). Needs backtest_5m_bb.py next to it.
"""
import datetime as dt
import itertools
import time

import numpy as np
import pandas as pd

import config
import backtest_5m_bb as P


def _cfg(name, default):
    return getattr(config, name, default)


VARIANTS = [
    {"label": "1 EMA9/20 cross + VWAP + RSI", "cross": "ema", "filters": True},
    {"label": "2 EMA9/20 cross only (no filter)", "cross": "ema", "filters": False},
    {"label": "3 MACD(9,20,9) cross + VWAP + RSI", "cross": "macd", "filters": True},
]


def build_candles(df1, tf=15):
    """1-min frame -> tf-minute candles from 09:15 with the session VWAP at each candle's end. Pure function."""
    d = df1.copy()
    d["timestamp"] = pd.to_datetime(d["timestamp"])
    if d["timestamp"].dt.tz is not None:
        d["timestamp"] = d["timestamp"].dt.tz_localize(None)
    mod = d["timestamp"].dt.hour * 60 + d["timestamp"].dt.minute
    d = d[(mod >= 555) & (mod < 930)].copy()
    if d.empty:
        return pd.DataFrame()
    mod = d["timestamp"].dt.hour * 60 + d["timestamp"].dt.minute
    d["day"] = d["timestamp"].dt.date
    d["bucket"] = ((mod - 555) // tf) * tf + 555
    tp = (d["high"].astype(float) + d["low"].astype(float) + d["close"].astype(float)) / 3.0
    vol = d["volume"].astype(float).fillna(0.0)
    dayvol = vol.groupby(d["day"]).transform("sum")
    w = np.where(dayvol > 0, vol, 1.0)                    # no volume (index) -> equal weight = average typical price
    d["pv"], d["w"] = tp * w, w
    d["vwap"] = d.groupby("day")["pv"].cumsum() / d.groupby("day")["w"].cumsum()
    c = d.groupby(["day", "bucket"], sort=True).agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
                                                     close=("close", "last"), volume=("volume", "sum"), vwap=("vwap", "last")).reset_index()
    c["timestamp"] = pd.to_datetime(c["day"].astype(str)) + pd.to_timedelta(c["bucket"], unit="m")
    for k in ("open", "high", "low", "close"):
        c[k] = c[k].astype(float)
    return c[["timestamp", "day", "open", "high", "low", "close", "volume", "vwap"]].reset_index(drop=True)


def _rsi(close, n=14):
    dlt = close.diff()
    up = dlt.clip(lower=0).ewm(alpha=1.0 / n, adjust=False).mean()
    dn = (-dlt.clip(upper=0)).ewm(alpha=1.0 / n, adjust=False).mean()
    rs = up / dn.replace(0, np.nan)
    return (100 - 100 / (1 + rs)).fillna(50.0)


def find_cross_trades(c, name, lot, spec, tf=15):
    """c = candle frame from build_candles. Returns the trade list for one variant. Pure function, no network."""
    delta = float(_cfg("BACKTEST_DELTA", 0.5))
    cost = float(_cfg("BACKTEST_COST_PER_TRADE", 60))
    fast_n, slow_n = int(_cfg("BT5_FAST", 9)), int(_cfg("BT5_SLOW", 20))
    rsi_lvl = float(_cfg("BT5_RSI_LEVEL", 50))
    exit_at = str(_cfg("BT5_EXIT_AT", "next_open")).lower()
    last_entry = _cfg("BACKTEST_LAST_ENTRY", dt.time(15, 0))
    first_alert = _cfg("BACKTEST_FIRST_ALERT", dt.time(9, 30))
    bearish_on = bool(_cfg("BB_BEARISH_ENABLED", True))
    warm = max(slow_n * 2, 30)

    close = c["close"]
    ef, es = close.ewm(span=fast_n, adjust=False).mean(), close.ewm(span=slow_n, adjust=False).mean()
    if spec["cross"] == "macd":
        a = ef - es
        b = a.ewm(span=9, adjust=False).mean()
    else:
        a, b = ef, es
    a, b = a.to_numpy(), b.to_numpy()
    up = np.zeros(len(c), bool)
    dn = np.zeros(len(c), bool)
    up[1:] = (a[:-1] <= b[:-1]) & (a[1:] > b[1:])
    dn[1:] = (a[:-1] >= b[:-1]) & (a[1:] < b[1:])
    rsi = _rsi(close).to_numpy()
    vw = c["vwap"].to_numpy()
    o, h, l, cl = (c[k].to_numpy() for k in ("open", "high", "low", "close"))
    ts = pd.to_datetime(c["timestamp"]).reset_index(drop=True)
    day = c["day"].to_numpy()
    n = len(c)
    use_f = bool(spec.get("filters", True))

    def want(i, bull):
        if bull:
            ok = up[i]
            if use_f:
                ok = ok and cl[i] > vw[i] and rsi[i] > rsi_lvl
        else:
            ok = dn[i] and bearish_on
            if use_f:
                ok = ok and cl[i] < vw[i] and rsi[i] < rsi_lvl
        return bool(ok)

    trades = []
    pos = None            # dict(bull, entry, ei)

    def close_trade(ex, xj, why):
        nonlocal pos
        sgn = 1.0 if pos["bull"] else -1.0
        pts = (ex - pos["entry"]) * sgn
        trades.append({
            "strategy": spec["label"], "index": name, "dir": "BUY(CE)" if pos["bull"] else "SELL(PE)",
            "signal_candle": str(ts.iloc[pos["si"]])[:16], "entry_time": str(ts.iloc[pos["ei"]])[:16],
            "entry": round(float(pos["entry"]), 2), "exit": round(float(ex), 2), "exit_time": str(ts.iloc[xj])[:16], "why": why,
            "candles": int(xj - pos["ei"]), "pts": round(float(pts), 1), "rs": round(float(pts * delta * lot - cost), 1),
        })
        pos = None

    for i in range(warm, n):
        last_of_day = (i == n - 1) or (day[i + 1] != day[i])
        nxt_ok = (not last_of_day)
        flip_at = None
        if pos is not None and day[i] == day[pos["ei"]]:
            crossed = dn[i] if pos["bull"] else up[i]
            if crossed:
                if exit_at == "close" or not nxt_ok:
                    close_trade(cl[i], i, "CROSS")
                else:
                    close_trade(o[i + 1], i + 1, "CROSS")
            elif last_of_day:
                close_trade(cl[i], i, "EOD")
        if pos is not None:
            continue
        # entry check on the candle that just closed
        if not nxt_ok:
            continue
        if (ts.iloc[i] + pd.Timedelta(minutes=tf)).time() < first_alert or ts.iloc[i + 1].time() > last_entry:
            continue
        for bull in (True, False):
            if want(i, bull):
                pos = {"bull": bull, "entry": o[i + 1], "ei": i + 1, "si": i}
                break
    if pos is not None:                                   # data ended with an open position
        close_trade(cl[n - 1], n - 1, "EOD")
    return trades


def analyse(df1, name, lot):
    tf = int(_cfg("BT5_TF", 15))
    c = build_candles(df1, tf)
    if c is None or len(c) < 60:
        return {}
    return {sp["label"]: find_cross_trades(c, name, lot, sp, tf) for sp in VARIANTS}


def _pf(r):
    w, lo = r[r > 0].sum(), -r[r <= 0].sum()
    return float("inf") if lo <= 0 else w / lo


def _block(lines, sub, title):
    s = P._stats(sub["rs"].tolist())
    pf = "inf" if s["pf"] == float("inf") else f"{s['pf']:.2f}"
    gw = (sub["pts"] > 0).mean() * 100
    lines += ["", f"-- {title}: {len(sub)} trade ({(sub['dir'] == 'BUY(CE)').sum()} buy / {(sub['dir'] != 'BUY(CE)').sum()} sell) --",
              f"WIN RATE {gw:.0f}% (points > 0)  |  {s['win']:.0f}% after Rs cost   PF {pf}   total Rs{s['total']:.0f}   avg Rs{s['avg']:.0f}   maxDD Rs{s['dd']:.0f}",
              f"avg pts {sub['pts'].mean():+.1f}   avg win {sub[sub['pts'] > 0]['pts'].mean() if (sub['pts'] > 0).any() else 0:+.1f} / avg loss {sub[sub['pts'] <= 0]['pts'].mean() if (sub['pts'] <= 0).any() else 0:+.1f}   "
              f"worst trade Rs{s['worst']:.0f}   avg hold {sub['candles'].mean():.1f} candle"]
    for dr, g in sub.groupby("dir"):
        lines.append(f"  {dr:9s}: {len(g):3d} trade, win {(g['pts'] > 0).mean() * 100:3.0f}%, avg {g['pts'].mean():+5.1f} pts, total Rs{g['rs'].sum():.0f}")
    for ix, g in sub.groupby("index"):
        lines.append(f"  {ix:9s}: {len(g):3d} trade, win {(g['pts'] > 0).mean() * 100:3.0f}%, total Rs{g['rs'].sum():.0f}")
    for why, g in sub.groupby("why"):
        lines.append(f"  exit {why:6s}: {len(g):3d} trade, avg {g['pts'].mean():+6.1f} pts")
    t = pd.to_datetime(sub["entry_time"])
    srt = sub.assign(t=t).sort_values("t")
    days = sorted(srt["t"].dt.date.unique())
    cut = days[len(days) // 2]
    h1, h2 = srt[srt["t"].dt.date < cut]["rs"].sum(), srt[srt["t"].dt.date >= cut]["rs"].sum()
    m = srt.groupby(srt["t"].dt.to_period("M"))["rs"].agg(["count", "sum"])
    lines.append(f"  first half Rs{h1:.0f} / second half Rs{h2:.0f}   positive months {(m['sum'] > 0).sum()}/{len(m)}")
    lines.append("  month: " + "  ".join(f"{k} {int(r['count'])}t Rs{r['sum']:.0f}" for k, r in m.iterrows()))
    lines.append("  gross (before Rs cost) = Rs" + f"{(sub['rs'] + float(_cfg('BACKTEST_COST_PER_TRADE', 60))).sum():.0f}"
                 + f"  | break-even extra cost/trade = Rs{sub['rs'].sum() / len(sub):.0f}")


def build_report(by_variant, notes, months):
    lines = [f"BACKTEST 5: {int(_cfg('BT5_TF', 15))}-min {int(_cfg('BT5_FAST', 9))}/{int(_cfg('BT5_SLOW', 20))} cross + VWAP + RSI{_cfg('BT5_RSI_LEVEL', 50)}, entry next candle open, "
             f"exit at the NEXT opposite cross ({_cfg('BT5_EXIT_AT', 'next_open')}), intraday only, no stop loss (last ~{months} month, ALL days)",
             "BUY = EMA fast crosses above slow + close above VWAP + RSI above 50.  SELL = the exact opposite.",
             f"Rs proxy: points x delta {float(_cfg('BACKTEST_DELTA', 0.5)):g} x lot - Rs {float(_cfg('BACKTEST_COST_PER_TRADE', 60)):g}/trade.", ""]
    lines += notes
    for label in [v["label"] for v in VARIANTS]:
        tr = by_variant.get(label, [])
        lines += ["", f"=========== {label} ==========="]
        if not tr:
            lines.append("0 trade")
            continue
        df = pd.DataFrame(tr)
        _block(lines, df, "ALL (Nifty + Sensex)")
    lines += ["", "READ: a real edge needs PF > 1.3, positive in BOTH halves, BOTH indices and most months, and still positive with Rs 120 extra cost/trade.",
              "A win rate near 50% with avg pts near 0 = no edge (the cross is a lagging signal, it chops in sideways markets).",
              "NOTE: option premium, theta, spread, slippage not modelled. No stop loss: one bad whipsaw day can be large (see worst trade)."]
    return "\n".join(lines)


def run(M):
    import instruments
    months = int(_cfg("BACKTEST_MONTHS", 6))
    keys = instruments.resolve_indices(config.INDICES)
    names = list(_cfg("BACKTEST_INDICES", ["NIFTY 50", "SENSEX"]))
    lots = _cfg("BACKTEST_LOTS", {"NIFTY 50": 65, "SENSEX": 20})
    by_variant = {v["label"]: [] for v in VARIANTS}
    notes = []
    for nm in names:
        key = keys.get(nm)
        if not key:
            notes.append(f"{nm}: instrument key paoa jay ni")
            continue
        t0 = time.time()
        df1 = P.fetch_1min(M, key, months)
        if df1.empty:
            notes.append(f"{nm}: history paoa jay ni")
            continue
        days = pd.to_datetime(df1["timestamp"]).dt.date.nunique()
        res = analyse(df1, nm, int(lots.get(nm, 1)))
        for k, v in res.items():
            by_variant[k] += v
        notes.append(f"{nm}: {days} trading day data, " + ", ".join(f"v{k[0]} {len(v)}t" for k, v in res.items()) + f" ({time.time() - t0:.0f}s)")
        print(notes[-1], flush=True)
    text = build_report(by_variant, notes, months)
    print(text, flush=True)
    P.send([x for v in by_variant.values() for x in v], text)
