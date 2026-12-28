"""Hourly SOL/USDC paper-trading entry.

Each bar the bot refreshes its close history, ranks symbols whose short
average sits above the long average with positive lookback momentum,
exits anything that is no longer the leader (or that tripped the loss /
trailing exits), and otherwise tops the leader up toward a fixed share
of equity. All fills are simulated by the vendored replay shim.
"""

import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SHORT_WINDOW = 7
LONG_WINDOW = 21
LOOKBACK = 10
LOSS_LIMIT = 0.06
TRAIL_LIMIT = 0.045
POSITION_SHARE = 0.35
ENTRY_BPS = 240
EXIT_BPS = 400
MAX_IMPACT_BPS = 120

history_by_symbol = defaultdict(list)
best_close_held = {}


def mean_of_tail(series, window):
    tail = series[-window:]
    return sum(tail) / len(tail)


def assess(symbol):
    """Return a ranking score when the symbol is in an uptrend, else None."""
    series = history_by_symbol.get(symbol, [])
    if len(series) < LONG_WINDOW or len(series) <= LOOKBACK:
        return None
    close = series[-1]
    short_avg = mean_of_tail(series, SHORT_WINDOW)
    long_avg = mean_of_tail(series, LONG_WINDOW)
    drift = close / series[-1 - LOOKBACK] - 1.0
    if short_avg <= long_avg or close <= long_avg or drift <= 0.0:
        return None
    return drift + short_avg / long_avg - 1.0


def must_exit(state, symbol):
    position = state.positions[symbol]
    if position.cost > 0 and state.value(symbol, position.qty) <= position.cost * (1.0 - LOSS_LIMIT):
        return True
    series = history_by_symbol.get(symbol, [])
    peak = best_close_held.get(symbol)
    return bool(peak and series and series[-1] <= peak * (1.0 - TRAIL_LIMIT))


def on_batch(state, batch):
    for bar in batch["bars"]:
        history_by_symbol[bar["symbol"]].append(int(bar["c"]))
    for symbol in list(best_close_held):
        if symbol not in state.positions:
            del best_close_held[symbol]
    for symbol in state.positions:
        series = history_by_symbol.get(symbol)
        if series:
            best_close_held[symbol] = max(best_close_held.get(symbol, 0), series[-1])

    if state.warming_up:
        return []

    scored = {s: assess(s) for s in state.symbols}
    ranked = [s for s, score in scored.items() if score is not None]
    leader = max(ranked, key=lambda s: scored[s]) if ranked else None

    exits = [
        {
            "side": "sell",
            "symbol": symbol,
            "qty": position.qty,
            "max_slippage_bps": EXIT_BPS,
        }
        for symbol, position in sorted(state.positions.items())
        if position.qty > 0
        and must_exit(state, symbol)
        or (
            position.qty > 0
            and symbol != leader
            and len(history_by_symbol.get(symbol, [])) >= LONG_WINDOW
        )
    ]
    if exits:
        return exits[: state.hello["caps"]["max_orders_per_bar"]]
    if leader is None:
        return []

    current = state.positions.get(leader)
    current_value = state.value(leader, current.qty) if current else 0
    budget = min(
        int(state.equity * POSITION_SHARE) - current_value,
        state.cash * 98 // 100,
        state.weight_room(leader),
    )
    minimum = max(1, state.equity // 500)
    if budget < minimum:
        return []
    impact = state.impact_bps(leader, budget)
    if impact and impact > MAX_IMPACT_BPS:
        budget = budget * MAX_IMPACT_BPS // impact
        if budget < minimum:
            return []
    return [
        {
            "side": "buy",
            "symbol": leader,
            "notional_quote_units": budget,
            "max_slippage_bps": ENTRY_BPS,
        }
    ]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
