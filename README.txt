BACKTEST PACKAGE (Nifty 50 / Sensex, Upstox 1-min data, run from GitHub Actions)

Put ALL .py files and scan.yml in the repo root (replace main.py / config.py / scan.yml ONLY if your repo copies are still the
ones you uploaded; otherwise add the small hooks listed at the bottom).

Actions -> EMA Alert Scan -> Run workflow -> mode:
  backtest2 = backtest_5m_break.py : 15-min BB candle + 5-min close beyond it = entry, SL BB candle low/high, exit when a 5-min candle closes back inside the band
  backtest3 = backtest_5m_bb.py    : same on 5-min BB candles, max 1 call + 1 put per day
  backtest4 = backtest_combo.py    : strategy A (breakout, as backtest3) and strategy B (BB reversal: entry when the first candle closes back inside the band,
                                     SL beyond the outside extreme, target = opposite band) side by side + combined. Needs backtest_5m_bb.py.
Run them OUTSIDE market hours (they share the 'scan' queue with the live scan and use Upstox history rate limits).

config.py settings (all new, live alert settings are untouched):
  BT2_ENTRY_WINDOW_CANDLES = 3   BT2_EXIT_MODE = "close"|"touch"   BT2_EXPIRY_ONLY = True|False   BT2_EXPIRY_WEEKDAY = {"NIFTY 50": 1, "SENSEX": 3}
  BT3_ONE_CALL_ONE_PUT = True    BT3_RULE = "comm_idx_15"
  BT4_TF = 5 (or 15)             BT4_REV_STOP_BUFFER = 0.0

Hooks if you do not replace the files:
  main.py   : before   if mode == "bb_live":   add, for each of backtest2/3/4:
                  if mode == "backtest4":
                      import backtest_combo
                      backtest_combo.run(sys.modules[__name__])
                      return
              (backtest2 -> backtest_5m_break, backtest3 -> backtest_5m_bb)
  config.py : add "backtest2", "backtest3", "backtest4" to ENABLED_SCAN_MODES and append the BT2_/BT3_/BT4_ settings from this config.py
  scan.yml  : add  - backtest2  - backtest3  - backtest4  under options
