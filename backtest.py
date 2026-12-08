"""Backtest of the Bollinger alert rule on Nifty 50 / Sensex 15-min candles (run with SCAN_MODE=backtest on GitHub Actions).

What it does
  1. Downloads BACKTEST_MONTHS of 1-minute index candles from Upstox (V3 historical API, 27-day chunks) and builds the same
     15-min candles / indicators the live bot uses.
  2. Replays the CURRENT index alert rule (config.BB_RULES["comm_idx_15"], BB_STD, RSI, MACD side, candle move, outside %, ...)
     with the bot's own functions (_bb_eval / _bb_signal) on every candle.
  3. Each alert is traded on the UNDERLYING in 5 exit variants, converted to rupees as an ATM option proxy:
         P&L (Rs) = points x BACKTEST_DELTA x lot size - BACKTEST_COST_PER_TRADE
     Entry = OPEN of the candle after the alert candle. Intraday only (exit at the last candle of the day at the latest).
     If a candle touches both stop and target the stop is assumed first (conservative).
  4. Sends a summary (+ trades CSV) to Telegram and prints it in the log.
Limits (said in the report): option premium / theta / spread / slippage are NOT modelled - it is a rupee proxy of the index move.
"""
import datetime as dt
import io
import time

import pandas as pd
import requests

import config

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def fetch_1min(M, key, months):
    """Last `months` months of 1-minute candles (pre-today) as a DataFrame, oldest first."""
    headers = {"Authorization": f"Bearer {config.UPSTOX_ACCESS_TOKEN}", "Accept": "application/json"}
    end = M._now_ist().date() - dt.timedelta(days=1)
    stop = end - dt.timedelta(days=int(months * 30.5))
    rows = []
    while end > stop:
        frm = max(stop, end - dt.timedelta(days=27))
        M._hist_fetch_limiter.wait()
        url = M.UPSTOX_HISTORICAL_1MIN_URL.format(instrument_key=key, to_date=end.isoformat(), from_date=frm.isoformat())
        try:
            resp = M._get_with_retry(url, headers=headers, timeout=40)
            resp.raise_for_status()
            rows += resp.json().get("data", {}).get("candles", []) or []
        except Exception as e:
            print(f"backtest: chunk {frm}..{end} failed: {e}", flush=True)
        end = frm - dt.timedelta(days=1)
    if not rows:
        return pd.DataFrame()
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume", "oi"])
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.drop_duplicates("timestamp").sort_values("timestamp").reset_index(drop=True)
    return df[["timestamp", "open", "high", "low", "close", "volume"]]


def _simulate(d, i, bull, entry_i, variant, sl_pts, delta, lot, cost):
    """One trade on the underlying. Returns (exit_price, exit_time, reason, rupees)."""
    n = len(d)
    day = str(d.iloc[entry_i]["timestamp"])[:10]
    last = entry_i
    while last + 1 < n and str(d.iloc[last + 1]["timestamp"])[:10] == day:
        last += 1
    sgn = 1.0 if bull else -1.0
    entry = float(d.iloc[entry_i]["open"])
    r = d.iloc[i]
    if variant in ("struct", "struct_2R"):
        ext = float(r["low"] if bull else r["high"])
        risk = max(abs(entry - ext), entry * 0.0005)
        stop = entry - sgn * risk
        target = entry + sgn * 2 * risk if variant == "struct_2R" else None
    else:
        risk = sl_pts
        stop = entry - sgn * sl_pts
        target = None
    best = entry
    ex, et, why = None, None, "EOD"
    for k in range(entry_i, last + 1):
        o, h, l, c = (float(d.iloc[k][x]) for x in ("open", "high", "low", "close"))
        if variant != "hold":
            if (bull and o <= stop) or ((not bull) and o >= stop):
                ex, et, why = o, d.iloc[k]["timestamp"], "SL(gap)"
                break
            if (bull and l <= stop) or ((not bull) and h >= stop):
                ex, et, why = stop, d.iloc[k]["timestamp"], "SL"
                break
            if target is not None and ((bull and h >= target) or ((not bull) and l <= target)):
                ex, et, why = target, d.iloc[k]["timestamp"], "TARGET"
                break
            if variant == "trail":
                best = max(best, h) if bull else min(best, l)
                ns = best - sgn * risk
                stop = max(stop, ns) if bull else min(stop, ns)
    if ex is None:
        ex, et = float(d.iloc[last]["close"]), d.iloc[last]["timestamp"]
    pts = (ex - entry) * sgn
    return entry, ex, et, why, pts * delta * lot - cost, pts


