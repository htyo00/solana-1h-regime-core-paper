"""Solana 1H bar paper-trading bot (agent-fun/bars-replay/v1).

Regime-gated equal-weight core with a small momentum tilt. The bot reads a
hello message, then one batch of hourly bar data per step, and answers each
batch with orders. Paper money only; deterministic; standard library only.
"""

import json
import math
import statistics
import sys

# Strategy parameters, chosen on rolling 72-hour windows plus sign-flipped,
# drift-shifted and block-bootstrap regimes rather than the dev window alone:
# a mostly equal-weight core beat heavier momentum tilts out of sample, a
# small starter position kept upside participation, and an emergency
# de-risk rule cut drawdowns when the market fell fast between checks.
STARTER_GROSS = 0.3
MIN_HISTORY = 6
CHECK_EVERY = 12
CORE_FRACTION = 0.9
TOP_K = 5
ABS_MOMENTUM_FLOOR = -0.0005
GROSS_MIN = 0.15
GROSS_SCALE = 0.0004
GROSS_SHIFT = -0.0001
EMERGENCY_DROP = -0.015
EMERGENCY_GROSS = 0.35
HYSTERESIS = 0.15
DEADBAND = 0.03
MAX_WEIGHT = 0.249
MAX_SLIPPAGE_BPS = 350
LOOKBACKS = ((12, 1.0), (24, 1.0))


def momentum(closes):
    """Weighted mean hourly log return over the configured lookbacks."""
    if len(closes) < 3:
        return 0.0
    total = 0.0
    weight_sum = 0.0
    for lookback, weight in LOOKBACKS:
        if len(closes) > lookback:
            total += weight * math.log(closes[-1] / closes[-1 - lookback]) / lookback
            weight_sum += weight
    if weight_sum == 0.0:
        return math.log(closes[-1] / closes[0]) / max(1, len(closes) - 1)
    return total / weight_sum


def volatility(closes):
    """Hourly log-return volatility over the last day of bars."""
    window = closes[-25:]
    if len(window) < 4:
        return 0.01
    returns = [math.log(window[i] / window[i - 1]) for i in range(1, len(window))]
    return max(0.002, statistics.pstdev(returns))


