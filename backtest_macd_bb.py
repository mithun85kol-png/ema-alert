"""Backtest 6: MACD + Bollinger Band (15-min, Nifty 50 / Sensex, intraday).

WHY THIS EXISTS (from the backtest5 trade log, 607 trades, Jun-Dec 2026):
  * EMA 9/20 cross (v1/v2): t-stat ~0.9, negative once the best 5 trades are removed  -> not an edge.
  * MACD(9,20,9) cross + VWAP + RSI (v3): t-stat ~2.1, PF ~1.5 on % returns, positive in all 4 quarters and on both indices.
    But 161 of 210 trades exit on the opposite cross with ~0 average; the profit sits in the 49 trades held to the close.
  * 12:00-13:30 entries lose in all three variants; the 2nd/3rd trade of a day is worse than the 1st (chop days).
So: keep the MACD(9,20,9) trigger, use Bollinger bands to (a) trade only with the trend side, (b) skip dead / chop markets,
(c) exit on a BB-middle-band close instead of waiting for the opposite cross, (d) cut midday entries and cap trades per day.

STRATEGY "MACD + BB"
  BUY  trigger : MACD line crosses ABOVE its signal line on a closed 15-min candle
         filters : close > session VWAP, RSI(14) > 50                         (as in v3)
                   close > BB middle (20 SMA) and close NOT above the upper band   (trend side, not chasing a stretched candle)
                   BB regime: "floor"   = BB width in the top (100-MBB_W_FLOOR_PCTL)% of the last MBB_W_LOOKBACK candles (no dead market)
                              "release" = a BB squeeze (width in bottom 25% of last 100 candles within the last 10 candles) that is now expanding
         entry  : OPEN of the next candle
  SELL : exact mirror.
  EXIT : "cross"  = next opposite MACD cross (control)
         "bbmid"  = a candle CLOSES back through the BB middle band -> exit at next open
         optional hard stop = entry -/+ MBB_ATR_STOP x ATR(14) (stop before anything else inside a candle; gap -> open)
         everything still open is closed at the last candle of the day.
  Extras per variant: skip entries 12:00-13:30, max N trades per index per day.

Variants run on the same data so you can see what each piece adds. NOTHING is tuned on this data: parameters are fixed a priori
(config names MBB_* below, all optional). Do not "optimise" until a variant passes the checks at the bottom of the report.

P&L (Rs) = points x BACKTEST_DELTA x lot - BACKTEST_COST_PER_TRADE (ATM option proxy; premium / theta / spread NOT modelled).
Judge by the % columns (Nifty and Sensex points are not comparable).

Run: set MBB_ONLY = True in config.py, SCAN_MODE=backtest4 (hook is in backtest_combo.run). Needs backtest_cross.py + backtest_5m_bb.py.
"""
import datetime as dt
import itertools
import time

import numpy as np
import pandas as pd

import config
import backtest_5m_bb as P
from backtest_cross import build_candles, _rsi


def _cfg(name, default):
    return getattr(config, name, default)


VARIANTS = [
    {"label": "1 MACD9/20 + VWAP + RSI (control, exit cross)", "bb": "none", "exit": "cross"},
    {"label": "2 + BB side/not stretched, exit cross", "bb": "side", "exit": "cross"},
    {"label": "3 + BB side + width floor, exit BB-mid + ATR stop", "bb": "floor", "exit": "bbmid", "stop": True},
    {"label": "4 + BB side + squeeze release, exit BB-mid + ATR stop", "bb": "release", "exit": "bbmid", "stop": True},
    {"label": "5 = 3 + no midday + max 2 trade/day", "bb": "floor", "exit": "bbmid", "stop": True, "skip_midday": True, "max_day": 2},
    {"label": "6 = 4 + no midday + max 2 trade/day", "bb": "release", "exit": "bbmid", "stop": True, "skip_midday": True, "max_day": 2},
    {"label": "7 = 5 but exit cross (no BB exit)", "bb": "floor", "exit": "cross", "stop": False, "skip_midday": True, "max_day": 2},
]


