"""Unit tests for main.py (pure stdlib; run: python3 test_main.py)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import main as M
import makefun_bot

SOL = 1_000_000_000
CREATOR = "Creator111111111111111111111111111111111"
BUYER1 = "Buyer1111111111111111111111111111111111"
BUYER2 = "Buyer2222222222222222222222222222222222"
MINT = "Mint11111111111111111111111111111111111"


def trade(slot, is_buy, sol, user, vsol, vtok):
    return (slot, is_buy, sol, user, vsol, vtok)


def make_coin_with_dip():
    """A coin with 40 trades: price runs up to a high then dips to 65% of it,
    last 10 trades net buys >= 0.05 SOL, creator bought 0.1 SOL, 7+ buyers."""
    buyers = ["Buyer%d11111111111111111111111111111111" % i for i in range(7)]
    c = M.Coin(MINT, 1000, CREATOR)
    slot = 1000
    # run-up: 20 buys, price rising 100 -> 200 (vsol/vtok ratio doubles)
    for i in range(20):
        slot += 2
        c.note_trade(slot, True, 100_000_000, buyers[i % 7],
                     30_000_000_000 + i * 1_000_000_000, 1_073_000_000_000_000)
    # creator buys 0.1 SOL early in the run-up (trade 5)
    c.trades[4] = (c.trades[4][0], True, 100_000_000, CREATOR,
                   c.trades[4][4], c.trades[4][5])
    c.creator_buy_sol = 100_000_000
    # washout: 20 sells, price falling to 65% of the high
    for i in range(20):
        slot += 2
        c.note_trade(slot, False, 50_000_000, buyers[i % 7],
                     50_000_000_000 - i * 1_000_000_000, 1_073_000_000_000_000)
    # resumption: 10 buys at the dip price
    for i in range(10):
        slot += 2
        c.note_trade(slot, True, 60_000_000, buyers[i % 7],
                     32_500_000_000, 1_073_000_000_000_000)
    return c


class TestTier(unittest.TestCase):
    def test_primary_dip_entry(self):
        c = make_coin_with_dip()
        self.assertEqual(c.trade_count, 50)
        self.assertEqual(c.tier_at(len(c.trades) - 1), 30)

    def test_no_entry_without_creator_skin(self):
        # Skin is a caller-side quality-lane gate, not part of tier_at:
        # the dip tier still reads 30, but creator_skin_ok() is False,
        # so the primary/probe lanes skip the coin (filler may still take it).
        c = make_coin_with_dip()
        c.creator_buy_sol = 0
        self.assertEqual(c.tier_at(len(c.trades) - 1), 30)
        self.assertFalse(c.creator_skin_ok())
        c.creator_buy_sol = 100_000_000
        self.assertTrue(c.creator_skin_ok())
        c.creator_buy_sol = 3_000_000_000
        self.assertFalse(c.creator_skin_ok())

    def test_no_entry_when_creator_sold(self):
        c = make_coin_with_dip()
        c.creator_sold = True
        self.assertEqual(c.tier_at(len(c.trades) - 1), 0)

    def test_no_entry_when_top_buyer_dominates(self):
        c = make_coin_with_dip()
        # rewrite buyer window so one buyer dominates: all buys by BUYER1
        for i, t in enumerate(c.trades):
            if t[1]:
                c.trades[i] = (t[0], t[1], t[2], BUYER1, t[4], t[5])
        self.assertEqual(c.tier_at(len(c.trades) - 1), 0)

    def test_no_entry_before_min_trades(self):
        c = M.Coin(MINT, 1000, CREATOR)
        for i in range(7):
            c.note_trade(1001 + i, True, 100_000_000, BUYER1,
                         30_000_000_000, 1_073_000_000_000_000)
        self.assertEqual(c.tier_at(len(c.trades) - 1), 0)

    def test_probe_tier_at_75pct(self):
        c = make_coin_with_dip()
        # lift the dip price to 74% of the high (v10 probe bar is <= 75%):
        # rewrite last trades' vsol
        for i in range(len(c.trades) - 10, len(c.trades)):
            t = c.trades[i]
            c.trades[i] = (t[0], t[1], t[2], t[3], 37_000_000_000, t[5])
        self.assertEqual(c.tier_at(len(c.trades) - 1), 20)

    def test_filler_tier_at_90pct(self):
        c = make_coin_with_dip()
        for i in range(len(c.trades) - 10, len(c.trades)):
            t = c.trades[i]
            c.trades[i] = (t[0], t[1], t[2], t[3], 44_000_000_000, t[5])
        self.assertEqual(c.tier_at(len(c.trades) - 1), 15)


class TestExits(unittest.TestCase):
    def _bot_with_position(self, cost, tokens, vq, vt):
        bot = M.Bot()
        hello = {"capital": {"lamports": str(10 * SOL)},
                 "caps": {"max_open_positions": 5, "max_orders_per_batch": 16,
                          "max_order_bps_of_real_reserve": 100},
                 "fees": {"base_fee_lamports": "5000", "priority_fee_lamports": "100000"},
                 "latency_slots": 2, "protocol": "agent-fun/replay/v2", "seed": "1"}
        state = makefun_bot.BotState(hello)
        state.positions[MINT] = makefun_bot.Holding(tokens, cost)
        curve = makefun_bot.Curve(MINT, 1000, 1000)
        curve.virtual_token_reserves = vt
        curve.virtual_quote_reserves = vq
        curve.real_token_reserves = vt // 2
        curve.real_quote_reserves = vq // 2
        state.curves[MINT] = curve
        bot.pos[MINT] = [2000, 0, 30]
        batch = {"seq": 1, "slot": 2100, "events": [], "marks": [], "fills": [],
                 "account": {"cash_lamports": str(9 * SOL),
                             "positions": [{"mint": MINT, "token_amount": str(tokens),
                                            "cost_lamports": str(cost)}]}}
        return bot, state, batch

    def test_take_profit(self):
        bot, state, batch = self._bot_with_position(
            50_000_000, 1_000_000_000_000, 60_000_000_000, 1_073_000_000_000_000)
        # mark value = tokens*vq/vt = 55.9m > cost*1.15 = 57.5m? No: 55.9 < 57.5.
        # raise price: vq 70_000_000_000 -> value 65.2m > 57.5m -> TP fires.
        state.curves[MINT].virtual_quote_reserves = 70_000_000_000
        orders = bot.on_batch(state, batch)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_stop_loss(self):
        bot, state, batch = self._bot_with_position(
            50_000_000, 1_000_000_000_000, 60_000_000_000, 1_073_000_000_000_000)
        state.curves[MINT].virtual_quote_reserves = 40_000_000_000  # value 37.3m < 44m
        orders = bot.on_batch(state, batch)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")

    def test_hold_no_exit(self):
        bot, state, batch = self._bot_with_position(
            50_000_000, 1_000_000_000_000, 60_000_000_000, 1_073_000_000_000_000)
        # value 55.9m: between SL 44m and TP 57.5m, hold 100 slots < 1200 -> no exit
        orders = bot.on_batch(state, batch)
        self.assertEqual(orders, [])

    def test_trailing_stop(self):
        bot, state, batch = self._bot_with_position(
            50_000_000, 1_000_000_000_000, 60_000_000_000, 1_073_000_000_000_000)
        bot.pos[MINT] = [2000, 65_000_000, 30]  # peak 65m (arms trail at 52.5m)
        state.curves[MINT].virtual_quote_reserves = 62_000_000_000  # value 57.8m < 61.75m
        orders = bot.on_batch(state, batch)
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["side"], "sell")


class TestDeterminism(unittest.TestCase):
    def test_no_floats_no_time_no_random(self):
        import ast
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "main.py")
        tree = ast.parse(open(path).read())
        floats = [n for n in ast.walk(tree)
                  if isinstance(n, ast.Constant) and isinstance(n.value, float)]
        self.assertEqual(floats, [])
        imported = set()
        for n in ast.walk(tree):
            if isinstance(n, ast.Import):
                imported.update(a.name.split(".")[0] for a in n.names)
            elif isinstance(n, ast.ImportFrom) and n.module:
                imported.add(n.module.split(".")[0])
        for banned in ("time", "random", "datetime", "socket", "urllib", "requests"):
            self.assertNotIn(banned, imported)
        self.assertEqual(imported, {"os", "sys", "makefun_bot"})


if __name__ == "__main__":
    unittest.main(verbosity=1)
