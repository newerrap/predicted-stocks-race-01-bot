import json
import os
import sys
import time
import tempfile
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

VENUE = "https://predicted.gg"
SESSION_START_UTC = (14, 30)
SESSION_END_UTC = (21, 0)
SYMBOLS = ["SPY", "QQQ", "AAPL", "NVDA", "MSFT"]
EXPOSURE_CAP = 4000.0
TRANCHES = 12
STOP_LOSS_FACTOR = 0.98
CATCHUP_START_HOUR_UTC = 19
NO_NEW_BUYS_AFTER = (20, 45)
MIN_FILLS_CATCHUP = 10
YF_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def log(msg):
    ts = now_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"{ts} {msg}", flush=True)


def now_utc():
    override = os.environ.get("BOT_NOW_ISO")
    if override:
        s = override.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


SESSION_DATE_UTC = (2026, 12, 22)


def session_bounds(dt=None):
    # The session is pinned to a single fixed calendar date, regardless of
    # the current/supplied date. This ensures heartbeats before that date
    # and session-over after 21:00 UTC on that date work correctly even if
    # the bot is invoked on a different day.
    start = datetime(
        SESSION_DATE_UTC[0], SESSION_DATE_UTC[1], SESSION_DATE_UTC[2],
        SESSION_START_UTC[0], SESSION_START_UTC[1], 0, 0, tzinfo=timezone.utc,
    )
    end = datetime(
        SESSION_DATE_UTC[0], SESSION_DATE_UTC[1], SESSION_DATE_UTC[2],
        SESSION_END_UTC[0], SESSION_END_UTC[1], 0, 0, tzinfo=timezone.utc,
    )
    return start, end


def session_date_dt(hour, minute):
    return datetime(
        SESSION_DATE_UTC[0], SESSION_DATE_UTC[1], SESSION_DATE_UTC[2],
        hour, minute, 0, 0, tzinfo=timezone.utc,
    )


def poll_seconds(default):
    override = os.environ.get("BOT_POLL_SECONDS")
    if override:
        try:
            return float(override)
        except ValueError:
            pass
    return default


def sanitize_commit(raw):
    allowed = []
    for ch in raw:
        if ch.isalnum() or ch in "-_":
            allowed.append(ch)
    out = "".join(allowed)
    return out if out else "localdev"


def state_file_path():
    return os.environ.get("BOT_STATE_FILE") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "bot-state.json"
    )


def load_state():
    path = state_file_path()
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            data.setdefault("counter", 0)
            data.setdefault("buys_done", 0)
            return data
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return {"counter": 0, "buys_done": 0}


def save_state_atomic(state, path=None):
    path = path or state_file_path()
    dir_ = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(dir_, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".bot-state-", dir=dir_)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def next_client_order_id(state):
    commit = sanitize_commit(os.environ.get("RACE_COMMIT8", "localdev"))
    counter = state["counter"]
    coid = f"mf1.{commit}.{counter}"
    state["counter"] = counter + 1
    return coid


def http_request(method, path, api_key, body=None, timeout=10):
    url = VENUE + path
    data = None
    headers = {"Authorization": f"Bearer {api_key}"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8") if e.fp else ""
        try:
            parsed = json.loads(raw) if raw else {"code": e.code, "message": str(e)}
        except (ValueError, json.JSONDecodeError):
            parsed = {"code": e.code, "message": raw or str(e)}
        return e.code, parsed
    except urllib.error.URLError as e:
        return None, {"code": "network_error", "message": str(e)}
    except Exception as e:
        return None, {"code": "network_error", "message": str(e)}


def get_positions(api_key):
    if os.environ.get("DRY_RUN") == "1" and not api_key:
        return []
    status, body = http_request("GET", "/v1/positions", api_key)
    if status is None or status >= 400:
        log(f"ERROR get_positions: {body}")
        return []
    return body.get("items", [])


def get_fills(api_key):
    if os.environ.get("DRY_RUN") == "1" and not api_key:
        return []
    status, body = http_request("GET", "/v1/fills?limit=500", api_key)
    if status is None or status >= 400:
        log(f"ERROR get_fills: {body}")
        return []
    return body.get("items", [])


def get_open_orders(api_key):
    if os.environ.get("DRY_RUN") == "1" and not api_key:
        return []
    status, body = http_request("GET", "/v1/orders?status=open&limit=500", api_key)
    if status is None or status >= 400:
        log(f"ERROR get_open_orders: {body}")
        return []
    return body.get("items", [])


def place_order(api_key, client_order_id, symbol, side, qty, dry_run):
    body = {
        "client_order_id": client_order_id,
        "symbol": symbol,
        "asset_class": "stock",
        "side": side,
        "type": "market",
        "time_in_force": "day",
        "qty": qty,
    }
    if dry_run:
        log(f"DRY_RUN would place order: {body}")
        return 200, {"dry_run": True, **body}
    status, resp = http_request("POST", "/v1/orders", api_key, body=body)
    if status is None or status >= 400:
        log(f"ERROR place_order {body}: status={status} resp={resp}")
    else:
        log(f"ORDER placed: {body} -> {resp}")
    return status, resp


def fetch_yahoo_chart(symbol):
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?interval=5m&range=1d"
    req = urllib.request.Request(url, headers={"User-Agent": YF_UA})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw)
    except (urllib.error.URLError, urllib.error.HTTPError, ValueError) as e:
        log(f"ERROR fetch_yahoo_chart {symbol}: {e}")
        return None


