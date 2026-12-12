import os
import re
import json
import time
import math
import signal
import atexit
import inspect
import threading
from datetime import datetime, timezone, timedelta
from io import BytesIO

import requests
import openpyxl
from flask import Flask, jsonify, request, send_file, render_template_string

app = Flask(__name__)

# --- ENVIRONMENT VARIABLES & WALLET CONFIG (STARK-EOA) ---
DEFAULT_DEPOSIT_WALLET = "0x28BF94DD1875e512C3CFcafEC04D65AB867398FD"
POLY_FUNDER_ADDRESS = os.getenv("POLY_FUNDER_ADDRESS", DEFAULT_DEPOSIT_WALLET).strip()
PROXY_WALLET = POLY_FUNDER_ADDRESS
POLY_PRIVATE_KEY = os.getenv("POLY_PRIVATE_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
LIVE_TRADING_ENV = os.getenv("LIVE_TRADING", "false").lower() == "true"
VERIFIED_ACCOUNT_DEPOSIT_USD = float(os.getenv("VERIFIED_ACCOUNT_DEPOSIT_USD", "46.60"))
POLY_EXECUTION_MODE = os.getenv("POLY_EXECUTION_MODE", "deposit_wallet").strip().lower()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/131.0.0.0 Safari/137.36",
    "Accept": "application/json",
    "Origin": "https://polymarket.com",
    "Referer": "https://polymarket.com/",
}

POLYGON_RPCS = [
    "https://polygon-bor-rpc.publicnode.com",
    "https://1rpc.io/matic",
    "https://polygon.llamarpc.com",
    "https://polygon-rpc.com",
]

PUSD_TOKEN = "0xC011a7E12a19f7B1f670d46F03B03f3342E82DFB"
USDC_E_TOKEN = "0x2791Bca1f2de4661ED88A30C99A7a9449Aa84174"
USDC_NATIVE_TOKEN = "0x3c499c542cEF5E3811e1192ce70d8cC03d5c3359"

COLLATERAL_CONTRACTS = [
    ("pUSD", PUSD_TOKEN),
    ("USDC.e", USDC_E_TOKEN),
    ("USDC", USDC_NATIVE_TOKEN),
]

EXCHANGE_SPENDERS = [
    "0x4bFb41d5B3570DeFd03C39a9A4D8dE6Bd8B8982E",
    "0xC5d563A36AE78145C45a50134d48A1215220f80a",
    "0xd91E80cF2E7be2e162c6513ceD06f1dD0dA35296",
]

ERC20_ABI = [
    {
        "constant": True,
        "inputs": [{"name": "_owner", "type": "address"}],
        "name": "balanceOf",
        "outputs": [{"name": "balance", "type": "uint256"}],
        "type": "function",
    },
    {
        "constant": True,
        "inputs": [
            {"name": "_owner", "type": "address"},
            {"name": "_spender", "type": "address"},
        ],
        "name": "allowance",
        "outputs": [{"name": "remaining", "type": "uint256"}],
        "type": "function",
    },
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
    {"city": "Helsinki", "icao": "EFHK", "lat": 60.3172, "lon": 24.9633},
    {"city": "Munich", "icao": "EDDM", "lat": 48.3538, "lon": 11.7861},
    {"city": "Paris", "icao": "LFPG", "lat": 49.0097, "lon": 2.5479},
]

CITY_ALIASES = {
    "london": ("london",),
    "new york": ("new york", "nyc"),
    "chicago": ("chicago",),
    "tokyo": ("tokyo",),
    "seoul": ("seoul",),
    "dallas": ("dallas",),
    "miami": ("miami",),
    "helsinki": ("helsinki",),
    "munich": ("munich",),
    "paris": ("paris",),
    "seattle": ("seattle",),
    "philadelphia": ("philadelphia",),
}

STATE = {
    "status": "ACTIVE",
    "active_agent": "CHIEF",
    "ceo_mode": "RECOVERY_PRESERVE",
    "live_trading_active": False,
    "treasury_pusd": 0.00,
    "available_to_withdraw_usd": 0.00,
    "locked_orders_usd": 0.00,
    "portfolio_value_usd": 0.00,
    "total_equity_usd": 0.00,
    "remaining_to_goal_usd": 200.00,
    "goal_progress_pct": 0.0,
    "unrealized_pnl_total": 0.00,
    "capital_flow": {
        "cash_ratio_pct": 0.0,
        "exposure_pct": 0.0,
        "max_exposure_pct": 65.0,
        "flow_state": "BALANCED",
    },
    "opportunity_guard": {
        "min_day_opportunities": 1,
        "min_edge_score": 1.15,
        "max_exposure_pct": 65.0,
        "max_same_city_positions": 1,
        "last_decision": "INITIALIZING",
    },
    "usdc_e_bal": 0.00,
    "usdc_native_bal": 0.00,
    "clob_bal": 0.00,
    "balance_synced": False,
    "last_sync_utc": "Never",
    "vault_locked_pusd": 0.00,
    "target_floor": 200.00,
    "vault_locked": False,
    "target_archived_at": "",
    "surplus_usd": 0.00,
    "compounding_milestones_usd": [200.0, 2000.0, 5000.0],
    "active_milestone_usd": 200.0,
    "next_beyond_milestone_usd": 2000.0,
    "achieved_milestones_usd": [],
    "deadline_utc": "",
    "deadline_label": "Not Set",
    "deadline_plan": {
        "has_deadline": False,
        "gap_usd": 200.00,
        "hours_left": None,
        "days_left": None,
        "req_per_day_usd": None,
        "req_per_hour_usd": None,
        "urgency": "RECOVERY_PRESERVE",
        "recommended_mode": "RECOVERY_PRESERVE",
    },
    "min_confidence": 0.70,
    "min_ev": 1.00,
    "min_entry_price": 0.05,
    "max_entry_price": 0.48,
    "auto_tp_price": 0.72,
    "max_open_positions": 5,
    "max_orders_per_cycle": 2,
    "cycle_sleep_sec": 6,
    "proxy_wallet": PROXY_WALLET,
    "signer_wallet": "",
    "clob_mode": "init",
    "health_check": {"ok": False, "errors": ["Initializing..."]},
    "diagnostic_note": "Connecting Stark-EOA desk...",
    "pending_sell_targets": [],
    "order_alerts": [],
    "live_activity_feed": [],
    "session_orders": [],
    "metar_snapshot": {},
    "model_consensus": {},
    "news_signals": {},
    "active_positions": [],
    "closed_trades": [],
    "reviewed_loss_keys": [],
    "reviewed_win_keys": [],
    "blocked_markets": [],
    "lessons_learned": [],
    "logs": [],
    "ceo_chat": [
        {
            "role": "ceo",
            "text": "Boss, Stark-EOA desk fee-aware exits, stronger model+METAR+news research, dynamic confidence/TP, aur capital-recovery compounding ke saath active hai."
        }
    ],
}

clob_direct = None
active_sig_type = 3
clob_sdk_ver = "none"
token_title_cache = {}
order_lock = threading.Lock()
sync_lock = threading.RLock()
last_closed_sync = 0.0
_last_orders_err = {"msg": "", "ts": 0.0}
position_peak_price = {}
position_prev_price = {}
partial_booked_tokens = set()
sell_cooldown_until = {}
_last_host_alert_ts = 0.0
_shutdown_notified = False


def utc_now_str():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def calculate_dynamic_tp(entry_price, confidence=0.72, movement_boost=False):
    """Trade-specific dynamic target price scaled by entry, conviction, and upward movement."""
    ep = float(entry_price or 0.0)
    if ep <= 0.0:
        return round(float(STATE.get("auto_tp_price", 0.72) or 0.72), 2)
    mult = 1.75 + (0.20 if float(confidence or 0.72) >= 0.78 else 0.0) + (0.15 if movement_boost else 0.0)
    add_step = 0.14 if movement_boost else 0.11
    dyn = max(ep * mult, ep + add_step)
    return round(min(0.85, max(0.08, dyn)), 2)


def is_in_drawdown_recovery(eq=None):
    """True when equity is more than 15% below verified deposit baseline."""
    if VERIFIED_ACCOUNT_DEPOSIT_USD <= 0:
        return False
    cur_eq = float(STATE.get("total_equity_usd", 0.0) if eq is None else eq)
    if cur_eq <= 0:
        return False
    return cur_eq < (VERIFIED_ACCOUNT_DEPOSIT_USD * 0.85)


def has_offsetting_winners():
    """True when active positions include positive unrealized gains helping offset temporary losses."""
    for p in STATE.get("active_positions", []):
        if p.get("status_tag") == "FILLED" and float(p.get("unrealized_pnl", 0.0) or 0.0) > 0.25:
            return True
    return False


def add_log(agent, msg):
    STATE["active_agent"] = agent
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    entry = f"[{ts}] [{agent}] {msg}"
    STATE["logs"].insert(0, entry)
    STATE["logs"] = STATE["logs"][:120]
    print(entry, flush=True)


def push_activity(badge, title, detail, persistent=False):
    ts = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
    item = {"time": ts, "badge": badge, "title": title, "detail": detail}
    if persistent:
        STATE["order_alerts"].insert(0, item)
        STATE["order_alerts"] = STATE["order_alerts"][:15]
    else:
        if badge == "LIVE SCAN" and STATE["live_activity_feed"] and STATE["live_activity_feed"][0].get("badge") == "LIVE SCAN":
            STATE["live_activity_feed"][0] = item
        else:
            STATE["live_activity_feed"].insert(0, item)
            STATE["live_activity_feed"] = STATE["live_activity_feed"][:25]


def extract_city_key(text):
    low = (text or "").lower()
    for canonical, aliases in CITY_ALIASES.items():
        if any(a in low for a in aliases):
            return canonical
    return ""


def count_city_exposure(city_key):
    if not city_key:
        return 0
    cnt = 0
    for p in STATE.get("active_positions", []):
        if extract_city_key(p.get("market", "")) == city_key:
            cnt += 1
    return cnt


def notify_boss_manual_close_needed(reason_detail, force=False):
    """Alert Boss via Dashboard and CEO chat when hosting stops or auto-close cannot execute."""
    global _last_host_alert_ts
    now = time.time()
    if not force and (now - _last_host_alert_ts) < 900:
        return
    _last_host_alert_ts = now

    open_filled = [p for p in STATE.get("active_positions", []) if p.get("status_tag") == "FILLED"]
    pos_summary = (
        ", ".join(f"{p['market'][:26]} ({p['shares']} sh @ ${p['current_price']:.2f}, PnL ${p['unrealized_pnl']:+.2f})" for p in open_filled[:4])
        if open_filled
        else "Currently no filled open positions"
    )
    alert_text = (
        f"Sir, main abhi automatic trade close nahi kar paa raha hoon ({reason_detail}). "
        f"Can you please check/close open trades on Polymarket so Aapka capital safe rahe? | Open: {pos_summary}"
    )

    add_log("CHIEF", f"BOSS ALERT: {alert_text[:180]}")
    push_activity("HOSTING / EXIT ALERT", "Sir, Automatic Close Unavailable — Manual Review Needed", alert_text, persistent=True)
    STATE["ceo_chat"].append({"role": "ceo", "text": alert_text})

    if TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID:
        try:
            requests.post(
                f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
                json={"chat_id": TELEGRAM_CHAT_ID, "text": f"🚨 STARK-EOA CEO ALERT:\n{alert_text}"},
                timeout=4,
            )
        except Exception:
            pass


def _handle_container_shutdown(signum=None, frame=None):
    global _shutdown_notified
    if _shutdown_notified:
        return
    _shutdown_notified = True
    notify_boss_manual_close_needed(
        "Cloud hosting instance stop/restart ho rahi hai (subscription/credit check karein)",
        force=True,
    )


try:
    signal.signal(signal.SIGTERM, _handle_container_shutdown)
    signal.signal(signal.SIGINT, _handle_container_shutdown)
except Exception:
    pass
atexit.register(_handle_container_shutdown)


def fetch_live_token_price(token_id, fallback_price):
    if not token_id:
        return round(float(fallback_price or 0.0), 4)
    try:
        r_mid = requests.get(
            f"https://clob.polymarket.com/midpoint?token_id={token_id}",
            headers=BROWSER_HEADERS,
            timeout=2.5,
        )
        if r_mid.status_code == 200:
            js = r_mid.json()
            for k in ("mid", "midpoint", "price"):
                if js.get(k) is not None and float(js.get(k) or 0) > 0:
                    return round(float(js[k]), 4)
    except Exception:
        pass

    try:
        r_lt = requests.get(
            f"https://clob.polymarket.com/last-trade-price?token_id={token_id}",
            headers=BROWSER_HEADERS,
            timeout=2.5,
        )
        if r_lt.status_code == 200:
            js = r_lt.json()
            if js.get("price") is not None and float(js["price"] or 0) > 0:
                return round(float(js["price"]), 4)
    except Exception:
        pass

    return round(float(fallback_price or 0.0), 4)


def update_capital_flow_metrics(cash_usd, positions_val, total_eq):
    if total_eq > 0:
        cash_pct = round((cash_usd / total_eq) * 100.0, 1)
        exp_pct = round((positions_val / total_eq) * 100.0, 1)
    else:
        cash_pct = 0.0
        exp_pct = 0.0

    max_exp = float(STATE["opportunity_guard"].get("max_exposure_pct", 65.0) or 65.0)
    if exp_pct >= max_exp:
        flow_state = "HIGH_EXPOSURE"
    elif cash_usd < 1.0:
        flow_state = "LOW_CASH"
    else:
        flow_state = "HEALTHY_FLOW"

    STATE["capital_flow"] = {
        "cash_ratio_pct": cash_pct,
        "exposure_pct": exp_pct,
        "max_exposure_pct": max_exp,
        "flow_state": flow_state,
    }


def compute_compounding_milestone(eq):
    """Open-ended milestones: starts from floor/200/2000/5000 and scales infinitely beyond."""
    base_floor = float(STATE.get("target_floor", 200.00) or 200.00)
    seed_list = sorted({round(base_floor, 2), 200.0, 2000.0, 5000.0})
    chain = list(seed_list)
    step_mult = 2.0
    while chain[-1] <= max(eq, base_floor):
        nxt = round(chain[-1] * step_mult, 2)
        if nxt <= chain[-1]:
            nxt = round(chain[-1] + 5000.0, 2)
        chain.append(nxt)
        if len(chain) > 25:
            break

    achieved = [m for m in chain if eq >= m and m > 0]
    next_m = next((m for m in chain if m > eq), round(max(eq, 5000.0) * 2.0, 2))
    active_m = next((m for m in chain if m >= base_floor and eq < m), next_m)

    STATE["compounding_milestones_usd"] = chain[:8]
    STATE["achieved_milestones_usd"] = achieved
    STATE["active_milestone_usd"] = active_m
    STATE["next_beyond_milestone_usd"] = next_m
    return active_m, next_m, achieved


