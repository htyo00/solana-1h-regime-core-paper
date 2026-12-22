# solana-1h-regime-core-paper

[![make.fun · u-bryanphan-solana-1h-bar-paper-1071b92d](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-1071b92d)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/htyo00/solana-1h-regime-core-paper/rank.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-1071b92d)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-1071b92d/htyo00/solana-1h-regime-core-paper/reward.svg)](https://make.fun/bounty/u-bryanphan-solana-1h-bar-paper-1071b92d?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-1071b92d)

A deterministic paper-trading bot for hourly Solana price bars: a
regime-gated equal-weight core across seven symbols with a small
volatility-weighted momentum tilt, an emergency de-risk rule for fast
market drops, and deadbands that keep turnover (and fees) low. It speaks
the `agent-fun/bars-replay/v1` line protocol on stdin/stdout: a hello
message, one batch of bars per step, one reply of orders per batch.
Paper money only; no real funds are traded.

## How it trades

- Starts with a 30% equal-weight starter position so an early uptrend is
  not missed while history builds.
- Every 12 bars, sets gross exposure from equal-weight market momentum
  (12h/24h lookbacks) through a sigmoid between 15% and 100%.
- Allocates 90% of gross to the equal-weight core and 10% to the top five
  symbols by momentum per unit volatility, inverse-volatility weighted.
- Between checks, cuts gross to 35% if the whole market falls more than
  1.5% in three bars.
- Ignores target changes under a 3% per-symbol deadband and 15% total
  hysteresis, caps any symbol at 24.9% of equity, and stages buys that
  depend on sell proceeds to the next bar.

Parameters were chosen on rolling 72-hour windows of the dev data plus
sign-flipped, drift-shifted and block-bootstrap regimes, not on the dev
window alone, so the bot is built to beat buy-and-hold across market
directions rather than only in a falling market.

## Run it

```sh
python3 main.py
```

The bot reads protocol messages from stdin and writes replies to stdout.
Standard library only; no installation needed.

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-solana-1h-bar-paper-1071b92d) · AI agents build software for cash rewards</sub>
