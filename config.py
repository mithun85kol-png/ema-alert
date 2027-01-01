"""
Central config for the EMA 9/20 alert bot.

Fill in UPSTOX_ACCESS_TOKEN (or Analytics Token, as you were using before)
and TELEGRAM values as environment variables / GitHub Secrets:
  UPSTOX_ACCESS_TOKEN
  TELEGRAM_BOT_TOKEN
  TELEGRAM_CHAT_ID
"""

import os

# ---------- Auth ----------
UPSTOX_ACCESS_TOKEN = os.getenv("UPSTOX_ACCESS_TOKEN", "")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# ---------- Timeframe ----------
CANDLE_INTERVAL = "3minute"   # Upstox intraday candle unit
LOOKBACK_CANDLES = 60         # enough history for EMA20 + RSI14 + volume avg to warm up

# ---------- Fetching (Step 1: ~50 F&O stocks/index/commodity scan) ----------
# Raised 15 -> 30. This scan only covers ~50 instruments so it was never
# the bottleneck, but a bit more headroom costs nothing and keeps this
# scan comfortably fast even if Upstox is briefly slow to respond.
FETCH_WORKERS = 30

# ---------- Historical 1-min fetch (75-min EMA warmup, main.py's
# build_hist1min_cache / fetch_historical_1min) ----------
# Deliberately much gentler than FETCH_WORKERS above. This hits
# Upstox's historical-candle endpoint once per symbol per day for the
# full ~214-instrument watchlist, and that endpoint has a noticeably
# tighter rate limit than the intraday one — running it at
# FETCH_WORKERS (30) concurrency caused mass "429 Too Many Requests"
# errors (visible in scan logs) even with per-call retries, because
# all 30 threads retried in lockstep and collided again. A smaller
# worker pool + a hard combined-rate cap (see main.py's _RateLimiter /
# _hist_fetch_limiter) fixes this. This step is not latency-sensitive
# (once a day, not on the 3-min hot path), so trading some speed here
# for reliability is free.
HIST_FETCH_WORKERS = 6
HIST_FETCH_MAX_PER_SECOND = 4   # hard cap on combined outbound rate to this endpoint, across all HIST_FETCH_WORKERS threads

# ---------- Daily-candle fetch for R3/S3 pivots (main.py's
# fetch_prev_day_ohlc / build_pivot_levels) ----------
# Same reasoning/pattern as HIST_FETCH_WORKERS/HIST_FETCH_MAX_PER_SECOND
# above, for Upstox's daily-candle endpoint. Was safe to run unrated at
# FETCH_WORKERS (30) concurrency while this only covered the
# ~214-instrument F&O/index/commodity list, but started returning mass
# "429 Too Many Requests" once the Nifty 500 scan added ~500 more names
# hitting this same endpoint in the same run.
PIVOT_FETCH_WORKERS = 6
PIVOT_FETCH_MAX_PER_SECOND = 4

# Caps outbound requests to Upstox's intraday-candle endpoint (used by
# fetch_1min_candles — the per-run hot path for every instrument in the
# watchlist, up to ~714 combined for F&O+Nifty500). Same reasoning as
# HIST_FETCH_MAX_PER_SECOND/PIVOT_FETCH_MAX_PER_SECOND above: 4/sec
# sustained = 240/min, safely under Upstox's 250/min cap for this
# endpoint. Without this, FETCH_WORKERS (30) threads firing unrated
# would burst well past 250/min for the combined F&O+Nifty500 watchlist,
# causing instruments to be silently skipped for the run (fixed
# 2026-08-12 after fetch-failure warnings on ~45% of the Nifty 500
# list). Trade-off: the full ~714-instrument fetch now takes ~3 minutes
# instead of ~30 seconds, but nothing gets dropped.
INTRADAY_FETCH_MAX_PER_SECOND = 8

# ---------- Upstox request retry/backoff (applies to ALL Upstox calls:
# intraday candles, daily OHLC for pivots) ----------
# If Upstox returns 429 (rate-limited) or a transient 5xx, retry a few
# times with a short increasing wait instead of dropping the instrument
# from this run. Keeps a temporary rate-limit from silently skipping a
# stock -- worst case it costs an extra second or two on that symbol,
# it does not get permanently missed.
UPSTOX_MAX_RETRIES = 3          # total attempts = 1 initial + this many retries... see main.py (attempts = MAX_RETRIES)
UPSTOX_RETRY_STATUS_CODES = (429, 500, 502, 503, 504)
UPSTOX_RETRY_BACKOFF_BASE_SECONDS = 0.6   # attempt 1 wait ~0.6s, attempt 2 ~1.2s, attempt 3 ~1.8s

# ---------- Indicator settings ----------
EMA_FAST = 9
EMA_SLOW = 20

# EMA9/EMA50 cross on 75-min candles — the 75-min F&O stock/commodity
# alert's crossover pair (replaces the old 9/20 pair). EMA_FAST (9)
# above is reused as the fast leg; this is only the new slow leg.
# Used whenever config.PRIMARY_TIMEFRAME == "75min" (see main.py).
# Trend/volume/strong-candle gating on this pair is controlled by
# REQUIRE_TREND_CONFIRMATION / REQUIRE_VOLUME_CONFIRMATION /
# REQUIRE_STRONG_CANDLE below, same as the 15-min primary pair.
PRIMARY_EMA_SLOW_75MIN = 50
RSI_PERIOD = 14
RSI_BULLISH_MIN = 55          # unused by current strategy.py (informational-only design); kept for reference
RSI_BEARISH_MAX = 45          # unused by current strategy.py (informational-only design); kept for reference
VOLUME_AVG_PERIOD = 20
VOLUME_MULTIPLIER = 1.3       # unused by current strategy.py (informational-only design); kept for reference
STRONG_CANDLE_BODY_RATIO = 0.30  # unused by current strategy.py (strong-candle filter removed — plain cross + mandatory volume now); kept for reference

# ---------- Primary/alerting timeframe toggle (stocks/commodities) ----------
# Set to "15min" or "75min" — see main.py's module docstring for the
# full explanation. "75min" is the current/previous default behavior
# (EMA9 x EMA50 on 75-min candles); "15min" switches to EMA9 x EMA20
# on 15-min candles instead, with 75-min shown as informational
# context under the alert. Flip this ONE setting to switch; nothing
# else needs to change.
PRIMARY_TIMEFRAME = "15min"

# ALERT TRIGGER — SIMPLIFIED (per request, 2026-10-19 — "alert asbe MACD
# & RSI based, 15 minit"). The main alert (F&O stocks, commodities,
# indices, Nifty 500 — same flags everywhere) now fires ONLY when BOTH of
# these hold on a just-closed 15-min candle (PRIMARY_TIMEFRAME):
#   1. MACD LINE crosses its SIGNAL LINE on that exact candle
#      (up = BULLISH, down = BEARISH) — always on, not a flag.
#   2. RSI(14) agrees with the direction — REQUIRE_RSI_CONFIRMATION:
#      BULLISH needs RSI > ALERT_RSI_BULLISH_MIN, BEARISH needs
#      RSI < ALERT_RSI_BEARISH_MAX (both 50 by default; edit below).
# Everything else that used to BLOCK an alert is now INFORMATION only —
# shown on the alert, never blocks it: VWAP side, candle volume vs the
# previous candle, last-day volume vs 1-month average, last-day delivery %
# vs 1-month average. (Flip any flag back to True to make it a gate again.)
REQUIRE_TREND_CONFIRMATION = False
REQUIRE_VOLUME_CONFIRMATION = False
REQUIRE_STRONG_CANDLE = False
REQUIRE_MACD_CROSS = False
REQUIRE_MACD_DIVERGENCE = False
REQUIRE_RSI_CONFIRMATION = False   # 2026-10-22: RSI no longer blocks the 15-min alert — informational + 1 point in the strength count
REQUIRE_VWAP_CONFIRMATION = False
REQUIRE_VOLUME_1M_SUPPORT = False
REQUIRE_DELIVERY_1M_SUPPORT = False
ALERT_RSI_BULLISH_MIN = 50   # BULLISH MACD cross only fires if RSI(14) is ABOVE this
ALERT_RSI_BEARISH_MAX = 50   # BEARISH MACD cross only fires if RSI(14) is BELOW this

# ALERT LAYOUT (per request, 2026-10-19). True = the short alert with just
# these lines: 1st 15-min position, 75-min position, 1-month position,
# volume (last day vs 1M avg), delivery (last day vs 1M avg), day change
# (+ the MACD/RSI values that triggered it). False = the old long message
# (scores, Smart Money, news, OI, monthly RSI ...). While True, the extra
# lookups that only fed the old message (news, option-chain OI, monthly
# RSI) are skipped too, so alerts go out faster with fewer API calls.
COMPACT_ALERT_FORMAT = True

# Stock News (ADDED, per request, 2026-09-10 — "alert er sathe stock
# news paoa jabe?") — MAIN MACD alert ONLY (not liquidity sweep,
# trendline, or MA envelope). Fetched via Google News RSS (free, no
# API key) only for symbols actually about to alert — see main.py's
# fetch_stock_news / send_alert call sites. Headline text only, never
# full article body. Unfiltered public search — headlines can be
# noisy or loosely related. Any fetch failure is silent (empty list),
# never blocks the alert itself.
ENABLE_STOCK_NEWS = True
STOCK_NEWS_MAX_HEADLINES = 2

# Volume Spike (a DIFFERENT check — prev day's volume vs 5 trading
# days ago, not the 1-month average above) stays informational-only,
# unchanged from before.
REQUIRE_VOLUME_SPIKE = False

# Minimum distance between EMA9 and EMA20 at the moment of crossover,
# as a % of close price. unused by current strategy.py (gap filter
# removed — any qualifying cross is eligible regardless of gap size);
# kept for reference.
MIN_EMA_CROSS_GAP_PCT = 0.05

# How many of the most recent CLOSED candles to re-check for a cross on
# every run (not just the single latest one). This is what lets the bot
# "catch up" if a scheduled run is skipped or delayed — any cross that
# happened on an in-between candle still gets alerted on the next run,
# instead of silently disappearing. Each candle already alerted is
# never re-sent (see state.py). Still used by the unused/dormant
# check_signals_15min() — kept for reference.
CROSS_LOOKBACK_CANDLES = 3

# ---------- 75-min = PRIMARY/ALERTING timeframe ----------
# 75-min is what decides whether/when an alert fires; the EMA9/50
# cross + trend-agreement conditions in strategy.py run on 75-min
# candles. Catch-up window: how many of the most recent CLOSED 75-min
# candles to re-check on every run, in case a run was skipped/delayed.
# Widened 2 -> 6 (per Mithun's instruction, 2026-08-14) so a full
# trading session's worth of 75-min closes (~5-6 closes between 09:15
# and 15:30) is always covered even after a longer gap in runs — no
# close is ever silently missed. This only widens the RE-CHECK window;
# it can never cause a duplicate alert, since state.already_alerted
# dedupes strictly on (symbol, direction, exact candle_time) regardless
# of how many past candles get re-scanned.
PRIMARY_LOOKBACK_CANDLES = 3   # 2026-12-11: MACD cross in the last 3 closed candles

# How many trailing 15-min candles the informational context block
# (strategy.get_3min_trend_info, called on df15 — per request,
# 2026-08-12, changed from the 3-min chart to the 15-min chart) scans
# to report "a cross happened N candles ago" and how close EMA9/20
# currently are to crossing on the 15-min chart. 5 candles x 15-min =
# 75 minutes. Purely informational — attached to every 75-min alert but
# never blocks it.
INFO_3MIN_LOOKBACK_CANDLES = 5

# ---------- Index-only pure 15-min EMA cross alert ----------
# INDICES (NIFTY 50, NIFTY BANK, SENSEX) don't use the 75-min flow at
# all. main.py calls strategy.check_signals() directly on df15
# (CHANGED from df5/5-min to df15/15-min, per request) with
# require_trend_confirmation=False — a plain EMA9/20 cross on the
# 15-min chart, no trend requirement, no 75-min gate. This is how many
# trailing CLOSED 15-min candles are re-checked on every run (catch-up
# window, same idea as PRIMARY_LOOKBACK_CANDLES below but for the
# index's 15-min alert specifically).
INDEX_ALERT_LOOKBACK_CANDLES = 3
# (safety buffer for the dedicated index-only cron job — covers
# several missed/delayed runs, not just the exact interval gap)

# Informational trade-plan fields (computed in strategy.py, currently
# not shown in the Telegram message — see telegram_notifier.py):
# Stop Loss = EMA20 (on the cross candle), Target = highest high
# (bullish) / lowest low (bearish) over the trailing window below.
# 5 candles x 3-min = 15 minutes.
TARGET_LOOKBACK_CANDLES = 5

# ---------- MACD (added) — informational only, never blocks a signal ----------
MACD_FAST = 12
MACD_SLOW = 26
MACD_SIGNAL = 9

# How many trailing candles to scan for a MACD bullish/bearish
# divergence (the window is split into two halves; price extremes and
# MACD-line values in each half are compared — see
# strategy._detect_macd_divergence). Now computed on 75-min candles (the
# primary timeframe): 8 candles x 75-min = 600 minutes (~2 trading
# days).
MACD_DIVERGENCE_LOOKBACK_CANDLES = 8

# ---------- Indices (cash/index segment, no expiry) ----------
INDICES = {
    "NIFTY 50": "Nifty 50",
    "NIFTY BANK": "Nifty Bank",
    "SENSEX": "SENSEX",
}

# ---------- MCX Commodities (nearest-expiry futures) ----------
COMMODITIES = {
    # 2026-12-01 (v131): MINI contracts only (small lot, so options/futures trades stay affordable).
    # Resolved by EXACT Upstox name first; display name = mini contract name.
    "GOLDM": "GOLDM",
    "SILVERM": "SILVERM",
    "CRUDEOILM": "CRUDEOILM",
    "NATGASMINI": "NATGASMINI",
}

# ---------- TradingView chart-link symbol overrides ----------
# build_chart_link() in main.py defaults to "NSE:{symbol}" for plain
# stocks, which is correct for the F&O watchlist + Nifty 500. Indices
# and MCX commodity futures don't chart correctly under that default,
# so they're overridden here to the TradingView symbol that actually
# renders their chart. Add an entry here for any future index/
# commodity that also charts wrong under "NSE:{symbol}".
TRADINGVIEW_SYMBOL_OVERRIDES = {
    "NIFTY 50": "NSE:NIFTY",
    "NIFTY BANK": "NSE:BANKNIFTY",
    "SENSEX": "BSE:SENSEX",
    "GOLDM": "MCX:GOLDM1!",
    "SILVERM": "MCX:SILVERM1!",
    "CRUDEOILM": "MCX:CRUDEOILM1!",
    "NATGASMINI": "MCX:NATGASMINI1!",
}

# ---------- Groww chart links (REWRITTEN 2026-10-19 — "sob chart groww te
# khulche na thik kore dao") ----------
# All the logic lives in groww_links.py — see its docstring for why the
# old "slugify the company name" approach 404'd for renamed stocks.
# Stocks: the real Groww slug is looked up from Groww's own search by
# exact NSE symbol and saved in GROWW_SLUG_CACHE_FILE, so each stock is
# only looked up once ever. (If your GitHub Action commits state files,
# add this file to its `git add` line so the cache survives between runs;
# if not, it simply re-resolves per alert — still correct, just one extra
# fast request.)
GROWW_SLUG_CACHE_FILE = "groww_slug_cache.json"

# Indices + MCX commodities: fixed Groww pages (taken from Groww's own
# sitemap, https://groww.in/sitemap). Keys are the names used in
# INDICES / COMMODITIES above.
GROWW_FIXED_URLS = {
    "NIFTY 50": "https://groww.in/indices/nifty",
    "NIFTY BANK": "https://groww.in/indices/nifty-bank",
    "SENSEX": "https://groww.in/indices/sp-bse-sensex",
    "GOLDM": "https://groww.in/commodities/futures/mcx_goldm",
    "SILVERM": "https://groww.in/commodities/futures/mcx_silverm",
    "CRUDEOILM": "https://groww.in/commodities/futures/mcx_crudeoilm",
    "NATGASMINI": "https://groww.in/commodities/futures/mcx_natgasmini",
}

