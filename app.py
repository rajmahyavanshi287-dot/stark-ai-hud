import os
import re
import json
import time
import threading
import smtplib
from decimal import Decimal
from datetime import datetime, timezone
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from io import BytesIO

import requests
import openpyxl
from flask import Flask, jsonify, request, send_file, render_template_string
from polymarket import PublicClient, SecureClient

app = Flask(__name__)

# --- ENVIRONMENT VARIABLES (Set in Railway) ---
POLY_PRIVATE_KEY = os.getenv("POLY_PRIVATE_KEY", "").strip()
POLY_FUNDER = os.getenv("POLY_FUNDER_ADDRESS", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
BOSS_EMAIL = os.getenv("BOSS_EMAIL", "").strip()
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").strip()
LIVE_TRADING = os.getenv("LIVE_TRADING", "true").lower() == "true"

WEATHER_KEYWORDS = (
    "temperature", "highest temp", "lowest temp", "max temp", "min temp",
    "rain", "rainfall", "snow", "snowfall", "precipitation", "weather", "°c", "°f"
)

AIRPORT_STATIONS = [
    {"city": "London", "icao": "EGLL", "lat": 51.4700, "lon": -0.4543},
    {"city": "New York", "icao": "KLGA", "lat": 40.7769, "lon": -73.8740},
    {"city": "Chicago", "icao": "KORD", "lat": 41.9742, "lon": -87.9073},
    {"city": "Tokyo", "icao": "RJTT", "lat": 35.5494, "lon": 139.7798},
    {"city": "Seoul", "icao": "RKSI", "lat": 37.4602, "lon": 126.4407},
    {"city": "Dallas", "icao": "KDFW", "lat": 32.8998, "lon": -97.0403},
    {"city": "Miami", "icao": "KMIA", "lat": 25.7959, "lon": -80.2870},
]

# --- GLOBAL MULTI-AGENT STATE ---
STATE = {
    "status": "ACTIVE",
    "active_agent": "CHIEF",
    "ceo_mode": "SPRINT_COMPOUND",
    "treasury_pusd": 41.47,
    "vault_locked_pusd": 0.00,
    "target_floor": 200.00,
    "vault_locked": False,
    "min_confidence": 0.72,
    "min_ev": 1.50,
    "max_entry_price": 0.22,
    "auto_tp_price": 0.70,
    "metar_snapshot": {},
    "model_consensus": {},
    "active_positions": [],
    "closed_trades": [],
    "logs": [],
    "ceo_chat": [
        {
            "role": "ceo",
            "text": "Good day, Boss. Mera neural brain ab live hai—aap mujhse strategy, weather data, active trades, risk settings, ya kisi bhi target par seedha baat kar sakte hain."
        }
    ],
    "monthly_report_ready": False,
    "last_report_month": "",
    "latest_ceo_report": {}
}

def add_log(agent, msg):
    STATE["active_agent"] = agent
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    entry = f"[{ts}] [{agent}] {msg}"
    STATE["logs"].insert(0, entry)
    STATE["logs"] = STATE["logs"][:100]
    print(entry, flush=True)

# --- POLYMARKET UNIFIED SDK INITIALIZATION ---
public_client = PublicClient()
secure_client = None

if POLY_PRIVATE_KEY and POLY_FUNDER:
    try:
        secure_client = SecureClient.create(
            private_key=POLY_PRIVATE_KEY,
            wallet=POLY_FUNDER
        )
        detected_wallet = getattr(secure_client, "wallet", POLY_FUNDER)
        wallet_type = getattr(secure_client, "wallet_type", "deposit")
        add_log("CHIEF", f"Polymarket Deposit Wallet linked ({str(detected_wallet)[:10]}... | {wallet_type}).")
    except Exception as e:
        add_log("RISK", f"SecureClient Init failed: {str(e)}")
elif not POLY_FUNDER:
    add_log("RISK", "POLY_FUNDER_ADDRESS missing in Railway Variables!")

def send_polymarket_limit_order(asset_id, side_str, price_float, size_float):
    price_dec = Decimal(str(round(price_float, 2)))
    size_dec = Decimal(str(round(size_float, 2)))

    if hasattr(secure_client, "place_limit_order"):
        return secure_client.place_limit_order(
            asset_id=asset_id,
            side=side_str,
            price=price_dec,
            size=size_dec
        )

    signed = secure_client.create_limit_order(
        asset_id=asset_id,
        side=side_str,
        price=price_dec,
        size=size_dec
    )
    for submit_fn_name in ("submit_order", "post_order", "send_order"):
        if hasattr(secure_client, submit_fn_name):
            return getattr(secure_client, submit_fn_name)(signed)

    raise RuntimeError("No order submission method found on SecureClient")

# --- REAL LLM BRAIN FOR CHIEF CEO (GEMINI 3 FLASH + AUTO-FALLBACK) ---
def ask_chief_ceo_brain(user_msg):
    cmd = user_msg.lower()
    nums = re.findall(r"\d+(?:\.\d+)?", cmd)
    action_notes = []

    if "target" in cmd and nums:
        new_t = float(nums[0])
        STATE["target_floor"] = new_t
        STATE["vault_locked"] = STATE["treasury_pusd"] >= new_t
        action_notes.append(f"Updated target_floor to ${new_t:.2f}")
    if "aggressive" in cmd or "sprint" in cmd:
        STATE["ceo_mode"] = "AGGRESSIVE_SPRINT"
        action_notes.append("Switched ceo_mode to AGGRESSIVE_SPRINT (25% Quarter-Kelly)")
    elif "conservative" in cmd or "safe mode" in cmd:
        STATE["ceo_mode"] = "SPRINT_COMPOUND"
        action_notes.append("Switched ceo_mode to SPRINT_COMPOUND (15% conservative)")
    if "vault lock" in cmd or "lock profit" in cmd:
        STATE["vault_locked"] = True
        STATE["vault_locked_pusd"] = STATE["treasury_pusd"]
        action_notes.append(f"Engaged Vault-Lock at ${STATE['vault_locked_pusd']:.2f}")
    if "pause" in cmd or "trading band" in cmd:
        STATE["status"] = "PAUSED"
        action_notes.append("Set system status to PAUSED")
    elif "resume" in cmd or "trading chalu" in cmd:
        STATE["status"] = "ACTIVE"
        action_notes.append("Set system status to ACTIVE")

    if not GEMINI_API_KEY:
        return (
            "Boss, Railway Variables mein `GEMINI_API_KEY` missing hai, isliye mera conversational brain abhi offline hai. "
            f"System status: {STATE['status']} | Treasury: ${STATE['treasury_pusd']:.2f} | Target: ${STATE['target_floor']:.2f}."
        )

    live_context = {
        "system_status": STATE["status"],
        "ceo_mode": STATE["ceo_mode"],
        "free_treasury_pusd": STATE["treasury_pusd"],
        "target_floor_pusd": STATE["target_floor"],
        "vault_locked": STATE["vault_locked"],
        "vault_locked_pusd": STATE["vault_locked_pusd"],
        "risk_rules": {
            "min_confidence": STATE["min_confidence"],
            "min_ev": STATE["min_ev"],
            "max_entry_price": STATE["max_entry_price"],
            "auto_tp_price": STATE["auto_tp_price"]
        },
        "active_positions": STATE["active_positions"],
        "closed_trades_count": len(STATE["closed_trades"]),
        "recent_closed_trades": STATE["closed_trades"][:5],
        "live_airport_metar": STATE["metar_snapshot"],
        "weather_model_consensus": STATE["model_consensus"],
        "recent_system_logs": STATE["logs"][:12],
        "actions_executed_just_now": action_notes
    }

    system_prompt = (
        "You are CHIEF, the autonomous AI CEO of Stark AI Weather Hedge Fund on Polymarket. "
        "The user is your Boss (Owner). Reply in natural Hinglish (matching the user's tone), concisely, smartly, and directly—NEVER repeat a canned template. "
        "You manage 6 sub-agents: SCAN (weather markets), MODELS (ECMWF/GFS/ICON), METAR (airport observations), RISK (Vault-Lock & EV gatekeeper), SIZE (Quarter-Kelly), and FILLS (execution & $0.70 Auto-TP). "
        "Use the exact live system telemetry provided below to answer questions about open/closed trades, weather forecasts, strategy, why a trade was taken or skipped, or how to hit the target."
    )

    history = []
    for m in STATE["ceo_chat"][-6:]:
        role = "user" if m["role"] == "owner" else "model"
        history.append({"role": role, "parts": [{"text": m["text"]}]})

    history.append({
        "role": "user",
        "parts": [{"text": f"LIVE_TELEMETRY:\n{json.dumps(live_context)}\n\nBOSS_MESSAGE: {user_msg}"}]
    })

    models_to_try = ["gemini-3-flash-preview", "gemini-3.1-flash-lite-preview"]
    last_err = ""
    for model_name in models_to_try:
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent?key={GEMINI_API_KEY}",
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": history,
                    "generationConfig": {"temperature": 0.6, "maxOutputTokens": 450}
                },
                timeout=15
            )
            if resp.status_code == 200:
                data = resp.json()
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
            last_err = f"status {resp.status_code}: {resp.text[:120]}"
        except Exception as e:
            last_err = str(e)[:100]

    return f"Boss, Gemini API error ({last_err})"

