# Usage projection

The dotted line in each usage graph is a projection of the pool's "% left" for the next 7 days.

## Method

1. **Demand.** Fleet Control samples each account's weekly % about every 2 minutes and keeps 8 days
   (`data/account-history.json`). For each account and each hour, it takes the net change of the %
   (a new reset time, or a drop of more than 10 points, counts as a reset: the use after it is the % shown).
   A net fall in one hour counts as 0. The pool's hourly use is the sum over accounts, weighted by plan size.
   The projected demand is a weighted average of these hours: each hour counts half as much as the hour
   24 hours newer (`HALF_LIFE` in `fleetctl/accounts.py`). With less than 12 hours of history, the
   week average is used.
2. **Drain.** The demand drains the account with the closest weekly reset first (the routers use
   "reset-first"). Signed-out accounts and accounts without quota data are not drained. At each reset the
   account's share comes back.
3. **Run-out.** An account "runs out" when the projection empties it before its own reset. The pool is
   "empty" where the projected total is below 0.5%.

Manual resets cannot be predicted, so the projection does not include them.

## Why this method (backtest, December 2026)

- On 4 months of OpenCodex request logs (GPT) and 2 months (Claude), a 24-hour half-life average was
  close to the best predictor of the next 6 hours to 7 days, with almost no bias. The old rule (the larger
  of the last ~6 hours and the week average) predicted about 40% too much use.
- Replaying 8 days of real quota samples through the dashboard code (`tools/backtest_projection.py`),
  mean error of the projected "% left", old -> new, in points of the pool:

| Pool | 6 h | 24 h | 72 h |
|---|---|---|---|
| GPT | 1.6 -> 1.2 | 5.1 -> 2.5 | 12.8 -> 6.2 |
| Claude | 1.8 -> 2.3 | 8.2 -> 7.3 | 30.1 -> 25.9 |
| Gemini | 1.7 -> 1.3 | 6.8 -> 4.2 | 20.3 -> 15.7 |

Use is bursty. Even with the best method, actual use over 72 hours is between 0.25x and 3x the
projection in 60% of cases, so read the dotted line as the most likely path, not a promise.


## Pace line

The pool header shows the use of the last 2 hours as % of the pool per day, for example "fast: 32%/day, safe 8".

- "safe" is the highest steady rate that does not run the pool dry in the next 7 days (drain the soonest reset first, resets refill).
- The lowest steady rate that leaves no more than 1% of the pool unused at the resets is in the tooltip. When one account resets soon, it can be higher than "safe"; then no steady rate meets both, and only "safe" is used.
- fast: more than 1.15 × safe. slow: less than 0.85 × the low rate. Else on pace.

## What was tested and not used (Dec 12, 2026)

On hourly demand from the OpenCodex usage logs (GPT Aug–Dec, Claude Aug–Nov):

- Hour of day added to the 24h average: same error as the 24h average.
- Hour of week: worse at every horizon (GPT 2h 1.04 vs 0.85; Claude 6h 0.75 vs 0.58).
- The last 2 hours predict the next 2 hours best (GPT 0.49 vs 0.85; Claude 0.49 vs 0.62). This is why the pace line uses them.
- A damped projection (3h half-life for 6 hours, then the 24h average) in tools/backtest_projection.py: within 0.1 point on the Mac history, up to 2.2 points worse on the tingbox history (Claude, 24h). Not used.