def add_indicators(c):
    """Candle frame (from build_candles) -> + MACD, BB, width rank, squeeze-release, RSI, ATR. Pure function."""
    c = c.copy().reset_index(drop=True)
    cl = c["close"].astype(float)
    f, s, g = (int(x) for x in _cfg("MBB_MACD", (9, 20, 9)))
    c["macd"] = cl.ewm(span=f, adjust=False).mean() - cl.ewm(span=s, adjust=False).mean()
    c["sig"] = c["macd"].ewm(span=g, adjust=False).mean()
    n, k = int(_cfg("MBB_BB_PERIOD", 20)), float(_cfg("MBB_BB_STD", 2.0))
    mid = cl.rolling(n).mean()
    sd = cl.rolling(n).std(ddof=0)
    c["bb_mid"], c["bb_up"], c["bb_lo"] = mid, mid + k * sd, mid - k * sd
    c["bw"] = (c["bb_up"] - c["bb_lo"]) / mid * 100.0
    c["rsi"] = _rsi(cl)
    pc = cl.shift(1)
    tr = pd.concat([c["high"] - c["low"], (c["high"] - pc).abs(), (c["low"] - pc).abs()], axis=1).max(axis=1)
    c["atr"] = tr.ewm(alpha=1.0 / 14, adjust=False).mean()
    bw = c["bw"].to_numpy()
    N = int(_cfg("MBB_W_LOOKBACK", 60))
    rank = np.full(len(c), np.nan)
    for i in range(N, len(c)):
        w = bw[i - N:i]
        if not np.isnan(bw[i]) and not np.isnan(w).any():
            rank[i] = float((w < bw[i]).mean() * 100.0)          # percentile of the CURRENT width among the previous N (no lookahead)
    c["w_rank"] = rank
    wmin = c["bw"].rolling(10).min().shift(1)
    wq = c["bw"].rolling(100).quantile(0.25).shift(1)
    c["release"] = ((wmin <= wq) & (c["bw"] > wmin * float(_cfg("MBB_RELEASE_MULT", 1.15)))).fillna(False)
    return c


def find_trades(c, name, lot, spec, tf=15):
    """c = add_indicators(build_candles(...)). Trade list for ONE variant. Pure function, no network."""
    delta = float(_cfg("BACKTEST_DELTA", 0.5))
    cost = float(_cfg("BACKTEST_COST_PER_TRADE", 60))
    rsi_lvl = float(_cfg("BT5_RSI_LEVEL", 50))
    last_entry = _cfg("BACKTEST_LAST_ENTRY", dt.time(15, 0))
    first_alert = _cfg("BACKTEST_FIRST_ALERT", dt.time(9, 30))
    bearish_on = bool(_cfg("BB_BEARISH_ENABLED", True))
    floor = float(_cfg("MBB_W_FLOOR_PCTL", 30))
    atr_m = float(_cfg("MBB_ATR_STOP", 1.5))
    md0, md1 = dt.time(12, 0), dt.time(13, 30)
    warm = max(int(_cfg("MBB_W_LOOKBACK", 60)) + 25, 110)

    o, h, l, cl = (c[k].to_numpy(float) for k in ("open", "high", "low", "close"))
    vw, rsi, atr = c["vwap"].to_numpy(float), c["rsi"].to_numpy(float), c["atr"].to_numpy(float)
    mid, up_b, lo_b = c["bb_mid"].to_numpy(float), c["bb_up"].to_numpy(float), c["bb_lo"].to_numpy(float)
    wr, rel = c["w_rank"].to_numpy(float), c["release"].to_numpy(bool)
    a, b = c["macd"].to_numpy(float), c["sig"].to_numpy(float)
    up_x = np.zeros(len(c), bool)
    dn_x = np.zeros(len(c), bool)
    up_x[1:] = (a[:-1] <= b[:-1]) & (a[1:] > b[1:])
    dn_x[1:] = (a[:-1] >= b[:-1]) & (a[1:] < b[1:])
    ts = pd.to_datetime(c["timestamp"]).reset_index(drop=True)
    day = c["day"].to_numpy()
    n = len(c)
    mode, bbm = spec.get("exit", "cross"), spec.get("bb", "none")

    def want(i, bull):
        if bull:
            ok = up_x[i] and cl[i] > vw[i] and rsi[i] > rsi_lvl
        else:
            ok = dn_x[i] and bearish_on and cl[i] < vw[i] and rsi[i] < rsi_lvl
        if not ok:
            return False
        if bbm == "none":
            return True
        side = cl[i] > mid[i] if bull else cl[i] < mid[i]
        stretched = cl[i] > up_b[i] if bull else cl[i] < lo_b[i]
        if not side or stretched:
            return False
        if bbm == "floor":
            return bool(wr[i] >= floor)
        if bbm == "release":
            return bool(rel[i])
        return True

    def exit_signal(k, bull):
        if mode == "bbmid":
            return bool(cl[k] < mid[k]) if bull else bool(cl[k] > mid[k])
        return bool(dn_x[k]) if bull else bool(up_x[k])

    trades, per_day, free_from = [], {}, 0
    for i in range(warm, n - 1):
        ei = i + 1
        if ei < free_from or day[ei] != day[i]:
            continue
        if (ts.iloc[i] + pd.Timedelta(minutes=tf)).time() < first_alert or ts.iloc[ei].time() > last_entry:
            continue
        if spec.get("skip_midday") and md0 <= ts.iloc[ei].time() < md1:
            continue
        mx = spec.get("max_day")
        if mx and per_day.get(day[i], 0) >= int(mx):
            continue
        for bull in (True, False):
            if not want(i, bull):
                continue
            sgn = 1.0 if bull else -1.0
            entry = o[ei]
            stop = (entry - sgn * atr_m * atr[i]) if spec.get("stop") and not np.isnan(atr[i]) else None
            k, ex, xj, why = ei, None, ei, ""
            while True:
                if stop is not None:
                    if (bull and o[k] <= stop) or ((not bull) and o[k] >= stop):
                        ex, xj, why = o[k], k, "STOP(gap)"
                        break
                    if (bull and l[k] <= stop) or ((not bull) and h[k] >= stop):
                        ex, xj, why = stop, k, "STOP"
                        break
                if k == n - 1 or day[k + 1] != day[k]:
                    ex, xj, why = cl[k], k, "EOD"
                    break
                if exit_signal(k, bull):
                    ex, xj, why = o[k + 1], k + 1, "SIGNAL"
                    break
                k += 1
            pts = (ex - entry) * sgn
            free_from = xj if why == "SIGNAL" else xj + 1          # an open-exit may flip at that same open
            per_day[day[i]] = per_day.get(day[i], 0) + 1
            trades.append({
                "strategy": spec["label"], "index": name, "dir": "BUY(CE)" if bull else "SELL(PE)",
                "signal_candle": str(ts.iloc[i])[:16], "entry_time": str(ts.iloc[ei])[:16],
                "entry": round(float(entry), 2), "exit": round(float(ex), 2), "exit_time": str(ts.iloc[xj])[:16], "why": why,
                "candles": int(xj - ei), "pts": round(float(pts), 1), "pct": round(float(pts / entry * 100.0), 4),
                "rs": round(float(pts * delta * lot - cost), 1),
            })
            break
    return trades


