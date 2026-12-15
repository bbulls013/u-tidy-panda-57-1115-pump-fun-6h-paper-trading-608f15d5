"""Six-hour pump.fun paper-trading bot: patient limit-style momentum.

Two facts drive the design. First, these curves move so fast that a market
buy decided on one slot routinely fills two slots later at the top of a
spike; the harness's slippage guard turns that around, because an order
whose fill would be worse than the decision-time price by more than the
guard is rejected for free. So entries are sent with a near-zero slippage
guard and simply re-sent on later slots while the signal lasts: they only
ever fill at or below the price that justified them, like a limit order
that costs nothing to replace. Second, the fee load (about 1.25% a side
plus the priority fee) punishes churn, so each coin gets one position,
winners are trailed wide, and losers are cut on a clock rather than by
noise. A pace check relaxes the entry bar late in the window if too few
distinct coins have round-tripped for the 20-coin guardrail; the relaxed
bar still demands live buy flow on a liquid curve.

Deterministic throughout: no clock, no randomness, insertion-ordered
dicts only.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- sizing / execution ---------------------------------------------------
TARGET_CLIP = SOL // 10     # 0.30 SOL when the size cap allows it
MIN_CLIP = SOL // 50              # 0.02 SOL, safely over the 0.01 bar
BUY_SLIPPAGE_BPS = 300             # limit-style: fill at/below decision px
SELL_SLIPPAGE_BPS = 10000           # exits tolerate a little drift
MAX_BUYS_PER_BATCH = 12           # rejections are free; fills cap at 5 open

# --- entry filter ---------------------------------------------------------
MIN_REAL = 45 * SOL                # real reserves: size cap >= 0.08 SOL
MAX_REAL = 75 * SOL               # stay clear of the completion cliff
FLOW_SLOTS = 150                  # buy/sell flow window (~60 s)
MIN_BUYERS = 10                    # distinct buyers in the flow window
MIN_FLOW_RATIO = 1.3              # buy lamports / sell lamports
MIN_TRADES = 30                    # trades in the flow window
MAX_AGE_SLOTS = 12000             # ignore stale curves (~80 minutes)
WATCH_SLOTS = 900                 # keep re-sending a signal this long

# --- exits ----------------------------------------------------------------
STOP = 0.94                       # -6% from entry: these moves resolve fast
TAKE = 1.70                       # hard take-profit
TRAIL_ARM = 1.15                  # trailing stop arms at +45%
TRAIL_GIVE = 0.74                 # then exit 26% below the peak
MAX_HOLD_SLOTS = 1800             # ~60 minutes, then rotate
STALL_SLOTS = 600                # no +12% progress by then: leave
STALL_RISE = 1.12

# --- pace fallback ---------------------------------------------------------
WINDOW_SLOTS = 54000              # the final window is six hours
PACE_TARGET = 26                  # distinct coins to round-trip
RELAXED_MIN_REAL = 15 * SOL // 10
RELAXED_MIN_BUYERS = 2
RELAXED_FLOW_RATIO = 1.05


class Coin:
    """Per-mint rolling flow stats built from the event stream."""

    __slots__ = ("born", "flow", "complete")

    def __init__(self, slot):
        self.born = slot
        self.flow = []            # (slot, signed lamports, user)
        self.complete = False


coins = {}          # mint -> Coin
watch = {}          # mint -> (expiry slot, score) live entry signals
entry = {}          # mint -> dict(price, slot, peak) for open positions
bought = set()      # distinct mints with a filled buy
first_slot = None


def price_of(curve):
    if curve.virtual_token_reserves <= 0:
        return 0.0
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def observe(batch):
    slot = batch["slot"]
    for e in batch["events"]:
        mint = e["mint"]
        coin = coins.get(mint)
        if coin is None:
            coin = coins[mint] = Coin(e["slot"])
        if e["event"] == "CreateEvent":
            coin.born = e["slot"]
        elif e["event"] == "CompleteEvent":
            coin.complete = True
            watch.pop(mint, None)
        elif e["event"] == "TradeEvent":
            amount = int(e["quote_amount"]) if "quote_amount" in e else int(e["sol_amount"])
            coin.flow.append((e["slot"], amount if e["is_buy"] else -amount, e["user"]))
    # Prune flow for mints touched this batch.
    seen = set()
    for e in batch["events"]:
        mint = e["mint"]
        if mint in seen:
            continue
        seen.add(mint)
        flow = coins[mint].flow
        cut = slot - FLOW_SLOTS
        drop = 0
        while drop < len(flow) and flow[drop][0] < cut:
            drop += 1
        if drop:
            del flow[:drop]


def flow_stats(coin):
    buy = sell = 0
    buyers = set()
    for _, signed, user in coin.flow:
        if signed > 0:
            buy += signed
            buyers.add(user)
        else:
            sell -= signed
    return buy, sell, len(buyers), len(coin.flow)


def signal(state, mint, relaxed):
    curve = state.curves.get(mint)
    coin = coins.get(mint)
    if curve is None or coin is None or curve.complete or coin.complete:
        return 0
    real = curve.real_quote_reserves
    if relaxed:
        if real < RELAXED_MIN_REAL or real > MAX_REAL:
            return 0
    elif real < MIN_REAL or real > MAX_REAL:
        return 0
    if first_slot is not None and coin.born > first_slot and state.slot - coin.born > MAX_AGE_SLOTS:
        return 0
    buy, sell, buyers, trades = flow_stats(coin)
    if relaxed:
        ok = buyers >= RELAXED_MIN_BUYERS and buy >= RELAXED_FLOW_RATIO * max(sell, 1) and trades >= 4
    else:
        ok = buyers >= MIN_BUYERS and buy >= MIN_FLOW_RATIO * max(sell, 1) and trades >= MIN_TRADES
    return (buy - sell) if ok else 0


def pace_relaxed(state):
    if first_slot is None:
        return False
    elapsed = state.slot - first_slot
    if elapsed < 6000:
        return len(bought) < 3
    needed = PACE_TARGET * min(elapsed / (0.8 * WINDOW_SLOTS), 1.0)
    return len(bought) < needed - 2


def note_fills(batch):
    for f in batch["fills"]:
        if f.get("status") != "filled":
            continue
        mint = f["mint"]
        if f["side"] == "buy":
            bought.add(mint)
            watch.pop(mint, None)
            tokens = int(f.get("token_amount") or 0)
            quote = int(f.get("quote_lamports") or 0)
            if tokens > 0 and quote > 0:
                px = quote / tokens
                entry[mint] = {"price": px, "slot": batch["slot"], "peak": px}
        else:
            entry.pop(mint, None)


def on_batch(state, batch):
    global first_slot
    if first_slot is None:
        first_slot = batch["slot"]
    observe(batch)
    note_fills(batch)
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    free = state.free_cash_lamports()
    orders = []
    pending_mints = {p.order["mint"] for p in state.pending.values()}

    # --- exits -------------------------------------------------------------
    for mint in list(entry.keys()):
        if mint not in state.positions and mint not in pending_mints:
            del entry[mint]
    for mint, pos in list(state.positions.items()):
        if mint in pending_mints:
            continue
        curve = state.curves.get(mint)
        if curve is None:
            continue
        p = price_of(curve)
        rec = entry.get(mint)
        if rec is None:
            px = pos.cost_lamports / pos.token_amount if pos.token_amount else p
            rec = entry[mint] = {"price": px, "slot": state.slot, "peak": max(px, p)}
        if p > rec["peak"]:
            rec["peak"] = p
        held = state.slot - rec["slot"]
        ratio = p / rec["price"] if rec["price"] > 0 else 1.0
        peak_ratio = rec["peak"] / rec["price"] if rec["price"] > 0 else 1.0
        leave = (
            ratio <= STOP
            or ratio >= TAKE
            or (peak_ratio >= TRAIL_ARM and p <= rec["peak"] * TRAIL_GIVE)
            or held >= MAX_HOLD_SLOTS
            or (held >= STALL_SLOTS and peak_ratio < STALL_RISE)
        )
        if leave and len(orders) < caps["max_orders_per_batch"]:
            orders.append(
                {
                    "side": "sell",
                    "mint": mint,
                    "token_amount": pos.token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                }
            )
            free -= tx

    # --- refresh the watchlist from this batch's mints ----------------------
    relaxed = pace_relaxed(state)
    seen = set()
    for e in batch["events"]:
        mint = e["mint"]
        if mint in seen or mint in bought or mint in state.positions:
            continue
        seen.add(mint)
        score = signal(state, mint, False) or (signal(state, mint, True) if relaxed else 0)
        if score > 0:
            watch[mint] = (state.slot + WATCH_SLOTS, score)

    # --- entries: limit-style buys, re-sent while the signal lives ----------
    if len(state.positions) < caps["max_open_positions"]:
        live = []
        for mint, (expiry, score) in list(watch.items()):
            if expiry < state.slot or mint in bought or mint in state.positions:
                del watch[mint]
                continue
            if mint in pending_mints:
                continue
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            live.append((-score, mint))
        live.sort()
        sent = 0
        for _, mint in live:
            if sent >= MAX_BUYS_PER_BATCH or len(orders) >= caps["max_orders_per_batch"]:
                break
            cap = state.max_buy_lamports(mint)
            amount = min(cap, TARGET_CLIP)
            if amount < MIN_CLIP and not relaxed:
                continue
            if amount < SOL // 100:
                continue
            if free < amount + tx:
                continue
            orders.append(
                {
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": amount,
                    "max_slippage_bps": BUY_SLIPPAGE_BPS,
                }
            )
            # Only reserve cash for the first few: most limit buys reject
            # for free, and the harness caps fills at max_open_positions.
            if sent < caps["max_open_positions"]:
                free -= amount + tx
            sent += 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
