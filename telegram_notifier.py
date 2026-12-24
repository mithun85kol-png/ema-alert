import requests
import config


def _chart_app_label(url):
    """
    Which app a chart_link actually points at, for the "Open Chart
    (X)" label text (added, per request — "Chart tradingview theke
    soriye onno app e kora jabe" -> user picked Groww). main.py's
    build_chart_link now returns a Groww link for most stocks, but
    falls back to a TradingView link for indices/MCX commodities and
    for any stock whose company name it couldn't resolve — so the
    label has to match whichever link actually ended up in the
    message, not stay hardcoded to one app.
    """
    if url and "groww.in/search" in url:
        return "Groww search"
    return "Groww" if url and "groww.in" in url else "TradingView"


def _p(x):
    """Price/number without trailing zeros: 2465.0 -> '2465', 12.5 -> '12.5'."""
    return f"{x:.2f}".rstrip("0").rstrip(".")


def _vs_avg(value, avg):
    """(+12.3% vs avg) style string + arrow, or None if not computable."""
    if value is None or not avg:
        return None
    pct = (value - avg) / avg * 100.0
    return f"{pct:+.1f}% {'⬆️' if pct >= 0 else '⬇️'}"


def _position_line(label, info, direction, close, kind="day"):
    """
    One 'position' line. info comes from strategy.compute_position_info
    (None -> no line). Leading icon: ✅ = the position agrees with the
    alert direction (above the range for BULLISH, below it for BEARISH),
    ⚠️ = against it, ➖ = inside the range / nothing to compare yet.
    """
    if not info:
        return ""
    state = info.get("state")
    bullish = direction == "BULLISH"
    rng = ""
    if info.get("high") is not None and info.get("low") is not None:
        rng = f"{_p(info['low'])}–{_p(info['high'])}"
    ref = {"day": "range", "month": "20D range"}[kind]

    if state == "FORMING":
        icon, text = "➖", "1st candle still forming (closes 10:30)"
    elif state == "SELF":
        icon, text = "➖", f"alert is inside the 1st {info.get('window_min', 15)}-min range ({rng})"
    elif state == "ABOVE":
        icon = "✅" if bullish else "⚠️"
        nm = "20D high" if kind == "month" else "high"
        text = f"Above {nm} {_p(info['high'])} (+{info['dist_pct']}%)"
        if kind == "month":
            text += " — breakout"
    elif state == "BELOW":
        icon = "⚠️" if bullish else "✅"
        nm = "20D low" if kind == "month" else "low"
        text = f"Below {nm} {_p(info['low'])} (-{info['dist_pct']}%)"
        if kind == "month":
            text += " — breakdown"
    else:  # INSIDE
        icon = "➖"
        text = f"Inside {ref} ({info['pct']:.0f}% from low) {rng}"
        if kind == "month" and info.get("high"):
            gap = (info["high"] - close) / info["high"] * 100.0
            text += f" · {gap:.1f}% below 20D high"

    tail = ""
    ca = info.get("cross_ago")
    if kind == "day" and ca is not None and state in ("ABOVE", "BELOW"):
        tail += " · 🔀 crossed " + ("just now" if ca == 0 else f"{ca} candle{'s' if ca != 1 else ''} ago")
    if kind == "day" and info.get("bias") == "BULLISH":
        tail += " · Open=Low 🟢"
    elif kind == "day" and info.get("bias") == "BEARISH":
        tail += " · Open=High 🔴"
    ema = info.get("ema")
    if ema and ema.get("bias"):
        e_icon = "📈" if ema["bias"] == "BULLISH" else "📉"
        tail += f" · EMA{ema.get('fast', 9)}/{ema.get('slow', 20)} {ema['bias'].title()} {e_icon}"
    return f"{icon} <b>{label}:</b> {text}{tail}\n"


def _ema75_line(info, direction):
    """'75-min EMA50: price above/below it' — informational. ✅ when it agrees
    with the alert direction (above for BULLISH, below for BEARISH), ⚠️ when not."""
    if not info:
        return ""
    above = info.get("state") == "ABOVE"
    agrees = above if direction == "BULLISH" else (not above)
    icon = "✅" if agrees else "⚠️"
    word = "Above" if above else "Below"
    sign = "+" if above else "-"
    return (f"{icon} <b>75-min EMA{info.get('period', 50)}:</b> Price {word} "
            f"{_p(info['ema'])} ({sign}{info['dist_pct']}%)\n")


BUILD_TAG = "short-v200  (2026-12-19)"


def _ema920_line(info15, info75):
    """'EMA 9/20' cross info (informational): bias on 15-min and 75-min, and
    how long ago it last crossed (None = no cross in the lookback window)."""
    def one(tag, info):
        if not info:
            return None
        icon = "📈" if info.get("bias") == "BULLISH" else "📉"
        n = info.get("candles_since_cross")
        if n is None:
            cross = "no recent cross"
        elif n == 0:
            cross = "crossed just now"
        else:
            ct = str(info.get("cross_time") or "")
            hhmm = f" ({ct.split(' ')[1][:5]})" if " " in ct else ""
            cross = f"crossed {n} candle{'s' if n != 1 else ''} ago{hhmm}"
        return f"{tag} {info['bias'].title()} {icon} · {cross}"
    parts = [p for p in (one("15-min", info15), one("75-min", info75)) if p]
    if not parts:
        return ""
    fast = (info15 or info75).get("ema_fast_period", 9)
    slow = (info15 or info75).get("ema_slow_period", 20)
    return f"EMA {fast}/{slow}: " + "  |  ".join(parts) + "\n"


_SECTOR_FALLBACK = {
    "DEVYANI": "Consumer Services", "IREDA": "Financial Services", "360ONE": "Financial Services",
    "CHENNPETRO": "Oil & Gas", "KEC": "Capital Goods", "CONCORDBIO": "Pharma", "INDUSTOWER": "Telecom",
    "FORCEMOT": "Auto", "TRIDENT": "Textiles", "UJJIVANSFB": "Bank", "ADANIENSOL": "Power",
    "ADANIENT": "Metals & Mining", "ADANIPORTS": "Services", "ADANIGREEN": "Power", "ADANIPOWER": "Power",
    "RELIANCE": "Oil & Gas", "ONGC": "Oil & Gas", "BPCL": "Oil & Gas", "IOC": "Oil & Gas", "GAIL": "Oil & Gas",
    "NTPC": "Power", "POWERGRID": "Power", "TATAPOWER": "Power", "NHPC": "Power", "JSWENERGY": "Power",
    "BHARTIARTL": "Telecom", "IDEA": "Telecom", "LT": "Capital Goods", "SIEMENS": "Capital Goods",
    "ABB": "Capital Goods", "BHEL": "Capital Goods", "HAL": "Defence", "BEL": "Defence", "BDL": "Defence",
    "BAJFINANCE": "Financial Services", "BAJAJFINSV": "Financial Services", "SBICARD": "Financial Services",
    "CHOLAFIN": "Financial Services", "MUTHOOTFIN": "Financial Services", "PFC": "Financial Services",
    "RECLTD": "Financial Services", "HDFCLIFE": "Insurance", "SBILIFE": "Insurance", "ICICIGI": "Insurance",
    "ZOMATO": "Consumer Services", "ETERNAL": "Consumer Services", "TITAN": "Consumer Durables",
    "DLF": "Realty", "GODREJPROP": "Realty", "ULTRACEMCO": "Cement", "AMBUJACEM": "Cement",
    "SHREECEM": "Cement", "GRASIM": "Cement", "TATASTEEL": "Metals", "JSWSTEEL": "Metals",
    "HINDALCO": "Metals", "VEDL": "Metals", "COALINDIA": "Mining", "SAIL": "Metals", "NMDC": "Mining",
    "ASIANPAINT": "Consumer Durables", "PIDILITIND": "Chemicals", "UPL": "Chemicals", "SRF": "Chemicals",
    "APOLLOHOSP": "Healthcare", "MAXHEALTH": "Healthcare", "INDIGO": "Aviation", "IRCTC": "Services",
    "YESBANK": "Bank", "PETRONET": "Oil & Gas", "PAGEIND": "Textiles", "HYUNDAI": "Auto", "APLAPOLLO": "Metals",
    "GODFRYPHLP": "FMCG", "RADICO": "FMCG", "DMART": "Retail", "OIL": "Oil & Gas", "ATHERENERG": "Auto",
    "BANKINDIA": "PSU Bank", "ICICILIFE": "Insurance", "CAMS": "Financial Services", "GMRAIRPORT": "Services",
    "INDHOTEL": "Consumer Services", "ZYDUSLIFE": "Pharma", "TORNTPHARM": "Pharma", "NMDC": "Metals",
    "PAYTM": "Financial Services", "HDFCAMC": "Financial Services", "ANGELONE": "Financial Services",
    "BSE": "Financial Services", "MCX": "Financial Services", "LICI": "Insurance", "POLICYBZR": "Financial Services",
    "JIOFIN": "Financial Services", "LICHSGFIN": "Financial Services", "MANAPPURAM": "Financial Services",
    "PIIND": "Chemicals", "TATACHEM": "Chemicals", "DEEPAKNTR": "Chemicals", "NAVINFLUOR": "Chemicals",
    "OBEROIRLTY": "Realty", "PRESTIGE": "Realty", "LODHA": "Realty", "PHOENIXLTD": "Realty",
    "HAVELLS": "Consumer Durables", "VOLTAS": "Consumer Durables", "POLYCAB": "Capital Goods", "KEI": "Capital Goods",
    "CUMMINSIND": "Capital Goods", "SUPREMEIND": "Capital Goods", "ASTRAL": "Capital Goods", "CGPOWER": "Capital Goods",
    "INOXWIND": "Power", "SUZLON": "Power", "TORNTPOWER": "Power", "WAAREEENER": "Power", "PREMIERENE": "Power",
    "IRFC": "Financial Services", "RVNL": "Railways", "IRCON": "Railways", "CONCOR": "Services", "INDIANB": "PSU Bank",
    "BANKBARODA": "PSU Bank", "IDBI": "Bank", "RBLBANK": "Bank", "CUB": "Bank", "FEDERALBNK": "Bank",
    "LAURUSLABS": "Pharma", "GLENMARK": "Pharma", "MANKIND": "Pharma", "FORTIS": "Healthcare", "LTF": "Financial Services",
    "COCHINSHIP": "Defence", "MAZDOCK": "Defence", "SOLARINDS": "Defence", "BHARATFORG": "Auto", "BOSCHLTD": "Auto",
    "EXIDEIND": "Auto", "AMBER": "Consumer Durables", "KAYNES": "Capital Goods", "TIINDIA": "Auto", "UNOMINDA": "Auto",
    "NAUKRI": "IT", "OFSS": "IT", "KPITTECH": "IT", "TATAELXSI": "IT", "TATATECH": "IT", "SONACOMS": "Auto",
    "PGEL": "Consumer Durables", "NBCC": "Infra", "NCC": "Infra", "GODREJPROP": "Realty",
    "COFORGE": "IT", "HCLTECH": "IT", "TECHM": "IT", "TATACONSUM": "FMCG", "NESTLEIND": "FMCG", "ICICIBANK": "Bank",
    "IOC": "Oil & Gas", "ONGC": "Oil & Gas", "NYKAA": "Consumer Services", "DIXON": "Consumer Durables",
}
_INDUSTRY_MAP = None


def _orb_tag(s):
    """' · 🔀 30m range ⬆️' when the alert candle crossed the 1st 30-min range in its direction (visible line)."""
    try:
        f = (s.get("positions") or {}).get("first30")
        if f and f.get("cross_ago") == 0:
            return " · 🔀 30m range " + ("⬆️" if s["direction"] == "BULLISH" else "⬇️")
    except Exception:
        pass
    return ""


def _count_txt(s):
    """' · 🔁 Day 2' = days in a row this stock alerted; ' · ⬆️ 5→7' = score went up since today's earlier alert."""
    out = ""
    try:
        n = s.get("alert_count")
        if n:
            out += f" · 🔁 Day {int(n)}"
        up = s.get("score_up_from")
        now = (s.get("strength") or {}).get("passed")
        if up is not None and now is not None:
            out += f" · ⬆️ score {up}→{now}"
    except Exception:
        pass
    return out


def _sector_label(symbol):
    """Short sector/industry name for a symbol ('' if unknown). Never raises."""
    global _INDUSTRY_MAP
    try:
        sym = str(symbol).upper()
        if _INDUSTRY_MAP is None:
            try:
                import instruments
                _INDUSTRY_MAP = instruments.get_industry_map() or {}
            except Exception:
                _INDUSTRY_MAP = {}
        v = _INDUSTRY_MAP.get(sym) or config.STOCK_SECTOR_MAP.get(sym) or _SECTOR_FALLBACK.get(sym)
        if v and v.upper().startswith("NIFTY "):
            v = v[6:].title()
            v = {"It": "IT", "Fmcg": "FMCG", "Oil And Gas": "Oil & Gas", "Fin Service": "Financial Services",
                 "Psu Bank": "PSU Bank", "Consumer Durables": "Consumer Durables"}.get(v, v)
        return v or ""
    except Exception:
        return ""



