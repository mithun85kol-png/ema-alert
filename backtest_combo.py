"""Backtest 4: TWO strategies in ONE run on the same Nifty / Sensex data, reported side by side.

STRATEGY A  = "BB breakout + 5-min trigger"  (same as backtest_5m_bb.py)
   BB candle closes outside the band (rule BT3_RULE) -> within BT2_ENTRY_WINDOW_CANDLES 5-min candles one closes beyond the BB candle's
   close -> entry next open -> SL = BB candle low/high -> exit when a 5-min candle closes back inside the band.

STRATEGY B  = "BB reversal"  (the reverse idea: fade the move outside the band)
   SELL (put): a candle closes ABOVE the upper band (the "outside excursion"). The FIRST later candle that closes back INSIDE the band
               and is RED = signal. Entry = OPEN of the next candle.
   BUY (call): mirror - a candle closes BELOW the lower band; the first candle that closes back inside and is GREEN = signal.
   STOP LOSS : OUTSIDE the band = the extreme of the whole outside excursion (SELL: highest high from the first outside candle up to and
               including the reversal candle; BUY: lowest low) +/- BT4_REV_STOP_BUFFER points.
   TARGET    : the OPPOSITE band (SELL: lower band, BUY: upper band). The band of the last CLOSED candle is used (no lookahead); filled at
               the band when price touches it (at the open if it gaps through).
   If the first candle back inside has the wrong colour, that excursion is dropped (no trade). End of day: exit at the last close.

Both run on BT4_TF-minute candles (5 default, or 15). Same filters for both: expiry-only (BT2_EXPIRY_ONLY), max 1 call + 1 put per index per
day (BT3_ONE_CALL_ONE_PUT), one position at a time inside a strategy, stop before target when both are inside one candle.
A and B are simulated independently on the same data (they may overlap in time); "COMBINED" simply adds their trades.
P&L (Rs) = points x BACKTEST_DELTA x lot - BACKTEST_COST_PER_TRADE (ATM option proxy; premium/theta/spread NOT modelled).

Run: SCAN_MODE=backtest4. Needs backtest_5m_bb.py next to it.
"""
import datetime as dt
import time

import numpy as np
import pandas as pd

import config
import backtest_5m_bb as P


def _cfg(name, default):
    return getattr(config, name, default)