# --- SYNC LIVE WALLET POSITIONS FROM POLYMARKET DATA API ---
def sync_wallet_positions():
    if not POLY_FUNDER:
        return
    try:
        resp = requests.get(
            f"https://data-api.polymarket.com/positions?user={POLY_FUNDER}&sizeThreshold=0.1",
            timeout=10
        )
        if resp.status_code == 200:
            existing_ids = {p["token_id"] for p in STATE["active_positions"]}
            for item in resp.json():
                asset_id = str(item.get("asset", ""))
                size = float(item.get("size", 0))
                if not asset_id or size <= 0 or asset_id in existing_ids:
                    continue
                avg_price = float(item.get("avgPrice", 0.15))
                cur_price = float(item.get("curPrice", avg_price))
                title = item.get("title", "Polymarket Position")[:46]
                stake = round(size * avg_price, 2)
                pnl = round((cur_price - avg_price) * size, 2)
                STATE["active_positions"].append({
                    "token_id": asset_id,
                    "market": title,
                    "entry_price": round(avg_price, 2),
                    "current_price": round(cur_price, 2),
                    "shares": round(size, 2),
                    "stake": stake,
                    "target": STATE["auto_tp_price"],
                    "unrealized_pnl": pnl
                })
                existing_ids.add(asset_id)
    except Exception:
        pass

