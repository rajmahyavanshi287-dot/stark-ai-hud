import streamlit as st
import streamlit.components.v1 as components
import requests
import pandas as pd
import io
import re
from datetime import datetime

# --- PAGE CONFIG ---
st.set_page_config(
    page_title="STARK AI // NEURAL TRADING DESK v6.2",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# --- FUTURISTIC DARK HUD CSS ---
st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600;700;800&display=swap');
    .stApp { background-color: #0b0e17; color: #e2e8f0; font-family: 'JetBrains Mono', monospace; }
    .top-bar {
        display: flex; justify-content: space-between; align-items: center;
        background: #111625; border: 1px solid #1e293b; border-radius: 10px;
        padding: 10px 18px; margin-bottom: 12px;
    }
    .panel-hdr {
        font-size: 11px; font-weight: 700; color: #94a3b8;
        letter-spacing: 1px; text-transform: uppercase;
        border-bottom: 1px solid #1e293b; padding-bottom: 6px; margin-bottom: 10px;
        display: flex; justify-content: space-between;
    }
    .code-card {
        background: #090d16; border: 1px solid #1e293b; border-radius: 8px;
        padding: 10px; font-size: 11.5px; line-height: 1.5; color: #a5b4fc;
    }
    .log-stream {
        background: #070a12; border: 1px solid #1e293b; border-radius: 8px;
        padding: 10px; height: 245px; overflow-y: auto; font-size: 11.5px; line-height: 1.55;
    }
    .tag-scan { color: #38bdf8; font-weight: 700; }
    .tag-exec { color: #00ff88; font-weight: 700; }
    .tag-risk { color: #f59e0b; font-weight: 700; }
    .stat-pill {
        background: #090d16; border: 1px solid #1e293b; border-radius: 8px;
        padding: 8px 10px; text-align: center;
    }
    .stat-lbl { font-size: 10px; color: #64748b; }
    .stat-num { font-size: 16px; font-weight: 800; color: #f8fafc; margin-top: 2px; }
</style>
""", unsafe_allow_html=True)

# --- SESSION STATE ---
if "balance" not in st.session_state:
    st.session_state.balance = 50.00
if "target" not in st.session_state:
    st.session_state.target = 200.00
if "vault_locked" not in st.session_state:
    st.session_state.vault_locked = False
if "ceo_mode" not in st.session_state:
    st.session_state.ceo_mode = "SPRINT_22"
if "active_agent" not in st.session_state:
    st.session_state.active_agent = "SCAN"
if "last_bubble" not in st.session_state:
    st.session_state.last_bubble = "Live streaming 8 airport METAR stations..."
if "trade_ledger" not in st.session_state:
    st.session_state.trade_ledger = []
if "desk_logs" not in st.session_state:
    st.session_state.desk_logs = [
        ("SCAN", "23:35:05 SCAN -> CHIEF Multi-model weather grid synced (8 hubs)"),
        ("RISK", "23:35:10 RISK Vault-Lock guardrail armed at $200.00 floor"),
        ("EXEC", "23:35:14 FILLS Protocol V2 (pUSD) & Auto-Tax Excel Engine ready")
    ]
if "ceo_chat" not in st.session_state:
    st.session_state.ceo_chat = [
        {"role": "assistant", "content": "Boss, **Neural Trading Desk v6.2** live hai. Saare 6 sub-agents active hain aur Indian VDA Auto-Tax Excel (`.xlsx`) engine bhi ready hai!"}
    ]

def add_desk_log(agent, msg):
    ts = datetime.now().strftime("%H:%M:%S")
    st.session_state.active_agent = agent
    st.session_state.last_bubble = msg[:46] + ("..." if len(msg) > 46 else "")
    st.session_state.desk_logs.insert(0, (agent, f"{ts} {agent} {msg}"))
    if len(st.session_state.desk_logs) > 60:
        st.session_state.desk_logs.pop()

# --- POSITION SIZING ---
bal = st.session_state.balance
tgt = st.session_state.target
if bal >= tgt:
    st.session_state.vault_locked = True

if st.session_state.vault_locked:
    surplus = round(max(0.0, bal - tgt), 2)
    next_size = round(min(75.0, surplus * 0.35), 2) if surplus >= 1.5 else 0.0
    risk_pct = "SURPLUS 35%"
else:
    pct = 0.25 if st.session_state.ceo_mode == "AGGRESSIVE" else 0.22
    next_size = round(min(75.0, max(2.0, bal * pct)), 2)
    risk_pct = f"{int(pct*100)}%"

# --- TOP NAVIGATION BAR ---
st.markdown(f"""
<div class="top-bar">
    <div>
        <span style="color:#00ff88; font-weight:800; font-size:16px;">⚡ STARK AI</span>
        <span style="background:#1e293b; color:#38bdf8; padding:3px 8px; border-radius:6px; font-size:11px; margin-left:10px;">🖥️ AI Desk v6.2</span>
        <span style="background:#052e16; color:#00ff88; padding:3px 8px; border-radius:6px; font-size:11px; margin-left:6px;">● LIVE NEURAL STREAM</span>
    </div>
    <div style="display:flex; gap:18px; align-items:center;">
        <div><span style="font-size:10px; color:#94a3b8;">VAULT TARGET</span><br><b style="color:#38bdf8;">${tgt:.2f}</b></div>
        <div><span style="font-size:10px; color:#94a3b8;">TREASURY (pUSD)</span><br><b style="color:#00ff88; font-size:16px;">${bal:.2f}</b></div>
    </div>
</div>
""", unsafe_allow_html=True)

# --- 3-COLUMN FUTURISTIC TRADING DESK ---
col_left, col_mid, col_right = st.columns([1.15, 1.15, 1.0])

# === LEFT COLUMN: LIVE ANIMATED MULTI-AGENT NETWORK ===
with col_left:
    st.markdown('<div class="panel-hdr"><span>🏢 LIVE AGENT TRADING FLOOR</span><span style="color:#00ff88;">● STREAMING</span></div>', unsafe_allow_html=True)
    act = st.session_state.active_agent
    bub = st.session_state.last_bubble

    coords = {
        "MODELS": (180, 34), "SCAN": (70, 63), "METAR": (290, 63),
        "RISK": (70, 171), "SIZE": (290, 171), "FILLS": (180, 195), "CHIEF": (180, 115)
    }
    ax, ay = coords.get(act, (70, 63))

    floor_html = f"""
    <div style="background:#080c14; border:1px solid #1e293b; border-radius:10px; padding:10px; font-family:'JetBrains Mono',monospace; color:#e2e8f0;">
      <style>
        @keyframes dataFlow {{
          from {{ stroke-dashoffset: 24; }}
          to {{ stroke-dashoffset: 0; }}
        }}
        @keyframes corePulse {{
          0%, 100% {{ r: 30; opacity: 1; }}
          50% {{ r: 33; opacity: 0.88; }}
        }}
        @keyframes radarRing {{
          0% {{ r: 16; opacity: 0.9; stroke-width: 3; }}
          100% {{ r: 38; opacity: 0; stroke-width: 0.5; }}
        }}
        @keyframes floatBot {{
          0%, 100% {{ transform: translateY(0px); }}
          50% {{ transform: translateY(-3px); }}
        }}
        .beam {{ stroke-dasharray: 6, 6; animation: dataFlow 0.7s linear infinite; }}
        .ceo-core {{ animation: corePulse 2s ease-in-out infinite; }}
        .radar {{ fill: none; stroke: #00ff88; animation: radarRing 1.4s ease-out infinite; }}
        .bot-group {{ animation: floatBot 2.6s ease-in-out infinite; }}
      </style>

      <div style="background:#111827; border:1px solid #00ff8866; border-radius:8px; padding:7px 10px; font-size:11px; color:#00ff88; margin-bottom:10px;">
        💬 <b>[{act}]:</b> {bub}
      </div>

      <svg viewBox="0 0 360 232" width="100%" style="background:radial-gradient(circle at center, #111b33 0%, #070a12 75%); border-radius:8px; border:1px solid #1e293b;">
        <defs>
          <filter id="glow"><feGaussianBlur stdDeviation="3" result="coloredBlur"/><feMerge><feMergeNode in="coloredBlur"/><feMergeNode in="SourceGraphic"/></feMerge></filter>
        </defs>

        <line class="beam" x1="180" y1="35" x2="180" y2="115" stroke="#a78bfa" stroke-width="2.2"/>
        <line class="beam" x1="70" y1="65" x2="180" y2="115" stroke="#f87171" stroke-width="2.2"/>
        <line class="beam" x1="290" y1="65" x2="180" y2="115" stroke="#34d399" stroke-width="2.2"/>
        <line class="beam" x1="70" y1="170" x2="180" y2="115" stroke="#60a5fa" stroke-width="2.2"/>
        <line class="beam" x1="290" y1="170" x2="180" y2="115" stroke="#fb923c" stroke-width="2.2"/>
        <line class="beam" x1="180" y1="195" x2="180" y2="115" stroke="#22d3ee" stroke-width="2.2"/>

        <polygon points="180,35 290,65 290,170 180,195 70,170 70,65" fill="none" stroke="#1e293b" stroke-width="1" stroke-dasharray="3,3"/>
        <circle class="radar" cx="{ax}" cy="{ay}" r="18"/>

        <circle class="ceo-core" cx="180" cy="115" r="30" fill="#f8fafc" filter="url(#glow)"/>
        <rect x="171" y="106" width="5" height="14" rx="2" fill="#090d16"/>
        <rect x="184" y="106" width="5" height="14" rx="2" fill="#090d16"/>
        <text x="180" y="158" fill="#00ff88" font-size="9" font-weight="bold" text-anchor="middle">CHIEF CEO</text>

        <g class="bot-group">
          <polygon points="180,14 198,24 198,44 180,54 162,44 162,24" fill="#8b5cf6"/>
          <rect x="174" y="29" width="3" height="8" rx="1" fill="#090d16"/><rect x="182" y="29" width="3" height="8" rx="1" fill="#090d16"/>
          <text x="180" y="65" fill="#c4b5fd" font-size="8" text-anchor="middle">MODELS</text>
        </g>

        <g class="bot-group">
          <rect x="48" y="47" width="44" height="32" rx="14" fill="#ef4444"/>
          <rect x="63" y="58" width="3" height="8" rx="1" fill="#090d16"/><rect x="73" y="58" width="3" height="8" rx="1" fill="#090d16"/>
          <text x="70" y="90" fill="#fca5a5" font-size="8" text-anchor="middle">SCAN</text>
        </g>

        <g class="bot-group">
          <rect x="268" y="47" width="44" height="32" rx="14" fill="#10b981"/>
          <rect x="283" y="58" width="3" height="8" rx="1" fill="#090d16"/><rect x="293" y="58" width="3" height="8" rx="1" fill="#090d16"/>
          <text x="290" y="90" fill="#6ee7b7" font-size="8" text-anchor="middle">METAR</text>
        </g>

        <g class="bot-group">
          <polygon points="70,146 92,184 48,184" fill="#3b82f6"/>
          <rect x="65" y="166" width="3" height="7" rx="1" fill="#090d16"/><rect x="72" y="166" width="3" height="7" rx="1" fill="#090d16"/>
          <text x="70" y="196" fill="#93c5fd" font-size="8" text-anchor="middle">RISK</text>
        </g>

        <g class="bot-group">
          <polygon points="290,146 312,184 268,184" fill="#f97316"/>
          <rect x="285" y="166" width="3" height="7" rx="1" fill="#090d16"/><rect x="292" y="166" width="3" height="7" rx="1" fill="#090d16"/>
          <text x="290" y="196" fill="#fdba74" font-size="8" text-anchor="middle">SIZE</text>
        </g>

        <g class="bot-group">
          <circle cx="180" cy="195" r="16" fill="#06b6d4"/>
          <rect x="174" y="190" width="3" height="8" rx="1" fill="#090d16"/><rect x="183" y="190" width="3" height="8" rx="1" fill="#090d16"/>
          <text x="180" y="222" fill="#67e8f9" font-size="8" text-anchor="middle">FILLS</text>
        </g>
      </svg>
    </div>
    """
    components.html(floor_html, height=298)

    b1, b2, b3 = st.columns(3)
    if b1.button("🔍 Scan", use_container_width=True):
        add_desk_log("SCAN", "Swept 8 hubs: NYC KLGA (EV +2.1x @ $0.19), Seoul (EV +2.5x)")
        st.rerun()
    if b2.button("⚡ Win TP", use_container_width=True):
        if next_size > 0:
            pnl = round(next_size * 2.5, 2)
            st.session_state.balance = round(st.session_state.balance + pnl, 2)
            st.session_state.trade_ledger.append({
                "Time_IST": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "Market": "NYC KLGA Bracket",
                "Action": "Limit Buy @ $0.20 -> Auto-TP @ $0.70",
                "Stake_pUSD": next_size,
                "PnL_pUSD": pnl,
                "Balance_pUSD": st.session_state.balance
            })
            add_desk_log("FILLS", f"Auto-TP @ $0.70 filled! +${pnl:.2f} pUSD locked")
            st.rerun()
    if b3.button("🛡️ Loss", use_container_width=True):
        if next_size > 0:
            loss = min(next_size, max(0.0, st.session_state.balance - tgt)) if st.session_state.vault_locked else next_size
            st.session_state.balance = round(st.session_state.balance - loss, 2)
            st.session_state.trade_ledger.append({
                "Time_IST": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "Market": "Chicago KORD Bracket",
                "Action": "Stop-Loss / Settled Loss",
                "Stake_pUSD": loss,
                "PnL_pUSD": -loss,
                "Balance_pUSD": st.session_state.balance
            })
            add_desk_log("RISK", f"Stop-loss capped at -${loss:.2f}. Vault intact.")
            st.rerun()

# === CENTER COLUMN: AI ANALYSIS CHART + OWNER <-> CEO DESK ===
with col_mid:
    st.markdown('<div class="panel-hdr"><span>📈 AI ANALYSIS & ODDS EDGE</span><span style="color:#38bdf8;">NYC KLGA • +2.1x EV</span></div>', unsafe_allow_html=True)
    chart_df = pd.DataFrame({
        "Market Odds ($)": [0.16, 0.18, 0.19, 0.24, 0.38, 0.55, 0.70],
        "AI Fair Value ($)": [0.68, 0.70, 0.72, 0.72, 0.74, 0.75, 0.75]
    })
    st.line_chart(chart_df, height=135)

    m1, m2, m3 = st.columns(3)
    m1.markdown('<div class="stat-pill"><div class="stat-lbl">AI YES PROB</div><div class="stat-num" style="color:#00ff88;">78.5%</div></div>', unsafe_allow_html=True)
    m2.markdown('<div class="stat-pill"><div class="stat-lbl">SETUP SCORE</div><div class="stat-num" style="color:#38bdf8;">+2.10x</div></div>', unsafe_allow_html=True)
    m3.markdown(f'<div class="stat-pill"><div class="stat-lbl">ORDER SIZE</div><div class="stat-num">${next_size:.2f}</div></div>', unsafe_allow_html=True)

    st.markdown("<div style='margin-top:8px; font-size:11px; color:#94a3b8;'>👔 OWNER ↔ CHIEF CEO DIRECTIVE</div>", unsafe_allow_html=True)
    chat_box = st.container(height=155)
    with chat_box:
        for m in st.session_state.ceo_chat:
            with st.chat_message(m["role"]):
                st.markdown(m["content"])

    cmd_in = st.chat_input("Order CEO (e.g. 'Target 300', 'Aggressive', 'Report')...")
    if cmd_in:
        st.session_state.ceo_chat.append({"role": "user", "content": cmd_in})
        low = cmd_in.lower()
        nums = re.findall(r"\d+", low)
        if "target" in low and nums:
            st.session_state.target = float(nums[0])
            st.session_state.vault_locked = st.session_state.balance >= st.session_state.target
            add_desk_log("CHIEF", f"Owner updated Vault Target to ${st.session_state.target:.2f}")
            rep = f"Done Boss. Vault Target ab **${st.session_state.target:.2f}** set hai."
        elif "aggressive" in low or "sprint" in low:
            st.session_state.ceo_mode = "AGGRESSIVE"
            add_desk_log("SIZE", "Risk mode switched to AGGRESSIVE (25% sizing)")
            rep = "Aggressive Sprint (25% compound sizing) activate kar diya hai, Boss."
        else:
            add_desk_log("CHIEF", f"Directive acknowledged: {cmd_in}")
            rep = f"Treasury **${bal:.2f}** | Target **${tgt:.2f}** | Next Order **${next_size:.2f}**. Saare 6 agents live scan par hain."
        st.session_state.ceo_chat.append({"role": "assistant", "content": rep})
        st.rerun()

# === RIGHT COLUMN: DESK.PY RULES + DESK.LOG TERMINAL + AUTO-TAX EXCEL ===
with col_right:
    st.markdown('<div class="panel-hdr"><span>⚙️ DESK.PY</span><span style="color:#64748b;">LIVE PARAMETERS</span></div>', unsafe_allow_html=True)
    st.markdown(f"""
    <div class="code-card">
        <span style="color:#38bdf8;">RULES</span> = {{<br>
        &nbsp;&nbsp;<span style="color:#94a3b8;">"hubs"</span>: <span style="color:#00ff88;">["NYC","LON","SEL","ORD"]</span>,<br>
        &nbsp;&nbsp;<span style="color:#94a3b8;">"risk_per_trade"</span>: <span style="color:#f59e0b;">"{risk_pct}"</span>,<br>
        &nbsp;&nbsp;<span style="color:#94a3b8;">"vault_lock_floor"</span>: <span style="color:#00ff88;">"${tgt:.2f}"</span>,<br>
        &nbsp;&nbsp;<span style="color:#94a3b8;">"ai_min_yes"</span>: <span style="color:#f59e0b;">"72%"</span>,<br>
        &nbsp;&nbsp;<span style="color:#94a3b8;">"auto_tp_limit"</span>: <span style="color:#00ff88;">"$0.70 (3.5x)"</span><br>
        }}
    </div>
    """, unsafe_allow_html=True)

    st.markdown(f'<div class="panel-hdr" style="margin-top:10px;"><span>📟 desk.log</span><span>{len(st.session_state.desk_logs)} events</span></div>', unsafe_allow_html=True)
    logs_html = '<div class="log-stream">'
    for ag, txt in st.session_state.desk_logs:
        cls = "tag-exec" if ag in ["FILLS", "CHIEF"] else ("tag-risk" if ag in ["RISK", "SIZE"] else "tag-scan")
        logs_html += f'<div class="{cls}">{txt}</div>'
    logs_html += '</div>'
    st.markdown(logs_html, unsafe_allow_html=True)

    # Auto-Tax Formatted Excel Export (.xlsx)
    if st.session_state.trade_ledger:
        USD_TO_INR = 88.0
        df_trades = pd.DataFrame(st.session_state.trade_ledger)
        df_trades["PnL_INR"] = (df_trades["PnL_pUSD"] * USD_TO_INR).round(2)

        gross_profit_usd = df_trades[df_trades["PnL_pUSD"] > 0]["PnL_pUSD"].sum()
        total_loss_usd = abs(df_trades[df_trades["PnL_pUSD"] < 0]["PnL_pUSD"].sum())
        gross_profit_inr = round(gross_profit_usd * USD_TO_INR, 2)
        tax_30_pct = round(gross_profit_inr * 0.30, 2)
        cess_4_pct = round(tax_30_pct * 0.04, 2)
        total_tax_inr = round(tax_30_pct + cess_4_pct, 2)
        net_after_tax_inr = round(gross_profit_inr - total_tax_inr, 2)

        df_summary = pd.DataFrame([
            {"Particulars (Indian VDA Tax - Sec 115BBH)": "Total Winning Trades Profit (Gross Gain)", "Amount (USD)": round(gross_profit_usd, 2), "Amount (INR)": gross_profit_inr},
            {"Particulars (Indian VDA Tax - Sec 115BBH)": "Total Losing Trades (Non-Deductible under Sec 115BBH)", "Amount (USD)": round(total_loss_usd, 2), "Amount (INR)": round(total_loss_usd * USD_TO_INR, 2)},
            {"Particulars (Indian VDA Tax - Sec 115BBH)": "Flat 30% VDA Income Tax", "Amount (USD)": "-", "Amount (INR)": tax_30_pct},
            {"Particulars (Indian VDA Tax - Sec 115BBH)": "4% Health & Education Cess", "Amount (USD)": "-", "Amount (INR)": cess_4_pct},
            {"Particulars (Indian VDA Tax - Sec 115BBH)": "TOTAL ESTIMATED TAX PAYABLE (31.2%)", "Amount (USD)": "-", "Amount (INR)": total_tax_inr},
            {"Particulars (Indian VDA Tax - Sec 115BBH)": "NET CLEAN PROFIT IN HAND (After Tax)", "Amount (USD)": "-", "Amount (INR)": net_after_tax_inr},
        ])

        excel_buffer = io.BytesIO()
        with pd.ExcelWriter(excel_buffer, engine="openpyxl") as writer:
            df_summary.to_excel(writer, sheet_name="Tax_Summary_INR", index=False)
            df_trades.to_excel(writer, sheet_name="Trade_Ledger", index=False)
            for sheet in writer.sheets.values():
                for col in sheet.columns:
                    max_len = max(len(str(cell.value or "")) for cell in col) + 4
                    sheet.column_dimensions[col[0].column_letter].width = max_len

        st.download_button(
            "📊 Download Auto-Tax Excel (.xlsx)",
            data=excel_buffer.getvalue(),
            file_name="Stark_AI_Indian_Tax_Report.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True
        )
