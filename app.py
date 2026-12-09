import os
import re
import json
import time
import threading
from decimal import Decimal
from datetime import datetime, timezone
from io import BytesIO

import requests
import openpyxl
from flask import Flask, jsonify, request, send_file, render_template_string

app = Flask(__name__)

# --- LOCKED PROXY WALLET & ENVIRONMENT VARIABLES ---
PROXY_WALLET = "0x21a658a1fd39a2c19353d642Db9bc39815505494"
POLY_PRIVATE_KEY = os.getenv("POLY_PRIVATE_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
LIVE_TRADING = os.getenv("LIVE_TRADING", "true").lower() == "true"

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "application/json",
    "Origin": "https://polymarket.com",
    "Referer": "https://polymarket.com/",
}

POLYGON_RPCS = [
    "https://polygon-bor-rpc.publicnode.com",
    "https://1rpc.io/matic",
    "https://polygon.llamarpc.com",
]

COLLATERAL_CONTRACTS = [
    ("USDC.e", "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"),
    ("USDC", "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"),
]

WEATHER_KEYWORDS = (
    "temperature", "highest temp", "lowest temp", "max temp", "min temp",
    "rain", "rainfall", "snow", "snowfall", "precipitation", "weather", "°c", "°f",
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
    "proxy_wallet": PROXY_WALLET,
    "clob_mode": "init",
    "diagnostic_note": "Connecting to Stark7200...",
    "metar_snapshot": {},
    "model_consensus": {},
    "active_positions": [],
    "closed_trades": [],
    "logs": [],
    "ceo_chat": [
        {
            "role": "ceo",
            "text": "Boss, Stark AI v10.9 live hai! CLOB Collateral signature fix, Excel-style tables, aur live 6-Agent neural animation active hain."
        }
    ],
}

clob_direct = None
active_sig_type = 2


def add_log(agent, msg):
    STATE["active_agent"] = agent
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    entry = f"[{ts}] [{agent}] {msg}"
    STATE["logs"].insert(0, entry)
    STATE["logs"] = STATE["logs"][:120]
    print(entry, flush=True)


def query_clob_balance_for_sig(client_obj, sig_t):
    if client_obj is None:
        return 0.0
    try:
        from py_clob_client.clob_types import BalanceAllowanceParams, AssetType
        for params in (
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL, signature_type=sig_t),
            BalanceAllowanceParams(asset_type=AssetType.COLLATERAL),
        ):
            try:
                res = client_obj.get_balance_allowance(params=params)
                if isinstance(res, dict) and "balance" in res:
                    raw_b = float(res["balance"])
                    usd = raw_b / 1_000_000.0 if raw_b > 10000 else raw_b
                    if usd > 0:
                        return usd
            except Exception:
                continue
    except Exception as e:
        add_log("RISK", f"CLOB balance read err: {str(e)[:80]}")
    return 0.0


def init_direct_clob():
    global clob_direct, active_sig_type
    if not POLY_PRIVATE_KEY:
        add_log("RISK", "POLY_PRIVATE_KEY missing in Railway Variables!")
        return

    try:
        from py_clob_client.client import ClobClient
        best_client = None
        best_sig = 2
        best_bal = 0.0

        for st in (1, 2):
            try:
                client = ClobClient(
                    host="https://clob.polymarket.com",
                    key=POLY_PRIVATE_KEY,
                    chain_id=137,
                    signature_type=st,
                    funder=PROXY_WALLET,
                )
                creds = client.create_or_derive_api_creds()
                client.set_api_creds(creds)
                bal = query_clob_balance_for_sig(client, st)
                if bal > best_bal or best_client is None:
                    best_client = client
                    best_sig = st
                    best_bal = bal
                if bal > 0:
                    break
            except Exception as e:
                add_log("RISK", f"ClobClient sig={st} err: {str(e)[:80]}")

        if best_client is not None:
            clob_direct = best_client
            active_sig_type = best_sig
            STATE["clob_mode"] = f"py-clob-sig{best_sig}"
            add_log("CHIEF", f"Direct ClobClient OK (sig={best_sig}) | Cash=${best_bal:.2f}")
    except Exception as e:
        add_log("RISK", f"py_clob_client import err: {str(e)[:80]}")