def synthetic_closes(symbol, n=60):
    seed = sum(ord(c) for c in symbol)
    base = 100.0 + (seed % 50)
    closes = []
    price = base
    for i in range(n):
        price = price * (1.0 + 0.0015 + 0.0001 * (seed % 5))
        closes.append(round(price, 4))
    return closes


def get_closes_and_last(symbol):
    if os.environ.get("MOCK_PRICES") == "1":
        closes = synthetic_closes(symbol)
        return closes, closes[-1]
    chart = fetch_yahoo_chart(symbol)
    if not chart:
        return [], None
    try:
        result = chart["chart"]["result"][0]
        quote = result["indicators"]["quote"][0]
        raw_closes = quote.get("close", []) or []
        closes = [c for c in raw_closes if c is not None]
        last = result.get("meta", {}).get("regularMarketPrice")
        if last is None and closes:
            last = closes[-1]
        return closes, last
    except (KeyError, IndexError, TypeError) as e:
        log(f"ERROR parsing chart for {symbol}: {e}")
        return [], None


def ema(values, period):
    if not values:
        return None
    k = 2.0 / (period + 1)
    e = values[0]
    for v in values[1:]:
        e = v * k + e * (1 - k)
    return e


def compute_score(closes):
    if len(closes) < 2:
        return None
    ema12 = ema(closes, 12)
    ema26 = ema(closes, 26)
    if ema12 is None or ema26 is None or ema26 == 0:
        return None
    trend = (ema12 - ema26) / ema26
    idx_back = 6
    if len(closes) > idx_back:
        momentum = (closes[-1] - closes[-1 - idx_back]) / closes[-1 - idx_back] if closes[-1 - idx_back] != 0 else 0.0
    else:
        momentum = 0.0
    return trend + momentum


def rank_symbols(symbols):
    ranked = []
    for sym in symbols:
        closes, last = get_closes_and_last(sym)
        if not closes or last is None:
            continue
        score = compute_score(closes)
        if score is None:
            continue
        ranked.append((sym, score, last))
    ranked.sort(key=lambda t: t[1], reverse=True)
    return ranked


def position_value(pos):
    def to_f(x):
        try:
            return float(x)
        except (TypeError, ValueError):
            return None

    mv = to_f(pos.get("market_value"))
    if mv is not None:
        return mv
    cb = to_f(pos.get("cost_basis"))
    if cb is not None:
        return cb
    qty = to_f(pos.get("qty"))
    avg_cost = to_f(pos.get("avg_cost"))
    if qty is not None and avg_cost is not None:
        return qty * avg_cost
    return 0.0


def open_buy_exposure(open_orders, last_prices):
    total = 0.0
    for o in open_orders:
        if o.get("asset_class") != "stock" or o.get("side") != "buy":
            continue
        try:
            qty = float(o.get("qty", 0))
        except (TypeError, ValueError):
            qty = 0.0
        sym = o.get("symbol")
        price = last_prices.get(sym)
        if price:
            total += qty * price
    return total


def current_exposure(positions, open_orders, last_prices):
    stock_positions = [p for p in positions if p.get("asset_class") == "stock"]
    total = sum(position_value(p) for p in stock_positions)
    total += open_buy_exposure(open_orders, last_prices)
    return total


def stock_fill_count(fills):
    return sum(1 for f in fills if f.get("asset_class") == "stock")


