import os
import json
import time
import requests
import pandas as pd
import numpy as np
from datetime import datetime
import pytz
from tvDatafeed import TvDatafeed, Interval

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

CONFIG_FILE = "bot_config.json"
LOG_FILE = "trade_log.csv"
STATE_FILE = "scanner_state.json"

# Purple Cloud 2.1 Settings
PC_ST_LEN = 10
PC_ST_FACTOR = 3.0
PC_PERIOD = 40
PC_ALPHA = 0.9
PC_PRESSURE = 0.5

# Wick Sequence Breakout Settings
WICK_SEQ_LEN = 3
BOX_LOOKBACK = 6
MIN_VOL_SPLIT = 0.52
CANDLE_SIZE_MULT = 1.1
WICK_RR_RATIO = 1.5

# Shared Risk & Baseline
EMA_BASELINE = 200
ATR_LEN = 14
ATR_SL_MULT = 2.0

TV_INTERVAL_MAP = {
    "5m": Interval.in_5_minute,
    "15m": Interval.in_15_minute,
    "30m": Interval.in_30_minute,
    "1h": Interval.in_1_hour,
    "4h": Interval.in_4_hour,
    "1d": Interval.in_daily
}

def load_json(path: str, default: dict) -> dict:
    if os.path.exists(path):
        with open(path, "r") as f:
            return json.load(f)
    return default

def save_json(path: str, data: dict):
    with open(path, "w") as f:
        json.dump(data, f, indent=2)

def get_active_strategy(cfg: dict) -> str:
    strats = cfg.get("strategies", {})
    pc = bool(strats.get("use_purple_cloud", False))
    wb = bool(strats.get("use_wick_breakout", False))
    if pc:
        return "PURPLE_CLOUD"
    if wb:
        return "WICK_BREAKOUT"
    return "NONE"