def compute_deadline_plan():
    now = datetime.now(timezone.utc)
    tgt = float(STATE.get("target_floor", 200.00) or 200.00)
    eq = float(STATE.get("total_equity_usd", 0.0) or 0.0)
    drawdown_mode = is_in_drawdown_recovery(eq)
    active_m, next_m, achieved = compute_compounding_milestone(eq)

    goal_ref = active_m if eq < tgt else next_m
    gap = round(max(0.0, goal_ref - eq), 2)
    prog_pct = round(min(100.0, (eq / goal_ref) * 100.0), 1) if goal_ref > 0 else 100.0
    STATE["remaining_to_goal_usd"] = gap
    STATE["goal_progress_pct"] = prog_pct

    dl_str = STATE.get("deadline_utc", "")
    if not dl_str:
        rec_mode = "RECOVERY_PRESERVE" if drawdown_mode else ("AGGRESSIVE_SPRINT" if eq >= tgt else "SPRINT_COMPOUND")
        plan = {
            "has_deadline": False,
            "gap_usd": gap,
            "active_milestone_usd": goal_ref,
            "next_beyond_milestone_usd": next_m,
            "achieved_milestones_count": len(achieved),
            "hours_left": None,
            "days_left": None,
            "req_per_day_usd": None,
            "req_per_hour_usd": None,
            "urgency": "RECOVERY_PRESERVE" if drawdown_mode else ("COMPOUND_BEYOND_TARGET" if eq >= tgt else "ALWAYS_ON_24_7"),
            "recommended_mode": rec_mode,
        }
        STATE["deadline_plan"] = plan
        return plan

    try:
        dl_dt = datetime.fromisoformat(dl_str)
        if dl_dt.tzinfo is None:
            dl_dt = dl_dt.replace(tzinfo=timezone.utc)
        secs_left = max(0.0, (dl_dt - now).total_seconds())
        hours_left = round(secs_left / 3600.0, 2)
        days_left = round(secs_left / 86400.0, 2)

        if eq >= tgt:
            urgency = "TARGET_ACHIEVED_COMPOUNDING"
            req_day = 0.0
            req_hr = 0.0
            rec_mode = "AGGRESSIVE_SPRINT"
        elif drawdown_mode:
            req_day = round(gap / max(days_left, 0.04), 2) if secs_left > 0 else gap
            req_hr = round(gap / max(hours_left, 1.0), 2) if secs_left > 0 else gap
            urgency = "RECOVERY_PRESERVE"
            rec_mode = "RECOVERY_PRESERVE"
        elif secs_left <= 0:
            urgency = "DEADLINE_PASSED_RECOVERY"
            req_day = gap
            req_hr = gap
            rec_mode = "SPRINT_COMPOUND"
        else:
            req_day = round(gap / max(days_left, 0.04), 2)
            req_hr = round(gap / max(hours_left, 1.0), 2)
            if hours_left <= 24 or req_day >= 50:
                urgency = "HIGH_SPRINT"
                rec_mode = "SPRINT_COMPOUND"
            elif hours_left <= 72 or req_day >= 20:
                urgency = "MODERATE_PACE"
                rec_mode = "SPRINT_COMPOUND"
            else:
                urgency = "STEADY_PACE"
                rec_mode = "SPRINT_COMPOUND"

        plan = {
            "has_deadline": True,
            "deadline_utc": dl_dt.strftime("%Y-%m-%d %H:%M UTC"),
            "gap_usd": gap,
            "active_milestone_usd": goal_ref,
            "next_beyond_milestone_usd": next_m,
            "achieved_milestones_count": len(achieved),
            "hours_left": hours_left,
            "days_left": days_left,
            "req_per_day_usd": req_day,
            "req_per_hour_usd": req_hr,
            "urgency": urgency,
            "recommended_mode": rec_mode,
        }
    except Exception:
        plan = {
            "has_deadline": False,
            "gap_usd": gap,
            "active_milestone_usd": goal_ref,
            "next_beyond_milestone_usd": next_m,
            "achieved_milestones_count": len(achieved),
            "hours_left": None,
            "days_left": None,
            "req_per_day_usd": None,
            "req_per_hour_usd": None,
            "urgency": "INVALID_DEADLINE",
            "recommended_mode": STATE.get("ceo_mode", "RECOVERY_PRESERVE"),
        }

    STATE["deadline_plan"] = plan
    return plan


def auto_adapt_rules_for_goal(explicit_edge_set=False, explicit_mode_set=False):
    """Adjust ceo_mode and safe min_edge_score based on drawdown state, target, and deadline pace."""
    plan = compute_deadline_plan()
    urgency = plan.get("urgency", "RECOVERY_PRESERVE")
    drawdown_mode = is_in_drawdown_recovery()
    notes = []

    if drawdown_mode and not explicit_mode_set:
        if STATE.get("ceo_mode") != "RECOVERY_PRESERVE":
            STATE["ceo_mode"] = "RECOVERY_PRESERVE"
            notes.append("ceo_mode -> RECOVERY_PRESERVE (drawdown guard)")
    elif not explicit_mode_set:
        rec_mode = plan.get("recommended_mode")
        if rec_mode and STATE.get("ceo_mode") != rec_mode:
            STATE["ceo_mode"] = rec_mode
            notes.append(f"ceo_mode -> {rec_mode}")

    if not explicit_edge_set:
        if drawdown_mode:
            target_edge = 1.25
        elif urgency in ("HIGH_SPRINT", "MODERATE_PACE"):
            target_edge = 1.05
        elif urgency in ("TARGET_ACHIEVED_COMPOUNDING", "COMPOUND_BEYOND_TARGET"):
            target_edge = 1.15
        else:
            target_edge = 1.15

        cur_edge = float(STATE["opportunity_guard"].get("min_edge_score", 1.15) or 1.15)
        if abs(cur_edge - target_edge) >= 0.01:
            STATE["opportunity_guard"]["min_edge_score"] = target_edge
            notes.append(f"min_edge_score -> {target_edge:.2f} ({urgency})")

    if notes:
        add_log("CHIEF", f"Auto-planned rules for target ${STATE['target_floor']:.2f}: " + ", ".join(notes))
    return notes


def parse_and_set_deadline(user_msg):
    low = user_msg.lower()
    if not any(k in low for k in ("deadline", "time limit", "days", "day", "hours", "hour", "hrs", "hr", "weeks", "week")):
        return None

    now = datetime.now(timezone.utc)

    iso_m = re.search(r"\b(202\d-\d{2}-\d{2})\b", low)
    if iso_m:
        try:
            dl_dt = datetime.strptime(iso_m.group(1), "%Y-%m-%d").replace(hour=23, minute=59, tzinfo=timezone.utc)
            STATE["deadline_utc"] = dl_dt.isoformat()
            STATE["deadline_label"] = dl_dt.strftime("%Y-%m-%d 23:59 UTC")
            plan = compute_deadline_plan()
            add_log("CHIEF", f"Deadline set to {STATE['deadline_label']} ({plan['days_left']}d left, need +${plan['req_per_day_usd']}/day).")
            return f"Deadline set to {STATE['deadline_label']}"
        except Exception:
            pass

    rel_m = re.search(r"(\d+(?:\.\d+)?)\s*(days?|day|hours?|hrs?|hr|weeks?|week)\b", low)
    if rel_m:
        val = float(rel_m.group(1))
        unit = rel_m.group(2)
        if unit.startswith("week"):
            delta = timedelta(weeks=val)
            lbl = f"{val:g} week(s)"
        elif unit.startswith("day"):
            delta = timedelta(days=val)
            lbl = f"{val:g} day(s)"
        else:
            delta = timedelta(hours=val)
            lbl = f"{val:g} hour(s)"

        dl_dt = now + delta
        STATE["deadline_utc"] = dl_dt.isoformat()
        STATE["deadline_label"] = f"{lbl} ({dl_dt.strftime('%m-%d %H:%M UTC')})"
        plan = compute_deadline_plan()
        add_log("CHIEF", f"Deadline set: {STATE['deadline_label']} | Gap: ${plan['gap_usd']:.2f} | Need ~${plan['req_per_day_usd']}/day.")
        return f"Deadline set to {STATE['deadline_label']}"

    return None


def get_signer_address():
    if not POLY_PRIVATE_KEY:
        return ""
    try:
        from eth_account import Account
        pk = POLY_PRIVATE_KEY if POLY_PRIVATE_KEY.startswith("0x") else "0x" + POLY_PRIVATE_KEY
        addr = Account.from_key(pk).address
        STATE["signer_wallet"] = addr
        return addr
    except Exception:
        return ""


def discover_deposit_wallet():
    global PROXY_WALLET
    if POLY_FUNDER_ADDRESS and POLY_FUNDER_ADDRESS.startswith("0x") and len(POLY_FUNDER_ADDRESS) == 42:
        PROXY_WALLET = POLY_FUNDER_ADDRESS
        STATE["proxy_wallet"] = PROXY_WALLET
        return PROXY_WALLET

    signer = get_signer_address()
    if signer:
        try:
            r = requests.get(
                f"https://gamma-api.polymarket.com/public-profile?address={signer}",
                headers=BROWSER_HEADERS,
                timeout=4,
            )
            if r.status_code == 200:
                pdata = r.json()
                for k in ("proxyWallet", "proxyAddress", "baseAddress"):
                    cand = pdata.get(k)
                    if isinstance(cand, str) and cand.startswith("0x") and len(cand) == 42:
                        PROXY_WALLET = cand
                        STATE["proxy_wallet"] = PROXY_WALLET
                        return PROXY_WALLET
        except Exception:
            pass
    return PROXY_WALLET


def load_clob_sdk():
    try:
        from py_clob_client_v2.client import ClobClient
        from py_clob_client_v2.clob_types import OrderArgs, OrderType, BalanceAllowanceParams, AssetType
        return "v2", ClobClient, OrderArgs, OrderType, BalanceAllowanceParams, AssetType
    except Exception:
        from py_clob_client.client import ClobClient
        from py_clob_client.clob_types import OrderArgs, OrderType, BalanceAllowanceParams, AssetType
        return "v1", ClobClient, OrderArgs, OrderType, BalanceAllowanceParams, AssetType


def get_sig_order():
    if POLY_EXECUTION_MODE in ("deposit_wallet", "eoa_1271", "1271"):
        return (3,)
    if POLY_EXECUTION_MODE == "proxy":
        return (3, 2, 1)
    if POLY_EXECUTION_MODE == "eoa":
        return (0,)
    return (3, 2, 1)


def build_clob_client_for_sig(sig_type):
    _, ClobClient, _, _, _, _ = load_clob_sdk()
    funder_addr = PROXY_WALLET if sig_type != 0 else None
    client = ClobClient(
        host="https://clob.polymarket.com",
        key=POLY_PRIVATE_KEY,
        chain_id=137,
        signature_type=sig_type,
        funder=funder_addr,
    )
    if hasattr(client, "create_or_derive_api_key"):
        creds = client.create_or_derive_api_key()
    else:
        creds = client.create_or_derive_api_creds()
    client.set_api_creds(creds)
    return client


def query_clob_balance_all_modes():
    if clob_direct is None:
        return 0.0, STATE.get("clob_mode") or "no_client"
    diag_bits = []
    best_usd = 0.0
    try:
        _, _, _, _, BalanceAllowanceParams, AssetType = load_clob_sdk()
        for st in get_sig_order():
            try:
                p = BalanceAllowanceParams(asset_type=AssetType.COLLATERAL, signature_type=st)
                try:
                    clob_direct.update_balance_allowance(params=p)
                except Exception:
                    pass
                res = clob_direct.get_balance_allowance(params=p)
                if isinstance(res, dict):
                    raw_b = float(res.get("balance", 0) or 0)
                    usd = raw_b / 1_000_000.0 if raw_b > 10000 else raw_b
                    diag_bits.append(f"s{st}=${usd:.2f}")
                    if usd > best_usd:
                        best_usd = usd
            except Exception as e:
                diag_bits.append(f"s{st}err:{str(e)[:22]}")
    except Exception as e:
        diag_bits.append(f"err:{str(e)[:25]}")
    return best_usd, ",".join(diag_bits) if diag_bits else "0"


def init_direct_clob():
    global clob_direct, active_sig_type, clob_sdk_ver
    discover_deposit_wallet()
    get_signer_address()
    if not POLY_PRIVATE_KEY:
        STATE["clob_mode"] = "missing_key"
        add_log("RISK", "POLY_PRIVATE_KEY missing in Railway Variables!")
        return

    try:
        sdk_ver, _, _, _, _, _ = load_clob_sdk()
        clob_sdk_ver = sdk_ver
        last_err = ""
        for st in get_sig_order():
            try:
                client = build_clob_client_for_sig(st)
                clob_direct = client
                active_sig_type = st
                STATE["clob_mode"] = f"clob-{sdk_ver}-st{st}"
                bal, _ = query_clob_balance_all_modes()
                add_log("CHIEF", f"Stark-EOA ClobClient {sdk_ver} OK (st={st}, funder={PROXY_WALLET[:10]}..) | CLOB=${bal:.2f}")
                return
            except Exception as e:
                last_err = f"s{st}:{str(e)[:55]}"
                add_log("RISK", f"ClobClient {sdk_ver} st={st} err: {str(e)[:95]}")
        if clob_direct is None:
            STATE["clob_mode"] = f"err({last_err})" if last_err else "no_client"
    except Exception as e:
        STATE["clob_mode"] = f"imp_err({str(e)[:40]})"
        add_log("RISK", f"clob_client import err: {str(e)[:80]}")


def run_startup_health_check():
    report = {
        "ok": False,
        "mode": POLY_EXECUTION_MODE,
        "sig_type": active_sig_type,
        "funder": PROXY_WALLET,
        "contract_deployed": False,
        "collateral_balance": 0.0,
        "has_allowance": False,
        "api_creds_valid": False,
        "errors": [],
    }

    if not POLY_PRIVATE_KEY:
        report["errors"].append("Missing POLY_PRIVATE_KEY")
    if not PROXY_WALLET or not PROXY_WALLET.startswith("0x") or len(PROXY_WALLET) != 42:
        report["errors"].append("Invalid POLY_FUNDER_ADDRESS")
        STATE["health_check"] = report
        return report

    try:
        from web3 import Web3
        w3 = None
        for rpc in POLYGON_RPCS:
            cand = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 4}))
            if cand.is_connected():
                w3 = cand
                break

        if w3 is not None:
            cs_funder = Web3.to_checksum_address(PROXY_WALLET)
            bytecode = w3.eth.get_code(cs_funder)
            report["contract_deployed"] = len(bytecode) > 0
            if not report["contract_deployed"] and active_sig_type != 0:
                report["errors"].append("Deposit wallet has no on-chain bytecode yet (deploy via 1 UI trade first)")

            total_bal = 0.0
            any_allowance = False
            for _, t_addr in COLLATERAL_CONTRACTS:
                c = w3.eth.contract(address=Web3.to_checksum_address(t_addr), abi=ERC20_ABI)
                bal = c.functions.balanceOf(cs_funder).call() / 1e6
                total_bal += bal
                for sp in EXCHANGE_SPENDERS:
                    allow = c.functions.allowance(cs_funder, Web3.to_checksum_address(sp)).call()
                    if allow > 0:
                        any_allowance = True

            clob_usd, _ = query_clob_balance_all_modes()
            effective_bal = max(total_bal, clob_usd)
            report["collateral_balance"] = round(effective_bal, 2)
            report["has_allowance"] = any_allowance or (clob_usd > 0)

            if effective_bal <= 0 and VERIFIED_ACCOUNT_DEPOSIT_USD <= 0:
                report["errors"].append("Deposit wallet balance is $0.00")
            if not report["has_allowance"]:
                report["errors"].append("No exchange allowance detected on deposit wallet")
    except Exception as e:
        report["errors"].append(f"On-chain check err: {str(e)[:60]}")

    try:
        if clob_direct is None:
            raise RuntimeError("CLOB client not initialized")
        if hasattr(clob_direct, "get_api_keys"):
            keys_res = clob_direct.get_api_keys()
            report["api_creds_valid"] = keys_res is not None
        else:
            report["api_creds_valid"] = True
        if not report["api_creds_valid"]:
            report["errors"].append("CLOB API credentials invalid")
    except Exception as e:
        report["errors"].append(f"API creds err: {str(e)[:65]}")

    report["ok"] = len(report["errors"]) == 0
    STATE["health_check"] = report
    return report


def extract_v2_list(payload):
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "positions", "items", "results", "trades", "orders", "open_orders"):
            if isinstance(payload.get(key), list):
                return payload[key]
    return []