def _bb_line(signal):
    """Bollinger info on the 15-min MACD alert (2026-11-24). RSI and R1/S1 are information only."""
    b = signal.get("bb_info")
    if not b:
        return ""
    bull = signal.get("direction") == "BULLISH"
    ok = lambda v: "\u2705" if v else "\u274C"
    if b.get("info_only"):   # Bollinger = small INFORMATION line at the bottom of the MACD alert (2026-12-09)
        _sd = f"BB({b.get('std', 1.2):g})"
        _o = f"{'upper' if bull else 'lower'} band er bahire close \u2705" + (f" ({b['outside_pct']:.0f}% bahire)" if b.get("outside") and b.get("outside_pct") is not None else "")
        _r = ("\U0001F504 reversal " + ("BUY (niche theke green, band e dhukeche)" if bull else "SELL (upor theke red, band e dhukeche)") + " \u2705") if b.get("reversal") else ""
        bits = ([_o] if b.get("outside") else []) + ([_r] if _r else [])
        if not bits:
            return f"\u2796 {_sd}: band er bahire close / reversal nei (info)"
        return f"\U0001F4CA {_sd}: " + " \u00b7 ".join(bits) + " (info)"
    parts = [f"BB({b.get('std', 1.2):g}) candle {b['outside_pct']:.0f}% {'upper' if bull else 'lower'} band er bahire \u2705"]
    if b.get("gate_only"):      # Bollinger is a MUST on the MACD alert; the candle STYLE (colour, body, wick, RSI, volume) is information
        _st = b.get("style") or {}
        _x = []
        if _st:
            _x.append(f"{_st['color']} candle")
            _x.append(f"body {_st['body_pct']:.0f}%")
            _w = _st["up_wick_pct"] if bull else _st["lo_wick_pct"]
            _x.append(f"{'upper' if bull else 'lower'} wick {_w:.0f}%")
        if b.get("rsi") is not None:
            _x.append(f"RSI {b['rsi']:.0f}")
        if b.get("vol_ratio") is not None:
            _x.append(f"Vol {b['vol_ratio']:.1f}x")
        if _st and _st.get("reversal_next") is not None:
            _x.append("reversal " + ("hoyeche" if _st["reversal_next"] else "nei"))
        return (b["cross_note"] + "\n" if b.get("cross_note") else "") + " \u00b7 ".join(parts) + " (must)" + ("\n\U0001F56F BB candle style: " + " \u00b7 ".join(_x) + " (info)" if _x else "")
    if b.get("rule_mode"):
        if b.get("wick_pct") is not None:
            parts.append(f"wick {b['wick_pct']:.0f}% \u2705")
        _ca = b.get("macd_cross_ago")
        if _ca is not None:
            parts.append("MACD cross " + ("ei candle e" if _ca == 0 else f"{_ca} candle age") + " \u2705")
    else:
        parts.append(f"ager candle {'green' if bull else 'red'} \u2705")
    if b.get("vol_ratio") is not None:
        parts.append(f"Vol {b['vol_ratio']:.1f}x \u2705")
    if b.get("rsi") is not None:
        parts.append(f"RSI {b['rsi']:.1f}")
    if bull and b.get("r1"):
        parts.append(f"R1 {b['r1']:.2f} {ok(b.get('r1s1_ok'))}")
    elif (not bull) and b.get("s1"):
        parts.append(f"S1 {b['s1']:.2f} {ok(b.get('r1s1_ok'))}")
    if str(b.get("candle_time")) != str(signal.get("candle_time")):
        parts.append(f"({str(b['candle_time'])[11:16]} candle)")
    return "\U0001F4CA " + " \u00b7 ".join(parts)


def _build_compact_alert_text(signal, parts=False):
    """
    SHORT MACD+RSI alert (rewritten 2026-10-21 — "message ta short koro, baki
    tap khole"). What is visible without tapping is only:
        header · F&O · links · time | close | day change · MACD / RSI · strength
    Everything else sits in ONE tap-to-open block: the strength checks (✅/❌),
    each shown once with its number (volume, delivery, VWAP, candle volume, EMA50 gap).
    Any line whose data isn't available is left out, never shown empty.
    """
    direction = signal["direction"]
    arrow = "🟢⬆️" if direction == "BULLISH" else "🔴⬇️"
    timeframe_label = signal.get("timeframe", "15-min")
    close = float(signal["close"])

    candle_time = str(signal["candle_time"])
    date_part, time_part = candle_time.split(" ")[0], candle_time.split(" ")[1][:5]

    is_fno = signal.get("is_fno")
    fno_line = "F&O: Yes ✅\n" if is_fno is True else ("F&O: No (Cash only) 💵\n" if is_fno is False else "")

    links = []
    chart_link = signal.get("chart_link")
    if chart_link:
        links.append(f'📈 <a href="{chart_link}">Chart ({_chart_app_label(chart_link)})</a>')
    screener_link = signal.get("screener_link")
    if screener_link:
        links.append(f'📊 <a href="{screener_link}">Screener.in</a>')
    link_line = ("  ·  ".join(links) + "\n") if links else ""

    dc = signal.get("day_change_pct")
    dc_part = f" | Day: {dc:+.2f}% {'🟢' if dc >= 0 else '🔴'}" if dc is not None else ""

    st = signal.get("strength")
    ok_of = {}
    if st and st.get("checks"):
        for name, ok, w in st["checks"]:
            ok_of[name] = ok

    def mark(prefix):
        for n, ok in ok_of.items():
            if n.startswith(prefix):
                return "✅ " if ok else "❌ "
        return "➖ "

    # MACD / RSI = information, bottom line, with ✅/❌ from the strength checks
    ml, ms, rsi = signal.get("macd_line"), signal.get("macd_signal"), signal.get("rsi")
    macd_rsi_line = ""
    if ml is not None and ms is not None:
        macd_rsi_line += f"{mark('MACD')}MACD {ml} / {ms}"
    if rsi is not None:
        macd_rsi_line += ("  ·  " if macd_rsi_line else "") + f"{mark('RSI')}RSI {rsi}"
    macd_rsi_line = (macd_rsi_line + "\n") if macd_rsi_line else ""

    strength_line = ""
    if st and st.get("total"):
        icon = {"STRONG": "🔥", "MEDIUM": "🟡", "WEAK": "⚠️"}.get(st["label"], "")
        strength_line = f"💪 <b>{st['passed']}/{st['total']} {st['label']}</b> {icon}\n"

    pos = signal.get("positions") or {}
    pdv, avg_v = signal.get("prev_day_volume"), signal.get("volume_avg_1m")
    dp, avg_d = signal.get("delivery_pct"), signal.get("delivery_avg_1m")
    rows = []
    _bbl = _bb_line(signal)
    if _bbl and not (signal.get("bb_info") or {}).get("info_only"):
        rows.append(_bbl)      # BB as a real condition: top of the tap block; BB as information: small line at the bottom
    _ot = signal.get("option_text")
    if _ot:
        rows.append(_ot)

    # 0) DAILY / MONTHLY RSI (one short row)
    _bull = direction == "BULLISH"
    import config as _cfg
    def _rsi_ok(v, monthly=False):
        if monthly:   # same 60/40 as the Monthly-RSI must (config.MONTHLY_RSI_BULL_MIN / BEAR_MAX)
            return (v >= float(getattr(_cfg, "MONTHLY_RSI_BULL_MIN", 55))) if _bull else (v <= float(getattr(_cfg, "MONTHLY_RSI_BEAR_MAX", 45)))
        return (v >= float(getattr(_cfg, "ALERT_STRONG_RSI_BULLISH", 60))) if _bull else (v <= float(getattr(_cfg, "ALERT_STRONG_RSI_BEARISH", 40)))
    _rp = []
    _m = signal.get("monthly_rsi") or {}
    if _m.get("rsi") is not None:
        _rp.append(f"Monthly {'✅' if _rsi_ok(_m['rsi'], True) else '❌'} {_m['rsi']}")
    _d = signal.get("daily_support") or {}
    if _d.get("rsi") is not None:
        _rp.append(f"Daily {'✅' if _rsi_ok(_d['rsi']) else '❌'} {_d['rsi']}")
    if _rp:
        rows.append("📊 <b>RSI:</b> " + " · ".join(_rp))

    # 0b) 52-WEEK HIGH / LOW
    _w = signal.get("week52")
    if _w:
        _tag = ""
        if _w.get("pct_from_high") is not None and _w["pct_from_high"] >= -0.01:
            _tag = " 🚀 <b>NEW 52W HIGH</b>"
        elif _w.get("pct_from_low") is not None and _w["pct_from_low"] <= 0.01:
            _tag = " ⚠️ <b>NEW 52W LOW</b>"
        elif _w.get("pct_from_high") is not None and _w["pct_from_high"] >= -5:
            _tag = " 🔥 near high"
        elif _w.get("pct_from_low") is not None and _w["pct_from_low"] <= 5:
            _tag = " ⚠️ near low"
        rows.append(f"📆 <b>52W:</b> High {_p(_w['high'])} ({_w['pct_from_high']:+.1f}%) · Low {_p(_w['low'])} ({_w['pct_from_low']:+.1f}%){_tag}")

    # 1) DAILY (MACD + RSI + VOLUME)
    ds = signal.get("daily_support")
    if ds:
        bull = direction == "BULLISH"
        parts = []
        n = ds.get("macd_days_ago")
        when = "" if n is None else (" today" if n == 0 else f" {n}d ago")
        parts.append(("✅" if ds["macd_ok"] else "❌") + f" MACD {'up' if bull else 'down'}{when if ds['macd_ok'] else ''}")
        parts.append(("✅" if ds["rsi_ok"] else "❌") + f" RSI {ds['rsi']}")
        if ds.get("vol_pct") is not None:
            parts.append(("✅" if ds["vol_ok"] else "❌") + f" Vol {ds['vol_pct']:+.0f}%")
        rows.append("📅 <b>DAILY:</b> " + " · ".join(parts))

    # 2) Candle volume
    vc = signal.get("vol_change_pct")
    if vc is not None:
        rows.append(f"{mark('Candle volume')}<b>Candle volume:</b> {signal.get('volume', 0):,} ({vc:+.1f}%)")

    # 3) Last-day volume (+ delivery on the same row)
    cmp_v, cmp_d = _vs_avg(pdv, avg_v), _vs_avg(dp, avg_d)
    if cmp_v or cmp_d:
        bits = []
        if cmp_v:
            bits.append(f"Vol {cmp_v}")
        if cmp_d:
            bits.append(f"Deliv {dp}% ({cmp_d})")
        both = [mark("Last-day volume"), mark("Last-day delivery")]
        icon = "❌ " if "❌ " in both else ("✅ " if "✅ " in both else "➖ ")
        rows.append(f"{icon}<b>Last day:</b> " + " · ".join(bits) + " vs " + str(signal.get("vol_avg_label") or "20D avg"))

    # 4) EMA 9/20 (15-min)
    e15 = signal.get("ema920_15")
    if e15 and e15.get("bias"):
        e_icon = "📈" if e15["bias"] == "BULLISH" else "📉"
        k = e15.get("candles_since_cross")
        cross = "no recent cross" if k is None else ("crossed just now" if k == 0 else f"crossed {k} candle{'s' if k != 1 else ''} ago")
        rows.append(f"{mark('EMA 9/20')}<b>EMA {e15.get('ema_fast_period', 9)}/{e15.get('ema_slow_period', 20)}:</b> {e15['bias'].title()} {e_icon} · {cross}")

    # 5) 75-min EMA50
    e75 = pos.get("ema75")
    if e75:
        rows.append(f"{mark('75-min EMA')}<b>75-min EMA{e75.get('period', 50)}:</b> Price {'Above' if e75['state'] == 'ABOVE' else 'Below'} "
                    f"{_p(e75['ema'])} ({'+' if e75['state'] == 'ABOVE' else '-'}{e75['dist_pct']}%)")

    # 6) VWAP
    if signal.get("vwap") is not None and signal.get("vwap_note"):
        vn = signal["vwap_note"]
        tail = vn.split("(", 1)[-1].rstrip(")") if "(" in vn else ""
        vca = signal.get("vwap_cross_ago")
        vx = "" if vca is None else (" · 🔀 crossed just now" if vca == 0 else f" · 🔀 crossed {vca} candle{'s' if vca != 1 else ''} ago")
        rows.append(f"{mark('VWAP')}<b>VWAP:</b> {signal['vwap']} {tail}{vx}".rstrip())

    # 7a) 1st 30-min range (stock cross 1st 30-min range)
    f30 = pos.get("first30")
    if f30:
        line = _position_line("1st 30-min", f30, direction, close, kind="day").strip()
        if line:
            rows.append(line)

    # 7) 1st 15-min
    f15 = pos.get("first15")
    if f15:
        line = _position_line("1st 15-min", f15, direction, close, kind="day").strip()
        if line:
            rows.append(line)

    if _bbl and (signal.get("bb_info") or {}).get("info_only"):
        rows.append(_bbl)

    # 8) MACD / RSI (last row inside the tap block)
    if macd_rsi_line:
        rows.append(macd_rsi_line.strip())

    rows.append(f"build: {BUILD_TAG}")
    tap = "<blockquote expandable>" + "\n".join(rows) + "</blockquote>" if len(rows) > 1 else ""

    if parts:
        # combined-message pieces: visible header + tap-block rows
        sc = f"  💪 <b>{st['passed']}/{st['total']}</b> {({'STRONG': '🔥', 'MEDIUM': '🟡', 'WEAK': '⚠️'}).get(st['label'], '')}" if (st and st.get("total")) else ""
        chart = f"  ·  📈 <a href=\"{chart_link}\">Chart</a>" if chart_link else ""
        shot = f"  ·  📊 <a href=\"{screener_link}\">Screener</a>" if screener_link else ""
        dcs = f" ({dc:+.2f}% {'🟢' if dc >= 0 else '🔴'})" if dc is not None else ""
        chart2 = f"📈 <a href=\"{chart_link}\">Chart</a>" if chart_link else ""
        head = (f"{arrow} <b>{signal['symbol']}</b> {direction}{sc}\n"
                f"{chart2}{shot}  ·  Close <b>{_p(close)}</b>{dcs}")
        info = [f"{date_part} {time_part}" + (f"  |  {fno_line.strip()}" if fno_line else "")]
        return {"head": head, "rows": info + rows[:-1]}   # rows[-1] is the build tag

    return (
        f"{arrow} <b>{signal['symbol']}</b> — {direction} ({timeframe_label})\n"
        f"{fno_line}"
        f"{link_line}"
        f"{date_part} {time_part} | Close: {_p(close)}{dc_part}\n"
        f"{strength_line}"
        f"{tap}"
    ).rstrip()


_PENDING_ALERTS = []