class Bot:
    def __init__(self, hello):
        self.symbols = [entry["symbol"] for entry in hello["symbols"]]
        self.meta = {entry["symbol"]: entry for entry in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0))
        self.closes = {symbol: [] for symbol in self.symbols}
        self.latest_raw_close = {}
        self.order_counter = 0
        self.last_decision_bar = -10 ** 9
        self.pending_targets = None

    def position_values(self, account):
        """Current position values in quote units, by symbol."""
        values = {symbol: 0 for symbol in self.symbols}
        quantities = {symbol: 0 for symbol in self.symbols}
        for position in account.get("positions", []):
            symbol = position["symbol"]
            qty = int(position["qty"])
            quantities[symbol] = qty
            raw_close = self.latest_raw_close.get(symbol)
            if raw_close is not None and qty > 0:
                meta = self.meta[symbol]
                values[symbol] = (
                    qty * raw_close * 10 ** self.quote_scale
                    // 10 ** (meta["qty_scale"] + meta["price_scale"])
                )
        return values, quantities

    def market_momentum(self):
        """Equal-weight market momentum per hour across all symbols."""
        total = 0.0
        weight_sum = 0.0
        for lookback, weight in LOOKBACKS:
            if all(len(self.closes[s]) > lookback for s in self.symbols):
                move = sum(
                    math.log(self.closes[s][-1] / self.closes[s][-1 - lookback])
                    for s in self.symbols
                ) / len(self.symbols) / lookback
                total += weight * move
                weight_sum += weight
        return total / weight_sum if weight_sum else 0.0

    def target_weights(self):
        """Desired portfolio weights from regime gross, core and tilt."""
        gross = GROSS_MIN + (1.0 - GROSS_MIN) / (
            1.0 + math.exp(-(self.market_momentum() + GROSS_SHIFT) / GROSS_SCALE)
        )
        scores = {
            symbol: momentum(self.closes[symbol]) / volatility(self.closes[symbol])
            for symbol in self.symbols
        }
        ranked = sorted(self.symbols, key=lambda s: -scores[s])
        chosen = [
            symbol for symbol in ranked
            if momentum(self.closes[symbol]) > ABS_MOMENTUM_FLOOR
        ][:TOP_K]
        targets = {
            symbol: gross * CORE_FRACTION / len(self.symbols)
            for symbol in self.symbols
        }
        if chosen:
            raw = {symbol: 1.0 / volatility(self.closes[symbol]) for symbol in chosen}
            raw_total = sum(raw.values())
            for symbol in chosen:
                targets[symbol] += gross * (1.0 - CORE_FRACTION) * raw[symbol] / raw_total
        return {
            symbol: min(MAX_WEIGHT, weight)
            for symbol, weight in targets.items() if weight > 0.003
        }

    def orders_for_targets(self, targets, account, equity):
        """Translate target weights into sell and buy orders for one batch.

        Sell proceeds do not fund buys in the same reply, so buys are limited
        to cash already held; any remainder is completed on the next bar.
        """
        values, quantities = self.position_values(account)
        cash = int(account["cash_quote_units"])
        orders = []
        sold_any = False
        for symbol in self.symbols:
            want = targets.get(symbol, 0.0) * equity
            if values[symbol] - want > DEADBAND * equity and quantities[symbol] > 0:
                fraction = (values[symbol] - want) / values[symbol]
                sell_qty = quantities[symbol] if want <= 0 else int(quantities[symbol] * fraction)
                if sell_qty > 0:
                    self.order_counter += 1
                    orders.append({
                        "side": "sell",
                        "client_id": "o%d" % self.order_counter,
                        "symbol": symbol,
                        "qty": str(sell_qty),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    sold_any = True
        remaining_cash = cash
        underfilled = False
        for symbol in self.symbols:
            if symbol not in self.latest_raw_close:
                continue
            want = targets.get(symbol, 0.0) * equity
            gap = want - values[symbol]
            if gap > DEADBAND * equity:
                spend = min(gap, remaining_cash, max(0.0, MAX_WEIGHT * equity - values[symbol]))
                if spend > 1:
                    self.order_counter += 1
                    orders.append({
                        "side": "buy",
                        "client_id": "o%d" % self.order_counter,
                        "symbol": symbol,
                        "notional_quote_units": str(int(spend)),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })
                    remaining_cash -= spend
                if gap - spend > DEADBAND * equity:
                    underfilled = True
        self.pending_targets = targets if (sold_any and underfilled) else None
        return orders

    def decide(self, bar_index, account):
        equity = int(account["equity_quote_units"])
        if equity <= 0:
            return []
        if self.pending_targets is not None:
            targets = self.pending_targets
            self.pending_targets = None
            return self.orders_for_targets(targets, account, equity)
        if bar_index == 0 and STARTER_GROSS > 0:
            targets = {s: STARTER_GROSS / len(self.symbols) for s in self.symbols}
            self.last_decision_bar = bar_index
            return self.orders_for_targets(targets, account, equity)
        if bar_index < MIN_HISTORY:
            return []
        if bar_index - self.last_decision_bar < CHECK_EVERY:
            return self.emergency_orders(bar_index, account, equity)
        return self.scheduled_orders(bar_index, account, equity)

    def emergency_orders(self, bar_index, account, equity):
        """Cut gross exposure fast if the whole market drops between checks."""
        if EMERGENCY_DROP is None or not all(
            len(self.closes[s]) > 3 for s in self.symbols
        ):
            return []
        three_bar_move = sum(
            math.log(self.closes[s][-1] / self.closes[s][-4]) for s in self.symbols
        ) / len(self.symbols)
        values, _ = self.position_values(account)
        current_gross = sum(values.values()) / equity
        if three_bar_move >= EMERGENCY_DROP or current_gross <= EMERGENCY_GROSS:
            return []
        scale = EMERGENCY_GROSS / current_gross
        targets = {
            symbol: values[symbol] / equity * scale for symbol in self.symbols
        }
        self.last_decision_bar = bar_index
        return self.orders_for_targets(targets, account, equity)

    def scheduled_orders(self, bar_index, account, equity):
        targets = self.target_weights()
        values, _ = self.position_values(account)
        change = sum(
            abs(targets.get(s, 0.0) - values[s] / equity) for s in self.symbols
        )
        if change < HYSTERESIS:
            return []
        self.last_decision_bar = bar_index
        return self.orders_for_targets(targets, account, equity)

    def on_batch(self, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol not in self.meta:
                continue
            raw_close = int(bar["c"])
            self.latest_raw_close[symbol] = raw_close
            self.closes[symbol].append(raw_close / 10 ** self.meta[symbol]["price_scale"])
        seq = batch["seq"]
        if seq < self.warmup:
            return {"type": "reply", "seq": seq, "orders": []}
        orders = self.decide(seq - self.warmup, batch["account"])
        return {"type": "reply", "seq": seq, "orders": orders}


def main():
    bot = None
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch" and bot is not None:
            reply = bot.on_batch(message)
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