def extract_v2_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "positions", "items", "results", "trades"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def sync_stark7200_portfolio():
    # 1. CLOB Collateral Cash (check active sig_type and fallback sig_type)
    clob_usd = query_clob_balance_for_sig(clob_direct, active_sig_type)
    if clob_usd == 0.0 and clob_direct is not None:
        alt_sig = 1 if active_sig_type == 2 else 2
        clob_usd = query_clob_balance_for_sig(clob_direct, alt_sig)

    # 2. On-chain Polygon USDC.e / USDC check
    clean_addr = PROXY_WALLET[2:].lower().zfill(64)
    call_data = "0x70a08231" + clean_addr
    onchain_usd = 0.0
    for sym, token_addr in COLLATERAL_CONTRACTS:
        for rpc in POLYGON_RPCS:
            try:
                r = requests.post(
                    rpc,
                    json={
                        "jsonrpc": "2.0",
                        "method": "eth_call",
                        "params": [{"to": token_addr, "data": call_data}, "latest"],
                        "id": 1,
                    },
                    timeout=5,
                )
                if r.status_code == 200 and "result" in r.json():
                    hex_val = r.json()["result"]
                    if hex_val and hex_val != "0x":
                        onchain_usd += int(hex_val, 16) / 1_000_000.0
                        break
            except Exception:
                continue

    cash_usd = max(clob_usd, onchain_usd)

    # 3. Polymarket Data API v2 Portfolio Value
    total_port_val = 0.0
    for val_url in (
        f"https://data-api.polymarket.com/v2/portfolio-value?user={PROXY_WALLET}",
        f"https://data-api.polymarket.com/v2/value?user={PROXY_WALLET}",
    ):
        try:
            v_resp = requests.get(val_url, headers=BROWSER_HEADERS, timeout=8)
            if v_resp.status_code == 200:
                v_json = v_resp.json()
                if isinstance(v_json, dict):
                    d_obj = v_json.get("data", v_json)
                    if isinstance(d_obj, list) and d_obj:
                        total_port_val = float(d_obj[0].get("value") or d_obj[0].get("total_value") or 0)
                    elif isinstance(d_obj, dict):
                        total_port_val = float(d_obj.get("value") or d_obj.get("total_value") or 0)
                elif isinstance(v_json, list) and v_json:
                    total_port_val = float(v_json[0].get("value") or 0)
                if total_port_val > 0:
                    break
        except Exception:
            continue

    # 4. Polymarket Data API v2 Open Positions (supports all v2 field names)
    combined_active = []
    seen_tokens = set()
    positions_val = 0.0
    try:
        resp = requests.get(
            f"https://data-api.polymarket.com/v2/positions?user={PROXY_WALLET}&status=OPEN",
            headers=BROWSER_HEADERS,
            timeout=8,
        )
        if resp.status_code == 200:
            items = extract_v2_list(resp.json())
            for item in items:
                asset_id = str(
                    item.get("asset")
                    or item.get("asset_id")
                    or item.get("token_id")
                    or item.get("condition_id")
                    or ""
                )
                size = float(
                    item.get("size")
                    or item.get("quantity")
                    or item.get("current_size")
                    or item.get("shares")
                    or item.get("balance")
                    or 0
                )
                if not asset_id or size <= 0 or asset_id in seen_tokens:
                    continue
                avg_price = float(item.get("avgPrice") or item.get("avg_price") or item.get("entry_price") or 0.15)
                cur_price = float(item.get("curPrice") or item.get("cur_price") or item.get("current_price") or avg_price)
                title = str(item.get("title") or item.get("question") or item.get("market_slug") or "Active Position")[:46]
                outcome = str(item.get("outcome") or "")
                if outcome:
                    title = f"{title[:36]} ({outcome})"
                stake = round(size * avg_price, 2)
                cur_val = round(float(item.get("currentValue") or item.get("current_value") or (size * cur_price)), 2)
                pnl = round(float(item.get("cashPnl") or item.get("cash_pnl") or ((cur_price - avg_price) * size)), 2)
                positions_val += cur_val
                combined_active.append(
                    {
                        "token_id": asset_id,
                        "status_tag": "FILLED",
                        "market": title,
                        "shares": round(size, 1),
                        "entry_price": round(avg_price, 2),
                        "current_price": round(cur_price, 2),
                        "stake": stake,
                        "value": cur_val,
                        "target": STATE["auto_tp_price"],
                        "unrealized_pnl": pnl,
                    }
                )
                seen_tokens.add(asset_id)
    except Exception as e:
        add_log("RISK", f"v2 positions err: {str(e)[:80]}")

    # 5. Open Limit Orders from CLOB
    if clob_direct is not None:
        try:
            open_orders = clob_direct.get_orders()
            if isinstance(open_orders, list):
                for o in open_orders:
                    oid = str(o.get("asset_id", ""))
                    if not oid or oid in seen_tokens:
                        continue
                    price = float(o.get("price", 0))
                    size = float(o.get("original_size", 0))
                    if size > 0:
                        locked_val = round(price * size, 2)
                        positions_val += locked_val
                        combined_active.append(
                            {
                                "token_id": oid,
                                "status_tag": "OPEN ORDER",
                                "market": f"Limit Order ({oid[:10]}...)",
                                "shares": round(size, 1),
                                "entry_price": round(price, 2),
                                "current_price": round(price, 2),
                                "stake": locked_val,
                                "value": locked_val,
                                "target": STATE["auto_tp_price"],
                                "unrealized_pnl": 0.0,
                            }
                        )
                        seen_tokens.add(oid)
        except Exception:
            pass

    if positions_val == 0.0 and total_port_val > 0:
        positions_val = total_port_val

    STATE["treasury_pusd"] = round(cash_usd, 2)
    STATE["portfolio_value_usd"] = round(positions_val, 2)
    STATE["active_positions"] = combined_active
    STATE["balance_synced"] = True
    STATE["diagnostic_note"] = (
        f"Stark7200 ({STATE['clob_mode']}) | Free Cash=${cash_usd:.2f} | "
        f"Active Positions=${positions_val:.2f} | Total Account=${round(cash_usd + positions_val, 2):.2f}"
    )

    # 6. Closed Positions & Trades History
    for hist_url in (
        f"https://data-api.polymarket.com/v2/positions?user={PROXY_WALLET}&status=CLOSED",
        f"https://data-api.polymarket.com/v2/trades?user={PROXY_WALLET}&limit=20",
    ):
        try:
            c_resp = requests.get(hist_url, headers=BROWSER_HEADERS, timeout=8)
            if c_resp.status_code == 200:
                existing_keys = {(t["market"], t["timestamp"]) for t in STATE["closed_trades"]}
                for item in extract_v2_list(c_resp.json()):
                    title = str(item.get("title") or item.get("question") or "Market Trade")[:46]
                    raw_ts = item.get("timestamp") or item.get("created_at") or ""
                    if isinstance(raw_ts, (int, float)) and raw_ts > 1_000_000_000:
                        ts = datetime.fromtimestamp(raw_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
                    else:
                        ts = str(raw_ts or datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))[:16]
                    if (title, ts) in existing_keys:
                        continue
                    avg_p = round(float(item.get("avgPrice") or item.get("avg_price") or item.get("price") or 0.15), 2)
                    exit_p = round(float(item.get("curPrice") or item.get("cur_price") or item.get("price") or 0.0), 2)
                    pnl = round(float(item.get("realizedPnl") or item.get("realized_pnl") or 0.0), 2)
                    stake = round(float(item.get("totalBought") or item.get("total_bought") or item.get("usdcSize") or 0.0), 2)
                    STATE["closed_trades"].append(
                        {
                            "timestamp": ts,
                            "market": title,
                            "entry": avg_p,
                            "exit": exit_p,
                            "stake": stake,
                            "pnl": pnl,
                            "loss_reason": "",
                        }
                    )
                    existing_keys.add((title, ts))
        except Exception:
            pass