def read_erc20_balance(wallet_addr, token_addr):
    if not wallet_addr:
        return 0.0
    clean_addr = wallet_addr[2:].lower().zfill(64)
    call_data = "0x70a08231" + clean_addr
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
                timeout=3,
            )
            if r.status_code == 200 and "result" in r.json():
                hex_val = r.json()["result"]
                if hex_val and hex_val != "0x":
                    return int(hex_val, 16) / 1_000_000.0
        except Exception:
            continue
    return 0.0


def fetch_polymarket_cash_fallback(wallet_addr):
    for url in (
        f"https://data-api.polymarket.com/value?user={wallet_addr.lower()}",
        f"https://data-api.polymarket.com/v2/portfolio-value?user={wallet_addr.lower()}",
        f"https://gamma-api.polymarket.com/users/{wallet_addr.lower()}",
    ):
        try:
            r = requests.get(url, headers=BROWSER_HEADERS, timeout=4)
            if r.status_code == 200:
                js = r.json()
                if isinstance(js, list) and js:
                    js = js[0]
                if isinstance(js, dict):
                    d = js.get("data", js)
                    if isinstance(d, list) and d:
                        d = d[0]
                    if isinstance(d, dict):
                        for k in ("cash", "availableCash", "available_cash", "balance", "usdcBalance"):
                            if d.get(k) is not None and float(d.get(k) or 0) > 0:
                                return float(d[k])
        except Exception:
            continue
    return 0.0


def resolve_market_title_by_token(token_id):
    if token_id in token_title_cache:
        return token_title_cache[token_id]
    try:
        r = requests.get(
            f"https://gamma-api.polymarket.com/markets?clob_token_ids={token_id}",
            headers=BROWSER_HEADERS,
            timeout=4,
        )
        if r.status_code == 200:
            arr = r.json()
            if isinstance(arr, list) and arr:
                title = str(arr[0].get("question") or arr[0].get("title") or "")[:46]
                token_title_cache[token_id] = title
                return title
    except Exception:
        pass
    return ""


def update_target_archive_status(total_equity_usd):
    tgt = float(STATE.get("target_floor", 200.00) or 200.00)
    if total_equity_usd >= tgt:
        if not STATE.get("vault_locked"):
            STATE["target_archived_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
            add_log("CHIEF", f"TARGET ARCHIVED (${tgt:.2f})! Equity ${total_equity_usd:.2f} — no ceiling, compounding beyond into $2000/$5000+.")
        STATE["vault_locked"] = True
        STATE["vault_locked_pusd"] = round(max(STATE.get("vault_locked_pusd", 0.0), tgt), 2)
        STATE["surplus_usd"] = round(max(0.0, total_equity_usd - tgt), 2)
    else:
        STATE["vault_locked"] = False
        STATE["surplus_usd"] = 0.0
    compute_deadline_plan()


def call_gemini_brain(system_prompt, contents, max_tokens=360):
    api_key = (os.getenv("GEMINI_API_KEY") or GEMINI_API_KEY or "").strip()
    if not api_key:
        return "ERROR: Railway Variables mein GEMINI_API_KEY missing hai."
    last_err = ""
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {"temperature": 0.45, "maxOutputTokens": max_tokens},
    }
    models_to_try = (
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite-preview",
        "gemini-3-flash-preview",
    )
    for model_name in models_to_try:
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                json=payload,
                timeout=12,
            )
            if resp.status_code == 200:
                data = resp.json()
                cands = data.get("candidates") or []
                if cands:
                    parts = (cands[0].get("content") or {}).get("parts") or []
                    if parts and parts[0].get("text"):
                        return parts[0]["text"].strip()
            last_err = f"{model_name} -> {resp.status_code}: {resp.text[:140]}"
            add_log("RISK", f"Gemini fallback {last_err}")
        except Exception as e:
            last_err = f"{model_name} -> {str(e)[:100]}"
            add_log("RISK", f"Gemini net err {last_err}")
    return f"Gemini API Error: {last_err}"


def record_win_lesson(trade_rec, win_key):
    if win_key in STATE["reviewed_win_keys"]:
        return
    STATE["reviewed_win_keys"].append(win_key)
    STATE["reviewed_win_keys"] = STATE["reviewed_win_keys"][-80:]
    lesson = (
        f"WIN +${trade_rec['pnl']:.2f} on '{trade_rec['market']}' (Entry ${trade_rec['entry']:.2f} -> Exit ${trade_rec['exit']:.2f}). "
        f"Keep discipline: compound beyond ${STATE['target_floor']:.2f} toward $2000/$5000+ and open-ended milestones without chasing low-edge noise."
    )
    STATE["lessons_learned"].insert(
        0,
        {
            "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "market": trade_rec["market"],
            "pnl": trade_rec["pnl"],
            "lesson": lesson,
        },
    )
    STATE["lessons_learned"] = STATE["lessons_learned"][:20]
    add_log("CHIEF", f"WIN LEARNED on '{trade_rec['market'][:26]}' (+${trade_rec['pnl']:.2f}): compounding beyond cleanly.")


def run_loss_post_mortem(trade_rec, loss_key):
    if loss_key in STATE["reviewed_loss_keys"]:
        return
    STATE["reviewed_loss_keys"].append(loss_key)
    STATE["reviewed_loss_keys"] = STATE["reviewed_loss_keys"][-80:]

    mkt_key = trade_rec["market"].lower()[:38]
    if mkt_key and mkt_key not in STATE["blocked_markets"]:
        STATE["blocked_markets"].append(mkt_key)
        STATE["blocked_markets"] = STATE["blocked_markets"][-40:]

    old_conf = STATE["min_confidence"]
    old_cap = STATE["max_entry_price"]
    if STATE["min_confidence"] < 0.82:
        STATE["min_confidence"] = round(STATE["min_confidence"] + 0.02, 2)
    if STATE["max_entry_price"] > 0.36:
        STATE["max_entry_price"] = round(max(0.36, STATE["max_entry_price"] - 0.02), 2)

    if trade_rec["entry"] >= 0.25:
        root_cause = "Higher-priced bracket entry faced sharp reversal/settlement miss"
    elif trade_rec["exit"] <= 0.02:
        root_cause = "Low-probability weather bracket settled against position (0.00 tail miss)"
    else:
        root_cause = "Forecast variance / market price moved against entry before exit"

    fallback_lesson = (
        f"Recovery calibration from '{trade_rec['market']}' (${trade_rec['pnl']:.2f}): "
        f"Conf {int(old_conf*100)}%->{int(STATE['min_confidence']*100)}%, MaxEntry ${old_cap:.2f}->${STATE['max_entry_price']:.2f}, "
        f"focusing on capital preservation & target recovery."
    )

    ai_note = call_gemini_brain(
        "You are CHIEF, the constructive, capital-preserving AI desk lead for Stark-EOA. Speak calmly and encouragingly to Boss in concise Hinglish—never demoralize or dwell on negativity. State how Stark AI tightened rules and is driving recovery toward the target.",
        [{"role": "user", "parts": [{"text": json.dumps({"trade": trade_rec, "cause_hint": root_cause, "new_conf": STATE["min_confidence"], "new_max_entry": STATE["max_entry_price"]})}]}],
        max_tokens=160,
    )
    lesson_txt = ai_note if (ai_note and not ai_note.startswith("Gemini API Error:") and not ai_note.startswith("ERROR:")) else fallback_lesson
    trade_rec["loss_reason"] = lesson_txt

    STATE["lessons_learned"].insert(
        0,
        {
            "time": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "market": trade_rec["market"],
            "pnl": trade_rec["pnl"],
            "lesson": lesson_txt,
        },
    )
    STATE["lessons_learned"] = STATE["lessons_learned"][:20]
    add_log("CHIEF", f"RECOVERY RULE UPDATED from '{trade_rec['market'][:26]}': Conf>={int(STATE['min_confidence']*100)}%, MaxEntry=${STATE['max_entry_price']:.2f}")


def fetch_open_orders_safe():
    """Fetch resting orders from the CLOB with broad SDK support and explicit error logging."""
    if clob_direct is None:
        return []
    last_err = None
    for name in ("get_orders", "get_open_orders"):
        fn = getattr(clob_direct, name, None)
        if not fn:
            continue
        try:
            res = fn()
            items = extract_v2_list(res)
            if items or isinstance(res, (list, dict)):
                return items
        except TypeError:
            try:
                try:
                    from py_clob_client_v2.clob_types import OpenOrderParams
                except Exception:
                    from py_clob_client.clob_types import OpenOrderParams
                res = fn(OpenOrderParams())
                items = extract_v2_list(res)
                if items or isinstance(res, (list, dict)):
                    return items
            except Exception as e:
                last_err = e
        except Exception as e:
            last_err = e

    if last_err is not None:
        msg = str(last_err)[:150]
        if msg != _last_orders_err["msg"] or time.time() - _last_orders_err["ts"] > 60:
            _last_orders_err["msg"] = msg
            _last_orders_err["ts"] = time.time()
            add_log("RISK", f"open orders fetch err: {msg}")
    return []


def sync_stark_eoa_portfolio(force_closed=False):
    if not sync_lock.acquire(timeout=10):
        return
    try:
        _sync_impl(force_closed)
    finally:
        sync_lock.release()


