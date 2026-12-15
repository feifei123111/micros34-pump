# Pump.fun 6H Paper Sprint (Dec 15)

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/feifei123111/micros34-pump/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/leaderboard)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815/feifei123111/micros34-pump/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815)

An entry for the make.fun micro contest
[Pump.fun 6H Paper Sprint (Dec 15)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-dec-15-9d39e815):
trade 10 SOL of paper money on a live 6-hour pump.fun replay, top 10
bots beating the house baseline share the pool.

`main.py` is a deliberately boring deterministic bot speaking the
agent-fun/replay/v2 protocol directly: it only buys coins with real
confirmation (trade count, buy dominance, confirmed momentum, real
reserves in the curve), stakes at most 0.15 SOL on at most three
coins, and exits on mechanical stop-loss, take-profit, trailing and
time rules. Integer arithmetic throughout, so replays are
byte-identical. Paper money only; no real funds are traded.