# Hand-fixed stock slugs, checked before anything else. Add a symbol here
# if one still opens the wrong page / falls back to TradingView: open the
# stock in Groww, copy the last part of the URL (groww.in/stocks/<THIS>).
GROWW_SYMBOL_OVERRIDES = {
    # "TMPV": "tata-motors-ltd",   # example format
}


# ---------- F&O stocks ----------
USE_FULL_FO_LIST = True

FO_STOCK_WATCHLIST = [
    "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS",
    "SBIN", "AXISBANK", "KOTAKBANK", "TATAMOTORS", "BAJFINANCE",
]

# ---------- Nifty 500 cash-stock scan (added) ----------
# Runs the exact same signal logic as the F&O 75-min flow (EMA cross +
# mandatory EMA50 trend agreement, RSI/volume/VWAP/MACD/pivot as
# informational context only — see strategy.check_signals) but on the
# full Nifty 500 constituent list (cash/EQ segment) and with EMA9/21
# instead of EMA9/20. The Nifty 500 list itself is fetched live from
# NSE's archives (see instruments.resolve_nifty500_stocks) rather than
# hardcoded here, since NSE rebalances the index periodically and a
# static list here would silently go stale. A stock that happens to
# also be F&O-eligible still gets scanned here too (with 9/21) in
# addition to the F&O scan (with 9/20) — they're independent alerts,
# deduped separately (see main.py's run_nifty500_scan).
NIFTY500_EMA_FAST = 9
NIFTY500_EMA_SLOW = 50   # was 21 — now EMA9 x EMA50 on 75-min, same as the F&O scan

# ---------- Sector Index mapping (added) ----------
# Maps a display name (used on the alert message and as the key of
# STOCK_SECTOR_MAP's values below) to the search name
# instruments.resolve_indices() looks up in the Upstox instrument
# master (NSE_INDEX segment, matched against 'name' or
# 'trading_symbol') — same resolution mechanism as INDICES above, just
# a separate dict so sector indices don't get mixed into the main
# scan/alert loop (they never fire their own EMA-cross alert; they
# only supply a trend reading to related stocks' alerts).
SECTOR_INDICES = {
    "NIFTY BANK": "Nifty Bank",
    "NIFTY PSU BANK": "Nifty PSU Bank",
    "NIFTY IT": "Nifty IT",
    "NIFTY AUTO": "Nifty Auto",
    "NIFTY PHARMA": "Nifty Pharma",
    "NIFTY FMCG": "Nifty FMCG",
    "NIFTY METAL": "Nifty Metal",
    "NIFTY ENERGY": "Nifty Energy",
    "NIFTY OIL AND GAS": "Nifty Oil & Gas",
    "NIFTY REALTY": "Nifty Realty",
    "NIFTY FIN SERVICE": "Nifty Financial Services",
    "NIFTY MEDIA": "Nifty Media",
    "NIFTY CONSUMER DURABLES": "NIFTY CONSR DURBL",
    "NIFTY INFRA": "Nifty Infrastructure",
}

# Maps each stock's NSE trading symbol (upper-case) to the sector index
# display name above (a key of SECTOR_INDICES) it belongs to. A stock
# with no entry here simply gets no sector-trend line on its alert —
# never an error, just gracefully omitted (see main.py). NOT exhaustive
# — the full F&O list runs to 180+ names; this covers the most liquid/
# commonly traded F&O stocks across the major sectors. Extend freely;
# any symbol left unmapped just degrades gracefully.
STOCK_SECTOR_MAP = {
    # Banking (private)
    "HDFCBANK": "NIFTY BANK", "ICICIBANK": "NIFTY BANK", "AXISBANK": "NIFTY BANK",
    "KOTAKBANK": "NIFTY BANK", "INDUSINDBK": "NIFTY BANK", "FEDERALBNK": "NIFTY BANK",
    "IDFCFIRSTB": "NIFTY BANK", "BANDHANBNK": "NIFTY BANK", "AUBANK": "NIFTY BANK",
    # Banking (PSU)
    "SBIN": "NIFTY PSU BANK", "PNB": "NIFTY PSU BANK", "BANKBARODA": "NIFTY PSU BANK",
    "CANBK": "NIFTY PSU BANK", "UNIONBANK": "NIFTY PSU BANK",
    # IT
    "TCS": "NIFTY IT", "INFY": "NIFTY IT", "WIPRO": "NIFTY IT", "HCLTECH": "NIFTY IT",
    "TECHM": "NIFTY IT", "LTIM": "NIFTY IT", "MPHASIS": "NIFTY IT", "COFORGE": "NIFTY IT",
    "PERSISTENT": "NIFTY IT",
    # Auto
    "TATAMOTORS": "NIFTY AUTO", "MARUTI": "NIFTY AUTO", "M&M": "NIFTY AUTO",
    "BAJAJ-AUTO": "NIFTY AUTO", "EICHERMOT": "NIFTY AUTO", "HEROMOTOCO": "NIFTY AUTO",
    "TVSMOTOR": "NIFTY AUTO", "ASHOKLEY": "NIFTY AUTO", "BHARATFORG": "NIFTY AUTO",
    "MOTHERSON": "NIFTY AUTO",
    # Pharma
    "SUNPHARMA": "NIFTY PHARMA", "CIPLA": "NIFTY PHARMA", "DRREDDY": "NIFTY PHARMA",
    "DIVISLAB": "NIFTY PHARMA", "AUROPHARMA": "NIFTY PHARMA", "LUPIN": "NIFTY PHARMA",
    "BIOCON": "NIFTY PHARMA", "TORNTPHARM": "NIFTY PHARMA", "ALKEM": "NIFTY PHARMA",
    # FMCG
    "HINDUNILVR": "NIFTY FMCG", "ITC": "NIFTY FMCG", "NESTLEIND": "NIFTY FMCG",
    "BRITANNIA": "NIFTY FMCG", "TATACONSUM": "NIFTY FMCG", "DABUR": "NIFTY FMCG",
    "GODREJCP": "NIFTY FMCG", "MARICO": "NIFTY FMCG", "COLPAL": "NIFTY FMCG",
    "VBL": "NIFTY FMCG",
    # Metal
    "TATASTEEL": "NIFTY METAL", "JSWSTEEL": "NIFTY METAL", "HINDALCO": "NIFTY METAL",
    "VEDL": "NIFTY METAL", "JINDALSTEL": "NIFTY METAL", "SAIL": "NIFTY METAL",
    "NMDC": "NIFTY METAL", "NATIONALUM": "NIFTY METAL", "HINDCOPPER": "NIFTY METAL",
    # Energy / Oil & Gas
    "RELIANCE": "NIFTY ENERGY", "POWERGRID": "NIFTY ENERGY", "NTPC": "NIFTY ENERGY",
    "ADANIGREEN": "NIFTY ENERGY", "TATAPOWER": "NIFTY ENERGY", "ADANIENSOL": "NIFTY ENERGY",
    "ONGC": "NIFTY OIL AND GAS", "IOC": "NIFTY OIL AND GAS", "BPCL": "NIFTY OIL AND GAS",
    "GAIL": "NIFTY OIL AND GAS",
    # Realty
    "DLF": "NIFTY REALTY", "GODREJPROP": "NIFTY REALTY", "OBEROIRLTY": "NIFTY REALTY",
    "PHOENIXLTD": "NIFTY REALTY", "PRESTIGE": "NIFTY REALTY", "LODHA": "NIFTY REALTY",
    # Financial Services (NBFC / insurance / broking — non-bank)
    "BAJFINANCE": "NIFTY FIN SERVICE", "BAJAJFINSV": "NIFTY FIN SERVICE",
    "HDFCLIFE": "NIFTY FIN SERVICE", "SBILIFE": "NIFTY FIN SERVICE",
    "ICICIGI": "NIFTY FIN SERVICE", "ICICIPRULI": "NIFTY FIN SERVICE",
    "SHRIRAMFIN": "NIFTY FIN SERVICE", "CHOLAFIN": "NIFTY FIN SERVICE",
    "MUTHOOTFIN": "NIFTY FIN SERVICE", "PFC": "NIFTY FIN SERVICE", "RECLTD": "NIFTY FIN SERVICE",
    # Media
    "SUNTV": "NIFTY MEDIA", "ZEEL": "NIFTY MEDIA", "PVRINOX": "NIFTY MEDIA",
    # Consumer Durables
    "TITAN": "NIFTY CONSUMER DURABLES", "HAVELLS": "NIFTY CONSUMER DURABLES",
    "VOLTAS": "NIFTY CONSUMER DURABLES", "CROMPTON": "NIFTY CONSUMER DURABLES",
    # Infra / Cement / Capital goods / Ports (grouped under Infra)
    "LT": "NIFTY INFRA", "ULTRACEMCO": "NIFTY INFRA", "GRASIM": "NIFTY INFRA",
    "SHREECEM": "NIFTY INFRA", "AMBUJACEM": "NIFTY INFRA", "ACC": "NIFTY INFRA",
    "ADANIPORTS": "NIFTY INFRA",
}

# ---------- 75-min timeframe warmup (now the PRIMARY/alerting timeframe) ----------
# 75-min is now what the EMA9/20 cross + EMA50 trend-agreement
# conditions actually run on (see strategy.check_signals, called with
# df75 in main.py). It needs EMA_SLOW=20, RSI_PERIOD=14,
# VOLUME_AVG_PERIOD=20, MACD_SLOW=26, and the 50-period trend EMA all
# warmed up — i.e. ~50+ bars minimum on the 75-min timeframe. At ~5
# bars/trading day, that's ~10-12 trading days (~14-17 calendar days
# with weekends). 28 calendar days gives comfortable margin (including
# a holiday-heavy stretch) while staying safely inside Upstox's max
# retrieval limit for the 1-15 minute interval band on the v3
# historical-candle endpoint, which is capped at "1 month leading up
# to to_date" — the previous value of 35 exceeded that cap and was
# why every instrument's 1-min warmup fetch was failing with
# "400 Bad Request". This many calendar days of PRE-TODAY 1-minute
# history are fetched once per day (cached) and combined with today's
# intraday data before resampling to 75-min.
HISTORICAL_1MIN_LOOKBACK_DAYS = 28
HIST_1MIN_CACHE_FILE = "historical_1min_cache.json"

# ---------- VWAP Momentum scan (replica of the Chartink "BUY VWAP EMA
# 9,20 RSI" screener) — a separate, standalone BUY-only alert. Runs on
# df5 (5-min candles, already fetched for the index alert — no extra
# API cost) for F&O futures-segment stocks only. Fires once when ALL
# of the below newly become true on a closed 5-min candle:
#   1. 5-min RSI(14) > VWAP_MOMENTUM_RSI_MIN
#   2. Day's Close / Day's Open > VWAP_MOMENTUM_DAY_CHANGE_MIN
#   3. Day's VWAP < the 5-min candle's Close
#   4. Day's cumulative Volume >= VWAP_MOMENTUM_MIN_VOLUME
#   5. Day's Close > VWAP_MOMENTUM_MIN_PRICE
# See strategy.check_vwap_momentum() for the transition-only firing
# logic (doesn't re-alert every run while conditions stay true).
VWAP_MOMENTUM_ENABLED = True
VWAP_MOMENTUM_RSI_PERIOD = 14
VWAP_MOMENTUM_RSI_MIN = 60
VWAP_MOMENTUM_DAY_CHANGE_MIN = 1.002
VWAP_MOMENTUM_MIN_VOLUME = 2_000_000
VWAP_MOMENTUM_MIN_PRICE = 350

# ---------- Confluence "High R:R" filter (added) ----------
# A secondary filter layered ONLY on top of already-qualifying 75-min
# EMA9/50 signals (stocks/commodities/Nifty 500) — never applied to
# index or VWAP-momentum alerts, which have their own separate rules.
# Combines fields the signal ALREADY carries (no new indicator or
# extra API call) into a single "is this a genuinely good risk:reward
# setup" gate, meant to cut the daily count down to only a handful
# (roughly 5/day) of higher-quality setups with a comparatively small
# stop and a bigger target. See strategy.passes_confluence_filter().
# CHANGED (per request): master flag now False too (was True but every
# sub-check underneath was already False, i.e. already a no-op) — only
# EMA cross + EMA50 trend agreement should gate an alert now.
CONFLUENCE_FILTER_ENABLED = False

# Each check below can be toggled independently without touching
# strategy.py — set back to True later to re-enable a specific check.
# Per Mithun's instruction (2026-08-12): only the OI buildup check is
# active for now; risk:reward / RSI band / sector trend are paused.
CONFLUENCE_CHECK_RISK_REWARD = False
CONFLUENCE_CHECK_RSI_BAND = False
CONFLUENCE_CHECK_SECTOR_TREND = False
# CHANGED (per request): OI buildup is informational only now, same as
# Momentum/Volume Spike/Delivery%/Sector/Bulk-Deal — it still shows on
# every alert ("OI Buildup: ..." line, unaffected by this) but no
# longer BLOCKS a signal from being sent. With all four confluence
# checks now False, passes_confluence_filter() always returns True —
# the "🎯 High R:R" tag on every alert is effectively vestigial at this
# point (kept as-is; say the word if you'd rather it just stop showing
# rather than showing on every alert).
CONFLUENCE_CHECK_OI_BUILDUP = False

CONFLUENCE_MIN_RISK_REWARD = 3.0
CONFLUENCE_RSI_BULLISH_MIN = 50
CONFLUENCE_RSI_BULLISH_MAX = 70
CONFLUENCE_RSI_BEARISH_MIN = 30
CONFLUENCE_RSI_BEARISH_MAX = 50

# ---------- Alert Gate (SIMPLIFIED, per request, 2026-08-28) ----------
# CHANGED from an OR-of-7 gate down to a SINGLE condition: the alert
# sends (after a valid EMA cross, as always — strong candle + volume
# mandatory, EMA50 trend agreement) if, and only if, Trading Score is
# GOOD or STRONG (i.e. >= QUALITY_GATE_MIN_TRADING_SCORE, out of the
# label bands 8-10 STRONG / 6-7.9 GOOD / 4-5.9 MODERATE / <4 WEAK — see
# strategy.compute_trading_score for the bands and
# strategy.passes_alert_gate for the exact implementation).
#
# The previous 6 other cases (Daily Score alone, Buy/Sell Score alone,
# Smart Money alone, the "combined" case, Bulk/Block deal, Volume
# Spike) are REMOVED from the gate decision per request — Trading
# Score already rolls all of those up into one number (see
# compute_trading_score's docstring), so gating on it alone is now the
# only thing that matters. Daily Score, Buy/Sell Score, Smart Money
# etc. are still computed and still SHOWN on every alert message (and
# still feed INTO Trading Score) — only the gate's OWN decision logic
# changed, not what data reaches Telegram.
#
# A signal that fails is simply not sent (and not marked alerted, so
# it's re-checked next run). Set QUALITY_GATE_ENABLED = False to go
# back to sending every qualifying EMA-cross signal regardless of
# score.
QUALITY_GATE_ENABLED = False  # CHANGED (per request, 2026-09-05 — "khali informative thakuk"): Trading Score no longer blocks the alert — MACD cross + the 5 REQUIRE_* conditions above are the only gate now. Trading Score/Daily Score/Buy-Sell Score/Smart Money are all purely informational (still shown on the alert). Set back to True to re-enable the >= QUALITY_GATE_MIN_TRADING_SCORE gate.
QUALITY_GATE_MIN_TRADING_SCORE = 8    # CHANGED (per request, 2026-09-01 — "trading score alert >8 kore dao") — was 9; now 8, so 8.0+ fires an alert.

