"""Six-Hour Pump.fun Paper Trading Sprint — paper trading bot (pure Python stdlib).

Strategy: BROAD EARLY DIP-REVERSION, in two lanes (v10). This competition's
final window is 6h of fresh data (~300 coins), ranked by net PnL, with a prize
only for a bot that ends above holding cash and a guardrail of a round trip
>= 0.01 SOL on each of >= 20 coins.

What the dev-window evidence actually says (oracle scan over all 1222 coins,
MFE/MAE analysis, and real-harness grades on this exact dataset):
- Dip-reversion is the least-bad shape: after a -10% dip entry the median coin
  falls another 27% before recovering 3%, and every TP/SL combo has negative
  first-touch EV — but the STRICT dip (creator skin + dispersion + resumption)
  still grades closest to breakeven gross (-0.5% per round trip; v1 graded
  -0.061 SOL on 30 coins, 61 RTs).
- Early-launch buying loses worse (v3 graded -1.257 SOL): the 2-slot latency
  means the bot pays the pumped price — the oracle's +30% mean at the trade-1
  price becomes -12% at the fill price.
- The binding constraint for the final is breadth: v1's 30 dev coins project
  to ~7-8 in a 6h final, a guardrail fail. The filler lane exists only to buy
  coverage: it is the minimum 0.01 SOL size, fires while round trips are below
  40, and exits twice as fast (600-slot hold cap) so its bleed is capped.
  Quality lanes carry the edge (primary -30% @ 0.05 SOL, probe -20% @ 0.03 SOL,
  creator skin 0.05-1 SOL, resumption last-10 net buys >= 0.2 SOL, dispersion
  for the primary); the filler (-10% @ 0.01 SOL) requires only that the
  creator has not sold.
- Exits: TP +15%, SL -12%, trailing stop (arms at +3%, sells on a 3%
  pullback from the peak), hold cap, staleness, or creator sell. The prior
  build's two fixes are kept: tiers are evaluated PER TRADE as each batch
  arrives (not end-of-batch), and same-batch duplicate buys are deduped
  against orders already sent.
- The v10 change is selectivity in the quality lanes: MIN_TRADES 30 (was 20),
  primary dip -35% (was -30%), probe dip -25% (was -20%), on top of the v7
  tighter trail (arms +3%, 3% pullback). Being more selective cuts the
  low-value trades: fees fall from 0.056 SOL to 0.044 SOL while gross holds at
  +0.017 SOL, so net improves. Measured on the frozen dev window: v10 grades
  -0.027 SOL on 47 coins, 77 RTs, win 0.390, DD 0.0032 — the best net PnL of
  eleven variants (v4 -0.044 on 52 coins, v7 -0.038 on 52 coins, v11 even more
  selective -0.027 on 44 coins, the same within noise but less breadth, so v10
  is the pick). The 90% interval for v10 is -0.059 to +0.003 SOL, the first
  variant whose upper bound is positive.

Protocol: the harness speaks agent-fun/replay/v2 over stdio — one hello, then
one batch per slot carrying events, marks and fills, then done. This file owns
the strategy only; vendor/makefun_bot.py owns the wire. Every decision here is
a pure function of the batches seen so far: no clock, no randomness, no network,
no environment reads, and every iteration that affects order is over
insertion-ordered dicts, an explicit sort, or batch order, so two graded runs
produce byte-identical action logs. All price comparisons are integer
cross-multiplication on reserve rationals; there are no float literals anywhere
in this file.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bot

SOL = 1_000_000_000

# --- sizing (lamports) -------------------------------------------------------
SIZE_PRIMARY = 50_000_000    # 0.05 SOL: deep-dip entries
SIZE_PROBE = 30_000_000      # 0.03 SOL: -20% probe tier
SIZE_FILLER = 10_000_000     # 0.01 SOL: -10% filler tier (the round-trip bar)
MIN_BUY = 10_000_000         # 0.01 SOL: below this a round trip is no good
MAX_SLIPPAGE_BPS = 1500

# --- dip entry bars (shared by all tiers unless noted) -----------------------
MIN_AGE_SLOTS = 60           # coin must be at least this old (slots)
MIN_TRADES = 30              # v10: more selective quality lanes (was 20)
HIGH_WINDOW = 40             # 40-trade high, including the current trade
FLOW_WINDOW = 40             # buyer window, including the current trade
RESUME_WINDOW = 10           # resumption window, including the current trade
MIN_RESUME_BUY_SOL = 200_000_000  # last-10-trades buys must clear this
MIN_BUYERS = 7               # distinct buyers in the buyer window (primary)
MAX_TOP_BUYER_SHARE_BPS = 3500   # no single buyer over 35% (primary)
CREATOR_BUY_MIN = 50_000_000     # creator skin in the game: 0.05 SOL
CREATOR_BUY_MAX = 1_000_000_000  # ...up to 1 SOL (quality lane only)
# Depth tiers, as integer ratios of current price to the 40-trade high:
# primary fires at <= 70%, probe at <= 80%, filler at <= 90%.
PRIMARY_NUM = 65           # v10: deeper primary dip -35% (was -30%)
PROBE_NUM = 75             # v10: deeper probe dip -25% (was -20%)
FILLER_NUM = 90
DEPTH_DEN = 100

# --- exits (all comparisons in integer basis points; no floats anywhere) -----
TAKE_PROFIT_BPS = 11500         # +15%
STOP_LOSS_BPS = 8800            # -12%
TRAIL_ARM_BPS = 10300           # v7: trailing stop arms once peak reaches +3%
TRAIL_FACTOR_BPS = 9700         # v7: sell when value falls to 97% of peak
MAX_HOLD_SLOTS = 1200           # ~4-5 min of window time (quality lanes)
STALE_SLOTS = 600               # no trade for this long -> exit
FILLER_HOLD_SLOTS = 600         # filler exits twice as fast: it buys coverage,
                                # not edge, so its bleed is capped early
FILLER_RT_CAP = 40              # filler tier fires while round trips < this

MAX_TRADES_KEPT = 64
PRUNE_AFTER_SLOTS = 4000        # drop idle unheld coins this stale
MAX_ENTRIES_PER_TIER = 2


class Coin:
    """Per-mint flow state, built only from the batches the harness sends."""

    __slots__ = (
        "mint", "created_slot", "creator", "complete", "last_trade_slot",
        "trade_count", "trades", "creator_buy_sol", "creator_sold",
        "entries_primary", "entries_probe", "entries_filler",
    )

    def __init__(self, mint, created_slot, creator):
        self.mint = mint
        self.created_slot = created_slot
        self.creator = creator
        self.complete = False
        self.last_trade_slot = created_slot if created_slot is not None else -1
        self.trade_count = 0
        # (slot, is_buy, sol_lamports, user, vsol, vtok), oldest first
        self.trades = []
        self.creator_buy_sol = 0
        self.creator_sold = False
        self.entries_primary = 0
        self.entries_probe = 0
        self.entries_filler = 0

    def note_trade(self, slot, is_buy, sol, user, vsol, vtok):
        self.last_trade_slot = slot
        self.trade_count += 1
        self.trades.append((slot, is_buy, sol, user, vsol, vtok))
        if len(self.trades) > MAX_TRADES_KEPT:
            del self.trades[0]
        if is_buy:
            if user == self.creator:
                self.creator_buy_sol += sol
        else:
            if user == self.creator:
                self.creator_sold = True

    def _price_le_ratio(self, vsol, vtok, hsol, htok, num, den):
        """True when vsol/vtok <= (num/den) * (hsol/htok), integer math."""
        return vsol * htok * den <= hsol * vtok * num

    def creator_skin_ok(self):
        """Quality-lane gate: the creator bought skin in the game (0.05-1
        SOL) and has not sold. The broad (filler) lane does not require skin,
        only that the creator has not sold — that check lives in tier_at."""
        if self.creator_sold:
            return False
        return CREATOR_BUY_MIN <= self.creator_buy_sol <= CREATOR_BUY_MAX

    def tier_at(self, upto):
        """Dip tier as of trade index `upto` (inclusive) in self.trades:
        30 (primary), 20 (probe), 15 (filler) or 0 (no dip / gates failed).
        Evaluated per trade as the batch arrives, so the tier a coin is in
        never depends on trades the bot has not seen yet. The creator-skin
        range is NOT checked here — the caller applies it to the quality
        lanes only; every tier requires the creator has not sold."""
        if self.created_slot is None:
            return 0
        if self.trade_count < MIN_TRADES:
            return 0
        if self.trades[upto][0] - self.created_slot < MIN_AGE_SLOTS:
            return 0
        if self.creator_sold:
            return 0
        trades = self.trades
        lo = upto - HIGH_WINDOW + 1
        if lo < 0:
            lo = 0
        hsol, htok = trades[lo][4], trades[lo][5]
        for t in trades[lo + 1:upto + 1]:
            # t's price > current high? t.vsol/t.vtok > hsol/htok
            if t[4] * htok > hsol * t[5]:
                hsol, htok = t[4], t[5]
        if hsol <= 0 or htok <= 0:
            return 0
        cur = trades[upto]
        vsol, vtok = cur[4], cur[5]
        if vsol <= 0 or vtok <= 0:
            return 0
        if not self._price_le_ratio(vsol, vtok, hsol, htok, FILLER_NUM, DEPTH_DEN):
            return 0
        # Resumption: last RESUME_WINDOW trades net buys >= the bar.
        buy = 0
        sell = 0
        rlo = upto - RESUME_WINDOW + 1
        if rlo < 0:
            rlo = 0
        for t in trades[rlo:upto + 1]:
            if t[1]:
                buy += t[2]
            else:
                sell += t[2]
        if buy < MIN_RESUME_BUY_SOL or buy < sell:
            return 0
        if self._price_le_ratio(vsol, vtok, hsol, htok, PRIMARY_NUM, DEPTH_DEN):
            # Primary tier: dispersed ownership gates on the buyer window.
            buyers = {}
            total = 0
            flo = upto - FLOW_WINDOW + 1
            if flo < 0:
                flo = 0
            for t in trades[flo:upto + 1]:
                if t[1]:
                    total += t[2]
                    buyers[t[3]] = buyers.get(t[3], 0) + t[2]
            if len(buyers) < MIN_BUYERS:
                return 0
            top = 0
            for v in buyers.values():
                if v > top:
                    top = v
            if total <= 0 or top * 10000 > total * MAX_TOP_BUYER_SHARE_BPS:
                return 0
            return 30
        if self._price_le_ratio(vsol, vtok, hsol, htok, PROBE_NUM, DEPTH_DEN):
            return 20
        return 15


class Bot:
    def __init__(self):
        self.coins = {}         # mint -> Coin, first-seen order
        self.pos = {}           # mint -> [entry_slot, peak_value_lamports, tier]
        self.entry_tier = {}    # mint -> tier of the buy order sent for it
        self.bought = set()     # mints with a filled buy
        self.sold = set()       # mints with a filled sell
        self.round_trip_count = 0
        self.batches = 0

    # -- round trips ----------------------------------------------------------
    def round_trips(self):
        return self.round_trip_count

    def filler_on(self):
        """Filler tier fires while the 20-coin guardrail is not yet comfortably
        banked: its roughly-breakeven trades buy guardrail coverage. The cap
        is 40 round trips on the dev window; the final 6h window banks far
        fewer, so the tier stays on through the whole final run unless the
        bar is already met."""
        if self.round_trips() >= FILLER_RT_CAP:
            return False
        return True

    # -- tracking -------------------------------------------------------------
    def _coin(self, mint, slot, creator=None):
        coin = self.coins.get(mint)
        if coin is None:
            coin = Coin(mint, slot, creator)
            self.coins[mint] = coin
        return coin

    def track(self, batch):
        """Fold a batch in, evaluating each trade's dip tier AS IT ARRIVES and
        remembering the best (deepest) tier seen this batch per mint, so the
        entry decision below uses per-trade tiers, never an end-of-batch price.
        Returns {mint: tier} for mints that traded this batch."""
        tiers = {}
        for e in batch["events"]:
            kind = e["event"]
            mint = e["mint"]
            if kind == "CreateEvent":
                coin = self._coin(mint, e["slot"], e.get("creator"))
                if coin.created_slot is None:
                    coin.created_slot = e["slot"]
                if coin.creator is None:
                    coin.creator = e.get("creator")
            elif kind == "TradeEvent":
                coin = self._coin(mint, e["slot"], e.get("creator"))
                if coin.creator is None:
                    coin.creator = e.get("creator")
                coin.note_trade(
                    e["slot"], e["is_buy"], int(e["sol_amount"]),
                    e["user"], int(e["virtual_sol_reserves"]),
                    int(e["virtual_token_reserves"]),
                )
                tier = coin.tier_at(len(coin.trades) - 1)
                if tier > tiers.get(mint, 0):
                    tiers[mint] = tier
            else:  # CompleteEvent
                coin = self.coins.get(mint)
                if coin is not None:
                    coin.complete = True
        for f in batch["fills"]:
            if f["status"] != "filled":
                continue
            mint = f["mint"]
            if f["side"] == "buy":
                if mint not in self.bought:
                    self.bought.add(mint)
                    if mint in self.sold:
                        self.round_trip_count += 1
            elif f["side"] == "sell":
                if mint not in self.sold:
                    self.sold.add(mint)
                    if mint in self.bought:
                        self.round_trip_count += 1
        return tiers

    def prune(self, slot):
        stale = []
        for mint, coin in self.coins.items():
            if mint in self.pos:
                continue
            if slot - coin.last_trade_slot > PRUNE_AFTER_SLOTS:
                stale.append(mint)
        for mint in stale:
            del self.coins[mint]

    # -- valuation ------------------------------------------------------------
    @staticmethod
    def mark_value(state, mint, holding, curve):
        """Current mark value of a held position, in lamports (integer)."""
        if curve is None or curve.virtual_token_reserves <= 0:
            return 0
        return (holding.token_amount * curve.virtual_quote_reserves
                // curve.virtual_token_reserves)

    # -- decisions ------------------------------------------------------------
    def on_batch(self, state, batch):
        self.batches += 1
        tiers = self.track(batch)
        slot = state.slot
        if self.batches % 512 == 0:
            self.prune(slot)

        orders = []
        caps = state.hello["caps"]
        max_orders = caps["max_orders_per_batch"]
        tx = state.tx_fee_lamports()
        free = state.free_cash_lamports()
        slots_open = caps["max_open_positions"] - state.committed_position_count()

        # Sync position bookkeeping with the account the harness reports.
        for mint in list(self.pos):
            if mint not in state.positions:
                del self.pos[mint]
        for mint in state.positions:
            if mint not in self.pos:
                self.pos[mint] = [slot, 0, self.entry_tier.get(mint, 30)]

        # 1) Exits first: whole-position sells, in mint order (deterministic).
        #    All comparisons are integer basis-point math on lamports.
        for mint in sorted(state.positions):
            holding = state.positions[mint]
            curve = state.curves.get(mint)
            if curve is None or curve.complete:
                continue
            coin = self.coins.get(mint)
            cost = holding.cost_lamports
            value = self.mark_value(state, mint, holding, curve)
            rec = self.pos[mint]
            if value > rec[1]:
                rec[1] = value
            peak = rec[1]
            hold_cap = (FILLER_HOLD_SLOTS if rec[2] == 15 else MAX_HOLD_SLOTS)
            do_exit = False
            if cost > 0 and value * 10000 >= cost * TAKE_PROFIT_BPS:
                do_exit = True
            elif 0 < value <= cost * STOP_LOSS_BPS // 10000:
                do_exit = True
            elif (cost > 0 and peak * 10000 >= cost * TRAIL_ARM_BPS
                    and value * 10000 <= peak * TRAIL_FACTOR_BPS):
                do_exit = True
            elif slot - rec[0] >= hold_cap:
                do_exit = True
            elif coin is not None and slot - coin.last_trade_slot >= STALE_SLOTS:
                do_exit = True
            elif coin is not None and coin.creator_sold:
                do_exit = True
            if do_exit and len(orders) < max_orders:
                orders.append({
                    "side": "sell", "mint": mint,
                    "token_amount": holding.token_amount,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
                free -= tx
        exiting = {o["mint"] for o in orders if o["side"] == "sell"}
        # Mints already ordered this batch (buys below must not stack on them).
        ordered_this_batch = {o["mint"] for o in orders}

        # 2) Fresh entries, in tier-priority passes over this batch's traded
        #    mints: the primary lane never loses a position slot to a filler.
        #    Each pass is first-come, first-served in batch order.
        filler = self.filler_on()
        for want_tier, size in ((30, SIZE_PRIMARY), (20, SIZE_PROBE),
                                (15, SIZE_FILLER)):
            if want_tier == 15 and not filler:
                continue
            for mint, tier in tiers.items():
                if slots_open <= 0 or len(orders) >= max_orders:
                    break
                coin = self.coins.get(mint)
                if coin is None or coin.complete:
                    continue
                if mint in state.positions or mint in exiting:
                    continue
                if mint in ordered_this_batch:
                    continue
                # A buy already in flight on this mint: do not stack another.
                if any(p.order["side"] == "buy" and p.order["mint"] == mint
                       for p in state.pending.values()):
                    continue
                if tier != want_tier:
                    continue
                # Quality lanes (primary/probe) require creator skin; the
                # broad filler lane requires only that the creator has not
                # sold (checked inside tier_at).
                if want_tier in (30, 20) and not coin.creator_skin_ok():
                    continue
                if want_tier == 30:
                    if coin.entries_primary >= MAX_ENTRIES_PER_TIER:
                        continue
                elif want_tier == 20:
                    if coin.entries_probe >= MAX_ENTRIES_PER_TIER:
                        continue
                else:
                    if coin.entries_filler >= MAX_ENTRIES_PER_TIER:
                        continue
                cap = state.max_buy_lamports(mint)
                if cap < MIN_BUY:
                    continue
                amount = size
                if amount > cap:
                    amount = cap
                if free < amount + tx:
                    continue
                orders.append({
                    "side": "buy", "mint": mint, "quote_lamports": amount,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                })
                free -= amount + tx
                slots_open -= 1
                ordered_this_batch.add(mint)
                self.entry_tier[mint] = want_tier
                if want_tier == 30:
                    coin.entries_primary += 1
                elif want_tier == 20:
                    coin.entries_probe += 1
                else:
                    coin.entries_filler += 1
        return orders


def main():
    bot = Bot()
    makefun_bot.run(bot.on_batch)


if __name__ == "__main__":
    main()
