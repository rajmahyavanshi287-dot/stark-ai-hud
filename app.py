import streamlit as st
import pandas as pd
import json
import os
import re
import random
from datetime import datetime, timedelta

st.set_page_config(
    page_title="STARK AI // NEURAL HUD",
    page_icon="⚡",
    layout="centered",
    initial_sidebar_state="collapsed"
)

st.markdown("""
<style>
    .stApp {
        background: radial-gradient(circle at top right, #0d1b2a, #05080f 75%);
        color: #e0f2fe;
    }
    div[data-testid="stMetric"] {
        background: rgba(13, 27, 42, 0.75);
        border: 1px solid rgba(0, 245, 212, 0.35);
        border-radius: 14px;
        padding: 14px 16px;
        box-shadow: 0 0 18px rgba(0, 245, 212, 0.08);
    }
    div[data-testid="stMetricValue"] {
        color: #00f5d4 !important;
        font-weight: 800;
    }
    .stButton > button {
        background: linear-gradient(135deg, rgba(0, 245, 212, 0.14), rgba(0, 187, 249, 0.14));
        color: #e0f2fe;
        border: 1px solid rgba(0, 245, 212, 0.45);
        border-radius: 12px;
        font-weight: 600;
        padding: 0.6rem 1rem;
        transition: all 0.2s ease;
    }
    .stButton > button:hover {
        border-color: #00f5d4;
        box-shadow: 0 0 15px rgba(0, 245, 212, 0.35);
        color: #ffffff;
    }
    .hud-banner {
        background: linear-gradient(90deg, rgba(0,245,212,0.12), rgba(123,44,191,0.15));
        border-left: 4px solid #00f5d4;
        padding: 12px 16px;
        border-radius: 10px;
        margin-bottom: 16px;
    }
    .busy-banner {
        background: linear-gradient(90deg, rgba(245, 158, 11, 0.18), rgba(217, 70, 239, 0.15));
        border-left: 4px solid #f59e0b;
        padding: 12px 16px;
        border-radius: 10px;
        margin-bottom: 16px;
    }
</style>
""", unsafe_allow_html=True)

STATE_FILE = "agent_state.json"

def load_state():
    default = {
        "balance": 5.30,
        "locked_vault": 0.0,
        "target_lock": 50.0,
        "night_mode": False,
        "paused": False,
        "busy_until": None,
        "win_rate": 84.5,
        "last_scan": "Not scanned yet",
        "history": [
            {"Time": "04:30 AM", "Market": "London Heathrow Max Temp", "Signal": "BUY YES (84%)", "Stake ($)": 1.50, "PnL ($)": 0.00, "Status": "Active"},
            {"Time": "03:15 AM", "Market": "NYC LaGuardia Max Temp", "Signal": "BUY YES (81%)", "Stake ($)": 1.25, "PnL ($)": 0.85, "Status": "Won"},
            {"Time": "04 Dec, 11:20 PM", "Market": "Chicago O'Hare Snow", "Signal": "BUY NO (83%)", "Stake ($)": 1.00, "PnL ($)": 0.65, "Status": "Won"},
            {"Time": "04 Dec, 08:45 PM", "Market": "Tokyo Haneda Rain", "Signal": "BUY YES (80%)", "Stake ($)": 0.80, "PnL ($)": -0.80, "Status": "Lost"}
        ]
    }
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                default.update(json.load(f))
        except Exception:
            pass
    return default

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

state = load_state()

# Check if Busy Timer has expired
now = datetime.now()
is_busy = False
busy_end_dt = None
if state.get("busy_until"):
    try:
        busy_end_dt = datetime.fromisoformat(state["busy_until"])
        if now < busy_end_dt:
            is_busy = True
        else:
            state["busy_until"] = None
            save_state(state)
    except Exception:
        state["busy_until"] = None

if "view" not in st.session_state:
    st.session_state.view = "main"
if "toast_msg" not in st.session_state:
    st.session_state.toast_msg = None

if st.session_state.toast_msg:
    st.toast(st.session_state.toast_msg, icon="⚡")
    st.session_state.toast_msg = None

