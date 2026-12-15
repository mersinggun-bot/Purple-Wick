import streamlit as st
import json
import os
import base64
import requests
import pandas as pd
import numpy as np
from datetime import datetime
import pytz
from tvDatafeed import TvDatafeed, Interval

CONFIG_FILE = "bot_config.json"
LOG_FILE = "trade_log.csv"

st.set_page_config(page_title="MYT Forex Scanner & Scorecard", layout="centered")
st.title("⚙️ 30M TradingView Scanner & Weekly Scorecard")

def get_secrets():
    try:
        gh_token = st.secrets.get("GITHUB_TOKEN", "")
        gh_repo = st.secrets.get("GITHUB_REPO", "mersinggun-bot/Purple-Wick")
        gh_branch = st.secrets.get("GITHUB_BRANCH", "main")
        tg_token = st.secrets.get("TELEGRAM_BOT_TOKEN", "")
        tg_chat_id = st.secrets.get("TELEGRAM_CHAT_ID", "-5516235535")
        return gh_token, gh_repo, gh_branch, tg_token, tg_chat_id
    except Exception:
        return "", "mersinggun-bot/Purple-Wick", "main", "", "-5516235535"

def send_test_telegram(tg_token: str, tg_chat_id: str, active_strat: str, max_time: str) -> tuple[bool, str]:
    if not tg_token or not tg_chat_id:
        return False, "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID in Streamlit Secrets."
    now_myt = datetime.now(pytz.timezone("Asia/Kuala_Lumpur")).strftime("%Y-%m-%d %H:%M MYT")
    msg = (
        f"✅ *TELEGRAM CONNECTION TEST SUCCESSFUL*\n"
        f"*Time:* `{now_myt}`\n"
        f"*Active Strategy:* `{active_strat}`\n"
        f"*Morning Cutoff:* `{max_time} MYT`\n"
        f"_Your 30M TradingView scanner is linked and ready!_"
    )
    url = f"https://telegram.org{tg_token}/sendMessage"
    try:
        res = requests.post(url, json={"chat_id": tg_chat_id, "text": msg, "parse_mode": "Markdown"}, timeout=10)
        if res.status_code == 200 and res.json().get("ok"):
            return True, f"Test alert sent to Telegram group ({tg_chat_id})!"
        return False, f"Telegram API Error ({res.status_code}): {res.text}"
    except Exception as e:
        return False, f"Request failed: {e}"

def load_config_from_github_or_local() -> tuple[dict, str]:
    token, repo, branch, _, _ = get_secrets()
    if token:
        url = f"https://github.com{repo}/contents/{CONFIG_FILE}?ref={branch}"
        headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}
        res = requests.get(url, headers=headers, timeout=10)
        if res.status_code == 200:
            content = base64.b64decode(res.json()["content"]).decode("utf-8")
            with open(CONFIG_FILE, "w") as f:
                f.write(content)
            return json.loads(content), "GitHub Live Sync Active"

    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r") as f:
            return json.load(f), "Local File (Add GITHUB_TOKEN in Streamlit Secrets to enable auto-sync)"

    default_cfg = {
        "strategies": {"use_purple_cloud": True, "use_wick_breakout": False},
        "tv_exchange": "OANDA",
        "timeframe": "30m",
        "max_trade_time_myt": "12:00",
        "use_adx_chop_filter": False,
        "adx_threshold": 22,
        "pairs": {
            "EURUSD": {"enabled": True, "label": "EURUSD", "use_preferred_timezone": True, "preferred_window_myt": ["15:00", "22:00"], "fallback_window_myt": ["08:00", "12:00"]},
            "GBPUSD": {"enabled": True, "label": "GBPUSD", "use_preferred_timezone": True, "preferred_window_myt": ["15:00", "22:00"], "fallback_window_myt": ["08:00", "12:00"]},
            "USDJPY": {"enabled": True, "label": "USDJPY", "use_preferred_timezone": True, "preferred_window_myt": ["08:00", "15:00"], "fallback_window_myt": ["08:00", "12:00"]}
        }
    }
    return default_cfg, "Default Config"