def send_polymarket_limit_order(asset_id, side_str, price_float, size_float):
    if clob_direct is not None:
        from py_clob_client.clob_types import OrderArgs, OrderType
        from py_clob_client.order_builder.constants import BUY, SELL
        side_const = BUY if side_str.upper() == "BUY" else SELL
        order_args = OrderArgs(
            price=round(price_float, 2),
            size=round(size_float, 2),
            side=side_const,
            token_id=asset_id,
        )
        signed = clob_direct.create_order(order_args)
        return clob_direct.post_order(signed, OrderType.GTC)
    raise RuntimeError("Direct CLOB client not initialized")


def call_gemini_brain(system_prompt, contents, max_tokens=300):
    if not GEMINI_API_KEY:
        return "ERROR: Railway Variables mein GEMINI_API_KEY missing hai."
    last_err = ""
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.5, "maxOutputTokens": max_tokens},
    }
    for model_name in ("gemini-3-flash-preview", "gemini-3.1-flash-lite-preview"):
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_API_KEY},
                json=payload,
                timeout=8,
            )
            if resp.status_code == 200:
                return resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            last_err = f"{model_name} -> {resp.status_code}: {resp.text[:120]}"
        except Exception as e:
            last_err = f"{model_name} -> {str(e)[:80]}"
    return f"Gemini API Error: {last_err}"


