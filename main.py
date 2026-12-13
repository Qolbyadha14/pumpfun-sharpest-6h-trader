"""Sharpest-6h pump.fun paper bot: proven-launch momentum, tight exits, then flat.

Protocol agent-fun/replay/v2: the harness sends hello, then one batch per slot
(events, fills, account), and this bot answers each batch with orders.
Deterministic: no network, no clock, no randomness -- only batch contents.

Idea: most fresh mints die, so never buy a launch blind. Wait until a coin has
already proven demand (real SOL in the curve, many distinct buyers, buys
dominating sells, price up from launch but not parabolic, creator still
holding), take a small capped stake, and leave fast: take-profit, trailing
stop, hard stop, time stop, or instantly if the creator sells. Small stakes
plus quick turnover are how the guardrail (>=20 distinct coins, >=0.01 SOL
round trip each, <=50% drawdown) is met inside a 6-hour window with at most
5 open positions; if the pace of distinct coins falls behind, entry rules
relax to small probe stakes rather than missing the guardrail.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- entry selection (strict lane) ---
MIN_REAL_QUOTE = 6 * SOL          # curve holds >=6 real SOL: cap allows a real stake
MIN_BUYERS = 15                   # distinct non-creator buyers seen
MIN_BUY_SOL = 8 * SOL             # gross buy flow since creation
MAX_SELL_SHARE = 0.15             # sell flow at most 15% of buy flow
MIN_PRICE_RATIO = 1.30            # price >=30% above launch: demand is proven
MAX_PRICE_RATIO = 1.80            # ...but not already parabolic/exhausted
MAX_AGE_SLOTS = 1500              # only young coins (~10 min of slots)
STAKE = 35_000_000                # 0.035 SOL target stake (order cap may trim it)

# --- guardrail pacing (probe lane, only when behind pace) ---
GUARDRAIL_COINS = 20
PACE_SLOTS_PER_COIN = 1800        # expect one new coin per ~1800 slots
PROBE_MIN_REAL_QUOTE = 3 * SOL
PROBE_MIN_BUYERS = 8
PROBE_MIN_BUY_SOL = 4 * SOL
PROBE_MAX_SELL_SHARE = 0.20
PROBE_MIN_PRICE_RATIO = 1.15
PROBE_MAX_PRICE_RATIO = 1.80
PROBE_MAX_AGE_SLOTS = 3000
PROBE_STAKE = 12_000_000          # 0.012 SOL, just over the 0.01 round-trip bar

MIN_STAKE = 11_000_000            # never send a buy under the guardrail bar
BUY_SLIPPAGE_BPS = 500
SELL_SLIPPAGE_BPS = 1000          # exits must fill; price already decided

# --- exits ---
TAKE_PROFIT = 1.25                # +25% from entry mark: bank it, fees are real
TRAILING_ARM = 1.12               # trailing stop arms at +12%
TRAILING_GIVEBACK = 0.93          # sell if price falls to 93% of the peak
STOP_LOSS = 0.94                  # -6% hard stop
TIME_STOP_SLOTS = 900             # stale position: leave after ~6 min of slots
TIME_STOP_MIN_GAIN = 1.05         # ...unless it is still working (>=+5%)

# --- portfolio guard ---
DRAWDOWN_FLOOR = 92 * SOL // 10   # stop opening new buys below 9.2 SOL marked
RECENT_TRADES = 12                # flow window for momentum checks


class Coin:
    __slots__ = ("creator", "created_slot", "launch_price", "buyers", "buy_sol",
                 "sell_sol", "creator_sold", "recent", "entered", "exiting",
                 "entry_slot", "entry_price", "peak_price")

    def __init__(self, creator, created_slot, launch_price):
        self.creator = creator
        self.created_slot = created_slot
        self.launch_price = launch_price
        self.buyers = set()
        self.buy_sol = 0
        self.sell_sol = 0
        self.creator_sold = False
        self.recent = []          # signed SOL flow of the last trades
        self.entered = False
        self.exiting = False
        self.entry_slot = None
        self.entry_price = None
        self.peak_price = None


coins = {}
first_slot = None
distinct_entered = 0


def _price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _observe(batch):
    """Fold this batch's events into per-coin flow statistics."""
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            vq = int(e.get("virtual_quote_reserves") or e.get("virtual_sol_reserves") or 0)
            vt = int(e.get("virtual_token_reserves") or 0)
            launch = (vq / vt) if vt > 0 else None
            coins[mint] = Coin(e.get("creator"), e.get("slot"), launch)
        elif kind == "TradeEvent":
            coin = coins.get(mint)
            if coin is None:
                coin = Coin(e.get("creator"), None, None)
                coins[mint] = coin
            amount = int(e.get("sol_amount") or e.get("quote_amount") or 0)
            user = e.get("user")
            if e.get("is_buy"):
                coin.buy_sol += amount
                if user and user != coin.creator:
                    coin.buyers.add(user)
                coin.recent.append(amount)
            else:
                coin.sell_sol += amount
                if user and coin.creator and user == coin.creator:
                    coin.creator_sold = True
                coin.recent.append(-amount)
            if len(coin.recent) > RECENT_TRADES:
                del coin.recent[: len(coin.recent) - RECENT_TRADES]