def flush_pending_alerts():
    """Send every queued 15-min alert of this run as ONE message: per symbol a visible
    header line (symbol, direction, score, chart) and everything else in a tap block.
    Split into several messages only if Telegram's size limit would be exceeded."""
    if not _PENDING_ALERTS:
        return
    sigs = list(_PENDING_ALERTS)
    _PENDING_ALERTS.clear()
    sigs.sort(key=lambda s: (s["direction"] != "BULLISH", -((s.get("strength") or {}).get("passed", 0)), s["symbol"]))
    nb = sum(1 for s in sigs if s["direction"] == "BULLISH")
    counts = f"🟢 {nb} bullish" + (f"   🔴 {len(sigs) - nb} bearish" if len(sigs) - nb else "")
    ct0 = str(sigs[0]["candle_time"]).split(" ")[1][:5]
    tf0 = sigs[0].get("timeframe", "15-min")
    chat = str(config.TELEGRAM_CHAT_ID)
    if getattr(config, "ALERT_MESSAGE_STYLE", "single") == "single":
        # SINGLE MESSAGE (2026-10-23): short list on top (one line per stock), then ONE tap block
        # with every stock's details. If it would pass Telegram's size limit it is split by stock.
        header = f"⏱ <b>{tf0.upper()} ALERTS</b> ({ct0})\n{counts}   <i>{BUILD_TAG.split(' ')[0]}</i>"
        items = []
        for s in sigs:
            try:
                st_ = s.get("strength") or {}
                fire = {"STRONG": "🔥", "MEDIUM": "🟡", "WEAK": "⚠️"}.get(st_.get("label"), "")
                score = f" {st_['passed']}/{st_['total']} {fire}" if st_.get("total") else ""
                dcp = s.get("day_change_pct")
                dc_txt = f" ({dcp:+.2f}%)" if dcp is not None else ""
                # ONE plain line per stock in the main message (outside the tap block):
                _sec = _sector_label(s["symbol"])
                _sec = f" <i>({_sec})</i>" if _sec else ""
                links = []
                if s.get("chart_link"):
                    links.append(f'📈 <a href="{s["chart_link"]}">Chart</a>')
                if s.get("screener_link"):
                    links.append(f'📊 <a href="{s["screener_link"]}">Screener</a>')
                p = _build_compact_alert_text(s, parts=True)
                body = "\n".join(p["rows"])
                line = (f"{'🟢' if s['direction'] == 'BULLISH' else '🔴'} <b>{s['symbol']}</b>{_sec}"
                        + ("  " + "  ·  ".join(links) if links else "")
                        + f"\n{score.strip()} · {_p(float(s['close']))}{dc_txt}{_count_txt(s)}{_orb_tag(s)}"
                        + (" · 📊BB✅" if s.get("bb_info") else ""))
                # first 3 lines of the block (the only ones Telegram shows collapsed) are a short
                # label + two invisible lines, so nothing readable shows before the tap
                items.append(f"{line}\n<blockquote expandable>{body}</blockquote>")
            except Exception as e:
                print(f"Single-message build failed for {s.get('symbol')}: {e}", flush=True)
        groups, cur, size = [], [], 0
        for it in items:
            if cur and size + len(it) + 400 > 3800:
                groups.append(cur); cur, size = [], 0
            cur.append(it); size += len(it) + 2
        if cur:
            groups.append(cur)
        api = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
        for g in groups:
            text = header + "\n" + "\n".join(g)
            try:
                requests.post(api, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML",
                                         "disable_web_page_preview": True}, timeout=15).raise_for_status()
            except Exception as e:
                print("Telegram send failed (single):", e)
        return
    if getattr(config, "ALERT_MESSAGE_STYLE", "single") == "list" and chat.startswith("-100"):
        # LIST MODE (2026-10-23): ONE short list (symbol + score). Each symbol is a link that
        # jumps to that stock's own detail message (sent silently just before the list).
        api = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
        lines = []
        for s in sigs:
            icon_d = "🟢⬆️" if s["direction"] == "BULLISH" else "🔴⬇️"
            st_ = s.get("strength") or {}
            fire = {"STRONG": "🔥", "MEDIUM": "🟡", "WEAK": "⚠️"}.get(st_.get("label"), "")
            score = f" {st_['passed']}/{st_['total']} {fire}" if st_.get("total") else ""
            link = s.get("chart_link")
            try:
                p = _build_compact_alert_text(s, parts=True)
                body = p["head"] + "\n" + "\n".join(p["rows"]) + f"\nbuild: {BUILD_TAG}"
                r = requests.post(api, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": body, "parse_mode": "HTML",
                                             "disable_web_page_preview": True, "disable_notification": True}, timeout=15)
                r.raise_for_status()
                mid = r.json()["result"]["message_id"]
                link = f"https://t.me/c/{chat[4:]}/{mid}"
            except Exception as e:
                print(f"Detail message failed for {s.get('symbol')}: {e}", flush=True)
            name = f'<a href="{link}">{s["symbol"]}</a>' if link else f'{s["symbol"]}'
            dcp = s.get("day_change_pct")
            dc_txt = f" ({dcp:+.2f}%{'🟢' if dcp >= 0 else '🔴'})" if dcp is not None else ""
            chart_txt = f' · <a href="{s["chart_link"]}">📈</a>' if s.get("chart_link") else ""
            lines.append(f"{icon_d} <b>{name}</b>{score} · {_p(float(s['close']))}{dc_txt}{chart_txt}")
        text = (f"⏱ <b>{tf0.upper()} ALERTS</b> ({ct0})\n{counts}   <i>{BUILD_TAG.split(' ')[0]}</i>\n\n"
                + "\n".join(lines) + "\n\n<i>Stock-er naam e click korle detail</i>")
        try:
            requests.post(api, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML",
                                     "disable_web_page_preview": True}, timeout=15).raise_for_status()
        except Exception as e:
            print("Telegram send failed (list):", e)
        return

    blocks = []
    for s in sigs:
        try:
            p = _build_compact_alert_text(s, parts=True)
            blocks.append(p["head"] + "\n<blockquote expandable>" + "\n".join(p["rows"]) + "</blockquote>")
        except Exception as e:
            print(f"Combined alert build failed for {s.get('symbol')}: {e}", flush=True)
    if not blocks:
        return
    nb = sum(1 for s in sigs if s["direction"] == "BULLISH")
    tf = sigs[0].get("timeframe", "15-min")
    ct = str(sigs[0]["candle_time"]).split(" ")[1][:5]
    counts = f"🟢 {nb} bullish" + (f"   🔴 {len(sigs) - nb} bearish" if len(sigs) - nb else "")
    header = f"⏱ <b>{tf.upper()} ALERTS</b> ({ct})\n{counts}   <i>build {BUILD_TAG.split(' ')[0]}</i>"
    msgs, cur = [], header
    for b in blocks:
        if len(cur) + len(b) + 2 > 3800 and cur != header:
            msgs.append(cur); cur = header
        cur += "\n\n" + b
    msgs.append(cur)
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    for m in msgs:
        try:
            r = requests.post(url, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": m,
                                         "parse_mode": "HTML", "disable_web_page_preview": True}, timeout=15)
            r.raise_for_status()
        except Exception as e:
            print("Telegram send failed (combined):", e)


def _send_compact_alert(signal):
    if getattr(config, "COMBINE_15MIN_ALERTS", False):
        _PENDING_ALERTS.append(signal)
        return
    text = _build_compact_alert_text(signal)
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed:", e)