def ask_chief_ceo_brain(user_msg):
    cmd = user_msg.lower()
    nums = re.findall(r"\d+(?:\.\d+)?", cmd)
    action_notes = []

    if "target" in cmd and nums:
        new_t = float(nums[0])
        STATE["target_floor"] = new_t
        action_notes.append(f"Target Floor updated to ${new_t:.2f}")
    if "aggressive" in cmd or "sprint" in cmd:
        STATE["ceo_mode"] = "AGGRESSIVE_SPRINT"
        action_notes.append("CEO Mode set to AGGRESSIVE_SPRINT")
    elif "conservative" in cmd or "safe mode" in cmd:
        STATE["ceo_mode"] = "SPRINT_COMPOUND"
        action_notes.append("CEO Mode set to SPRINT_COMPOUND")
    if "pause" in cmd or "trading band" in cmd:
        STATE["status"] = "PAUSED"
        action_notes.append("System status set to PAUSED")
    elif "resume" in cmd or "trading chalu" in cmd:
        STATE["status"] = "ACTIVE"
        action_notes.append("System status set to ACTIVE")

    live_context = {
        "system_status": STATE["status"],
        "ceo_mode": STATE["ceo_mode"],
        "account": "Stark7200",
        "proxy_wallet": PROXY_WALLET,
        "free_cash_balance_usd": STATE["treasury_pusd"],
        "in_trades_portfolio_value_usd": STATE["portfolio_value_usd"],
        "target_floor_usd": STATE["target_floor"],
        "active_positions": STATE["active_positions"],
        "closed_trades": STATE["closed_trades"][:5],
        "recent_system_logs": STATE["logs"][:6],
        "actions_executed_just_now": action_notes,
    }

    system_prompt = (
        "You are CHIEF, the autonomous AI CEO of Stark AI Weather Hedge Fund on Polymarket. "
        "The user is your Boss (Owner). Reply concisely in direct, natural Hinglish using exact live numbers from `LIVE_TELEMETRY`."
    )

    history = []
    for m in STATE["ceo_chat"][-4:]:
        role = "user" if m["role"] == "owner" else "model"
        history.append({"role": role, "parts": [{"text": m["text"]}]})
    history.append(
        {
            "role": "user",
            "parts": [{"text": f"LIVE_TELEMETRY:\n{json.dumps(live_context)}\n\nBOSS_MESSAGE: {user_msg}"}],
        }
    )
    return call_gemini_brain(system_prompt, history, max_tokens=300)


def agent_scan_weather_markets():
    add_log("SCAN", "Crawling Polymarket Gamma API for weather & temperature brackets...")
    markets = []
    seen_ids = set()
    urls = [
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=weather&limit=60",
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=temperature&limit=60",
        "https://gamma-api.polymarket.com/events?active=true&closed=false&tag_slug=weather&limit=40",
    ]
    for url in urls:
        try:
            resp = requests.get(url, headers=BROWSER_HEADERS, timeout=8)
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
    add_log("METAR", "Fetching live AviationWeather METAR & Open-Meteo feeds...")
    icaos = ",".join(s["icao"] for s in AIRPORT_STATIONS)
    try:
        m_resp = requests.get(
            f"https://aviationweather.gov/api/data/metar?ids={icaos}&format=json", timeout=6
        )
        if m_resp.status_code == 200:
            for obs in m_resp.json():
                icao = obs.get("icaoId", "")
                temp = obs.get("temp")
                if icao and temp is not None:
                    STATE["metar_snapshot"][icao] = f"{temp}°C"
    except Exception:
        pass

    for st in AIRPORT_STATIONS:
        try:
            url = (
                f"https://api.open-meteo.com/v1/forecast?latitude={st['lat']}&longitude={st['lon']}"
                f"&daily=temperature_2m_max&models=ecmwf_ifs025,gfs_seamless,icon_seamless"
                f"&timezone=auto&forecast_days=3"
            )
            r = requests.get(url, timeout=6).json().get("daily", {})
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
                    "confidence": agreement,
                }
        except Exception:
            continue


def evaluate_weather_edge(question, yes_price):
    add_log("MODELS", f"Evaluating model consensus for: {question[:36]}...")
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
    add_log("RISK", f"Checking EV +{ev}x & Conf {int(ai_conf*100)}% against safety rules...")
    min_conf_req = STATE["min_confidence"]
    min_ev_req = STATE["min_ev"]
    if ai_conf < min_conf_req:
        return False, 0.0, f"Conf {int(ai_conf*100)}% < {int(min_conf_req*100)}%"
    if ev < min_ev_req:
        return False, 0.0, f"EV +{ev}x < +{min_ev_req}x"

    add_log("SIZE", "Calculating Kelly-sprint position stake...")
    bal = STATE["treasury_pusd"]
    tgt = STATE["target_floor"]
    if bal >= tgt:
        STATE["vault_locked"] = True

    min_order_cost = round(5.0 * yes_price, 2)
    if STATE["vault_locked"]:
        surplus = round(max(0.0, bal - tgt), 2)
        if surplus < 0.50:
            return False, 0.0, "Vault-Lock active: surplus < $0.50"
        stake = min(15.0, round(surplus * 0.35, 2))
    else:
        pct = 0.25 if STATE["ceo_mode"] == "AGGRESSIVE_SPRINT" else 0.15
        stake = max(min_order_cost, round(bal * pct, 2))
        stake = min(stake, round(bal * 0.90, 2), 6.0)

    if bal < min_order_cost or stake < min_order_cost:
        return False, 0.0, f"Bal ${bal:.2f} < 5-share min ${min_order_cost:.2f}"
    return True, stake, "Approved"