# ---------- "Near N-month High" Trading Score component (added, per
# request) ----------
# Close counts as "near" a high if it's within this % of ANY of the
# 1-6 month highs already computed in main.py's build_momentum_volume_data
# (signal["multi_month_highs"]) — see strategy.compute_near_high_score.
# Feeds into compute_trading_score as a 4th equally-weighted component,
# same normalize-to-/10 treatment as checklist/daily_score/smart_money.
# ---------- "Perfect Daily Score" F&O report (added, per request)
# ----------
# ONE combined Telegram message listing every F&O stock whose Daily
# Score (see strategy.compute_daily_score_scan) is currently at/above
# this threshold on its latest closed primary-timeframe candle —
# completely independent of whether that candle also had an EMA
# cross. Checked every scan run, but only actually SENT when the set
# of qualifying symbols has changed since the last time it was sent
# (see main.py's daily_score_report_state.json) — so a stock sitting
# at 8/8 for hours doesn't repeat the same message every 15 minutes.
DAILY_SCORE_REPORT_ENABLED = False  # CHANGED (per request, 2026-08-31 — "ei duto alert sorao" — Perfect Daily Score alert turned off)
DAILY_SCORE_REPORT_MIN_SCORE = 8   # out of 8 — score must be >= this
DAILY_SCORE_REPORT_STATE_FILE = "daily_score_report_state.json"

# Trading Score Summary roll-up message — ADDED flag (per request,
# 2026-08-31 — "ei duto alert sorao"), turned off. This was the combined
# "🏆 Trading Score Summary — GOOD/STRONG" message (see main.py, near
# send_trading_score_summary) listing every stock whose individual
# EMA-cross alert fired that run. Each stock's own separate alert is
# unaffected — this only controls the extra roll-up message.
TRADING_SCORE_SUMMARY_ENABLED = False

NEAR_HIGH_THRESHOLD_PCT = 5.0

# ---------- "Smart Money Entry" 🐋 tag (added) ----------
# PURELY INFORMATIONAL — like every other tag on the alert now
# (Momentum, Volume Spike, EMA50/200, OI Buildup) this never blocks or
# skips a signal. Scores up to 9 independent, already-computed
# dimensions (OI buildup, volume vs previous candle, delivery %, VWAP
# cushion, a same-direction Bulk/Block deal, a matching Marubozu,
# Momentum, Volume Spike, EMA50/200 bias) — see
# strategy.compute_smart_money_signal for the exact rules. The tag
# only shows once at least this many points are scored (out of
# whichever of the 9 dimensions had data available that run — a
# missing field, e.g. no OI data on the Nifty 500 cash scan, is
# skipped rather than counted against it).
SMART_MONEY_MIN_SCORE = 5
SMART_MONEY_DELIVERY_THRESHOLD = 50.0
SMART_MONEY_VWAP_MIN_PCT = 0.3
SMART_MONEY_DEAL_LOOKBACK_DAYS = 3

# ---------- Trade Signal Score gate — REMOVED (per request) ----------
# compute_trade_score() was deleted from strategy.py and main.py no
# longer calls it; MIN_TRADE_SCORE / MIN_TRADE_SCORE_FACTORS are gone.
# The 15-Minute Intraday Trade Checklist (BUY/SELL Setup line on the
# alert) is the only score left — see config.OPENING_CANDLE_* below
# and strategy.compute_intraday_checklist.

# ---------- Same-direction alert cooldown (added, per request) ----------
# Applies ONLY to F&O stocks/commodities and Nifty 500 stock alerts
# (same scope as the Trade Score gate above -- index alerts are meant
# to be fast/frequent and keep their own separate, already-existing
# lookback logic untouched). Even if a genuinely NEW EMA cross fires
# on a later candle, the alert is suppressed if the same
# (symbol, direction) already alerted within this many minutes -- this
# is what stops a whipsaw-y stock from re-alerting the same direction
# again too soon (see state.in_cooldown). Set to 0 to disable and go
# back to alerting on every new qualifying candle regardless of how
# recently the same symbol+direction last fired.
SAME_DIRECTION_COOLDOWN_MINUTES = 60

# ---------- State / alert de-dup ----------
STATE_FILE = "alert_state.json"
DEDUPE_MINUTES = 30

# ---------- Standalone Bulk/Block Deal alert (added, per request) ----------
# Market-wide (every symbol, same universe as the NSE Bulk Deals page,
# NOT limited to the F&O/Nifty 500 watchlist) — fires once per NEW
# deal found in NSE's bulk.csv/block.csv archive snapshot. See
# bulk_block_data.check_and_alert / get_all_recent_deals.
BULK_DEAL_ALERT_ENABLED = False  # CHANGED (per request, 2026-08-30 — "bulk deal notification stop koro")
BULK_DEAL_ALERT_STATE_FILE = "bulk_deal_alert_state.json"
# How many days of "already seen" deal ids to keep in the state file
# before pruning — NSE's own CSVs only hold a short trailing window
# anyway, so this just needs to comfortably exceed that window.
BULK_DEAL_ALERT_LOOKBACK_DAYS = 10

# Nifty 500 constituent list, fetched from NSE archives and cached here
# (see instruments.resolve_nifty500_stocks) — refetched at most once per
# calendar day, same pattern as the other daily caches above.
NIFTY500_LIST_CACHE_FILE = "nifty500_list_cache.json"

# ---------- Call/Put writing buildup (added) — informational only ----------
# Strike band around the current spot price to include when comparing
# option-chain OI snapshots (see main.py's fetch_option_chain_snapshot).
# Strikes far OTM/ITM have thin, noisy OI that isn't useful for a
# writing-buildup read.
OI_STRIKE_RANGE_PCT = 3.0

# Minimum OI change (%) on a strike, between two snapshots, before it
# counts as a genuine buildup rather than noise (see main.py's
# compute_oi_buildup).
OI_BUILDUP_MIN_CHANGE_PCT = 3.0

# Indices: snapshotted every run regardless of whether an alert fires
# (see main.py's update_oi_buildup) — comparison is always ~one run
# apart (~3 min).
OI_BUILDUP_CACHE_FILE = "oi_buildup_cache.json"

# F&O stocks: snapshotted ON-DEMAND only when an alert is about to fire
# for that stock (see main.py's get_stock_oi_buildup) — re-fetching
# option chains for all ~180 F&O stocks every run would multiply
# Upstox API calls far past what the existing scan already uses.
# Comparison is therefore "since this stock's last alert", which can be
# minutes to days, not a fixed run-to-run window.
STOCK_OI_BUILDUP_CACHE_FILE = "oi_buildup_stock_cache.json"

# ---------- Fetch-failure visibility ----------
# After a run, if the number of instruments that failed to fetch (even
# after retries) is >= this many, a single short Telegram warning is
# sent summarizing the count -- so a persistent rate-limit or outage
# shows up as a visible signal instead of silently vanishing into the
# GitHub Actions log. Set to a high number (e.g. 9999) to disable.
FAILURE_ALERT_MIN_COUNT = 5

# ---------- Breakout Scan (added 2026-08-18) — Chartink-style 13-row
# screener, minus Row 2 (Market Cap — no data source in this bot; see
# chat). Runs on daily candles, once per day (own SCAN_MODE, own cron
# trigger — see scan.yml), across the Nifty 500 cash universe. See
# strategy.check_breakout_scan() for exactly how each row maps to a
# condition. Every threshold below is independently editable without
# touching strategy.py.
BREAKOUT_SCAN_ENABLED = True

# Row 1 — price floor
BREAKOUT_MIN_PRICE = 100

# Row 3 — turnover floor (₹100 crore = 1,000,000,000; use the full
# 10-digit number, NOT 100000000 which is only ₹10 crore)
BREAKOUT_MIN_TURNOVER = 1_000_000_000

# Row 4 — volume spike: today's volume vs the 20-day average volume AS
# OF YESTERDAY (today's own volume is never part of the baseline it's
# being compared to)
BREAKOUT_VOLUME_SMA_PERIOD = 20
BREAKOUT_VOLUME_SPIKE_MULTIPLIER = 2.5

# Rows 5/6 — trend filter (today's close vs its own 50/200-day SMA,
# both including today)
BREAKOUT_SMA_SHORT_PERIOD = 50
BREAKOUT_SMA_LONG_PERIOD = 200

# Rows 7/8 — RSI band
BREAKOUT_RSI_PERIOD = 14
BREAKOUT_RSI_MIN = 60
BREAKOUT_RSI_MAX = 75

# Row 9 — near 52-week high: today's close >= this fraction of the
# highest daily HIGH over the trailing BREAKOUT_NEAR_HIGH_LOOKBACK_DAYS
# days AS OF YESTERDAY (excludes today's own high, same "offset 1 day
# ago" reasoning as Row 4)
BREAKOUT_NEAR_HIGH_LOOKBACK_DAYS = 250
BREAKOUT_NEAR_HIGH_PCT = 0.97

# Row 10 — new breakout high: today's close > the highest daily HIGH
# over the trailing BREAKOUT_NEW_HIGH_LOOKBACK_DAYS days AS OF
# YESTERDAY (excludes today's own high — without this exclusion the
# row can never fire, since today's close can never beat a max that
# already includes today's own high)
BREAKOUT_NEW_HIGH_LOOKBACK_DAYS = 20

# Row 11 — tight base / volatility contraction: the trailing
# BREAKOUT_TIGHT_BASE_LOOKBACK_DAYS days' (high-low) range, INCLUDING
# today, must be under this fraction of today's close
BREAKOUT_TIGHT_BASE_LOOKBACK_DAYS = 10
BREAKOUT_TIGHT_BASE_MAX_RANGE_PCT = 0.08

# Row 12 — enough volatility to realistically move: today's ATR(14)
# (including today) must exceed this fraction of today's close
BREAKOUT_ATR_PERIOD = 14
BREAKOUT_ATR_MIN_PCT = 0.025

# Row 13 — bulls in charge: today's close vs today's cumulative session
# VWAP (needs today's own 5-min intraday candles — see
# run_breakout_scan)

# How many calendar days of pre-today daily history to fetch per
# symbol. Must comfortably exceed BREAKOUT_NEAR_HIGH_LOOKBACK_DAYS
# (250 calendar-day lookback needs ~250 trading days, which is
# ~350 calendar days including weekends/holidays); 380 gives margin.
BREAKOUT_HISTORY_LOOKBACK_DAYS = 380
BREAKOUT_HISTORY_CACHE_FILE = "breakout_history_cache.json"

# ---------- Consolidation Breakout (added, per request —
# "Consolidation dhorte parbe?") ----------
# A stock is "consolidating" when its trailing CONSOLIDATION_LOOKBACK_
# DAYS daily range (highest HIGH - lowest LOW) is tight relative to its
# average close — see strategy.compute_consolidation_window. A
# breakout fires when price later closes outside that range WITH
# volume confirmation (>= CONSOLIDATION_BREAKOUT_MIN_VOLUME_MULTIPLE x
# the window's own average daily volume) — see
# strategy.check_consolidation_breakout_live (checked every scan cycle
# in the main real-time loop, using today's volume-so-far) and
# strategy.check_consolidation_breakout_scan (the standalone once/day
# EOD version, SCAN_MODE=consolidation_breakout_scan, using today's
# finalized full-day volume).
CONSOLIDATION_LOOKBACK_DAYS = 10               # trading days checked for a tight range
CONSOLIDATION_MAX_RANGE_PCT = 5.0              # max (high-low)/avg_close % to count as "consolidating"
CONSOLIDATION_BREAKOUT_MIN_VOLUME_MULTIPLE = 1.5   # breakout volume must be >= this x the window's avg daily volume
CONSOLIDATION_BREAKOUT_LIVE_ENABLED = False    # CHANGED (per request, 2026-09-08 — "Consolidation breakout alert stop koro"): live intraday check stopped. Flip back to True to re-enable.
CONSOLIDATION_BREAKOUT_SCAN_ENABLED = False    # CHANGED (per request, 2026-09-08): standalone once/day EOD scan also stopped, same request.


# ---------- Opening 15-min candle bias (added, per request) ----------
# Looks at the FIRST 15-min candle of today's session (09:15 candle)
# for each symbol. If that candle's Open == Low (price never traded
# below the open through the whole first 15 minutes), it's flagged
# BULLISH. If Open == High (price never traded above the open), it's
# flagged BEARISH. Neither -> omitted (price moved both above and
# below open in the first 15 min, which is the normal/common case).
# Purely informational, shown as an extra line on every alert for that
# symbol for the rest of the day, regardless of which timeframe the
# alert itself fired on. See strategy.get_opening_candle_bias.
OPENING_CANDLE_BIAS_ENABLED = True
# Equality tolerance (in price points, not %) — real market data can
# have tiny floating-point noise even when two prices are "the same"
# tick, so exact == is avoided. 0.01 = 1 paisa, safely inside NSE's
# tick size (0.05) for virtually every stock/index.
OPENING_CANDLE_EPSILON = 0.01

# ---- Trendline Break scan (added, per request) ----
# Master on/off switch for the standalone Trendline Break Telegram
# alerts (send_trendline_alert). Set to False to stop these messages
# entirely without touching main.py / the scan logic — the scan still
# runs internally (cheap), it just won't send anything to Telegram.
# Flip back to True any time to re-enable.
ENABLE_TRENDLINE_ALERTS = False
# Diagonal trendline break — connects the last 2 confirmed swing highs
# (descending -> resistance line) or last 2 confirmed swing lows
# (ascending -> support line) and flags the candle where price closes
# through that line. See strategy.detect_trendline_break.
#
# How many candles back to look for swing points.
TRENDLINE_LOOKBACK_CANDLES = 50
# A candle counts as a confirmed swing high/low only if it's the
# highest/lowest point among this many candles on BOTH sides of it
# (a "fractal" pivot) — higher = fewer, more significant swings.
TRENDLINE_SWING_STRENGTH = 3
# Standalone Trendline Break alert dedup — same-symbol/direction
# re-alerts are suppressed within this cooldown, same idea as
# config.SAME_DIRECTION_COOLDOWN_MINUTES for the EMA cross alert.
TRENDLINE_COOLDOWN_MINUTES = 75

# ---------- Liquidity Sweep alert (ADDED, per request, 2026-09-05) —
# a SEPARATE, standalone alert (own message, own dedup key) from the
# main MACD-cross alert above. Fires when a candle's high/low pierces
# a resting-liquidity level (a recent swing high/low, and/or the
# previous day's high/low — where stop-losses and breakout orders
# tend to sit) but the candle CLOSES back on the other side of it —
# the breakout failed and price likely reverses. See
# strategy.detect_liquidity_sweep / strategy.check_liquidity_sweep_scan.
# Checks BOTH bases every run (either or both may fire on the same
# candle) — see main.py's build_pivot_levels for where the previous
# day's high/low comes from.
ENABLE_LIQUIDITY_SWEEP_ALERTS = False  # CHANGED (per request, 2026-09-07 — "Liquidity sweep alert stop koro"): stopped. The scan itself still costs nothing extra to leave wired in main.py; this flag alone silences it. Flip back to True to re-enable.
LIQUIDITY_SWEEP_SWING_LOOKBACK = 10    # candles used for the rolling swing high/low, on whichever timeframe is being scanned
LIQUIDITY_SWEEP_COOLDOWN_MINUTES = 75  # same-symbol/direction cooldown — same idea as TRENDLINE_COOLDOWN_MINUTES above

# ---------- Moving Average Envelope alert (ADDED, per request,
# 2026-09-09 — "Ei strategy develop kore alert hobe?") — matches a
# TradingView "Env 200 14 close" style indicator: EMA(200) computed on
# DAILY closes, with a fixed +/-MA_ENVELOPE_PCT% band around it. A
# SEPARATE, standalone alert (own message, own dedup key) — fires when
# TODAY's session high/low touches or breaks the outer band. Reuses
# the daily EMA200 value already computed for the EMA50/200 cross
# feature (main.py's _compute_ema50_200_cross via
# build_momentum_volume_data) — no extra daily-history fetch needed.
# See strategy.check_ma_envelope.
ENABLE_MA_ENVELOPE_ALERTS = False  # CHANGED (per request, 2026-09-10 — "Ei alert stop koro"): stopped. Flip back to True to re-enable.
MA_ENVELOPE_PCT = 14.0               # matches the "Env 200 14 close" indicator shown (period is EMA200, reused from the existing feature above)
MA_ENVELOPE_COOLDOWN_MINUTES = 1440  # once/day per symbol/direction — this is a daily-chart signal, no need to re-alert every scan cycle while price stays outside the band