def send_alert(signal):
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signal)
        return

    # COMPACT FORMAT (2026-10-19): the short MACD+RSI alert — see
    # _build_compact_alert_text. Set config.COMPACT_ALERT_FORMAT = False
    # to get the old long message below instead.
    if config.COMPACT_ALERT_FORMAT:
        return _send_compact_alert(signal)

    # NOTE: every signal always gets this full message regardless of
    # its timeframe label — there is no separate stripped-down message
    # path anymore. _send_15min_alert below is kept unused, only in
    # case a standalone minimal alert is ever wanted again.

    direction = signal["direction"]  # "BULLISH" or "BEARISH"
    arrow = "🟢⬆️" if direction == "BULLISH" else "🔴⬇️"

    # Timeframe label — set by main.py per signal: "15-min" or
    # "75-min" for stocks/commodities/cash (whichever
    # config.PRIMARY_TIMEFRAME currently selects), "15-min" for
    # indices too (CHANGED from 5-min, per request). Defaults to
    # "75-min" for backward compatibility if an
    # older caller didn't set this.
    timeframe_label = signal.get("timeframe", "75-min")

    candle_time = signal["candle_time"]
    # candle_time expected like "2026-07-29 12:15:00+05:30" -> split date/time
    date_part, time_part = str(candle_time).split(" ")[0], str(candle_time).split(" ")[1][:5]

    # stock_trend (EMA50 trend direction) is still computed/kept on the
    # signal for other logic (e.g. the sector-agreement note below), but
    # per request (2026-08-12) the "Trend: UPTREND/DOWNTREND" line itself
    # is no longer shown in the Telegram message.
    stock_trend = signal.get("stock_trend", "UNKNOWN")

    volume = signal["volume"]
    volume_str = f"{volume:,}"

    vol_change = signal.get("vol_change_pct")
    if vol_change is None:
        vol_note = ""
    elif vol_change > 0:
        vol_note = f" (+{vol_change}% vs previous ⬆️)"
    elif vol_change < 0:
        vol_note = f" ({vol_change}% vs previous ⬇️)"
    else:
        vol_note = " (Same as previous)"

    # Day Volume vs 1-month average (ADDED, per request, 2026-09-01 —
    # "volume alert tao kore dao same [as delivery]") — same "today's
    # own value vs this stock's own trailing 1-month average" style as
    # Delivery %, but for the DAY's total volume (previous completed
    # trading day), not this candle's own (much smaller) volume above.
    # Omitted entirely if the 1-month average isn't available.
    prev_day_volume = signal.get("prev_day_volume")
    volume_avg_1m = signal.get("volume_avg_1m")
    if prev_day_volume is not None and volume_avg_1m:
        day_vol_vs_avg_pct = (prev_day_volume - volume_avg_1m) / volume_avg_1m * 100.0
        sign = "+" if day_vol_vs_avg_pct >= 0 else ""
        day_volume_line = (
            f"Day Volume (prev day): {prev_day_volume:,} "
            f"(20D avg: {volume_avg_1m:,.0f}, {sign}{day_vol_vs_avg_pct:.1f}% vs avg)\n"
        )
    else:
        day_volume_line = ""

    # Trade-plan fields (entry/stop-loss/target/risk-reward) are still
    # computed in strategy.py for every signal, but per request
    # (2026-08-12) are no longer shown in the Telegram message. The
    # "🎯 High R:R" header tag is kept — it still reflects whether the
    # signal passed strategy.passes_confluence_filter (see main.py —
    # set as signal["confluence_passed"]) even though the underlying
    # numbers are no longer printed.
    # REMOVED (per request) — "🎯 High R:R" was tied to
    # signal["confluence_passed"], but config.CONFLUENCE_FILTER_ENABLED
    # is now False so it was showing on every single alert (vestigial).
    header_tag = ""
    smart_money = signal.get("smart_money")
    if smart_money:
        header_tag += " 🐋 Smart Money"
    # Volume Spike (SHORTENED, per request): now a single icon in the
    # header instead of its own line — it's a required/blocking
    # condition now (see config.REQUIRE_VOLUME_SPIKE), so on any alert
    # that reaches this point it's already Yes (for stocks/
    # commodities; indices aren't gated on it, so it can still be
    # False/None there, in which case the icon is simply omitted).
    if signal.get("volume_spike") is True:
        header_tag += " 📊"
    trade_plan_block = ""

    # PCR (Put-Call Ratio) — informational only, present on index
    # signals (every run) and F&O stock signals (on-demand, see
    # main.py). Not shown for cash-only stocks/commodities (no option
    # chain).
    pcr = signal.get("pcr")
    pcr_line = f"PCR: {pcr}\n" if pcr is not None else ""

    # Call/Put writing buildup (added) — informational only. Indices:
    # computed every run (see main.py's update_oi_buildup), so this is
    # always a tight ~3-min comparison. F&O stocks: computed ON-DEMAND
    # only when this alert fires (see get_stock_oi_buildup), so the
    # comparison window can be minutes to days — oi_buildup_since_hours
    # (stocks only) is shown so that's clear rather than implying a
    # tight window. Omitted entirely if there's no previous snapshot to
    # compare against yet, or nothing crossed the noise threshold.
    oi_buildup = signal.get("oi_buildup")
    oi_buildup_line = ""
    if oi_buildup:
        bias = oi_buildup["bias"]
        bias_icon = "📉" if bias == "BEARISH" else ("📈" if bias == "BULLISH" else "➖")
        since_hours = signal.get("oi_buildup_since_hours")
        since_note = f" (vs snapshot {since_hours}h ago)" if since_hours is not None else ""
        # SHORTENED (per request): merged to one line, dropped the raw
        # Call/Put writing OI numbers (the bias + note already say
        # what matters).
        oi_buildup_line = f"OI Buildup: {bias} {bias_icon} ({oi_buildup['note']}){since_note}\n"

    # Stock News (added, per request, 2026-09-10) — headline text only
    # (see main.py's fetch_stock_news), each one linked back to a
    # Google News search for that symbol rather than the underlying
    # article (avoids reproducing/displacing the source, and Google
    # News RSS item links are redirect URLs anyway). Omitted entirely
    # if no headlines came back (fetch failed, disabled, or none
    # found) — never shows an empty "News:" line.
    news_line = ""
    news_items = signal.get("news")
    if news_items:
        news_line = "📰 News:\n" + "\n".join(f"• {h}" for h in news_items) + "\n"

    # F&O / Cash flag — shown at the TOP of the message, right under the
    # header line. Only present for actual stock signals (both the F&O
    # scan's stocks and the Nifty 500 scan's stocks) — indices and
    # commodities never set this key, so no F&O line is shown for them.
    is_fno = signal.get("is_fno")
    if is_fno is True:
        fno_line = "F&O: Yes ✅\n"
    elif is_fno is False:
        fno_line = "F&O: No (Cash only) 💵\n"
    else:
        fno_line = ""

    # Day change % — informational only, vs previous trading day's
    # close (see strategy.py / main.py). Omitted entirely if
    # prev_close wasn't available for this symbol today.
    day_change_pct = signal.get("day_change_pct")
    if day_change_pct is not None:
        day_change_icon = "🟢" if day_change_pct >= 0 else "🔴"
        day_change_line = f"Day Change: {day_change_pct:+.2f}% {day_change_icon}\n"
    else:
        day_change_line = ""

    r3 = signal.get("r3")
    s3 = signal.get("s3")
    pivot_note = signal.get("pivot_note")

    if r3 is not None and s3 is not None:
        pivot_block = f"R3: {r3}  S3: {s3}\n"
        if pivot_note:
            pivot_block += f"Pivot: {pivot_note}\n"
    else:
        pivot_block = ""

    # VWAP — informational only, one line. Omitted entirely if it
    # couldn't be computed for this candle (see strategy.py).
    vwap = signal.get("vwap")
    vwap_note = signal.get("vwap_note")
    vwap_line = f"VWAP: {vwap} ({vwap_note})\n" if vwap is not None and vwap_note else ""

    # MACD — informational only. Shows raw MACD/Signal values and bias,
    # plus a divergence note if one was detected (see strategy.py).
    macd_line = signal.get("macd_line")
    macd_signal_val = signal.get("macd_signal")
    macd_divergence = signal.get("macd_divergence")
    macd_block = ""
    if macd_line is not None and macd_signal_val is not None:
        macd_bias = "Bullish" if macd_line > macd_signal_val else "Bearish"
        macd_block = f"MACD: {macd_line} / Signal: {macd_signal_val} ({macd_bias})\n"
        if macd_divergence:
            macd_block += f"MACD {macd_divergence}\n"

    # 15-min context (RELABELED back 2026-08-14 — reverted to "15-min:",
    # showing 15-min data under a 75-min alert, via
    # strategy.get_3min_trend_info, called on df15 in main.py, attached
    # as signal["trend_3min"]). Shows the 15-min EMA9/20 bias,
    # whether/when it last crossed (with an exact timestamp), and how
    # close it currently is to crossing. Omitted entirely if there
    # wasn't enough 15-min history warmed up yet for this symbol.
    trend3 = signal.get("trend_3min")
    trend3_block = ""
    if trend3:
        bias_icon = "📈" if trend3["bias"] == "BULLISH" else "📉"
        since = trend3.get("candles_since_cross")
        cross_time = trend3.get("cross_time")
        # Format the exact crossover timestamp (if we have one) as
        # "YYYY-MM-DD HH:MM" so the message doesn't just say "N candle(s)
        # ago" and force the reader to do the math themselves.
        if cross_time is not None:
            cross_time_str = str(cross_time)
            cross_date_part = cross_time_str.split(" ")[0]
            cross_time_part = cross_time_str.split(" ")[1][:5]
            cross_time_note = f" ({cross_date_part} {cross_time_part})"
        else:
            cross_time_note = ""

        info_label = signal.get("info_timeframe_label", "15-min")
        if since is None:
            cross_note = f"no cross in last {config.INFO_3MIN_LOOKBACK_CANDLES} candles"
        elif since == 0:
            cross_note = f"crossed on the latest {info_label} candle{cross_time_note}"
        else:
            cross_note = f"crossed {since} candle(s) ago{cross_time_note}"
        gap = trend3.get("gap_pct")
        gap_note = f", currently {gap}% apart" if gap is not None else ""
        trend3_fast_p = trend3.get("ema_fast_period", 9)
        trend3_slow_p = trend3.get("ema_slow_period", 20)
        # info_timeframe_label reflects whichever timeframe is CURRENTLY
        # informational (the opposite of config.PRIMARY_TIMEFRAME) —
        # set by main.py. Falls back to "15-min" for backward
        # compatibility if an older caller didn't set it (already
        # resolved above, next to cross_note).
        trend3_block = (
            f"{info_label}: {trend3['bias']} {bias_icon} "
            f"(EMA{trend3_fast_p} {trend3['ema_fast']} / EMA{trend3_slow_p} {trend3['ema_slow']}) — "
            f"{cross_note}{gap_note}\n"
        )

    # Sector index trend (added) — informational only, present only for
    # stocks whose symbol is in config.STOCK_SECTOR_MAP (see main.py).
    # Notes whether the sector is UPTREND/DOWNTREND and whether that
    # agrees with the stock's own EMA50 trend (stock_trend above).
    sector_index = signal.get("sector_index")
    sector_trend = signal.get("sector_trend")
    sector_line = ""
    # SHORTENED (per request): dropped the "not enough data yet" line
    # (shown only when there's something to say) and the "agrees/
    # diverges" phrase, kept as a short ✅/⚠️ icon instead.
    if sector_index and sector_trend:
        sector_icon = "📈" if sector_trend == "UPTREND" else "📉"
        stock_trend_as_sector = "UPTREND" if stock_trend == "BULLISH" else "DOWNTREND"
        agree_icon = "✅" if sector_trend == stock_trend_as_sector else "⚠️"
        sector_line = f"Sector: {sector_trend} {sector_icon} {agree_icon}\n"

    # Delivery % — informational only, previous trading day's NSE
    # delivery percentage (see main.py / delivery_data.py). Stocks
    # only — indices/commodities never set this key, so it's simply
    # omitted for them. None if the bhavcopy fetch failed/skipped.
    delivery_pct = signal.get("delivery_pct")
    # 1-month average comparison (ADDED, per request, 2026-09-01 —
    # "delivery ota last one month average theke koto besi kore dite
    # parbe?") — signal["delivery_avg_1m"] is that SAME symbol's own
    # trailing ~1-month average delivery % (see delivery_data.py's
    # get_delivery_avg_1m), so this shows how today's delivery %
    # compares to that stock's own recent norm, not a market-wide
    # figure. Omitted (falls back to just the plain % line, same as
    # before) if the average isn't available for this symbol.
    delivery_avg_1m = signal.get("delivery_avg_1m")
    if delivery_pct is not None and delivery_avg_1m:
        vs_avg_pct = (delivery_pct - delivery_avg_1m) / delivery_avg_1m * 100.0
        sign = "+" if vs_avg_pct >= 0 else ""
        delivery_line = (
            f"Delivery % (prev day): {delivery_pct}% "
            f"(20D avg: {delivery_avg_1m:.1f}%, {sign}{vs_avg_pct:.1f}% vs avg)\n"
        )
    elif delivery_pct is not None:
        delivery_line = f"Delivery % (prev day): {delivery_pct}%\n"
    else:
        delivery_line = ""

    # Momentum (added) — informational only. True when the alert's
    # close price is above the highest DAILY CLOSE over the last
    # ~4 weeks (20 completed trading days) — see
    # main.py's build_momentum_volume_data. Omitted entirely if there
    # wasn't enough daily history to compute it for this symbol today.
    # SHORTENED (per request): one compact line instead of a full
    # sentence, and skipped entirely when False (a "No" line rarely
    # changes the reader's decision — only shown when it's actually
    # above the 4-week high, worth flagging).
    momentum = signal.get("momentum")
    four_week_high = signal.get("four_week_high_close")
    if momentum is True:
        momentum_line = f"Momentum: 🚀 Above 4-wk high ({four_week_high})\n"
    else:
        momentum_line = ""

    # "Last High" 1-6 month (added, per request) — highest daily HIGH
    # over the trailing N months, see main.py's build_momentum_volume_data
    # (MONTHLY_HIGH_LOOKBACKS_TRADING_DAYS). One compact line, months
    # separated by " | " — a month is simply skipped if there wasn't
    # enough daily history yet to compute it for this symbol.
    multi_month_highs = signal.get("multi_month_highs")
    multi_month_high_line = ""
    if multi_month_highs:
        parts = [f"{m}M {multi_month_highs[m]}" for m in sorted(multi_month_highs)]
        multi_month_high_line = "Last High: " + " | ".join(parts) + "\n"

    # Near N-month High (added, per request) — see
    # strategy.compute_near_high_score; only shown when close is
    # actually within config.NEAR_HIGH_THRESHOLD_PCT (5%) of the
    # nearest month's high (score==1) — omitted otherwise, same
    # "only show when it changes the reader's decision" rule as
    # Momentum above.
    near_high = signal.get("near_high")
    near_high_line = ""
    if near_high and near_high["score"] == 1:
        gap = near_high["gap_pct"]
        gap_note = f"{abs(gap):.1f}% below" if gap < 0 else f"{gap:.1f}% above"
        near_high_line = f"🎯 Near {near_high['nearest_month']}M high ({gap_note} {near_high['nearest_high']})\n"

    # Volume Spike (SHORTENED, per request) — moved to a header icon
    # (📊, see header_tag above) instead of its own line.

    # EMA50/200 daily cross (added) — informational only, the classic
    # Golden Cross (EMA50 above EMA200 = long-term bullish) / Death
    # Cross (below = long-term bearish), on DAILY closes — see main.py's
    # build_momentum_volume_data / _compute_ema50_200_cross. Omitted
    # entirely if there wasn't enough daily history (200+ days) yet for
    # this symbol.
    ema_cross = signal.get("ema_cross")
    if ema_cross:
        ema_cross_icon = "📈" if ema_cross["bias"] == "BULLISH" else "📉"
        if ema_cross.get("cross_date"):
            ema_cross_note = f"last crossed {ema_cross['cross_date']}"
        else:
            ema_cross_note = "no cross in available history"
        ema_cross_line = (
            f"EMA50/200 (daily): {ema_cross['bias']} {ema_cross_icon} — {ema_cross_note}\n"
        )
    else:
        ema_cross_line = ""

    # Monthly RSI(14) (CHANGED, per request — "amar ager je alert
    # ache tate monthly rsi ta add kore dao": folded into this alert
    # rather than kept as a separate scan/summary) — see
    # strategy.get_monthly_rsi_info. Omitted entirely if there wasn't
    # enough monthly history yet. Flags a FRESH cross above
    # config.MONTHLY_RSI_CROSS_LEVEL this month with 🔥, otherwise
    # just shows the current reading (still useful context even when
    # it's not a fresh cross — e.g. already above 70, or well below).
    monthly_rsi = signal.get("monthly_rsi")
    if monthly_rsi:
        if monthly_rsi["fresh_cross"]:
            monthly_rsi_line = (
                f"🔥 Monthly RSI: {monthly_rsi['prev_rsi']} → {monthly_rsi['rsi']} "
                f"(just crossed {config.MONTHLY_RSI_CROSS_LEVEL}, {monthly_rsi['month']})\n"
            )
        else:
            above_note = " (above 70)" if monthly_rsi["above_70"] else ""
            monthly_rsi_line = f"Monthly RSI: {monthly_rsi['rsi']}{above_note}\n"
    else:
        monthly_rsi_line = ""

    # "Smart Money Entry" 🐋 (added) — informational only, see
    # strategy.compute_smart_money_signal / config.SMART_MONEY_*.
    # SHORTENED (per request, 2026-08-25 — "smart money te oto detail
    # dorkar nei just score set kore dao, jate alert choto hoy"):
    # score only now, the itemized reasons list is dropped from the
    # message (strategy.compute_smart_money_signal still computes and
    # attaches "reasons" on the signal dict, just not rendered here).
    smart_money_block = ""
    if smart_money:
        smart_money_block = f"🐋 Smart Money: {smart_money['score']}/{smart_money['possible']}\n"

    # Bulk/Block deals (added) — informational only, stocks only (see
    # main.py / bulk_block_data.py). Shows each large-trade entry NSE
    # published for this symbol on the most recent trading day, if
    # any — client name, Buy/Sell, quantity, price, and whether it was
    # a Bulk or Block deal. Omitted entirely if none were found (most
    # symbols, most days) or the fetch failed.
    # Last Bulk/Block deal (added) — informational only, stocks only
    # (see main.py / bulk_block_data.py). The single most recent
    # Bulk/Block deal NSE has published for this symbol, whenever it
    # was (searched over bulk_block_data.LOOKBACK_DAYS) — not
    # restricted to today. Omitted entirely if none was found in that
    # window, or the fetch failed/got blocked.
    last_deal = signal.get("last_bulk_block_deal")
    bulk_block_block = ""
    if last_deal:
        side_icon = "🟢" if last_deal["buy_sell"] == "BUY" else ("🔴" if last_deal["buy_sell"] == "SELL" else "➖")
        # SHORTENED (per request): merged to one line.
        bulk_block_block = (
            f"Bulk/Block ({last_deal['date']}): {last_deal['client']} "
            f"{last_deal['buy_sell']} {side_icon} {last_deal['quantity']} @ {last_deal['price']}\n"
        )

    # EMA period labels — default to 9/20 (F&O scan) for backward
    # compatibility if an older caller didn't set these; the Nifty 500
    # cash scan sets them to 9/21 (see strategy.py / main.py).
    ema_fast_p = signal.get("ema_fast_period", 9)
    ema_slow_p = signal.get("ema_slow_period", 20)

    # Chart link (added) — TradingView deep link, set by main.py's
    # build_chart_link() for every signal (indices, stocks,
    # commodities alike). Omitted if an older caller didn't set it.
    chart_link = signal.get("chart_link")
    chart_line = f"📈 <a href=\"{chart_link}\">Open Chart ({_chart_app_label(chart_link)})</a>\n" if chart_link else ""

    # Screener.in link (added, per request, 2026-09-10) — company
    # fundamentals (quarterly results, ratios, etc), one tap away.
    # Stocks only — main.py never sets this for indices/commodities.
    screener_link = signal.get("screener_link")
    screener_line = f"📊 <a href=\"{screener_link}\">Quarterly Results (Screener.in)</a>\n" if screener_link else ""

    # Angel One link removed per request (2026-08-18).

    # SHORTENED (per request): merged the "Timeframe: X | date time"
    # line with "Close: Y" into one line -- the header already states
    # the timeframe, so repeating it as its own line was redundant.
    # Trade Signal Score (added, per request) — rolls up every
    # already-shown quality signal (Confluence, Volume Spike, Momentum,
    # EMA50/200, Sector, OI Buildup, VWAP cushion, Bulk/Block, candle
    # volume, other-timeframe agreement) into one headline /10 number —
    # see strategy.compute_trade_score. Shown right under the header so
    # it's the first thing read, before any of the individual detail
    # lines below. Icon reflects the score band: 7-10 strong, 5-6
    # decent, 0-4 weak.
    # Trade Score REPLACED by the simple BUY/SELL Setup line below
    # (per request — "simple rakho, trade score replace koro buy sell
    # diye"). trade_score is still computed/attached on the signal
    # (main.py/strategy.py unchanged) — just not rendered here anymore.
    trade_score = signal.get("trade_score")
    trade_score_line = ""

    # Trading Score (added, per request, 2026-08-25 — "sob miliye
    # ekta trading score generate koro") — ONE combined /10 number
    # rolling up Buy/Sell Score + Daily Score + Smart Money (when
    # present). See strategy.compute_trading_score for how it's
    # derived. Shown at the very top of the scores group, above the
    # individual Buy/Sell Score, Daily Score and Smart Money lines,
    # so it's the single number to check first before deciding
    # whether to take the trade.
    trading_score = signal.get("trading_score")
    trading_score_line = ""
    if trading_score:
        ts_val = trading_score["score"]
        if ts_val >= 8:
            ts_icon = "🔥"
        elif ts_val >= 6:
            ts_icon = "✅"
        elif ts_val >= 4:
            ts_icon = "⚠️"
        else:
            ts_icon = "🚫"
        trading_score_line = (
            f"{ts_icon} <b>Trading Score: {trading_score['score']}/10 "
            f"({trading_score['label']})</b>\n"
        )

    # Alert Gate trigger reasons (SIMPLIFIED, per request, 2026-08-28
    # — see strategy.passes_alert_gate) — shown as a short "Trigger:"
    # line right under Trading Score. Now always just the single
    # Trading Score GOOD/STRONG reason (the gate was simplified from
    # its earlier 7-case OR-gate down to one condition), kept as a
    # list/join for forward compatibility if the gate logic changes
    # again. Empty when the gate is disabled
    # (config.QUALITY_GATE_ENABLED = False) since gate_reasons is
    # never set in that case.
    gate_reasons = signal.get("alert_gate_reasons")
    gate_reasons_line = ""
    if gate_reasons:
        gate_reasons_line = f"🎯 Trigger: {', '.join(gate_reasons)}\n"

    # 15-Minute Intraday Trade Checklist (added, per request) — now
    # rendered as ONE simple line (setup direction + score), replacing
    # Trade Score above, instead of the full itemized checkbox block
    # from the earlier version. See strategy.compute_intraday_checklist
    # for how the score itself is derived.
    # RENAMED (per request, 2026-08-25 — "buy setup change kore buy
    # score koro"): "BUY SETUP"/"SELL SETUP" -> "Buy Score"/"Sell
    # Score". Same underlying strategy.compute_intraday_checklist
    # /10 value, just relabeled to read as a score alongside Daily
    # Score / Smart Money / Trading Score, which are all grouped
    # together near the top of the message now (see `text = (...)`
    # below).
    checklist = signal.get("intraday_checklist")
    checklist_block = ""
    if checklist:
        is_bullish = signal["direction"] == "BULLISH"
        setup_icon = "🟢" if is_bullish else "🔴"
        setup_label = "Buy Score" if is_bullish else "Sell Score"
        checklist_block = f"{setup_icon} {setup_label}: <b>{checklist['label']}</b>\n"

    # Daily Score (added, per request) — fixed 7-point bullish-quality
    # checklist (Close>VWAP, EMA9>21>50 stack, RSI 50-70 band, Volume
    # >1.5x its 20-SMA, Close > previous candle's High) — see
    # strategy.compute_daily_score. Always out of a flat 7 (unlike
    # Trade Score's variable "possible"), shown right under it.
    daily_score = signal.get("daily_score")
    daily_score_line = ""
    if daily_score:
        if daily_score["score"] >= 7:
            ds_icon = "🔥"
        elif daily_score["score"] >= 5:
            ds_icon = "✅"
        else:
            ds_icon = "⚠️"
        daily_score_line = f"{ds_icon} Daily Score: <b>{daily_score['label']}</b>\n"

    # Trendline break line removed from the EMA-cross alert (per
    # request) — strategy.detect_trendline_break still runs and is
    # still attached as signal["trendline_break"] (other code may read
    # it), it's just no longer rendered here. The standalone Trendline
    # Break alert below (send_trendline_alert) is separately gated off
    # by config.ENABLE_TRENDLINE_ALERTS in main.py.
    trendline_line = ""

    # Opening 15-min candle bias — see strategy.get_opening_candle_bias
    # / config.OPENING_CANDLE_BIAS_ENABLED. CHANGED (per request):
    # always shown now, even on the normal/None case (price moved both
    # above and below the day's open in the first 15 minutes) — shown
    # as "Neutral" instead of omitting the line. Placed right under
    # Daily Score in the message body (see `text = (...)` below).
    # CHANGED (per request): this line is now shown on EVERY alert,
    # not just when a bias was actually detected — a Neutral/N/A
    # reading is shown explicitly instead of omitting the line.
    opening_bias = signal.get("opening_candle_bias")
    if opening_bias == "BULLISH":
        opening_bias_line = "🟢 Opening 15-min: BULLISH (Open = Low)\n"
    elif opening_bias == "BEARISH":
        opening_bias_line = "🔴 Opening 15-min: BEARISH (Open = High)\n"
    else:
        # None covers both a genuinely neutral first 15-min candle
        # (price moved both above and below open) and the rare case
        # today's first 15-min candle isn't in df15 yet.
        opening_bias_line = "⚪ Opening 15-min: Neutral\n"

    # 1st 15-min Buy/Sell volume ESTIMATE (added, per request) — NOT
    # real order-flow data, see strategy.get_opening_candle_buy_sell_estimate
    # docstring for the (Chaikin-style) approximation used. Omitted
    # entirely if unavailable (zero-range candle, no data yet, or an
    # older signal dict without this field).
    opening_buy_sell = signal.get("opening_buy_sell")
    opening_buy_sell_line = ""
    if opening_buy_sell:
        opening_buy_sell_line = (
            f"📐 1st 15-min Buy/Sell (est.): "
            f"Buy {opening_buy_sell['buy_volume']:,} / "
            f"Sell {opening_buy_sell['sell_volume']:,} "
            f"({opening_buy_sell['buy_pct']}% buy)\n"
        )

    # Message layout (reordered per request, 2026-08-25):
    #   1. Header line
    #   2. F&O/Cash flag — moved to the very top, right under the
    #      header, instead of down near the chart link.
    #   3. Scores, all grouped together: Trading Score (combined)
    #      first, then Buy/Sell Score, Daily Score, and Smart Money
    #      (moved up from its old spot near trend3/bulk-block/sector
    #      further down) — one place to read every score at a glance.
    #   4. Everything else, unchanged order.
    # Message layout — SHORTENED (per request, 2026-08-30 — "message
    # gulo lomba asche, aro length choto koro"). Visible-by-default part
    # trimmed down to just the "read this in 2 seconds" essentials
    # (header, F&O flag, Trading Score, chart link, close/date, day
    # change) — everything else moved inside Telegram "expandable
    # blockquote" tags (<blockquote expandable>, HTML parse mode).
    #
    # SPLIT INTO TWO SEPARATE TAPS (per request, 2026-09-03 — "volume
    # ar delivery ta alada tap banao") — Volume/Day Volume/Delivery %
    # (the three "how much is actually trading/holding" numbers,
    # including the two 1-month-average comparisons) now sit in their
    # OWN expandable block, separate from the rest of the scoring/
    # trend detail block. Two independent taps, so opening one doesn't
    # force the other one open too.
    volume_delivery_block = (
        f"Volume: {volume_str}{vol_note}\n"
        f"{day_volume_line}"
        f"{delivery_line}"
    ).rstrip()

    details_block = (
        f"{gate_reasons_line}"
        f"{smart_money_block}"
        f"{opening_bias_line}"
        f"{opening_buy_sell_line}"
        f"{trendline_line}"
        f"{vwap_line}"
        f"{macd_block}"
        f"{momentum_line}"
        f"{multi_month_high_line}"
        f"{near_high_line}"
        f"{ema_cross_line}"
        f"{monthly_rsi_line}"
        f"{trend3_block}"
        f"{bulk_block_block}"
        f"{sector_line}"
        f"{trade_plan_block}"
        f"RSI(14): {signal.get('rsi', 'N/A')}\n"
        f"{pcr_line}"
        f"{oi_buildup_line}"
        f"{news_line}"
    ).rstrip()

    volume_delivery_tap = (
        f"<blockquote expandable>{volume_delivery_block}</blockquote>\n"
        if volume_delivery_block else ""
    )

    text = (
        f"{arrow} <b>{signal['symbol']}</b> — {direction} Market Alert ({timeframe_label}){header_tag}\n"
        f"{fno_line}"
        f"{trade_score_line}"
        f"{trading_score_line}"
        f"{checklist_block}"
        f"{daily_score_line}"
        f"{chart_line}"
        f"{screener_line}"
        f"{date_part} {time_part} | Close: {signal['close']}\n"
        f"{day_change_line}"
        f"{volume_delivery_tap}"
        f"<blockquote expandable>{details_block}</blockquote>"
    ).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed:", e)