# --- SUB-AGENT 1: SCAN (Strict Weather Crawler) ---
def agent_scan_weather_markets():
    add_log("SCAN", "Crawling Polymarket Gamma API for strict weather & temperature brackets...")
    markets = []
    seen_ids = set()
    urls = [
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=weather&limit=50",
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=temperature&limit=50",
        "https://gamma-api.polymarket.com/events?active=true&closed=false&tag_slug=weather&limit=30"
    ]
    for url in urls:
        try:
            resp = requests.get(url, timeout=10)
            if resp.status_code != 200:
                continue
            data = resp.json()
            items = []
            for entry in data:
                if "markets" in entry and isinstance(entry["markets"], list):
                    items.extend(entry["markets"])
                else:
                    items.append(entry)
            for m in items:
                mid = m.get("id") or m.get("conditionId")
                q = m.get("question", "")
                if mid in seen_ids:
                    continue
                if any(kw in q.lower() for kw in WEATHER_KEYWORDS):
                    seen_ids.add(mid)
                    markets.append(m)
        except Exception:
            continue
    return markets

# --- SUB-AGENT 2 & 3: MODELS (ECMWF/GFS/ICON) + METAR (Airport Live) ---
def agent_update_models_and_metar():
    add_log("METAR", "Fetching live AviationWeather METAR & Open-Meteo (ECMWF/GFS/ICON) feeds...")
    icaos = ",".join(s["icao"] for s in AIRPORT_STATIONS)
    try:
        m_resp = requests.get(
            f"https://aviationweather.gov/api/data/metar?ids={icaos}&format=json",
            timeout=8
        )
        if m_resp.status_code == 200:
            for obs in m_resp.json():
                icao = obs.get("icaoId", "")
                temp = obs.get("temp")
                if icao and temp is not None:
                    STATE["metar_snapshot"][icao] = f"{temp}°C"
    except Exception:
        pass

    add_log("MODELS", "Running multi-model ensemble consensus (ECMWF + GFS + ICON)...")
    for st in AIRPORT_STATIONS:
        try:
            url = (
                f"https://api.open-meteo.com/v1/forecast?latitude={st['lat']}&longitude={st['lon']}"
                f"&daily=temperature_2m_max&models=ecmwf_ifs025,gfs_seamless,icon_seamless"
                f"&timezone=auto&forecast_days=2"
            )
            r = requests.get(url, timeout=8).json().get("daily", {})
            t_ecmwf = r.get("temperature_2m_max_ecmwf_ifs025", [None, None])[1]
            t_gfs = r.get("temperature_2m_max_gfs_seamless", [None, None])[1]
            t_icon = r.get("temperature_2m_max_icon_seamless", [None, None])[1]
            vals = [v for v in (t_ecmwf, t_gfs, t_icon) if v is not None]
            if vals:
                spread = round(max(vals) - min(vals), 1)
                agreement = max(0.55, round(1.0 - (spread * 0.08), 2))
                STATE["model_consensus"][st["city"].lower()] = {
                    "mean_max_c": round(sum(vals) / len(vals), 1),
                    "spread": spread,
                    "confidence": agreement
                }
        except Exception:
            continue

def evaluate_weather_edge(question, yes_price):
    q_low = question.lower()
    base_conf = 0.74
    matched_city = "global"
    for city_key, info in STATE["model_consensus"].items():
        if city_key in q_low:
            base_conf = info["confidence"]
            matched_city = city_key.title()
            break
    ev = round((base_conf / max(yes_price, 0.01)) - 1.0, 2)
    return matched_city, base_conf, ev

# --- SUB-AGENT 4 & 5: RISK (Vault-Lock Gatekeeper) + SIZE (Kelly Compounder) ---
def agent_risk_and_size(yes_price, ai_conf, ev):
    add_log("RISK", f"Auditing EV (+{ev}x) & Vault-Lock floor (${STATE['target_floor']:.2f})...")
    if ai_conf < STATE["min_confidence"]:
        return False, 0.0, f"Rejected: AI confidence {int(ai_conf*100)}% < {int(STATE['min_confidence']*100)}%"
    if ev < STATE["min_ev"]:
        return False, 0.0, f"Rejected: EV +{ev}x < +{STATE['min_ev']}x minimum"

    bal = STATE["treasury_pusd"]
    tgt = STATE["target_floor"]
    if bal >= tgt:
        STATE["vault_locked"] = True

    add_log("SIZE", f"Calculating Quarter-Kelly stake in {STATE['ceo_mode']} mode...")
    if STATE["vault_locked"]:
        surplus = round(max(0.0, bal - tgt), 2)
        if surplus < 2.0:
            return False, 0.0, "Vault-Lock active: waiting for surplus > $2.00"
        stake = min(15.0, round(surplus * 0.35, 2))
    else:
        pct = 0.25 if STATE["ceo_mode"] == "AGGRESSIVE_SPRINT" else 0.15
        stake = min(8.0, max(2.0, round(bal * pct, 2)))

    if bal < stake:
        return False, 0.0, "Insufficient free treasury balance"
    return True, stake, "Approved"