def find_reversal_trades(d, name, lot, only_days=None, tf=5, one_per_dir=True, opt=None):
    """Strategy B on the indicator frame d (needs timestamp/open/high/low/close/bb_up/bb_lo). Pure function, no network."""
    delta = float(_cfg("BACKTEST_DELTA", 0.5))
    cost = float(_cfg("BACKTEST_COST_PER_TRADE", 60))
    last_entry = _cfg("BACKTEST_LAST_ENTRY", dt.time(15, 0))
    first_alert = _cfg("BACKTEST_FIRST_ALERT", dt.time(9, 30))
    buf = float(_cfg("BT4_REV_STOP_BUFFER", 0.0))
    bearish_on = bool(_cfg("BB_BEARISH_ENABLED", True))
    opt = opt or {}
    tgt_mode = opt.get("target", "opp")          # "opp" = opposite band, "mid" = middle band (20 SMA)
    rsi_ext = float(opt.get("rsi_ext", 0))       # >0: the outside excursion must have reached RSI >= this (SELL) / <= 100-this (BUY)
    hold_one = str(opt.get("hold", _cfg("BT4_B_HOLD", "target"))).lower() == "one"     # "one" = exit at the CLOSE of the entry candle
    use_sl = bool(opt.get("use_sl", _cfg("BT4_B_USE_SL", True)))
    sl_mode = opt.get("sl", "exc")               # "exc" = beyond the whole excursion, "cand" = beyond the reversal candle only
    rsi = d["rsi"].astype(float).to_numpy() if "rsi" in d.columns else np.full(len(d), np.nan)

    ts = pd.to_datetime(d["timestamp"]).reset_index(drop=True)
    day = np.array([x.date() for x in ts])
    o, h, l, c = (d[k].astype(float).to_numpy() for k in ("open", "high", "low", "close"))
    up, dn = d["bb_up"].astype(float).to_numpy(), d["bb_lo"].astype(float).to_numpy()
    n = len(d)

    trades, taken = [], set()
    state = {"SELL": None, "BUY": None}     # (extreme price) of the running outside excursion
    busy_until = -1
    for i in range(1, n - 1):
        if day[i] != day[i - 1]:
            state = {"SELL": None, "BUY": None}
        if np.isnan(up[i]) or np.isnan(dn[i]):
            continue
        for side in ("SELL", "BUY"):
            sell = side == "SELL"
            outside = c[i] > up[i] if sell else c[i] < dn[i]
            if outside:
                st = state[side]
                rx = rsi[i]
                if st is None:
                    state[side] = (h[i] if sell else l[i], rx)
                else:
                    pr = st[1]
                    rr = pr if np.isnan(rx) else (rx if np.isnan(pr) else (max(pr, rx) if sell else min(pr, rx)))
                    state[side] = ((max(st[0], h[i]) if sell else min(st[0], l[i])), rr)
                continue
            st = state[side]
            if st is None:
                continue
            st, st_rsi = st
            state[side] = None                       # the first candle back inside ends this excursion, trade or not
            if (sell and not c[i] < o[i]) or ((not sell) and not c[i] > o[i]):
                continue                             # wrong colour -> no reversal signal
            if sell and not bearish_on:
                continue
            if rsi_ext > 0:
                if np.isnan(st_rsi) or (sell and st_rsi < rsi_ext) or ((not sell) and st_rsi > 100.0 - rsi_ext):
                    continue
            if (ts.iloc[i] + pd.Timedelta(minutes=tf)).time() < first_alert:
                continue
            if only_days is not None and day[i] not in only_days:
                continue
            if one_per_dir and (day[i], side) in taken:
                continue
            ej = i + 1
            if ej >= n or day[ej] != day[i] or ej <= busy_until or ts.iloc[ej].time() > last_entry:
                continue
            ext = max(st, h[i]) if sell else min(st, l[i])
            if sl_mode == "cand":
                ext = h[i] if sell else l[i]
            stop = ext + buf if sell else ext - buf
            entry = o[ej]
            sgn = -1.0 if sell else 1.0
            risk = (stop - entry) if sell else (entry - stop)
            if risk <= 0:
                continue
            tgt0 = ((up[i] + dn[i]) / 2.0) if tgt_mode == "mid" else (dn[i] if sell else up[i])
            if not np.isnan(tgt0) and ((sell and entry <= tgt0) or ((not sell) and entry >= tgt0)):
                continue                             # price is already beyond the opposite band at entry - nothing left to target
            last_j = ej
            while last_j + 1 < n and day[last_j + 1] == day[i]:
                last_j += 1
            end_j = ej if hold_one else last_j
            ex, ex_j, why = None, end_j, ("1-CANDLE" if hold_one else "EOD")
            for k in range(ej, end_j + 1):
                tgt = ((up[k - 1] + dn[k - 1]) / 2.0) if tgt_mode == "mid" else (dn[k - 1] if sell else up[k - 1])   # target of the last CLOSED candle
                if use_sl and ((sell and o[k] >= stop) or ((not sell) and o[k] <= stop)):
                    ex, ex_j, why = o[k], k, "SL(gap)"
                    break
                if use_sl and ((sell and h[k] >= stop) or ((not sell) and l[k] <= stop)):
                    ex, ex_j, why = stop, k, "SL"
                    break
                if hold_one:
                    continue
                if not np.isnan(tgt):
                    if (sell and o[k] <= tgt) or ((not sell) and o[k] >= tgt):
                        ex, ex_j, why = o[k], k, "TARGET(gap)"
                        break
                    if (sell and l[k] <= tgt) or ((not sell) and h[k] >= tgt):
                        ex, ex_j, why = tgt, k, "TARGET"
                        break
            if ex is None:
                ex = c[end_j]
            pts = (ex - entry) * sgn
            busy_until = ex_j
            taken.add((day[i], side))
            trades.append({
                "strategy": "B reversal", "variant": opt.get("label", "base"), "index": name, "dir": "SELL(PE)" if sell else "BUY(CE)",
                "bb_candle": str(ts.iloc[i])[:16], "entry_time": str(ts.iloc[ej])[:16],
                "entry": round(float(entry), 2), "stop": round(float(stop), 2), "risk_pts": round(float(risk), 1),
                "exit": round(float(ex), 2), "exit_time": str(ts.iloc[ex_j])[:16], "why": why,
                "pts": round(float(pts), 1), "rs": round(float(pts * delta * lot - cost), 1),
            })
    return trades