def send_opening_bias_report(bullish, bearish, no_data, now_ist, bullish_links=None, bearish_links=None, pct_changes=None, label="15-min"):
    """
    NEW (per request) — SCAN_MODE=opening_bias_report. ONE consolidated
    message listing every F&O stock whose today's first 15-min candle
    was a clean Open==Low (bullish) or Open==High (bearish). Same
    always-send principle as send_ema_cross_report: sends something
    even when both lists are empty, so a scheduled run never looks
    like it might have silently failed.

    Chart links (added, per request) — bullish_links/bearish_links are
    optional {symbol: url} maps (see main.py's build_chart_link); each
    symbol becomes a tappable TradingView link instead of plain text.
    Defaults to None so an older caller without the links still works
    (falls back to plain symbol names, comma-joined, same as before).

    pct_changes (ADDED, per request, 2026-09-01 — "stocke er pase
    change ana jabe?") — optional {symbol: pct} of that first 15-min
    candle's close vs previous day's close (see main.py's
    build_todays_opening_bias_list). When present, each line shows
    "SYMBOL +x.xx%" / "SYMBOL -x.xx%" instead of just the symbol name;
    a symbol missing from this dict (pivot data unavailable) just
    shows without a % suffix, same graceful-omission pattern as the
    chart links.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", bullish, bearish)
        return

    bullish_links = bullish_links or {}
    bearish_links = bearish_links or {}
    pct_changes = pct_changes or {}

    # Sort each group by day-change magnitude, strongest mover first
    # (ADDED, per request, 2026-09-09 — "Ei list a daily change diye
    # sorting koro"). A symbol with no pct_changes entry (pivot data
    # unavailable) sorts to the bottom of its group rather than
    # crashing or landing arbitrarily in the middle.
    def _sort_key(sym):
        pct = pct_changes.get(sym)
        return abs(pct) if pct is not None else -1
    bullish = sorted(bullish, key=_sort_key, reverse=True)
    bearish = sorted(bearish, key=_sort_key, reverse=True)

    def _one(sym, links):
        label = f"<a href=\"{links[sym]}\">{sym}</a>" if sym in links else sym
        if sym in pct_changes:
            pct = pct_changes[sym]
            label += f" {'+' if pct >= 0 else ''}{pct:.2f}%"
        return label

    def _sector_blocks(symbols, links):
        """Group by sector: biggest sector first; inside a sector strongest mover first."""
        groups = {}
        for sym in symbols:
            groups.setdefault(_sector_label(sym) or "Others", []).append(sym)
        order = sorted(groups.items(), key=lambda kv: (kv[0] == "Others", -len(kv[1]), kv[0]))
        out = []
        for sec, syms in order:
            out.append(f"▪️ <b>{sec}</b> ({len(syms)})")
            out.extend(f"   • {_one(s, links)}" for s in syms)
        return out

    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")

    lines = [f"📐 <b>F&O Opening {label} Bias</b> — {date_str} {time_str}  <i>(sector wise)</i>\n"]

    if bullish:
        lines.append(f"🟢 <b>Open = Low</b> ({len(bullish)}):")
        lines.extend(_sector_blocks(bullish, bullish_links))
        lines.append("")

    if bearish:
        lines.append(f"🔴 <b>Open = High</b> ({len(bearish)}):")
        lines.extend(_sector_blocks(bearish, bearish_links))
        lines.append("")

    if not bullish and not bearish:
        lines.append("No clean Open=Low / Open=High candles today.")
        lines.append("")

    if no_data:
        lines.append(f"⚪ No data ({len(no_data)}): {', '.join(no_data)}")

    chunks, cur = [], []
    for ln in lines:
        if cur and len("\n".join(cur)) + len(ln) > 3600:
            chunks.append("\n".join(cur).rstrip()); cur = []
        cur.append(ln)
    if cur:
        chunks.append("\n".join(cur).rstrip())

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    for text in chunks:
        try:
            r = requests.post(url, data={
                "chat_id": config.TELEGRAM_CHAT_ID,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }, timeout=15)
            r.raise_for_status()
        except Exception as e:
            print("Telegram send failed (opening_bias_report):", e)


def send_sector_performance_report(all_pct, now_ist, month_pct=None, label="15-min"):
    """Separate alert: sector-wise performance of the 1st 15-min candle (avg % change of the
    F&O stocks in each sector vs previous close), strongest sector first."""
    if not all_pct:
        print("Sector performance: no data, skipping.", flush=True)
        return
    day_pct = (month_pct or {}).get("__day__") or {}
    groups = {}
    for sym, pct in all_pct.items():
        groups.setdefault(_sector_label(sym) or "Others", []).append((sym, pct))
    rows = []
    for sec, items in groups.items():
        avg = sum(p for _, p in items) / len(items)
        up = sum(1 for _, p in items if p > 0)
        ms = [month_pct[s] for s, _ in items if month_pct and s in month_pct]
        m_avg = sum(ms) / len(ms) if ms else None
        ds_ = [day_pct[s] for s, _ in items if s in day_pct]
        d_avg = sum(ds_) / len(ds_) if ds_ else None
        rows.append((sec, avg, up, len(items) - up, m_avg, d_avg))
    rows.sort(key=lambda r: (r[0] == "Others", -r[1]))
    lines = [f"🏭 <b>SECTOR PERFORMANCE — 1st {label}</b>  {now_ist.strftime('%H:%M')}",
             f"<i>1st {label} avg change vs prev close  │  1D = last day  │  1M = last 1 month</i>\n"]
    for sec, avg, up, dn, m_avg, d_avg in rows:
        icon = "🟢" if avg >= 0.15 else ("🔴" if avg <= -0.15 else "⚪")
        mtxt = "" if d_avg is None else f"   │ 1D {d_avg:+.1f}%"
        mtxt += "" if m_avg is None else f"   │ 1M {m_avg:+.1f}%"
        lines.append(f"{icon} <b>{sec}</b>  {avg:+.2f}%  (↑{up} ↓{dn}){mtxt}")
    text = "\n".join(lines)
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text[:4000], "parse_mode": "HTML",
                                 "disable_web_page_preview": True}, timeout=15).raise_for_status()
    except Exception as e:
        print("Telegram send failed (sector_performance):", e)


def _chart_a(symbol):
    """' <a href=chart>Chart</a>' for report lines (Groww link, TradingView fallback); '' if none. Never raises."""
    try:
        u = _bulk_deal_chart_link(symbol)
        return f' <a href="{u}">Chart</a>' if u else ""
    except Exception:
        return ""


def _send_eod_group(results, now_ist, label=""):
    """End-of-day summary: every stock that alerted today and how it moved since the alert.
    pnl is in TRADE terms: bullish = price up is +, bearish = price down is +."""
    day_txt = now_ist.strftime("%d %b")
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"

    def _post(text):
        try:
            requests.post(url, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML",
                                     "disable_web_page_preview": True}, timeout=15).raise_for_status()
        except Exception as e:
            print("Telegram send failed (eod_report):", e)

    if not results:
        _post(f"📋 <b>DAILY ALERT SUMMARY</b> — {day_txt}\nAj kono stock alert ashe ni.")
        return

    def _stats(rows):
        ok = [r for r in rows if r["pnl"] is not None]
        if not ok:
            return "no data"
        w = sum(1 for r in ok if r["pnl"] > 0)
        avg = sum(r["pnl"] for r in ok) / len(ok)
        return f"✅ {w} · ❌ {len(ok) - w} · avg {avg:+.2f}%"

    bull = [r for r in results if r["direction"] == "BULLISH"]
    bear = [r for r in results if r["direction"] == "BEARISH"]
    allok = [r for r in results if r["pnl"] is not None]
    head = [f"📋 <b>DAILY ALERT SUMMARY{label}</b> — {day_txt}  ({len(results)} alerts)"]
    if bull:
        head.append(f"🟢 Bullish ({len(bull)}): {_stats(bull)}")
    if bear:
        head.append(f"🔴 Bearish ({len(bear)}): {_stats(bear)}")
    if allok:
        w = sum(1 for r in allok if r["pnl"] > 0)
        head.append(f"🎯 Total: {w}/{len(allok)} profit ({w / len(allok) * 100:.0f}%) · avg {sum(r['pnl'] for r in allok) / len(allok):+.2f}%")
    oc = [r for r in results if r.get("outcome")]
    if oc:
        tg, sp = getattr(config, "EOD_TARGET_PCT", 0.5), getattr(config, "EOD_STOP_PCT", 0.5)
        nt = sum(1 for r in oc if r["outcome"] == "TARGET")
        ns = sum(1 for r in oc if r["outcome"] == "STOP")
        nn = len(oc) - nt - ns
        head.append(f"🎯 +{tg:g}% age ❌ -{sp:g}% : 🎯 {nt} target · 🛑 {ns} stop · ⏳ {nn} kono-ta na  (target {nt / len(oc) * 100:.0f}%)")
    head.append("<i>alert price → close · bullish e daam bar-le ✅, bearish e kome gele ✅</i>")

    def _line(r):
        sec = _sector_label(r["symbol"])
        sec = f" <i>({sec})</i>" if sec else ""
        hhmm = str(r["time"])[11:16]
        if r["pnl"] is None:
            return f"⚪ <b>{r['symbol']}</b>{sec}{_chart_a(r['symbol'])} {hhmm} @ {_p(r['price'])} · data nei"
        icon = "✅" if r["pnl"] > 0 else "❌"
        day = f" · Day {r['day']}" if r.get("day") else ""
        day += {"TARGET": " · 🎯", "STOP": " · 🛑"}.get(r.get("outcome"), "")
        if str(r.get("type", "")).startswith("ORB"):
            day += " · ORB" + str(r["type"])[3:]
        elif r.get("type") == "BB":
            day += " · BB"
        elif r.get("type") == "MOVE15":
            day += " · 15m move"
        return (f"{icon} <b>{r['symbol']}</b>{sec}{_chart_a(r['symbol'])} {hhmm}\n"
                f"     {_p(r['price'])} → {_p(r['last'])} (<b>{r['pnl']:+.2f}%</b>) · max +{r['best']:.1f}% · dd {r['worst']:.1f}%{day}")

    blocks = []
    for title, rows in (("🟢 <b>BULLISH</b>", bull), ("🔴 <b>BEARISH</b>", bear)):
        if rows:
            rows = sorted(rows, key=lambda r: (r["pnl"] is None, -(r["pnl"] or 0)))
            blocks.append("")
            blocks.append(title)
            blocks.extend(_line(r) for r in rows)

    msgs, cur = [], list(head) + [""]
    for ln in blocks:
        if len("\n".join(cur)) + len(ln) > 3600:
            msgs.append("\n".join(cur)); cur = []
        cur.append(ln)
    if cur:
        msgs.append("\n".join(cur))
    for text in msgs:
        _post(text)


def send_eod_alert_report(results, now_ist):
    """Day-end performance, one message group per alert family (2026-11-24): BB alerts and the 15-min MACD alerts
    are reported separately (EOD_SPLIT_BY_TYPE), other alerts (ORB / 15m move) in their own group."""
    if not results or not getattr(config, "EOD_SPLIT_BY_TYPE", True):
        return _send_eod_group(results, now_ist)
    def fam(r):
        ty = str(r.get("type", ""))
        return "BB" if ty == "BB" else ("OTHER" if (ty.startswith("ORB") or ty == "MOVE15") else "MACD")
    for key, label in (("MACD", " \u2014 MACD 15-min"), ("BB", " \u2014 BOLLINGER"), ("OTHER", " \u2014 ORB / MOVE")):
        grp = [r for r in results if fam(r) == key]
        if grp:
            _send_eod_group(grp, now_ist, label)


def _post_html_chunks(head, body, tag):
    """Send head + body lines as one or more Telegram HTML messages (<= ~3600 chars each)."""
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    msgs, cur = [], list(head) + [""]
    for ln in body:
        if len("\n".join(cur)) + len(ln) > 3600:
            msgs.append("\n".join(cur)); cur = []
        cur.append(ln)
    if cur:
        msgs.append("\n".join(cur))
    for text in msgs:
        try:
            requests.post(url, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text, "parse_mode": "HTML",
                                     "disable_web_page_preview": True}, timeout=15).raise_for_status()
        except Exception as e:
            print(f"Telegram send failed ({tag}):", e)


def _rsi_txt(v):
    return "–" if v is None else f"{v:.1f}"


def send_oversold_report(hits, now_ist, ref_date):
    """Morning list: Daily RSI < 30 on the last completed day, with 1H + Monthly RSI (info only)."""
    day_txt = now_ist.strftime("%d %b")
    try:
        import datetime as _dt
        ref_txt = _dt.datetime.strptime(str(ref_date)[:10], "%Y-%m-%d").strftime("%d %b")
    except Exception:
        ref_txt = str(ref_date)
    lim = getattr(config, "OVERSOLD_DAILY_RSI_MAX", 30)
    if not hits:
        _post_html_chunks([f"📉 <b>DAILY RSI &lt; {lim}</b> — {day_txt}", f"{ref_txt} er close e kono stock oversold na."], [], "oversold")
        return
    nfo = sum(1 for h in hits if h.get("is_fno"))
    head = [f"📉 <b>DAILY RSI &lt; {lim} (OVERSOLD)</b> — {day_txt}  ({len(hits)} stocks)",
            f"<i>{ref_txt} er close basis · F&amp;O {nfo} · cash {len(hits) - nfo} · kom RSI age</i>",
            "<i>D = Daily · 1H = 1-hour · M = Monthly RSI (sob info)</i>"]
    body = []
    for h in hits:
        sec = _sector_label(h["symbol"])
        sec = f" <i>({sec})</i>" if sec else ""
        fno = " · F&amp;O" if h.get("is_fno") else ""
        chg = f" ({h['chg']:+.2f}%)" if h.get("chg") is not None else ""
        streak = f" · 🔻 {h['streak']} din" if h.get("streak", 0) > 1 else ""
        body.append(f"🔻 <b>{h['symbol']}</b>{sec}{fno}  📈 <a href=\"{h['chart_link']}\">Chart</a> · 📊 <a href=\"{h['screener_link']}\">Screener</a>")
        body.append(f"     {_p(h['price'])}{chg}\n     RSI: D <b>{_rsi_txt(h['d_rsi'])}</b> · 1H {_rsi_txt(h.get('h_rsi'))} · M {_rsi_txt(h.get('m_rsi'))}{streak}")
    _post_html_chunks(head, body, "oversold")


def send_oversold_eod_report(results, now_ist):
    """Day-end: how each morning oversold stock moved since the alert (long/bounce view)."""
    day_txt = now_ist.strftime("%d %b")
    lim = getattr(config, "OVERSOLD_DAILY_RSI_MAX", 30)
    ok = [r for r in results if r.get("pnl") is not None]
    head = [f"📋 <b>OVERSOLD PERFORMANCE</b> — {day_txt}  ({len(results)} stocks)"]
    if ok:
        w = sum(1 for r in ok if r["pnl"] > 0)
        avg = sum(r["pnl"] for r in ok) / len(ok)
        best = max(ok, key=lambda r: r["pnl"])
        worst = min(ok, key=lambda r: r["pnl"])
        head.append(f"🎯 Bounce: {w}/{len(ok)} ✅ ({w / len(ok) * 100:.0f}%) · ❌ {len(ok) - w} · avg {avg:+.2f}%")
        if len(ok) > 1:
            head.append(f"🏆 {best['symbol']} {best['pnl']:+.2f}%  ·  🔻 {worst['symbol']} {worst['pnl']:+.2f}%")
    head.append(f"<i>Daily RSI &lt; {lim} · morning alert price → close · daam barle ✅</i>")
    body = []
    for r in sorted(results, key=lambda r: (r.get("pnl") is None, -(r.get("pnl") or 0))):
        sec = _sector_label(r["symbol"])
        sec = f" <i>({sec})</i>" if sec else ""
        hhmm = str(r["time"])[11:16]
        if r.get("pnl") is None:
            body.append(f"⚪ <b>{r['symbol']}</b>{sec}{_chart_a(r['symbol'])} {hhmm} @ {_p(r['price'])} · data nei")
            continue
        icon = "✅" if r["pnl"] > 0 else "❌"
        dchg = f" · day {r['day_chg']:+.2f}%" if r.get("day_chg") is not None else ""
        body.append(f"{icon} <b>{r['symbol']}</b>{sec}{_chart_a(r['symbol'])} {hhmm}\n"
                    f"     {_p(r['price'])} → {_p(r['last'])} (<b>{r['pnl']:+.2f}%</b>) · max +{r['best']:.1f}% · dd {r['worst']:.1f}%{dchg}\n"
                    f"     RSI D {_rsi_txt(r.get('d_rsi'))} · 1H {_rsi_txt(r.get('h_rsi'))} · M {_rsi_txt(r.get('m_rsi'))}")
    _post_html_chunks(head, body, "oversold_eod")


def send_alert_stats_report(rows, now_ist):
    """Win-rate tables over every stored alert that has a day-end outcome (target / stop / none)."""
    tg, sp = getattr(config, "EOD_TARGET_PCT", 0.5), getattr(config, "EOD_STOP_PCT", 0.5)
    if not rows:
        _post_html_chunks([f"📊 <b>ALERT STATS</b> — {now_ist.strftime('%d %b')}", "Ekhono kono alert er result jomeni."], [], "alert_stats")
        return
    days = sorted({r["_day"] for r in rows})

    def _tbucket(r):
        hhmm = str(r.get("time"))[11:16]
        for lim, name in (("10:30", "09:45-10:30"), ("12:00", "10:30-12:00"), ("14:00", "12:00-14:00")):
            if hhmm < lim:
                return name
        return "14:00 por"

    def _score(r):
        if str(r.get("type", "")).startswith("ORB") or r.get("type") in ("BB", "MOVE15"):
            return "score nei"
        try:
            p, tt = str(r.get("score")).split("/")
            return f"{int(p)}/{int(tt)} point"
        except Exception:
            return "?"

    def _market(r):
        t, d = r.get("nifty"), r.get("direction")
        if t in (None, ""):
            return "Nifty data nei"
        if t == "FLAT":
            return "Nifty flat"
        return "market er sathe" if (t == "UP") == (d == "BULLISH") else "market er biruddhe"

    groups = [
        ("Alert type", lambda r: {"ORB15": "ORB 15-min", "ORB30": "ORB 30-min", "ORB60": "ORB 1-hour", "BB": "Bollinger", "MOVE15": "1st 15-min 2% move"}.get(r.get("type"), "MACD 15-min")),
        ("Direction", lambda r: "🟢 Bullish" if r.get("direction") == "BULLISH" else "🔴 Bearish"),
        ("Shomoy", _tbucket),
        ("Score", _score),
        ("Nifty trend", _market),
        ("F&O / Cash", lambda r: "F&O" if r.get("fno") else "Cash"),
        ("Day streak", lambda r: "Day 1" if int(r.get("day") or 1) <= 1 else "Day 2+"),
    ]

    def _line(name, rs):
        n = len(rs)
        t = sum(1 for r in rs if r["outcome"] == "TARGET")
        s = sum(1 for r in rs if r["outcome"] == "STOP")
        avg = sum(r["pnl"] for r in rs) / n
        flag = "  ⚠️ kom data" if n < 8 else ""
        return f"   {name}: {n} ta · 🎯 {t / n * 100:.0f}% · 🛑 {s / n * 100:.0f}% · avg {avg:+.2f}%{flag}"

    nt = sum(1 for r in rows if r["outcome"] == "TARGET")
    ns = sum(1 for r in rows if r["outcome"] == "STOP")
    head = [f"📊 <b>ALERT STATS</b> — {len(days)} din ({days[0][5:]} → {days[-1][5:]}), {len(rows)} alert",
            f"🎯 +{tg:g}% age: {nt} ({nt / len(rows) * 100:.0f}%)  ·  🛑 -{sp:g}% age: {ns} ({ns / len(rows) * 100:.0f}%)  ·  avg {sum(r['pnl'] for r in rows) / len(rows):+.2f}%",
            "<i>🎯 beshi, 🛑 kom hole sei group bhalo. 8 er kom alert hole bharosha kom.</i>"]
    body = []
    for title, fn in groups:
        buckets = {}
        for r in rows:
            buckets.setdefault(fn(r), []).append(r)
        body.append("")
        body.append(f"<b>{title}</b>")
        for name in sorted(buckets):
            body.append(_line(name, buckets[name]))
    sec = {}
    for r in rows:
        if r.get("sector"):
            sec.setdefault(r["sector"], []).append(r)
    top = sorted(((k, v) for k, v in sec.items() if len(v) >= 3), key=lambda kv: -sum(1 for r in kv[1] if r["outcome"] == "TARGET") / len(kv[1]))
    if top:
        body.append("")
        body.append("<b>Sector (3+ alert)</b>")
        for k, v in top[:8]:
            body.append(_line(k, v))
    _post_html_chunks(head, body, "alert_stats")


def send_ema_cross_report(crosses, now_ist, period_label="Fresh Cross"):
    """
    RE-ADDED (was missing from this checkout — see chat) — the
    standalone "EMA50/200 (Golden/Death Cross) + Delivery%" report.
    ONE message covering every symbol with a fresh cross (see main.py's
    build_todays_ema_cross_list / build_todays_ema_cross_list_evening
    for exactly what "fresh" means for each). Always sends something,
    even when the list is empty, so a scheduled run never looks like it
    might have silently failed.

    Each entry now also links to its Chart and Quarterly Results
    (added, per request — "Etet chart link ar result add kore dao"),
    using "chart_link"/"screener_link" if the caller set them
    (main.py's build_todays_ema_cross_list(_evening) does), else
    falling back to plain symbol text with no link.

    period_label (added, per request — "sokale gotokal, bikale aajker
    cross chai") distinguishes the morning run (reports crosses on the
    most recent COMPLETED daily candle — i.e. yesterday's close, since
    today's candle doesn't exist yet at market open) from the evening
    run (reports crosses specifically on TODAY's own daily candle, only
    if Upstox has already finalized it by send time — see
    build_todays_ema_cross_list_evening's docstring for why that's not
    always guaranteed). Defaults to the generic "Fresh Cross" for
    backward compatibility with any other caller.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", crosses)
        return

    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")

    if not crosses:
        text = (
            f"📊 <b>EMA50/200 Cross Report — {period_label}</b> — {date_str} {time_str}\n"
            f"No fresh Golden/Death Cross ({period_label.lower()})."
        )
    else:
        lines = [f"📊 <b>EMA50/200 Cross Report — {period_label}</b> — {date_str} {time_str}\n"]
        golden = [c for c in crosses if c["bias"] == "BULLISH"]
        death = [c for c in crosses if c["bias"] == "BEARISH"]

        def _links_suffix(c):
            parts = []
            chart_link = c.get("chart_link")
            screener_link = c.get("screener_link")
            if chart_link:
                parts.append(f"<a href=\"{chart_link}\">{_chart_app_label(chart_link)}</a>")
            if screener_link:
                parts.append(f"<a href=\"{screener_link}\">Results</a>")
            return f" · {' · '.join(parts)}" if parts else ""

        if golden:
            lines.append("🟢 <b>Golden Cross</b> (EMA50 crossed above EMA200):")
            for c in golden:
                deliv = f"{c['delivery_pct']:.1f}%" if c["delivery_pct"] is not None else "N/A"
                lines.append(
                    f"  • <b>{c['symbol']}</b> — EMA50 {c['ema50']} / EMA200 {c['ema200']} "
                    f"| Delivery: {deliv} | {c['cross_date']}{_links_suffix(c)}"
                )
            lines.append("")

        if death:
            lines.append("🔴 <b>Death Cross</b> (EMA50 crossed below EMA200):")
            for c in death:
                deliv = f"{c['delivery_pct']:.1f}%" if c["delivery_pct"] is not None else "N/A"
                lines.append(
                    f"  • <b>{c['symbol']}</b> — EMA50 {c['ema50']} / EMA200 {c['ema200']} "
                    f"| Delivery: {deliv} | {c['cross_date']}{_links_suffix(c)}"
                )

        text = "\n".join(lines).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (ema_cross_report):", e)


def _send_15min_alert(signal):
    """
    UNUSED as of 2026-08-14 (no longer called by send_alert — see the
    NOTE at the top of send_alert). Kept only in case
    strategy.check_signals_15min is ever reintroduced for a genuine
    standalone-minimal alert. Was the standalone 15-min COMMODITY
    crossover alert style (GOLD/SILVER/CRUDEOIL etc.) — pure EMA9/EMA20
    cross, no trend/trade-plan/PCR/pivot/VWAP blocks.
    """
    direction = signal["direction"]
    arrow = "🟢⬆️" if direction == "BULLISH" else "🔴⬇️"

    candle_time = signal["candle_time"]
    date_part, time_part = str(candle_time).split(" ")[0], str(candle_time).split(" ")[1][:5]

    volume = signal["volume"]
    volume_str = f"{volume:,}"

    vol_change = signal.get("vol_change_pct")
    if vol_change is None:
        vol_note = ""
    elif vol_change > 0:
        vol_note = " (Higher than previous ⬆️)"
    elif vol_change < 0:
        vol_note = " (Lower than previous ⬇️)"
    else:
        vol_note = " (Same as previous)"

    text = (
        f"{arrow} {signal['symbol']} — 15-MIN EMA {direction} crossover\n"
        f"Timeframe: 15-min | {date_part} {time_part}\n"
        f"Close: {signal['close']}\n"
        f"EMA9: {signal['ema_fast']}  EMA20: {signal['ema_slow']}\n"
        f"RSI(14): {signal.get('rsi', 'N/A')}\n"
        f"Volume: {volume_str}{vol_note}\n"
        f"Crossing Candle: {signal.get('cross_candle_pattern', 'N/A')}\n"
        f"Previous Candle: {signal.get('prev_candle_pattern', 'N/A')}"
    )

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (15-min):", e)


def send_breakout_alert(signal):
    """
    Breakout scan alert (added 2026-08-18) — sent by
    main.run_breakout_scan when a stock passes all 12 conditions of
    strategy.check_breakout_scan (Row 2/Market Cap omitted, see chat).
    Chart link always opens on the 15-min interval, same convention as
    send_alert (see build_chart_link in main.py). Link preview
    disabled, same as send_alert.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signal)
        return

    symbol = signal["symbol"]
    chart_link = signal.get("chart_link")
    chart_line = f"📈 <a href=\"{chart_link}\">Open Chart ({_chart_app_label(chart_link)})</a>\n" if chart_link else ""

    text = (
        f"🚀 <b>{symbol}</b> — Breakout Scan match\n"
        f"{chart_line}"
        f"Date: {signal['date']}\n"
        f"Close: {signal['close']}\n"
        f"Volume: {signal['volume']:,}\n"
        f"Turnover: ₹{signal['turnover_cr']:,.1f} Cr\n"
        f"SMA50: {signal['sma50']}  |  SMA200: {signal['sma200']}\n"
        f"RSI(14): {signal['rsi']}\n"
        f"52-week High: {signal['high_250d']} (Close is {signal['pct_of_52w_high']}% of it)\n"
        f"20-day High: {signal['high_20d']} (today's close broke above it)\n"
        f"10-day range: {signal['tight_base_range_pct']}% of close (tight base)\n"
        f"ATR(14): {signal['atr']} ({signal['atr_pct']}% of close)\n"
        f"VWAP: {signal['vwap']} (Close above)\n"
    )

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (breakout scan):", e)


def send_consolidation_breakout_alert(signal):
    """
    SUPERSEDED (per request — "je single alert ache ota summary kore
    dao") by send_consolidation_breakout_summary below, which batches
    every stock from one scan run into ONE message instead of one
    message per stock. Kept here unused (rather than deleted) in case
    anything else still wants a single-signal send.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signal)
        return

    symbol = signal["symbol"]
    direction = signal["direction"]
    arrow = "🟢⬆️" if direction == "BULLISH" else "🔴⬇️"
    break_label = "above" if direction == "BULLISH" else "below"

    chart_link = signal.get("chart_link")
    chart_line = f"📈 <a href=\"{chart_link}\">Open Chart ({_chart_app_label(chart_link)})</a>\n" if chart_link else ""

    text = (
        f"{arrow} <b>{symbol}</b> — Consolidation Breakout ({direction})\n"
        f"{chart_line}"
        f"Date: {signal['date']}\n"
        f"Close: {signal['close']} — broke {break_label} the {signal['lookback_days']}-day range\n"
        f"Range: {signal['range_low']} – {signal['range_high']} ({signal['range_pct']}% of close)\n"
        f"Volume: {signal['volume']:,} ({signal['volume_multiple']}x the {signal['lookback_days']}-day avg of {signal['avg_volume']:,})\n"
        f"Turnover: ₹{signal['turnover_cr']:,.1f} Cr\n"
    ).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (consolidation breakout):", e)


def send_consolidation_breakout_summary(signals, now_ist):
    """
    Consolidation Breakout — SUMMARY (added, per request — "je single
    alert ache ota summary kore dao jate eksonge onek stock ase").
    Batches every stock that broke out this run into ONE message,
    grouped by direction (Bullish first, then Bearish, numbered
    within each group), same overall shape as send_daily_score_report
    above — instead of send_consolidation_breakout_alert's one-message
    -per-stock.

    Used by BOTH the once/day standalone scan
    (main.run_consolidation_breakout_scan) and the live intraday
    variant inside run_fo_scan / run_nifty500_scan — `signals` is
    whatever that caller collected during its own run (already in the
    exact dict shape strategy.check_consolidation_breakout_scan /
    check_consolidation_breakout_live return, each with "chart_link"
    added by the caller).

    Sends nothing if `signals` is empty (unlike send_opening_bias_report
    /send_ema_cross_report's "always send something" — a scan run with
    zero breakouts is the overwhelmingly common case for this alert,
    so a message every single cycle would be pure noise).
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signals)
        return
    if not signals:
        return

    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")

    bullish = [s for s in signals if s["direction"] == "BULLISH"]
    bearish = [s for s in signals if s["direction"] == "BEARISH"]

    lines = [f"🎯 <b>Consolidation Breakout</b> — {date_str} {time_str}\n"]

    def _format_group(group, icon, break_label):
        for i, s in enumerate(group, start=1):
            chart_link = s.get("chart_link")
            symbol_part = f"<a href=\"{chart_link}\">{s['symbol']}</a>" if chart_link else s["symbol"]
            lines.append(
                f"{i}. <b>{symbol_part}</b> — Close {s['close']}, broke {break_label} "
                f"{s['range_low']}–{s['range_high']} ({s['range_pct']}% range), "
                f"Vol {s['volume_multiple']}x avg"
            )

    if bullish:
        lines.append(f"🟢⬆️ <b>Bullish</b> ({len(bullish)}):")
        _format_group(bullish, "🟢⬆️", "above")
        lines.append("")

    if bearish:
        lines.append(f"🔴⬇️ <b>Bearish</b> ({len(bearish)}):")
        _format_group(bearish, "🔴⬇️", "below")
        lines.append("")

    text = "\n".join(lines).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (consolidation breakout summary):", e)


def send_swing_entry_summary(signals, now_ist):
    """
    Swing-Trade Entry Confluence Score — SUMMARY (added, per request —
    "ekta perfect swing trade er alert ready kore dao... sob combine
    kore ekta confluence score"). NOT financial advice — this message
    reports a mechanical, rules-based technical screener; entry/stop/
    target are arithmetic outputs of strategy.check_swing_entry_scan's
    rules, not a recommendation to actually place the trade. Batches
    every stock that qualified this run into ONE message, same
    batched-summary shape as send_consolidation_breakout_summary
    above.

    `signals` is whatever main.run_swing_entry_scan collected this
    run — dicts shaped like strategy.check_swing_entry_scan's return
    value, each with "chart_link" added by the caller.

    Sends nothing if `signals` is empty.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signals)
        return
    if not signals:
        return

    date_str = now_ist.strftime("%Y-%m-%d")

    lines = [
        f"🎯 <b>Swing Entry — Confluence Score</b> (as of {date_str})",
        f"{len(signals)} stock(s) crossed into a qualifying setup today:",
        "<i>Not financial advice — a rules-based screener, not a recommendation.</i>\n",
    ]

    for i, s in enumerate(signals, start=1):
        chart_link = s.get("chart_link")
        symbol_part = f"<a href=\"{chart_link}\">{s['symbol']}</a>" if chart_link else s["symbol"]
        c = s["components"]
        lines.append(
            f"{i}. <b>{symbol_part}</b> — Score {s['score']}/10 ({s['label']})\n"
            f"   Entry {s['entry']} | Stop {s['stop']} | Target {s['target']} "
            f"(R:R 1:{s['rr_ratio']:g}, risk ₹{s['risk_per_share']}/share)\n"
            f"   Trend {c['trend']} · Momentum {c['momentum']} · Pullback {c['pullback']} "
            f"· Volume {c['volume']} · Structure {c['structure']}"
        )

    text = "\n".join(lines).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (swing entry summary):", e)


def send_trendline_alert(signal):
    """
    Standalone Trendline Break alert (added, per request) — sent by
    main.run_trendline_scan whenever strategy.check_trendline_scan
    finds a break on the LATEST closed candle, completely independent
    of the EMA cross alert (send_alert above) — no EMA cross needs to
    have happened. Runs in the same scan cycle as the EMA cross scan
    (same fetch, same cadence), just checked and sent separately —
    see run_trendline_scan for exactly when this fires.
    """
    if not getattr(config, "ENABLE_TRENDLINE_ALERTS", True):
        # Master switch off — trendline break alerts disabled (too
        # noisy). See config.ENABLE_TRENDLINE_ALERTS.
        return

    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signal)
        return

    direction = signal["direction"]
    arrow = "🟢⬆️" if direction == "BULLISH" else "🔴⬇️"
    line_type_label = "Resistance" if signal["line_type"] == "RESISTANCE" else "Support"

    candle_time = signal["candle_time"]
    date_part, time_part = str(candle_time).split(" ")[0], str(candle_time).split(" ")[1][:5]

    chart_link = signal.get("chart_link")
    chart_line = f"📈 <a href=\"{chart_link}\">Open Chart ({_chart_app_label(chart_link)})</a>\n" if chart_link else ""

    p1, p2 = signal["point1"], signal["point2"]
    p1_time = str(p1["time"]).split(" ")[0] + " " + str(p1["time"]).split(" ")[1][:5]
    p2_time = str(p2["time"]).split(" ")[0] + " " + str(p2["time"]).split(" ")[1][:5]

    text = (
        f"{arrow} <b>{signal['symbol']}</b> — Trendline Break ({line_type_label}, {direction})\n"
        f"{chart_line}"
        f"{date_part} {time_part} | Close: {signal['close']}\n"
        f"Line value at break: {signal['line_value']}\n"
        f"Trendline: {p1['price']} ({p1_time}) → {p2['price']} ({p2_time}) "
        f"— {signal['candles_in_trend']} candles\n"
    ).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (trendline break):", e)