def _sim_bb5(d5, entry_ts, entry, bull, sl_pts, delta, lot, cost, use_sl):
    """Exit on 5-min candles: BUY -> a RED 5-min candle that touched the upper band (high >= bb_up) and CLOSED back inside
    (close < bb_up); SELL -> a GREEN candle that touched the lower band and closed back above it. Exit at that candle's close.
    use_sl: also a hard stop of sl_pts (checked on every 5-min candle's range). Otherwise EOD close."""
    sgn = 1.0 if bull else -1.0
    day = str(entry_ts)[:10]
    sub = d5[(d5["timestamp"] >= entry_ts) & (d5["day"] == day)]
    if sub.empty:
        return entry, entry, entry_ts, "NA", -cost, 0.0
    stop = entry - sgn * sl_pts
    ex, et, why = None, None, "EOD"
    for _, r in sub.iterrows():
        o, h, l, c = float(r["open"]), float(r["high"]), float(r["low"]), float(r["close"])
        if use_sl:
            if (bull and l <= stop) or ((not bull) and h >= stop):
                ex, et, why = (min(o, stop) if bull else max(o, stop)), r["timestamp"], "SL"
                break
        up, lo = r["bb_up"], r["bb_lo"]
        if pd.isna(up):
            continue
        if bull and h >= up and c < up and c < o:
            ex, et, why = c, r["timestamp"], "BB5"
            break
        if (not bull) and l <= lo and c > lo and c > o:
            ex, et, why = c, r["timestamp"], "BB5"
            break
    if ex is None:
        ex, et = float(sub.iloc[-1]["close"]), sub.iloc[-1]["timestamp"]
    pts = (ex - entry) * sgn
    return entry, ex, et, why, pts * delta * lot - cost, pts


def _stats(pnls):
    n = len(pnls)
    if not n:
        return {"n": 0, "win": 0.0, "total": 0.0, "avg": 0.0, "pf": 0.0, "dd": 0.0, "best": 0.0, "worst": 0.0}
    wins = [p for p in pnls if p > 0]
    loss = [-p for p in pnls if p <= 0]
    eq, peak, dd = 0.0, 0.0, 0.0
    for p in pnls:
        eq += p
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return {"n": n, "win": len(wins) / n * 100.0, "total": sum(pnls), "avg": sum(pnls) / n,
            "pf": (sum(wins) / sum(loss)) if sum(loss) > 0 else float("inf"), "dd": dd, "best": max(pnls), "worst": min(pnls)}