def push_config_to_github(cfg_dict: dict) -> tuple[bool, str]:
    json_str = json.dumps(cfg_dict, indent=2)
    with open(CONFIG_FILE, "w") as f:
        f.write(json_str)

    token, repo, branch, _, _ = get_secrets()
    if not token:
        return False, "Saved locally only. Add GITHUB_TOKEN in Streamlit Secrets to sync to GitHub."

    url = f"https://github.com{repo}/contents/{CONFIG_FILE}"
    headers = {"Authorization": f"token {token}", "Accept": "application/vnd.github.v3+json"}

    get_res = requests.get(f"{url}?ref={branch}", headers=headers, timeout=10)
    sha = get_res.json().get("sha") if get_res.status_code == 200 else None

    payload = {
        "message": "Update bot_config.json via Streamlit UI",
        "content": base64.b64encode(json_str.encode("utf-8")).decode("utf-8"),
        "branch": branch
    }
    if sha:
        payload["sha"] = sha

    put_res = requests.put(url, headers=headers, json=payload, timeout=10)
        if put_res.status_code in (200, 201):
        return True, f"Synced directly to GitHub ({repo})!"
    return False, f"GitHub API Error ({put_res.status_code}): {put_res.text}"
if "cfg_data" not in st.session_state:
    cfg_loaded, status_msg = load_config_from_github_or_local()
    st.session_state.cfg_data = cfg_loaded
    st.session_state.sync_status = status_msg

cfg = st.session_state.cfg_data
st.caption(f"🔗 Connection Status: **{st.session_state.sync_status}**")

st.subheader("1. Select Active Strategy (Only One Allowed)")

if "pc_tick" not in st.session_state:
    st.session_state.pc_tick = cfg["strategies"]["use_purple_cloud"]
if "wb_tick" not in st.session_state:
    st.session_state.wb_tick = cfg["strategies"]["use_wick_breakout"]

def on_pc_change():
    if st.session_state.pc_tick:
        st.session_state.wb_tick = False

def on_wb_change():
    if st.session_state.wb_tick:
        st.session_state.pc_tick = False

col1, col2 = st.columns(2)
with col1:
    st.checkbox("🟣 1st: Purple Cloud 2.1", key="pc_tick", on_change=on_pc_change)
with col2:
    st.checkbox("🕯️ 2nd: Wick Sequence Breakout", key="wb_tick", on_change=on_wb_change)

if not st.session_state.pc_tick and not st.session_state.wb_tick:
    st.warning("⚠️ Both strategies are unticked — scanner is currently paused.")

st.subheader("2. TradingView Feed, Schedule & Chop Filter (MYT)")
exchanges = ["OANDA", "FX_IDC", "PEPPERSTONE", "ICMARKETS", "FOREXCOM"]
curr_ex = cfg.get("tv_exchange", "OANDA")
tv_exchange = st.selectbox("TradingView Broker Feed", exchanges, index=exchanges.index(curr_ex) if curr_ex in exchanges else 0)
max_time = st.text_input("Maximum New Trade Time (MYT, 24h format)", value=cfg.get("max_trade_time_myt", "12:00"))
use_adx = st.checkbox("Enable ADX Anti-Chop Filter", value=cfg.get("use_adx_chop_filter", False))
adx_val = st.slider("Minimum ADX(14) Strength", 15, 35, int(cfg.get("adx_threshold", 22)))

st.subheader("3. Pairs & Preferred Timezone Filter")
for sym, p_cfg in cfg["pairs"].items():
    c1, c2, c3 = st.columns([1.2, 1.8, 1.5])
    with c1:
        p_cfg["enabled"] = st.checkbox(f"Trade {p_cfg['label']}", value=p_cfg["enabled"], key=f"en_{sym}")
    with c2:
        p_cfg["use_preferred_timezone"] = st.checkbox(
            f"Preferred TZ ({p_cfg['preferred_window_myt'][0]}–{p_cfg['preferred_window_myt'][1]})",
            value=p_cfg["use_preferred_timezone"],
            key=f"tz_{sym}"
        )
    with c3:
        st.caption(f"Fallback: {p_cfg['fallback_window_myt'][0]}–{p_cfg['fallback_window_myt'][1]} MYT")

