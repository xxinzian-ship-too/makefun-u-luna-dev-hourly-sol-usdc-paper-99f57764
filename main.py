#!/usr/bin/env python3
"""Deterministic hourly paper-trading bot (bars-replay/v1). Paper only.
Trend+momentum rotation across the universe with stop/trailing exits.
Params: fast=7 slow=21 mom=10 stop=0.06 trail=0.045 alloc=0.35."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars
FAST, SLOW, MOM = 7, 21, 10
STOP, TRAIL, ALLOC = 0.06, 0.045, 0.35
hist = {}; peak = {}; entry = {}
def ema(vals, span):
    k = 2.0 / (span + 1); e = vals[0]
    for v in vals[1:]: e = v * k + e * (1 - k)
    return e
def on_batch(state, batch):
    for bar in batch.get("bars", []):
        hist.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up: return []
    orders = []
    held = set(state.positions.keys())
    for sym in sorted(held):
        h = hist.get(sym, [])
        if not h: continue
        px = h[-1]; peak[sym] = max(peak.get(sym, px), px)
        e = entry.get(sym, px)
        if px < e * (1 - STOP) or px < peak[sym] * (1 - TRAIL):
            orders.append({"side": "sell", "symbol": sym, "qty": state.positions[sym].qty, "max_slippage_bps": 300})
            peak.pop(sym, None); entry.pop(sym, None)
    if orders: return orders
    scored = []
    for sym, h in hist.items():
        if sym in held or len(h) < SLOW + 2: continue
        if ema(h[-FAST-5:], FAST) > ema(h[-SLOW-5:], SLOW) and h[-1] > h[-1-MOM]:
            scored.append(((h[-1] / h[-1-MOM] - 1), sym))
    scored.sort(reverse=True)
    room = max(0, 3 - len(held))
    for _, sym in scored[:room]:
        spend = int(state.cash * ALLOC)
        room_w = state.weight_room(sym)
        spend = min(spend, room_w)
        if spend > 0:
            orders.append({"side": "buy", "symbol": sym, "notional_quote_units": spend, "max_slippage_bps": 300})
            entry[sym] = hist[sym][-1]; peak[sym] = hist[sym][-1]
    return orders
if __name__ == "__main__":
    makefun_bars.run(on_batch)