def _marked_value(state):
    """Cash plus open positions marked at current curve prices."""
    total = state.cash
    for mint, holding in state.positions.items():
        price = _price(state.curves.get(mint))
        if price is not None:
            total += int(holding.token_amount * price)
    return total


def _exit_reason(state, mint, coin):
    """Return a reason string if the held position should be sold now."""
    curve = state.curves.get(mint)
    price = _price(curve)
    if coin is None or price is None or coin.entry_price is None:
        return None
    if coin.creator_sold:
        return "creator-sell"
    gain = price / coin.entry_price
    if coin.peak_price is None or price > coin.peak_price:
        coin.peak_price = price
    if gain >= TAKE_PROFIT:
        return "take-profit"
    if coin.peak_price >= coin.entry_price * TRAILING_ARM and \
            price <= coin.peak_price * TRAILING_GIVEBACK:
        return "trailing-stop"
    if gain <= STOP_LOSS:
        return "stop-loss"
    age = state.slot - (coin.entry_slot or state.slot)
    if age >= TIME_STOP_SLOTS and gain < TIME_STOP_MIN_GAIN:
        return "time-stop"
    if gain < 1.0 and sum(coin.recent) < 0 and coin.sell_sol > coin.buy_sol // 2:
        return "flow-flip"
    return None


def _entry_stake(state, mint, coin, probe):
    """Stake in lamports if this coin passes selection, else 0."""
    curve = state.curves.get(mint)
    if curve is None or curve.complete or coin.entered or coin.creator_sold:
        return 0
    if coin.created_slot is None or coin.launch_price is None:
        return 0
    price = _price(curve)
    if price is None:
        return 0
    ratio = price / coin.launch_price
    age = state.slot - coin.created_slot
    if probe:
        ok = (curve.real_quote_reserves >= PROBE_MIN_REAL_QUOTE
              and len(coin.buyers) >= PROBE_MIN_BUYERS
              and coin.buy_sol >= PROBE_MIN_BUY_SOL
              and coin.sell_sol <= coin.buy_sol * PROBE_MAX_SELL_SHARE
              and PROBE_MIN_PRICE_RATIO <= ratio <= PROBE_MAX_PRICE_RATIO
              and age <= PROBE_MAX_AGE_SLOTS)
        target = PROBE_STAKE
    else:
        ok = (curve.real_quote_reserves >= MIN_REAL_QUOTE
              and len(coin.buyers) >= MIN_BUYERS
              and coin.buy_sol >= MIN_BUY_SOL
              and coin.sell_sol <= coin.buy_sol * MAX_SELL_SHARE
              and MIN_PRICE_RATIO <= ratio <= MAX_PRICE_RATIO
              and age <= MAX_AGE_SLOTS)
        target = STAKE
    if not ok or sum(coin.recent) <= 0:
        return 0
    stake = min(target, state.max_buy_lamports(mint))
    return stake if stake >= MIN_STAKE else 0


def on_batch(state, batch):
    global first_slot, distinct_entered
    if first_slot is None:
        first_slot = state.slot
    _observe(batch)
    caps = state.hello["caps"]
    orders = []

    # Exits first: freeing a slot matters more than any new entry.
    for mint, holding in list(state.positions.items()):
        coin = coins.get(mint)
        if coin is not None and coin.exiting:
            # A rejected sell leaves the position held with nothing in flight:
            # clear the flag so the exit is retried on a later batch.
            in_flight = any(p.order["side"] == "sell" and p.order["mint"] == mint
                            for p in state.pending.values())
            if in_flight:
                continue
            coin.exiting = False
        if _exit_reason(state, mint, coin):
            if len(orders) >= caps["max_orders_per_batch"]:
                break
            orders.append({"side": "sell", "mint": mint,
                           "token_amount": holding.token_amount,
                           "max_slippage_bps": SELL_SLIPPAGE_BPS})
            if coin is not None:
                coin.exiting = True

    # Entries, only while the portfolio is healthy.
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    # A sell sent this batch frees its slot only once filled; be conservative.
    if slots_free > 0 and _marked_value(state) >= DRAWDOWN_FLOOR:
        elapsed = state.slot - first_slot
        behind = distinct_entered < GUARDRAIL_COINS and \
            elapsed > PACE_SLOTS_PER_COIN * (distinct_entered + 1)
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports()
        # Candidates in event order, strict lane first, probe lane if behind.
        seen = []
        for e in batch["events"]:
            if e["mint"] not in seen:
                seen.append(e["mint"])
        for probe in ((False, True) if behind else (False,)):
            for mint in seen:
                if slots_free <= 0 or len(orders) >= caps["max_orders_per_batch"]:
                    break
                coin = coins.get(mint)
                if coin is None or mint in state.positions:
                    continue
                stake = _entry_stake(state, mint, coin, probe)
                if stake <= 0 or free < stake + tx:
                    continue
                orders.append({"side": "buy", "mint": mint,
                               "quote_lamports": stake,
                               "max_slippage_bps": BUY_SLIPPAGE_BPS})
                coin.entered = True
                coin.entry_slot = state.slot
                coin.entry_price = _price(state.curves.get(mint))
                coin.peak_price = coin.entry_price
                distinct_entered += 1
                free -= stake + tx
                slots_free -= 1
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