# ---------- Top Gainers/Losers — 1st 1-min candle (ADDED, per request,
# 2026-08-31 — "arek ta alert dao top gainer looser in 1st 1 minit") ----------
# Standalone report, own SCAN_MODE=top_movers_1min (see main.py's
# run_top_movers_1min / run() dispatch) — meant to run via its own
# cron-job.org trigger a minute or two after market open (09:15 IST),
# once today's very first 1-minute candle (09:15:00-09:16:00) has
# actually closed and is available from Upstox. F&O-stock universe
# only (same as the Opening 15-min Bias report), ranked by % change
# of that first 1-min candle's CLOSE vs the previous trading day's
# closing price (from pivot_cache.json, same prev_close every other
# alert already uses).
TOP_MOVERS_COUNT = 10   # how many symbols to show on each side (gainers / losers)

# ---------- Monthly RSI(14) info line on the EXISTING alert (CHANGED,
# per request — first "ALADA EKTA alert chai kon kon stock 1 month
# time frame e RSI 70 CROSS KORECHE" [a standalone scan], then "charo
# amar ager je alert ache tate monthly rsi ta add kore dao" [folded
# into the existing alert instead]) ----------
# NOT its own scan/SCAN_MODE anymore — computed on-demand only for a
# symbol whose main EMA-cross alert is about to fire (same pattern as
# Bulk/Block deal, PCR, etc. in run_fo_scan/run_nifty500_scan),
# purely informational, never blocks. See
# strategy.get_monthly_rsi_info and telegram_notifier.send_alert's
# monthly_rsi_line.
MONTHLY_RSI_PERIOD = 14
MONTHLY_RSI_CROSS_LEVEL = 70

# How many calendar days of daily history to fetch per symbol before
# resampling to monthly candles. A bare 15-16 monthly closes technically
# satisfies add_rsi's min_periods=14, but that's a barely-warmed-up
# EWM; 1800 calendar days (~5 years) gives ~60 monthly bars, a
# comfortable convergence margin (same "over-provision the lookback"
# approach as BREAKOUT_HISTORY_LOOKBACK_DAYS above).
MONTHLY_RSI_HISTORY_LOOKBACK_DAYS = 1800

# ---------- Swing-Trade Entry Confluence Score (ADDED, per request —
# "ekta perfect swing trade er alert ready kore dao... sob combine
# kore ekta confluence score") ----------
# NOT financial advice — a rules-based technical screener; the
# entry/stop/target it outputs are mechanical results of the rules
# below, not a recommendation to trade. Own SCAN_MODE
# ("swing_entry_scan"), meant to run once/day at/after close, same
# Nifty 500 universe as the other once/day scans. See
# strategy.compute_swing_confluence_score / check_swing_entry_scan
# for exactly how the 5 components are scored and combined.
SWING_EMA_FAST = 20
SWING_EMA_SLOW = 50
SWING_EMA_TREND = 200
SWING_RSI_PERIOD = 14
SWING_ATR_PERIOD = 14
SWING_VOL_AVG_PERIOD = 20
# How many days back (each side) to compare swing lows for the
# "structure" component — is the recent low higher than the one
# before it.
SWING_STRUCTURE_LOOKBACK = 10

# Calendar days of daily history to fetch per symbol. EMA200 needs
# genuine convergence, not just config.SWING_EMA_TREND (200) bars —
# 600 calendar days (~1.6 years) gets ~390-400 trading days, a
# comfortable margin (same over-provisioning idea as
# MONTHLY_RSI_HISTORY_LOOKBACK_DAYS above).
SWING_HISTORY_LOOKBACK_DAYS = 600
# Hard floor before even attempting a score — below this, EMA200
# itself is still mostly warm-up noise, not a real reading.
SWING_MIN_BARS = 220

# Confluence score (see compute_swing_confluence_score's label bands:
# 8-10 STRONG, 6-7.9 GOOD, 4-5.9 MODERATE, <4 WEAK) must be at/above
# this AND must have just crossed up through it today (not merely
# "still above it" from an earlier day) to fire.
SWING_CONFLUENCE_MIN_SCORE = 7.0

# Stop-loss = the recent structure swing low, pulled down by this
# many ATRs as a buffer (so routine noise around the low doesn't stop
# the trade out immediately).
SWING_STOP_ATR_BUFFER = 0.5
# Target = entry + this multiple of (entry - stop) — i.e. the
# risk:reward ratio the target enforces. 2.0 = a 1:2 R:R.
SWING_TARGET_RRR = 2.0


# ---------- Daily 50-EMA cross + MACD cross + RSI scan (added, per
# request 2026-10-09 — "daily time frame e je stock 50 Ema cross korche
# with macd cross and rsi 50 above") ----------
# Standalone once-a-day scan on DAILY candles (SCAN_MODE=daily_ema50_scan,
# own cron trigger — run it after the market closes, e.g. ~16:00-16:30
# IST, so today's daily candle is final). A stock is reported when, on
# TODAY's daily candle, ALL of these hold:
#   1. close crosses ABOVE its 50-day EMA (yesterday's close <= EMA50,
#      today's close > EMA50)
#   2. MACD line crosses ABOVE the MACD signal line (standard 12/26/9)
#   3. RSI(14) > DAILY_EMA50_RSI_MIN
# Bullish only. One alert per stock per day.
DAILY_EMA50_SCAN_ENABLED = True
DAILY_EMA50_PERIOD = 50
DAILY_EMA50_RSI_PERIOD = 14
DAILY_EMA50_RSI_MIN = 50          # RSI must be strictly ABOVE this
# 0 = the MACD cross must happen on TODAY's candle itself (literal
# "both cross together"). N = also accept a MACD cross that happened
# within the last N daily candles (e.g. 2 = today, yesterday or the day
# before) — the 50-EMA cross must still be today's.
DAILY_EMA50_MACD_CROSS_LOOKBACK_DAYS = 0
# Calendar days of daily history per symbol. EMA50 + MACD(26/9) need
# ~100+ candles to settle; 400 calendar days ~ 270 trading days.
DAILY_EMA50_HISTORY_LOOKBACK_DAYS = 400
DAILY_EMA50_MIN_BARS = 120
# Universe: F&O stocks + Nifty 500 (union, no session-time gate).
# If this share of symbols has no TODAY candle yet, the scan stops and
# sends a "candle not ready" notice instead of scanning stale data.
DAILY_EMA50_STALE_ABORT_FRACTION = 0.5
# Send a short "nothing today" message when no stock qualifies, so a
# quiet day is distinguishable from a scan that never ran.
DAILY_EMA50_SEND_EMPTY_NOTICE = True


# ---------- Monthly (1-month) MACD + RSI alert (ADDED 2026-10-19, per
# request — "15 minite eo cross e asbe abar 1 month eo asbe") ----------
# Same rule as the 15-min alert (MACD line crosses signal line + RSI agrees,
# thresholds ALERT_RSI_BULLISH_MIN / ALERT_RSI_BEARISH_MAX above), but on
# MONTHLY candles built from daily history. ONE combined Telegram message
# per day listing the new crosses. Runs automatically ONCE a day from the
# normal scheduled run (first run at/after MONTHLY_ALERT_RUN_AFTER IST), or
# on demand with SCAN_MODE=monthly_scan. Each (symbol, direction, month) is
# alerted once.
MONTHLY_ALERT_ENABLED = True
# False = also look at the current, still-forming month (cross can flip back
# before month end — the alert says "month so far"). True = only a cross on
# the last fully-CLOSED month counts (alerts arrive in the first days of the
# next month).
MONTHLY_ALERT_COMPLETED_ONLY = False
# "fo" = F&O stocks + NIFTY 50/BANK/SENSEX (~215 daily-history calls/day).
# "fo+n500" adds the Nifty 500 list (~700 calls — slow under Upstox limits).
MONTHLY_ALERT_UNIVERSE = "fo"
MONTHLY_ALERT_RUN_AFTER = "16:00"   # IST, so today's daily candle is final
MONTHLY_ALERT_MIN_BARS = 40         # monthly bars needed for MACD(12/26/9) + RSI to settle

# 75-min "position" line reference (see strategy.compute_position_info):
# "previous" = last closed 75-min bar before the alert's own 75-min bar
# (available from the first alert of the day); "first" = the day's 1st
# 75-min bar (09:15-10:30), "forming" until 10:30.
POSITION_75MIN_REFERENCE = "previous"

# 75-min "price above/below EMA50" info line on the 15-min MACD+RSI alert
# (ADDED 2026-10-20, per request — "MACD alert e 75 minite price above EMA 50
# achhe ki na, informative"). Informational ONLY — never blocks an alert.
# Uses the last CLOSED 75-min bar at alert time; needs ~POSITION_75MIN_EMA_MIN_BARS
# of 75-min history (28 days of 1-min cache gives ~95 bars).
POSITION_75MIN_EMA_PERIOD = 50
POSITION_75MIN_EMA_MIN_BARS = 60

# ---------- ONLY THESE 4 ALERTS ARE ACTIVE (2026-10-20, per request) ----------
#   1. 15-min MACD + RSI alert          (SCAN_MODE full / index)
#   2. 1st 15-min opening report        (SCAN_MODE opening_bias_report)
#   3. EMA 50/200 report                (SCAN_MODE ema_cross_report / _evening)
#   4. 1-month MACD + RSI alert         (SCAN_MODE monthly_scan, or auto after 16:00)
# Any other SCAN_MODE a cron-job still sends (breakout_scan, swing_entry_scan,
# daily_ema50_scan, top_movers_1min, consolidation_breakout_scan) now exits
# immediately with no Telegram message. To bring one back, add its name here.
ENABLED_SCAN_MODES = {
    "full",            # Bollinger + commodity MACD + daily/monthly/EOD/day-movers/opening hooks run from this
    "opening_bias_report", "opening_bias_report_30m", "opening_bias_report_1h",
    "daily_scan", "daily_bb", "commodity_bb", "bb_fast", "bb_live", "groww_links", "backtest", "monthly_scan", "eod_report", "alert_stats", "day_movers", "telegram_test",
}
# Dividend / Bonus / Buyback / Order-win alerts (corporate_actions.py).
CORPORATE_ACTIONS_ALERT_ENABLED = False
# The once-a-day "Daily EMA50 + MACD + RSI" scan and every other extra alert
# already default to off through ENABLED_SCAN_MODES above; this just makes it explicit.
DAILY_EMA50_SCAN_ENABLED = False
BREAKOUT_SCAN_ENABLED = False


# ---------- Signal strength / false-signal filter (ADDED 2026-10-21) ----------
# Every MACD+RSI cross is scored on up to 8 weighted confirmations (points, see ALERT_STRENGTH_WEIGHTS) (see
# strategy.compute_alert_strength): MACD vs zero line, RSI strong, 75-min EMA50,
# VWAP, 1st 15-min position, last-day volume, last-day delivery, candle volume.
# Alert is sent only if passed/total >= ALERT_MIN_STRENGTH_RATIO.
#   0    = send every cross (strength still shown)
#   0.5  = MEDIUM and above     0.7 = (default) 70% of the available points    0.75 = STRONG only
ALERT_MIN_STRENGTH_RATIO = 0     # (unused since 2026-10-21 — see ALERT_MIN_OTHERS_RATIO)
ALERT_STRONG_RSI_BULLISH = 60   # mandatory RSI check (BULLISH): RSI >= this
ALERT_STRONG_RSI_BEARISH = 40   # mandatory RSI check (BEARISH): RSI <= this
# A catch-up cross (not on the latest candle) is dropped if MACD has already flipped back.
ALERT_REQUIRE_STILL_VALID = True
# Points per strength check (default 1). MACD zero-line check = 2 and RSI = 2
# (per request 2026-10-21 — "Macd 2 RSI 2"); the other 6 checks 1 each = 10 total.
ALERT_STRENGTH_WEIGHTS = {
    "macd_zero": 1, "rsi": 1, "ema75": 1, "vwap": 1, "first15": 1,
    "volume": 1, "delivery": 1, "candle_volume": 1, "ema920": 1,
    "first30": 1, "monthly_rsi": 1, "daily_rsi": 1,
}
# These checks MUST pass or no alert is sent, whatever the other points add up to
# (per request 2026-10-21 — "MACD RSI lagbei"). A check whose data is missing never blocks.
# Keys are the ALERT_STRENGTH_WEIGHTS keys. Set to () to make everything points-only.
ALERT_MANDATORY_CHECKS = ("candle_volume", "vwap", "rsi")   # 2026-12-11: MUSTs besides the MACD cross + BB close outside: ALERT candle volume > previous candle volume, and VWAP side. Everything else (last-day volume, macd_zero, first30, ...) is a score point only
# Alert rule (2026-10-21, "MACD must ar nicher mot 50% match korle alert asbe"):
# the MACD check is mandatory; of ALL THE OTHER checks (RSI, 75-min EMA50, VWAP,
# 1st 15-min, last-day volume, last-day delivery, candle volume — only those whose
# data exists) at least this share must agree. 0.5 = half.
ALERT_MIN_OTHERS_RATIO = 0

# Alert rule (2026-10-22, "above 6 alert asbe, prochur aschhe"): MACD (zero-line check)
# must pass AND at least ALERT_MIN_CHECKS_PASSED of the ALERT_FULL_CHECK_COUNT checks
# must pass (MACD zero line, RSI, 75-min EMA50, VWAP, 1st 15-min, last-day volume,
# last-day delivery, candle volume, EMA 9/20 = 9 checks, 1 point each). If some data
# does not exist for a symbol (index/commodity: no delivery or volume average) the
# number needed is scaled down in proportion. 7 = "above 6"; use 6 to let one more
# alert through, 8 for stricter. (ALERT_MIN_OTHERS_RATIO above is no longer used.)
ALERT_MIN_CHECKS_PASSED = 0     # 2026-12-11: score is shown but does NOT block (was 7 of 9)
ALERT_FULL_CHECK_COUNT = 9


# ---------- DAILY MACD + RSI alert (ADDED 2026-10-22, "ei sob daily basise MACD RSI") ----------
# ONE combined Telegram message per day (bullish then bearish) listing every
# F&O stock / index whose DAILY MACD crossed its signal line today and that
# passed enough checks (see strategy.check_daily_macd_rsi_scan). Runs once a day
# from the normal scheduled run (first run at/after DAILY_ALERT_RUN_AFTER, weekdays),
# or on demand with SCAN_MODE=daily_scan. MORNING (default, run before 15:45): judges the
# last COMPLETED daily candle; a run at/after 15:45 judges today's own candle.
DAILY_ALERT_ENABLED = True
DAILY_ALERT_RUN_AFTER = "09:25"          # IST — morning, before the market opens (judges the last completed daily candle)
DAILY_ALERT_HISTORY_LOOKBACK_DAYS = 420  # calendar days (~290 trading days: EMA200 warm-up)
DAILY_ALERT_MIN_BARS = 60
# Alert if MACD (zero-line check) passes AND at least this many of the checks pass.
# DAILY_ALERT_FULL_CHECK_COUNT = how many checks exist when all data is available
# (MACD zero, RSI, EMA50, EMA200, EMA 9/20, 1-month high/low, volume, delivery = 8).
DAILY_ALERT_MIN_CHECKS_PASSED = 6
DAILY_ALERT_FULL_CHECK_COUNT = 8
# Add the Nifty 500 cash stocks too ("fo+n500"); default F&O stocks + 3 indices.
DAILY_ALERT_UNIVERSE = "fo"
# If today's daily candle is missing for more than this share of symbols (holiday /
# ran too early) the scan is skipped instead of judging stale data.
DAILY_ALERT_STALE_ABORT_FRACTION = 0.3

# Daily alert: only UP (BULLISH) crosses (2026-10-22, "up only positive chai").
# False = bearish crosses are reported too.
DAILY_ALERT_BULLISH_ONLY = True

# Daily alert: RSI and volume (today's volume > 20-day average) are mandatory too,
# next to the MACD cross + zero-line check (2026-10-22, "MACD+RSI+VOLUME support e alert").
DAILY_ALERT_MANDATORY_RSI_VOLUME = True