def stark_ai_worker():
    time.sleep(2)
    add_log("CHIEF", "Stark AI v10.9 (CLOB Signature Fix + Excel Grid + Animated Core) started.")
    init_direct_clob()
    sync_stark7200_portfolio()
    add_log("CHIEF", f"Portfolio Sync: {STATE['diagnostic_note']}")
    bought_tokens = {p["token_id"] for p in STATE["active_positions"]}
    last_weather_sync = 0

    while True:
        if STATE["status"] == "ACTIVE":
            try:
                sync_stark7200_portfolio()

                if time.time() - last_weather_sync > 600:
                    agent_update_models_and_metar()
                    last_weather_sync = time.time()

                weather_markets = agent_scan_weather_markets()
                candidates = 0
                if (
                    clob_direct is not None
                    and LIVE_TRADING
                    and len(STATE["active_positions"]) < 5
                    and STATE["treasury_pusd"] >= 0.50
                ):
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
                            add_log(
                                "FILLS",
                                f"BUY {shares} shares @ ${yes_price:.2f} | {city_tag} | EV +{ev}x | {question[:34]}",
                            )
                            res = send_polymarket_limit_order(token_yes, "BUY", yes_price, shares)
                            bought_tokens.add(token_yes)
                            add_log("FILLS", f"ORDER PLACED: {str(res)[:65]}")
                            break

                add_log(
                    "CHIEF",
                    f"Cycle: {len(weather_markets)} weather ({candidates} in band) | Cash: ${STATE['treasury_pusd']:.2f} | Trades: ${STATE['portfolio_value_usd']:.2f}",
                )
            except Exception as e:
                add_log("RISK", f"Cycle error: {str(e)[:140]}")

        time.sleep(25)


