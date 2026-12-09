import os
import re
import json
import time
import threading
import traceback
from decimal import Decimal
from datetime import datetime, timezone
from io import BytesIO

import requests
import openpyxl
from flask import Flask, jsonify, request, send_file, render_template_string

app = Flask(__name__)

# --- ENVIRONMENT VARIABLES ---
POLY_PRIVATE_KEY = os.getenv("POLY_PRIVATE_KEY", "").strip()
POLY_FUNDER = os.getenv("POLY_FUNDER_ADDRESS", "0x45282c757dEF243cDB4F7Ad555c5c7f5474E2639").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
LIVE_TRADING = os.getenv("LIVE_TRADING", "true").lower() == "true"

KNOWN_WALLETS = [
    "0x45282c757dEF243cDB4F7Ad555c5c7f5474E2639",
    "0x21a658a1fd39a2c19353d642Db9bc39815505494",
    "0x32b97599ED0acdDa56986Ec883198CE4680e7905",
]

POLYGON_RPCS = [
    "https://polygon-bor-rpc.publicnode.com",
    "https://1rpc.io/matic",
    "https://polygon.llamarpc.com"
]

COLLATERAL_CONTRACTS = [
    ("USDC.e", "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"),
    ("USDC", "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"),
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
    "active_funded_wallet": POLY_FUNDER or "0x45282c757dEF243cDB4F7Ad555c5c7f5474E2639",
    "linked_wallets": [],
    "diagnostic_note": "Booting safe background engine...",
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
            "text": "Boss, Stark AI v10.1 Crash-Proof Desk live hai. Main abhi aapke wallet aur positions ko sync kar raha hoon."
        }
    ]
}

def add_log(agent, msg):
    STATE["active_agent"] = agent
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    entry = f"[{ts}] [{agent}] {msg}"
    STATE["logs"].insert(0, entry)
    STATE["logs"] = STATE["logs"][:120]
    print(entry, flush=True)

public_client = None
secure_client = None

def get_all_candidate_wallets():
    wallets = set()
    if POLY_FUNDER and POLY_FUNDER.startswith("0x") and len(POLY_FUNDER) == 42:
        wallets.add(POLY_FUNDER)
    for kw in KNOWN_WALLETS:
        if kw.startswith("0x") and len(kw) == 42:
            wallets.add(kw)

    try:
        from eth_account import Account
        if POLY_PRIVATE_KEY:
            pk = POLY_PRIVATE_KEY if POLY_PRIVATE_KEY.startswith("0x") else "0x" + POLY_PRIVATE_KEY
            acct = Account.from_key(pk)
            if acct.address:
                wallets.add(acct.address)
    except Exception:
        pass

    for w in list(wallets):
        try:
            r = requests.get(f"https://gamma-api.polymarket.com/public-profile?address={w}", timeout=5)
            if r.status_code == 200:
                pdata = r.json()
                for key in ("proxyWallet", "address", "baseAddress"):
                    addr = pdata.get(key)
                    if isinstance(addr, str) and addr.startswith("0x") and len(addr) == 42:
                        wallets.add(addr)
        except Exception:
            pass

    STATE["linked_wallets"] = sorted(list(wallets))
    return STATE["linked_wallets"]

def init_sdks_safely(wallet_addr):
    global public_client, secure_client
    try:
        from polymarket import PublicClient, SecureClient
        if public_client is None:
            public_client = PublicClient()
        if POLY_PRIVATE_KEY:
            secure_client = SecureClient.create(
                private_key=POLY_PRIVATE_KEY,
                wallet=wallet_addr
            )
            STATE["active_funded_wallet"] = wallet_addr
            add_log("CHIEF", f"SDK Authenticated for wallet {wallet_addr[:10]}...")
        else:
            add_log("RISK", "POLY_PRIVATE_KEY missing in Railway Variables")
    except Exception as e:
        add_log("RISK", f"SDK Init Warning: {str(e)[:120]}")