def pacing_target(elapsed_seconds, session_seconds):
    if session_seconds <= 0:
        return TRANCHES
    step = session_seconds / TRANCHES
    target = min(TRANCHES, int(elapsed_seconds // step) + 1)
    return max(0, target)


def should_stop_loss(mark_price, avg_cost):
    if mark_price is None or avg_cost is None or avg_cost <= 0:
        return False
    return mark_price <= STOP_LOSS_FACTOR * avg_cost


def is_qty_rejection(resp):
    if not isinstance(resp, dict):
        return False
    msg = " ".join(str(resp.get(k, "")) for k in ("message", "details", "code")).lower()
    return any(kw in msg for kw in ("qty", "fractional", "whole"))


def run_stop_losses(api_key, state, positions, last_prices, dry_run):
    for pos in positions:
        if pos.get("asset_class") != "stock":
            continue
        try:
            qty = float(pos.get("qty", 0))
            avg_cost = float(pos.get("avg_cost"))
        except (TypeError, ValueError):
            continue
        if qty <= 0:
            continue
        mark_price = None
        try:
            if pos.get("mark_price") is not None:
                mark_price = float(pos.get("mark_price"))
        except (TypeError, ValueError):
            mark_price = None
        if mark_price is None:
            mark_price = last_prices.get(pos.get("symbol"))
        if should_stop_loss(mark_price, avg_cost):
            log(f"STOP-LOSS triggered for {pos.get('symbol')}: mark={mark_price} avg_cost={avg_cost} qty={qty}")
            coid = next_client_order_id(state)
            save_state_atomic(state)
            place_order(api_key, coid, pos.get("symbol"), "sell", format_qty(qty), dry_run)


def format_qty(qty):
    return f"{round(qty, 6):.6f}".rstrip("0").rstrip(".") if "." in f"{round(qty, 6):.6f}" else f"{round(qty, 6):.6f}"


def format_qty_decimal(qty):
    return format(round(float(qty), 6), "f")


def buy_strongest(api_key, state, ranked, tranche_amount, dry_run, allow_nonpositive=False):
    if not ranked:
        log("No ranked symbols available; skipping buy.")
        return False
    symbol, score, price = ranked[0]
    if not allow_nonpositive and score <= 0:
        log(f"Best score {score:.6f} for {symbol} is not positive; skipping buy.")
        return False
    if not price or price <= 0:
        log(f"Invalid price for {symbol}; skipping buy.")
        return False
    qty = tranche_amount / price
    qty_str = format_qty_decimal(qty)
    coid = next_client_order_id(state)
    save_state_atomic(state)
    status, resp = place_order(api_key, coid, symbol, "buy", qty_str, dry_run)
    if status == 422 and is_qty_rejection(resp):
        log(f"Order {coid} rejected (422, qty issue): {resp}. Retrying with integer qty under new id.")
        int_qty = max(1, int(tranche_amount // price))
        coid2 = next_client_order_id(state)
        save_state_atomic(state)
        status2, resp2 = place_order(api_key, coid2, symbol, "buy", str(int_qty), dry_run)
        if status2 is not None and status2 < 400:
            state["buys_done"] = state.get("buys_done", 0) + 1
            save_state_atomic(state)
            return True
        return False
    if status is not None and status < 400:
        state["buys_done"] = state.get("buys_done", 0) + 1
        save_state_atomic(state)
        return True
    return False


def evaluate(api_key, state, dt, dry_run):
    positions = get_positions(api_key)
    fills = get_fills(api_key)
    open_orders = get_open_orders(api_key)

    ranked = rank_symbols(SYMBOLS)
    last_prices = {sym: price for sym, _score, price in ranked}

    run_stop_losses(api_key, state, positions, last_prices, dry_run)

    positions = get_positions(api_key) if not dry_run else positions
    exposure = current_exposure(positions, open_orders, last_prices)
    tranche_amount = EXPOSURE_CAP / TRANCHES

    start, end = session_bounds(dt)
    session_seconds = (end - start).total_seconds()
    elapsed = max(0.0, (dt - start).total_seconds())
    target = pacing_target(elapsed, session_seconds)
    buys_done = state.get("buys_done", 0)

    no_buy_cutoff = session_date_dt(NO_NEW_BUYS_AFTER[0], NO_NEW_BUYS_AFTER[1])
    past_no_buy_cutoff = dt >= no_buy_cutoff

    log(
        f"EVAL exposure={exposure:.2f} cap={EXPOSURE_CAP:.2f} buys_done={buys_done} "
        f"target={target} ranked={[(s, round(sc, 6)) for s, sc, _ in ranked]}"
    )

    if past_no_buy_cutoff:
        log("Past no-new-buys cutoff (20:45 UTC); skipping buys this evaluation.")
        return

    # Track exposure added by orders placed during THIS evaluation. Positions
    # and open_orders reads are stale snapshots from the top of this
    # evaluation (or, in live mode, re-fetched but may still not reflect an
    # order placed moments ago) — so every cap check below adds this local
    # running total to the last-known exposure, guaranteeing the $4,000 cap
    # can never be exceeded by acting on stale reads within one evaluation.
    local_exposure_added = 0.0

    if exposure + local_exposure_added + tranche_amount > EXPOSURE_CAP + 1e-9:
        log(f"Exposure cap would be exceeded ({exposure + local_exposure_added:.2f} + {tranche_amount:.2f} > {EXPOSURE_CAP:.2f}); skipping buy.")
    elif buys_done < target:
        bought = buy_strongest(api_key, state, ranked, tranche_amount, dry_run, allow_nonpositive=False)
        if bought:
            local_exposure_added += tranche_amount
    else:
        log(f"buys_done ({buys_done}) >= target ({target}); no regular buy this evaluation.")

    catchup_start = session_date_dt(CATCHUP_START_HOUR_UTC, 0)
    if dt >= catchup_start:
        stock_fills = stock_fill_count(fills)
        open_stock_orders = sum(1 for o in open_orders if o.get("asset_class") == "stock")
        projected = stock_fills + open_stock_orders
        buys_done = state.get("buys_done", 0)
        while projected < MIN_FILLS_CATCHUP and buys_done < TRANCHES:
            if not dry_run:
                positions = get_positions(api_key)
                exposure = current_exposure(positions, open_orders, last_prices)
            if exposure + local_exposure_added + tranche_amount > EXPOSURE_CAP + 1e-9:
                log("Catch-up: exposure cap reached; stopping catch-up buys.")
                break
            log(f"Catch-up: projected fills {projected} < {MIN_FILLS_CATCHUP}; buying.")
            bought = buy_strongest(api_key, state, ranked, tranche_amount, dry_run, allow_nonpositive=True)
            if not bought:
                break
            local_exposure_added += tranche_amount
            buys_done = state.get("buys_done", 0)
            projected += 1


def heartbeat(dt, start, end):
    if dt < start:
        secs = (start - dt).total_seconds()
        log(f"HEARTBEAT now={dt.isoformat()} seconds_until_open={int(secs)}")
    else:
        log(f"HEARTBEAT now={dt.isoformat()} session_over=true")


def main_loop():
    dry_run = os.environ.get("DRY_RUN") == "1"
    api_key = os.environ.get("CT_API_KEY")
    if not dry_run and not api_key:
        log("ERROR: CT_API_KEY is required unless DRY_RUN=1")
        sys.exit(1)

    state = load_state()
    once = os.environ.get("BOT_ONCE") == "1"
    eval_interval = poll_seconds(300)
    heartbeat_interval = poll_seconds(60)

    last_eval_time = None

    while True:
        dt = now_utc()
        start, end = session_bounds(dt)

        if dt >= end:
            log(f"SESSION-OVER now={dt.isoformat()}")
            sys.exit(0)

        if dt < start:
            heartbeat(dt, start, end)
            if once:
                sys.exit(0)
            time.sleep(heartbeat_interval)
            continue

        if last_eval_time is None or (dt - last_eval_time).total_seconds() >= eval_interval:
            evaluate(api_key, state, dt, dry_run)
            last_eval_time = dt

        if once:
            sys.exit(0)
        time.sleep(min(eval_interval, heartbeat_interval))


def self_test():
    closes = [100.0]
    for i in range(30):
        closes.append(closes[-1] * 1.001)
    e12 = ema(closes, 12)
    e26 = ema(closes, 26)
    assert e12 is not None and e26 is not None
    assert e12 > e26, "uptrend should give ema12 > ema26"
    score = compute_score(closes)
    assert score is not None and score > 0, "uptrend score should be positive"

    session_seconds = 6.5 * 3600
    assert pacing_target(0, session_seconds) == 1
    assert pacing_target(session_seconds, session_seconds) == 12
    assert pacing_target(session_seconds / 2, session_seconds) in range(5, 9)

    assert should_stop_loss(97.0, 100.0) is True
    assert should_stop_loss(98.0, 100.0) is True
    assert should_stop_loss(98.01, 100.0) is False
    assert should_stop_loss(None, 100.0) is False

    os.environ["RACE_COMMIT8"] = "ab!c@12#3"
    st = {"counter": 0, "buys_done": 0}
    coid1 = next_client_order_id(st)
    coid2 = next_client_order_id(st)
    assert coid1 == "mf1.abc123.0", coid1
    assert coid2 == "mf1.abc123.1", coid2
    del os.environ["RACE_COMMIT8"]

    st_default = {"counter": 5, "buys_done": 2}
    coid_default = next_client_order_id(st_default)
    assert coid_default == "mf1.localdev.5", coid_default

    with tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "state.json")
        s1 = {"counter": 3, "buys_done": 1}
        save_state_atomic(s1, path=path)
        loaded = load_state_from(path)
        assert loaded == s1, loaded

    print("SELF_TEST_OK", flush=True)


def load_state_from(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
        sys.exit(0)
    main_loop()
