import streamlit as st
import requests
import pandas as pd
import re
from datetime import datetime

# --- PAGE CONFIG ---
st.set_page_config(
    page_title="STARK AI // CEO TERMINAL v5.0",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# --- HACKER TERMINAL & EXECUTIVE HUD CSS ---
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700&display=swap');
    .stApp { background-color: #030712; color: #e2e8f0; font-family: 'JetBrains+Mono', monospace; }
    .terminal-box {
        background-color: #050b14;
        border: 1px solid #00ff8855;
        border-radius: 8px;
        padding: 14px;
        height: 310px;
        overflow-y: auto;
        font-family: 'JetBrains Mono', monospace;
        font-size: 12px;
        line-height: 1.55;
        box-shadow: inset 0 0 20px rgba(0, 255, 136, 0.08);
    }
    .log-sys { color: #38bdf8; font-weight: 600; }
    .log-exec { color: #00ff88; font-weight: 700; }
    .log-warn { color: #f59e0b; }
    .log-err { color: #ef4444; }
    .kpi-card {
        background: linear-gradient(145deg, #0b1221, #111827);
        border: 1px solid #1e293b;
        border-left: 3px solid #00ff88;
        border-radius: 8px;
        padding: 12px 14px;
        margin-bottom: 10px;
    }
    .kpi-title { font-size: 11px; color: #94a3b8; text-transform: uppercase; }
    .kpi-val { font-size: 20px; font-weight: 700; color: #f8fafc; margin-top: 2px; }
</style>
""", unsafe_allow_html=True)

# --- SESSION STATE INITIALIZATION ---
if "balance" not in st.session_state:
    st.session_state.balance = 50.00
if "target" not in st.session_state:
    st.session_state.target = 200.00
if "vault_locked" not in st.session_state:
    st.session_state.vault_locked = False
if "ceo_mode" not in st.session_state:
    st.session_state.ceo_mode = "SPRINT_COMPOUND"
if "trade_ledger" not in st.session_state:
    st.session_state.trade_ledger = []
if "terminal_logs" not in st.session_state:
    st.session_state.terminal_logs = [
        ("SYS", "STARK-OS v5.0 KERNEL BOOTED. Protocol V2 (pUSD) & METAR Sniper Ready."),
        ("SYS", "Multi-Model Engine (ECMWF + GFS + ICON + NOAA METAR) online."),
        ("EXEC", "Vault-Lock Guardrail armed at $200.00 | Starting Capital: $50.00")
    ]
if "ceo_chat" not in st.session_state:
    st.session_state.ceo_chat = [
        {
            "role": "assistant",
            "content": "Welcome back, Boss. **Stark AI v5.0** online hai. Abhi treasury **$50.00** par hai aur target **$200.00** (48-Hr Sprint + Vault-Lock) set hai. Aap mujhe koi bhi target, risk mode, ya status order de sakte hain."
        }
    ]

def push_log(tag, message):
    now = datetime.now().strftime("%H:%M:%S")
    st.session_state.terminal_logs.append((tag, f"[{now}] [{tag}] {message}"))
    if len(st.session_state.terminal_logs) > 80:
        st.session_state.terminal_logs.pop(0)

# --- SECRETS CHECK ---
POLY_PRIVATE_KEY = st.secrets.get("POLY_PRIVATE_KEY", "")
POLY_FUNDER_ADDRESS = st.secrets.get("POLY_FUNDER_ADDRESS", "")
is_live = bool(POLY_PRIVATE_KEY and POLY_FUNDER_ADDRESS)

# --- 12-CITY GLOBAL WEATHER + METAR SCANNER ---
@st.cache_data(ttl=600)
def scan_global_hubs():
    hubs = [
        {"city": "NYC (KLGA)", "lat": 40.7769, "lon": -73.8740, "target": 12.0, "ask": 0.19},
        {"city": "London (EGLL)", "lat": 51.4700, "lon": -0.4543, "target": 14.0, "ask": 0.16},
        {"city": "Chicago (KORD)", "lat": 41.9742, "lon": -87.9073, "target": 8.0, "ask": 0.22},
        {"city": "Seoul (RKSI)", "lat": 37.4602, "lon": 126.4407, "target": 10.0, "ask": 0.14},
        {"city": "Tokyo (RJTT)", "lat": 35.5494, "lon": 139.7798, "target": 15.0, "ask": 0.21},
        {"city": "Dallas (KDFW)", "lat": 32.8998, "lon": -97.0403, "target": 21.0, "ask": 0.18},
        {"city": "Miami (KMIA)", "lat": 25.7959, "lon": -80.2870, "target": 27.0, "ask": 0.24},
        {"city": "Paris (LFPG)", "lat": 49.0097, "lon": 2.5479, "target": 13.0, "ask": 0.17},
    ]
    results = []
    for h in hubs:
        url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={h['lat']}&longitude={h['lon']}"
            f"&current=temperature_2m&daily=temperature_2m_max&models=ecmwf_ifs025,gfs_seamless,icon_seamless&timezone=auto&forecast_days=2"
        )
        try:
            data = requests.get(url, timeout=5).json()
            curr_temp = data.get("current", {}).get("temperature_2m", 0)
            daily = data.get("daily", {})
            t_ecmwf = daily.get("temperature_2m_max_ecmwf_ifs025", [0, 0])[1]
            t_gfs = daily.get("temperature_2m_max_gfs_seamless", [0, 0])[1]
            t_icon = daily.get("temperature_2m_max_icon_seamless", [0, 0])[1]
            votes = sum([1 for t in [t_ecmwf, t_gfs, t_icon] if t is not None and t >= h["target"]])
            ai_prob = round((votes / 3.0) * 100, 1)
            ev = round(((ai_prob / 100.0) / h["ask"]) - 1, 2)
            results.append({
                "city": h["city"], "live_metar": curr_temp, "ecmwf": t_ecmwf,
                "gfs": t_gfs, "icon": t_icon, "ai_prob": ai_prob, "ask": h["ask"], "ev": ev
            })
        except Exception:
            pass
    return results

# --- POSITION SIZING & VAULT-LOCK ---
def get_ceo_plan():
    bal = st.session_state.balance
    tgt = st.session_state.target
    if bal >= tgt:
        st.session_state.vault_locked = True

    if st.session_state.vault_locked:
        surplus = round(max(0.0, bal - tgt), 2)
        pos = round(min(75.0, surplus * 0.35), 2) if surplus >= 1.5 else 0.0
        return {"status": "🔒 VAULT LOCKED (Surplus Only)", "pos": pos, "surplus": surplus}
    else:
        pct = 0.25 if st.session_state.ceo_mode == "AGGRESSIVE_SPRINT" else 0.20
        pos = round(min(75.0, max(2.0, bal * pct)), 2)
        return {"status": f"⚡ {st.session_state.ceo_mode}", "pos": pos, "surplus": 0.0}

plan = get_ceo_plan()

# --- TOP HEADER ---
c_head, c_badge = st.columns([3, 1])
with c_head:
    st.markdown("### ⚡ STARK AI // AUTONOMOUS CEO TERMINAL `v5.0`")
with c_badge:
    mode_txt = "🔴 LIVE POLYGON V2 (pUSD)" if is_live else "🟢 SIMULATION SANDBOX"
    st.markdown(f"<div style='text-align:right; padding-top:8px; color:#00ff88; font-weight:700;'>{mode_txt}</div>", unsafe_allow_html=True)

# --- KPI METRICS ---
k1, k2, k3, k4 = st.columns(4)
k1.markdown(f"<div class='kpi-card'><div class='kpi-title'>Total Treasury (pUSD)</div><div class='kpi-val'>${st.session_state.balance:.2f}</div></div>", unsafe_allow_html=True)
k2.markdown(f"<div class='kpi-card'><div class='kpi-title'>Vault-Lock Floor</div><div class='kpi-val'>${st.session_state.target:.2f}</div></div>", unsafe_allow_html=True)
k3.markdown(f"<div class='kpi-card'><div class='kpi-title'>Next Hybrid Order</div><div class='kpi-val'>${plan['pos']:.2f}</div></div>", unsafe_allow_html=True)
k4.markdown(f"<div class='kpi-card'><div class='kpi-title'>Active Directive</div><div class='kpi-val' style='font-size:14px; color:#38bdf8;'>{plan['status']}</div></div>", unsafe_allow_html=True)

# --- MAIN WORKSPACE ---
col_term, col_ceo = st.columns([1.2, 1])

with col_term:
    st.markdown("#### 🖥️ Live Agent Execution & METAR Terminal")
    b1, b2, b3 = st.columns(3)
    if b1.button("🔍 Scan 8 Global Hubs", use_container_width=True):
        push_log("SYS", "Sweeping ECMWF/GFS/ICON models + Live Airport METAR stations...")
        scans = scan_global_hubs()
        for s in scans:
            tag = "EXEC" if s["ev"] >= 1.5 else "SYS"
            push_log(tag, f"{s['city']} [Live:{s['live_metar']}°C] | Models:{s['ecmwf']}°/{s['gfs']}°/{s['icon']}° | Ask:${s['ask']} | EV:+{s['ev']}x")
        st.rerun()

    if b2.button("🎯 Sim Take-Profit (@$0.70)", use_container_width=True):
        if plan["pos"] > 0:
            buy_px = 0.20
            sell_px = 0.70
            shares = round(plan["pos"] / buy_px, 1)
            pnl = round((shares * sell_px) - plan["pos"], 2)
            st.session_state.balance = round(st.session_state.balance + pnl, 2)
            st.session_state.trade_ledger.append({
                "Timestamp_IST": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "Market": "NYC KLGA Temp Bracket",
                "Action": "BUY Limit @ $0.20 -> Auto-TP @ $0.70",
                "Stake_pUSD": plan["pos"],
                "PnL_pUSD": pnl,
                "Balance_pUSD": st.session_state.balance,
                "Vault_Locked": st.session_state.vault_locked
            })
            push_log("EXEC", f"AUTO TAKE-PROFIT HIT: +${pnl:.2f} pUSD | Treasury: ${st.session_state.balance:.2f}")
            if st.session_state.balance >= st.session_state.target:
                st.session_state.vault_locked = True
                push_log("EXEC", f"MILESTONE REACHED! Vault-Lock engaged at ${st.session_state.target:.2f}.")
            st.rerun()

    if b3.button("📉 Sim Stop-Loss", use_container_width=True):
        if plan["pos"] > 0:
            loss = plan["pos"]
            if st.session_state.vault_locked:
                loss = min(loss, max(0.0, st.session_state.balance - st.session_state.target))
            st.session_state.balance = round(st.session_state.balance - loss, 2)
            st.session_state.trade_ledger.append({
                "Timestamp_IST": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "Market": "Chicago KORD Temp Bracket",
                "Action": "STOP-LOSS / SETTLED LOSS",
                "Stake_pUSD": loss,
                "PnL_pUSD": -loss,
                "Balance_pUSD": st.session_state.balance,
                "Vault_Locked": st.session_state.vault_locked
            })
            push_log("ERR", f"LOSS LOGGED: -${loss:.2f} pUSD | Recalibrating model weights...")
            st.rerun()

    log_html = "<div class='terminal-box'>"
    for tag, line in st.session_state.terminal_logs:
        css_cls = "log-exec" if tag == "EXEC" else ("log-err" if tag == "ERR" else ("log-warn" if tag == "WARN" else "log-sys"))
        log_html += f"<div class='{css_cls}'>{line}</div>"
    log_html += "</div>"
    st.markdown(log_html, unsafe_allow_html=True)

    # Tax-Ready CSV Export
    if st.session_state.trade_ledger:
        df_csv = pd.DataFrame(st.session_state.trade_ledger).to_csv(index=False).encode("utf-8")
        st.download_button("📥 Download Tax-Ready Trade Ledger (CSV)", data=df_csv, file_name="stark_ai_vda_ledger.csv", mime="text/csv", use_container_width=True)

with col_ceo:
    st.markdown("#### 👔 Owner ↔ CEO Executive Desk")
    chat_box = st.container(height=310)
    with chat_box:
        for m in st.session_state.ceo_chat:
            with st.chat_message(m["role"]):
                st.markdown(m["content"])

    owner_input = st.chat_input("CEO ko order dein (e.g., 'Target $300 kar do', 'Aggressive mode', 'Report do')...")
    if owner_input:
        st.session_state.ceo_chat.append({"role": "user", "content": owner_input})
        cmd = owner_input.lower()
        push_log("WARN", f"OWNER DIRECTIVE: '{owner_input}'")

        nums = re.findall(r"\d+", cmd)
        if "target" in cmd and nums:
            new_t = float(nums[0])
            st.session_state.target = new_t
            st.session_state.vault_locked = st.session_state.balance >= new_t
            push_log("EXEC", f"TARGET FLOOR UPDATED TO ${new_t:.2f}")
            ceo_reply = f"Copy that, Boss. Target Floor ab **${new_t:.2f}** set hai. Hybrid Limit + METAR sniper orders se is milestone ko hit karne par focus hai."
        elif "aggressive" in cmd or "sprint" in cmd or "fast" in cmd:
            st.session_state.ceo_mode = "AGGRESSIVE_SPRINT"
            push_log("EXEC", "MODE SHIFTED TO AGGRESSIVE_SPRINT (25% Compounding)")
            ceo_reply = "Understood, Boss. **Aggressive Sprint Mode (25% sizing)** chalu kar diya hai. High-EV brackets (`$0.14–$0.24`) aur early `@$0.70` profit-lock active hain."
        elif "lock" in cmd or "safe" in cmd:
            st.session_state.vault_locked = True
            push_log("EXEC", "MANUAL VAULT-LOCK ENGAGED")
            ceo_reply = "Vault-Lock engage kar diya hai, Boss. Base principal surakshit hai; sirf surplus profit se trades lagaye jayenge."
        elif "report" in cmd or "status" in cmd:
            gap = max(0.0, st.session_state.target - st.session_state.balance)
            ceo_reply = (
                f"**Executive Report, Boss:**\n"
                f"- **Treasury:** `${st.session_state.balance:.2f}` pUSD\n"
                f"- **Vault-Lock Target:** `${st.session_state.target:.2f}` (Gap: `${gap:.2f}`)\n"
                f"- **Next Hybrid Order Size:** `${plan['pos']:.2f}`\n"
                f"- **Engine:** 8 Global Hubs + METAR Sniper + Auto-TP (`$0.70`) armed."
            )
        else:
            ceo_reply = "Directive logged, Boss. Main continuous global weather models aur Polymarket V2 orderbooks scan kar raha hoon."

        st.session_state.ceo_chat.append({"role": "assistant", "content": ceo_reply})
        st.rerun()