def analyse(M, name, df1, lot):
    """-> (trades list of dicts, forward-move stats) for one index."""
    delta = float(getattr(config, "BACKTEST_DELTA", 0.5))
    cost = float(getattr(config, "BACKTEST_COST_PER_TRADE", 60))
    maxloss = float(getattr(config, "BACKTEST_MAX_LOSS_RS", 500))
    sl_pts = maxloss / (delta * lot)
    t = pd.to_datetime(df1["timestamp"])
    df1 = df1[(t.dt.time >= dt.time(9, 15)) & (t.dt.time < dt.time(15, 30))]
    df15 = M.resample_75min(df1, "15min", dt.time(9, 15))
    d = M._bb_eval(df15)
    if d is None:
        return [], {}
    df5 = M.resample_75min(df1, "5min", dt.time(9, 15))
    d5 = M._bb_eval(df5)
    if d5 is not None:
        d5["day"] = d5["timestamp"].astype(str).str[:10]
    rule = (config.BB_RULES or {}).get("comm_idx_15", {})
    last_entry = getattr(config, "BACKTEST_LAST_ENTRY", dt.time(15, 0))
    first_alert = getattr(config, "BACKTEST_FIRST_ALERT", dt.time(9, 30))
    trades, fwd = [], {1: [], 2: [], 4: [], "eod": []}
    for i in range(40, len(d) - 1):
        ts = pd.Timestamp(d.iloc[i]["timestamp"])
        close_t = (ts + pd.Timedelta(minutes=15)).time()
        if close_t < first_alert:
            continue
        for bull in (True, False):
            if not getattr(config, "BB_BEARISH_ENABLED", True) and not bull:
                continue
            if M._bb_signal(d, i, bull, rule, name) is None:
                continue
            entry_i = i + 1
            if str(d.iloc[entry_i]["timestamp"])[:10] != str(d.iloc[i]["timestamp"])[:10]:
                continue
            if pd.Timestamp(d.iloc[entry_i]["timestamp"]).time() > last_entry:
                continue
            sgn = 1.0 if bull else -1.0
            e0 = float(d.iloc[entry_i]["open"])
            for kk in (1, 2, 4):
                if entry_i + kk - 1 < len(d) and str(d.iloc[entry_i + kk - 1]["timestamp"])[:10] == str(d.iloc[entry_i]["timestamp"])[:10]:
                    fwd[kk].append((float(d.iloc[entry_i + kk - 1]["close"]) - e0) * sgn)
            tr = {"index": name, "alert_candle": str(d.iloc[i]["timestamp"])[:16], "dir": "BUY(CE)" if bull else "SELL(PE)"}
            for v in ("hold", "fixed", "trail", "struct", "struct_2R"):
                entry, ex, et, why, rs, pts = _simulate(d, i, bull, entry_i, v, sl_pts, delta, lot, cost)
                tr[v + "_rs"] = round(rs, 1)
                tr[v + "_why"] = why
                if v == "hold":
                    tr["entry"], tr["eod_pts"] = round(entry, 2), round(pts, 1)
                    fwd["eod"].append(pts)
            if d5 is not None:
                ets = d.iloc[entry_i]["timestamp"]
                for v, usl in (("bb5", False), ("bb5_sl", True)):
                    entry, ex, et, why, rs, pts = _sim_bb5(d5, ets, e0, bull, sl_pts, delta, lot, cost, usl)
                    tr[v + "_rs"] = round(rs, 1)
                    tr[v + "_why"] = why
            trades.append(tr)
    return trades, fwd


def run(M):
    months = int(getattr(config, "BACKTEST_MONTHS", 6))
    import instruments
    keys = instruments.resolve_indices(config.INDICES)
    names = list(getattr(config, "BACKTEST_INDICES", ["NIFTY 50", "SENSEX"]))
    lots = getattr(config, "BACKTEST_LOTS", {"NIFTY 50": 65, "SENSEX": 20})
    all_trades, fwd_all, notes = [], {}, []
    for nm in names:
        key = keys.get(nm)
        if not key:
            notes.append(f"{nm}: instrument key paoa jay ni")
            continue
        t0 = time.time()
        df1 = fetch_1min(M, key, months)
        if df1.empty:
            notes.append(f"{nm}: history paoa jay ni")
            continue
        days = pd.to_datetime(df1["timestamp"]).dt.date.nunique()
        tr, fwd = analyse(M, nm, df1, int(lots.get(nm, 1)))
        all_trades += tr
        fwd_all[nm] = fwd
        notes.append(f"{nm}: {days} trading day data, {len(tr)} alert ({time.time() - t0:.0f}s)")
        print(notes[-1], flush=True)
    text = build_report(all_trades, fwd_all, notes, months)
    print(text, flush=True)
    send(all_trades, text)