btn_col1, btn_col2 = st.columns(2)
with btn_col1:
    if st.button("💾 Save & Sync to GitHub", type="primary", use_container_width=True):
        cfg["strategies"]["use_purple_cloud"] = st.session_state.pc_tick
        cfg["strategies"]["use_wick_breakout"] = st.session_state.wb_tick
        cfg["tv_exchange"] = tv_exchange
        cfg["max_trade_time_myt"] = max_time
        cfg["use_adx_chop_filter"] = use_adx
        cfg["adx_threshold"] = adx_val
        st.session_state.cfg_data = cfg

        ok, msg = push_config_to_github(cfg)
        if ok:
            st.success(f"✅ {msg}")
        else:
            st.warning(f"⚠️ {msg}")

with btn_col2:
    if st.button("📤 Send Test Alert to Group", use_container_width=True):
        _, _, _, tg_tok, tg_cid = get_secrets()
        curr_strat = "PURPLE_CLOUD" if st.session_state.pc_tick else ("WICK_BREAKOUT" if st.session_state.wb_tick else "PAUSED")
        ok_tg, msg_tg = send_test_telegram(tg_tok, tg_cid, curr_strat, max_time)
        if ok_tg:
            st.success(f"✅ {msg_tg}")
        else:
            st.error(f"❌ {msg_tg}")