GRID = [
    {"label": "base (opp band, SL excursion)"},
    {"label": "mid target", "target": "mid"},
    {"label": "RSI70 excursion", "rsi_ext": 70},
    {"label": "mid + RSI70", "target": "mid", "rsi_ext": 70},
    {"label": "mid + tight SL", "target": "mid", "sl": "cand"},
    {"label": "mid + RSI70 + tight SL", "target": "mid", "rsi_ext": 70, "sl": "cand"},
    {"label": "opp + RSI70 + tight SL", "rsi_ext": 70, "sl": "cand"},
]


def grid_report(all_grid):
    """all_grid = {index: {label: trades}}. One compact table; H1/H2 = first / second half of the period (is it stable?)."""
    lines = ["", "=========== B VARIANTS (same data, same costs) ===========",
             "n=trades win%=win rate PF=profit factor DD=max drawdown Rs  H1/H2 = Rs in first / second half of the period  +mo = positive months",
             "Nifty / Sensex = total Rs per index (a real edge should be + on BOTH)"]
    labels = [g["label"] for g in GRID]
    for lb in labels:
        tr = [x for nm in all_grid for x in all_grid[nm].get(lb, [])]
        if not tr:
            lines.append(f"{lb[:26]:26s} 0 trade")
            continue
        df = pd.DataFrame(tr).sort_values("entry_time")
        s = P._stats(df["rs"].tolist())
        pf = "inf" if s["pf"] == float("inf") else f"{s['pf']:.2f}"
        dates = sorted(df["entry_time"].str[:10].unique())
        cut = dates[len(dates) // 2]
        h1, h2 = df[df["entry_time"].str[:10] < cut]["rs"].sum(), df[df["entry_time"].str[:10] >= cut]["rs"].sum()
        mo = df.assign(m=df["entry_time"].str[:7]).groupby("m")["rs"].sum()
        per = " ".join(f"{nm[:3]} {df[df['index'] == nm]['rs'].sum():.0f}" for nm in sorted(df["index"].unique()))
        lines.append(f"{lb[:26]:26s} n{s['n']:3d} win{s['win']:3.0f}% PF{pf:>5s} Rs{s['total']:6.0f} DD{s['dd']:6.0f} | H1 {h1:6.0f} H2 {h2:6.0f} | +mo {int((mo > 0).sum())}/{len(mo)} | {per}")
    lines.append("READ: pick a variant only if PF > 1.3, H1 and H2 BOTH positive, both indices positive, most months positive. Otherwise it is noise.")
    return lines


def stress_report(trades, strategy="A breakout", only_dir=None):
    """Cost stress-test + walk-forward for one strategy. Pure function over the trade list (no network)."""
    tr = [x for x in trades if x.get("strategy") == strategy and (only_dir is None or x.get("dir") == only_dir)]
    lines = ["", f"=========== STRESS TEST: {strategy}{' ' + only_dir + ' ONLY' if only_dir else ''} ==========="]
    if len(tr) < 10:
        return lines + ["too few trades"]
    df = pd.DataFrame(tr)
    df["t"] = pd.to_datetime(df["entry_time"])
    df = df.sort_values("t").reset_index(drop=True)
    lots = _cfg("BACKTEST_LOTS", {"NIFTY 50": 65, "SENSEX": 20})
    delta = float(_cfg("BACKTEST_DELTA", 0.5))
    base_cost = float(_cfg("BACKTEST_COST_PER_TRADE", 60))

    def pf_of(r):
        w, l = r[r > 0].sum(), -r[r <= 0].sum()
        return float("inf") if l <= 0 else w / l

    lines.append("1) COST / SLIPPAGE: extra Rs per trade on top of the base cost (1 index pt ~ Rs 32 Nifty / Rs 10 Sensex)")
    for extra in (0, 60, 120, 200, 300):
        r = df["rs"] - extra
        s = P._stats(r.tolist())
        n_ok = sum(1 for ix, g in df.assign(r=r).groupby("index") if g["r"].sum() > 0)
        pf = pf_of(r)
        lines.append(f"  extra Rs{extra:3d}: total Rs{s['total']:7.0f}  PF {('inf' if pf == float('inf') else f'{pf:.2f}'):>4s}  win {s['win']:3.0f}%  DD Rs{s['dd']:6.0f}  indices positive {n_ok}/{df['index'].nunique()}")
    be = df["rs"].sum() / len(df)
    lines.append(f"  break-even extra cost = about Rs{be:.0f} per trade (above this the strategy loses money)")

    lines.append("2) WALK-FORWARD: the period cut into 4 equal parts (is it stable or one lucky stretch?)")
    n = len(df)
    for k in range(4):
        g = df.iloc[k * n // 4:(k + 1) * n // 4]
        pf = pf_of(g["rs"])
        lines.append(f"  part {k + 1} ({str(g['t'].iloc[0])[:10]} to {str(g['t'].iloc[-1])[:10]}): {len(g):3d} trade  total Rs{g['rs'].sum():7.0f}  PF {('inf' if pf == float('inf') else f'{pf:.2f}'):>4s}")

    lines.append("3) ONE-LUCKY-TRADE CHECK")
    for k in (0, 3, 5, 10):
        r = df["rs"].sort_values(ascending=False).iloc[k:]
        lines.append(f"  without best {k:2d} trade: total Rs{r.sum():7.0f}  PF {pf_of(r):.2f}")

    mo = df.groupby(df["t"].dt.to_period("M"))["rs"].sum()
    lines.append(f"4) MONTHS: positive {(mo > 0).sum()}/{len(mo)}, best Rs{mo.max():.0f}, worst Rs{mo.min():.0f}")
    lines.append("5) STREAK: longest losing run = " + str(max((len(list(g)) for k, g in __import__('itertools').groupby(df['rs'] <= 0) if k), default=0)) + " trade")

    lines.append("6) VERDICT RULE: still positive at extra Rs120, 3 of 4 parts positive, positive without the best 5 trades, both indices positive -> worth paper-trading. Otherwise not.")
    r120 = (df["rs"] - 120)
    parts_pos = sum(1 for k in range(4) if df.iloc[k * n // 4:(k + 1) * n // 4]["rs"].sum() > 0)
    no5 = df["rs"].sort_values(ascending=False).iloc[5:].sum()
    idx_ok = all(g["rs"].sum() > 0 for _, g in df.groupby("index"))
    ok = [r120.sum() > 0, parts_pos >= 3, no5 > 0, idx_ok]
    lines.append("   checks: cost120 " + ("PASS" if ok[0] else "FAIL") + " | parts " + ("PASS" if ok[1] else "FAIL") + f"({parts_pos}/4)" + " | no-best-5 " + ("PASS" if ok[2] else "FAIL") + " | both indices " + ("PASS" if ok[3] else "FAIL"))
    return lines


def analyse(M, name, df1, lot):
    t = pd.to_datetime(df1["timestamp"])
    df1 = df1[(t.dt.time >= dt.time(9, 15)) & (t.dt.time < dt.time(15, 30))]
    tf = int(_cfg("BT4_TF", 5))
    d5 = M.resample_75min(df1, "5min", dt.time(9, 15))
    if d5 is None or len(d5) == 0:
        return [], []
    d5 = d5.reset_index(drop=True)
    dbb = M._bb_eval(d5 if tf == 5 else M.resample_75min(df1, f"{tf}min", dt.time(9, 15)))
    if dbb is None:
        return [], []
    only = None
    if _cfg("BT2_EXPIRY_ONLY", True):
        wd = _cfg("BT2_EXPIRY_WEEKDAY", {"NIFTY 50": 1, "SENSEX": 3}).get(name)
        if wd is None:
            return [], []
        only = P.expiry_days(pd.to_datetime(df1["timestamp"]).dt.date.unique(), wd)
        analyse.exp = getattr(analyse, "exp", {})
        analyse.exp[name] = len(only)
    one = bool(_cfg("BT3_ONE_CALL_ONE_PUT", True))
    rule = (config.BB_RULES or {}).get(_cfg("BT3_RULE", "comm_idx_15"), {})
    a = P.find_trades(dbb, d5, name, lambda i, bull: M._bb_signal(dbb, i, bull, rule, name), lot, only, tf=tf, one_per_dir=one)
    for x in a:
        x["strategy"] = "A breakout"
    b = find_reversal_trades(dbb, name, lot, only, tf=tf, one_per_dir=one)
    if _cfg("BT4_GRID", False):
        analyse.grid = getattr(analyse, "grid", {})
        analyse.grid[name] = {}
        for opt in GRID:
            analyse.grid[name][opt["label"]] = find_reversal_trades(dbb, name, lot, only, tf=tf, one_per_dir=one, opt=opt)
    return a, b


def run(M):
    if bool(_cfg("MBB_ONLY", False)):                 # MACD + Bollinger backtest instead (backtest_macd_bb.py)
        import backtest_macd_bb
        backtest_macd_bb.run(M)
        return
    if bool(_cfg("BT5_CROSS_ONLY", False)):          # 15-min EMA/MACD 9/20 cross + VWAP + RSI backtest instead (backtest_cross.py)
        import backtest_cross
        backtest_cross.run(M)
        return
    import instruments
    months = int(_cfg("BACKTEST_MONTHS", 6))
    keys = instruments.resolve_indices(config.INDICES)
    names = list(_cfg("BACKTEST_INDICES", ["NIFTY 50", "SENSEX"]))
    lots = _cfg("BACKTEST_LOTS", {"NIFTY 50": 65, "SENSEX": 20})
    all_trades, notes = [], []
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
        a, b = analyse(M, nm, df1, int(lots.get(nm, 1)))
        all_trades += a + b
        ex = getattr(analyse, "exp", {}).get(nm)
        notes.append(f"{nm}: {days} trading day data" + (f", {ex} expiry day" if ex is not None else "")
                     + f", A {len(a)} trade, B {len(b)} trade ({time.time() - t0:.0f}s)")
        print(notes[-1], flush=True)
    text = build_report(all_trades, notes, months)
    if _cfg("BT4_STRESS", True):
        text += "\n" + "\n".join(stress_report(all_trades, "A breakout"))
        text += "\n" + "\n".join(stress_report(all_trades, "A breakout", only_dir="SELL(PE)"))
        text += "\n" + "\n".join(stress_report(all_trades, "A breakout", only_dir="BUY(CE)"))
    if _cfg("BT4_GRID", False) and getattr(analyse, "grid", None):
        text += "\n" + "\n".join(grid_report(analyse.grid))
        for nm, gd in analyse.grid.items():
            for lb, tr in gd.items():
                all_trades += [dict(x, index=nm) for x in tr if lb != GRID[0]["label"]]
    print(text, flush=True)
    P.send(all_trades, text)


def _section(lines, sub, title):
    s = P._stats(sub["rs"].tolist())
    pf = "inf" if s["pf"] == float("inf") else f"{s['pf']:.2f}"
    wins, loss = sub[sub["pts"] > 0], sub[sub["pts"] <= 0]
    lines += ["", f"-- {title}: {len(sub)} trade ({(sub['dir'] == 'BUY(CE)').sum()} buy / {(sub['dir'] != 'BUY(CE)').sum()} sell) --",
              f"win {s['win']:.0f}%  total Rs{s['total']:.0f}  avg Rs{s['avg']:.0f}  PF {pf}  maxDD Rs{s['dd']:.0f}  best Rs{s['best']:.0f}  worst Rs{s['worst']:.0f}",
              f"avg pts {sub['pts'].mean():+.1f}  avg risk {sub['risk_pts'].mean():.1f} pts  avg win {wins['pts'].mean() if len(wins) else 0:+.1f} / avg loss {loss['pts'].mean() if len(loss) else 0:+.1f} pts"]
    for why, g in sub.groupby("why"):
        lines.append(f"  exit {why:11s}: {len(g):3d} trade, avg {g['pts'].mean():+6.1f} pts, win {(g['pts'] > 0).mean() * 100:3.0f}%")
    for dr, g in sub.groupby("dir"):
        lines.append(f"  {dr:9s}: {len(g):3d} trade, win {(g['pts'] > 0).mean() * 100:3.0f}%, total Rs{g['rs'].sum():.0f}")
    m = sub.assign(month=sub["entry_time"].str[:7]).groupby("month")["rs"].agg(["count", "sum"])
    lines.append("  month: " + "  ".join(f"{k} {int(r['count'])}t Rs{r['sum']:.0f}" for k, r in m.iterrows()))


def build_report(trades, notes, months):
    tf = int(_cfg("BT4_TF", 5))
    lines = [f"BACKTEST 4: A breakout vs B BB-reversal, {tf}-min candles, "
             f"{'EXPIRY DAYS ONLY' if _cfg('BT2_EXPIRY_ONLY', True) else 'ALL DAYS'}, "
             f"{'max 1 call + 1 put/day' if _cfg('BT3_ONE_CALL_ONE_PUT', True) else 'no daily limit'} (last ~{months} month)",
             "A = BB candle outside band -> 5m close beyond it -> SL BB candle extreme -> exit when close back inside band",
             ("B = outside-band excursion -> first 15-min candle closes back inside (right colour) -> ENTRY next candle OPEN -> EXIT that same candle's CLOSE (SL beyond the excursion extreme stays active)" if str(_cfg("BT4_B_HOLD", "target")).lower() == "one" else "B = outside-band excursion -> first candle back inside (right colour) -> SL beyond the excursion extreme -> target = opposite band"),
             f"Rs proxy: points x delta {float(_cfg('BACKTEST_DELTA', 0.5)):g} x lot - Rs {float(_cfg('BACKTEST_COST_PER_TRADE', 60)):g}/trade. SL-vs-target same candle = SL first.", ""]
    lines += notes
    if not trades:
        return "\n".join(lines + ["", "Kono trade paoa jay ni."])
    df = pd.DataFrame(trades).sort_values("entry_time")
    for scope in ["ALL"] + sorted(df["index"].unique()):
        sub = df if scope == "ALL" else df[df["index"] == scope]
        lines += ["", f"=========== {scope} ==========="]
        for strat in ("A breakout", "B reversal"):
            g = sub[sub["strategy"] == strat]
            if len(g):
                _section(lines, g, strat)
            else:
                lines += ["", f"-- {strat}: 0 trade --"]
        _section(lines, sub, "COMBINED (A + B, simple sum)")
    lines += ["", "NOTE: option premium, theta, spread, slippage model kora hoyni. Sample choto hole result noise hote pare."]
    return "\n".join(lines)