def send_telegram(message: str):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram message (no credentials set):\n", message)
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    requests.post(url, json={"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "Markdown"})

def parse_minutes(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m

def is_candle_allowed(candle_ts: pd.Timestamp, pair_cfg: dict, max_cutoff_str: str) -> bool:
    if not pair_cfg.get("enabled", False):
        return False

    if candle_ts.tzinfo is None:
        candle_ts = candle_ts.tz_localize("UTC")
    myt_ts = candle_ts.tz_convert("Asia/Kuala_Lumpur")

    if myt_ts.weekday() >= 5:
        return False

    now_mins = myt_ts.hour * 60 + myt_ts.minute
    hard_cutoff_mins = parse_minutes(max_cutoff_str)
    if now_mins > hard_cutoff_mins:
        return False

    if pair_cfg.get("use_preferred_timezone", True):
        start_str, end_str = pair_cfg["preferred_window_myt"]
    else:
        start_str, end_str = pair_cfg["fallback_window_myt"]

    start_mins = parse_minutes(start_str)
    end_mins = min(parse_minutes(end_str), hard_cutoff_mins)
    return start_mins <= now_mins <= end_mins

def fetch_tv_data(tv: TvDatafeed, symbol: str, exchange: str, interval_str: str, n_bars: int = 350) -> pd.DataFrame:
    tv_int = TV_INTERVAL_MAP.get(interval_str, Interval.in_30_minute)
    for attempt in range(3):
        try:
            df = tv.get_hist(symbol=symbol, exchange=exchange, interval=tv_int, n_bars=n_bars)
            if df is not None and not df.empty:
                df = df.rename(columns={
                    "open": "Open",
                    "high": "High",
                    "low": "Low",
                    "close": "Close",
                    "volume": "Volume"
                })
                return df
            print(f"[{symbol}] tvDatafeed attempt {attempt+1} returned empty DataFrame.")
        except Exception as e:
            print(f"[{symbol}] tvDatafeed attempt {attempt+1} error: {e}")
        time.sleep(2)
    return pd.DataFrame()

def compute_all_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df["ema200"] = df["Close"].ewm(span=EMA_BASELINE, adjust=False).mean()
    high_low = df["High"] - df["Low"]
    high_close = (df["High"] - df["Close"].shift()).abs()
    low_close = (df["Low"] - df["Close"].shift()).abs()
    tr = pd.concat([high_low, high_close, low_close], axis=1).max(axis=1)
    df["atr14"] = tr.ewm(alpha=1 / ATR_LEN, adjust=False).mean()
    df["avg_range"] = high_low.rolling(14).mean()

    df["upper_atr_band"] = df["Close"] + (df["atr14"] * ATR_SL_MULT)
    df["lower_atr_band"] = df["Close"] - (df["atr14"] * ATR_SL_MULT)

    # ADX(14) Anti-Chop Filter
    up_move = df["High"].diff()
    down_move = -df["Low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr14"]
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr14"]
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di)).replace([np.inf, -np.inf], np.nan)
    df["adx14"] = dx.ewm(alpha=1 / 14, adjust=False).mean()

    # Purple Cloud 2.1 Calculations
    st_atr = tr.ewm(alpha=1 / PC_ST_LEN, adjust=False).mean()
    fast_ema = df["Close"].ewm(alpha=PC_ALPHA, adjust=False).mean()
    slow_wma = df["Close"].rolling(PC_PERIOD).apply(
        lambda x: np.dot(x, np.arange(1, PC_PERIOD + 1)) / np.arange(1, PC_PERIOD + 1).sum(),
        raw=True
    )
    basis = (fast_ema + slow_wma) / 2.0
    upper_band = basis + (PC_ST_FACTOR * st_atr)
    lower_band = basis - (PC_ST_FACTOR * st_atr)

    trend = np.ones(len(df))
    final_upper = upper_band.copy()
    final_lower = lower_band.copy()
    for i in range(1, len(df)):
        final_upper.iloc[i] = upper_band.iloc[i] if (upper_band.iloc[i] < final_upper.iloc[i - 1] or df["Close"].iloc[i - 1] > final_upper.iloc[i - 1]) else final_upper.iloc[i - 1]
        final_lower.iloc[i] = lower_band.iloc[i] if (lower_band.iloc[i] > final_lower.iloc[i - 1] or df["Close"].iloc[i - 1] < final_lower.iloc[i - 1]) else final_lower.iloc[i - 1]

        if trend[i - 1] == -1 and df["Close"].iloc[i] > final_upper.iloc[i]:
            trend[i] = 1
        elif trend[i - 1] == 1 and df["Close"].iloc[i] < final_lower.iloc[i]:
            trend[i] = -1
        else:
            trend[i] = trend[i - 1]

    df["pc_trend"] = trend
    rng = high_low.replace(0, np.nan)
    buy_pressure = (df["Close"] - df["Low"]) / rng
    sell_pressure = (df["High"] - df["Close"]) / rng
    df["pc_long"] = (df["pc_trend"] == 1) & (df["pc_trend"].shift(1) == -1) & (buy_pressure >= PC_PRESSURE)
    df["pc_short"] = (df["pc_trend"] == -1) & (df["pc_trend"].shift(1) == 1) & (sell_pressure >= PC_PRESSURE)

    # Wick Sequence Breakout Calculations (Using Real TradingView Tick Volume)
    body_top = df[["Open", "Close"]].max(axis=1)
    body_bot = df[["Open", "Close"]].min(axis=1)
    upper_wick = df["High"] - body_top
    lower_wick = body_bot - df["Low"]
    df["has_dom_wick"] = ((upper_wick / rng) > 0.40) | ((lower_wick / rng) > 0.40)

    vol = df["Volume"].replace(0, 1)
    buy_ratio = (df["Close"] - df["Low"]) / rng
    df["buy_vol"] = vol * buy_ratio.fillna(0.5)
    df["sell_vol"] = vol * (1 - buy_ratio.fillna(0.5))
    return df

def close_previous_purple_trade_on_next_entry(symbol: str, next_entry_price: float):
    if not os.path.exists(LOG_FILE):
        return
    df = pd.read_csv(LOG_FILE)
    updated = False

    for idx, row in df.iterrows():
        if row["symbol"] != symbol or row["strategy"] != "PURPLE_CLOUD":
            continue
        if row["status"] not in ["OPEN", "TRAILING"]:
            continue

        entry = float(row["entry"])
        sl = float(row["sl"])
        risk = float(row["risk_dist"])

        if row["status"] == "OPEN":
            pnl_dist = (next_entry_price - entry) if row["direction"] == "LONG" else (entry - next_entry_price)
            r_val = round(pnl_dist / risk, 2)
            df.at[idx, "status"] = "CLOSED_NEXT_ENTRY"
            df.at[idx, "r_result"] = r_val
        elif row["status"] == "TRAILING":
            exit_px = max(sl, next_entry_price) if row["direction"] == "LONG" else min(sl, next_entry_price)
            runner_dist = (exit_px - entry) if row["direction"] == "LONG" else (entry - exit_px)
            runner_r = max(0.0, runner_dist / risk) * 0.5
            df.at[idx, "status"] = "TRAIL_CLOSED_NEXT_ENTRY"
            df.at[idx, "r_result"] = round(0.5 + runner_r, 2)

        updated = True

    if updated:
        df.to_csv(LOG_FILE, index=False)

def manage_open_trades(latest_bars: dict):
    if not os.path.exists(LOG_FILE):
        return
    df = pd.read_csv(LOG_FILE)
    updated = False

    for idx, row in df.iterrows():
        if row["status"] not in ["OPEN", "TRAILING"]:
            continue
        sym = row["symbol"]
        if sym not in latest_bars:
            continue

        bar = latest_bars[sym]
        strat = row["strategy"]
        entry = float(row["entry"])
        sl = float(row["sl"])
        tp = float(row["tp"])
        risk = float(row["risk_dist"])
        label = row["label"]

        if strat == "PURPLE_CLOUD":
            if row["direction"] == "LONG":
                if row["status"] == "OPEN":
                    if bar["Low"] <= sl:
                        df.at[idx, "status"] = "LOSS"
                        df.at[idx, "r_result"] = -1.0
                        updated = True
                    elif bar["High"] >= tp:
                        df.at[idx, "status"] = "TRAILING"
                        df.at[idx, "sl"] = entry
                        df.at[idx, "r_result"] = 0.5
                        send_telegram(
                            f"🎯 *1st TP HIT (+0.5R) — PURPLE CLOUD*\n"
                            f"*Pair:* `{label}` LONG\n"
                            f"Close 50% & move SL to Breakeven (`{entry}`). Trailing until stop or next entry."
                        )
                        updated = True
                elif row["status"] == "TRAILING":
                    if bar["Low"] <= sl:
                        runner_r = max(0.0, (sl - entry) / risk) * 0.5
                        df.at[idx, "status"] = "TRAIL_STOPPED"
                        df.at[idx, "r_result"] = round(0.5 + runner_r, 2)
                        updated = True
                    else:
                        new_sl = round(float(bar["lower_atr_band"]), 5)
                        if new_sl > sl:
                            df.at[idx, "sl"] = new_sl
                            sl = new_sl
                        runner_r = max(0.0, (sl - entry) / risk) * 0.5
                        df.at[idx, "r_result"] = round(0.5 + runner_r, 2)
                        updated = True

            else:
                if row["status"] == "OPEN":
                    if bar["High"] >= sl:
                        df.at[idx, "status"] = "LOSS"
                        df.at[idx, "r_result"] = -1.0
                        updated = True
                    elif bar["Low"] <= tp:
                        df.at[idx, "status"] = "TRAILING"
                        df.at[idx, "sl"] = entry
                        df.at[idx, "r_result"] = 0.5
                        send_telegram(
                            f"🎯 *1st TP HIT (+0.5R) — PURPLE CLOUD*\n"
                            f"*Pair:* `{label}` SHORT\n"
                            f"Close 50% & move SL to Breakeven (`{entry}`). Trailing until stop or next entry."
                        )
                        updated = True
                elif row["status"] == "TRAILING":
                    if bar["High"] >= sl:
                        runner_r = max(0.0, (entry - sl) / risk) * 0.5
                        df.at[idx, "status"] = "TRAIL_STOPPED"
                        df.at[idx, "r_result"] = round(0.5 + runner_r, 2)
                        updated = True
                    else:
                        new_sl = round(float(bar["upper_atr_band"]), 5)
                        if new_sl < sl:
                            df.at[idx, "sl"] = new_sl
                            sl = new_sl
                        runner_r = max(0.0, (entry - sl) / risk) * 0.5
                        df.at[idx, "r_result"] = round(0.5 + runner_r, 2)
                        updated = True

        elif strat == "WICK_BREAKOUT":
            if row["direction"] == "LONG":
                if bar["Low"] <= sl:
                    df.at[idx, "status"] = "LOSS"
                    df.at[idx, "r_result"] = -1.0
                    send_telegram(f"❌ *SL HIT (Wick Breakout)* | `{label}` LONG (-1.0R)")
                    updated = True
                elif bar["High"] >= tp:
                    df.at[idx, "status"] = "WIN"
                    df.at[idx, "r_result"] = WICK_RR_RATIO
                    send_telegram(f"✅ *TP HIT (Wick Breakout)* | `{label}` LONG (+{WICK_RR_RATIO}R)")
                    updated = True
            else:
                if bar["High"] >= sl:
                    df.at[idx, "status"] = "LOSS"
                    df.at[idx, "r_result"] = -1.0
                    send_telegram(f"❌ *SL HIT (Wick Breakout)* | `{label}` SHORT (-1.0R)")
                    updated = True
                elif bar["Low"] <= tp:
                    df.at[idx, "status"] = "WIN"
                    df.at[idx, "r_result"] = WICK_RR_RATIO
                    send_telegram(f"✅ *TP HIT (Wick Breakout)* | `{label}` SHORT (+{WICK_RR_RATIO}R)")
                    updated = True

    if updated:
        df.to_csv(LOG_FILE, index=False)

def run():
    cfg = load_json(CONFIG_FILE, {})
    state = load_json(STATE_FILE, {})
    active_strategy = get_active_strategy(cfg)
    print(f"Active Strategy: {active_strategy}")

    if active_strategy == "NONE":
        print("No strategy selected in bot_config.json.")
        return

    exchange = cfg.get("tv_exchange", "OANDA")
    timeframe = cfg.get("timeframe", "30m")
    max_cutoff = cfg.get("max_trade_time_myt", "22:00")
    use_adx = cfg.get("use_adx_chop_filter", True)
    adx_min = cfg.get("adx_threshold", 22)

    tv = TvDatafeed()
    latest_bars = {}

    for sym, pair_cfg in cfg.get("pairs", {}).items():
        if not pair_cfg.get("enabled", False):
            print(f"[{sym}] Skipped: disabled in config.")
            continue

        df = fetch_tv_data(tv, sym, exchange, timeframe, n_bars=350)
        if df.empty or len(df) < 210:
            print(f"[{sym}] Skipped: insufficient data returned ({len(df)} bars).")
            continue

        df = compute_all_indicators(df)
        last_closed = df.iloc[-2]
        candle_ts = str(last_closed.name)
        latest_bars[sym] = last_closed

        if state.get(sym) == candle_ts:
            print(f"[{sym}] Already processed candle {candle_ts}.")
            continue

        if not is_candle_allowed(last_closed.name, pair_cfg, max_cutoff):
            print(f"[{sym}] Skipped: candle {candle_ts} outside allowed MYT session/cutoff ({max_cutoff}).")
            continue

        if use_adx and float(last_closed["adx14"]) < adx_min:
            print(f"[{sym}] Skipped: ADX {last_closed['adx14']:.1f} < {adx_min}.")
            continue

        entry = round(float(last_closed["Close"]), 5)
        ema200 = float(last_closed["ema200"])
        atr = float(last_closed["atr14"])
        risk_dist = round(atr * ATR_SL_MULT, 5)
        label = pair_cfg.get("label", sym)

        signal_dir = None
        tp_price = None
        extra_note = ""

        if active_strategy == "PURPLE_CLOUD":
            print(f"[{sym}] Check PC | Close={entry} | EMA200={ema200:.5f} | pc_long={last_closed['pc_long']} | pc_short={last_closed['pc_short']}")
            if last_closed["pc_long"] and entry > ema200:
                signal_dir = "LONG"
                tp_price = round(entry + risk_dist, 5)
                extra_note = "Alarm 1: Entry/SL/1st TP | Trail until stop or next entry"
            elif last_closed["pc_short"] and entry < ema200:
                signal_dir = "SHORT"
                tp_price = round(entry - risk_dist, 5)
                extra_note = "Alarm 1: Entry/SL/1st TP | Trail until stop or next entry"

        elif active_strategy == "WICK_BREAKOUT":
            box = df.iloc[-2 - BOX_LOOKBACK : -2]
            if box["has_dom_wick"].sum() >= WICK_SEQ_LEN:
                box_high = float(box["High"].max())
                box_low = float(box["Low"].min())
                tot_vol = box["buy_vol"].sum() + box["sell_vol"].sum()
                candle_size = float(last_closed["High"] - last_closed["Low"])

                if tot_vol > 0 and candle_size >= float(last_closed["avg_range"] * CANDLE_SIZE_MULT):
                    buy_pct = box["buy_vol"].sum() / tot_vol
                    sell_pct = box["sell_vol"].sum() / tot_vol

                    if entry > box_high and buy_pct >= MIN_VOL_SPLIT and entry > ema200:
                        signal_dir = "LONG"
                        tp_price = round(entry + (risk_dist * WICK_RR_RATIO), 5)
                        extra_note = f"Buy Vol: {buy_pct*100:.0f}% | Fixed {WICK_RR_RATIO}R TP"
                    elif entry < box_low and sell_pct >= MIN_VOL_SPLIT and entry < ema200:
                        signal_dir = "SHORT"
                        tp_price = round(entry - (risk_dist * WICK_RR_RATIO), 5)
                        extra_note = f"Sell Vol: {sell_pct*100:.0f}% | Fixed {WICK_RR_RATIO}R TP"

        if signal_dir:
            if active_strategy == "PURPLE_CLOUD":
                close_previous_purple_trade_on_next_entry(sym, entry)

            sl_price = round(entry - risk_dist, 5) if signal_dir == "LONG" else round(entry + risk_dist, 5)
            emoji = "🚀" if signal_dir == "LONG" else "🔻"
            msg = (
                f"{emoji} *{active_strategy.replace('_', ' ')} {signal_dir} ({timeframe.upper()} | {exchange})*\n"
                f"*Pair:* `{label}` | *ADX:* `{last_closed['adx14']:.1f}`\n"
                f"*Entry:* `{entry}`\n"
                f"*Stop Loss (2x ATR):* `{sl_price}`\n"
                f"*1st TP:* `{tp_price}`\n"
                f"*{extra_note}*"
            )
            send_telegram(msg)
            new_row = pd.DataFrame([{
                "timestamp": candle_ts, "strategy": active_strategy,
                "symbol": sym, "label": label, "direction": signal_dir,
                "entry": entry, "sl": sl_price, "tp": tp_price,
                "risk_dist": risk_dist, "status": "OPEN", "r_result": 0.0
            }])
            df_out = pd.concat([pd.read_csv(LOG_FILE), new_row], ignore_index=True) if os.path.exists(LOG_FILE) else new_row
            df_out.to_csv(LOG_FILE, index=False)
            state[sym] = candle_ts
            print(f"[{sym}] SIGNAL TRIGGERED: {signal_dir} @ {entry}")

    manage_open_trades(latest_bars)
    save_json(STATE_FILE, state)

if __name__ == "__main__":
    run()