# Top Futuristic Header
st.markdown("## ⚡ STARK AI // NEURAL COMMAND HUD")
engine_badge = "⏸️ SYSTEM PAUSED" if state["paused"] else "🟢 AUTOPILOT ONLINE"

if is_busy and busy_end_dt:
    mins_left = max(1, int((busy_end_dt - now).total_seconds() // 60))
    st.markdown(f"""
    <div class="busy-banner">
        <strong>🔕 BUSY AUTOPILOT ACTIVE (Till {busy_end_dt.strftime('%I:%M %p')} • {mins_left} mins left)</strong><br>
        <small>No Approval Needed • Silent Execution ON • Notifications Muted</small>
    </div>
    """, unsafe_allow_html=True)
else:
    mode_badge = "🌙 NIGHT AUTONOMOUS (7 AM REPORT)" if state["night_mode"] else "☀️ DAY ACTIVE (APPROVAL / AUTO)"
    st.markdown(f"""
    <div class="hud-banner">
        <strong>{engine_badge}</strong> &nbsp;|&nbsp; <strong>{mode_badge}</strong><br>
        <small>Last Sync: {now.strftime('%d %b %Y, %H:%M:%S')} IST &nbsp;•&nbsp; Filter: Strict ≥80% Edge</small>
    </div>
    """, unsafe_allow_html=True)

# 4 Live HUD Metrics
surplus = max(0.0, state["balance"] - state["locked_vault"])
c1, c2 = st.columns(2)
c1.metric("💰 Total Wallet Balance", f"${state['balance']:,.2f}", f"{state['win_rate']}% Win Accuracy")
c2.metric("🔒 Protected Vault", f"${state['locked_vault']:,.2f}", f"Target: ${state['target_lock']:,.0f}" if state['target_lock'] > 0 else "No Lock")

c3, c4 = st.columns(2)
c3.metric("🚀 House-Money Surplus", f"${surplus:,.2f}", "Compounding Pool")
c4.metric("🎯 Active Target Lock", f"${state['target_lock']:,.0f}" if state["target_lock"] > 0 else "UNLOCKED", "Auto-Vault Trigger")

st.divider()

# ================= MAIN COMMAND DECK =================
if st.session_state.view == "main":
    # AI Command Chatbox for Natural Instructions
    st.subheader("💬 Stark AI Command Box")
    user_cmd = st.chat_input("Boliye: e.g. 'I am busy for 2 hours, trade without asking' ya 'Stop busy mode'")
    if user_cmd:
        cmd_lower = user_cmd.lower()
        if any(w in cmd_lower for w in ["stop", "cancel", "free", "back", "available", "khatam"]):
            state["busy_until"] = None
            save_state(state)
            st.session_state.toast_msg = "Busy Mode OFF! Normal mode active."
            st.rerun()
        elif any(w in cmd_lower for w in ["busy", "work", "meeting", "trade", "hour", "ghante", "silent"]):
            match = re.search(r"(\d+)", cmd_lower)
            hrs = int(match.group(1)) if match else 1
            hrs = max(1, min(12, hrs))
            end_time = datetime.now() + timedelta(hours=hrs)
            state["busy_until"] = end_time.isoformat()
            state["paused"] = False
            save_state(state)
            st.session_state.toast_msg = f"Done! {hrs}h Busy Autopilot ON (till {end_time.strftime('%I:%M %p')})."
            st.rerun()
        else:
            st.info("🤖 Samajh gaya! Aap likh sakte hain: `'Busy for 2 hours'` ya neeche ke quick buttons dabayein.")

    # Quick Busy Timer Controls
    st.markdown("**🔕 Quick Busy / Focus Autopilot (No Approval Needed):**")
    b_col1, b_col2, b_col3, b_col4 = st.columns(4)
    if b_col1.button("⏱️ 1 Hr", use_container_width=True):
        state["busy_until"] = (datetime.now() + timedelta(hours=1)).isoformat()
        state["paused"] = False
        save_state(state)
        st.session_state.toast_msg = "1 Hour Silent Autopilot ON!"
        st.rerun()
    if b_col2.button("⏱️ 2 Hrs", use_container_width=True):
        state["busy_until"] = (datetime.now() + timedelta(hours=2)).isoformat()
        state["paused"] = False
        save_state(state)
        st.session_state.toast_msg = "2 Hours Silent Autopilot ON!"
        st.rerun()
    if b_col3.button("⏱️ 4 Hrs", use_container_width=True):
        state["busy_until"] = (datetime.now() + timedelta(hours=4)).isoformat()
        state["paused"] = False
        save_state(state)
        st.session_state.toast_msg = "4 Hours Silent Autopilot ON!"
        st.rerun()
    if b_col4.button("🔔 Free Now", use_container_width=True):
        state["busy_until"] = None
        save_state(state)
        st.session_state.toast_msg = "Busy Mode OFF!"
        st.rerun()

    st.divider()
    st.subheader("🎛️ Tactical Control Deck")

    r1c1, r1c2 = st.columns(2)
    if r1c1.button("🔍 Live Weather Scan", use_container_width=True):
        state["last_scan"] = datetime.now().strftime("%H:%M:%S")
        save_state(state)
        st.session_state.view = "scan"
        st.rerun()
    if r1c2.button("🎯 Set Target Lock", use_container_width=True):
        st.session_state.view = "target"
        st.rerun()

    r2c1, r2c2 = st.columns(2)
    if r2c1.button("📜 Trade History", use_container_width=True):
        st.session_state.view = "history"
        st.rerun()
    if r2c2.button("⚡ Simulate Live Signal", use_container_width=True):
        if state["paused"]:
            st.session_state.toast_msg = "Agent Paused hai! Pehle Resume karein."
        else:
            win = random.choice([True, True, False])
            pnl = round(random.uniform(0.45, 1.15), 2) if win else -0.50
            state["balance"] = round(max(0.0, state["balance"] + pnl), 2)
            if state["target_lock"] > 0 and state["balance"] >= state["target_lock"]:
                state["locked_vault"] = state["target_lock"]
            exec_tag = " [Silent Auto]" if is_busy else ""
            state["history"].insert(0, {
                "Time": datetime.now().strftime("%d %b, %I:%M %p"),
                "Market": random.choice(["London Max Temp", "NYC Central Park", "Seoul Rain", "Paris Wind"]) + exec_tag,
                "Signal": f"BUY YES ({random.randint(81, 88)}%)",
                "Stake ($)": 1.00,
                "PnL ($)": pnl,
                "Status": "Won" if win else "Lost"
            })
            save_state(state)
            if is_busy:
                st.session_state.toast_msg = "Silent Trade Logged (Notification Muted)."
            else:
                st.session_state.toast_msg = f"Signal Executed: {'Won +$' + str(pnl) if win else 'Lost -$0.50'}"
        st.rerun()

    r3c1, r3c2 = st.columns(2)
    if r3c1.button("🌙 Sleep Mode (7 AM)" if not state["night_mode"] else "☀️ Wake / Day Mode", use_container_width=True):
        state["night_mode"] = not state["night_mode"]
        if state["night_mode"]:
            state["paused"] = False
            st.session_state.toast_msg = "Night Mode ON! Subah 7:00 AM IST report scheduled."
        else:
            st.session_state.toast_msg = "Day Mode ON! Live alerts active."
        save_state(state)
        st.rerun()

    if r3c2.button("⏸️ Pause Engine" if not state["paused"] else "▶️ Resume Engine", use_container_width=True):
        state["paused"] = not state["paused"]
        save_state(state)
        st.session_state.toast_msg = "Engine PAUSED!" if state["paused"] else "Engine RESUMED!"
        st.rerun()

# ================= TARGET LOCK VIEW =================
elif st.session_state.view == "target":
    st.subheader("🎯 Profit Vault Target Lock")
    st.info("Target hit hote hi utna amount safe vault mein lock ho jayega aur bacha hua surplus compound hota rahega.")

    t1, t2 = st.columns(2)
    if t1.button("🔒 Lock $50", use_container_width=True):
        state["target_lock"] = 50.0
        save_state(state)
        st.session_state.toast_msg = "Target Lock set to $50!"
        st.session_state.view = "main"
        st.rerun()
    if t2.button("🔒 Lock $200", use_container_width=True):
        state["target_lock"] = 200.0
        save_state(state)
        st.session_state.toast_msg = "Target Lock set to $200!"
        st.session_state.view = "main"
        st.rerun()

    t3, t4 = st.columns(2)
    if t3.button("🔒 Lock $500", use_container_width=True):
        state["target_lock"] = 500.0
        save_state(state)
        st.session_state.toast_msg = "Target Lock set to $500!"
        st.session_state.view = "main"
        st.rerun()
    if t4.button("🔒 Lock $1,000", use_container_width=True):
        state["target_lock"] = 1000.0
        save_state(state)
        st.session_state.toast_msg = "Target Lock set to $1,000!"
        st.session_state.view = "main"
        st.rerun()

    if st.button("🔓 Unlock Target (Full Compounding Mode)", use_container_width=True):
        state["target_lock"] = 0.0
        save_state(state)
        st.session_state.toast_msg = "Target Unlocked! Full balance compounding."
        st.session_state.view = "main"
        st.rerun()

    st.divider()
    b1, b2 = st.columns(2)
    if b1.button("⬅️ Back", use_container_width=True):
        st.session_state.view = "main"
        st.rerun()
    if b2.button("🏠 Main Menu", use_container_width=True):
        st.session_state.view = "main"
        st.rerun()

# ================= LIVE WEATHER SCAN VIEW =================
elif st.session_state.view == "scan":
    st.subheader(f"🔍 Global Weather Telemetry (Scanned: {state['last_scan']})")
    scan_df = pd.DataFrame([
        {"Station": "London Heathrow (EGLL)", "Forecast": "14.2°C Max", "Edge Prob": "84%", "Action": "🟢 EXECUTE BUY YES"},
        {"Station": "New York LaGuardia (KLGA)", "Forecast": "9.8°C Max", "Edge Prob": "81%", "Action": "🟢 EXECUTE BUY YES"},
        {"Station": "Tokyo Haneda (RJTT)", "Forecast": "Light Rain", "Edge Prob": "76%", "Action": "🟡 SKIP (<80% Rule)"},
        {"Station": "Chicago O'Hare (KORD)", "Forecast": "-2.1°C Snow", "Edge Prob": "86%", "Action": "🟢 EXECUTE BUY NO"}
    ])
    st.dataframe(scan_df, use_container_width=True, hide_index=True)

    st.divider()
    b1, b2 = st.columns(2)
    if b1.button("⬅️ Back", use_container_width=True):
        st.session_state.view = "main"
        st.rerun()
    if b2.button("🏠 Main Menu", use_container_width=True):
        st.session_state.view = "main"
        st.rerun()

# ================= TRADE HISTORY VIEW =================
elif st.session_state.view == "history":
    st.subheader("📜 Neural Execution Ledger (Trade History)")
    df_hist = pd.DataFrame(state["history"])

    status_filter = st.radio("Filter:", ["All", "Won", "Active", "Lost"], horizontal=True)
    if status_filter != "All" and "Status" in df_hist.columns:
        df_hist = df_hist[df_hist["Status"] == status_filter]

    st.dataframe(df_hist, use_container_width=True, hide_index=True)

    if not df_hist.empty:
        st.download_button(
            "📥 Export Ledger (CSV)",
            data=df_hist.to_csv(index=False).encode("utf-8"),
            file_name="stark_ai_ledger.csv",
            mime="text/csv",
            use_container_width=True
        )

    st.divider()
    b1, b2 = st.columns(2)
    if b1.button("⬅️ Back", use_container_width=True):
        st.session_state.view = "main"
        st.rerun()
    if b2.button("🏠 Main Menu", use_container_width=True):
        st.session_state.view = "main"
        st.rerun()
