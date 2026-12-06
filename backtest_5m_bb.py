"""Backtest 3: 5-MIN Bollinger candle + 5-min breakout entry, max 1 CALL + 1 PUT per day per index.

Same idea as backtest_5m_break.py, but EVERYTHING runs on 5-min candles (Bollinger band too):
BULLISH (BUY / call)
  1. Setup : a 5-min candle closes above the upper band (BB_PERIOD, BB_STD) and passes the rule BT3_RULE (default comm_idx_15 =
             the index rule: >=25% of the candle outside the band, RSI>=60, MACD above signal, volume>previous, candle move<2%).
             That candle = the "BB candle".
  2. Entry : within the next BT2_ENTRY_WINDOW_CANDLES 5-min candles (default 3), the first 5-min candle that CLOSES above the BB
             candle's close. Entry = OPEN of the next 5-min candle (no lookahead).
  3. Stop  : BB candle's LOW.
  4. Exit  : a 5-min candle CLOSES back inside the 5-min upper band (band of the last CLOSED candle). Exit = that close.
             BT2_EXIT_MODE = "touch" exits as soon as the low touches the band. Still open at the end of the day -> last 5-min close.
BEARISH (SELL / put) is the exact mirror (stop = BB candle HIGH).
DAILY LIMIT (BT3_ONE_CALL_ONE_PUT = True): per index per day at most ONE call and ONE put - the first trade of each direction.
(A signal that never reaches entry does not use up the slot.) One position at a time per index.
EXPIRY-ONLY (BT2_EXPIRY_ONLY, default True): only on the weekly expiry day (Nifty Tue / Sensex Thu, holiday -> previous trading day).
Stop and band in the same 5-min candle -> STOP first. P&L (Rs) = points x BACKTEST_DELTA x lot - BACKTEST_COST_PER_TRADE.

Run: SCAN_MODE=backtest3 (3-line hook in main.py, plus "backtest3" in config.ENABLED_SCAN_MODES and scan.yml options).
"""
import datetime as dt
import io
import time

import numpy as np
import pandas as pd
import requests

import config

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


# ---- helpers (copied from backtest.py so this file works on its own) ----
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



class B:   # namespace so the rest of the file reads B.fetch_1min / B._stats / B.send
    pass


B.fetch_1min, B._stats, B.send = fetch_1min, _stats, send



def _cfg(name, default):
    return getattr(config, name, default)