st.divider()
st.subheader("📊 Weekly Backtest Scorecard (TradingView 2,000-Bar Simulation)")
def parse_minutes(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return h * 60 + m

def is_candle_allowed(ts: pd.Timestamp, pair_cfg: dict, max_cutoff_str: str) -> bool:
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    myt_ts = ts.tz_convert("Asia/Kuala_Lumpur")
    if myt_ts.weekday() >= 5:
        return False
    now_mins = myt_ts.hour * 60 + myt_ts.minute
    hard_cutoff_mins = parse_minutes(max_cutoff_str)
    if now_mins > hard_cutoff_mins:
        return False
    start_str, end_str = pair_cfg["preferred_window_myt"] if pair_cfg.get("use_preferred_timezone", True) else pair_cfg["fallback_window_myt"]
    return parse_minutes(start_str) <= now_mins <= min(parse_minutes(end_str), hard_cutoff_mins)

def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    df["ema200"] = df["Close"].ewm(span=200, adjust=False).mean()
    high_low = df["High"] - df["Low"]
    tr = pd.concat([high_low, (df["High"] - df["Close"].shift()).abs(), (df["Low"] - df["Close"].shift()).abs()], axis=1).max(axis=1)
    df["atr14"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    df["avg_range"] = high_low.rolling(14).mean()
    df["upper_atr_band"] = df["Close"] + (df["atr14"] * 2.0)
    df["lower_atr_band"] = df["Close"] - (df["atr14"] * 2.0)

    up_move = df["High"].diff()
    down_move = -df["Low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr14"]
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / 14, adjust=False).mean() / df["atr14"]
    dx = (100 * (plus_di - minus_di).abs() / (plus_di + minus_di)).replace([np.inf, -np.inf], np.nan)
    df["adx14"] = dx.ewm(alpha=1 / 14, adjust=False).mean()

    st_atr = tr.ewm(alpha=1 / 10, adjust=False).mean()
    fast_ema = df["Close"].ewm(alpha=0.9, adjust=False).mean()
    slow_wma = df["Close"].rolling(40).apply(lambda x: np.dot(x, np.arange(1, 41)) / np.arange(1, 41).sum(), raw=True)
    basis = (fast_ema + slow_wma) / 2.0
    upper_band = basis + (3.0 * st_atr)
    lower_band = basis - (3.0 * st_atr)

    trend = np.ones(len(df))
    final_upper, final_lower = upper_band.copy(), lower_band.copy()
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
    df["pc_long"] = (df["pc_trend"] == 1) & (df["pc_trend"].shift(1) == -1) & (((df["Close"] - df["Low"]) / rng) >= 0.5)
    df["pc_short"] = (df["pc_trend"] == -1) & (df["pc_trend"].shift(1) == 1) & (((df["High"] - df["Close"]) / rng) >= 0.5)

    body_top = df[["Open", "Close"]].max(axis=1)
    body_bot = df[["Open", "Close"]].min(axis=1)
    df["has_dom_wick"] = (((df["High"] - body_top) / rng) > 0.40) | (((body_bot - df["Low"]) / rng) > 0.40)
    vol = df["Volume"].replace(0, 1)
    buy_ratio = ((df["Close"] - df["Low"]) / rng).fillna(0.5)
    df["buy_vol"] = vol * buy_ratio
    df["sell_vol"] = vol * (1 - buy_ratio)
    return df

@st.cache_data(ttl=1800)
def generate_scorecard(active_strat: str, exchange: str, pairs_json: str, max_cutoff: str, use_adx: bool, adx_min: int):
    pairs_dict = json.loads(pairs_json)
    tv = TvDatafeed()
    all_trades = []

    for sym, p_cfg in pairs_dict.items():
        if not p_cfg.get("enabled", False):
            continue
        df = tv.get_hist(symbol=sym, exchange=exchange, interval=Interval.in_30_minute, n_bars=2000)
        if df is None or df.empty or len(df) < 210:
            continue
        df = df.rename(columns={"open": "Open", "high": "High", "low": "Low", "close": "Close", "volume": "Volume"})

        df = compute_indicators(df)
        label = p_cfg.get("label", sym)
        active_trade = None

        for i in range(205, len(df)):
            row = df.iloc[i]
            ts = df.index[i]

            if active_trade:
                if active_strat == "PURPLE_CLOUD":
                    if active_trade["dir"] == "LONG":
                        if active_trade["status"] == "OPEN" and row["Low"] <= active_trade["sl"]:
                            active_trade["r"] = -1.0
                            all_trades.append(active_trade)
                            active_trade = None
                        elif active_trade["status"] == "OPEN" and row["High"] >= active_trade["tp"]:
                            active_trade["status"] = "TRAILING"
                            active_trade["sl"] = active_trade["entry"]
                        elif active_trade["status"] == "TRAILING":
                            new_sl = float(row["lower_atr_band"])
                            if new_sl > active_trade["sl"]:
                                active_trade["sl"] = new_sl
                    else:
                        if active_trade["status"] == "OPEN" and row["High"] >= active_trade["sl"]:
                            active_trade["r"] = -1.0
                            all_trades.append(active_trade)
                            active_trade = None
                        elif active_trade["status"] == "OPEN" and row["Low"] <= active_trade["tp"]:
                            active_trade["status"] = "TRAILING"
                            active_trade["sl"] = active_trade["entry"]
                        elif active_trade["status"] == "TRAILING":
                            new_sl = float(row["upper_atr_band"])
                            if new_sl < active_trade["sl"]:
                                active_trade["sl"] = new_sl
                elif active_strat == "WICK_BREAKOUT":
                    if active_trade["dir"] == "LONG":
                        if row["Low"] <= active_trade["sl"]:
                            active_trade["r"] = -1.0
                            all_trades.append(active_trade)
                            active_trade = None
                        elif row["High"] >= active_trade["tp"]:
                            active_trade["r"] = 1.5
                            all_trades.append(active_trade)
                            active_trade = None
                    else:
                        if row["High"] >= active_trade["sl"]:
                            active_trade["r"] = -1.0
                            all_trades.append(active_trade)
                            active_trade = None
                        elif row["Low"] <= active_trade["tp"]:
                            active_trade["r"] = 1.5
                            all_trades.append(active_trade)
                            active_trade = None

            if not is_candle_allowed(ts, p_cfg, max_cutoff):
                continue
            if use_adx and float(row["adx14"]) < adx_min:
                continue

            entry = float(row["Close"])
            ema200 = float(row["ema200"])
            risk_dist = float(row["atr14"]) * 2.0
            signal_dir, tp_price = None, None

            if active_strat == "PURPLE_CLOUD":
                if row["pc_long"] and entry > ema200:
                    signal_dir, tp_price = "LONG", entry + risk_dist
                elif row["pc_short"] and entry < ema200:
                    signal_dir, tp_price = "SHORT", entry - risk_dist
            elif active_strat == "WICK_BREAKOUT" and not active_trade:
                box = df.iloc[i - 6 : i]
                if box["has_dom_wick"].sum() >= 3:
                    box_high, box_low = float(box["High"].max()), float(box["Low"].min())
                    tot_vol = box["buy_vol"].sum() + box["sell_vol"].sum()
                    if tot_vol > 0 and float(row["High"] - row["Low"]) >= float(row["avg_range"] * 1.1):
                        buy_pct = box["buy_vol"].sum() / tot_vol
                        sell_pct = box["sell_vol"].sum() / tot_vol
                        if entry > box_high and buy_pct >= 0.52 and entry > ema200:
                            signal_dir, tp_price = "LONG", entry + (risk_dist * 1.5)
                        elif entry < box_low and sell_pct >= 0.52 and entry < ema200:
                            signal_dir, tp_price = "SHORT", entry - (risk_dist * 1.5)

            if signal_dir:
                if active_strat == "PURPLE_CLOUD" and active_trade:
                    prev_entry, prev_sl, prev_risk = active_trade["entry"], active_trade["sl"], active_trade["risk"]
                    if active_trade["status"] == "OPEN":
                        pnl = (entry - prev_entry) if active_trade["dir"] == "LONG" else (prev_entry - entry)
                        active_trade["r"] = round(pnl / prev_risk, 2)
                    else:
                        exit_px = max(prev_sl, entry) if active_trade["dir"] == "LONG" else min(prev_sl, entry)
                        runner_pnl = (exit_px - prev_entry) if active_trade["dir"] == "LONG" else (prev_entry - exit_px)
                        active_trade["r"] = round(0.5 + max(0.0, runner_pnl / prev_risk) * 0.5, 2)
                    all_trades.append(active_trade)

                sl_price = (entry - risk_dist) if signal_dir == "LONG" else (entry + risk_dist)
                active_trade = {"pair": label, "dir": signal_dir, "entry": entry, "sl": sl_price, "tp": tp_price, "risk": risk_dist, "status": "OPEN", "r": 0.0}

    return pd.DataFrame(all_trades)
active_strat = "PURPLE_CLOUD" if st.session_state.pc_tick else ("WICK_BREAKOUT" if st.session_state.wb_tick else "NONE")

if active_strat != "NONE":
    if st.button("🔄 Refresh Scorecard"):
        st.cache_data.clear()

    res_df = generate_scorecard(active_strat, tv_exchange, json.dumps(cfg["pairs"]), max_time, use_adx, adx_val)
    now_myt = datetime.now(pytz.timezone("Asia/Kuala_Lumpur")).strftime("%Y-%m-%d %H:%M MYT")

    if res_df.empty:
        st.info("No trades triggered in the last 2,000 TradingView bars under these filter settings.")
    else:
        summary_rows = []
        adx_label = f"ADX > {adx_val}" if use_adx else "ADX Off"
        header_line = f"📊 WEEKLY BACKTEST SCORECARD ({now_myt})"
        sub_line = f"Strategy: {active_strat} (TV {tv_exchange} 30M) | Cutoff: {max_time} MYT | {adx_label}"
        divider_line = "----------------------------------------"
        text_lines = [header_line, sub_line, divider_line]

        for pair, grp in res_df.groupby("pair"):
            tot = len(grp)
            wins = len(grp[grp["r"] > 0])
            wr = (wins / tot) * 100
            net_r = grp["r"].sum()
            summary_rows.append({"Pair": pair, "Trades": tot, "Win Rate": f"{wr:.1f}%", "Net P/L": f"{net_r:+.2f}R"})
            text_lines.append(f"• {pair}: {tot} trades | WR {wr:.1f}% | Net {net_r:+.2f}R")

        tot_all = len(res_df)
        wins_all = len(res_df[res_df["r"] > 0])
        wr_all = (wins_all / tot_all) * 100
        net_all = res_df["r"].sum()

        m1, m2, m3 = st.columns(3)
        m1.metric("Total Trades", tot_all)
        m2.metric("Overall Win Rate", f"{wr_all:.1f}%")
        m3.metric("Net P/L", f"{net_all:+.2f}R")

        st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

        text_lines.append(divider_line)
        text_lines.append(f"OVERALL: {tot_all} trades | WR {wr_all:.1f}% | Net {net_all:+.2f}R")

        st.caption("📋 Click the copy icon in the top-right corner of the box below to copy and send manually:")
        report_text = str.join("\n", text_lines)
        st.code(report_text, language="text")

if os.path.exists(LOG_FILE):
    st.divider()
    st.subheader("📝 Live Scanner Logged Trades")
    st.dataframe(pd.read_csv(LOG_FILE), use_container_width=True, hide_index=True)