# --- 1ST-OF-MONTH CEO ACCOUNTABILITY & SELF-EVOLUTION ENGINE ---
def generate_ceo_accountability_report(send_mail=True):
    add_log("CHIEF", "Compiling Monthly CEO Accountability & Self-Evolution Audit...")
    closed = STATE["closed_trades"]
    wins = [t for t in closed if t["pnl"] > 0]
    losses = [t for t in closed if t["pnl"] <= 0]
    total_pnl = round(sum(t["pnl"] for t in closed), 2)
    win_rate = round((len(wins) / len(closed) * 100), 1) if closed else 0.0

    loss_reasons = []
    evolution_actions = []
    if losses:
        for l in losses:
            loss_reasons.append(f"{l['market']}: {l.get('loss_reason', 'Sudden METAR wind/temp shift before settlement')}")
        if len(losses) >= 2 and STATE["min_confidence"] < 0.82:
            old_conf = STATE["min_confidence"]
            STATE["min_confidence"] = round(STATE["min_confidence"] + 0.03, 2)
            evolution_actions.append(
                f"Raised min AI confidence from {int(old_conf*100)}% to {int(STATE['min_confidence']*100)}%."
            )
        if STATE["max_entry_price"] > 0.18:
            old_cap = STATE["max_entry_price"]
            STATE["max_entry_price"] = round(STATE["max_entry_price"] - 0.01, 2)
            evolution_actions.append(
                f"Tightened max entry cap from ${old_cap:.2f} to ${STATE['max_entry_price']:.2f}."
            )
    else:
        loss_reasons.append("Zero losing trades recorded in this cycle.")
        evolution_actions.append("Maintained optimal multi-model sniper thresholds across Tier-1 airports.")

    inr_pnl = round(total_pnl * 93.0, 2)
    est_tax_inr = round(max(0.0, inr_pnl) * 0.312, 2)

    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "target_floor": STATE["target_floor"],
        "vault_locked_pusd": STATE["vault_locked_pusd"],
        "total_trades": len(closed),
        "win_rate": win_rate,
        "net_pnl_pusd": total_pnl,
        "net_pnl_inr": inr_pnl,
        "est_tax_inr": est_tax_inr,
        "loss_reasons": loss_reasons,
        "evolution_actions": evolution_actions
    }
    STATE["latest_ceo_report"] = report
    STATE["monthly_report_ready"] = True
    add_log("CHIEF", f"Boss, Monthly CEO Report ready! Net PnL: ${total_pnl} | Win Rate: {win_rate}%")

    if send_mail and BOSS_EMAIL and GMAIL_APP_PASSWORD:
        try:
            msg = MIMEMultipart()
            msg["From"] = BOSS_EMAIL
            msg["To"] = BOSS_EMAIL
            msg["Subject"] = f"Stark AI — Monthly CEO Accountability Report ({report['generated_at'][:7]})"
            body = f"""Boss,

Last month ki CEO Accountability & Self-Evolution report taiyar hai:

1. TARGET & PNL SCORECARD
- Target Floor: ${report['target_floor']:.2f} | Locked Vault: ${report['vault_locked_pusd']:.2f} pUSD
- Closed Trades: {report['total_trades']} | Win Rate: {report['win_rate']}%
- Net PnL: ${report['net_pnl_pusd']:.2f} pUSD (~INR {report['net_pnl_inr']:.2f})
- Estimated Indian VDA Tax (Sec 115BBH @ 31.2%): INR {report['est_tax_inr']:.2f}

2. LOSS ROOT-CAUSE AUDIT
- """ + "\n- ".join(loss_reasons) + """

3. SELF-DEVELOPMENT & RULE UPGRADES
- """ + "\n- ".join(evolution_actions) + """

— CHIEF CEO Agent, Stark AI Desk
"""
            msg.attach(MIMEText(body, "plain"))
            with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
                server.login(BOSS_EMAIL, GMAIL_APP_PASSWORD)
                server.send_message(msg)
            add_log("CHIEF", f"CEO Report emailed to {BOSS_EMAIL}")
        except Exception as e:
            add_log("RISK", f"Email delivery failed: {str(e)}")

    return report