def send_liquidity_sweep_alert(signal):
    """
    Standalone Liquidity Sweep alert (added, per request, 2026-09-05)
    — sent whenever strategy.check_liquidity_sweep_scan finds a swept-
    and-reversed level on the LATEST closed candle, completely
    independent of the MACD-cross alert (send_alert above) and the
    Trendline Break alert — no MACD cross or trendline break needs to
    have happened. Runs in the same scan cycle (same fetch, same
    cadence) as the other alerts, just checked and sent separately.
    """
    if not getattr(config, "ENABLE_LIQUIDITY_SWEEP_ALERTS", True):
        return

    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signal)
        return

    direction = signal["direction"]
    arrow = "🟢⬆️" if direction == "BULLISH" else "🔴⬇️"
    side_label = "Low swept" if direction == "BULLISH" else "High swept"

    candle_time = signal["candle_time"]
    date_part, time_part = str(candle_time).split(" ")[0], str(candle_time).split(" ")[1][:5]

    chart_link = signal.get("chart_link")
    chart_line = f"📈 <a href=\"{chart_link}\">Open Chart ({_chart_app_label(chart_link)})</a>\n" if chart_link else ""

    levels_line = "\n".join(f"• {lvl}" for lvl in signal["levels_swept"])

    text = (
        f"{arrow} <b>{signal['symbol']}</b> — Liquidity Sweep ({side_label}, {direction})\n"
        f"{chart_line}"
        f"{date_part} {time_part} | Close: {signal['close']} (H: {signal['high']} / L: {signal['low']})\n"
        f"Level(s) swept:\n{levels_line}\n"
    ).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (liquidity sweep):", e)


