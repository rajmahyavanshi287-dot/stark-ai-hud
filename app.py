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

# --- ENVIRONMENT VARIABLES ---
POLY_PRIVATE_KEY = os.getenv("POLY_PRIVATE_KEY", "").strip()
POLY_FUNDER = os.getenv("POLY_FUNDER_ADDRESS", "0x21a658a1fd39a2c19353d642Db9bc39815505494").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
BOSS_EMAIL = os.getenv("BOSS_EMAIL", "").strip()
GMAIL_APP_PASSWORD = os.getenv("GMAIL_APP_PASSWORD", "").strip()
LIVE_TRADING = os.getenv("LIVE_TRADING", "true").lower() == "true"

POLYGON_RPCS = [
    "https://polygon-bor-rpc.publicnode.com",
    "https://1rpc.io/matic",
    "https://polygon.llamarpc.com"
]

COLLATERAL_CONTRACTS = [
    "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174",  # USDC.e (Polymarket Collateral)
    "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359",  # Native USDC
]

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

STATE = {
    "status": "ACTIVE",
    "active_agent": "CHIEF",
    "ceo_mode": "SPRINT_COMPOUND",
    "treasury_pusd": 0.00,
    "portfolio_value_usd": 0.00,
    "balance_synced": False,
    "vault_locked_pusd": 0.00,
    "target_floor": 200.00,
    "vault_locked": False,
    "min_confidence": 0.68,
    "min_ev": 0.35,
    "max_entry_price": 0.42,
    "auto_tp_price": 0.72,
    "linked_wallets": [],
    "owner_ideas": [],
    "lessons_learned": [],
    "metar_snapshot": {},
    "model_consensus": {},
    "active_positions": [],
    "closed_trades": [],
    "logs": [],
    "ceo_chat": [
        {
            "role": "ceo",
            "text": "Good day, Boss. Stark AI v9.4 live hai—ab Proxy + Signer dono wallets, CLOB collateral, open orders, aur Gemini CEO brain ek saath sync hain."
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
    STATE["logs"] = STATE["logs"][:120]
    print(entry, flush=True)

public_client = PublicClient()
secure_client = None

def get_all_candidate_wallets():
    wallets = set()
    if POLY_FUNDER and POLY_FUNDER.startswith("0x"):
        wallets.add(POLY_FUNDER)
    if secure_client:
        for attr in ("wallet", "address", "funder", "proxy_wallet", "signer_address"):
            val = getattr(secure_client, attr, None)
            if isinstance(val, str) and val.startswith("0x") and len(val) == 42:
                wallets.add(val)
    # Also resolve Polymarket proxy profile address via Gamma public profile API
    for w in list(wallets):
        try:
            r = requests.get(f"https://gamma-api.polymarket.com/public-profile?address={w}", timeout=6)
            if r.status_code == 200:
                pdata = r.json()
                proxy = pdata.get("proxyWallet") or pdata.get("address")
                if isinstance(proxy, str) and proxy.startswith("0x") and len(proxy) == 42:
                    wallets.add(proxy)
        except Exception:
            pass
    STATE["linked_wallets"] = list(wallets)
    return list(wallets)

if POLY_PRIVATE_KEY and POLY_FUNDER:
    try:
        secure_client = SecureClient.create(
            private_key=POLY_PRIVATE_KEY,
            wallet=POLY_FUNDER
        )
        found = get_all_candidate_wallets()
        add_log("CHIEF", f"Wallets linked ({len(found)}): {', '.join(w[:10]+'...' for w in found)}")
    except Exception as e:
        add_log("RISK", f"SecureClient Init failed: {str(e)}")

def sync_live_wallet_balance():
    wallets = get_all_candidate_wallets()
    if not wallets:
        return

    total_onchain_usd = 0.0
    fetched_any = False

    # 1. Check Polygon ERC-20 (USDC.e + Native USDC) across all linked wallets
    for w in wallets:
        clean_addr = w[2:].lower().zfill(64)
        call_data = "0x70a08231" + clean_addr
        for token_addr in COLLATERAL_CONTRACTS:
            for rpc in POLYGON_RPCS:
                try:
                    r = requests.post(
                        rpc,
                        json={
                            "jsonrpc": "2.0",
                            "method": "eth_call",
                            "params": [{"to": token_addr, "data": call_data}, "latest"],
                            "id": 1
                        },
                        timeout=6
                    )
                    if r.status_code == 200 and "result" in r.json():
                        hex_val = r.json()["result"]
                        if hex_val and hex_val != "0x":
                            total_onchain_usd += int(hex_val, 16) / 1_000_000.0
                            fetched_any = True
                            break
                except Exception:
                    continue

    # 2. Also check Polymarket CLOB internal collateral balance if available
    clob_usd = 0.0
    if secure_client:
        for fn_name in ("get_balance", "get_collateral_balance", "get_balance_allowance"):
            if hasattr(secure_client, fn_name):
                try:
                    res = getattr(secure_client, fn_name)()
                    if isinstance(res, dict) and "balance" in res:
                        raw_b = float(res["balance"])
                        clob_usd = raw_b / 1_000_000.0 if raw_b > 10000 else raw_b
                        fetched_any = True
                        break
                    elif isinstance(res, (int, float, Decimal)):
                        val = float(res)
                        clob_usd = val / 1_000_000.0 if val > 10000 else val
                        fetched_any = True
                        break
                except Exception:
                    continue

    best_free = max(total_onchain_usd, clob_usd)
    if fetched_any:
        STATE["treasury_pusd"] = round(best_free, 2)
        STATE["balance_synced"] = True

def sync_wallet_positions_and_history():
    wallets = get_all_candidate_wallets()
    if not wallets:
        return

    combined_active = []
    seen_tokens = set()
    pos_value_sum = 0.0

    # 1. Filled Active Positions across all linked wallets (Signer + Proxy)
    for w in wallets:
        try:
            resp = requests.get(
                f"https://data-api.polymarket.com/positions?user={w}&sizeThreshold=0.01",
                timeout=10
            )
            if resp.status_code == 200:
                for item in resp.json():
                    asset_id = str(item.get("asset", ""))
                    size = float(item.get("size", 0))
                    if not asset_id or size <= 0 or asset_id in seen_tokens:
                        continue
                    avg_price = float(item.get("avgPrice", 0.15))
                    cur_price = float(item.get("curPrice", avg_price))
                    title = item.get("title", "Active Position")[:46]
                    stake = round(size * avg_price, 2)
                    cur_val = round(size * cur_price, 2)
                    pnl = round((cur_price - avg_price) * size, 2)
                    pos_value_sum += cur_val
                    combined_active.append({
                        "token_id": asset_id,
                        "status_tag": "FILLED",
                        "market": title,
                        "entry_price": round(avg_price, 2),
                        "current_price": round(cur_price, 2),
                        "shares": round(size, 2),
                        "stake": stake,
                        "target": STATE["auto_tp_price"],
                        "unrealized_pnl": pnl
                    })
                    seen_tokens.add(asset_id)
        except Exception:
            pass

    # 2. Unfilled Open Limit Orders from Polymarket CLOB
    if secure_client and hasattr(secure_client, "get_orders"):
        try:
            raw_orders = secure_client.get_orders()
            if isinstance(raw_orders, dict):
                open_orders = raw_orders.get("data", []) or raw_orders.get("orders", [])
            elif isinstance(raw_orders, list):
                open_orders = raw_orders
            else:
                open_orders = []

            for o in open_orders:
                oid = str(getattr(o, "asset_id", "") or (o.get("asset_id") if isinstance(o, dict) else ""))
                if not oid or oid in seen_tokens:
                    continue
                price = float(getattr(o, "price", 0) or (o.get("price", 0) if isinstance(o, dict) else 0))
                size = float(getattr(o, "original_size", 0) or (o.get("original_size", 0) if isinstance(o, dict) else 0))
                if size > 0:
                    locked_val = round(price * size, 2)
                    pos_value_sum += locked_val
                    combined_active.append({
                        "token_id": oid,
                        "status_tag": "OPEN ORDER",
                        "market": f"Limit Order ({oid[:10]}...)",
                        "entry_price": round(price, 2),
                        "current_price": round(price, 2),
                        "shares": round(size, 2),
                        "stake": locked_val,
                        "target": STATE["auto_tp_price"],
                        "unrealized_pnl": 0.0
                    })
                    seen_tokens.add(oid)
        except Exception:
            pass

    STATE["active_positions"] = combined_active
    STATE["portfolio_value_usd"] = round(pos_value_sum, 2)

    # 3. Closed / Settled Trades across all linked wallets
    for w in wallets:
        try:
            c_resp = requests.get(
                f"https://data-api.polymarket.com/closed-positions?user={w}&limit=25",
                timeout=10
            )
            if c_resp.status_code == 200:
                existing_keys = {(t["market"], t["timestamp"]) for t in STATE["closed_trades"]}
                for item in c_resp.json():
                    title = item.get("title", "Settled Market")[:46]
                    ts = str(item.get("timestamp", datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")))[:16]
                    if (title, ts) in existing_keys:
                        continue
                    avg_p = round(float(item.get("avgPrice", 0.15)), 2)
                    exit_p = round(float(item.get("curPrice", 0.0)), 2)
                    pnl = round(float(item.get("realizedPnl", 0.0)), 2)
                    stake = round(float(item.get("totalBought", 0.0)), 2)
                    trade_rec = {
                        "timestamp": ts,
                        "market": title,
                        "entry": avg_p,
                        "exit": exit_p,
                        "stake": stake,
                        "pnl": pnl,
                        "loss_reason": ""
                    }
                    STATE["closed_trades"].append(trade_rec)
                    existing_keys.add((title, ts))
                    if pnl < 0:
                        run_loss_post_mortem(trade_rec)
        except Exception:
            pass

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

def call_gemini_brain(system_prompt, contents, max_tokens=450):
    if not GEMINI_API_KEY:
        return "ERROR: Railway Variables mein GEMINI_API_KEY missing hai."
    last_err = ""
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": GEMINI_API_KEY
    }
    for model_name in ("gemini-3-flash-preview", "gemini-3.1-flash-lite-preview", "gemini-2.5-flash"):
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                headers=headers,
                json={
                    "systemInstruction": {"parts": [{"text": system_prompt}]},
                    "contents": contents,
                    "generationConfig": {"temperature": 0.5, "maxOutputTokens": max_tokens}
                },
                timeout=15
            )
            if resp.status_code == 200:
                return resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            last_err = f"{model_name} -> {resp.status_code}: {resp.text[:140]}"
        except Exception as e:
            last_err = f"{model_name} -> {str(e)[:100]}"
    return f"Gemini Error: {last_err}"

def run_loss_post_mortem(trade_rec):
    add_log("CHIEF", f"LOSS DETECTED on '{trade_rec['market']}' (${trade_rec['pnl']}). Running Self-Evolution...")
    old_conf = STATE["min_confidence"]
    old_cap = STATE["max_entry_price"]
    if STATE["min_confidence"] < 0.82:
        STATE["min_confidence"] = round(STATE["min_confidence"] + 0.02, 2)
    if STATE["max_entry_price"] > 0.25:
        STATE["max_entry_price"] = round(STATE["max_entry_price"] - 0.02, 2)

    diagnosis = (
        f"Entry @ ${trade_rec['entry']} settled at ${trade_rec['exit']} (PnL: ${trade_rec['pnl']}). "
        f"Upgraded min_confidence {int(old_conf*100)}%->{int(STATE['min_confidence']*100)}% & max_entry ${old_cap:.2f}->${STATE['max_entry_price']:.2f}."
    )
    ai_audit = call_gemini_brain(
        "You are CHIEF, self-evolving CEO of a Polymarket weather desk. Diagnose this loss in 2 concise Hinglish sentences and state the rule upgrade applied.",
        [{"role": "user", "parts": [{"text": f"Lost Trade: {json.dumps(trade_rec)} | Upgrade: {diagnosis}"}]}],
        max_tokens=180
    )
    final_lesson = ai_audit if (ai_audit and not ai_audit.startswith("Gemini Error:")) else diagnosis
    trade_rec["loss_reason"] = final_lesson
    STATE["lessons_learned"].insert(0, {
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "market": trade_rec["market"],
        "pnl": trade_rec["pnl"],
        "lesson": final_lesson
    })
    STATE["lessons_learned"] = STATE["lessons_learned"][:15]

def ask_chief_ceo_brain(user_msg):
    cmd = user_msg.lower()
    nums = re.findall(r"\d+(?:\.\d+)?", cmd)
    action_notes = []

    if "target" in cmd and nums:
        new_t = float(nums[0])
        STATE["target_floor"] = new_t
        STATE["vault_locked"] = STATE["treasury_pusd"] >= new_t
        action_notes.append(f"Target Floor updated to ${new_t:.2f}")
    if "aggressive" in cmd or "sprint" in cmd:
        STATE["ceo_mode"] = "AGGRESSIVE_SPRINT"
        action_notes.append("CEO Mode set to AGGRESSIVE_SPRINT (25% Quarter-Kelly)")
    elif "conservative" in cmd or "safe mode" in cmd:
        STATE["ceo_mode"] = "SPRINT_COMPOUND"
        action_notes.append("CEO Mode set to SPRINT_COMPOUND (15% conservative)")
    if "vault lock" in cmd or "lock profit" in cmd:
        STATE["vault_locked"] = True
        STATE["vault_locked_pusd"] = STATE["treasury_pusd"]
        action_notes.append(f"Vault-Lock engaged at ${STATE['vault_locked_pusd']:.2f}")
    if "pause" in cmd or "trading band" in cmd:
        STATE["status"] = "PAUSED"
        action_notes.append("System status set to PAUSED")
    elif "resume" in cmd or "trading chalu" in cmd:
        STATE["status"] = "ACTIVE"
        action_notes.append("System status set to ACTIVE")
    if "idea" in cmd or "strategy" in cmd or "rule" in cmd:
        STATE["owner_ideas"].insert(0, user_msg[:140])
        STATE["owner_ideas"] = STATE["owner_ideas"][:10]
        action_notes.append("Owner strategy idea saved")

    live_context = {
        "system_status": STATE["status"],
        "ceo_mode": STATE["ceo_mode"],
        "linked_wallets": STATE["linked_wallets"],
        "free_cash_balance_usd": STATE["treasury_pusd"],
        "in_trades_portfolio_value_usd": STATE["portfolio_value_usd"],
        "total_account_equity_usd": round(STATE["treasury_pusd"] + STATE["portfolio_value_usd"], 2),
        "target_floor_usd": STATE["target_floor"],
        "risk_rules": {
            "min_confidence": STATE["min_confidence"],
            "min_ev": STATE["min_ev"],
            "max_entry_price": STATE["max_entry_price"],
            "auto_tp_price": STATE["auto_tp_price"]
        },
        "owner_saved_ideas": STATE["owner_ideas"],
        "self_evolution_lessons_learned": STATE["lessons_learned"][:5],
        "active_positions": STATE["active_positions"],
        "closed_trades": STATE["closed_trades"][:8],
        "live_airport_metar": STATE["metar_snapshot"],
        "weather_model_consensus": STATE["model_consensus"],
        "recent_system_logs": STATE["logs"][:10],
        "actions_executed_just_now": action_notes
    }

    system_prompt = (
        "You are CHIEF, the autonomous AI CEO of Stark AI Weather Hedge Fund on Polymarket. "
        "The user is your Boss (Owner). Reply in direct, natural Hinglish using exact live numbers from `LIVE_TELEMETRY`."
    )

    history = []
    for m in STATE["ceo_chat"][-6:]:
        role = "user" if m["role"] == "owner" else "model"
        history.append({"role": role, "parts": [{"text": m["text"]}]})
    history.append({
        "role": "user",
        "parts": [{"text": f"LIVE_TELEMETRY:\n{json.dumps(live_context)}\n\nBOSS_MESSAGE: {user_msg}"}]
    })
    return call_gemini_brain(system_prompt, history, max_tokens=450)

def agent_scan_weather_markets():
    add_log("SCAN", "Crawling Polymarket Gamma API for strict weather & temperature brackets...")
    markets = []
    seen_ids = set()
    urls = [
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=weather&limit=60",
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=temperature&limit=60",
        "https://gamma-api.polymarket.com/events?active=true&closed=false&tag_slug=weather&limit=40"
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
                f"&timezone=auto&forecast_days=3"
            )
            r = requests.get(url, timeout=8).json().get("daily", {})
            t_ecmwf = r.get("temperature_2m_max_ecmwf_ifs025", [None, None])[1]
            t_gfs = r.get("temperature_2m_max_gfs_seamless", [None, None])[1]
            t_icon = r.get("temperature_2m_max_icon_seamless", [None, None])[1]
            vals = [v for v in (t_ecmwf, t_gfs, t_icon) if v is not None]
            if vals:
                spread = round(max(vals) - min(vals), 1)
                agreement = max(0.65, round(1.0 - (spread * 0.06), 2))
                STATE["model_consensus"][st["city"].lower()] = {
                    "mean_max_c": round(sum(vals) / len(vals), 1),
                    "spread": spread,
                    "confidence": agreement
                }
        except Exception:
            continue

def evaluate_weather_edge(question, yes_price):
    q_low = question.lower()
    base_conf = 0.72
    matched_city = "Global"
    for city_key, info in STATE["model_consensus"].items():
        if city_key in q_low:
            base_conf = info["confidence"]
            matched_city = city_key.title()
            break
    ev = round((base_conf / max(yes_price, 0.01)) - 1.0, 2)
    return matched_city, base_conf, ev

def agent_risk_and_size(yes_price, ai_conf, ev):
    if ai_conf < STATE["min_confidence"]:
        return False, 0.0, f"Conf {int(ai_conf*100)}% < {int(STATE['min_confidence']*100)}%"
    if ev < STATE["min_ev"]:
        return False, 0.0, f"EV +{ev}x < +{STATE['min_ev']}x"

    bal = STATE["treasury_pusd"]
    tgt = STATE["target_floor"]
    if bal >= tgt:
        STATE["vault_locked"] = True

    if STATE["vault_locked"]:
        surplus = round(max(0.0, bal - tgt), 2)
        if surplus < 2.0:
            return False, 0.0, "Vault-Lock active: surplus < $2.00"
        stake = min(15.0, round(surplus * 0.35, 2))
    else:
        pct = 0.25 if STATE["ceo_mode"] == "AGGRESSIVE_SPRINT" else 0.15
        stake = min(6.0, max(1.5, round(bal * pct, 2)))

    if bal < stake:
        return False, 0.0, f"Free bal ${bal:.2f} < stake ${stake:.2f}"
    return True, stake, "Approved"

def generate_ceo_accountability_report(send_mail=True):
    closed = STATE["closed_trades"]
    wins = [t for t in closed if t["pnl"] > 0]
    total_pnl = round(sum(t["pnl"] for t in closed), 2)
    win_rate = round((len(wins) / len(closed) * 100), 1) if closed else 0.0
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
        "est_tax_inr": est_tax_inr
    }
    STATE["latest_ceo_report"] = report
    return report

def stark_ai_worker():
    add_log("CHIEF", "Stark AI v9.4 (Proxy+Signer Auto-Sync + CLOB Collateral + Weather Sniper) booted.")
    sync_live_wallet_balance()
    sync_wallet_positions_and_history()
    bought_tokens = {p["token_id"] for p in STATE["active_positions"]}
    last_weather_sync = 0

    while True:
        now = datetime.now(timezone.utc)
        if STATE["status"] == "ACTIVE" and secure_client and LIVE_TRADING:
            try:
                sync_live_wallet_balance()
                sync_wallet_positions_and_history()

                if time.time() - last_weather_sync > 600:
                    agent_update_models_and_metar()
                    last_weather_sync = time.time()

                # SUB-AGENT 6: FILLS — Monitor Active Positions for Auto-TP ($0.72)
                for pos in list(STATE["active_positions"]):
                    if pos.get("status_tag") == "OPEN ORDER":
                        continue
                    book = public_client.get_order_book(pos["token_id"])
                    best_bid = max((float(b.price) for b in book.bids), default=pos["current_price"]) if getattr(book, "bids", None) else pos["current_price"]
                    pos["current_price"] = best_bid
                    pos["unrealized_pnl"] = round((best_bid - pos["entry_price"]) * pos["shares"], 2)

                    if best_bid >= STATE["auto_tp_price"]:
                        add_log("FILLS", f"Auto-TP ${STATE['auto_tp_price']:.2f} hit on {pos['market']}! Selling...")
                        send_polymarket_limit_order(pos["token_id"], "SELL", best_bid, pos["shares"])
                        realized = round((best_bid - pos["entry_price"]) * pos["shares"], 2)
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
                        sync_live_wallet_balance()

                # SUB-AGENTS 1 -> 2/3 -> 4 -> 5 -> 6 PIPELINE
                weather_markets = agent_scan_weather_markets()
                candidates = 0
                if len(STATE["active_positions"]) < 5 and STATE["treasury_pusd"] >= 1.5:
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
                            candidates += 1
                            city_tag, ai_conf, ev = evaluate_weather_edge(question, yes_price)
                            approved, stake, reason = agent_risk_and_size(yes_price, ai_conf, ev)
                            if not approved:
                                continue

                            shares = max(5.0, round(stake / yes_price, 2))
                            add_log("FILLS", f"BUY {shares} shares @ ${yes_price:.2f} | {city_tag} | EV +{ev}x | {question[:36]}")
                            res = send_polymarket_limit_order(token_yes, "BUY", yes_price, shares)
                            bought_tokens.add(token_yes)
                            STATE["active_positions"].append({
                                "token_id": token_yes,
                                "status_tag": "OPEN ORDER",
                                "market": question[:46],
                                "entry_price": yes_price,
                                "current_price": yes_price,
                                "shares": shares,
                                "stake": stake,
                                "target": STATE["auto_tp_price"],
                                "unrealized_pnl": 0.0
                            })
                            sync_live_wallet_balance()
                            add_log("FILLS", f"ORDER PLACED: {str(res)[:60]}")
                            break

                add_log("CHIEF", f"Cycle done: {len(weather_markets)} weather ({candidates} in band) | Cash: ${STATE['treasury_pusd']:.2f} | In Trades: ${STATE['portfolio_value_usd']:.2f}")
            except Exception as e:
                add_log("RISK", f"Cycle error: {str(e)[:140]}")

        time.sleep(30)

DASHBOARD_HTML = """
<!DOCTYPE html>
<html>
<head>
  <title>STARK AI v9.4 — Self-Evolving 6-Agent Weather Desk</title>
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
    h3 { margin-top:0; color:#38bdf8; font-size:12px; letter-spacing:1.1px; border-bottom:1px solid #1e293b; padding-bottom:7px; text-transform:uppercase; }
    table { width:100%; border-collapse:collapse; font-size:11.5px; }
    th, td { text-align:left; padding:6px 5px; border-bottom:1px solid #1e293b; }
    th { color:#94a3b8; font-size:10px; text-transform:uppercase; }
    .pos { color:#34d399; font-weight:bold; } .neg { color:#f87171; font-weight:bold; }
    .pill-open { background:#064e3b; color:#34d399; padding:2px 6px; border-radius:3px; font-size:10px; }
    .pill-closed { background:#1e293b; color:#94a3b8; padding:2px 6px; border-radius:3px; font-size:10px; }
    button { background:#0284c7; color:white; border:none; padding:7px 11px; border-radius:4px; cursor:pointer; font-family:inherit; font-weight:bold; font-size:12px; }
    button:hover { background:#0369a1; }
    .logbox { height:150px; overflow-y:auto; font-size:11px; line-height:1.45; color:#94a3b8; background:#040812; padding:8px; border-radius:4px; border:1px solid #1e293b; }
    .lessonbox { height:110px; overflow-y:auto; font-size:11px; line-height:1.45; color:#fde68a; background:#0b0f19; padding:8px; border-radius:4px; border:1px solid #334155; margin-top:10px; }
    .chatbox { height:350px; overflow-y:auto; display:flex; flex-direction:column; gap:8px; margin-bottom:10px; padding-right:4px; }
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
    <div><strong>⚡ STARK AI // SELF-EVOLVING 6-AGENT DESK v9.4</strong> &nbsp;<span class="badge" id="status">LIVE</span></div>
    <div>
      <button onclick="window.location='/download_tax'">📊 Auto-Tax Excel (.xlsx)</button>
      <button onclick="triggerReport()">📋 CEO Monthly Report</button>
    </div>
  </div>

  <div class="kpis">
    <div class="kpi"><small>FREE CASH + IN-TRADES VALUE</small><strong id="treasury">Syncing Wallet...</strong></div>
    <div class="kpi"><small>OWNER TARGET FLOOR</small><strong id="targetFloor">$200.00</strong></div>
    <div class="kpi"><small>VAULT LOCKED</small><strong id="vault">$0.00</strong></div>
    <div class="kpi"><small>SELF-EVOLVING RISK RULES</small><strong id="riskRules" style="color:#34d399; font-size:13px;">Conf >=68% | Max $0.42</strong></div>
  </div>

  <div class="main-grid">
    <div class="card">
      <h3>⬡ GEOMETRIC 6-AGENT NEURAL CORE</h3>
      <svg viewBox="0 0 320 310" width="100%" height="260">
        <polygon points="160,25 272,90 272,220 160,285 48,220 48,90" fill="none" stroke="#1e293b" stroke-width="1.5"/>
        <polygon points="160,48 252,101 252,209 160,262 68,209 68,101" fill="none" stroke="#0f172a" stroke-width="1"/>
        <circle cx="160" cy="155" r="88" fill="none" stroke="#1e293b" stroke-width="1" stroke-dasharray="3 5" class="orbit-spin"/>
        <line x1="160" y1="45" x2="160" y2="155" stroke="#38bdf8" stroke-width="1.8" class="beam"/>
        <line x1="255" y1="100" x2="160" y2="155" stroke="#a855f7" stroke-width="1.8" class="beam"/>
        <line x1="255" y1="210" x2="160" y2="155" stroke="#ef4444" stroke-width="1.8" class="beam"/>
        <line x1="160" y1="265" x2="160" y2="155" stroke="#22c55e" stroke-width="1.8" class="beam"/>
        <line x1="65" y1="210" x2="160" y2="155" stroke="#10b981" stroke-width="1.8" class="beam"/>
        <line x1="65" y1="100" x2="160" y2="155" stroke="#f59e0b" stroke-width="1.8" class="beam"/>

        <g id="node-SCAN"><polygon points="160,19 183,32 183,58 160,71 137,58 137,32" fill="#071324" stroke="#38bdf8" stroke-width="2"/><text x="160" y="48" fill="#38bdf8" font-size="9.5" text-anchor="middle" font-weight="bold">SCAN</text></g>
        <g id="node-MODELS"><polygon points="255,74 278,87 278,113 255,126 232,113 232,87" fill="#071324" stroke="#a855f7" stroke-width="2"/><text x="255" y="103" fill="#a855f7" font-size="9" text-anchor="middle" font-weight="bold">MODELS</text></g>
        <g id="node-RISK"><polygon points="255,184 278,197 278,223 255,236 232,223 232,197" fill="#071324" stroke="#ef4444" stroke-width="2"/><text x="255" y="213" fill="#ef4444" font-size="9.5" text-anchor="middle" font-weight="bold">RISK</text></g>
        <g id="node-FILLS"><polygon points="160,239 183,252 183,278 160,291 137,278 137,252" fill="#071324" stroke="#22c55e" stroke-width="2"/><text x="160" y="268" fill="#22c55e" font-size="9.5" text-anchor="middle" font-weight="bold">FILLS</text></g>
        <g id="node-SIZE"><polygon points="65,184 88,197 88,223 65,236 42,223 42,197" fill="#071324" stroke="#10b981" stroke-width="2"/><text x="65" y="213" fill="#10b981" font-size="9.5" text-anchor="middle" font-weight="bold">SIZE</text></g>
        <g id="node-METAR"><polygon points="65,74 88,87 88,113 65,126 42,113 42,87" fill="#071324" stroke="#f59e0b" stroke-width="2"/><text x="65" y="103" fill="#f59e0b" font-size="9" text-anchor="middle" font-weight="bold">METAR</text></g>

        <g id="node-CHIEF" class="core-breathe"><polygon points="160,115 195,135 195,175 160,195 125,175 125,135" fill="#111827" stroke="#f8fafc" stroke-width="2.5"/><text x="160" y="152" fill="#f8fafc" font-size="11" text-anchor="middle" font-weight="bold">CHIEF</text><text x="160" y="165" fill="#34d399" font-size="8.5" text-anchor="middle">CEO CORE</text></g>
      </svg>
      <div style="font-size:11px; color:#94a3b8; text-align:center; background:#040812; padding:5px; border-radius:4px; border:1px solid #1e293b;">
        ACTIVE MODULE: <strong id="activeAgentLabel" style="color:#34d399;">CHIEF</strong> | MODE: <strong id="ceoMode" style="color:#38bdf8;">SPRINT</strong>
      </div>
      <div class="lessonbox" id="lessonsBox"><strong>🧠 SELF-EVOLUTION MEMORY:</strong><br/>Monitoring all settled trades for automatic root-cause learning.</div>
    </div>

    <div class="card">
      <h3>🟢 LIVE OPEN POSITIONS & ORDERS (<span id="openCount">0</span>)</h3>
      <table>
        <thead><tr><th>Status</th><th>Market</th><th>Entry</th><th>Now</th><th>TP</th><th>Live PnL</th></tr></thead>
        <tbody id="activeTable"><tr><td colspan="6">Syncing live wallet positions...</td></tr></tbody>
      </table>

      <h3 style="margin-top:14px;">✅ CLOSED TRADES LEDGER (<span id="closedCount">0</span>)</h3>
      <table>
        <thead><tr><th>Status</th><th>Market</th><th>Entry → Exit</th><th>Stake</th><th>Realized PnL</th></tr></thead>
        <tbody id="closedTable"><tr><td colspan="5">No closed trades yet.</td></tr></tbody>
      </table>

      <h3 style="margin-top:14px;">🖥️ LIVE NEURAL TERMINAL STREAM</h3>
      <div class="logbox" id="logs"></div>
    </div>

    <div class="card">
      <h3>👔 OWNER ↔ CHIEF CEO STRATEGY DESK</h3>
      <div class="chatbox" id="chatbox"></div>
      <div class="chat-input">
        <input type="text" id="ceoInput" placeholder="Target dein, trade idea share karein, ya sawaal poochein..." onkeydown="if(event.key==='Enter') sendCeoCmd()" />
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
  document.getElementById('treasury').innerText = d.balance_synced
    ? `$${d.treasury_pusd.toFixed(2)} Cash | $${d.portfolio_value_usd.toFixed(2)} Trades`
    : 'Syncing...';
  document.getElementById('targetFloor').innerText = '$' + d.target_floor.toFixed(2);
  document.getElementById('vault').innerText = '$' + d.vault_locked_pusd.toFixed(2);
  document.getElementById('ceoMode').innerText = d.vault_locked ? 'VAULT_LOCKED' : d.ceo_mode;
  document.getElementById('riskRules').innerText = `Conf >=${Math.round(d.min_confidence*100)}% | Max $${d.max_entry_price.toFixed(2)}`;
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
      <td><span class="pill-open">${p.status_tag || 'OPEN'}</span></td>
      <td>${p.market}</td>
      <td>$${p.entry_price.toFixed(2)}</td>
      <td>$${p.current_price.toFixed(2)}</td>
      <td>$${p.target.toFixed(2)}</td>
      <td class="${p.unrealized_pnl >= 0 ? 'pos' : 'neg'}">$${p.unrealized_pnl.toFixed(2)}</td>
    </tr>`).join('') : '<tr><td colspan="6">Scanning weather markets for qualifying entry...</td></tr>';

  const cb = document.getElementById('closedTable');
  cb.innerHTML = d.closed_trades.length ? d.closed_trades.map(t => `
    <tr>
      <td><span class="pill-closed">CLOSED</span></td>
      <td>${t.market}</td>
      <td>$${t.entry.toFixed(2)} → $${t.exit.toFixed(2)}</td>
      <td>$${t.stake.toFixed(2)}</td>
      <td class="${t.pnl >= 0 ? 'pos' : 'neg'}">$${t.pnl.toFixed(2)}</td>
    </tr>`).join('') : '<tr><td colspan="5">No closed trades yet.</td></tr>';

  if (d.lessons_learned && d.lessons_learned.length) {
    document.getElementById('lessonsBox').innerHTML = '<strong>🧠 SELF-EVOLUTION LESSONS:</strong><br/>' +
      d.lessons_learned.map(l => `• [${l.market}] ${l.lesson}`).join('<br/>');
  }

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
  alert("CEO Monthly Audit Generated!\\n\\nNet PnL: $" + r.net_pnl_pusd + "\\nWin Rate: " + r.win_rate + "%");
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
    return jsonify(generate_ceo_accountability_report(send_mail=True))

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