def find_trades(d15, d5, name, signal_fn, lot, only_days=None, tf=5, one_per_dir=True):
    """only_days = set of dates on which trades are allowed (None = every day).
    Pure function (no network): d15 = indicator frame from main._bb_eval (needs timestamp/open/high/low/close/bb_up/bb_lo),
    d5 = 5-min candles. signal_fn(i, bull) -> truthy when 15-min candle i is a valid BB candle. Returns list of trade dicts."""
    window = int(_cfg("BT2_ENTRY_WINDOW_CANDLES", 3))
    exit_mode = str(_cfg("BT2_EXIT_MODE", "close")).lower()
    exit_delay = str(_cfg("BT2_EXIT_DELAY", "none")).lower()   # "none" = exit at the close of the signal candle; "next_open" = next candle's open; "next_close" = next 5-min candle's CLOSE, "next_15m_close" = close of the NEXT 15-min candle
    last_entry = _cfg("BACKTEST_LAST_ENTRY", dt.time(15, 0))
    first_alert = _cfg("BACKTEST_FIRST_ALERT", dt.time(9, 30))
    delta = float(_cfg("BACKTEST_DELTA", 0.5))
    cost = float(_cfg("BACKTEST_COST_PER_TRADE", 60))
    bearish_on = bool(_cfg("BB_BEARISH_ENABLED", True))

    t15 = pd.to_datetime(d15["timestamp"]).reset_index(drop=True)
    t5 = pd.to_datetime(d5["timestamp"]).reset_index(drop=True)
    day5 = np.array([x.date() for x in t5])
    day_first_min = {}
    for _i in range(len(t5)):
        day_first_min.setdefault(day5[_i], t5.iloc[_i].hour * 60 + t5.iloc[_i].minute)
    o5, h5, l5, c5 = (d5[k].astype(float).to_numpy() for k in ("open", "high", "low", "close"))
    cl15 = d15["close"].astype(float).to_numpy()
    hi15, lo15 = d15["high"].astype(float).to_numpy(), d15["low"].astype(float).to_numpy()
    up15, dn15 = d15["bb_up"].astype(float).to_numpy(), d15["bb_lo"].astype(float).to_numpy()
    # timestamps as float minutes since epoch (independent of pandas' ns/us datetime unit)
    _ep = pd.Timestamp("1970-01-01", tz="UTC")
    _mins = lambda s: ((s if s.dt.tz is not None else s.dt.tz_localize("UTC")) - _ep) / pd.Timedelta(minutes=1)
    t15_ns = _mins(t15).to_numpy()
    t5_ns = _mins(t5).to_numpy()
    n15, n5 = len(d15), len(d5)
    step15 = float(tf)          # BB candle length in minutes (5 here)

    trades = []
    armed = {True: True, False: True}
    busy_until = -1          # 5-min index up to which a position is open
    taken = set()            # (day, direction) already traded -> max 1 call + 1 put per day
    for i in range(1, n15 - 1):
        for bull in (True, False):          # re-arm: a close back inside the band
            band = up15[i] if bull else dn15[i]
            if not np.isnan(band) and ((bull and cl15[i] <= band) or ((not bull) and cl15[i] >= band)):
                armed[bull] = True
        close_ts = t15.iloc[i] + pd.Timedelta(minutes=tf)
        if close_ts.time() < first_alert:
            continue
        if only_days is not None and t15.iloc[i].date() not in only_days:
            continue
        for bull in (True, False):
            if not bull and not bearish_on:
                continue
            if not armed[bull]:
                continue
            if one_per_dir and (t15.iloc[i].date(), bull) in taken:
                continue
            try:
                ok = signal_fn(i, bull)
            except Exception:
                ok = None
            if not ok:
                continue
            armed[bull] = False
            # first 5-min candle that starts at/after the BB candle's close
            j0 = int(np.searchsorted(t5_ns, t15_ns[i] + step15, side="left"))
            if j0 >= n5 or j0 <= busy_until:
                continue
            bb_day = t15.iloc[i].date()
            bb_close = cl15[i]
            stop = lo15[i] if bull else hi15[i]
            entry_j = None
            for j in range(j0, min(j0 + window, n5 - 1)):
                if day5[j] != bb_day:
                    break
                broke = c5[j] > bb_close if bull else c5[j] < bb_close
                if broke:
                    entry_j = j + 1
                    break
            if entry_j is None or entry_j >= n5 or day5[entry_j] != bb_day or entry_j <= busy_until:
                continue
            if t5.iloc[entry_j].time() > last_entry:
                continue
            entry = o5[entry_j]
            sgn = 1.0 if bull else -1.0
            risk = (entry - stop) * sgn
            if risk <= 0:
                continue
            last_j = entry_j
            while last_j + 1 < n5 and day5[last_j + 1] == bb_day:
                last_j += 1
            ex, ex_j, why = None, last_j, "EOD"
            for k in range(entry_j, last_j + 1):
                # band of the last CLOSED 15-min candle at this 5-min candle's start
                ci = int(np.searchsorted(t15_ns, t5_ns[k], side="right")) - 2
                band = (up15[ci] if bull else dn15[ci]) if 0 <= ci < n15 else np.nan
                o, h, l, c = o5[k], h5[k], l5[k], c5[k]
                if (bull and o <= stop) or ((not bull) and o >= stop):
                    ex, ex_j, why = o, k, "SL(gap)"
                    break
                if (bull and l <= stop) or ((not bull) and h >= stop):
                    ex, ex_j, why = stop, k, "SL"
                    break
                if not np.isnan(band):
                    if exit_mode == "close":
                        if (bull and c <= band) or ((not bull) and c >= band):
                            if exit_delay == "next_open" and k + 1 <= last_j:
                                ex, ex_j, why = o5[k + 1], k + 1, "BAND"     # signal known only after the close -> fill at the next open
                            elif exit_delay == "next_close" and k + 1 <= last_j:
                                n_ = k + 1                                   # hold ONE more candle; the stop still protects inside it
                                if (bull and o5[n_] <= stop) or ((not bull) and o5[n_] >= stop):
                                    ex, ex_j, why = o5[n_], n_, "SL(gap)"
                                elif (bull and l5[n_] <= stop) or ((not bull) and h5[n_] >= stop):
                                    ex, ex_j, why = stop, n_, "SL"
                                else:
                                    ex, ex_j, why = c5[n_], n_, "BAND"       # exit at the CLOSE of the next candle
                            elif exit_delay == "next_15m_close" and k + 1 <= last_j:
                                # signal candle k closes at T. The NEXT 15-min candle = the first 15-min candle that STARTS at/after T
                                # (15-min grid counted from the day's first candle). Exit at ITS close = close of the 5-min candle that
                                # starts 10 min after that 15-min candle's start. Stop stays active the whole time.
                                first_m = day_first_min[day5[k]]
                                t_end = t5[k].hour * 60 + t5[k].minute + 5 - first_m
                                b_start = -(-t_end // 15) * 15
                                tgt_m = first_m + b_start + 10
                                m_idx = None
                                for q in range(k + 1, last_j + 1):
                                    if t5[q].hour * 60 + t5[q].minute >= tgt_m:
                                        m_idx = q
                                        break
                                if m_idx is None:
                                    m_idx = last_j                          # day ends first -> the last candle of the day
                                for q in range(k + 1, m_idx + 1):
                                    if (bull and o5[q] <= stop) or ((not bull) and o5[q] >= stop):
                                        ex, ex_j, why = o5[q], q, "SL(gap)"
                                        break
                                    if (bull and l5[q] <= stop) or ((not bull) and h5[q] >= stop):
                                        ex, ex_j, why = stop, q, "SL"
                                        break
                                if ex is None:
                                    ex, ex_j, why = c5[m_idx], m_idx, "BAND"
                            else:
                                ex, ex_j, why = c, k, "BAND"
                            break
                    else:
                        if (bull and o <= band) or ((not bull) and o >= band):
                            ex, ex_j, why = o, k, "BAND(gap)"
                            break
                        if (bull and l <= band) or ((not bull) and h >= band):
                            ex, ex_j, why = band, k, "BAND"
                            break
            if ex is None:
                ex = c5[last_j]
            pts = (ex - entry) * sgn
            busy_until = ex_j
            taken.add((bb_day, bull))
            trades.append({
                "index": name, "dir": "BUY(CE)" if bull else "SELL(PE)",
                "bb_candle": str(t15.iloc[i])[:16], "entry_time": str(t5.iloc[entry_j])[:16],
                "entry": round(float(entry), 2), "stop": round(float(stop), 2), "risk_pts": round(float(risk), 1),
                "exit": round(float(ex), 2), "exit_time": str(t5.iloc[ex_j])[:16], "why": why,
                "pts": round(float(pts), 1), "rs": round(float(pts * delta * lot - cost), 1),
            })
    return trades


def expiry_days(trading_days, weekday):
    """Weekly expiry dates inside trading_days: the given weekday (Mon=0) of each week, or - if that day is not a trading day
    (holiday) - the previous trading day of the same week. A week with no earlier trading day is skipped."""
    tds = sorted(set(trading_days))
    have = set(tds)
    out = set()
    for mon in sorted({d - dt.timedelta(days=d.weekday()) for d in tds}):
        target = mon + dt.timedelta(days=weekday)
        if target in have:
            out.add(target)
        else:
            prev = [d for d in tds if mon <= d < target]
            if prev and target <= tds[-1]:
                out.add(prev[-1])
    return out


def analyse(M, name, df1, lot):
    t = pd.to_datetime(df1["timestamp"])
    df1 = df1[(t.dt.time >= dt.time(9, 15)) & (t.dt.time < dt.time(15, 30))]
    d5 = M.resample_75min(df1, "5min", dt.time(9, 15))
    if d5 is None or len(d5) == 0:
        return []
    d5 = d5.reset_index(drop=True)
    dbb = M._bb_eval(d5)                      # Bollinger / RSI / MACD on the 5-min candles themselves
    if dbb is None:
        return []
    rule = (config.BB_RULES or {}).get(_cfg("BT3_RULE", "comm_idx_15"), {})
    only = None
    if _cfg("BT2_EXPIRY_ONLY", True):
        wd = _cfg("BT2_EXPIRY_WEEKDAY", {"NIFTY 50": 1, "SENSEX": 3}).get(name)
        if wd is None:
            return []
        only = expiry_days(pd.to_datetime(df1["timestamp"]).dt.date.unique(), wd)
        analyse.last_expiry_days = getattr(analyse, "last_expiry_days", {})
        analyse.last_expiry_days[name] = len(only)
    return find_trades(dbb, d5, name, lambda i, bull: M._bb_signal(dbb, i, bull, rule, name), lot, only,
                       tf=5, one_per_dir=bool(_cfg("BT3_ONE_CALL_ONE_PUT", True)))


def run(M):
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
        df1 = B.fetch_1min(M, key, months)
        if df1.empty:
            notes.append(f"{nm}: history paoa jay ni")
            continue
        days = pd.to_datetime(df1["timestamp"]).dt.date.nunique()
        tr = analyse(M, nm, df1, int(lots.get(nm, 1)))
        all_trades += tr
        ex = getattr(analyse, "last_expiry_days", {}).get(nm)
        notes.append(f"{nm}: {days} trading day data" + (f", {ex} expiry day" if ex is not None else "") + f", {len(tr)} trade ({time.time() - t0:.0f}s)")
        print(notes[-1], flush=True)
    text = build_report(all_trades, notes, months)
    print(text, flush=True)
    B.send(all_trades, text)


def build_report(trades, notes, months):
    delta = float(_cfg("BACKTEST_DELTA", 0.5))
    lines = [f"BACKTEST 3: 5-MIN BB candle, {'max 1 call + 1 put/day, ' if _cfg('BT3_ONE_CALL_ONE_PUT', True) else ''}{'EXPIRY DAYS ONLY (Nifty Tue / Sensex Thu, holiday = previous day)' if _cfg('BT2_EXPIRY_ONLY', True) else 'ALL DAYS'} (last ~{months} month) rule {_cfg('BT3_RULE', 'comm_idx_15')} -> next 5m close beyond BB close -> SL BB low/high -> exit at band "
             f"[{_cfg('BT2_EXIT_MODE', 'close')}, entry window {_cfg('BT2_ENTRY_WINDOW_CANDLES', 3)} x 5m]",
             f"Rs proxy: points x delta {delta:g} x lot - Rs {_cfg('BACKTEST_COST_PER_TRADE', 60):g}/trade. SL-vs-band same candle = SL first.", ""]
    lines += notes
    if not trades:
        return "\n".join(lines + ["", "Kono trade paoa jay ni."])
    df = pd.DataFrame(trades).sort_values("entry_time")
    for scope in ["ALL"] + sorted(df["index"].unique()):
        sub = df if scope == "ALL" else df[df["index"] == scope]
        s = B._stats(sub["rs"].tolist())
        pf = "inf" if s["pf"] == float("inf") else f"{s['pf']:.2f}"
        lines += ["", f"== {scope}: {len(sub)} trade ({(sub['dir'] == 'BUY(CE)').sum()} buy / {(sub['dir'] != 'BUY(CE)').sum()} sell) ==",
                  f"win {s['win']:.0f}%  total Rs{s['total']:.0f}  avg Rs{s['avg']:.0f}  PF {pf}  maxDD Rs{s['dd']:.0f}  best Rs{s['best']:.0f}  worst Rs{s['worst']:.0f}",
                  f"avg pts {sub['pts'].mean():+.1f}  avg risk(SL dist) {sub['risk_pts'].mean():.1f} pts  avg win {sub.loc[sub['pts'] > 0, 'pts'].mean() if (sub['pts'] > 0).any() else 0:+.1f} / avg loss {sub.loc[sub['pts'] <= 0, 'pts'].mean() if (sub['pts'] <= 0).any() else 0:+.1f} pts"]
        for why, g in sub.groupby("why"):
            lines.append(f"  exit {why:10s}: {len(g):3d} trade, avg {g['pts'].mean():+6.1f} pts, win {(g['pts'] > 0).mean() * 100:3.0f}%")
        for dr, g in sub.groupby("dir"):
            lines.append(f"  {dr:9s}: {len(g):3d} trade, win {(g['pts'] > 0).mean() * 100:3.0f}%, total Rs{g['rs'].sum():.0f}")
        m = sub.assign(month=sub["entry_time"].str[:7]).groupby("month")["rs"].agg(["count", "sum"])
        lines.append("  month: " + "  ".join(f"{k} {int(r['count'])}t Rs{r['sum']:.0f}" for k, r in m.iterrows()))
    lines += ["", "NOTE: option premium, theta, spread, slippage model kora hoyni. 6 mash = onek kom sample, regime-er upor nirbhor kore."]
    return "\n".join(lines)