def build_report(trades, fwd_all, notes, months):
    delta = float(getattr(config, "BACKTEST_DELTA", 0.5))
    maxloss = float(getattr(config, "BACKTEST_MAX_LOSS_RS", 500))
    lines = [f"BACKTEST (last ~{months} month, 15-min, index rule = comm_idx_15, BB {getattr(config, 'BB_STD', 1.2):g})",
             f"Rs proxy: points x delta {delta:g} x lot - Rs {getattr(config, 'BACKTEST_COST_PER_TRADE', 60):g} cost/trade", ""]
    lines += notes
    if not trades:
        lines += ["", "Kono alert/trade paoa jay ni."]
        return "\n".join(lines)
    df = pd.DataFrame(trades)
    labels = {"hold": "Stop nei, EOD exit", "fixed": f"Fixed SL Rs{maxloss:g}", "trail": f"Trailing SL (Rs{maxloss:g} dist)",
              "struct": "SL = alert candle er opposite end", "struct_2R": "Same SL + 2R target",
              "bb5": "EXIT: 5m red/green BB touch+inside", "bb5_sl": f"Same exit + Rs{maxloss:g} hard SL"}
    for scope in ["ALL"] + sorted(df["index"].unique()):
        sub = df if scope == "ALL" else df[df["index"] == scope]
        sub = sub.sort_values("alert_candle")
        lines += ["", f"== {scope}: {len(sub)} trade ({(sub['dir'] == 'BUY(CE)').sum()} buy / {(sub['dir'] != 'BUY(CE)').sum()} sell) =="]
        lines.append(f"{'variant':34s} {'win%':>5s} {'total':>9s} {'avg':>7s} {'PF':>5s} {'maxDD':>8s} {'worst':>7s}")
        for v, lb in labels.items():
            if v + "_rs" not in sub.columns:
                continue
            s = _stats(sub[v + "_rs"].tolist())
            pf = "inf" if s["pf"] == float("inf") else f"{s['pf']:.2f}"
            lines.append(f"{lb[:34]:34s} {s['win']:5.0f} {s['total']:9.0f} {s['avg']:7.0f} {pf:>5s} {s['dd']:8.0f} {s['worst']:7.0f}")
    lines += ["", "Signal-er por index kothay jay (signal dike, points, win% = positive):"]
    for nm, fw in fwd_all.items():
        for k, lb in ((1, "1 candle"), (2, "2 candle"), (4, "4 candle"), ("eod", "EOD")):
            v = fw.get(k) or []
            if v:
                lines.append(f"  {nm:9s} {lb:9s}: avg {sum(v) / len(v):+7.1f} pts, positive {sum(1 for x in v if x > 0) / len(v) * 100:3.0f}% ({len(v)})")
    lines += ["", "NOTE: option premium, theta, spread, slippage, gap-er SL fill model kora hoyni. Eta index move er Rs-proxy; real option e kom/beshi hote pare."]
    return "\n".join(lines)


def send(trades, text):
    tok, chat = getattr(config, "TELEGRAM_BOT_TOKEN", None), getattr(config, "TELEGRAM_CHAT_ID", None)
    if not tok or not chat:
        return
    try:
        body = "<pre>" + text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") + "</pre>"
        parts, cur = [], ""
        for ln in body.split("\n"):
            if len(cur) + len(ln) > 3500:
                parts.append(cur + "</pre>")
                cur = "<pre>"
            cur += ln + "\n"
        parts.append(cur if cur.rstrip().endswith("</pre>") else cur + "</pre>")
        for p in parts:
            requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          data={"chat_id": chat, "text": p, "parse_mode": "HTML"}, timeout=20)
        if trades:
            buf = io.StringIO()
            pd.DataFrame(trades).to_csv(buf, index=False)
            requests.post(f"https://api.telegram.org/bot{tok}/sendDocument", data={"chat_id": chat, "caption": "backtest trades"},
                          files={"document": ("backtest_trades.csv", buf.getvalue().encode("utf-8"))}, timeout=40)
    except Exception as e:
        print(f"backtest: telegram send failed: {e}", flush=True)