def send_ma_envelope_alert(signal):
    """
    Standalone Moving Average Envelope alert (added, per request,
    2026-09-09) — sent whenever strategy.check_ma_envelope finds
    today's session high/low touching or breaking the +/-pct% band
    around the daily EMA200, completely independent of the MACD-cross,
    Trendline Break, and Liquidity Sweep alerts.
    """
    if not getattr(config, "ENABLE_MA_ENVELOPE_ALERTS", True):
        return

    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", signal)
        return

    direction = signal["direction"]
    arrow = "🔴⬇️" if direction == "BEARISH" else "🟢⬆️"
    side_label = "Upper band" if direction == "BEARISH" else "Lower band"

    candle_time = signal["candle_time"]
    date_part, time_part = str(candle_time).split(" ")[0], str(candle_time).split(" ")[1][:5]

    chart_link = signal.get("chart_link")
    chart_line = f"📈 <a href=\"{chart_link}\">Open Chart ({_chart_app_label(chart_link)})</a>\n" if chart_link else ""

    text = (
        f"{arrow} <b>{signal['symbol']}</b> — MA Envelope {side_label} touched ({direction})\n"
        f"{chart_line}"
        f"{date_part} {time_part} | Close: {signal['close']} (H: {signal['high']} / L: {signal['low']})\n"
        f"EMA200 (daily): {signal['ema200']} | Band (±{signal['pct']}%): {signal['band']}\n"
    ).rstrip()

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (MA envelope):", e)


