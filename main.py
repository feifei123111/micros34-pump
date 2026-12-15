"""A cautious paper-trading bot for the pump.fun 6-hour replay.

The house protocol is newline-delimited JSON: a ``hello`` line, then
``batch`` lines carrying trade events, price marks, our fills and the
account, and finally ``done``.  Each batch gets exactly one ``reply``
echoing its ``seq``, holding zero or more orders.

Strategy, deliberately boring because the prize needs net PnL above
holding cash, not a lottery ticket:

* Watch every coin from its first trade, but only buy after real
  confirmation: at least 25 trades, buy volume at least 1.6x sell
  volume, price up between 40% and 500% from first sight, and at least
  6 SOL of real reserves in the curve so the exit door is not painted
  on.  Coins that already ran further are left to their fans.
* Stake at most 0.15 SOL per coin, hold at most three coins at once,
  and never spend more than a third of the starting capital in total.
  The order-size cap (1% of real reserves) is respected by sizing
  under it rather than discovering it through a rejection.
* Exits are mechanical: stop out 25% below entry, take profit 70%
  above it, trail a 20% drop from a peak that was at least 40% up,
  and give up on anything held for roughly half an hour of slots.
  A coin whose curve completes is closed by the harness anyway.

Everything is integer arithmetic on lamports and reserve ratios, and
coins are always considered in sorted mint order, so two runs over the
same replay produce byte-identical replies.
"""

import json
import sys

LAMPORTS = 1_000_000_000
STAKE = 150_000_000            # 0.15 SOL per position, at most
MIN_STAKE = 20_000_000         # below 0.02 SOL the fees eat the point
MAX_POSITIONS = 3
MAX_TOTAL_SPENT = 3_300_000_000  # a third of the 10 SOL bankroll
MIN_REAL_RESERVE = 6 * LAMPORTS
MIN_TRADES = 25
HOLD_LIMIT_SLOTS = 4_500       # about thirty minutes of chain time
SLIPPAGE_BPS = 800


class Coin:
    """What we remember about one mint while it trades."""

    __slots__ = ("first_price", "last_price", "peak_price", "trades",
                 "buy_volume", "sell_volume", "real_reserve", "complete",
                 "bought_slot", "entry_price", "peak_since_entry")

    def __init__(self, price, real_reserve):
        self.first_price = price
        self.last_price = price
        self.peak_price = price
        self.trades = 0
        self.buy_volume = 0
        self.sell_volume = 0
        self.real_reserve = real_reserve
        self.complete = False
        self.bought_slot = None
        self.entry_price = None
        self.peak_since_entry = None


def price_of(virtual_sol, virtual_token):
    """Price scaled by 1e18 so ratios stay in integers."""
    if virtual_token <= 0:
        return 0
    return virtual_sol * 10 ** 18 // virtual_token