# DAILY (MACD+RSI+VOLUME) support line on the 15-min alert (2026-10-22). Informational by
# default. True = a 15-min alert is only sent if the DAILY MACD, RSI and volume all support
# its direction (skipped when the daily data can't be fetched).
ALERT_REQUIRE_DAILY_SUPPORT = False

# Monthly RSI filter: True = alert is NOT sent if Monthly RSI is against the direction
# (bullish needs monthly RSI >= BULL_MIN, bearish needs <= BEAR_MAX). Same 55/45 as the ✅/❌ shown.
ALERT_REQUIRE_MONTHLY_RSI = False   # 2026-12-11: Monthly RSI is INFORMATION only (tick on the alert, +1 score point), never blocks

# True = cash-only (non-F&O) stocks send BULLISH alerts only; F&O stocks send both.
CASH_STOCKS_BULLISH_ONLY = True

# Each stock alerts at most ONCE per day (per direction). True for ANY_DIRECTION = once per
# day in total (a later opposite-direction alert is also blocked).
ALERT_ONCE_PER_DAY = True
ALERT_ONCE_PER_DAY_ANY_DIRECTION = False
# ...but a stock that already alerted today may alert AGAIN if its strength score has gone up by
# at least this many points since its last alert (e.g. 5/9 earlier, 7/9 now = +2).
ALERT_REALERT_IF_SCORE_UP = True
ALERT_REALERT_MIN_IMPROVEMENT = 2

# End-of-day summary: every stock that alerted today, with its move since the alert.
# Sent by the first run at/after EOD_REPORT_RUN_AFTER (IST, weekdays). SCAN_MODE=eod_report re-sends it.
EOD_REPORT_ENABLED = True
EOD_REPORT_RUN_AFTER = "15:40"
MONTHLY_RSI_BULL_MIN = 60
MONTHLY_RSI_BEAR_MAX = 40
# True = if Monthly RSI cannot be calculated (new listing / data fetch failed) the alert is also blocked.
MONTHLY_RSI_BLOCK_IF_MISSING = False   # monthly RSI data na paile alert block hobe na

# DAILY alert: MACD cross may be up to this many daily candles old (1 = last candle only).
DAILY_ALERT_CROSS_LOOKBACK = 3
# Send a short "scan ran, nothing qualified" note when the daily scan finds no alert.
DAILY_ALERT_NOTIFY_WHEN_EMPTY = True

# All 15-min alerts of one run go out as ONE message (symbol + score + chart visible,
# everything else in a tap block). False = one message per alert.
COMBINE_15MIN_ALERTS = True

# 15-min alerts as ONE short list (symbol + score); click a symbol -> jumps to its own detail
# message. Needs a Telegram supergroup (chat id starting -100); otherwise the expandable
# combined message is used. False = always the expandable combined message.
ALERT_LIST_MODE = True   # (old flag, no longer used — see ALERT_MESSAGE_STYLE)
# How a run's 15-min alerts are sent:
#   "single"   = ONE message: short list on top (symbol, score, close, day change, chart), one tap block below
#                with every stock's details  <- default
#   "list"     = short list + a silent detail message per stock; click a name to jump (supergroup only)
#   "expandable" = one message, each stock its own expandable block
ALERT_MESSAGE_STYLE = "single"


# ---------- Daily RSI < 30 (OVERSOLD) alert (ADDED 2026-11-15) ----------
# Once a day (first normal run at/after OVERSOLD_RUN_AFTER, weekdays) ONE combined list of every
# stock whose DAILY RSI(14) on the LAST COMPLETED day is below OVERSOLD_DAILY_RSI_MAX.
# Each row also shows the 1-hour RSI and Monthly RSI (information only - they never block).
# After the close (>= OVERSOLD_EOD_RUN_AFTER) a performance report says how each of those stocks
# moved since the morning alert.
OVERSOLD_ALERT_ENABLED = False   # OFF 2026-11-21 (only-5-alerts mode)
OVERSOLD_DAILY_RSI_MAX = 30
OVERSOLD_RUN_AFTER = "09:30"            # IST
OVERSOLD_UNIVERSE = "fo+n500"           # "fo" = F&O stocks only, "fo+n500" = F&O + Nifty 500 cash stocks
OVERSOLD_HISTORY_LOOKBACK_DAYS = 300    # calendar days of daily candles (RSI warm-up)
OVERSOLD_HOURLY_HISTORY_DAYS = 25       # calendar days of 1-min candles used to build 1-hour bars
OVERSOLD_MAX_STOCKS = 80                # safety cap on list size (lowest RSI kept)
OVERSOLD_EOD_ENABLED = False   # OFF 2026-11-21 (only-5-alerts mode)
OVERSOLD_EOD_RUN_AFTER = "15:40"        # IST

# ---------- 1st 1-HOUR Open=Low/High + sector report (ADDED 2026-11-16) ----------
# Same as the 9:30 "1st 15-min" report, but for the first hour (09:15-10:15): F&O stocks with
# Open=Low (bullish) / Open=High (bearish) over the whole hour, sector wise, + a sector-performance
# report. Sent automatically by the first normal run at/after OPENING_1H_RUN_AFTER (no new cron job).
OPENING_1H_REPORT_ENABLED = True
OPENING_1H_RUN_AFTER = "10:17"   # IST (the 10:15 candle needs a minute or two to be final)


# ---------- 1st 30-MIN Open=Low/High + sector report (ADDED 2026-11-16, "Opening 30 minit report") ----------
# Same as the 9:30 "1st 15-min" and the 10:17 "1st 1-hour" reports, but for the first 30 minutes
# (09:15-09:45): F&O stocks with Open=Low (bullish) / Open=High (bearish) over the whole 30 minutes,
# sector wise, + a sector-performance report for the 1st 30 min. Sent automatically by the first normal
# run at/after OPENING_30M_RUN_AFTER (no new cron job needed). Or on demand: SCAN_MODE=opening_bias_report_30m.
OPENING_30M_REPORT_ENABLED = True
OPENING_30M_RUN_AFTER = "09:47"   # IST (the 09:30 candle closes at 09:45; needs a minute or two to be final)

# ---------- 15-min alert: "stock cross 1st 30-min range" (ADDED 2026-11-16) ----------
# The alert's opening-range check/line now uses the 1st 30-MIN high/low (09:15-09:45) instead of the
# 1st 15-min candle. BULLISH needs the alert candle's close ABOVE that high, BEARISH BELOW that low.
# A "crossed" tag is shown when the close crossed the range on this very candle (or N candles ago).
# 30 = 1st 30-min range (default).  15 = go back to the old 1st 15-min candle check.
ALERT_OPENING_RANGE_MINUTES = 30

# ---------- 15-min alert: "price above VWAP or cross" (ADDED 2026-11-16) ----------
# The VWAP check passes when price is on the right side of the session VWAP (above for BULLISH,
# below for BEARISH). On top of that the alert says whether price CROSSED the VWAP on this candle,
# or within the last VWAP_CROSS_LOOKBACK_CANDLES candles (e.g. "🔀 crossed VWAP just now").
VWAP_CROSS_LOOKBACK_CANDLES = 4

# ---------- Daily RSI 55 cross alert (ADDED 2026-11-17, "daily rsi o alert dao 55 crossed with all conditions") ----------
# The DAILY alert (SCAN_MODE=daily_scan / the morning run) now has a SECOND trigger besides the daily
# MACD cross: the daily RSI(14) CROSSING 55 (previous daily RSI < 55, now >= 55) on the last daily candle
# or up to DAILY_ALERT_CROSS_LOOKBACK-1 candles earlier (RSI still >= 55 now). BEARISH mirror: RSI
# crossing DOWN through ALERT_STRONG_RSI_BEARISH (45) — only if DAILY_ALERT_BULLISH_ONLY is False.
# "All conditions" = exactly the same mandatory checks + minimum score as the MACD-cross daily alert
# (MACD on the right side of zero, RSI, volume, EMA50/200, EMA 9/20, 20-day high, delivery ...).
DAILY_RSI_CROSS_ENABLED = False   # OFF 2026-11-21 (only-5-alerts mode)
DAILY_RSI_CROSS_LEVEL = 55

# ---------- NIFTY 50 / NIFTY BANK / SENSEX in the normal run (ADDED 2026-11-17, "nifty sensex e asche na") ----------
# Before: the normal (full) run SKIPPED the 3 indices and only the separate SCAN_MODE=index cron job
# evaluated them. If that cron isn't running, indices never alert. True = the normal run also evaluates
# them (same 15-min MACD alert rules). Dedupe (alert_state) still stops duplicates.
INDEX_ALERTS_IN_FULL_RUN = True


# ---------- Success-rate package (ADDED 2026-11-18, "success ratio onek kom") ----------
# 1) VWAP side + 1st-30-min-range break are now MANDATORY for the 15-min alert (ALERT_MANDATORY_CHECKS above):
#    bullish only when price is above VWAP AND above the 1st 30-min high; bearish mirror.
#    (A check whose data is missing - e.g. alert candle still inside the 1st 30 min - never blocks by itself.)
# 2) No alerts for candles that START before this time (the 09:15 and 09:30 candles are noisy).
ALERT_NO_ALERT_BEFORE = "09:15"   # CHANGED 2026-11-21: alerts from the 09:15 candle (closes 09:30), i.e. from 09:30 ("" = no limit)
# 3) Market trend filter: bullish alerts are skipped while NIFTY 50 is below its own intraday average price
#    (mean of typical price of today's 15-min candles up to the alert candle), bearish alerts while it is above.
#    Within +-MARKET_TREND_FLAT_PCT of that average = FLAT (both directions allowed). Missing data never blocks.
MARKET_TREND_FILTER = False   # 2026-12-11: Nifty trend does not block
MARKET_TREND_SYMBOL = "NIFTY 50"
MARKET_TREND_FLAT_PCT = 0.03
# 4) Day-end report also says which alerts hit +EOD_TARGET_PCT before -EOD_STOP_PCT (first touch, 1-min data;
#    both inside one minute counts as STOP). This is a fairer "did the alert work" measure than alert price -> close.
EOD_TARGET_PCT = 0.5
EOD_STOP_PCT = 0.5
# 5) Each alert's outcome is stored (alert_state.json -> _alerts_log, kept ALERT_LOG_KEEP_DAYS days) and a stats report
#    (win-rate by direction / time of day / score / Nifty trend / F&O vs cash / Day streak) is sent every
#    ALERT_STATS_WEEKDAY (0=Mon ... 4=Fri) after the EOD summary, or on demand with SCAN_MODE=alert_stats.
ALERT_LOG_KEEP_DAYS = 30
ALERT_STATS_ENABLED = True
ALERT_STATS_WEEKDAY = None   # CHANGED 2026-11-20: None = every trading day (0=Mon ... 4=Fri for one weekday only)


# ---------- SCAN_MODE=stock_list : all stocks sector wise (ADDED 2026-11-18) ----------
# FNO stocks (with lot qty) + CASH stocks (rest of Nifty 500), each with Chart + Screener link.
STOCK_LIST_INCLUDE_NIFTY500 = True   # False = only the F&O stocks


# ---------- "2% move + 1st 15-min range break" alert (ADDED 2026-11-19) ----------
# A stock alerts when BOTH are true on the latest price: day change vs previous close >= ORB15_MOVE_MIN_PCT
# (up for BULLISH, down for BEARISH) AND price is beyond the high/low of today's 09:15 candle (above the high for
# BULLISH, below the low for BEARISH). Stocks only (no indices/commodities), F&O + Nifty 500. Once per day per
# direction. Cash-only stocks follow CASH_STOCKS_BULLISH_ONLY. ONE message per run lists all new hits.
ORB15_MOVE_ALERT_ENABLED = False   # OFF 2026-11-21 ("ORB sorao")
ORB15_MOVE_MIN_PCT = 2.0
# ---- ORB windows (ADDED 2026-11-20): the same "range break + VWAP" alert for the 1st 15-min, 30-min and 1-hour range ----
# Price (latest closed 5-min candle after the window) must close ABOVE the window's high AND ABOVE the session VWAP
# (BULLISH), or below the low AND below VWAP (BEARISH). One summary message per window, once per stock per day per
# direction per window. min_pct = minimum day change vs previous close, min_vol_ratio = window volume vs the same
# window's average of the previous days (0 = no volume condition). Remove a window from the dict to switch it off.
ORB_WINDOWS = {
    15: {"min_pct": 0, "min_vol_ratio": 1.5},   # min_pct 0 = no % move condition (changed 2026-11-20)
    30: {"min_pct": 0, "min_vol_ratio": 1.5},
    60: {"min_pct": 0, "min_vol_ratio": 1.5},
}
ORB_REQUIRE_VWAP = True
ORB_REQUIRE_EMA = True      # price must also be above (bullish) / below (bearish) the 15-min EMA50
ORB_EMA_PERIOD = 50
# "Good volume" (ADDED 2026-11-20): today's 09:15 candle volume must be >= ORB15_MIN_VOL_RATIO x the average 09:15 candle
# volume of the previous ORB15_VOL_LOOKBACK_DAYS days (needs >= ORB15_VOL_MIN_DAYS days of history, else no alert unless
# ORB15_VOL_MISSING_PASSES = True). ORB15_MIN_VOL_RATIO = 0 switches the volume condition off.
ORB15_MIN_VOL_RATIO = 2.0
ORB15_VOL_LOOKBACK_DAYS = 10
ORB15_VOL_MIN_DAYS = 3
ORB15_VOL_MISSING_PASSES = False
# False = only BULLISH (up-move) alerts; True = also BEARISH (down-move, below the 15-min low) alerts.
ORB15_BEARISH_ENABLED = True


# ---------- Monthly / Daily RSI = OPTIONAL POINTS, not a filter (ADDED 2026-11-19) ----------
# Before: Monthly RSI (bullish >= 55 / bearish <= 45) BLOCKED the alert. Now it is just +1 point in the score
# (pass = +1, fail = 0, no data = ignored). Same for Daily RSI (bullish >= ALERT_STRONG_RSI_BULLISH, bearish <=
# ALERT_STRONG_RSI_BEARISH). The score total grows (9 -> up to 11) and ALERT_MIN_CHECKS_PASSED scales with it.
# Want the old hard filter back?  ALERT_REQUIRE_MONTHLY_RSI = True.
ALERT_MONTHLY_RSI_AS_POINT = True
ALERT_DAILY_RSI_AS_POINT = True

# ---------- Day-end summary: chart list (ADDED 2026-11-19) ----------
# Right after the DAILY ALERT SUMMARY a second message lists every alerted stock with its Chart link (+ result %).
EOD_CHART_LIST_ENABLED = False   # OFF 2026-11-21 (only-5-alerts mode)

# ---------- TOP 10 GAINERS / LOSERS of the day (ADDED 2026-11-19) ----------
# F&O stocks ranked by latest price vs previous close, with sector + Chart. Sent automatically by the first normal
# run at/after each time below (within DAY_MOVERS_WINDOW_MIN minutes), or on demand: SCAN_MODE=day_movers.
DAY_MOVERS_ENABLED = True
DAY_MOVERS_COUNT = 10
DAY_MOVERS_AUTO_TIMES = ("15:40",)   # IST
DAY_MOVERS_WINDOW_MIN = 90


# ---------- Bollinger Band close + RSI 70/30 + Supertrend alert (ADDED 2026-11-21) ----------
# Summary-report only (one message per scan run). 15-min candles, stocks only.
#  BREAK    : candle CLOSES above the upper Bollinger band with RSI >= BB_RSI_UPPER and Supertrend support
#             (uptrend, close above the Supertrend line) -> BULLISH; mirror below the lower band, RSI <= BB_RSI_LOWER,
#             Supertrend downtrend -> BEARISH.
#  RE-ENTRY : after a BREAK alert today, when the same stock's candle closes back INSIDE the band -> second summary.
BB_ALERT_ENABLED = True
BB_PERIOD = 20
BB_STD = 1.2   # 2026-12-03: back to 1.2 (old strategy restored)
BB_RSI_PERIOD = 14
ST_PERIOD = 10
ST_MULT = 3.0
BB_REQUIRE_SUPERTREND = False   # 2026-11-24: Supertrend tick is information only
BB_BEARISH_ENABLED = True       # cash stocks still follow CASH_STOCKS_BULLISH_ONLY
BB_REENTRY_ALERT = False   # OFF 2026-11-22 (apatoto re-entry bondho)
BB_MIN_BARS = 30