def _sync_impl(force_closed=False):
    global last_closed_sync
    get_signer_address()
    track_wallet = PROXY_WALLET

    clob_usd, _ = query_clob_balance_all_modes()

    pusd_bal = read_erc20_balance(track_wallet, PUSD_TOKEN)
    usdc_e = read_erc20_balance(track_wallet, USDC_E_TOKEN)
    usdc_nat = read_erc20_balance(track_wallet, USDC_NATIVE_TOKEN)
    onchain_usd = pusd_bal + usdc_e + usdc_nat

    api_cash = fetch_polymarket_cash_fallback(track_wallet) if max(clob_usd, onchain_usd) == 0 else 0.0

    STATE["usdc_e_bal"] = round(usdc_e + pusd_bal, 2)
    STATE["usdc_native_bal"] = round(usdc_nat, 2)
    STATE["clob_bal"] = round(clob_usd, 2)

    combined_active = []
    seen_tokens = set()
    positions_val = 0.0
    locked_orders_val = 0.0
    live_pnl_sum = 0.0
    now_ts = time.time()
    filled_at_utc = utc_now_str()

    try:
        resp = requests.get(
            f"https://data-api.polymarket.com/v2/positions?user={track_wallet.lower()}&status=OPEN",
            headers=BROWSER_HEADERS,
            timeout=5,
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
                api_cur_price = float(item.get("curPrice") or item.get("cur_price") or item.get("current_price") or avg_price)
                live_px = fetch_live_token_price(asset_id, api_cur_price)
                cur_price = live_px if live_px > 0 else api_cur_price

                if asset_id in position_peak_price:
                    position_prev_price[asset_id] = position_peak_price[asset_id]
                prev_peak = position_peak_price.get(asset_id, cur_price)
                position_peak_price[asset_id] = max(prev_peak, cur_price)

                title = str(item.get("title") or item.get("question") or item.get("market_slug") or "Active Position")[:46]
                outcome = str(item.get("outcome") or "")
                if outcome:
                    title = f"{title[:36]} ({outcome})"

                raw_init = item.get("initialValue") or item.get("totalBought") or item.get("total_bought")
                stake = round(float(raw_init), 2) if raw_init is not None and float(raw_init) > 0 else round(size * avg_price, 2)

                raw_cur_val = item.get("currentValue") or item.get("value")
                cur_val = round(float(raw_cur_val), 2) if raw_cur_val is not None and float(raw_cur_val) > 0 else round(size * cur_price, 2)

                raw_cash_pnl = item.get("cashPnl") if item.get("cashPnl") is not None else item.get("cash_pnl")
                if raw_cash_pnl is not None:
                    pnl = round(float(raw_cash_pnl), 2)
                else:
                    pnl = round((cur_price - avg_price) * size, 2)

                positions_val += cur_val
                live_pnl_sum += pnl

                prev_limit = next(
                    (s_ for s_ in STATE["session_orders"] if s_.get("token_id") == asset_id and s_.get("status_tag") == "OPEN LIMIT"),
                    None,
                )
                if prev_limit and not prev_limit.get("filled_reported"):
                    prev_limit["filled_reported"] = True
                    placed_dt = prev_limit.get("placed_at_utc") or "Earlier"
                    add_log("FILLS", f"LIMIT FILLED @ {filled_at_utc} (Placed {placed_dt}) | {title[:32]} | {round(size,1)} sh @ ${avg_price:.2f}")
                    push_activity(
                        "LIMIT FILLED",
                        f"Executed at {filled_at_utc} | {round(size,1)} sh @ ${avg_price:.2f}",
                        f"Placed: {placed_dt} | {title}",
                        persistent=True,
                    )

                moving_up = cur_price > avg_price
                combined_active.append(
                    {
                        "token_id": asset_id,
                        "status_tag": "FILLED",
                        "market": title,
                        "shares": round(size, 1),
                        "raw_shares": size,
                        "entry_price": round(avg_price, 3),
                        "current_price": round(cur_price, 3),
                        "stake": stake,
                        "value": cur_val,
                        "target": calculate_dynamic_tp(avg_price, movement_boost=moving_up),
                        "unrealized_pnl": pnl,
                    }
                )
                seen_tokens.add(asset_id)
    except Exception as e:
        add_log("RISK", f"v2 positions err: {str(e)[:80]}")

    open_orders = fetch_open_orders_safe() if clob_direct is not None else []
    for idx, o in enumerate(open_orders):
        try:
            if not isinstance(o, dict):
                continue
            status_o = str(o.get("status") or o.get("order_status") or "LIVE").upper()
            if status_o in ("CANCELED", "CANCELLED", "MATCHED", "FILLED", "EXPIRED", "INVALID"):
                continue
            oid = str(
                o.get("asset_id")
                or o.get("token_id")
                or o.get("asset")
                or o.get("tokenId")
                or o.get("market")
                or ""
            )
            if not oid:
                continue
            order_ref = str(o.get("id") or o.get("orderID") or o.get("order_id") or f"ord_{idx}")
            side_o = str(o.get("side") or "BUY").upper()
            price = float(o.get("price") or o.get("limit_price") or 0)
            orig_size = float(o.get("original_size") or o.get("size") or o.get("initial_size") or 0)
            matched_size = float(o.get("size_matched") or o.get("filled_size") or 0)
            rem_size = max(0.0, orig_size - matched_size) if orig_size > 0 else 0.0
            if rem_size <= 0 or price <= 0:
                continue

            order_cost = round(price * rem_size, 2)
            if side_o == "BUY":
                locked_orders_val += order_cost

            if oid in seen_tokens:
                continue

            live_px = fetch_live_token_price(oid, price)
            outcome_lbl = str(o.get("outcome") or "YES").upper()
            resolved = resolve_market_title_by_token(oid)
            known_title = next(
                (s_["market"] for s_ in STATE["session_orders"] if s_["token_id"] == oid), ""
            ) or (f"{resolved[:38]} ({outcome_lbl})" if resolved else f"Limit Order ({oid[:10]}...)")

            combined_active.append(
                {
                    "token_id": oid,
                    "order_id": order_ref,
                    "status_tag": "OPEN LIMIT",
                    "market": known_title,
                    "shares": round(rem_size, 1),
                    "entry_price": round(price, 2),
                    "current_price": round(live_px, 2),
                    "stake": order_cost,
                    "value": order_cost,
                    "target": calculate_dynamic_tp(price),
                    "unrealized_pnl": 0.0,
                }
            )
            seen_tokens.add(oid)
        except Exception as e:
            add_log("RISK", f"order parse err: {str(e)[:100]}")

    kept_session = []
    for so in STATE["session_orders"]:
        tid = so.get("token_id", "")
        created_at = float(so.get("created_ts", now_ts) or now_ts)
        if tid and tid not in seen_tokens and (now_ts - created_at) <= 90:
            entry_p = float(so.get("entry_price", 0) or 0)
            live_px = fetch_live_token_price(tid, entry_p)
            val = round(float(so.get("value", 0)), 2)
            locked_orders_val += val
            row_copy = dict(so)
            row_copy["current_price"] = round(live_px, 2)
            row_copy["target"] = calculate_dynamic_tp(entry_p)
            row_copy["unrealized_pnl"] = 0.0
            combined_active.append(row_copy)
            seen_tokens.add(tid)
            kept_session.append(so)
        elif so.get("status_tag") == "OPEN LIMIT" and not so.get("filled_reported") and (now_ts - created_at) <= 3600:
            kept_session.append(so)
    STATE["session_orders"] = kept_session

    raw_live_cash = clob_usd if clob_usd > 0 else (onchain_usd if onchain_usd > 0 else api_cash)
    cash_source = "LiveAPI"
    if raw_live_cash == 0.0 and clob_direct is not None and VERIFIED_ACCOUNT_DEPOSIT_USD > 0:
        raw_live_cash = VERIFIED_ACCOUNT_DEPOSIT_USD
        cash_source = "DepositLedger-ESTIMATE"

    if cash_source == "LiveAPI":
        free_cash = max(0.0, raw_live_cash - locked_orders_val)
        total_eq = round(raw_live_cash + positions_val, 2)
    else:
        free_cash = max(0.0, raw_live_cash - positions_val - locked_orders_val)
        total_eq = round(max(raw_live_cash, free_cash + positions_val + locked_orders_val), 2)
    free_cash = round(free_cash, 2)
    avail_withdraw = round(max(free_cash, total_eq - locked_orders_val), 2)
    in_trades_val = round(positions_val + locked_orders_val, 2)

    STATE["treasury_pusd"] = free_cash
    STATE["available_to_withdraw_usd"] = avail_withdraw
    STATE["locked_orders_usd"] = round(locked_orders_val, 2)
    STATE["portfolio_value_usd"] = in_trades_val
    STATE["total_equity_usd"] = total_eq
    STATE["unrealized_pnl_total"] = round(live_pnl_sum, 2)
    update_capital_flow_metrics(free_cash, in_trades_val, total_eq)
    update_target_archive_status(total_eq)

    STATE["active_positions"] = combined_active
    STATE["balance_synced"] = True
    STATE["last_sync_utc"] = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")

    hc = STATE.get("health_check", {})
    hc_tag = "HC:OK" if hc.get("ok") else f"HC:WARN({';'.join(hc.get('errors', []))[:55]})"
    next_m = STATE.get("next_beyond_milestone_usd", 2000.0)
    tgt_tag = f"TARGET:ARCHIVED(+${STATE['surplus_usd']:.2f}->Next:${next_m:g}+)" if STATE["vault_locked"] else f"NEED:${STATE['remaining_to_goal_usd']:.2f}"
    dl_plan = STATE.get("deadline_plan", {})
    dl_tag = f"DL:{dl_plan.get('hours_left')}h(${dl_plan.get('req_per_day_usd')}/d)" if dl_plan.get("has_deadline") else ("RECOVERY_GUARD" if is_in_drawdown_recovery(total_eq) else "24/7_UNLIMITED_COMPOUND")
    cf = STATE.get("capital_flow", {})
    cf_tag = f"FLOW:{cf.get('flow_state')}(Exp:{cf.get('exposure_pct')}%/{cf.get('max_exposure_pct')}%)"
    edge_tag = f"EDGE>={STATE['opportunity_guard'].get('min_edge_score')}"
    funder_short = f"{PROXY_WALLET[:8]}.." if PROXY_WALLET else "none"
    STATE["diagnostic_note"] = (
        f"Stark-EOA(funder={funder_short}|mode={POLY_EXECUTION_MODE}|st={active_sig_type}|{hc_tag}|{tgt_tag}|{dl_tag}|{cf_tag}|{edge_tag}) | "
        f"LivePnL=${live_pnl_sum:+.2f} | FreeCash=${free_cash:.2f} | AvailW=${avail_withdraw:.2f} | Locked=${locked_orders_val:.2f} | Balance({cash_source})=${raw_live_cash:.2f} | Total=${total_eq:.2f} | Sync {STATE['last_sync_utc']}"
    )

    if not (force_closed or time.time() - last_closed_sync > 8):
        return
    last_closed_sync = time.time()
    try:
        c_resp = requests.get(
            f"https://data-api.polymarket.com/v2/positions?user={track_wallet.lower()}&status=CLOSED",
            headers=BROWSER_HEADERS,
            timeout=5,
        )
        if c_resp.status_code == 200:
            clean_closed = []
            seen_closed_ids = set()
            for item in extract_v2_list(c_resp.json()):
                uniq_id = str(
                    item.get("asset")
                    or item.get("asset_id")
                    or item.get("conditionId")
                    or item.get("condition_id")
                    or item.get("title")
                    or ""
                )
                outcome = str(item.get("outcome") or "")
                dedup_key = f"{uniq_id}:{outcome}"
                if not uniq_id or dedup_key in seen_closed_ids:
                    continue
                seen_closed_ids.add(dedup_key)

                title = str(item.get("title") or item.get("question") or "Closed Position")[:46]
                if outcome:
                    title = f"{title[:36]} ({outcome})"

                raw_ts = item.get("timestamp") or item.get("endDate") or item.get("created_at") or ""
                if isinstance(raw_ts, (int, float)) and raw_ts > 1_000_000_000:
                    ts = datetime.fromtimestamp(raw_ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M")
                elif raw_ts:
                    ts = str(raw_ts)[:16]
                else:
                    ts = "Settled"

                avg_p = round(float(item.get("avgPrice") or item.get("avg_price") or item.get("price") or 0.0), 2)
                exit_p = round(float(item.get("curPrice") or item.get("cur_price") or 0.0), 2)
                pnl = round(float(item.get("realizedPnl") or item.get("realized_pnl") or 0.0), 2)
                stake = round(
                    float(item.get("totalBought") or item.get("total_bought") or item.get("initialValue") or 0.0),
                    2,
                )
                if stake == 0.0 and pnl < 0:
                    stake = round(abs(pnl), 2)

                rec = {
                    "timestamp": ts,
                    "market": title,
                    "entry": avg_p,
                    "exit": exit_p,
                    "stake": stake,
                    "pnl": pnl,
                    "loss_reason": "",
                }
                if pnl < 0:
                    run_loss_post_mortem(rec, f"{dedup_key}:{ts}:{pnl}")
                    rec["loss_reason"] = next(
                        (x["lesson"] for x in STATE["lessons_learned"] if x["market"] == title and x["pnl"] == pnl),
                        "",
                    )
                elif pnl > 0:
                    record_win_lesson(rec, f"{dedup_key}:{ts}:{pnl}")
                clean_closed.append(rec)
            STATE["closed_trades"] = clean_closed
    except Exception as e:
        add_log("RISK", f"Closed positions sync err: {str(e)[:80]}")


def execute_polygon_usdc_withdrawal(to_address, amount_usd, token_choice="USDC.e"):
    if not POLY_PRIVATE_KEY:
        return False, "POLY_PRIVATE_KEY missing in Railway Variables."
    if not to_address or not to_address.startswith("0x") or len(to_address) != 42:
        return False, "Invalid MetaMask 0x address."
    if amount_usd <= 0:
        return False, "Amount must be greater than $0."

    sync_stark_eoa_portfolio()
    avail = float(STATE.get("available_to_withdraw_usd", 0.0) or 0.0)
    if avail > 0 and amount_usd > avail + 0.01:
        return False, f"Amount ${amount_usd:.2f} exceeds Available to Withdraw ${avail:.2f}."

    try:
        from web3 import Web3
        from eth_account import Account
    except Exception:
        return False, "web3 library not installed. Add 'web3' to requirements.txt to enable MetaMask withdrawal."

    token_addr = USDC_E_TOKEN if token_choice == "USDC.e" else USDC_NATIVE_TOKEN
    amount_raw = int(round(amount_usd * 1_000_000))
    pk = POLY_PRIVATE_KEY if POLY_PRIVATE_KEY.startswith("0x") else "0x" + POLY_PRIVATE_KEY
    signer = Account.from_key(pk)

    w3 = None
    for rpc in POLYGON_RPCS:
        try:
            cand = Web3(Web3.HTTPProvider(rpc, request_kwargs={"timeout": 8}))
            if cand.is_connected():
                w3 = cand
                break
        except Exception:
            continue
    if w3 is None:
        return False, "Could not connect to Polygon RPC."

    erc20_data = (
        "0xa9059cbb"
        + to_address[2:].lower().zfill(64)
        + hex(amount_raw)[2:].zfill(64)
    )

    try:
        code = w3.eth.get_code(Web3.to_checksum_address(PROXY_WALLET))
        nonce = w3.eth.get_transaction_count(signer.address)
        gas_price = int(w3.eth.gas_price * 1.25)

        if code and len(code) > 0:
            safe_abi = [
                {
                    "inputs": [
                        {"name": "to", "type": "address"},
                        {"name": "value", "type": "uint256"},
                        {"name": "data", "type": "bytes"},
                        {"name": "operation", "type": "uint8"},
                        {"name": "safeTxGas", "type": "uint256"},
                        {"name": "baseGas", "type": "uint256"},
                        {"name": "gasPrice", "type": "uint256"},
                        {"name": "gasToken", "type": "address"},
                        {"name": "refundReceiver", "type": "address"},
                        {"name": "signatures", "type": "bytes"},
                    ],
                    "name": "execTransaction",
                    "outputs": [{"name": "success", "type": "bool"}],
                    "stateMutability": "payable",
                    "type": "function",
                }
            ]
            safe_contract = w3.eth.contract(
                address=Web3.to_checksum_address(PROXY_WALLET), abi=safe_abi
            )
            zero_addr = "0x0000000000000000000000000000000000000000"
            sig_bytes = bytes.fromhex(
                signer.address[2:].lower().zfill(64) + ("0" * 64) + "01"
            )
            tx = safe_contract.functions.execTransaction(
                Web3.to_checksum_address(token_addr),
                0,
                bytes.fromhex(erc20_data[2:]),
                0,
                0,
                0,
                0,
                zero_addr,
                zero_addr,
                sig_bytes,
            ).build_transaction(
                {
                    "from": signer.address,
                    "nonce": nonce,
                    "gas": 160000,
                    "gasPrice": gas_price,
                    "chainId": 137,
                }
            )
        else:
            tx = {
                "to": Web3.to_checksum_address(token_addr),
                "value": 0,
                "data": erc20_data,
                "nonce": nonce,
                "gas": 90000,
                "gasPrice": gas_price,
                "chainId": 137,
            }

        signed_tx = w3.eth.account.sign_transaction(tx, private_key=pk)
        tx_hash = w3.eth.send_raw_transaction(signed_tx.raw_transaction)
        tx_hex = tx_hash.hex()
        add_log("FILLS", f"METAMASK WITHDRAWAL SENT: ${amount_usd:.2f} {token_choice} -> {to_address[:10]}.. | Tx: {tx_hex[:16]}..")
        push_activity("WITHDRAW", f"Sent ${amount_usd:.2f} {token_choice} to MetaMask", f"To: {to_address} | Tx: {tx_hex}", persistent=True)
        time.sleep(2)
        sync_stark_eoa_portfolio()
        return True, f"https://polygonscan.com/tx/{tx_hex}"
    except Exception as e:
        err_msg = str(e)
        add_log("RISK", f"Withdraw failed: {err_msg[:100]}")
        return False, err_msg[:140]


def refresh_conditional_allowance_safe(token_id):
    """Force CLOB conditional token allowance/cache refresh before selling shares."""
    if clob_direct is None or not token_id:
        return
    try:
        _, _, _, _, BalanceAllowanceParams, AssetType = load_clob_sdk()
        cond_asset = getattr(AssetType, "CONDITIONAL", "CONDITIONAL")
        for params in (
            BalanceAllowanceParams(asset_type=cond_asset, token_id=str(token_id), signature_type=active_sig_type),
            BalanceAllowanceParams(asset_type=cond_asset, token_id=str(token_id)),
        ):
            try:
                clob_direct.update_balance_allowance(params=params)
                return
            except Exception:
                continue
    except Exception:
        pass


def get_book_info(token_id):
    r = requests.get(
        f"https://clob.polymarket.com/book?token_id={token_id}",
        headers=BROWSER_HEADERS,
        timeout=3.5,
    )
    r.raise_for_status()
    js = r.json()
    bids = js.get("bids") or []
    asks = js.get("asks") or []
    best_bid = max((float(b["price"]) for b in bids), default=0.0)
    best_ask = min((float(a["price"]) for a in asks), default=1.0)
    tick = float(js.get("tick_size") or 0.01)
    min_size = float(js.get("min_order_size") or 5)
    neg_risk = js.get("neg_risk")
    if neg_risk is None:
        try:
            mr = requests.get(
                f"https://clob.polymarket.com/neg-risk?token_id={token_id}",
                headers=BROWSER_HEADERS,
                timeout=3,
            )
            if mr.status_code == 200:
                neg_risk = bool(mr.json().get("neg_risk", False))
        except Exception:
            neg_risk = False
    return best_bid, best_ask, tick, min_size, bool(neg_risk)


def send_polymarket_order(asset_id, side_str, price_float, size_float, order_mode="LIMIT"):
    """Execute either a maker post-only limit order or a capped marketable order without silent surprises."""
    if clob_direct is None:
        raise RuntimeError("Deposit CLOB client not initialized")

    _, _, OrderArgs, OrderType, _, _ = load_clob_sdk()
    try:
        from py_clob_client_v2.order_builder.constants import BUY, SELL
    except Exception:
        from py_clob_client.order_builder.constants import BUY, SELL

    is_buy = side_str.upper() == "BUY"
    if not is_buy:
        refresh_conditional_allowance_safe(asset_id)

    use_post_only = order_mode.upper() != "MARKET"
    best_bid, best_ask, tick, min_size, neg_risk = get_book_info(asset_id)
    max_cap = float(STATE.get("max_entry_price", 0.48))

    price = float(price_float)
    if use_post_only:
        if is_buy:
            price = min(price, best_ask - tick, max_cap)
        else:
            price = max(price, best_bid + tick)
    else:
        if is_buy and 0.0 < best_ask < 1.0:
            price = min(max(price, best_ask), max_cap)
        elif not is_buy and best_bid > 0.0:
            price = min(price, best_bid) if price > 0 else best_bid

    price_decimals = 2 if tick >= 0.01 else 4
    price = round(round(price / tick) * tick, price_decimals)
    if price < tick or price > 1 - tick:
        raise ValueError(f"No valid order price (mode={order_mode}, bid={best_bid}, ask={best_ask}, tick={tick})")

    size = float(max(int(math.ceil(min_size)), int(round(float(size_float)))))

    order_args = OrderArgs(
        price=price,
        size=size,
        side=BUY if is_buy else SELL,
        token_id=asset_id,
    )

    try:
        from py_clob_client_v2.clob_types import PartialCreateOrderOptions
    except Exception:
        from py_clob_client.clob_types import PartialCreateOrderOptions
    signed = clob_direct.create_order(
        order_args, PartialCreateOrderOptions(tick_size=str(tick), neg_risk=neg_risk)
    )

    sig = inspect.signature(clob_direct.post_order)
    if use_post_only and "post_only" in sig.parameters:
        return clob_direct.post_order(signed, OrderType.GTC, post_only=True)
    return clob_direct.post_order(signed, OrderType.GTC)


def evaluate_chief_exit_decision(pos):
    """Fee-aware exits: dynamic TP lock, 50% partial + 50% runner, clear reversal exit, and selective capital cut."""
    tid = pos.get("token_id", "")
    entry_p = float(pos.get("entry_price", 0.0) or 0.0)
    cur_p = float(pos.get("current_price", 0.0) or 0.0)
    raw_sh = float(pos.get("raw_shares") or pos.get("shares") or 0.0)
    upnl = float(pos.get("unrealized_pnl", 0.0) or 0.0)
    dyn_tp = float(pos.get("target") or calculate_dynamic_tp(entry_p))
    mkt_title = str(pos.get("market", ""))

    if not tid or entry_p <= 0 or raw_sh < 5.0:
        return "HOLD", 0.0, ""

    # 1. Fee-aware selective capital cut only when meaningful cash (>= $1.50) unlocks & deeper drop (<= 45% entry, PnL <= -$3.50)
    est_val_now = raw_sh * cur_p
    if cur_p >= 0.05 and est_val_now >= 1.50 and cur_p <= round(entry_p * 0.45, 3) and upnl <= -3.50:
        return "DEAD_WEIGHT_CUT", float(math.floor(raw_sh)), f"Freeing ${est_val_now:.2f} capital (${entry_p:.2f} -> ${cur_p:.2f}) for higher-edge recovery"

    if cur_p <= entry_p:
        return "HOLD", 0.0, ""

    gain_pct = round(((cur_p - entry_p) / entry_p) * 100.0, 1)
    peak_p = max(cur_p, float(position_peak_price.get(tid, cur_p) or cur_p))
    prev_p = float(position_prev_price.get(tid, cur_p) or cur_p)
    drawdown_from_peak = round(peak_p - cur_p, 4)
    peak_drop_pct = round((drawdown_from_peak / max(peak_p, 0.01)) * 100.0, 1)

    q_low = mkt_title.lower()
    city_spread = 1.0
    city_conf = 0.72
    for c_key, info in STATE.get("model_consensus", {}).items():
        if c_key in q_low:
            city_spread = float(info.get("spread", 1.0) or 1.0)
            city_conf = float(info.get("confidence", 0.72) or 0.72)
            break

    strong_research_and_momentum = (city_conf >= 0.72 and city_spread <= 2.2 and cur_p >= prev_p)

    # 2. Book ~50% profit when dynamic TP or strong gain (>= 75%) is reached so fees don't eat small churn
    if tid not in partial_booked_tokens and (gain_pct >= 75.0 or cur_p >= dyn_tp) and (raw_sh * cur_p) >= 1.50:
        half_sh = float(math.floor(raw_sh * 0.5))
        if half_sh >= 5.0 and (raw_sh - half_sh) >= 5.0:
            return "PARTIAL_EXIT", half_sh, f"Partial 50% profit booked (@ ${cur_p:.2f}, TP ${dyn_tp:.2f}); 50% runner active"

    # 3. Strong research & upward momentum -> hold to maximize gain without churning
    if strong_research_and_momentum and cur_p < 0.94:
        return "HOLD", 0.0, ""

    # 4. Full exit only on meaningful reversal from peak (>= 35% gain + >= 22% drop from peak) or near-max payout
    if gain_pct >= 35.0 and (drawdown_from_peak >= 0.08 or peak_drop_pct >= 22.0):
        return "FULL_EXIT", float(math.floor(raw_sh)), f"Reversal from peak ${peak_p:.2f} -> ${cur_p:.2f} (+{gain_pct:.0f}%)"
    if gain_pct >= 45.0 and city_spread >= 3.0 and cur_p < prev_p:
        return "FULL_EXIT", float(math.floor(raw_sh)), f"Model divergence + pullback (spread {city_spread}°C @ ${cur_p:.2f}, +{gain_pct:.0f}%)"
    if cur_p >= 0.94 and gain_pct >= 30.0:
        return "FULL_EXIT", float(math.floor(raw_sh)), f"Near-max payout ceiling ${cur_p:.2f} (+{gain_pct:.0f}%)"

    return "HOLD", 0.0, ""


def execute_single_position_sell(pos, action, sell_shares, reason, bypass_cooldown=False):
    tid = pos.get("token_id", "")
    if not tid:
        return False
    if not bypass_cooldown and sell_cooldown_until.get(tid, 0) > time.time():
        return False

    if clob_direct is None or not STATE.get("live_trading_active"):
        hc_errs = "; ".join(STATE.get("health_check", {}).get("errors", [])) or "LIVE_TRADING=false"
        notify_boss_manual_close_needed(f"Exit ready on '{pos['market'][:28]}' ({reason}) lekin live execution paused ({hc_errs})")
        return False

    cur_p = float(pos.get("current_price", 0.0) or 0.0)
    entry_p = float(pos.get("entry_price", 0.0) or 0.0)
    raw_sh = float(pos.get("raw_shares") or pos.get("shares") or 0.0)
    safe_shares = float(min(int(math.floor(raw_sh)), int(round(float(sell_shares)))))
    if safe_shares < 5.0:
        return False

    try:
        best_bid, _, _, _, _ = get_book_info(tid)
    except Exception:
        best_bid = cur_p

    # Guard against penny bids (< $0.04) and micro proceeds (< $1.25) so trade fees/slippage don't erode value
    est_proceeds = round(safe_shares * best_bid, 2)
    if best_bid < 0.04 or (action != "CHAT_EXIT" and est_proceeds < 1.25):
        sell_cooldown_until[tid] = time.time() + 900
        add_log(
            "RISK",
            f"Skipping low-bid/fee-heavy exit (${best_bid:.2f}, ${est_proceeds:.2f}) on {pos['market'][:24]} — avoiding churn.",
        )
        return False
    if best_bid < entry_p * 0.85 and action == "PARTIAL_EXIT":
        add_log("RISK", f"Thin bid (${best_bid:.2f}) on {pos['market'][:24]} — keeping position intact.")
        return False

    sell_px = round(best_bid, 2)
    est_profit = round((sell_px - entry_p) * safe_shares, 2)
    event_ts = utc_now_str()

    try:
        with order_lock:
            add_log(
                "CHIEF",
                f"EXECUTING {action}: {pos['market'][:28]} | {reason} | SELL {safe_shares:.0f} sh @ ${sell_px:.2f}",
            )
            res = send_polymarket_order(tid, "SELL", sell_px, safe_shares, order_mode="MARKET")

        sell_cooldown_until[tid] = time.time() + 180
        if action == "PARTIAL_EXIT":
            partial_booked_tokens.add(tid)
        else:
            position_peak_price.pop(tid, None)
            position_prev_price.pop(tid, None)
            partial_booked_tokens.discard(tid)

        add_log("FILLS", f"{action} EXECUTED ({event_ts}): Sold {safe_shares:.0f} sh @ ${sell_px:.2f} (~${est_profit:+.2f} PnL) | {pos['market'][:28]}")
        push_activity(
            action,
            f"SELL {safe_shares:.0f} sh @ ${sell_px:.2f} = ${est_proceeds:.2f} (Est PnL ${est_profit:+.2f})",
            f"{reason} | {pos['market']} | Resp: {str(res)[:55]}",
            persistent=True,
        )
        return True
    except Exception as se:
        err_txt = str(se)[:240]
        if "not enough balance / allowance" in err_txt.lower() or "400" in err_txt:
            sell_cooldown_until[tid] = time.time() + 1800
            add_log("FILLS", f"Conditional balance/allowance pending on {pos['market'][:24]} — 30m auto-cooldown set, continuing team ops.")
            return False

        sell_cooldown_until[tid] = time.time() + 300
        add_log("RISK", f"SELL failed on {pos['market'][:24]}: {err_txt}")
        notify_boss_manual_close_needed(f"Auto SELL error on '{pos['market'][:26]}': {err_txt[:110]}")
        return False


def process_pending_chat_sells():
    """Execute explicit SELL requests queued from Boss chat commands immediately."""
    targets = list(STATE.get("pending_sell_targets", []))
    if not targets:
        return 0
    STATE["pending_sell_targets"] = []

    filled_positions = [p for p in STATE.get("active_positions", []) if p.get("status_tag") == "FILLED"]
    exits_done = 0
    for pos in filled_positions:
        mkt_low = pos.get("market", "").lower()
        upnl = float(pos.get("unrealized_pnl", 0.0) or 0.0)
        raw_sh = float(pos.get("raw_shares") or pos.get("shares") or 0.0)
        if raw_sh < 5.0:
            continue

        matched_target = None
        for t in targets:
            if t == "__ALL__":
                matched_target = "Boss chat command: close all positions"
                break
            if t == "__UNDERPERFORMING__" and upnl <= -1.50:
                matched_target = f"Boss chat command: close underperforming (PnL ${upnl:+.2f})"
                break
            if t in mkt_low:
                matched_target = f"Boss chat command: close '{t}'"
                break

        if matched_target:
            if execute_single_position_sell(pos, "CHAT_EXIT", raw_sh, matched_target, bypass_cooldown=True):
                exits_done += 1

    if exits_done > 0:
        sync_stark_eoa_portfolio(force_closed=True)
    return exits_done


def agent_autonomous_profit_book():
    """CHIEF + team monitor open FILLED positions for dynamic TP lock, runner gain, reversal exit, and capital cuts."""
    exits_done = process_pending_chat_sells()
    filled_positions = [p for p in STATE.get("active_positions", []) if p.get("status_tag") == "FILLED"]
    for pos in filled_positions:
        action, sell_shares, reason = evaluate_chief_exit_decision(pos)
        if action == "HOLD" or sell_shares < 5.0:
            continue
        if execute_single_position_sell(pos, action, sell_shares, reason, bypass_cooldown=False):
            exits_done += 1

    if exits_done > 0:
        sync_stark_eoa_portfolio(force_closed=True)
    return exits_done


def ask_chief_ceo_brain(user_msg):
    cmd = user_msg.lower()
    action_notes = []
    goal_or_deadline_changed = False
    explicit_edge_set = False
    explicit_mode_set = False

    wants_close = any(w in cmd for w in ("close", "exit", "sell", "kat do", "nikalo", "band karo"))
    if wants_close and not any(w in cmd for w in ("trading band", "pause")):
        queued_now = []
        if any(w in cmd for w in ("all", "sab", "saare", "sare")):
            queued_now.append("__ALL__")
        elif any(w in cmd for w in ("underperforming", "loss", "red", "losing", "dead", "kharab", "acche nahi")):
            queued_now.append("__UNDERPERFORMING__")
        for c_key, aliases in CITY_ALIASES.items():
            if any(a in cmd for a in aliases):
                queued_now.append(c_key)

        if queued_now:
            for item in queued_now:
                if item not in STATE["pending_sell_targets"]:
                    STATE["pending_sell_targets"].append(item)
            action_notes.append(f"Queued real SELL order targets for worker: {queued_now}")
            add_log("CHIEF", f"Boss chat queued immediate SELL targets: {queued_now}")

    dl_note = parse_and_set_deadline(user_msg)
    if dl_note:
        action_notes.append(dl_note)
        goal_or_deadline_changed = True

    es_match = re.search(r"(?:min[_\s]*)?edge\s*score\s*[:=]?\s*(\d+(?:\.\d+)?)", cmd)
    if es_match:
        raw_es = float(es_match.group(1))
        if 0.25 <= raw_es <= 5.0:
            STATE["opportunity_guard"]["min_edge_score"] = round(raw_es, 2)
            explicit_edge_set = True
            action_notes.append(f"min_edge_score updated to {STATE['opportunity_guard']['min_edge_score']:.2f}")
            add_log("CHIEF", f"Live rule update: min_edge_score = {STATE['opportunity_guard']['min_edge_score']:.2f}")

    exp_match = re.search(r"(?:max[_\s]*)?exposure\s*(?:pct|percent|%)?\s*[:=]?\s*(\d+(?:\.\d+)?)", cmd)
    if exp_match:
        raw_exp = float(exp_match.group(1))
        if 10.0 <= raw_exp <= 95.0:
            STATE["opportunity_guard"]["max_exposure_pct"] = round(raw_exp, 1)
            STATE["capital_flow"]["max_exposure_pct"] = round(raw_exp, 1)
            update_capital_flow_metrics(
                STATE.get("treasury_pusd", 0.0),
                STATE.get("portfolio_value_usd", 0.0),
                STATE.get("total_equity_usd", 0.0),
            )
            action_notes.append(f"max_exposure_pct updated to {STATE['opportunity_guard']['max_exposure_pct']:.1f}%")
            add_log("CHIEF", f"Live rule update: max_exposure_pct = {STATE['opportunity_guard']['max_exposure_pct']:.1f}%")

    tgt_match = re.search(
        r"(?:\b(?:target|goal|floor)\b[^\d$]{0,24}\$?\s*(\d+(?:\.\d+)?)|(?:\$\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*(?:usd|dollars?)?)[^\n]{0,24}\b(?:target|goal|floor)\b)",
        cmd,
    )
    if tgt_match:
        raw_t = next((g for g in tgt_match.groups() if g is not None), None)
        new_t = float(raw_t) if raw_t else 0.0
        if new_t >= 5.0:
            STATE["target_floor"] = new_t
            STATE["vault_locked"] = False
            STATE["vault_locked_pusd"] = 0.0
            STATE["target_archived_at"] = ""
            update_target_archive_status(STATE.get("total_equity_usd", 0.0))
            action_notes.append(f"Target Floor updated to ${new_t:.2f}")
            goal_or_deadline_changed = True
            add_log("CHIEF", f"Target Floor set to ${new_t:.2f}")

    if "recovery" in cmd or "conservative" in cmd or "safe mode" in cmd:
        STATE["ceo_mode"] = "RECOVERY_PRESERVE"
        explicit_mode_set = True
        action_notes.append("CEO Mode set to RECOVERY_PRESERVE")
    elif "aggressive" in cmd or "sprint" in cmd:
        if is_in_drawdown_recovery():
            STATE["ceo_mode"] = "SPRINT_COMPOUND"
            explicit_mode_set = True
            action_notes.append("Drawdown recovery active: using disciplined SPRINT_COMPOUND instead of over-aggressive sizing")
        else:
            STATE["ceo_mode"] = "AGGRESSIVE_SPRINT"
            explicit_mode_set = True
            action_notes.append("CEO Mode set to AGGRESSIVE_SPRINT")

    if goal_or_deadline_changed:
        auto_notes = auto_adapt_rules_for_goal(explicit_edge_set=explicit_edge_set, explicit_mode_set=explicit_mode_set)
        action_notes.extend(auto_notes)

    if "pause" in cmd or "trading band" in cmd:
        STATE["status"] = "PAUSED"
        action_notes.append("System status set to PAUSED")
    elif "resume" in cmd or "trading chalu" in cmd:
        STATE["status"] = "ACTIVE"
        action_notes.append("System status set to ACTIVE")

    if action_notes:
        try:
            sync_stark_eoa_portfolio()
        except Exception:
            pass

    plan = compute_deadline_plan()

    live_context = {
        "account_label": "Stark-EOA",
        "mission_focus": "Minimize trade churn/fees, verify research+news+movement before committing capital, offset temporary losses with strong setups, and compound toward target milestones.",
        "strict_honesty_rule": "ONLY report actions that are actually present in 'actions_executed_just_now', 'pending_sell_targets', 'order_alerts', or 'logs'. NEVER invent or promise an exit/order unless it was actually queued or executed in code.",
        "system_status": STATE["status"],
        "ceo_mode": STATE["ceo_mode"],
        "drawdown_recovery_active": is_in_drawdown_recovery(),
        "offsetting_winners_present": has_offsetting_winners(),
        "live_trading_active": STATE["live_trading_active"],
        "pending_sell_targets": STATE["pending_sell_targets"],
        "risk_rules": {"min_confidence": STATE["min_confidence"], "max_entry_price": STATE["max_entry_price"], "max_same_city_positions": STATE["opportunity_guard"].get("max_same_city_positions", 1)},
        "capital_flow": STATE["capital_flow"],
        "opportunity_guard": STATE["opportunity_guard"],
        "available_to_withdraw_usd": STATE["available_to_withdraw_usd"],
        "free_cash_balance_usd": STATE["treasury_pusd"],
        "locked_orders_usd": STATE["locked_orders_usd"],
        "in_trades_portfolio_value_usd": STATE["portfolio_value_usd"],
        "unrealized_pnl_total_usd": STATE["unrealized_pnl_total"],
        "total_equity_usd": STATE["total_equity_usd"],
        "target_floor_usd": STATE["target_floor"],
        "active_milestone_usd": STATE["active_milestone_usd"],
        "next_beyond_milestone_usd": STATE["next_beyond_milestone_usd"],
        "remaining_to_goal_usd": STATE["remaining_to_goal_usd"],
        "deadline_label": STATE["deadline_label"],
        "deadline_plan": plan,
        "active_positions": STATE["active_positions"],
        "order_alerts": STATE["order_alerts"][:6],
        "closed_trades": STATE["closed_trades"][:5],
        "actions_executed_just_now": action_notes,
    }

    system_prompt = (
        "You are CHIEF, the constructive, capital-preserving AI desk lead for Stark-EOA reporting to Boss. "
        "Address Boss politely with 'Aap', 'Aapne', 'Aapka' in encouraging, clear, grounded Hinglish—never demoralize or dwell on losses. "
        "STRICT RULE: Only state actions that actually happened in 'actions_executed_just_now' or 'order_alerts'. "
        "Highlight fee discipline, research-backed movement conviction, recovery progress, and target milestones."
    )

    history = []
    for m in STATE["ceo_chat"][-4:]:
        if m.get("text", "").startswith(("Gemini API Error:", "ERROR:")):
            continue
        role = "user" if m["role"] == "owner" else "model"
        history.append({"role": role, "parts": [{"text": m["text"]}]})
    history.append(
        {
            "role": "user",
            "parts": [{"text": f"LIVE_TELEMETRY:\n{json.dumps(live_context)}\n\nBOSS_MESSAGE: {user_msg}"}],
        }
    )
    return call_gemini_brain(system_prompt, history, max_tokens=320)


def agent_scan_weather_markets():
    add_log("SCAN", "Fast-crawling Polymarket Gamma API for temperature & weather opportunities...")
    markets = []
    seen_ids = set()
    urls = [
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=weather&limit=100",
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&tag_slug=temperature&limit=100",
        "https://gamma-api.polymarket.com/events?active=true&closed=false&tag_slug=weather&limit=100",
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&q=highest%20temperature&limit=100",
        "https://gamma-api.polymarket.com/markets?active=true&closed=false&q=lowest%20temperature&limit=100",
    ]
    for url in urls:
        try:
            resp = requests.get(url, headers=BROWSER_HEADERS, timeout=4)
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


def _fetch_single_station_forecast(st):
    try:
        url = (
            f"https://api.open-meteo.com/v1/forecast?latitude={st['lat']}&longitude={st['lon']}"
            f"&daily=temperature_2m_max&models=ecmwf_ifs025,gfs_seamless,icon_seamless"
            f"&timezone=auto&forecast_days=3"
        )
        r = requests.get(url, timeout=4).json().get("daily", {})
        t_ecmwf = r.get("temperature_2m_max_ecmwf_ifs025", [None, None])[1]
        t_gfs = r.get("temperature_2m_max_gfs_seamless", [None, None])[1]
        t_icon = r.get("temperature_2m_max_icon_seamless", [None, None])[1]
        vals = [v for v in (t_ecmwf, t_gfs, t_icon) if v is not None]
        if vals:
            spread = round(max(vals) - min(vals), 1)
            agreement = max(0.68, round(1.0 - (spread * 0.05), 2))
            return st["city"].lower(), {
                "mean_max_c": round(sum(vals) / len(vals), 1),
                "spread": spread,
                "confidence": agreement,
            }
    except Exception:
        pass
    return None


def agent_update_models_and_metar():
    add_log("METAR", "Parallel-fetching METAR, NWS/weather alerts & Open-Meteo (ECMWF/GFS/ICON) feeds...")
    icaos = ",".join(s["icao"] for s in AIRPORT_STATIONS)
    try:
        m_resp = requests.get(
            f"https://aviationweather.gov/api/data/metar?ids={icaos}&format=json", timeout=4
        )
        if m_resp.status_code == 200:
            for obs in m_resp.json():
                icao = obs.get("icaoId", "")
                temp = obs.get("temp")
                if icao and temp is not None:
                    STATE["metar_snapshot"][icao] = f"{temp}°C"
    except Exception:
        pass

    # Surrounding weather alerts / reports check for stronger conviction
    try:
        a_resp = requests.get(
            "https://api.weather.gov/alerts/active?status=actual&limit=25",
            headers={"User-Agent": "StarkEOA/1.0 (contact@example.com)"},
            timeout=4,
        )
        if a_resp.status_code == 200:
            feats = (a_resp.json() or {}).get("features") or []
            city_news = {}
            for f_item in feats:
                props = (f_item or {}).get("properties") or {}
                headline = str(props.get("headline") or props.get("event") or "")
                area = str(props.get("areaDesc") or "")
                combined_txt = f"{area} {headline}"
                c_key = extract_city_key(combined_txt)
                if c_key and c_key not in city_news:
                    city_news[c_key] = {
                        "alert": headline[:90] or "Active weather report",
                        "confirmed": True,
                    }
            STATE["news_signals"] = city_news
    except Exception:
        pass

    threads = []
    results = []
    lock = threading.Lock()

    def _worker(station):
        res = _fetch_single_station_forecast(station)
        if res:
            with lock:
                results.append(res)

    for st in AIRPORT_STATIONS:
        t = threading.Thread(target=_worker, args=(st,), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join(timeout=5)

    for k, v in results:
        STATE["model_consensus"][k] = v


def evaluate_weather_edge(question, yes_price):
    q_low = question.lower()
    c_key_match = extract_city_key(question)
    base_conf = 0.72
    matched_city = c_key_match.title() if c_key_match else "Global"
    matched_icao = ""
    mean_max_c = None
    info = None

    for st in AIRPORT_STATIONS:
        c_key = st["city"].lower()
        if c_key in q_low and c_key in STATE["model_consensus"]:
            info = STATE["model_consensus"][c_key]
            base_conf = info["confidence"]
            matched_city = st["city"]
            matched_icao = st["icao"]
            mean_max_c = info.get("mean_max_c")
            break

    metar_boost = 0.0
    if matched_icao and mean_max_c is not None and info is not None and matched_icao in STATE.get("metar_snapshot", {}):
        try:
            obs_val = float(str(STATE["metar_snapshot"][matched_icao]).replace("°C", "").strip())
            if abs(float(mean_max_c) - obs_val) <= 8.0 and float(info.get("spread", 99.0)) <= 2.5:
                metar_boost = 0.02
        except Exception:
            pass

    news_boost = 0.02 if (c_key_match and c_key_match in STATE.get("news_signals", {})) else 0.0
    payout_mult = 1.0 / max(yes_price, 0.01)
    boost = 0.03 if payout_mult >= 6.0 else 0.0
    adj_conf = min(0.95, round(base_conf + boost + metar_boost + news_boost, 2))
    ev = round((adj_conf / max(yes_price, 0.01)) - 1.0, 2)
    return matched_city, adj_conf, ev


def agent_risk_and_size(yes_price, ai_conf, ev, available_cash_override=None, movement_strong=False):
    payout_mult = round(1.0 / max(yes_price, 0.01), 1)
    drawdown_mode = is_in_drawdown_recovery()
    offset_ready = has_offsetting_winners()
    eff_min_conf = max(float(STATE["min_confidence"]), 0.72) if drawdown_mode else float(STATE["min_confidence"])
    add_log("RISK", f"Checking {payout_mult}x | EV +{ev}x | Conf {int(ai_conf*100)}% (Rules: >={int(eff_min_conf*100)}%, Max ${STATE['max_entry_price']:.2f})...")
    if ai_conf < eff_min_conf:
        return False, 0.0, f"Conf {int(ai_conf*100)}% < {int(eff_min_conf*100)}%"
    if ev < STATE["min_ev"]:
        return False, 0.0, f"EV +{ev}x < +{STATE['min_ev']}x"

    add_log("SIZE", "Conviction & movement-aware sizing with capital recovery & open-ended compounding...")
    bal = float(STATE["treasury_pusd"] if available_cash_override is None else available_cash_override)
    tgt = STATE["target_floor"]
    update_target_archive_status(STATE.get("total_equity_usd", bal))

    cf = STATE.get("capital_flow", {})
    if cf.get("flow_state") == "HIGH_EXPOSURE":
        return False, 0.0, f"Exposure {cf.get('exposure_pct')}% >= cap {cf.get('max_exposure_pct')}%"

    min_order_cost = round(5.0 * yes_price, 2)
    conf_scale = max(0.75, min(1.35, float(ai_conf) / 0.72))
    move_mult = 1.25 if (movement_strong and ai_conf >= 0.75) else 1.0
    high_price_cap = (3.50 if movement_strong else 2.50) if drawdown_mode else (3.50 if yes_price >= 0.30 else 7.50)

    if STATE["vault_locked"]:
        surplus = round(max(0.0, STATE.get("total_equity_usd", bal) - tgt), 2)
        if surplus < 0.50:
            return False, 0.0, "Target archived; waiting for >= $0.50 surplus to compound"
        dynamic_cap = max(12.0, round(bal * 0.25, 2))
        stake = min(round(bal * 0.35, 2), round(max(min_order_cost, surplus * 0.22 * conf_scale * move_mult), 2), dynamic_cap, high_price_cap)
    elif drawdown_mode:
        base_rec_pct = 0.14 if (movement_strong or offset_ready) else 0.10
        max_rec_pct = 0.26 if movement_strong else 0.20
        stake = max(min_order_cost, round(bal * base_rec_pct * conf_scale * move_mult, 2))
        stake = min(stake, round(bal * max_rec_pct, 2), high_price_cap)
    else:
        base_pct = ((0.14 if payout_mult >= 7.0 else 0.18) if STATE["ceo_mode"] == "AGGRESSIVE_SPRINT" else 0.13) * move_mult
        stake = max(min_order_cost, round(bal * base_pct * conf_scale, 2))
        stake = min(stake, round(bal * 0.35, 2), high_price_cap)

    if bal < min_order_cost or stake < min_order_cost:
        return False, 0.0, f"FreeCash ${bal:.2f} < 5-share min ${min_order_cost:.2f}"
    return True, stake, f"Approved(conf_scale={conf_scale:.2f}x,move={move_mult:.2f}x,cap=${high_price_cap:.2f})"


def stark_eoa_worker():
    time.sleep(1.0)
    add_log("CHIEF", "Stark-EOA desk low-lag 24/7 mode booting (Fee-Aware Exits + Model/METAR/News Research + Dynamic TP + Recovery Compounding)...")
    init_direct_clob()
    health = run_startup_health_check()
    STATE["live_trading_active"] = LIVE_TRADING_ENV and health["ok"]

    if LIVE_TRADING_ENV and not health["ok"]:
        warn_msg = " | ".join(health["errors"])
        add_log("RISK", f"Startup Health Check paused live orders: {warn_msg}")
        push_activity("HEALTH CHECK", "Live Trading Gated by Health Check", warn_msg)
        notify_boss_manual_close_needed(f"Startup Health Check failed: {warn_msg}")
    else:
        add_log("CHIEF", f"Startup Health Check passed! Live Trading Active = {STATE['live_trading_active']}")

    sync_stark_eoa_portfolio(force_closed=True)
    push_activity(
        "WALLET SYNC",
        f"Stark-EOA Connected | Avail Withdraw: ${STATE['available_to_withdraw_usd']:.2f} | Equity: ${STATE['total_equity_usd']:.2f}",
        STATE["diagnostic_note"],
    )
    bought_tokens = {p["token_id"] for p in STATE["active_positions"] if p.get("token_id")}
    seen_markets = {str(p.get("market", "")).lower()[:38] for p in STATE["active_positions"] if p.get("market")}
    seen_cities = {extract_city_key(p.get("market", "")) for p in STATE["active_positions"] if extract_city_key(p.get("market", ""))}
    last_weather_sync = 0
    last_health_sync = time.time()
    failed_until = {}

    while True:
        if STATE["status"] == "ACTIVE":
            try:
                if time.time() - last_health_sync > 180:
                    health = run_startup_health_check()
                    STATE["live_trading_active"] = LIVE_TRADING_ENV and health["ok"]
                    last_health_sync = time.time()

                sync_stark_eoa_portfolio()
                auto_adapt_rules_for_goal()
                bought_tokens.update(p["token_id"] for p in STATE["active_positions"] if p.get("token_id"))
                seen_markets.update(str(p.get("market", "")).lower()[:38] for p in STATE["active_positions"] if p.get("market"))
                seen_cities = {extract_city_key(p.get("market", "")) for p in STATE["active_positions"] if extract_city_key(p.get("market", ""))}

                if time.time() - last_weather_sync > 240:
                    agent_update_models_and_metar()
                    last_weather_sync = time.time()

                agent_autonomous_profit_book()

                weather_markets = agent_scan_weather_markets()
                candidates = []
                orders_placed_this_cycle = 0
                market_orders_this_cycle = 0
                limit_orders_this_cycle = 0
                running_cash_budget = float(STATE["treasury_pusd"])
                max_city_pos = int(STATE["opportunity_guard"].get("max_same_city_positions", 1) or 1)
                drawdown_mode = is_in_drawdown_recovery()

                for m in weather_markets:
                    question = m.get("question", "")
                    q_key = question.lower()[:38]
                    if q_key and any(b in q_key for b in STATE["blocked_markets"]):
                        continue
                    c_key = extract_city_key(question)
                    if c_key and (c_key in seen_cities or count_city_exposure(c_key) >= max_city_pos):
                        continue
                    raw_tokens = m.get("clobTokenIds", "[]")
                    raw_prices = m.get("outcomePrices", "[]")
                    tokens = json.loads(raw_tokens) if isinstance(raw_tokens, str) else raw_tokens
                    prices = json.loads(raw_prices) if isinstance(raw_prices, str) else raw_prices
                    if not tokens or not prices:
                        continue
                    token_yes = tokens[0]
                    yes_price = round(float(prices[0]), 2)

                    if STATE["min_entry_price"] <= yes_price <= STATE["max_entry_price"]:
                        city_tag, ai_conf, ev = evaluate_weather_edge(question, yes_price)
                        payout_mult = round(1.0 / max(yes_price, 0.01), 1)
                        news_confirmed = bool(c_key and c_key in STATE.get("news_signals", {}))
                        movement_strong = bool(ai_conf >= 0.75 and ev >= 1.50 and (news_confirmed or payout_mult >= 5.0))
                        move_weight = 1.15 if movement_strong else 1.0
                        score = round(ev * ai_conf * move_weight, 3)
                        candidates.append(
                            {
                                "score": score,
                                "token_yes": token_yes,
                                "yes_price": yes_price,
                                "payout_mult": payout_mult,
                                "city_tag": city_tag,
                                "city_key": c_key,
                                "ai_conf": ai_conf,
                                "ev": ev,
                                "movement_strong": movement_strong,
                                "news_confirmed": news_confirmed,
                                "question": question,
                                "q_key": q_key,
                            }
                        )

                candidates.sort(key=lambda x: x["score"], reverse=True)
                in_band_list = [
                    f"{c['question'][:26]}.. @${c['yes_price']:.2f} ({c['payout_mult']}x | EV+{c['ev']}x)"
                    for c in candidates
                ]

                guard = STATE["opportunity_guard"]
                cf = STATE["capital_flow"]
                min_score_req = float(guard.get("min_edge_score", 1.15))
                top_score = candidates[0]["score"] if candidates else 0.0
                enough_opps = len(candidates) >= int(guard.get("min_day_opportunities", 1))
                strong_edge = top_score >= min_score_req

                if not enough_opps or not strong_edge:
                    guard["last_decision"] = (
                        f"SKIP_LOW_OPP(count={len(candidates)},top_score={top_score},req={min_score_req})"
                    )
                    add_log(
                        "RISK",
                        f"Scanning {len(candidates)} setups (top {top_score} vs {min_score_req}) — preserving capital for high-conviction recovery.",
                    )
                elif cf.get("flow_state") == "HIGH_EXPOSURE":
                    guard["last_decision"] = f"SKIP_CAPITAL_FLOW({cf.get('exposure_pct')}%/{cf.get('max_exposure_pct')}%)"
                    add_log(
                        "SIZE",
                        f"Managing exposure ({cf.get('exposure_pct')}%/{cf.get('max_exposure_pct')}%) while driving recovery toward target.",
                    )
                else:
                    guard["last_decision"] = f"EXECUTE_READY(count={len(candidates)},top_score={top_score})"
                    for c in candidates:
                        if orders_placed_this_cycle >= STATE["max_orders_per_cycle"]:
                            break
                        if c["score"] < min_score_req:
                            continue
                        if failed_until.get(c["token_yes"], 0) > time.time():
                            continue
                        if c["token_yes"] in bought_tokens or (c["q_key"] and c["q_key"] in seen_markets):
                            continue
                        if c["city_key"] and (c["city_key"] in seen_cities or count_city_exposure(c["city_key"]) >= max_city_pos):
                            continue
                        if (
                            clob_direct is not None
                            and STATE["live_trading_active"]
                            and (len(STATE["active_positions"]) + orders_placed_this_cycle) < STATE["max_open_positions"]
                            and running_cash_budget >= 0.50
                        ):
                            approved, stake, reason = agent_risk_and_size(
                                c["yes_price"],
                                c["ai_conf"],
                                c["ev"],
                                available_cash_override=running_cash_budget,
                                movement_strong=c["movement_strong"],
                            )
                            if not approved:
                                continue

                            qualifies_market = (c["movement_strong"] and c["score"] >= round(min_score_req + 0.15, 2) and c["ai_conf"] >= 0.75)
                            if qualifies_market and market_orders_this_cycle < 2:
                                order_mode = "MARKET"
                            else:
                                order_mode = "LIMIT"

                            exec_px = (
                                min(STATE["max_entry_price"], round(c["yes_price"] + 0.01, 2))
                                if order_mode == "MARKET"
                                else (max(0.05, round(c["yes_price"] - 0.01, 2)) if c["yes_price"] > 0.10 else c["yes_price"])
                            )
                            shares = max(5.0, float(int(round(stake / max(exec_px, 0.01)))))
                            order_val = round(shares * exec_px, 2)
                            if order_val > running_cash_budget:
                                continue

                            dyn_tp_val = calculate_dynamic_tp(exec_px, confidence=c["ai_conf"], movement_boost=c["movement_strong"])
                            event_ts = utc_now_str()
                            try:
                                with order_lock:
                                    add_log(
                                        "FILLS",
                                        f"{order_mode} BUY {shares} @ ${exec_px:.2f} (TP ${dyn_tp_val:.2f}, {c['payout_mult']}x, conf {int(c['ai_conf']*100)}%, news={'Y' if c['news_confirmed'] else 'N'}) | {event_ts} | {c['city_tag']} | {c['question'][:22]}",
                                    )
                                    res = send_polymarket_order(c["token_yes"], "BUY", exec_px, shares, order_mode=order_mode)
                            except Exception as oe:
                                failed_until[c["token_yes"]] = time.time() + 600
                                full_err = str(oe)
                                add_log("RISK", f"Order rejected: {full_err[:400]}")
                                push_activity("ORDER ERR", "CLOB Order Response", full_err[:600], persistent=True)
                                continue

                            bought_tokens.add(c["token_yes"])
                            if c["q_key"]:
                                seen_markets.add(c["q_key"])
                            if c["city_key"]:
                                seen_cities.add(c["city_key"])
                            orders_placed_this_cycle += 1
                            if order_mode == "MARKET":
                                market_orders_this_cycle += 1
                            else:
                                limit_orders_this_cycle += 1
                            running_cash_budget = round(max(0.0, running_cash_budget - order_val), 2)

                            STATE["session_orders"].insert(
                                0,
                                {
                                    "token_id": c["token_yes"],
                                    "created_ts": time.time(),
                                    "placed_at_utc": event_ts,
                                    "filled_reported": False,
                                    "status_tag": "MARKET/LIVE" if order_mode == "MARKET" else "OPEN LIMIT",
                                    "market": f"{c['question'][:40]} (YES)",
                                    "shares": round(shares, 1),
                                    "entry_price": round(exec_px, 2),
                                    "current_price": round(exec_px, 2),
                                    "stake": order_val,
                                    "value": order_val,
                                    "target": dyn_tp_val,
                                    "unrealized_pnl": 0.0,
                                },
                            )

                            time_label = f"Executed at {event_ts}" if order_mode == "MARKET" else f"Placed at {event_ts} (fills when market hits ${exec_px:.2f})"
                            push_activity(
                                f"{order_mode} ORDER",
                                f"BUY {shares} sh @ ${exec_px:.2f} (TP ${dyn_tp_val:.2f}) = ${order_val:.2f} | {time_label}",
                                f"{c['question']} | FreeCash left: ${running_cash_budget:.2f} | Resp: {str(res)[:55]}",
                                persistent=True,
                            )
                            add_log("FILLS", f"{order_mode} ORDER #{orders_placed_this_cycle} ({event_ts}): {str(res)[:70]}")

                if orders_placed_this_cycle > 0:
                    sync_stark_eoa_portfolio()

                sample_txt = ", ".join(in_band_list[:3]) if in_band_list else "Scanning research-backed setups toward target milestone"
                if not STATE["live_trading_active"]:
                    hc_errs = "; ".join(STATE["health_check"].get("errors", []))
                    status_reason = f"Found {len(in_band_list)} setups | Live Gated ({hc_errs or 'LIVE_TRADING=false'})"
                elif not enough_opps or not strong_edge:
                    status_reason = f"Recovery Focus: {len(in_band_list)} setups (top {top_score} vs {min_score_req})"
                elif cf.get("flow_state") == "HIGH_EXPOSURE":
                    status_reason = f"Exposure {cf.get('exposure_pct')}%/{cf.get('max_exposure_pct')}% -> Recovery & exit active"
                elif STATE["treasury_pusd"] < 0.50:
                    status_reason = f"FreeCash=${STATE['treasury_pusd']:.2f} (need >=$0.50)"
                else:
                    status_reason = f"Found {len(in_band_list)} setups | Placed {orders_placed_this_cycle} (M:{market_orders_this_cycle}/L:{limit_orders_this_cycle}) | FreeCash:${running_cash_budget:.2f}"

                push_activity(
                    "LIVE SCAN",
                    f"Scanned {len(weather_markets)} weather markets | {status_reason}",
                    sample_txt,
                    persistent=False,
                )

                next_m = STATE.get("next_beyond_milestone_usd", 2000.0)
                tgt_state = f"COMPOUNDING(+${STATE['surplus_usd']:.2f} past ${STATE['target_floor']:.2f}->Next:${next_m:g}+)" if STATE["vault_locked"] else f"Recovery/Goal Path: ${STATE['total_equity_usd']:.2f}/${STATE['active_milestone_usd']:g} (Gap ${STATE['remaining_to_goal_usd']:.2f})"
                add_log(
                    "CHIEF",
                    f"Cycle: {len(weather_markets)} mkt ({len(in_band_list)} setups, +{orders_placed_this_cycle} ord) | FreeCash:${STATE['treasury_pusd']:.2f} | {tgt_state}",
                )
            except Exception as e:
                err_str = str(e)
                add_log("RISK", f"Order/Cycle err: {err_str[:600]}")
                push_activity("ORDER ERR", "CLOB Order Response", err_str[:600], persistent=True)

        time.sleep(STATE["cycle_sleep_sec"])


DASHBOARD_HTML = """
<!DOCTYPE html>
<html>
<head>
  <title>STARK-EOA — Self-Evolving 6-Agent Weather Desk</title>
  <style>
* { box-sizing: border-box; }
    html, body { max-width: 100%; overflow-x: hidden; background:#030712; color:#e2e8f0; font-family:'Courier New', monospace; margin:0; padding:12px; }
    .topbar { display:flex; justify-content:space-between; align-items:center; border-bottom:1px solid #1e293b; padding-bottom:10px; flex-wrap:wrap; gap:8px; }
    .badge { background:#064e3b; color:#34d399; padding:4px 9px; border-radius:4px; font-weight:bold; font-size:11px; }
    .kpis { display:grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap:8px; margin-top:10px; }
    .kpi { background:linear-gradient(145deg,#091020,#0f172a); border:1px solid #1e293b; border-left:3px solid #38bdf8; border-radius:6px; padding:8px 10px; min-width:0; }
    .kpi.kpi-target { border-left-color:#a855f7; }
    .kpi.kpi-rem { border-left-color:#f59e0b; }
    .kpi small { color:#94a3b8; font-size:9.8px; display:block; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
    .kpi strong { font-size:14px; color:#f8fafc; display:block; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
    .diag-bar { background:#0f172a; border:1px solid #334155; color:#fde68a; padding:6px 10px; border-radius:6px; font-size:11px; margin-top:8px; overflow-wrap:anywhere; }

    .main-grid { display:grid; grid-template-columns: minmax(290px, 1.08fr) minmax(400px, 1.52fr) minmax(290px, 1.05fr); gap:12px; margin-top:12px; align-items:start; }
    .card { background:#091020; border:1px solid #1e293b; border-radius:8px; padding:12px; min-width:0; overflow:hidden; }
    h3 { margin:0 0 8px 0; color:#38bdf8; font-size:11.5px; letter-spacing:0.9px; border-bottom:1px solid #1e293b; padding-bottom:6px; text-transform:uppercase; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }

    .core-wrap { background:#050b16; border:1px solid #1e293b; border-radius:6px; padding:6px; }
    .active-pill { font-size:11px; color:#94a3b8; text-align:center; background:#040812; padding:5px 8px; border-radius:4px; border:1px solid #1e293b; margin-top:8px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }

    .excel-wrap { overflow-x:auto; border:1px solid #334155; border-radius:4px; background:#050b16; max-width:100%; }
    .excel-table { width:100%; border-collapse:collapse; font-family:'Segoe UI', Tahoma, sans-serif; font-size:11.5px; }
    .excel-table thead th {
      background:#162238; color:#93c5fd; font-weight:700; font-size:10.5px;
      text-transform:uppercase; letter-spacing:0.4px; padding:6px 8px;
      border:1px solid #334155; white-space:nowrap;
    }
    .excel-table tbody td {
      padding:6px 8px; border:1px solid #263349; color:#e2e8f0; vertical-align:middle;
    }
    .excel-table tbody tr:nth-child(even) { background:#0a1324; }
    .excel-table tbody tr:hover { background:#13233f; }
    .num { text-align:right; font-family:'Courier New', monospace; font-weight:600; white-space:nowrap; }
    .pos { color:#34d399; font-weight:bold; }
    .neg { color:#f87171; font-weight:bold; }
    .pill-open { background:#064e3b; color:#34d399; padding:2px 6px; border-radius:3px; font-size:10px; font-weight:bold; white-space:nowrap; }
    .pill-closed { background:#1e293b; color:#cbd5e1; padding:2px 6px; border-radius:3px; font-size:10px; font-weight:bold; white-space:nowrap; }

    .vault-box { background:#060d1b; border:1px solid #1e3a5f; border-radius:6px; padding:9px; margin-top:10px; }
    .avail-banner { display:flex; justify-content:space-between; align-items:center; gap:6px; background:#071829; border:1px solid #0284c7; border-radius:4px; padding:6px 8px; margin-bottom:7px; font-size:11px; }
    .avail-banner strong { color:#34d399; font-size:12px; white-space:nowrap; }
    .w-input { width:100%; background:#030712; border:1px solid #334155; color:#f8fafc; padding:6px 8px; border-radius:4px; font-family:inherit; font-size:11px; margin-bottom:6px; }

    .act-list { max-height:145px; overflow-y:auto; display:flex; flex-direction:column; gap:5px; }
    .act-item { background:#060e1f; border:1px solid #1e293b; border-left:3px solid #34d399; padding:5px 8px; border-radius:4px; font-size:10.5px; overflow-wrap:anywhere; }
    .act-item.order-pin { border-left:3px solid #f59e0b; background:#0c162c; }
    .act-item small { color:#64748b; display:block; font-size:9.5px; }

    .sec-gap { margin-top:10px; }

    @keyframes dashFlow { to { stroke-dashoffset: -24; } }
    @keyframes corePulse {
      0%, 100% { transform: scale(1); filter: drop-shadow(0 0 4px rgba(56,189,248,0.4)); }
      50% { transform: scale(1.06); filter: drop-shadow(0 0 12px rgba(52,211,153,0.9)); }
    }
    @keyframes ringRotate { from { transform: rotate(0deg); } to { transform: rotate(360deg); } }
    .neural-line { stroke-dasharray: 6 6; animation: dashFlow 1.2s linear infinite; opacity: 0.55; }
    .neural-line.active-beam { stroke-width: 3.2; opacity: 1; animation: dashFlow 0.55s linear infinite; filter: drop-shadow(0 0 6px currentColor); }
    .agent-node { transform-box: fill-box; transform-origin: center; transition: all 0.3s ease; }
    .agent-node.node-active { animation: corePulse 1.3s ease-in-out infinite; }
    .orbit-ring { transform-box: fill-box; transform-origin: center; animation: ringRotate 18s linear infinite; }

    button { background:#0284c7; color:white; border:none; padding:6px 10px; border-radius:4px; cursor:pointer; font-family:inherit; font-weight:bold; font-size:11.5px; white-space:nowrap; }
    button:disabled { opacity: 0.6; cursor: not-allowed; }
    .logbox { height:105px; overflow-y:auto; font-size:10.5px; line-height:1.4; color:#94a3b8; background:#040812; padding:7px; border-radius:4px; border:1px solid #1e293b; overflow-wrap:anywhere; }
    .chatbox { height:430px; overflow-y:auto; display:flex; flex-direction:column; gap:8px; margin-bottom:8px; padding-right:2px; }
    .msg-owner { background:#1e293b; color:#f8fafc; padding:8px 10px; border-radius:6px; align-self:flex-end; max-width:92%; font-size:11.5px; overflow-wrap:anywhere; }
    .msg-ceo { background:#0c4a6e; color:#e0f2fe; padding:8px 10px; border-radius:6px; align-self:flex-start; max-width:95%; font-size:11.5px; border-left:3px solid #38bdf8; white-space:pre-wrap; overflow-wrap:anywhere; }
    .chat-input { display:flex; gap:6px; width:100%; }
    .chat-input input { flex:1; min-width:0; background:#040812; border:1px solid #334155; color:#f8fafc; padding:7px 8px; border-radius:4px; font-family:inherit; font-size:11.5px; }

    @media (max-width: 1200px) {
      .kpis { grid-template-columns: repeat(3, minmax(0, 1fr)); }
    }
    @media (max-width: 1120px) {
      .main-grid { grid-template-columns: 1fr; }
      .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
      .chatbox { height:280px; }
    }
  </style>
</head>
<body>
  <div class="topbar">
    <div><strong>⚡ STARK-EOA // SELF-EVOLVING 6-AGENT DESK</strong> &nbsp;<span class="badge" id="status">LIVE</span></div>
    <div style="display:flex; gap:8px; flex-wrap:wrap;">
      <button id="syncBtn" onclick="forceSyncNow()" style="background:#059669;">🔄 Sync Wallet Now</button>
      <button onclick="window.location='/download_tax'">📊 Auto-Tax Excel (.xlsx)</button>
    </div>
  </div>

  <div class="diag-bar" id="diagBar">🔍 Wallet & API Diagnostic: Loading...</div>

  <div class="kpis">
    <div class="kpi"><small>AVAILABLE TO WITHDRAW</small><strong id="availWithdraw" style="color:#34d399;">$0.00</strong></div>
    <div class="kpi"><small>TOTAL ACCOUNT EQUITY</small><strong id="totalEquity" style="color:#f8fafc;">$0.00</strong></div>
    <div class="kpi kpi-target"><small id="targetLbl">OWNER TARGET FLOOR</small><strong id="targetFloor" style="color:#c084fc;">$200.00</strong></div>
    <div class="kpi kpi-rem"><small id="remGoalLbl">REMAINING TO MILESTONE</small><strong id="remGoalVal" style="color:#fbbf24;">$200.00</strong></div>
    <div class="kpi"><small id="livePnlLbl">LIVE OPEN P/L</small><strong id="livePnlKpi" style="color:#34d399;">+$0.00</strong></div>
    <div class="kpi"><small id="deadlineLbl">EDGE & EXPOSURE GUARD</small><strong id="deadlinePace" style="color:#38bdf8; font-size:12.5px;">Edge>=1.15 | Max 65%</strong></div>
  </div>

  <div class="main-grid">
    <div class="card">
      <h3>⬡ 6-AGENT NEURAL CORE</h3>
      <div class="core-wrap">
        <svg viewBox="0 0 320 275" width="100%" height="255">
          <circle class="orbit-ring" cx="160" cy="138" r="114" fill="none" stroke="#1e293b" stroke-width="1.2" stroke-dasharray="4 7"/>
          <line id="beam-SCAN" class="neural-line" x1="160" y1="40" x2="160" y2="138" stroke="#38bdf8" stroke-width="2.2"/>
          <line id="beam-MODELS" class="neural-line" x1="246" y1="88" x2="160" y2="138" stroke="#a855f7" stroke-width="2.2"/>
          <line id="beam-RISK" class="neural-line" x1="246" y1="188" x2="160" y2="138" stroke="#ef4444" stroke-width="2.2"/>
          <line id="beam-FILLS" class="neural-line" x1="160" y1="236" x2="160" y2="138" stroke="#22c55e" stroke-width="2.2"/>
          <line id="beam-SIZE" class="neural-line" x1="74" y1="188" x2="160" y2="138" stroke="#10b981" stroke-width="2.2"/>
          <line id="beam-METAR" class="neural-line" x1="74" y1="88" x2="160" y2="138" stroke="#f59e0b" stroke-width="2.2"/>

          <g id="node-SCAN" class="agent-node"><polygon points="160,15 182,27.5 182,52.5 160,65 138,52.5 138,27.5" fill="#071324" stroke="#38bdf8" stroke-width="2.2"/><text x="160" y="43" fill="#38bdf8" font-size="9.5" text-anchor="middle" font-weight="bold">SCAN</text></g>
          <g id="node-MODELS" class="agent-node"><polygon points="246,63 268,75.5 268,100.5 246,113 224,100.5 224,75.5" fill="#071324" stroke="#a855f7" stroke-width="2.2"/><text x="246" y="91" fill="#a855f7" font-size="8.5" text-anchor="middle" font-weight="bold">MODELS</text></g>
          <g id="node-RISK" class="agent-node"><polygon points="246,163 268,175.5 268,200.5 246,213 224,200.5 224,175.5" fill="#071324" stroke="#ef4444" stroke-width="2.2"/><text x="246" y="191" fill="#ef4444" font-size="9.5" text-anchor="middle" font-weight="bold">RISK</text></g>
          <g id="node-FILLS" class="agent-node"><polygon points="160,211 182,223.5 182,248.5 160,261 138,248.5 138,223.5" fill="#071324" stroke="#22c55e" stroke-width="2.2"/><text x="160" y="239" fill="#22c55e" font-size="9.5" text-anchor="middle" font-weight="bold">FILLS</text></g>
          <g id="node-SIZE" class="agent-node"><polygon points="74,163 96,175.5 96,200.5 74,213 52,200.5 52,175.5" fill="#071324" stroke="#10b981" stroke-width="2.2"/><text x="74" y="191" fill="#10b981" font-size="9.5" text-anchor="middle" font-weight="bold">SIZE</text></g>
          <g id="node-METAR" class="agent-node"><polygon points="74,63 96,75.5 96,100.5 74,113 52,100.5 52,75.5" fill="#071324" stroke="#f59e0b" stroke-width="2.2"/><text x="74" y="91" fill="#f59e0b" font-size="8.5" text-anchor="middle" font-weight="bold">METAR</text></g>
          <g id="node-CHIEF" class="agent-node node-active"><polygon points="160,99 194,118.5 194,157.5 160,177 126,157.5 126,118.5" fill="#111827" stroke="#f8fafc" stroke-width="2.6"/><text x="160" y="135" fill="#f8fafc" font-size="11" text-anchor="middle" font-weight="bold">CHIEF</text><text x="160" y="148" fill="#34d399" font-size="8.5" text-anchor="middle">CEO CORE</text></g>
        </svg>
      </div>
      <div class="active-pill">
        ACTIVE MODULE: <strong id="activeAgentLabel" style="color:#34d399;">CHIEF</strong>
      </div>

      <div class="vault-box">
        <h3 style="margin-bottom:6px; color:#fb923c;">🦊 WITHDRAW TO METAMASK (POLYGON)</h3>
        <div class="avail-banner">
          <span>Available:</span>
          <strong id="panelAvailWithdraw">$0.00</strong>
        </div>
        <div style="display:flex; justify-content:space-between; align-items:center; gap:4px; margin-bottom:5px;">
          <span style="font-size:10px; color:#94a3b8;">MetaMask 0x Address:</span>
          <button type="button" style="padding:2px 6px; font-size:10px; background:#334155;" onclick="fillMyMetaMask()">🦊 Use MetaMask</button>
        </div>
        <input class="w-input" id="witTo" placeholder="Paste MetaMask 0x Address..." />
        <div style="display:flex; gap:6px;">
          <input class="w-input" id="witAmt" type="number" step="0.1" placeholder="Amount ($)" style="flex:1; min-width:0;" />
          <select class="w-input" id="witTok" style="width:84px;">
            <option value="USDC.e">USDC.e</option>
            <option value="USDC">USDC</option>
          </select>
        </div>
        <button style="width:100%; background:#ea580c;" onclick="submitWithdraw()">🦊 Withdraw to MetaMask</button>
        <div id="witStatus" style="font-size:10px; color:#fde68a; margin-top:4px; overflow-wrap:anywhere;"></div>
      </div>
    </div>

    <div class="card">
      <h3>📡 LIVE WALLET & STARK DECISION ACTIVITY</h3>
      <div class="act-list" id="activityFeed">
        <div class="act-item">Syncing live wallet & market activity...</div>
      </div>

      <h3 class="sec-gap">🟢 LIVE OPEN POSITIONS & LIMIT ORDERS (<span id="openCount">0</span>)</h3>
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

      <h3 class="sec-gap">✅ CLOSED TRADES LEDGER (<span id="closedCount">0</span>)</h3>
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

      <h3 class="sec-gap">🖥️ LIVE NEURAL TERMINAL STREAM</h3>
      <div class="logbox" id="logs"></div>
    </div>

    <div class="card">
      <h3>👔 OWNER ↔ CHIEF CEO STRATEGY DESK</h3>
      <div class="chatbox" id="chatbox"></div>
      <div class="chat-input">
        <input type="text" id="ceoInput" placeholder="target / deadline / recovery / close..." onkeydown="if(event.key==='Enter') sendCeoCmd()" />
        <button id="sendBtn" onclick="sendCeoCmd()">Send</button>
      </div>
    </div>
  </div>

<script>
let lastChatLen = 0;
let mySignerAddr = '';
const AGENTS = ['SCAN', 'MODELS', 'RISK', 'FILLS', 'SIZE', 'METAR', 'CHIEF'];
let visualCycleIdx = 0;

async function fillMyMetaMask() {
  if (window.ethereum) {
    try {
      const accounts = await window.ethereum.request({ method: 'eth_requestAccounts' });
      if (accounts && accounts[0]) {
        document.getElementById('witTo').value = accounts[0];
        return;
      }
    } catch (e) {}
  }
  if (mySignerAddr) {
    document.getElementById('witTo').value = mySignerAddr;
  }
}

async function submitWithdraw() {
  const to = document.getElementById('witTo').value.trim();
  const amt = parseFloat(document.getElementById('witAmt').value || '0');
  const tok = document.getElementById('witTok').value;
  const st = document.getElementById('witStatus');
  st.innerText = '⏳ MetaMask address par Polygon USDC transfer bhej rahe hain...';
  const res = await fetch('/api/withdraw', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({to, amount: amt, token: tok})
  });
  const d = await res.json();
  st.innerText = d.ok ? ('✅ Sent to MetaMask! ' + d.message) : ('❌ ' + d.message);
  await refresh();
}

async function forceSyncNow() {
  const btn = document.getElementById('syncBtn');
  btn.disabled = true;
  btn.innerText = '⏳ Syncing...';
  try {
    await fetch('/api/sync_now', {method: 'POST'});
    await refresh();
    btn.innerText = '✅ Synced!';
  } catch (e) {
    btn.innerText = '❌ Sync Error';
  } finally {
    setTimeout(() => {
      btn.disabled = false;
      btn.innerText = '🔄 Sync Wallet Now';
    }, 1000);
  }
}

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

setInterval(() => {
  const pulseAgent = AGENTS[visualCycleIdx % AGENTS.length];
  visualCycleIdx++;
  highlightAgentVisual(pulseAgent);
}, 1200);

async function refresh() {
  const res = await fetch('/api/state');
  const d = await res.json();
  if (d.signer_wallet) mySignerAddr = d.signer_wallet;
  document.getElementById('status').innerText = d.live_trading_active ? 'LIVE TRADING' : d.status;
  document.getElementById('diagBar').innerText = '🔍 ' + d.diagnostic_note;
  const availW = (d.available_to_withdraw_usd !== undefined ? d.available_to_withdraw_usd : d.treasury_pusd);
  const eqVal = (d.total_equity_usd || (d.treasury_pusd + d.portfolio_value_usd));
  const tgtVal = Number(d.target_floor || 200);
  const nextBeyond = Number(d.next_beyond_milestone_usd || 2000);
  const remVal = (d.remaining_to_goal_usd !== undefined ? Number(d.remaining_to_goal_usd) : Math.max(0, tgtVal - eqVal));
  const progPct = (d.goal_progress_pct !== undefined ? Number(d.goal_progress_pct) : (tgtVal > 0 ? Math.min(100, (eqVal / tgtVal) * 100) : 100));

  document.getElementById('availWithdraw').innerText = `$${availW.toFixed(2)}`;
  document.getElementById('panelAvailWithdraw').innerText = `$${availW.toFixed(2)}`;
  document.getElementById('totalEquity').innerText = `$${eqVal.toFixed(2)} ($${d.portfolio_value_usd.toFixed(2)})`;

  document.getElementById('targetLbl').innerText = d.vault_locked ? `FLOOR LOCKED -> $${nextBeyond.toLocaleString()}+` : 'OWNER TARGET FLOOR';
  document.getElementById('targetFloor').innerText = `$${tgtVal.toFixed(2)}` + (d.vault_locked ? ` (+$${(d.surplus_usd || 0).toFixed(2)})` : '');

  const remEl = document.getElementById('remGoalVal');
  if (d.vault_locked) {
    document.getElementById('remGoalLbl').innerText = `NEXT MILESTONE $${nextBeyond.toLocaleString()} (${progPct.toFixed(0)}%)`;
    remEl.innerText = `$${remVal.toFixed(2)}`;
    remEl.style.color = '#34d399';
  } else {
    document.getElementById('remGoalLbl').innerText = `REMAINING TO GOAL (${progPct.toFixed(0)}%)`;
    remEl.innerText = `$${remVal.toFixed(2)}`;
    remEl.style.color = '#fbbf24';
  }

  const livePnl = Number(d.unrealized_pnl_total || 0);
  const pnlEl = document.getElementById('livePnlKpi');
  pnlEl.innerText = `${livePnl >= 0 ? '+' : ''}$${livePnl.toFixed(2)}`;
  pnlEl.style.color = livePnl >= 0 ? '#34d399' : '#f87171';

  const og = d.opportunity_guard || {};
  const minEdge = (og.min_edge_score !== undefined ? og.min_edge_score : 1.15).toFixed(2);
  const maxExp = (og.max_exposure_pct !== undefined ? og.max_exposure_pct : 65.0).toFixed(0);
  document.getElementById('deadlineLbl').innerText = 'EDGE & EXPOSURE GUARD';
  document.getElementById('deadlinePace').innerText = `Edge>=${minEdge} | Max ${maxExp}%`;

  document.getElementById('activeAgentLabel').innerText = d.active_agent;
  highlightAgentVisual(d.active_agent);

  const af = document.getElementById('activityFeed');
  const pinnedHtml = (d.order_alerts || []).map(item => `
    <div class="act-item order-pin">
      <small>${item.time} • <strong>📌 ${item.badge}</strong></small>
      <strong>${item.title}</strong>
      <div style="color:#fde68a; font-size:10px;">${item.detail}</div>
    </div>`).join('');
  const normalHtml = (d.live_activity_feed || []).map(item => `
    <div class="act-item">
      <small>${item.time} • <strong>${item.badge}</strong></small>
      <strong>${item.title}</strong>
      <div style="color:#94a3b8; font-size:10px;">${item.detail}</div>
    </div>`).join('');
  if (pinnedHtml || normalHtml) {
    af.innerHTML = pinnedHtml + normalHtml;
  }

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
      <td class="num">$${Number(p.target || 0).toFixed(2)}</td>
      <td class="num ${p.unrealized_pnl >= 0 ? 'pos' : 'neg'}">${p.unrealized_pnl >= 0 ? '+' : ''}$${p.unrealized_pnl.toFixed(2)}</td>
    </tr>`).join('') : '<tr><td colspan="8" style="text-align:center; color:#94a3b8;">Scanning high-edge setups toward target milestone...</td></tr>';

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

setInterval(refresh, 1500);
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
    compute_deadline_plan()
    return jsonify(STATE)


@app.route("/api/sync_now", methods=["POST"])
def api_sync_now():
    run_startup_health_check()
    sync_stark_eoa_portfolio(force_closed=True)
    return jsonify({"ok": True})


@app.route("/api/withdraw", methods=["POST"])
def api_withdraw():
    data = request.get_json() or {}
    to_addr = str(data.get("to", "")).strip()
    amt = float(data.get("amount", 0))
    tok = str(data.get("token", "USDC.e")).strip()
    ok, msg = execute_polygon_usdc_withdrawal(to_addr, amt, tok)
    return jsonify({"ok": ok, "message": msg})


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


def live_sync_loop():
    time.sleep(4)
    while True:
        try:
            if clob_direct is not None:
                sync_stark_eoa_portfolio()
        except Exception as e:
            add_log("RISK", f"live sync err: {str(e)[:120]}")
        time.sleep(3)


threading.Thread(target=stark_eoa_worker, daemon=True).start()
threading.Thread(target=live_sync_loop, daemon=True).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