def analyse(df1, name, lot):
    tf = int(_cfg("BT5_TF", 15))
    c = build_candles(df1, tf)
    if c is None or len(c) < 200:
        return {}, None
    c = add_indicators(c)
    drift = (float(c["close"].iloc[-1]) / float(c["close"].iloc[0]) - 1.0) * 100.0
    return {v["label"]: find_trades(c, name, lot, v, tf) for v in VARIANTS}, drift


def _pf(r):
    w, lo = r[r > 0].sum(), -r[r <= 0].sum()
    return float("inf") if lo <= 0 else float(w / lo)


def _fmt_pf(x):
    return "inf" if x == float("inf") else f"{x:.2f}"


def _checks(df):
    """Verdict checks on the % return series (sorted by entry time)."""
    r = df["pct"].to_numpy()
    n = len(r)
    t = r.mean() / (r.std(ddof=1) / np.sqrt(n)) if n > 2 and r.std(ddof=1) > 0 else float("nan")
    cost = float(_cfg("BACKTEST_COST_PER_TRADE", 60))
    q = [df.iloc[k * n // 4:(k + 1) * n // 4]["pct"].sum() for k in range(4)]
    no5 = float(np.sort(r)[:-5].sum()) if n > 5 else float("nan")
    idx_ok = all(g["pct"].sum() > 0 for _, g in df.groupby("index"))
    c120 = float((df["rs"] - 120 + cost * 0).sum())
    ok = {"t>=2": t >= 2.0, "cost+120": c120 > 0, "3/4 quarters": sum(x > 0 for x in q) >= 3, "no best5": no5 > 0, "both indices": idx_ok}
    return t, q, no5, c120, ok


def _block(lines, df, title):
    df = df.sort_values("entry_time").reset_index(drop=True)
    s = P._stats(df["rs"].tolist())
    t, q, no5, c120, ok = _checks(df)
    r = df["pct"]
    lines += ["", f"-- {title}: {len(df)} trade ({(df['dir'] == 'BUY(CE)').sum()} buy / {(df['dir'] != 'BUY(CE)').sum()} sell) --",
              f"win {(r > 0).mean() * 100:.0f}%  PF(Rs) {_fmt_pf(s['pf'])}  total Rs{s['total']:.0f}  avg {r.mean():+.3f}%/trade  t-stat {t:.2f}  maxDD Rs{s['dd']:.0f}  worst Rs{s['worst']:.0f}",
              f"avg win {r[r > 0].mean() if (r > 0).any() else 0:+.2f}% / avg loss {r[r <= 0].mean() if (r <= 0).any() else 0:+.2f}%   avg hold {df['candles'].mean():.1f} candle",
              f"quarters (sum %): " + "  ".join(f"{x:+.1f}" for x in q) + f"   | without best 5 trades: {no5:+.1f}%   | total with Rs120 extra cost/trade: Rs{c120:.0f}"]
    for dr, g in df.groupby("dir"):
        lines.append(f"  {dr:9s}: {len(g):3d} trade, win {(g['pct'] > 0).mean() * 100:3.0f}%, avg {g['pct'].mean():+.3f}%, total Rs{g['rs'].sum():.0f}")
    for ix, g in df.groupby("index"):
        lines.append(f"  {ix:9s}: {len(g):3d} trade, win {(g['pct'] > 0).mean() * 100:3.0f}%, avg {g['pct'].mean():+.3f}%, total Rs{g['rs'].sum():.0f}")
    for why, g in df.groupby("why"):
        lines.append(f"  exit {why:9s}: {len(g):3d} trade, avg {g['pct'].mean():+.3f}%, win {(g['pct'] > 0).mean() * 100:3.0f}%")
    tt = pd.to_datetime(df["entry_time"])
    m = df.groupby(tt.dt.to_period("M"))["rs"].agg(["count", "sum"])
    lines.append("  month: " + "  ".join(f"{k} {int(v['count'])}t Rs{v['sum']:.0f}" for k, v in m.iterrows()))
    lines.append("  checks: " + " | ".join(f"{k} {'PASS' if v else 'FAIL'}" for k, v in ok.items()))
    return ok


def build_report(by_variant, notes, months):
    lines = [f"BACKTEST 6: MACD({','.join(str(x) for x in _cfg('MBB_MACD', (9, 20, 9)))}) + Bollinger({int(_cfg('MBB_BB_PERIOD', 20))},{float(_cfg('MBB_BB_STD', 2.0)):g}) "
             f"{int(_cfg('BT5_TF', 15))}-min, entry next open, intraday only (last ~{months} month, ALL days)",
             f"Rs proxy: points x delta {float(_cfg('BACKTEST_DELTA', 0.5)):g} x lot - Rs {float(_cfg('BACKTEST_COST_PER_TRADE', 60)):g}/trade. Stop vs signal in one candle = stop first.", ""]
    lines += notes
    summary, passed = [], {}
    for v in VARIANTS:
        lb = v["label"]
        tr = by_variant.get(lb, [])
        if not tr:
            summary.append(f"{lb[:52]:52s}  0 trade")
            continue
        df = pd.DataFrame(tr).sort_values("entry_time").reset_index(drop=True)
        s = P._stats(df["rs"].tolist())
        t, q, no5, c120, ok = _checks(df)
        passed[lb] = sum(ok.values())
        summary.append(f"{lb[:52]:52s} n{len(df):4d} win{(df['pct'] > 0).mean() * 100:3.0f}% PF{_fmt_pf(s['pf']):>5s} Rs{s['total']:7.0f} avg{df['pct'].mean():+.3f}% t{t:5.2f} checks {sum(ok.values())}/5")
    lines += ["=========== SUMMARY (same data, same costs) ===========", *summary]
    for v in VARIANTS:
        tr = by_variant.get(v["label"], [])
        lines += ["", f"=========== {v['label']} ==========="]
        if not tr:
            lines.append("0 trade")
            continue
        _block(lines, pd.DataFrame(tr), "ALL (Nifty + Sensex)")
    lines += ["", "READ: a variant is worth paper-trading only if it passes ALL 5 checks (t>=2, still + at Rs120 extra cost, 3 of 4 quarters +, + without the best 5 trades, both indices +).",
              "If variants 3-7 do not beat variant 1 on t-stat AND on 'without best 5', the BB part adds nothing -> keep variant 1 / stop.",
              "WARNING: the test window is a rising market (Nifty ~ +10%). A BUY-only edge can just be drift - compare with the drift line above.",
              "NOTE: option premium, theta, spread, slippage not modelled. ~600 trades over 2 indices is still a small sample."]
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
        res, drift = analyse(df1, nm, int(lots.get(nm, 1)))
        for k, v in res.items():
            by_variant[k] += v
        notes.append(f"{nm}: {days} trading day data, index drift over the period {drift if drift is None else round(drift, 1)}%, "
                     + ", ".join(f"v{k[0]} {len(v)}t" for k, v in res.items()) + f" ({time.time() - t0:.0f}s)")
        print(notes[-1], flush=True)
    text = build_report(by_variant, notes, months)
    print(text, flush=True)
    P.send([x for v in by_variant.values() for x in v], text)