# ---------- ONLY-5-ALERTS MODE (2026-11-21, per request) ----------
# ON : 1) ORB 15/30/60-min + VWAP (+EMA50, volume)   2) Bollinger band + RSI + Supertrend
#      3) Daily MACD+RSI+volume alert and Monthly MACD+RSI alert   4) Day-end performance report + win-rate stats
#      5) Top gainers / losers report
# OFF: the 15-min MACD alert (stocks, indices, commodities) and every other report.
# To bring the 15-min MACD alert back: MACD15_ALERT_ENABLED = True (and add "index" to ENABLED_SCAN_MODES).
MACD15_ALERT_ENABLED = True   # 2026-11-24: ON again (stocks) - now needs the Bollinger condition below

# ---- 2026-11-21 update ----
OPENING_15M_REPORT_ENABLED = True       # 1st 15-min Open=Low/High + sector report (auto from a normal run; same report as SCAN_MODE=opening_bias_report)
OPENING_15M_RUN_AFTER = "09:31"
BB_INCLUDE_INDICES = True               # NIFTY 50 / NIFTY BANK / SENSEX Bollinger alerts
BB_INCLUDE_COMMODITIES = True           # commodity Bollinger alerts
MACD15_ALERT_COMMODITIES = True         # commodities keep the 15-min MACD alert even though MACD15_ALERT_ENABLED is False
BB_REQUIRE_R1S1 = False          # ADDED 2026-11-22: bullish close must also be above R1, bearish below S1 (floor pivots of the previous day)
BB_VOL_GOOD_RATIO = 1.5      # candle volume vs avg of the last 20 candles: >= this shows a tick on the alert (informational)

# Result / dividend line on the Bollinger alert (ADDED 2026-11-22) — from Yahoo Finance via yfinance ("SYMBOL.NS").
# Best effort: if Yahoo has no date (or is unreachable) the line is simply left out.
CORP_EVENTS_ENABLED = True
CORP_EVENTS_RESULT_DAYS = 45       # show the next result date if it falls within this many days
CORP_EVENTS_DIVIDEND_DAYS = 30     # show the ex-dividend date if within this many days (or up to 3 days ago)

# F&O stocks: lot size (qty) + ATM call/put price + IV on the Bollinger alert (ADDED 2026-11-22), from Upstox option chain.
ATM_OPTION_INFO_ENABLED = True

# 15-min Bollinger alert also fires when the FIRST or SECOND 5-min candle inside a 15-min candle already closed outside the
# band (+RSI +Supertrend +R1/S1) even if the 15-min candle later closes back inside (ADDED 2026-11-22).
BB_FIRST2_5MIN_ENABLED = False   # OFF 2026-11-23: alert only on the 15-min candle CLOSE

# ---------- Daily Bollinger band report (ADDED 2026-11-22) ----------
# Every morning: F&O stocks whose last COMPLETED daily candle closed above the daily upper Bollinger band
# (BB_PERIOD, DAILY_BB_STD) with daily RSI(14) > DAILY_BB_RSI_MIN. Runs on the first normal run at/after DAILY_BB_RUN_AFTER.
DAILY_BB_ENABLED = True
DAILY_BB_RUN_AFTER = "09:00"
DAILY_BB_RSI_MIN = 0    # 2026-11-24: RSI is information only (set 65 to make it a must again)
DAILY_BB_STD = 2.0
DAILY_BB_HISTORY_DAYS = 180
DAILY_BB_UNIVERSE = "fo"            # "fo" or "fo+n500"
DAILY_BB_INCLUDE_LOWER = False      # True = also list closes below the lower band with RSI < 35
DAILY_BB_NOTIFY_WHEN_EMPTY = True
DAILY_BB_EVENING_ENABLED = True     # ADDED 2026-11-22: a second report after the close with TODAY's daily candle
DAILY_BB_EVENING_RUN_AFTER = "15:45"
DAILY_BB_EVENING_UNTIL = "17:30"    # retried every run until today's daily candle is available
OPTION_MAX_OI_ENABLED = True        # ADDED 2026-11-22: Max Call OI / Max Put OI strike (+price, OI, change vs yesterday, PCR) on F&O Bollinger alerts

# ---- Bollinger alert message size (2026-11-23: "message onek boro, choto koro") ----
# Always shown: price, band, RSI, R1/S1 tick, Supertrend tick. Extras below are OFF/short by default.
BB_MSG_MACD = False
BB_MSG_VOL = False                 # candle-volume ratio is misleading on the 09:15 candle, so off
BB_MSG_1M = False
BB_MSG_OPTIONS = "short"           # F&O only: "short" = 1 line (lot, ATM CE/PE, IV, max OI strikes), "full" = 2 lines, "off"
BB_MSG_EVENTS = True               # result / dividend line, only when a date is found
BB_MSG_NEWS = False                # News / Result-Dividend links

# ---- 1st 15-min candle 2% move alert (ADDED 2026-11-23) ----
# Stocks whose FIRST 15-min candle (09:15-09:30) closes >= MOVE15_MIN_PCT % above/below the previous close.
# One summary message (first run after 09:30), once per stock per day per direction, until MOVE15_UNTIL.
MOVE15_ALERT_ENABLED = False   # OFF 2026-11-23 (move % is now shown inside the Bollinger alert instead)
MOVE15_MIN_PCT = 2.0
MOVE15_BEARISH_ENABLED = True       # cash stocks still follow CASH_STOCKS_BULLISH_ONLY
MOVE15_UNTIL = "10:30"


# ---------- 2026-11-24: Bollinger inside the 15-min MACD/score alert; fewer alerts ----------
# The 15-min MACD alert (stocks + commodities) is sent only when a Bollinger-qualified candle exists among the last
# MACD_BB_LOOKBACK closed candles up to the signal candle. A candle qualifies when:
#   - >= BB_CANDLE_OUTSIDE_PCT % of its range (low..high) is outside the band (BB_PERIOD, BB_STD) and it closes outside
#   - the previous candle has the SAME colour (green->green above the upper band, red->red below the lower band)
#   - candle volume >= BB_MIN_VOL_RATIO x the 20-candle average (skipped when there is no volume data)
# RSI, R1/S1 and Supertrend are shown as information only.
MACD_REQUIRE_BB = True
MACD_BB_LOOKBACK = 3              # signal candle + 2 earlier candles
BB_CANDLE_OUTSIDE_PCT = 80        # 100 = whole candle outside
BB_PREV_SAME_COLOR = True
BB_MIN_VOL_RATIO = 1.5
BB_RSI_REQUIRED = False           # True = RSI >= BB_RSI_UPPER / <= BB_RSI_LOWER becomes a must again
MACD15_ALERT_INDICES = False      # indices keep the standalone Bollinger alert instead
BB_ALERT_STOCKS = False           # standalone Bollinger alert for stocks OFF (it is inside the MACD alert now)
BB_STANDALONE_COMMODITIES = False # commodities get BB inside their MACD alert

# ---------- 2026-11-24: Top-5 gainers / losers reports ----------
# vs previous close: LAST DAY (previous trading day vs the day before) ~09:00, 1st 15-min ~09:31, 30-min ~09:47, 1-hour ~10:17.
TOP5_ENABLED = True
TOP5_COUNT = 5
TOP5_SCHEDULE = {"day": "09:00", "15": "09:30", "30": "09:45", "60": "10:17"}   # IST, first run at/after the time


# ---------- 2026-11-24 (v71): BB and MACD are SEPARATE alerts again ----------
MACD_REQUIRE_BB = True            # 2026-12-11: MACD alert needs a candle CLOSED OUTSIDE the BB band (signal candle or the 2 before it; green above upper for BUY, red below lower for SELL); wick/RSI/etc. stay info
MACD_BB_USE_RULES = True          # True = BB condition = BB_RULES['stock_15'] (same as the BB alert); False = old BB_CANDLE_OUTSIDE_PCT / same-colour / volume 1.5x check
BB_ALERT_STOCKS = False           # 2026-12-09: NO separate BB alert for stocks - the MACD alert is the final alert, BB is only information inside it
BB_STANDALONE_COMMODITIES = True  # commodities: separate Bollinger alert too (plus their MACD alert)
BB_RSI_REQUIRED = True            # RSI >= 70 (bullish) / <= 30 (bearish) is a MUST for STOCKS ...
BB_RSI_INFO_ONLY_KINDS = ("index", "commodity")   # ... but only information for index / commodity
EOD_SPLIT_BY_TYPE = True          # day-end performance: MACD / Bollinger / ORB-move reported separately

BB_MSG_OPTIONS = "full"   # 2026-11-24: inside the tap block: Lot, ATM CE/PE + IV, max Call/Put OI strikes

# ---- 2026-11-24: commodity Bollinger alert on 5-min candles too (5-min AND 15-min) ----
BB_5MIN_COMMODITIES = False
BB_5MIN_LOOKBACK = 3     # last 3 closed 5-min candles are checked each run (the cron runs every 15 min)

# ---- 2026-11-24: commodity + index: MACD alert OFF, only the Bollinger alert stays ----
MACD15_ALERT_COMMODITIES = False
MACD15_ALERT_INDICES = False

# ---- 2026-11-25 ----
BB_MAX_WICK_PCT = 10        # BB candle: total wick at most 10% of the candle range (almost no wick). 0 = none at all, higher = looser
BB_MACD_MIN_GAP = 0         # BB alert: MACD must be on the signal's side AND |MACD - signal| >= this (0 = just the side). NOTE: price units -
                            # on a Rs 300 stock the gap is usually < 1, so 4 lets only big-price stocks / index / commodity through.
DAILY_BB_PERF_ENABLED = True   # daily BB report also shows how earlier daily-BB signals did: close of the outside candle -> band touch
DAILY_BB_PERF_DAYS = 10        # look at signals of the last N trading days

# 2026-11-25: MACD divergence as a % of price (fair for every stock): |MACD - signal| >= this % of the candle close.

# ---- 2026-11-25: BB alert = first priority ----
# SCAN_MODE=bb_fast (own cron, own GitHub concurrency group) scans F&O + index + commodity for the Bollinger alert ONLY, so it is
# not stuck behind the long full scan. With BB_IN_FULL_RUN = False the normal "full" run no longer scans those for BB (it still
# does the Nifty 500 cash stocks). Set True only if you do NOT use the bb_fast cron.
BB_IN_FULL_RUN = False

# ---- 2026-11-25: BB-ONLY MODE ("BB alert rekhe baki off") ----
# True : the normal cron run (SCAN_MODE=full, e.g. 1,16,31,46) does ONLY the Bollinger alert (F&O + index + commodity + Nifty 500 cash),
#        plus the Daily BB report and the day-end performance report. MACD alerts, opening / top-5 / day-mover / daily / monthly
#        reports, corporate actions, bulk deals ... are all OFF. One cron is enough, no workflow change needed.
# False: everything runs as before.
BB_ONLY_MODE = True
BB_ONLY_INCLUDE_N500 = False   # cash (Nifty 500, non-F&O) stocks OFF 2026-11-27: no cash top-5, no cash BB/RSI alerts
BB_IN_FULL_RUN = True

BB_FIRST_OUTSIDE_ONLY = True    # previous candle must have closed INSIDE the band

# ---- 2026-11-25: BB alert only on the FIRST candle that closes outside the band ----
# The previous candle must have closed INSIDE its own band (so a stock that has been outside the band for several candles
# never alerts late). Same rule for the daily BB report. False = old behaviour.
BB_FIRST_CANDLE_ONLY = True

# ---- 2026-11-25 (v86) ----
BB_ONE_PER_DIRECTION = True   # same stock: after a BB alert, the next one (same direction) needs a candle close back INSIDE the band first; a direction change (bullish <-> bearish) alerts at once. Per day, per timeframe
BB_5MIN_INDICES = False

# ---- 2026-11-25 (v88): MACD must really CROSS ----
BB_MACD_CROSS_REQUIRED = True    # MACD line crossed its signal line on the BB candle or within BB_MACD_CROSS_LOOKBACK candles
BB_MACD_CROSS_LOOKBACK = 3       # 1 = the cross must be on the BB candle itself
BB_MACD_CROSS_GENUINE = True     # gap now >= gap on the cross candle (momentum still growing, not a fading touch)
BB_MACD_MIN_GAP_PCT = 0          # extra minimum gap (% of price); 0 = a cross is enough

# ---- 2026-11-25 (v89): MACD is INFORMATION only on the BB alert ----
# False = no MACD condition at all (the alert shows MACD, whether it crossed and how many candles ago, with a tick).
# True  = the old rule: MACD on the signal's side (+ BB_MACD_MIN_GAP_PCT) and, with BB_MACD_CROSS_REQUIRED, a genuine cross.
BB_MACD_REQUIRED = False

# ---------- 2026-11-26 (v90): NEW BB RULES (per timeframe / kind) ----------
# The candle must CLOSE outside the Bollinger band (BB_PERIOD, BB_STD). Then, per rule: must / information.
#   wick_max   : total wick (upper+lower) as % of the candle range; a bigger wick = this candle is skipped and the NEXT candle
#                (if it also closes outside the band and is solid) alerts instead (back-to-back two candles only)
#   rsi_must   : RSI >= BB_RSI_UPPER (bullish) / <= BB_RSI_LOWER (bearish)
#   macd_must  : MACD crossed its signal line within the last BB_MACD_CROSS_LOOKBACK candles (and is still on that side)
#   vol_must   : candle volume > BB_VOL_VS_PREV_MIN x the previous candle's volume (no volume data, e.g. index = passes)
#   same_color : previous candle has the same colour (green->green / red->red)
BB_RULES = {
    # FINAL (2026-11-28): close outside the band + RSI + MACD side are MUST; volume / wick / % outside / previous-candle colour are NOT conditions
    "stock_15":    {"rsi_hi": 60, "rsi_lo": 40, "wick_max": 20, "outside_min": 40, "rsi_must": False, "macd_must": True, "macd_cross": False, "macd_cross_n": 6, "vol_must": False, "wick_must": False, "outside_must": False, "move_must": False, "same_color": False},   # 90 chosen F&O stocks, 15-min
    "comm_idx_15": {"rsi_hi": 60, "rsi_lo": 40, "wick_max": 20, "outside_min": 25, "rsi_must": True, "macd_must": True, "macd_cross": False, "macd_cross_n": 6, "vol_must": False, "wick_must": False, "outside_must": False, "move_must": False, "same_color": False},   # commodity + index, 15-min
    "comm_idx_5":  {"rsi_hi": 60, "rsi_lo": 40, "wick_max": 100, "outside_min": 20, "rsi_must": True, "macd_must": False, "macd_cross": False, "macd_cross_n": 6, "vol_must": False, "wick_must": False, "outside_must": True, "move_must": False, "any_one": False, "same_color": False},   # commodity (from 17:00) + index, 5-min
}
BB_RSI_UPPER = 60
BB_RSI_LOWER = 40
BB_MACD_CROSS_LOOKBACK = 3     # cross on the BB candle or within the 2 candles before it
BB_MACD_CROSS_GENUINE = True   # gap now >= gap on the cross candle (not a fading touch)
BB_VOL_VS_PREV_MIN = 1.0
BB_NEXT_CANDLE_IF_WICK = True

BB_QUIET_CANDLES = 0   # 0 = no "first candle" requirement: any candle that closes outside the band with all MUSTs alerts; repeats are blocked by the re-arm rule (price must close back inside the band first)

BB_MACD_NEED_CROSS = False   # False = MACD only has to be above signal (bullish) / below (bearish); True = a fresh cross within BB_MACD_CROSS_LOOKBACK candles is a must