# --- 24/7 AUTONOMOUS 6-AGENT ORCHESTRATOR LOOP ---
def stark_ai_worker():
    add_log("CHIEF", "Stark AI v8.2 (Gemini 3 CEO + 6-Agent Neural Core) booted on Railway.")
    sync_wallet_positions()
    bought_tokens = {p["token_id"] for p in STATE["active_positions"]}
    last_weather_sync = 0

    while True:
        now = datetime.now(timezone.utc)
        month_key = now.strftime("%Y-%m")

        if now.day == 1 and STATE["last_report_month"] != month_key:
            STATE["last_report_month"] = month_key
            generate_ceo_accountability_report(send_mail=True)

        if STATE["status"] == "ACTIVE" and secure_client and LIVE_TRADING:
            try:
                if time.time() - last_weather_sync > 600:
                    agent_update_models_and_metar()
                    last_weather_sync = time.time()

                # SUB-AGENT 6: FILLS — Monitor Active Positions for Auto-TP ($0.70)
                for pos in list(STATE["active_positions"]):
                    book = public_client.get_order_book(pos["token_id"])
                    best_bid = max((float(b.price) for b in book.bids), default=pos["current_price"]) if getattr(book, "bids", None) else pos["current_price"]
                    pos["current_price"] = best_bid
                    pos["unrealized_pnl"] = round((best_bid - pos["entry_price"]) * pos["shares"], 2)

                    if best_bid >= STATE["auto_tp_price"]:
                        add_log("FILLS", f"Auto-TP target ${STATE['auto_tp_price']:.2f} reached on {pos['market']}! Selling...")
                        send_polymarket_limit_order(pos["token_id"], "SELL", best_bid, pos["shares"])
                        realized = round((best_bid - pos["entry_price"]) * pos["shares"], 2)
                        STATE["treasury_pusd"] = round(STATE["treasury_pusd"] + pos["stake"] + realized, 2)
                        STATE["closed_trades"].insert(0, {
                            "timestamp": now.strftime("%Y-%m-%d %H:%M"),
                            "market": pos["market"],
                            "entry": pos["entry_price"],
                            "exit": best_bid,
                            "stake": pos["stake"],
                            "pnl": realized,
                            "loss_reason": ""
                        })
                        STATE["active_positions"].remove(pos)
                        add_log("FILLS", f"Profit booked: +${realized:.2f} pUSD | Treasury: ${STATE['treasury_pusd']:.2f}")

                        if STATE["treasury_pusd"] >= STATE["target_floor"]:
                            STATE["vault_locked"] = True
                            STATE["vault_locked_pusd"] = STATE["target_floor"]
                            add_log("RISK", f"TARGET HIT! Vault-Lock engaged at ${STATE['target_floor']:.2f}.")

                # SUB-AGENTS 1 -> 2/3 -> 4 -> 5 -> 6 PIPELINE
                weather_markets = agent_scan_weather_markets()
                if len(STATE["active_positions"]) < 4 and STATE["treasury_pusd"] >= 2.5:
                    for m in weather_markets:
                        question = m.get("question", "")
                        raw_tokens = m.get("clobTokenIds", "[]")
                        raw_prices = m.get("outcomePrices", "[]")
                        tokens = json.loads(raw_tokens) if isinstance(raw_tokens, str) else raw_tokens
                        prices = json.loads(raw_prices) if isinstance(raw_prices, str) else raw_prices
                        if not tokens or not prices:
                            continue
                        token_yes = tokens[0]
                        if token_yes in bought_tokens:
                            continue
                        yes_price = round(float(prices[0]), 2)
                        if 0.08 <= yes_price <= STATE["max_entry_price"]:
                            city_tag, ai_conf, ev = evaluate_weather_edge(question, yes_price)
                            approved, stake, reason = agent_risk_and_size(yes_price, ai_conf, ev)
                            if not approved:
                                add_log("RISK", f"{reason} ({question[:32]})")
                                continue

                            shares = max(5.0, round(stake / yes_price, 2))
                            add_log("FILLS", f"Placing WEATHER BUY {shares} shares @ ${yes_price:.2f} ({city_tag} | EV +{ev}x)...")
                            res = send_polymarket_limit_order(token_yes, "BUY", yes_price, shares)
                            bought_tokens.add(token_yes)
                            STATE["treasury_pusd"] = round(STATE["treasury_pusd"] - stake, 2)
                            STATE["active_positions"].append({
                                "token_id": token_yes,
                                "market": question[:48],
                                "entry_price": yes_price,
                                "current_price": yes_price,
                                "shares": shares,
                                "stake": stake,
                                "target": STATE["auto_tp_price"],
                                "unrealized_pnl": 0.0
                            })
                            add_log("FILLS", f"ORDER LIVE: {shares} shares @ ${yes_price:.2f} | {str(res)[:45]}")
                            break

                add_log("CHIEF", f"Cycle complete: {len(weather_markets)} weather markets audited | Active: {len(STATE['active_positions'])}")
            except Exception as e:
                add_log("RISK", f"Cycle check: {str(e)[:140]}")

        time.sleep(30)