class Bot:
    def __init__(self):
        self.coins = {}
        self.caps = {"max_open_positions": 5, "max_orders_per_batch": 16,
                     "max_order_bps_of_real_reserve": 100}
        self.capital = 10 * LAMPORTS
        self.spent = 0
        self.pending = {}      # mint -> price when its order was sent
        self.counter = 0

    # -- bookkeeping -------------------------------------------------
    def note_event(self, event):
        mint = event["mint"]
        kind = event.get("event")
        if kind == "CompleteEvent":
            coin = self.coins.get(mint)
            if coin is not None:
                coin.complete = True
            return
        vsol = int(event.get("virtual_sol_reserves", 0))
        vtok = int(event.get("virtual_token_reserves", 0))
        real = int(event.get("real_sol_reserves", 0))
        price = price_of(vsol, vtok)
        if price <= 0:
            return
        coin = self.coins.get(mint)
        if coin is None:
            coin = self.coins[mint] = Coin(price, real)
        coin.last_price = price
        coin.real_reserve = real
        if price > coin.peak_price:
            coin.peak_price = price
        if kind == "TradeEvent":
            coin.trades += 1
            amount = int(event.get("sol_amount", 0))
            if event.get("is_buy"):
                coin.buy_volume += amount
            else:
                coin.sell_volume += amount

    def note_mark(self, mark):
        coin = self.coins.get(mark["mint"])
        if coin is None:
            return
        price = price_of(int(mark["virtual_quote_reserves"]),
                         int(mark["virtual_token_reserves"]))
        if price > 0:
            coin.last_price = price
            coin.real_reserve = int(mark["real_quote_reserves"])
            if price > coin.peak_price:
                coin.peak_price = price

    # -- decisions ---------------------------------------------------
    def wants_entry(self, coin):
        if coin.complete or coin.bought_slot is not None:
            return False
        if coin.trades < MIN_TRADES:
            return False
        if coin.real_reserve < MIN_REAL_RESERVE:
            return False
        if coin.buy_volume < coin.sell_volume * 8 // 5:
            return False
        # Confirmed momentum, but not a coin that already mooned:
        # between +40% and +500% from the first price we saw (a curve
        # that gathered 6 SOL of real reserves has usually moved a
        # few multiples already), and not currently collapsing
        # (within 15% of its peak).
        if not (coin.first_price * 140 <= coin.last_price * 100
                <= coin.first_price * 600):
            return False
        return coin.last_price * 100 >= coin.peak_price * 85

    def wants_exit(self, coin, slot):
        if coin.entry_price is None or coin.last_price <= 0:
            return False
        if coin.peak_since_entry is None or \
                coin.last_price > coin.peak_since_entry:
            coin.peak_since_entry = coin.last_price
        entry = coin.entry_price
        if coin.last_price * 100 <= entry * 75:      # stop-loss -25%
            return True
        if coin.last_price * 100 >= entry * 170:     # take profit +70%
            return True
        peak = coin.peak_since_entry
        if peak * 100 >= entry * 140 and \
                coin.last_price * 100 <= peak * 80:  # trailing stop
            return True
        return slot - (coin.bought_slot or slot) >= HOLD_LIMIT_SLOTS

    def order_id(self):
        self.counter += 1
        return "m34-%d" % self.counter

    def on_batch(self, batch):
        slot = batch.get("slot", 0)
        for event in batch.get("events", []):
            self.note_event(event)
        for mark in batch.get("marks", []):
            self.note_mark(mark)
        for fill in batch.get("fills", []):
            sent_price = self.pending.pop(fill["mint"], None)
            coin = self.coins.get(fill["mint"])
            if coin is not None and fill.get("status") == "filled" \
                    and fill.get("side") == "buy":
                coin.bought_slot = slot
                # Anchor exits to the price we decided at, not wherever
                # the mark has drifted to by the time the fill lands.
                coin.entry_price = sent_price or coin.last_price
                coin.peak_since_entry = max(coin.entry_price,
                                            coin.last_price)
        account = batch.get("account", {})
        cash = int(account.get("cash_lamports", 0))
        positions = {p["mint"]: p for p in account.get("positions", [])
                     if int(p["token_amount"]) > 0}
        orders = []
        limit = self.caps["max_orders_per_batch"]

        # Exits first: freeing a slot matters more than a new idea.
        for mint in sorted(positions):
            coin = self.coins.get(mint)
            if coin is None or mint in self.pending:
                continue
            if coin.entry_price is None:
                # Position we somehow hold without a recorded entry:
                # anchor the exit rules to the current mark.
                coin.entry_price = coin.last_price
                coin.bought_slot = slot
                coin.peak_since_entry = coin.last_price
            if self.wants_exit(coin, slot) and len(orders) < limit:
                orders.append({
                    "side": "sell",
                    "client_id": self.order_id(),
                    "mint": mint,
                    "token_amount": positions[mint]["token_amount"],
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
                self.pending[mint] = coin.last_price

        # Entries, while slots, budget and cash allow.
        held = len(positions) + sum(
            1 for m in self.pending if m not in positions)
        for mint in sorted(self.coins):
            if len(orders) >= limit or held >= MAX_POSITIONS:
                break
            if mint in positions or mint in self.pending:
                continue
            if self.spent >= MAX_TOTAL_SPENT:
                break
            coin = self.coins[mint]
            if not self.wants_entry(coin):
                continue
            cap = coin.real_reserve * \
                self.caps["max_order_bps_of_real_reserve"] // 10_000
            stake = min(STAKE, cap, cash - 10_000_000,
                        MAX_TOTAL_SPENT - self.spent)
            if stake < MIN_STAKE:
                continue
            orders.append({
                "side": "buy",
                "client_id": self.order_id(),
                "mint": mint,
                "quote_lamports": str(stake),
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            self.pending[mint] = coin.last_price
            self.spent += stake
            cash -= stake
            held += 1
        return orders


def main():
    bot = Bot()
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except ValueError:
            continue
        kind = message.get("type")
        if kind == "hello":
            bot.caps.update(message.get("caps", {}))
            bot.capital = int(message.get("capital", {})
                              .get("lamports", bot.capital))
        elif kind == "batch":
            orders = bot.on_batch(message)
            out.write(json.dumps(
                {"type": "reply", "seq": message.get("seq", 0),
                 "orders": orders}, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