def send_daily_score_report(hits, now_ist):
    """
    "Perfect Daily Score" report (added, per request — "sob F&O stock
    er Daily Score ekshathe ekta message-e, 8/8 hole") — ONE combined
    message listing every stock whose Daily Score is currently at/above
    config.DAILY_SCORE_REPORT_MIN_SCORE, instead of a separate message
    per stock.

    EXPANDED (per request, 2026-08-28) — now covers CASH (pure Nifty
    500, non-F&O) stocks too, not just F&O. See main.py's run() for
    exactly when this gets called — run_fo_scan collects the F&O-
    tagged half, run_nifty500_scan collects the CASH-tagged half
    (that scan already skips anything F&O-eligible, so there's no
    overlap), the two lists are combined and sent together only when
    the qualifying SET has changed since last sent, so a stock sitting
    at 8/8 for hours doesn't repeat this every scan cycle.

    `hits` is a list of dicts from strategy.compute_daily_score_scan,
    each with an added "is_fno" bool (added, per request — True for
    F&O-eligible, False for cash-only) and "chart_link", already
    sorted by main.py (highest score first, then FNO before CASH,
    then alphabetically).
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", hits)
        return
    if not hits:
        return

    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")

    lines = [f"🏆 <b>Perfect Daily Score — F&O + CASH</b> ({date_str} {time_str})\n"]
    for i, h in enumerate(hits, start=1):
        # Chart link (added, per request) — same TradingView 15-min
        # deep link every other alert type already shows, appended
        # after the symbol name as a tappable "Chart" link. Omitted
        # gracefully if an older hits dict doesn't have it set.
        chart_link = h.get("chart_link")
        chart_part = f" — <a href=\"{chart_link}\">Chart</a>" if chart_link else ""
        # FNO/CASH tag (added, per request, 2026-08-28) — defaults to
        # FNO for any older hits dict that doesn't have is_fno set yet.
        tag = "FNO" if h.get("is_fno", True) else "CASH"
        lines.append(f"{i}. <b>{h['symbol']}</b> [{tag}]{chart_part} — {h['label']} — Close: {h['close']}")

    text = "\n".join(lines)

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (daily score report):", e)


def _bulk_deal_chart_link(symbol):
    """
    Chart link for a bulk/block-deal symbol — Groww first (via
    groww_links, which has no dependency on main.py so there is no
    circular import), TradingView only if Groww has nothing for it.
    """
    try:
        import groww_links
        url = groww_links.get_url(symbol)
        if url:
            return url
    except Exception:
        pass
    tv_symbol = config.TRADINGVIEW_SYMBOL_OVERRIDES.get(symbol, f"NSE:{symbol}")
    return f"https://www.tradingview.com/chart/?symbol={tv_symbol}&interval=15"


def send_mode_failure_notice(mode, error, now_ist):
    """
    ADDED (per request, 2026-08-30 — "ema cross report run korlam,
    kichu ashe ni") — a short Telegram warning sent when a standalone
    report SCAN_MODE (ema_cross_report, ema_cross_report_evening,
    opening_bias_report, breakout_scan, consolidation_breakout_scan)
    crashes with an unhandled exception. Before this, main.py's run()
    called these with no try/except at all, so a crash (e.g. NSE fetch
    blocked, Upstox token issue, a bad symbol) meant the process just
    died — no Telegram message, nothing — and the run looked like it
    silently did nothing rather than actually failing. This makes a
    silent crash visible instead: you at least get told WHICH mode
    failed and WHY, instead of just... nothing showing up.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print(f"Telegram not configured, skipping failure notice for {mode}:", error)
        return

    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")
    text = (
        f"⚠️ <b>Scan failed</b> — {date_str} {time_str}\n"
        f"Mode: <code>{mode}</code>\n"
        f"Error: {error}"
    )

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print(f"Telegram send failed (mode failure notice for {mode}):", e)


def send_top_movers_report(gainers, losers, now_ist, gainer_links=None, loser_links=None):
    """
    ADDED (per request, 2026-08-31 — "arek ta alert dao top gainer
    looser in 1st 1 minit") — SCAN_MODE=top_movers_1min entry point
    (see main.py's run_top_movers_1min / build_todays_top_movers_1min).

    gainers/losers: lists of {symbol, close, prev_close, pct} — already
    sorted and trimmed to config.TOP_MOVERS_COUNT by the caller.
    gainer_links/loser_links: optional {symbol: chart_url} for the
    TradingView chart link on each row.

    Always sends something (even a "no data" message) — same
    always-report principle as send_ema_cross_report /
    send_opening_bias_report, so a quiet run is visibly "checked,
    nothing to show" rather than indistinguishable from a crash.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send: top movers report")
        return

    gainer_links = gainer_links or {}
    loser_links = loser_links or {}
    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")

    def _format_row(i, m, links):
        chart_link = links.get(m["symbol"])
        name = f"<a href=\"{chart_link}\">{m['symbol']}</a>" if chart_link else f"<b>{m['symbol']}</b>"
        sign = "+" if m["pct"] >= 0 else ""
        return f"{i}. {name} — {sign}{m['pct']:.2f}% (Close: {m['close']} vs Prev: {m['prev_close']})"

    lines = [f"🚀🐌 <b>Top Gainers/Losers — 1st 1-min</b> — {date_str} {time_str}\n"]

    if gainers:
        lines.append("📈 <b>Top Gainers:</b>")
        lines.extend(_format_row(i, m, gainer_links) for i, m in enumerate(gainers, start=1))
    else:
        lines.append("📈 Top Gainers: none")

    lines.append("")

    if losers:
        lines.append("📉 <b>Top Losers:</b>")
        lines.extend(_format_row(i, m, loser_links) for i, m in enumerate(losers, start=1))
    else:
        lines.append("📉 Top Losers: none")

    text = "\n".join(lines)

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (top movers report):", e)


def send_bulk_deal_summary(deals, now_ist):
    """
    Standalone Bulk/Block Deal alert — SUMMARY (CHANGED, per request,
    2026-08-30 — "erokom na, ekta message e ei sob stock cover koro"),
    then GROUPED BY SYMBOL (CHANGED again, per request — "same stock ek
    bar thakbe, tap korle list berobe, chart link thakbe").

    Was previously one line PER deal, so the same symbol (e.g. AASTHA)
    repeated once per deal it had. Now every symbol appears exactly
    ONCE as a single collapsed header line (icon + name + chart link +
    deal count); tapping that line expands a Telegram "expandable
    blockquote" (<blockquote expandable>, HTML parse mode) showing that
    symbol's individual deals underneath, collapsed by default so a
    237-deal run doesn't turn into a huge wall of text.

    `deals` is a list of dicts from bulk_block_data.get_all_recent_
    deals: {type, date, symbol, security_name, client, buy_sell,
    quantity, price} — already sorted oldest-first by the caller.

    Symbol groups are ordered BUY-only first, then SELL-only, then
    mixed/other — alphabetically by symbol within each group (same
    "buy before sell" precedent as the old per-deal layout, just
    applied to symbol groups instead of individual deals now).

    Telegram caps a single message at 4096 characters. Each symbol's
    full block (header + its expandable blockquote) is kept atomic —
    never split across two messages, since a blockquote tag split mid-
    way would break the HTML — so packing is done per-block, not
    per-line. Sends nothing if `deals` is empty.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", deals)
        return
    if not deals:
        return

    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")

    # ---- Group deals by symbol (preserve each group's own oldest-
    # first deal order, same as the caller's overall sort) ----
    groups = {}
    for d in deals:
        groups.setdefault(d["symbol"], []).append(d)

    def _group_direction(group_deals):
        sides = {d.get("buy_sell") for d in group_deals}
        if sides == {"BUY"}:
            return "BUY"
        if sides == {"SELL"}:
            return "SELL"
        return "MIXED"

    def _format_deal_line(i, deal):
        buy_sell = deal.get("buy_sell", "")
        arrow = "🟢⬆️" if buy_sell == "BUY" else "🔴⬇️" if buy_sell == "SELL" else "⚪"
        deal_type = deal.get("type", "Bulk")
        type_icon = "📦" if deal_type == "Bulk" else "🧱"
        quantity = deal.get("quantity") or "N/A"
        price = deal.get("price") or "N/A"
        client = deal.get("client") or "N/A"
        return (
            f"{i}. {arrow} {type_icon} {deal_type} ({buy_sell or 'N/A'})\n"
            f"   {deal.get('date', 'N/A')} | {client} | Qty {quantity} | ₹{price}"
        )

    def _format_symbol_block(symbol, group_deals):
        direction = _group_direction(group_deals)
        header_icon = {"BUY": "🟢⬆️", "SELL": "🔴⬇️", "MIXED": "🟡🔁"}[direction]
        chart_link = _bulk_deal_chart_link(symbol)
        n = len(group_deals)
        deal_word = "deal" if n == 1 else "deals"
        header_line = (
            f"{header_icon} <b>{symbol}</b> — "
            f"<a href=\"{chart_link}\">Chart</a> ({n} {deal_word})"
        )
        detail_lines = "\n".join(
            _format_deal_line(i, d) for i, d in enumerate(group_deals, start=1)
        )
        return f"{header_line}\n<blockquote expandable>{detail_lines}</blockquote>"

    # Order: BUY-only groups, then SELL-only, then mixed — alphabetical
    # by symbol within each bucket.
    symbols_sorted = sorted(
        groups.keys(),
        key=lambda s: (
            {"BUY": 0, "SELL": 1, "MIXED": 2}[_group_direction(groups[s])],
            s,
        ),
    )

    blocks = [_format_symbol_block(sym, groups[sym]) for sym in symbols_sorted]

    header = (
        f"📦🧱 <b>Bulk/Block Deals</b> — {date_str} {time_str} "
        f"({len(deals)} new, {len(groups)} stocks)\n"
    )

    # Chunk into <=4096-char messages, packing whole symbol BLOCKS
    # (never splitting a block's own header+blockquote across two
    # messages).
    MAX_LEN = 4000  # a little headroom under Telegram's 4096 cap
    chunks = []
    current = header
    for block in blocks:
        candidate = current + block + "\n\n"
        if len(candidate) > MAX_LEN and current != header:
            chunks.append(current.rstrip())
            current = header + block + "\n\n"
        else:
            current = candidate
    if current.strip():
        chunks.append(current.rstrip())

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    for text in chunks:
        try:
            r = requests.post(url, data={
                "chat_id": config.TELEGRAM_CHAT_ID,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }, timeout=15)
            r.raise_for_status()
        except Exception as e:
            print("Telegram send failed (bulk/block deal summary):", e)


def send_bulk_deal_alert(deal):
    """
    Standalone Bulk/Block Deal alert (added, per request — NSE Bulk
    Deals page screenshot, "aro ekta alert chai"). Sent by
    bulk_block_data.check_and_alert whenever a NEW deal shows up in
    NSE's bulk.csv/block.csv archive snapshot — market-wide, every
    symbol, same as the NSE page itself, NOT limited to the F&O/Nifty
    500 watchlist the rest of this bot scans. `deal` is one dict from
    bulk_block_data.get_all_recent_deals: {type, date, symbol,
    security_name, client, buy_sell, quantity, price}.
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", deal)
        return

    buy_sell = deal.get("buy_sell", "")
    if buy_sell == "BUY":
        arrow = "🟢⬆️"
    elif buy_sell == "SELL":
        arrow = "🔴⬇️"
    else:
        arrow = "⚪"

    deal_type = deal.get("type", "Bulk")
    type_icon = "📦" if deal_type == "Bulk" else "🧱"

    security_name = deal.get("security_name")
    name_line = f"{security_name}\n" if security_name else ""

    quantity = deal.get("quantity") or "N/A"
    price = deal.get("price") or "N/A"
    client = deal.get("client") or "N/A"

    text = (
        f"{arrow} <b>{deal['symbol']}</b> — {type_icon} {deal_type} Deal ({buy_sell or 'N/A'})\n"
        f"{name_line}"
        f"Date: {deal.get('date', 'N/A')}\n"
        f"Client: {client}\n"
        f"Quantity: {quantity}\n"
        f"Price: {price}"
    )

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (bulk/block deal):", e)


def send_trading_score_summary(hits, now_ist):
    """
    Trading Score Summary (added, per request — "trading score
    good/strong hole eksathe stock summary dao with chart") — ONE
    combined message listing every stock whose individual EMA-cross
    alert went out THIS run (already passed both the EMA-cross gate
    and the Trading Score GOOD/STRONG gate — see
    strategy.passes_alert_gate). Sent IN ADDITION to each symbol's own
    detailed alert, as a quick-glance roll-up — not a replacement.

    `hits` is a list of dicts from main.py's run(): {symbol, direction,
    trading_score, chart_link, is_fno}, already sorted (highest score
    first, then FNO before CASH, then alphabetically).
    """
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping send:", hits)
        return
    if not hits:
        return

    date_str = now_ist.strftime("%Y-%m-%d")
    time_str = now_ist.strftime("%H:%M")

    lines = [f"🏆 <b>Trading Score Summary — GOOD/STRONG</b> ({date_str} {time_str})\n"]
    for i, h in enumerate(hits, start=1):
        direction = h.get("direction", "")
        arrow = "🟢⬆️" if direction == "BULLISH" else "🔴⬇️" if direction == "BEARISH" else "⚪"
        tag = "FNO" if h.get("is_fno", True) else "CASH"
        ts = h.get("trading_score") or {}
        score_part = f"{ts.get('label', 'N/A')} ({ts.get('score', 'N/A')}/10)"
        chart_link = h.get("chart_link")
        chart_part = f" — <a href=\"{chart_link}\">Chart</a>" if chart_link else ""
        lines.append(f"{i}. {arrow} <b>{h['symbol']}</b> [{tag}]{chart_part} — {score_part}")

    text = "\n".join(lines)

    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={
            "chat_id": config.TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print("Telegram send failed (trading score summary):", e)


def send_text_report(text):
    """2026-12-16: plain HTML text message to the alert chat (used for the no-alert summary report). Never raises."""
    if not config.TELEGRAM_BOT_TOKEN or not config.TELEGRAM_CHAT_ID:
        print("Telegram not configured, skipping text report:", text[:200])
        return
    url = f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage"
    try:
        r = requests.post(url, data={"chat_id": config.TELEGRAM_CHAT_ID, "text": text[:3900], "parse_mode": "HTML",
                                     "disable_web_page_preview": "true"}, timeout=20)
        r.raise_for_status()
    except Exception as e:
        print(f"send_text_report failed: {e}")