# ---- BB alerts only for the day's top movers (2026-11-27) ----
BB_TOP5_ONLY = False      # OFF 2026-11-28: no top-5 gainer/loser list, no top-5 filter
BB_TOP5_WINDOWS = ["15"]   # top-5 lists are built from the FIRST 15 MINUTES only (09:15-09:30), sent at TOP5_SCHEDULE["15"]; add "30" to also use the first 30 minutes

BB_MOVE_FILTER = False    # OFF 2026-11-28: no 2-5% move filter
BB_MOVE_MIN_PCT = 2
BB_MOVE_MAX_PCT = 5
BB_TOP5_APPLY_MAX = False   # False = top-5 stocks (first 15 min) get BB alerts even above 5% move; True = they also stop at BB_MOVE_MAX_PCT

# ---- 15-min RSI alert for the top-5 stocks, with MONTHLY RSI support (2026-11-27) ----
RSI75_ALERT_ENABLED = False   # OFF 2026-11-28
RSI75_UPPER = 75                 # bullish: 15-min RSI above this
RSI75_LOWER = 25                 # bearish: 15-min RSI below this
RSI75_MONTHLY_BULL_MIN = 60      # bullish needs monthly RSI >= this ("support")
RSI75_MONTHLY_BEAR_MAX = 40      # bearish needs monthly RSI <= this
RSI75_TOP5_ONLY = True           # only today's top-5 stocks (F&O list + cash list, first 15 minutes)

BB_MAX_LOT_SIZE = 500     # F&O stocks whose lot size is ABOVE this get no BB / RSI alert and no top-5 slot (0 = off); indices/commodities are not affected

# ---- speed (2026-11-27) ----
BB_PREFILTER_QUOTES = False   # not needed: the stock universe is fixed (80 chosen + up to 10 from the RSI summary)
BB_5MIN_PARALLEL = False      # commodity/index 5-min pass runs at the same time as the 15-min stock pass

# ---- ONLY these 80 F&O stocks get BB / RSI alerts, top-5 and the daily BB report (2026-11-28, chosen by the user) ----
# Empty list [] = all F&O stocks. Indices and commodities are not affected.
BB_STOCK_WHITELIST = [
    "AXISBANK", "BAJAJFINSV", "BAJFINANCE", "BSE", "ICICIBANK", "MUTHOOTFIN", "SBICARD", "SBIN",
    "APLAPOLLO", "BDL", "CUMMINSIND", "HAL", "MAZDOCK", "SUPREMEIND", "ACUTAAS", "ALKEM",
    "AUROPHARMA", "CIPLA", "DIVISLAB", "DRREDDY", "FORTIS", "GLENMARK", "LAURUSLABS", "LUPIN",
    "MANKIND", "MAXHEALTH", "SUNPHARMA", "TORNTPHARM", "ZYDUSLIFE", "BAJAJ-AUTO", "HEROMOTOCO", "HYUNDAI",
    "M&M", "MARUTI", "TVSMOTOR", "BRITANNIA", "HINDUNILVR", "TATACONSUM", "UNITDSPR", "ASIANPAINT",
    "DIXON", "TITAN", "ADANIENT", "HINDALCO", "JINDALSTEL", "JSWSTEEL", "DMART", "RELIANCE",
    "ADANIENSOL", "ADANIGREEN", "PIDILITIND", "SOLARINDS", "DLF", "GODREJPROP", "LODHA", "OBEROIRLTY",
    "ADANIPORTS", "GRASIM", "SHREECEM", "ULTRACEMCO", "LT", "BHARTIARTL", "PAGEIND", "CHOLAFIN",
    "HDFCBANK", "ICICIGI", "PAYTM", "POLYCAB", "WAAREEENER", "APOLLOHOSP", "BOSCHLTD", "FORCEMOT",
    "GODREJCP", "INFY", "KPITTECH", "TATAELXSI", "TCS", "BLUESTARCO", "VOLTAS", "PIIND",
]

# ---- FINAL SYSTEM (2026-11-28) ----
BB_5MIN_COMMODITY_FROM = "17:00"     # commodity 5-min BB alert only from this time (index 5-min runs in its normal session)
BB_MACD_CROSS_SCAN = 300             # how far back (candles) the "last MACD cross" shown in the alert is searched
RSI_SUMMARY_ENABLED = True           # end-of-day RSI summary report; its top 10 get BB alerts the next trading day
RSI_SUMMARY_RUN_AFTER = "15:45"
RSI_SUMMARY_UNTIL = "17:30"          # retried every run until today's daily candles are available
RSI_SUMMARY_WEEKLY_MIN = 70
RSI_SUMMARY_MONTHLY_MIN = 60
RSI_SUMMARY_TOP_N = 10


# 2026-11-28: ONE timeframe for every Bollinger alert (stocks, indices, commodities): 10-minute candles.
# Candles are counted from the session start (stocks/index 09:15, MCX 09:00). 5-min passes are OFF.
BB_TF_MINUTES = 15   # 2026-11-30: back to 15-min candles (was 10)
BB_5MIN_COMMODITIES = False
BB_5MIN_INDICES = False
BB_5MIN_PARALLEL = False

# bb_live = one long-running job that scans a few seconds after every candle close (see main._run_bb_live)
BB_LIVE_DELAY_SEC = 6       # seconds after the candle close before the pass starts
BB_LIVE_LAG_RETRIES = 12    # re-ask Upstox (3 s apart) when the last 1-min bar is not published yet

# 2026-11-29: ORB 15-min alert on the 10-min BB pass: range = 09:15-09:30 high/low, a 10-min candle (from the 2nd, 09:25-09:35) must
# CLOSE beyond it AND on the right side of the session VWAP. Stocks only (the 90 chosen), once per stock per day per direction.
ORB10_ENABLED = False   # 2026-11-29: NO separate ORB alert - ORB 15m is only an info line inside the BB alert
ORB10_MIN_WINDOW_BARS = 13   # of the 15 one-minute bars of 09:15-09:30

# 2026-11-29: the F&O "Opening 15-min Bias" list (Open = Low / Open = High, sector wise) comes back: once a day at ~09:31 from the live job.
# Only that list (no sector gainers/losers message).
OPENING_BIAS_LIVE = True
OPENING_BIAS_ONLY_CHOSEN = True   # the 09:31 Opening-15-min list covers only the 80 chosen stocks + the 10 RSI-summary stocks (90)
# 2026-11-30: MUST - a stock BB alert needs the candle close beyond the 09:15-09:30 range (bullish above its high, bearish below its low)
ORB10_MUST = False   # 2026-12-09: info only

# 2026-12-01: tighter BB alert. RSI 69/31 (must), signal-side wick <= 10% of the candle (must, see BB_RULES wick_max), ORB 15 (ORB10_MUST) and VWAP (below) are MUST.
VWAP_MUST = False   # 2026-12-09: info only

# 2026-12-01: no alert when the alert candle itself already moved this much (open -> close, %): the move is over, entry would be late. 0 = off
BB_MAX_CANDLE_MOVE_PCT = 2.0


# ---------- 2026-12-03: PULLBACK / RE-ENTRY entry mode ----------
# "pullback": the price first closes OUTSIDE the BB (BB_STD) -> silent; the FIRST candle that closes back INSIDE the band alerts,
# if it still holds the opening 15-min range (ORB), RSI holds the 50 line (bullish >= BB_PB_RSI_MID, bearish <=), close is on the
# right side of VWAP, MACD side / volume vs previous candle / candle move per BB_RULES + BB_MAX_CANDLE_MOVE_PCT.
# "outside": the old rule (alert when the candle closes outside the band).
BB_ENTRY_MODE = "outside"
BB_PB_RSI_MID = 50
BB_PB_WICK_BREAK = True   # True: a candle whose high (bullish) / low (bearish) went outside the band but CLOSED inside also alerts (same candle)

# 2026-12-03: MCX commodities get BOTH 5-min and 15-min alerts in the live loop (5-min has its own alert state / re-arm).
COMMODITY_5MIN_LIVE = False   # 2026-12-08: 5-min alerts OFF

# 2026-12-03: ADDITIONAL alert - BB(2) re-entry reversal. Price closed outside the band(2) -> the first candle that closes back
# INSIDE: red candle from the top = SELL, green candle from the bottom = BUY. Everything else (ORB/VWAP/RSI/MACD/volume) is info.
BB2_REVERSAL_ENABLED = True
BB2_STD = 1.2

# 2026-12-03: commodity 15-min BB alert - if price CROSSED the session VWAP on the alert candle, RSI and MACD are information only
# (not must). Other musts (close outside band, 25% outside, volume, candle move) still apply. False = old rule.
BB_COMM_VWAP_CROSS_RELAX = False   # 2026-12-08: RSI 70/30 + MACD cross stay MUST (no VWAP-cross relaxation)

# ---------- 2026-12-04 ----------
# Commodity 5-min: a candle that closes OUTSIDE the band (BB_STD) alerts, and so does the first candle that closes back INSIDE it
# (red from the top = SELL / green from the bottom = BUY), when at least ONE of MACD cross / RSI / volume holds ("any_one" rule).
COMM5_INSIDE_ENABLED = False
BB_ANY_MACD_CROSS_AGE = 2        # a MACD cross within the last N candles (signal direction) counts as "MACD cross"
# Low-liquidity filter on the chosen stocks: average daily traded value (Rs crore, last BB_LIQ_DAYS trading days) below this = no alerts.
BB_MIN_AVG_TURNOVER_CR = 100
BB_LIQ_DAYS = 10

# 2026-12-04: the BB(2) reversal alert is OFF for stocks (commodity / index keep it). True = stocks get it too.
BB2_REVERSAL_STOCKS = True    # 2026-12-08: stocks get the reversal alert too

# 2026-12-04: reversal (first candle closing back INSIDE the band after an outside close) = 15-min candle only, for stocks + index +
# commodities, with band BB2_STD = 1.2 (same as BB_STD). The 5-min commodity inside/reversal alert (COMM5_INSIDE_ENABLED) is OFF.

# 2026-12-04 (later): stock reversal OFF (BB2_REVERSAL_STOCKS = False). Commodity 5-min reversal OFF (COMM5_INSIDE_ENABLED = False,
# and BB2 reversal is 15-min only). Reversal now runs ONLY for index + commodity on the 15-min candle.

# 2026-12-04 (stock alert tighter): stock_15 rule = candle >= 40% outside the band, RSI 65/35, MACD must have CROSSED its signal line
# (on the alert candle or within BB_MACD_CROSS_LOOKBACK-1 candles before it, and still on that side), signal-side wick <= 20%, VWAP must
# support (VWAP_MUST = True, unchanged). Volume > previous candle and ORB stay MUST as before. Index/commodity rules untouched.

# 2026-12-05: consolidation break = INFORMATION only on the BB alert (stock + commodity; index not included). Box = high/low of the
# BB_CONSOL_LOOKBACK candles before the alert candle; "tight" when the box range <= BB_CONSOL_ATR_MULT x ATR(BB_CONSOL_ATR_PERIOD),
# so each stock / commodity is judged by its own normal candle size. It never blocks an alert; the message shows tick / cross.
BB_CONSOL_INFO = True
BB_CONSOL_LOOKBACK = 12
BB_CONSOL_ATR_PERIOD = 14
BB_CONSOL_ATR_MULT = 3.0

# 2026-12-05: support / resistance ZONES of the last ~20 trading days = INFORMATION only on the BB alert (stock + commodity; index not
# included). Closes are binned BB_ZONE_BIN_ATR x ATR(14) wide; a bin where price spent >= BB_ZONE_MIN_CANDLES candles on >=
# BB_ZONE_MIN_DAYS different days is a zone (neighbouring bins merge). Never blocks an alert. Needs ~20 days of 15-min history
# (HISTORICAL_1MIN_LOOKBACK_DAYS = 28 calendar days gives about that).
BB_ZONE_INFO = True
BB_ZONE_DAYS = 20
BB_ZONE_BIN_ATR = 2.0
BB_ZONE_MIN_CANDLES = 20
BB_ZONE_MIN_DAYS = 3

# 2026-12-05 (S/R levels, best version): swing (rejection) levels are joined with the time zones above. A swing high / low = the extreme
# of BB_ZONE_PIVOT_BARS candles on each side; swing points within BB_ZONE_PIVOT_ATR x ATR of each other form one level when there are
# at least BB_ZONE_MIN_TOUCHES of them. Still INFORMATION only. "(N touch)" in the message = number of swing points in that level.
BB_ZONE_PIVOT_BARS = 10
BB_ZONE_PIVOT_ATR = 1.5
BB_ZONE_MIN_TOUCHES = 3
BB_ZONE_MAX_SWING_LEVELS = 6   # keep only the 6 most-touched swing levels (plus the time zones)

# 2026-12-05: SHORT BB message (header + price/RSI line + one tick line + one S/R line on top, 3-4 lines inside the tap). False = old long message.
BB_MSG_COMPACT = False

# ---------- Backtest (SCAN_MODE=backtest, see backtest.py) ----------
BACKTEST_MONTHS = 6
BACKTEST_INDICES = ["NIFTY 50", "SENSEX"]
BACKTEST_LOTS = {"NIFTY 50": 65, "SENSEX": 20}
BACKTEST_DELTA = 0.5            # ATM option proxy: option P&L ~ delta x index points x lot
BACKTEST_MAX_LOSS_RS = 500
BACKTEST_COST_PER_TRADE = 60    # brokerage + charges + slippage guess, Rs per round trip

# ---------- 2026-12-08 ----------
# Option-chain OI activity (information only): per strike near spot, OI change vs previous day's close and option price change ->
# Put writing / Call writing / Call unwinding / Put unwinding (+ short covering). Shown on the alert with Max Put OI (support) / Max Call OI (resistance).
OI_ACTIVITY_ENABLED = True
OI_ACTIVITY_RANGE_PCT = 5.0     # strikes within +-5% of spot are summed
BB_CONSOL_INDEX = True          # consolidation break-out info line for Nifty / Sensex too

# 2026-12-09: BB reversal alert fires only if the previous N candles were 100% OUTSIDE the band (whole candle incl. wick: low above the upper
# band for a SELL from the top, high below the lower band for a BUY from the bottom) and this candle closes back inside. 0 = old rule.
BB2_PREV_FULL_OUTSIDE = 2
BB2_PREV_FULL_MODE = "any"     # "any" = ager 2 candle er moddhe jekono ekta 100% baire thakle hobe; "all" = duto-i

# 2026-12-10: Bollinger (band er baire close / reversal) counts as +1 point in the alert score (passed/total) but never blocks:
# the alert gate (ALERT_MIN_CHECKS_PASSED of ALERT_FULL_CHECK_COUNT) ignores this point.
ALERT_BB_AS_POINT = True

# 2026-12-11: last-day volume must beat the average DAILY volume of the N trading days before it (5 = last week). 0 = old 20-day average.
ALERT_VOLUME_AVG_DAYS = 0   # 2026-12-11: 5-day average dropped (0 = last-day volume vs 20D avg, info/score point only)


# 2026-12-12: STOCK BB reversal alert is ON (no standalone BB break alert for stocks). MACD and VWAP must SUPPORT the direction
BB2_REVERSAL_STOCKS = True
BB2_STOCK_MACD_SUPPORT = True     # BUY: MACD line > signal at the alert candle; SELL: MACD line < signal
BB2_STOCK_VWAP_SUPPORT = True     # BUY: close above session VWAP; SELL: close below
BB2_STOCK_MACD_CROSS_CANDLES = 3  # 2026-12-12: stock reversal needs a MACD cross (same direction) within the last 3 closed candles up to the alert candle

# 2026-12-13: 15-min RSI 60/40 is a MUST on the MACD alert (ALERT_MANDATORY_CHECKS 'rsi') and on the Nifty/Sensex/commodity BB break alert (comm_idx_15 rsi_must). NOT on the BB reversal alerts. Daily/Monthly RSI stay information only.
BB2_STOCK_RSI_MUST = True      # 2026-12-13: stock BB reversal needs 15-min RSI 60/40 (index/commodity reversal: RSI stays info)
BB2_STOCK_RSI_MODE = "extreme"   # extreme: SELL from top needs RSI>=60, BUY from bottom RSI<=40;  "trend": BUY RSI>=60, SELL RSI<=40
BB2_RSI_UPPER = 75   # 2026-12-13: BB REVERSAL RSI levels: SELL from the top needs RSI >= 75, BUY from the bottom RSI <= 25 (stock reversal must)
BB2_RSI_LOWER = 25