# --- ANIMATED GEOMETRIC NEURAL DESK + OPEN/CLOSED TABLES + CEO CHAT UI ---
DASHBOARD_HTML = """
<!DOCTYPE html>
<html>
<head>
  <title>STARK AI v8.2 — Geometric 6-Agent Weather Desk</title>
  <style>
    body { background:#030712; color:#e2e8f0; font-family:'Courier New', monospace; margin:0; padding:16px; }
    .topbar { display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #1e293b; padding-bottom:12px; flex-wrap:wrap; gap:10px; }
    .badge { background:#064e3b; color:#34d399; padding:4px 10px; border-radius:4px; font-weight:bold; box-shadow:0 0 10px rgba(52,211,153,0.3); }
    .kpis { display:grid; grid-template-columns: repeat(4, 1fr); gap:12px; margin-top:14px; }
    .kpi { background:linear-gradient(145deg,#091020,#0f172a); border:1px solid #1e293b; border-left:3px solid #38bdf8; border-radius:6px; padding:10px 14px; }
    .kpi small { color:#94a3b8; font-size:11px; display:block; }
    .kpi strong { font-size:18px; color:#f8fafc; }
    .main-grid { display:grid; grid-template-columns: 1fr 1.45fr 1fr; gap:14px; margin-top:14px; }
    .card { background:#091020; border:1px solid #1e293b; border-radius:8px; padding:14px; box-shadow:inset 0 0 24px rgba(15,23,42,0.8); }
    h3 { margin-top:0; color:#38bdf8; font-size:12.5px; letter-spacing:1.2px; border-bottom:1px solid #1e293b; padding-bottom:7px; text-transform:uppercase; }
    table { width:100%; border-collapse:collapse; font-size:11.5px; }
    th, td { text-align:left; padding:7px 6px; border-bottom:1px solid #1e293b; }
    th { color:#94a3b8; font-size:10.5px; text-transform:uppercase; }
    .pos { color:#34d399; font-weight:bold; } .neg { color:#f87171; font-weight:bold; }
    .pill-open { background:#064e3b; color:#34d399; padding:2px 6px; border-radius:3px; font-size:10px; }
    .pill-closed { background:#1e293b; color:#94a3b8; padding:2px 6px; border-radius:3px; font-size:10px; }
    button { background:#0284c7; color:white; border:none; padding:7px 11px; border-radius:4px; cursor:pointer; font-family:inherit; font-weight:bold; font-size:12px; }
    button:hover { background:#0369a1; }
    .logbox { height:185px; overflow-y:auto; font-size:11px; line-height:1.5; color:#94a3b8; background:#040812; padding:8px; border-radius:4px; border:1px solid #1e293b; }
    .chatbox { height:310px; overflow-y:auto; display:flex; flex-direction:column; gap:8px; margin-bottom:10px; padding-right:4px; }
    .msg-owner { background:#1e293b; color:#f8fafc; padding:8px 10px; border-radius:6px; align-self:flex-end; max-width:85%; font-size:12px; }
    .msg-ceo { background:#0c4a6e; color:#e0f2fe; padding:8px 10px; border-radius:6px; align-self:flex-start; max-width:90%; font-size:12px; border-left:3px solid #38bdf8; white-space:pre-wrap; }
    .chat-input { display:flex; gap:6px; }
    .chat-input input { flex:1; background:#040812; border:1px solid #334155; color:#f8fafc; padding:8px; border-radius:4px; font-family:inherit; font-size:12px; }

    .beam { stroke-dasharray: 6 6; animation: flowData 1.2s linear infinite; }
    @keyframes flowData { to { stroke-dashoffset: -24; } }
    .orbit-spin { transform-origin: 160px 155px; animation: spinSlow 24s linear infinite; }
    @keyframes spinSlow { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
    .core-breathe { transform-origin: 160px 155px; animation: breathe 2.4s ease-in-out infinite; }
    @keyframes breathe { 0%, 100% { transform: scale(1); } 50% { transform: scale(1.06); } }
  </style>
</head>
<body>
  <div class="topbar">
    <div><strong>⚡ STARK AI // GEOMETRIC 6-AGENT NEURAL DESK v8.2</strong> &nbsp;<span class="badge" id="status">LIVE</span></div>
    <div>
      <button onclick="window.location='/download_tax'">📊 Auto-Tax Excel (.xlsx)</button>
      <button onclick="triggerReport()">📋 CEO Monthly Report</button>
    </div>
  </div>

  <div class="kpis">
    <div class="kpi"><small>FREE TREASURY</small><strong id="treasury">$41.47</strong></div>
    <div class="kpi"><small>OWNER TARGET FLOOR</small><strong id="targetFloor">$200.00</strong></div>
    <div class="kpi"><small>VAULT LOCKED</small><strong id="vault">$0.00</strong></div>
    <div class="kpi"><small>CEO DIRECTIVE MODE</small><strong id="ceoMode" style="color:#34d399; font-size:14px;">SPRINT_COMPOUND</strong></div>
  </div>

  <div class="main-grid">
    <!-- LEFT: ANIMATED GEOMETRIC 6-AGENT NEURAL TOPOLOGY -->
    <div class="card">
      <h3>⬡ GEOMETRIC 6-AGENT NEURAL CORE</h3>
      <svg viewBox="0 0 320 310" width="100%" height="295">
        <defs>
          <filter id="glow">
            <feGaussianBlur stdDeviation="2.5" result="coloredBlur"/>
            <feMerge><feMergeNode in="coloredBlur"/><feMergeNode in="SourceGraphic"/></feMerge>
          </filter>
        </defs>

        <polygon points="160,25 272,90 272,220 160,285 48,220 48,90" fill="none" stroke="#1e293b" stroke-width="1.5"/>
        <polygon points="160,48 252,101 252,209 160,262 68,209 68,101" fill="none" stroke="#0f172a" stroke-width="1"/>
        <circle cx="160" cy="155" r="88" fill="none" stroke="#1e293b" stroke-width="1" stroke-dasharray="3 5" class="orbit-spin"/>

        <line x1="160" y1="45" x2="160" y2="155" stroke="#38bdf8" stroke-width="1.8" class="beam"/>
        <line x1="255" y1="100" x2="160" y2="155" stroke="#a855f7" stroke-width="1.8" class="beam"/>
        <line x1="255" y1="210" x2="160" y2="155" stroke="#ef4444" stroke-width="1.8" class="beam"/>
        <line x1="160" y1="265" x2="160" y2="155" stroke="#22c55e" stroke-width="1.8" class="beam"/>
        <line x1="65" y1="210" x2="160" y2="155" stroke="#10b981" stroke-width="1.8" class="beam"/>
        <line x1="65" y1="100" x2="160" y2="155" stroke="#f59e0b" stroke-width="1.8" class="beam"/>

        <g id="node-SCAN" filter="url(#glow)">
          <polygon points="160,19 183,32 183,58 160,71 137,58 137,32" fill="#071324" stroke="#38bdf8" stroke-width="2"/>
          <text x="160" y="48" fill="#38bdf8" font-size="9.5" text-anchor="middle" font-weight="bold">SCAN</text>
        </g>
        <g id="node-MODELS" filter="url(#glow)">
          <polygon points="255,74 278,87 278,113 255,126 232,113 232,87" fill="#071324" stroke="#a855f7" stroke-width="2"/>
          <text x="255" y="103" fill="#a855f7" font-size="9" text-anchor="middle" font-weight="bold">MODELS</text>
        </g>
        <g id="node-RISK" filter="url(#glow)">
          <polygon points="255,184 278,197 278,223 255,236 232,223 232,197" fill="#071324" stroke="#ef4444" stroke-width="2"/>
          <text x="255" y="213" fill="#ef4444" font-size="9.5" text-anchor="middle" font-weight="bold">RISK</text>
        </g>
        <g id="node-FILLS" filter="url(#glow)">
          <polygon points="160,239 183,252 183,278 160,291 137,278 137,252" fill="#071324" stroke="#22c55e" stroke-width="2"/>
          <text x="160" y="268" fill="#22c55e" font-size="9.5" text-anchor="middle" font-weight="bold">FILLS</text>
        </g>
        <g id="node-SIZE" filter="url(#glow)">
          <polygon points="65,184 88,197 88,223 65,236 42,223 42,197" fill="#071324" stroke="#10b981" stroke-width="2"/>
          <text x="65" y="213" fill="#10b981" font-size="9.5" text-anchor="middle" font-weight="bold">SIZE</text>
        </g>
        <g id="node-METAR" filter="url(#glow)">
          <polygon points="65,74 88,87 88,113 65,126 42,113 42,87" fill="#071324" stroke="#f59e0b" stroke-width="2"/>
          <text x="65" y="103" fill="#f59e0b" font-size="9" text-anchor="middle" font-weight="bold">METAR</text>
        </g>

        <g id="node-CHIEF" class="core-breathe" filter="url(#glow)">
          <polygon points="160,115 195,135 195,175 160,195 125,175 125,135" fill="#111827" stroke="#f8fafc" stroke-width="2.5"/>
          <text x="160" y="152" fill="#f8fafc" font-size="11" text-anchor="middle" font-weight="bold">CHIEF</text>
          <text x="160" y="165" fill="#34d399" font-size="8.5" text-anchor="middle">CEO CORE</text>
        </g>
      </svg>
      <div style="font-size:11.5px; color:#94a3b8; text-align:center; background:#040812; padding:6px; border-radius:4px; border:1px solid #1e293b;">
        LIVE ACTIVE MODULE: <strong id="activeAgentLabel" style="color:#34d399;">CHIEF</strong>
      </div>
    </div>

    <!-- CENTER: ACTIVE POSITIONS TABLE + CLOSED TRADES TABLE + TERMINAL -->
    <div class="card">
      <h3>🟢 ACTIVE OPEN POSITIONS (<span id="openCount">0</span>)</h3>
      <table>
        <thead><tr><th>Status</th><th>Market</th><th>Entry</th><th>Now</th><th>TP</th><th>Live PnL</th></tr></thead>
        <tbody id="activeTable"><tr><td colspan="6">Scanning strict weather brackets...</td></tr></tbody>
      </table>

      <h3 style="margin-top:16px;">✅ CLOSED TRADES LEDGER (<span id="closedCount">0</span>)</h3>
      <table>
        <thead><tr><th>Status</th><th>Market</th><th>Entry → Exit</th><th>Stake</th><th>Realized PnL</th></tr></thead>
        <tbody id="closedTable"><tr><td colspan="5">No closed trades yet.</td></tr></tbody>
      </table>

      <h3 style="margin-top:16px;">🖥️ LIVE NEURAL TERMINAL STREAM</h3>
      <div class="logbox" id="logs"></div>
    </div>

    <!-- RIGHT: OWNER <-> CEO COMMAND DESK -->
    <div class="card">
      <h3>👔 OWNER ↔ CHIEF CEO DESK</h3>
      <div class="chatbox" id="chatbox"></div>
      <div class="chat-input">
        <input type="text" id="ceoInput" placeholder="CHIEF CEO se kuch bhi poochein ya order dein..." onkeydown="if(event.key==='Enter') sendCeoCmd()" />
        <button id="sendBtn" onclick="sendCeoCmd()">Send</button>
      </div>
    </div>
  </div>

<script>
let lastChatLen = 0;

async function refresh() {
  const res = await fetch('/api/state');
  const d = await res.json();
  document.getElementById('status').innerText = d.status;
  document.getElementById('treasury').innerText = '$' + d.treasury_pusd.toFixed(2);
  document.getElementById('targetFloor').innerText = '$' + d.target_floor.toFixed(2);
  document.getElementById('vault').innerText = '$' + d.vault_locked_pusd.toFixed(2);
  document.getElementById('ceoMode').innerText = d.vault_locked ? '🔒 VAULT LOCKED' : d.ceo_mode;
  document.getElementById('activeAgentLabel').innerText = d.active_agent;
  document.getElementById('openCount').innerText = d.active_positions.length;
  document.getElementById('closedCount').innerText = d.closed_trades.length;

  ['SCAN','MODELS','METAR','RISK','SIZE','FILLS','CHIEF'].forEach(ag => {
    const el = document.getElementById('node-' + ag);
    if (el) {
      const poly = el.querySelector('polygon');
      if (poly) {
        if (ag === d.active_agent) {
          poly.setAttribute('stroke', '#34d399');
          poly.setAttribute('stroke-width', '3.5');
        } else if (ag === 'CHIEF') {
          poly.setAttribute('stroke', '#f8fafc');
          poly.setAttribute('stroke-width', '2.5');
        }
      }
    }
  });

  const ab = document.getElementById('activeTable');
  ab.innerHTML = d.active_positions.length ? d.active_positions.map(p => `
    <tr>
      <td><span class="pill-open">OPEN</span></td>
      <td>${p.market}</td>
      <td>$${p.entry_price.toFixed(2)}</td>
      <td>$${p.current_price.toFixed(2)}</td>
      <td>$${p.target.toFixed(2)}</td>
      <td class="${p.unrealized_pnl >= 0 ? 'pos' : 'neg'}">$${p.unrealized_pnl.toFixed(2)}</td>
    </tr>`).join('') : '<tr><td colspan="6">Scanning strict weather brackets...</td></tr>';

  const cb = document.getElementById('closedTable');
  cb.innerHTML = d.closed_trades.length ? d.closed_trades.map(t => `
    <tr>
      <td><span class="pill-closed">CLOSED</span></td>
      <td>${t.market}</td>
      <td>$${t.entry.toFixed(2)} → $${t.exit.toFixed(2)}</td>
      <td>$${t.stake.toFixed(2)}</td>
      <td class="${t.pnl >= 0 ? 'pos' : 'neg'}">$${t.pnl.toFixed(2)}</td>
    </tr>`).join('') : '<tr><td colspan="5">No closed trades yet.</td></tr>';

  document.getElementById('logs').innerHTML = d.logs.map(l => `<div>${l}</div>`).join('');

  if (d.ceo_chat.length !== lastChatLen) {
    lastChatLen = d.ceo_chat.length;
    const chatEl = document.getElementById('chatbox');
    chatEl.innerHTML = d.ceo_chat.map(m => `<div class="${m.role === 'owner' ? 'msg-owner' : 'msg-ceo'}">${m.text}</div>`).join('');
    chatEl.scrollTop = chatEl.scrollHeight;
  }
}

async function sendCeoCmd() {
  const inp = document.getElementById('ceoInput');
  const btn = document.getElementById('sendBtn');
  const text = inp.value.trim();
  if (!text) return;
  inp.value = '';
  btn.disabled = true;
  btn.innerText = '...';
  try {
    await fetch('/api/ceo_chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text})
    });
    await refresh();
  } finally {
    btn.disabled = false;
    btn.innerText = 'Send';
  }
}

async function triggerReport() {
  const res = await fetch('/api/generate_ceo_report', {method:'POST'});
  const r = await res.json();
  alert("CEO Monthly Audit Generated & Emailed!\\n\\nNet PnL: $" + r.net_pnl_pusd + "\\nWin Rate: " + r.win_rate + "%");
}

setInterval(refresh, 3500);
refresh();
</script>
</body>
</html>
"""

