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
            f"System status: {STATE['status']} | Treasury: ${STATE['treasury_pusd']:.2f} \vert{} Target:${STATE['target_floor']:.2f}."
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
                if "markets" in entry and isinstance