DASHBOARD_HTML = """
<!DOCTYPE html>
<html>
<head>
  <title>STARK AI v10.9 — Self-Evolving 6-Agent Weather Desk</title>
  <style>
    body { background:#030712; color:#e2e8f0; font-family:'Courier New', monospace; margin:0; padding:16px; }
    .topbar { display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #1e293b; padding-bottom:12px; flex-wrap:wrap; gap:10px; }
    .badge { background:#064e3b; color:#34d399; padding:4px 10px; border-radius:4px; font-weight:bold; }
    .kpis { display:grid; grid-template-columns: repeat(4, 1fr); gap:12px; margin-top:14px; }
    .kpi { background:linear-gradient(145deg,#091020,#0f172a); border:1px solid #1e293b; border-left:3px solid #38bdf8; border-radius:6px; padding:10px 14px; }
    .kpi small { color:#94a3b8; font-size:11px; display:block; }
    .kpi strong { font-size:17px; color:#f8fafc; }
    .diag-bar { background:#0f172a; border:1px solid #334155; color:#fde68a; padding:7px 12px; border-radius:6px; font-size:11.5px; margin-top:10px; word-break:break-all; }
    .main-grid { display:grid; grid-template-columns: 1fr 1.6fr 1fr; gap:14px; margin-top:14px; }
    .card { background:#091020; border:1px solid #1e293b; border-radius:8px; padding:14px; }
    h3 { margin-top:0; color:#38bdf8; font-size:12px; letter-spacing:1.1px; border-bottom:1px solid #1e293b; padding-bottom:7px; text-transform:uppercase; }

    /* EXCEL-STYLE SPREADSHEET TABLE */
    .excel-wrap { overflow-x:auto; border:1px solid #334155; border-radius:4px; background:#050b16; }
    .excel-table { width:100%; border-collapse:collapse; font-family:'Segoe UI', Tahoma, sans-serif; font-size:12px; }
    .excel-table thead th {
      background:#162238; color:#93c5fd; font-weight:700; font-size:11px;
      text-transform:uppercase; letter-spacing:0.5px; padding:8px 10px;
      border:1px solid #334155; white-space:nowrap;
    }
    .excel-table tbody td {
      padding:7px 10px; border:1px solid #263349; color:#e2e8f0; vertical-align:middle;
    }
    .excel-table tbody tr:nth-child(even) { background:#0a1324; }
    .excel-table tbody tr:hover { background:#13233f; }
    .num { text-align:right; font-family:'Courier New', monospace; font-weight:600; white-space:nowrap; }
    .pos { color:#34d399; font-weight:bold; }
    .neg { color:#f87171; font-weight:bold; }
    .pill-open { background:#064e3b; color:#34d399; padding:3px 7px; border-radius:3px; font-size:10px; font-weight:bold; white-space:nowrap; }
    .pill-closed { background:#1e293b; color:#cbd5e1; padding:3px 7px; border-radius:3px; font-size:10px; font-weight:bold; white-space:nowrap; }

    /* 6-AGENT NEURAL ANIMATIONS */
    @keyframes dashFlow {
      to { stroke-dashoffset: -24; }
    }
    @keyframes corePulse {
      0%, 100% { transform: scale(1); filter: drop-shadow(0 0 4px rgba(56,189,248,0.4)); }
      50% { transform: scale(1.06); filter: drop-shadow(0 0 12px rgba(52,211,153,0.9)); }
    }
    @keyframes ringRotate {
      from { transform: rotate(0deg); }
      to { transform: rotate(360deg); }
    }
    .neural-line {
      stroke-dasharray: 6 6;
      animation: dashFlow 1.2s linear infinite;
      opacity: 0.55;
    }
    .neural-line.active-beam {
      stroke-width: 3.2;
      opacity: 1;
      animation: dashFlow 0.55s linear infinite;
      filter: drop-shadow(0 0 6px currentColor);
    }
    .agent-node {
      transform-box: fill-box;
      transform-origin: center;
      transition: all 0.3s ease;
    }
    .agent-node.node-active {
      animation: corePulse 1.3s ease-in-out infinite;
    }
    .orbit-ring {
      transform-box: fill-box;
      transform-origin: center;
      animation: ringRotate 18s linear infinite;
    }

    button { background:#0284c7; color:white; border:none; padding:7px 11px; border-radius:4px; cursor:pointer; font-family:inherit; font-weight:bold; font-size:12px; }
    .logbox { height:165px; overflow-y:auto; font-size:11px; line-height:1.45; color:#94a3b8; background:#040812; padding:8px; border-radius:4px; border:1px solid #1e293b; }
    .chatbox { height:380px; overflow-y:auto; display:flex; flex-direction:column; gap:8px; margin-bottom:10px; }
    .msg-owner { background:#1e293b; color:#f8fafc; padding:8px 10px; border-radius:6px; align-self:flex-end; max-width:85%; font-size:12px; }
    .msg-ceo { background:#0c4a6e; color:#e0f2fe; padding:8px 10px; border-radius:6px; align-self:flex-start; max-width:90%; font-size:12px; border-left:3px solid #38bdf8; white-space:pre-wrap; }
    .chat-input { display:flex; gap:6px; }
    .chat-input input { flex:1; background:#040812; border:1px solid #334155; color:#f8fafc; padding:8px; border-radius:4px; font-family:inherit; font-size:12px; }
  </style>
</head>
<body>
  <div class="topbar">
    <div><strong>⚡ STARK AI // SELF-EVOLVING 6-AGENT DESK v10.9</strong> &nbsp;<span class="badge" id="status">LIVE</span></div>
    <div>
      <button onclick="window.location='/download_tax'">📊 Auto-Tax Excel (.xlsx)</button>
    </div>
  </div>

  <div class="diag-bar" id="diagBar">🔍 Wallet & API Diagnostic: Loading...</div>

  <div class="kpis">
    <div class="kpi"><small>FREE CASH + IN-TRADES VALUE</small><strong id="treasury">Syncing...</strong></div>
    <div class="kpi"><small>OWNER TARGET FLOOR</small><strong id="targetFloor">$200.00</strong></div>
    <div class="kpi"><small>VAULT LOCKED</small><strong id="vault">$0.00</strong></div>
    <div class="kpi"><small>RISK RULES</small><strong id="riskRules" style="color:#34d399; font-size:13px;">Conf >=68% | Max $0.42</strong></div>
  </div>

  <div class="main-grid">
    <div class="card">
      <h3>⬡ 6-AGENT NEURAL CORE</h3>
      <svg viewBox="0 0 320 310" width="100%" height="265">
        <circle class="orbit-ring" cx="160" cy="155" r="126" fill="none" stroke="#1e293b" stroke-width="1" stroke-dasharray="4 8"/>
        <polygon points="160,25 272,90 272,220 160,285 48,220 48,90" fill="none" stroke="#1e293b" stroke-width="1.5"/>
        <line id="beam-SCAN" class="neural-line" x1="160" y1="45" x2="160" y2="155" stroke="#38bdf8" stroke-width="2"/>
        <line id="beam-MODELS" class="neural-line" x1="255" y1="100" x2="160" y2="155" stroke="#a855f7" stroke-width="2"/>
        <line id="beam-RISK" class="neural-line" x1="255" y1="210" x2="160" y2="155" stroke="#ef4444" stroke-width="2"/>
        <line id="beam-FILLS" class="neural-line" x1="160" y1="265" x2="160" y2="155" stroke="#22c55e" stroke-width="2"/>
        <line id="beam-SIZE" class="neural-line" x1="65" y1="210" x2="160" y2="155" stroke="#10b981" stroke-width="2"/>
        <line id="beam-METAR" class="neural-line" x1="65" y1="100" x2="160" y2="155" stroke="#f59e0b" stroke-width="2"/>

        <g id="node-SCAN" class="agent-node"><polygon points="160,19 183,32 183,58 160,71 137,58 137,32" fill="#071324" stroke="#38bdf8" stroke-width="2"/><text x="160" y="48" fill="#38bdf8" font-size="9.5" text-anchor="middle" font-weight="bold">SCAN</text></g>
        <g id="node-MODELS" class="agent-node"><polygon points="255,74 278,87 278,113 255,126 232,113 232,87" fill="#071324" stroke="#a855f7" stroke-width="2"/><text x="255" y="103" fill="#a855f7" font-size="9" text-anchor="middle" font-weight="bold">MODELS</text></g>
        <g id="node-RISK" class="agent-node"><polygon points="255,184 278,197 278,223 255,236 232,223 232,197" fill="#071324" stroke="#ef4444" stroke-width="2"/><text x="255" y="213" fill="#ef4444" font-size="9.5" text-anchor="middle" font-weight="bold">RISK</text></g>
        <g id="node-FILLS" class="agent-node"><polygon points="160,239 183,252 183,278 160,291 137,278 137,252" fill="#071324" stroke="#22c55e" stroke-width="2"/><text x="160" y="268" fill="#22c55e" font-size="9.5" text-anchor="middle" font-weight="bold">FILLS</text></g>
        <g id="node-SIZE" class="agent-node"><polygon points="65,184 88,197 88,223 65,236 42,223 42,197" fill="#071324" stroke="#10b981" stroke-width="2"/><text x="65" y="213" fill="#10b981" font-size="9.5" text-anchor="middle" font-weight="bold">SIZE</text></g>
        <g id="node-METAR" class="agent-node"><polygon points="65,74 88,87 88,113 65,126 42,113 42,87" fill="#071324" stroke="#f59e0b" stroke-width="2"/><text x="65" y="103" fill="#f59e0b" font-size="9" text-anchor="middle" font-weight="bold">METAR</text></g>
        <g id="node-CHIEF" class="agent-node node-active"><polygon points="160,115 195,135 195,175 160,195 125,175 125,135" fill="#111827" stroke="#f8fafc" stroke-width="2.5"/><text x="160" y="152" fill="#f8fafc" font-size="11" text-anchor="middle" font-weight="bold">CHIEF</text><text x="160" y="165" fill="#34d399" font-size="8.5" text-anchor="middle">CEO CORE</text></g>
      </svg>
      <div style="font-size:11px; color:#94a3b8; text-align:center; background:#040812; padding:6px; border-radius:4px; border:1px solid #1e293b;">
        ACTIVE MODULE: <strong id="activeAgentLabel" style="color:#34d399;">CHIEF</strong>
      </div>
    </div>

    <div class="card">
      <h3>🟢 LIVE OPEN POSITIONS & ORDERS (<span id="openCount">0</span>)</h3>
      <div class="excel-wrap">
        <table class="excel-table">
          <thead>
            <tr>
              <th>Status</th>
              <th>Market</th>
              <th style="text-align:right;">Shares</th>
              <th style="text-align:right;">Entry</th>
              <th style="text-align:right;">Now</th>
              <th style="text-align:right;">Value</th>
              <th style="text-align:right;">TP</th>
              <th style="text-align:right;">Live PnL</th>
            </tr>
          </thead>
          <tbody id="activeTable"><tr><td colspan="8">Syncing...</td></tr></tbody>
        </table>
      </div>

      <h3 style="margin-top:16px;">✅ CLOSED TRADES LEDGER (<span id="closedCount">0</span>)</h3>
      <div class="excel-wrap">
        <table class="excel-table">
          <thead>
            <tr>
              <th>Status</th>
              <th>Market</th>
              <th style="text-align:right;">Entry</th>
              <th style="text-align:right;">Exit</th>
              <th style="text-align:right;">Stake</th>
              <th style="text-align:right;">Realized PnL</th>
            </tr>
          </thead>
          <tbody id="closedTable"><tr><td colspan="6">No closed trades yet.</td></tr></tbody>
        </table>
      </div>

      <h3 style="margin-top:16px;">🖥️ LIVE NEURAL TERMINAL STREAM</h3>
      <div class="logbox" id="logs"></div>
    </div>

    <div class="card">
      <h3>👔 OWNER ↔ CHIEF CEO STRATEGY DESK</h3>
      <div class="chatbox" id="chatbox"></div>
      <div class="chat-input">
        <input type="text" id="ceoInput" placeholder="CHIEF CEO se baat karein..." onkeydown="if(event.key==='Enter') sendCeoCmd()" />
        <button id="sendBtn" onclick="sendCeoCmd()">Send</button>
      </div>
    </div>
  </div>

<script>
let lastChatLen = 0;
const AGENTS = ['SCAN', 'MODELS', 'RISK', 'FILLS', 'SIZE', 'METAR', 'CHIEF'];
let visualCycleIdx = 0;

function highlightAgentVisual(activeName) {
  AGENTS.forEach(a => {
    const node = document.getElementById('node-' + a);
    const beam = document.getElementById('beam-' + a);
    if (node) {
      if (a === activeName || a === 'CHIEF') node.classList.add('node-active');
      else node.classList.remove('node-active');
    }
    if (beam) {
      if (a === activeName) beam.classList.add('active-beam');
      else beam.classList.remove('active-beam');
    }
  });
}

// Smooth visual neural pulse across the 6 agents between backend polls
setInterval(() => {
  const pulseAgent = AGENTS[visualCycleIdx % AGENTS.length];
  visualCycleIdx++;
  highlightAgentVisual(pulseAgent);
}, 1400);

async function refresh() {
  const res = await fetch('/api/state');
  const d = await res.json();
  document.getElementById('status').innerText = d.status;
  document.getElementById('diagBar').innerText = '🔍 ' + d.diagnostic_note;
  document.getElementById('treasury').innerText = `$${d.treasury_pusd.toFixed(2)} Cash | $${d.portfolio_value_usd.toFixed(2)} Trades`;
  document.getElementById('targetFloor').innerText = '$' + d.target_floor.toFixed(2);
  document.getElementById('vault').innerText = '$' + d.vault_locked_pusd.toFixed(2);
  document.getElementById('activeAgentLabel').innerText = d.active_agent;
  highlightAgentVisual(d.active_agent);

  document.getElementById('openCount').innerText = d.active_positions.length;
  document.getElementById('closedCount').innerText = d.closed_trades.length;

  const ab = document.getElementById('activeTable');
  ab.innerHTML = d.active_positions.length ? d.active_positions.map(p => `
    <tr>
      <td><span class="pill-open">${p.status_tag || 'OPEN'}</span></td>
      <td>${p.market}</td>
      <td class="num">${(p.shares || 0).toFixed(1)}</td>
      <td class="num">$${p.entry_price.toFixed(2)}</td>
      <td class="num">$${p.current_price.toFixed(2)}</td>
      <td class="num">$${(p.value || p.stake || 0).toFixed(2)}</td>
      <td class="num">$${p.target.toFixed(2)}</td>
      <td class="num ${p.unrealized_pnl >= 0 ? 'pos' : 'neg'}">${p.unrealized_pnl >= 0 ? '+' : ''}$${p.unrealized_pnl.toFixed(2)}</td>
    </tr>`).join('') : '<tr><td colspan="8" style="text-align:center; color:#94a3b8;">Scanning weather markets for qualifying entry...</td></tr>';

  const cb = document.getElementById('closedTable');
  cb.innerHTML = d.closed_trades.length ? d.closed_trades.map(t => `
    <tr>
      <td><span class="pill-closed">CLOSED</span></td>
      <td>${t.market}</td>
      <td class="num">$${t.entry.toFixed(2)}</td>
      <td class="num">$${t.exit.toFixed(2)}</td>
      <td class="num">$${t.stake.toFixed(2)}</td>
      <td class="num ${t.pnl >= 0 ? 'pos' : 'neg'}">${t.pnl >= 0 ? '+' : ''}$${t.pnl.toFixed(2)}</td>
    </tr>`).join('') : '<tr><td colspan="6" style="text-align:center; color:#94a3b8;">No closed trades yet.</td></tr>';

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
  const chatEl = document.getElementById('chatbox');
  const text = inp.value.trim();
  if (!text) return;

  inp.value = '';
  btn.disabled = true;
  btn.innerText = '...';

  chatEl.innerHTML += `<div class="msg-owner">${text}</div><div class="msg-ceo" id="tempThinking">⚡ CHIEF analyzing...</div>`;
  chatEl.scrollTop = chatEl.scrollHeight;

  try {
    await fetch('/api/ceo_chat', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({message: text})
    });
    lastChatLen = 0;
    await refresh();
  } finally {
    btn.disabled = false;
    btn.innerText = 'Send';
  }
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


@app.route("/download_tax")
def download_tax():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Trade_Ledger"
    ws.append(
        [
            "Timestamp",
            "Market",
            "Entry",
            "Exit",
            "Stake (pUSD)",
            "PnL (pUSD)",
            "PnL (INR @93)",
            "Sec 115BBH Tax (31.2% INR)",
        ]
    )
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