def query_clob_collateral_usd():
    if not secure_client:
        return 0.0
    targets = [secure_client]
    for sub_attr in ("_client", "clob_client", "client"):
        sub = getattr(secure_client, sub_attr, None)
        if sub is not None:
            targets.append(sub)

    for obj in targets:
        for fn_name in ("get_balance_allowance", "get_balance", "get_collateral_balance"):
            fn = getattr(obj, fn_name, None)
            if not callable(fn):
                continue
            for call_variant in (
                lambda: fn(asset_type="COLLATERAL"),
                lambda: fn({"asset_type": "COLLATERAL"}),
                lambda: fn(),
            ):
                try:
                    res = call_variant()
                    if isinstance(res, dict) and "balance" in res:
                        raw_b = float(res["balance"])
                        return raw_b / 1_000_000.0 if raw_b > 10000 else raw_b
                    if isinstance(res, (int, float, Decimal)):
                        val = float(res)
                        return val / 1_000_000.0 if val > 10000 else val
                except Exception:
                    continue
    return 0.0

def sync_live_wallet_balance():
    wallets = get_all_candidate_wallets()
    if not wallets:
        return

    best_wallet = STATE["active_funded_wallet"]
    best_bal = 0.0
    fetched_any = False
    details = []

    for w in wallets:
        clean_addr = w[2:].lower().zfill(64)
        call_data = "0x70a08231" + clean_addr
        w_total = 0.0
        for sym, token_addr in COLLATERAL_CONTRACTS:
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
                        timeout=5
                    )
                    if r.status_code == 200 and "result" in r.json():
                        hex_val = r.json()["result"]
                        if hex_val and hex_val != "0x":
                            bal = int(hex_val, 16) / 1_000_000.0
                            w_total += bal
                            fetched_any = True
                            if bal > 0:
                                details.append(f"{w[:8]}.. {sym}=${bal:.2f}")
                            break
                except Exception:
                    continue
        if w_total > best_bal:
            best_bal = w_total
            best_wallet = w

    clob_usd = query_clob_collateral_usd()
    if clob_usd > best_bal:
        best_bal = clob_usd
        fetched_any = True
        details.append(f"CLOB=${clob_usd:.2f}")

    if best_bal > 0 and best_wallet != STATE["active_funded_wallet"]:
        init_sdks_safely(best_wallet)

    if fetched_any:
        STATE["treasury_pusd"] = round(best_bal, 2)
        STATE["balance_synced"] = True
    STATE["diagnostic_note"] = f"Active: {best_wallet[:10]}.. | " + (", ".join(details) if details else f"Checked {len(wallets)} wallets")

def sync_wallet_positions_and_history():
    wallets = get_all_candidate_wallets()
    if not wallets:
        return

    combined_active = []
    seen_tokens = set()
    pos_value_sum = 0.0

    for w in wallets:
        try:
            v_resp = requests.get(f"https://data-api.polymarket.com/value?user={w}", timeout=6)
            if v_resp.status_code == 200:
                v_data = v_resp.json()
                if isinstance(v_data, list) and v_data:
                    val = float(v_data[0].get("value", 0))
                    if val > pos_value_sum:
                        pos_value_sum = val
        except Exception:
            pass

        try:
            resp = requests.get(
                f"https://data-api.polymarket.com/positions?user={w}&sizeThreshold=0.001",
                timeout=8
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
                    pos_value_sum = max(pos_value_sum, cur_val)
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

    if secure_client and hasattr(secure_client, "get_orders"):
        try:
            raw_orders = secure_client.get_orders()
            open_orders = raw_orders.get("data", []) if isinstance(raw_orders, dict) else (raw_orders if isinstance(raw_orders, list) else [])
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

    for w in wallets:
        for ep in ("closed-positions", "activity"):
            try:
                c_resp = requests.get(f"https://data-api.polymarket.com/{ep}?user={w}&limit=20", timeout=8)
                if c_resp.status_code == 200:
                    existing_keys = {(t["market"], t["timestamp"]) for t in STATE["closed_trades"]}
                    for item in c_resp.json():
                        if ep == "activity" and item.get("type") not in ("TRADE", "REDEEM"):
                            continue
                        title = item.get("title", "Market Trade")[:46]
                        raw_ts = item.get("timestamp", "")
                        if isinstance(raw_ts, (int, float)) and raw_ts > 1_000_000_000:
                            ts = datetime.fromtimestamp(raw_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
                        else:
                            ts = str(raw_ts or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