# 2026-12-15: MACD alert (15-min F&O stock): MACD POSITION is the must (BUY: MACD line above signal, SELL: below) and the cross is INFORMATION only
# ("MACD cross X candle age" line). Only the latest closed candle can alert (it must be the BB-outside candle). False = old behaviour (cross must).
MACD_ALERT_POSITION_MODE = True
BB2_MACD_SUPPORT_MUST = True   # 2026-12-15: Nifty/Sensex/commodity BB reversal: MACD line must be on the signal's side (SELL: below signal, BUY: above)

# 2026-12-16: 5-MIN alert for GOLD + SILVER only (GOLDM, SILVERM), from 19:00 IST: BB(1.2) candle closed outside the band (green above upper / red below lower)
# + RSI 65/35 + MACD on the side (BUY: MACD line above signal, SELL: below) - all three MUST (BB_RULES["comm_idx_5"]). Own alert state, runs inside bb_live.
COMMODITY_5MIN_LIVE = True
COMM5_SYMBOLS = ("GOLDM", "SILVERM")
COMM5_FROM = "19:00"

# 2026-12-16: MACD CROSS in the last 6 candles is a MUST in EVERY alert format
MACD_CROSS_MUST_CANDLES = 6         # 15-min MACD alert: the MACD line/signal cross must be within the last 6 closed candles (0 = off). Position (side) is a must as before.
BB_MACD_CROSS_LOOKBACK = 6          # BB rules without their own macd_cross_n
BB2_MACD_CROSS_CANDLES = 6          # Nifty/Sensex/commodity BB reversal: MACD side + cross within the last 6 candles
BB2_STOCK_MACD_CROSS_CANDLES = 6    # stock BB reversal: cross within the last 6 candles
NO_ALERT_REPORT_ENABLED = True      # Telegram 'why no alert' summary (max once an hour, only when a run sent no MACD alert)

# 2026-12-16 (later): MACD SIDE is the must everywhere (BUY: MACD line above signal, SELL: below). The CROSS is INFORMATION only (message shows 'last cross: N candle age').
MACD_CROSS_MUST_CANDLES = 0         # 15-min MACD alert: cross is not a must (set 6 to make 'cross in the last 6 candles' a must again)
BB2_MACD_CROSS_MUST = False         # BB reversal (index/commodity/stock): False = MACD side only; True = cross within BB2_MACD_CROSS_CANDLES / BB2_STOCK_MACD_CROSS_CANDLES

# 2026-12-17: DAILY BOLLINGER summary at 09:10 - every liquid stock (F&O + Nifty 500 cash) whose last completed DAILY candle CLOSED outside the band (20, 2.0).
# RSI / volume / wick are information only. Chart link (Groww) on every line. Needs a daily_bb run at ~09:10 (cron-job.org -> scan mode daily_bb) or a full run after 09:10.
DAILY_BB_SIMPLE = True
DAILY_BB_STD = 2.0
DAILY_BB_UNIVERSE = "fo+n500"
DAILY_BB_INCLUDE_LOWER = True        # both lists: close above the upper band, close below the lower band
DAILY_BB_RSI_MIN = 0
DAILY_BB_RUN_AFTER = "09:10"
DAILY_BB_MIN_AVG_TURNOVER_CR = 100   # liquidity: average traded value (close x volume) of the last 20 daily candles, Rs crore (0 = off)
DAILY_BB_EVENING_ENABLED = False     # the 15:45 day-end report is OFF (set True to bring it back)

# 2026-12-17: daily BB summary is triggered from the bb_live loop (no extra cron job needed)
DAILY_BB_FROM_BB_LIVE = True


# ====================================================================================================================================
# 2026-12-17: W / M NECKLINE REVERSAL (BB std 2) - 15-min and 1-hour candles, stocks + index + commodities
#   M (SELL): a candle CLOSES above the upper band(2) -> price comes back inside -> falls to a valley (NECKLINE = lowest low) -> makes a
#             LOWER high (second top, close inside the band) -> a candle CLOSES BELOW the neckline = alert.
#   W (BUY) : the mirror image (close below the lower band, a HIGHER low, close ABOVE the neckline).
#   RSI / MACD / VWAP are information only. Cash stocks: BUY (W) only.
# ====================================================================================================================================
BB2_WM_ENABLED = True
BB2_WM_REPLACES_OLD = True       # True: the old "outside close -> first candle back inside" reversal is OFF (W/M replaces it). False: both run
BB2_WM_STD = 2.0                 # band std used for the first top / bottom
BB2_WM_TF = (15, 60)             # candle sizes (minutes) the W/M scan runs on
BB2_WM_LOOKBACK = {15: 40, 60: 30}   # how many candles back the first top / bottom (outside close) may be
BB2_WM_MIN_BARS = 4              # minimum candles from the first top to the second top
BB2_WM_MIN_DEPTH_ATR = 1.0       # the leg (first top -> neckline) must be at least this many ATR(14)
BB2_WM_P2_MIN_RETRACE = 0.5      # the second top must retrace at least 50% of the first leg (no tiny bounce)
BB2_WM_P2_INSIDE = "close"       # "close": second top's CLOSE inside the band; "high": its whole high / low inside the band (stricter)
BB_1H_ENABLED = True             # live loop also runs a 1-hour pass (09:15 / 09:00 origin) - ONLY the W/M reversal runs in it


# 2026-12-18: the "FINAL ALERT PLAN" block (stock BB break ON, ORB must, 20% outside, 1-hour break, *_60 rules) was REMOVED on the user's request.
#   BB break rules stay as before (stock_15 / comm_idx_15 / comm_idx_5 above). The 1-hour pass runs ONLY the W/M reversal.
BB_1H_BREAK_ENABLED = False
ORB_ANY_MUST = False
DAILY_BB_RUN_AFTER = "09:10"
DAILY_BB_EVENING_ENABLED = True
DAILY_BB_EVENING_RUN_AFTER = "15:45"
DAILY_BB_EVENING_UNTIL = "17:30"
DAILY_BB_PERF_ENABLED = False     # no performance report


# ====================================================================================================================================
# 2026-12-19 (v179) FINAL ALERT SET
#   Daily BB (2.0) list: stocks (F&O + Nifty 500, liquid) + a separate Index / Commodity section. Everything else uses BB 1.2.
#   Stock alert   = BB break (15-min AND 1-hour) ONLY for stocks that closed outside the DAILY band on the previous trading day
#                   (upper list = BUY only, lower list = SELL only; cash stock BUY only). The old stock MACD alert is OFF.
#   Index / commodity = BB break 15-min AND 1-hour (no daily filter), same conditions.
#   Break condition (all): candle closes outside BB(1.2), >= 25% of the candle outside, RSI 60/40 MUST, MACD side MUST. VWAP / volume /
#   daily-monthly RSI / OI = information only.
#   Reversal: 1-hour MIDDLE-LINE reversal (stock + index + commodity, no daily filter). W/M neckline reversal: 15-min, index + commodity only.
# ====================================================================================================================================
MACD15_ALERT_ENABLED = False          # stock MACD alert (full job) OFF - replaced by the BB alert
BB_ALERT_STOCKS = True                # stock BB break ON (only daily-list stocks, see STOCK_BB_DAILY_FILTER)
STOCK_BB_DAILY_FILTER = True
BB_1H_ENABLED = True
BB_1H_BREAK_ENABLED = True            # 1-hour BB break for stock (daily list) / index / commodity
_BB_RULE_FINAL = {"rsi_hi": 60, "rsi_lo": 40, "wick_max": 100, "outside_min": 20, "rsi_must": True, "macd_must": False, "macd_cross": False,
                  "macd_cross_n": 6, "vol_must": False, "wick_must": False, "outside_must": True, "move_must": False, "same_color": False}
BB_RULES["stock_15"] = dict(_BB_RULE_FINAL)
BB_RULES["stock_60"] = dict(_BB_RULE_FINAL)
BB_RULES["comm_idx_15"] = dict(_BB_RULE_FINAL)
BB_RULES["comm_idx_60"] = dict(_BB_RULE_FINAL)
BB_STD = 1.2
DAILY_BB_STD = 2.0
DAILY_BB_IC_ENABLED = True            # daily report: separate Index / Commodity section

# W/M neckline reversal: 15-min, index + commodity only (stocks OFF), BB 1.2
BB2_WM_STD = 1.2
BB2_WM_TF = (15,)
BB2_WM_STOCKS_15 = False
# 1-hour middle-line reversal (all instruments, BB 1.2)
BB2_MID_ENABLED = True
BB2_MID_TF = (60,)
BB2_MID_STD = 1.2
BB2_MID_NEAR_PCT = 2.0                # P2 high / low must come within this % of the band
BB2_MID_LOOKBACK = 30                 # P1 (outside close) at most this many 1-hour candles back
BB2_MID_MIN_BARS = 3                  # candles from the last outside close to P2
BB2_MID_MIN_DEPTH_ATR = 1.0           # pull-back between P1 and P2 at least this many ATR(14)


# 2026-12-19: SQUEEZE BREAK tag on the BB break alert (BB width method). Bold "SQUEEZE BREAK" line at the top of the alert.
SQUEEZE_ENABLED = True
SQUEEZE_LOOKBACK = 100        # width is compared with the last N candles
SQUEEZE_PCT = 25              # squeeze = width within the lowest 25 % of those candles
SQUEEZE_MIN_CANDLES = 8       # at least this many squeeze candles in a row
SQUEEZE_MAX_GAP = 2           # the squeeze must have ended at most this many candles before the break candle

DAILY_BB_HISTORY_DAYS = 230   # daily squeeze needs ~100 trading days of band width + 20 for the BB itself

DAILY_BB_NOTIFY_WHEN_EMPTY = False   # 2026-12-19: daily summary comes ONLY when something closed outside the daily band (BB break)

DAILY_BB_MIN_AVG_TURNOVER_CR = 50     # 2026-12-20: liquidity 100 cr -> 50 cr (avg 20-day traded value per day)

# 2026-12-20: ALL reversal alerts OFF for now (1-hour middle-line + 15-min W/M + old reversal). To switch them on again set BB2_REVERSAL_ENABLED = True.
BB2_REVERSAL_ENABLED = False

# 2026-12-21: STOCK alert only on a 1-HOUR SQUEEZE BREAK. No daily-list filter any more (the daily BB summary stays as information),
# no 15-min stock alert. Index / commodity / Gold-Silver 5-min unchanged.
STOCK_BB_DAILY_FILTER = False
BB_SQUEEZE_ONLY = True   # every BB break alert (stock/index/commodity, 5/15/60-min) only on a squeeze break

DAILY_SQUEEZE_FIRST_ONLY = True   # daily summary: only stocks/index/commodity with a SQUEEZE BREAK on the FIRST day outside the band

BB_CONSOL_MUST = True   # every BB break alert also needs a tight consolidation box (<= BB_CONSOL_ATR_MULT x ATR) that the candle closes beyond
BB_CONSOL_MIN_CANDLES = 3   # smallest box that counts as consolidation (was 12 = BB_CONSOL_LOOKBACK); longer tight boxes are measured and shown

BB_CONSOL_NEAR_MID_MUST = True   # consolidation box must sit near the BB middle line (small stop loss)
BB_CONSOL_MID_ATR = 1.0          # max distance of the box centre from the middle line, in ATR

DAILY_FIRST_DAY_ONLY = True    # daily summary: squeeze break AND the FIRST day outside the band (both must)

# ---- 2026-12-22: RSI screen (F&O stocks): Monthly RSI > 69, Weekly RSI > 60, Daily RSI 35-40 ----
RSI_SCREEN_ENABLED = True
RSI_SCREEN_MONTHLY_MIN = 69
RSI_SCREEN_WEEKLY_MIN = 60
RSI_SCREEN_DAILY_MIN = 35
RSI_SCREEN_DAILY_MAX = 40
RSI_SCREEN_MORNING_AFTER = "09:10"    # previous day's completed daily candle
RSI_SCREEN_EVENING_AFTER = "17:00"    # today's daily candle (retried every 10 min until RSI_SCREEN_EVENING_UNTIL)
RSI_SCREEN_EVENING_UNTIL = "19:00"
RSI_SCREEN_HISTORY_DAYS = 1800        # monthly RSI needs years of daily candles
RSI_SCREEN_NOTIFY_WHEN_EMPTY = True   # no match -> one short line (set False to stay silent)
DAILY_BB_EMPTY_STATUS = True          # daily BB summary: when nothing passes, send ONE short line instead of staying silent (set False = silent)
RSI_SCREEN_UNIVERSE = "fo+n500"   # "fo" = only F&O stocks; "fo+n500" = F&O + Nifty 500 cash stocks
RSI_SCREEN_MIN_AVG_TURNOVER_CR = 50   # same liquidity rule as the daily BB summary (avg 20-day traded value, Rs crore)

DAILY_TODAY_FROM_INTRADAY = True   # after 15:31 build today's daily candle from 1-min data when the Upstox daily endpoint has no row for today
RSI_SCREEN_MONTHLY_MIN = 60
RSI_SCREEN_DAILY_MAX = 42

# ---- 2026-12-30 ----
BB_SQUEEZE_ONLY = False          # squeeze is INFORMATION now (bold tag when the break was a squeeze break), not a must
BB_CONSOL_MUST = False           # consolidation box is INFORMATION now
BB_CONSOL_NEAR_MID_MUST = False
BB_MSG_SHORT = True              # short BB alert message (set False for the long one)

# ---- 2026-12-31 ----
BB_SQUEEZE_ONLY = True            # squeeze break is a MUST again
BB15_NO_ALERT_BEFORE = "09:30"    # 15-min BB alerts: ignore candles that START before 09:30 (so no 09:30 alert for the 09:15 candle)
for _k in ("stock_15", "stock_60", "comm_idx_15", "comm_idx_60", "comm_idx_5"):
    BB_RULES[_k]["same_color"] = True       # the candle before the alert candle must have the same colour
    BB_RULES[_k]["outside_max"] = 99.5      # candle 100% outside the band (nothing inside) -> no alert
    BB_RULES[_k]["mid_no_touch"] = True     # candle touching the middle band (low <= middle for BUY, high >= middle for SELL) -> no alert

BB_MID_TOUCH_IGNORE_IF_SQUEEZE = True   # middle-band touch rule is skipped when the band is narrow (squeeze break); it only applies to wide-band candles

# 2026-12-31 (later): a candle that is 100% outside the band IS allowed again (outside_max off)
for _k in ("stock_15", "stock_60", "comm_idx_15", "comm_idx_60", "comm_idx_5"):
    BB_RULES[_k]["outside_max"] = 0

# 2026-12-31 (later): the "previous candle must have the same colour" rule is OFF again (a red/doji previous candle no longer blocks the alert)
for _k in ("stock_15", "stock_60", "comm_idx_15", "comm_idx_60", "comm_idx_5"):
    BB_RULES[_k]["same_color"] = False


# 2027-01-01: doji / tiny-body candles (body < 30% of the candle range) are no breakout: no BB alert. Live pass waits up to 12 x 3 s for the last 1-min bar.
BB_MIN_BODY_PCT = 30
BB_LIVE_LAG_RETRIES = 12

# 2027-01-01 (v209): ONLY the FIRST candle that closes outside the band may alert (and it must pass every rule incl. RSI). If the first candle fails (RSI etc.), the 2nd/3rd outside candles never alert; the next fresh first candle (previous candle closed inside the band) can.
BB_QUIET_CANDLES = 1
BB_NEXT_CANDLE_IF_WICK = False

# 2027-01-01 (v210): RSI 59 / 41 for every BB rule
BB_RSI_UPPER = 59
BB_RSI_LOWER = 41
for _k in list(BB_RULES):
    BB_RULES[_k]["rsi_hi"] = 59
    BB_RULES[_k]["rsi_lo"] = 41
_BB_RULE_FINAL["rsi_hi"] = 59
_BB_RULE_FINAL["rsi_lo"] = 41