@app.route("/")
def index():
    return render_template_string(DASHBOARD_HTML)

@app.route("/api/state")
def get_state():
    return jsonify(STATE)

@app.route("/api/ceo_chat", methods=["POST"])
def api_ceo_chat():
    data = request.get_json() or {}
    user_msg = data.get("message", "").strip()
    if not user_msg:
        return jsonify({"ok": False})

    STATE["ceo_chat"].append({"role": "owner", "text": user_msg})
    add_log("CHIEF", f"Boss message received: '{user_msg[:45]}'")
    reply = ask_chief_ceo_brain(user_msg)
    STATE["ceo_chat"].append({"role": "ceo", "text": reply})
    return jsonify({"ok": True, "reply": reply})

@app.route("/api/generate_ceo_report", methods=["POST"])
def api_ceo_report():
    rep = generate_ceo_accountability_report(send_mail=True)
    return jsonify(rep)

@app.route("/download_tax")
def download_tax():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Trade_Ledger"
    ws.append(["Timestamp", "Market", "Entry", "Exit", "Stake (pUSD)", "PnL (pUSD)", "PnL (INR @93)", "Sec 115BBH Tax (31.2% INR)"])
    for t in STATE["closed_trades"]:
        inr = round(t["pnl"] * 93.0, 2)
        tax = round(max(0.0, inr) * 0.312, 2)
        ws.append([t["timestamp"], t["market"], t["entry"], t["exit"], t["stake"], t["pnl"], inr, tax])
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name="Stark_AI_Indian_Tax_Report.xlsx")

threading.Thread(target=stark_ai_worker, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
