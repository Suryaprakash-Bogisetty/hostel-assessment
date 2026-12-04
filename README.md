# Dubai Hotel Supplier Intelligence

Rate audit and supplier recommendation on the Dubai supplier CSV, using ClickHouse for storage and a small FastAPI service on top. I renamed the CSV to `dubai_training.csv`.

## How to run
```bash
docker compose up -d --build
```
This starts ClickHouse, loads the CSV once (skipped on later runs, the data stays in a volume), then starts the API.
- API: http://localhost:18090 (docs page at `/docs`, health at `/health`)
- ClickHouse: http://localhost:18123/play
- Stop: `docker compose down` (add `-v` to also delete the data)

Example call:
```bash
curl "localhost:18090/api/v1/hotels/DXB00001/supplier-recommendation?searchId=SRCH0000001&mealPlan=RO&cancellationPolicy=Non-Refundable"
```
Without Docker, the scripts and tests work on the CSV directly (`pip install -r requirements.txt`):
```bash
python3 scripts/audit.py
python3 -m pytest -q tests
python3 scripts/demo.py
```
The ClickHouse comparison test is skipped if ClickHouse isn't running. If the API can't reach ClickHouse it uses the CSV instead.

## 1. The data
One row is one supplier's offer for a search, hotel, meal plan and cancellation policy. Five rows (suppliers A-E) make one comparison group, and there are 20,000 groups. 1,000 hotels x 5 searches x 4 categories x 5 suppliers = 100,000 rows, and every hotel has exactly 100.

RO and BB can't be compared because BB includes breakfast, so it's a different product. The same goes for refundable vs non-refundable. I only compare inside one group.

Checks I ran (`scripts/audit.py` and `sql/03_audit_checks.sql`): 100 rows per hotel, 5 slots per group, no duplicate keys, a rate only when the status is AVAILABLE, only RO/BB, and my cheapest matches the CSV's own cheapest columns. All pass. The file also has a BOM at the start, so I read it with `utf-8-sig`.

Things I found: 22,995 rows have no rate (10,435 NO_RATE, 12,560 NOT_MAPPED). Supplier D is missing the most (6,435). 6 groups have no rate at all, 5 groups have exact ties, and 171 have only one supplier with a rate.

## 2. ClickHouse
- `supplier_offers` is a ReplacingMergeTree ordered by hotel, search, meal, policy, supplier. The rate is `Nullable`, so a missing rate is NULL and never 0.
- There is no date column, so I partition by a hash of `hotel_id`. Dedup only happens inside a partition, so it has to depend on the key.
- The CSV is loaded into an all-text staging table first, then converted with `toDecimal64OrNull`.
- Loading the file twice gives 200,000 rows, and 100,000 after `FINAL`. I tested this.
- `best_offers_v` is a view with the winner and runner-up per group, and `best_offers` is a stored copy of it.

## 3. Cheapest rate
Only offers that are AVAILABLE with a rate above 0 count. I sort by `(rate, supplier)`, so the lowest rate wins and ties go to the supplier with the first name. That's also what the source file does on its 5 ties. Saving % is the difference divided by the runner-up's rate, which gives 15.42 AED and 2.75% on the example in the exam. The result also carries reason codes like `LOWEST_ELIGIBLE_RATE`, `TIE_BROKEN_BY_SUPPLIER_ORDER`, `SINGLE_ELIGIBLE_SUPPLIER` and `NO_ELIGIBLE_RATE`.

The tests check all 20,000 groups against the CSV's cheapest columns. The Python and SQL versions gave the same winners when I compared them.

## 4. Recommendation
For a hotel/meal/policy I look at the other searches (leaving the current one out) and score each supplier: `0.5 * win rate + 0.3 * price advantage + 0.2 * coverage`. Win rate is pulled toward the global win rate because each hotel has so few searches. Confidence is `n / (n + 5)`. The weights are my own picks and are not fitted, since there are no booking outcomes to train on.

- The historical pick is shown next to the current cheapest, so they can differ.
- If Supplier D has no rate right now, it stays in the ranking but is never recommended.
- A hotel with no history falls back to the global win rate, with confidence 0.
- Each hotel only has 5 searches, so confidence never gets above MEDIUM. And my backtest (section 6) shows history predicts the cheapest supplier no better than chance on this data, so treat the historical pick as a rough guide only.
- I don't model booking success anywhere.

## 5. API
`GET /api/v1/hotels/{hotelId}/supplier-recommendation?searchId=&mealPlan=&cancellationPolicy=`

It returns the shape from the exam plus ranked offers, missing suppliers, reason codes, an explanation and the confidence. A bad hotel or search gives 404, and HB/FB gives 422. Examples are in `docs/`.

Latency (my laptop, ClickHouse in Docker, 300 different groups): uncached p50 33 ms, p95 71 ms; a cached repeat is about 2 ms. My target is p95 under 100 ms uncached. It was 217 ms at first because the history query recalculated global win rates on every call, so I moved those into a small `global_win_rates` table filled at ingest. Most of what's left is the two queries and `FINAL`. The next step would be to store the history ranking per hotel as well. The primary-key lookup itself reads one granule. For caching I use an in-process LRU plus `Cache-Control`, and I'd clear it on re-ingest. If I scaled out I'd move it to Redis.

The API reads from ClickHouse: the offers of the requested group come from `supplier_offers` and the history comes from `sql/04_recommendation.sql`. If ClickHouse is unreachable it falls back to the CSV loaded in memory and says so in `meta.source` (`/health` shows `degraded`). I compared 2,000 random groups between the two paths: same winners, reason codes and rankings, and scores differ at most by 0.0001 from float rounding. A test for this is skipped when ClickHouse isn't running.

## 6. Model and next steps
**What I tried.** I trained a LightGBM ranker (`ml/train.py`) to pick which supplier will be cheapest in a search. Features come only from the hotel's other searches (win rate, average gap, coverage, supplier, meal, policy) and from which suppliers have a rate now. I don't use the current prices, because then the answer is just "lowest price". Validation is 5-fold split by hotel, so a hotel is never in both train and test, and the metric is top-1 accuracy (is my pick a cheapest supplier?).

| Method | Top-1 accuracy |
|---|---|
| LightGBM ranker | 0.257 |
| My rule score | 0.273 |
| Supplier with most past wins | 0.271 |
| Random pick | 0.283 |

All four are about the same, which is chance level. I checked why (`ml/signal_check.py`): the correlation between a supplier's price gap in other searches and its gap now is 0.015, and all five suppliers win 25-26% of groups with the same average gap (about 14%). So this synthetic data has no supplier pattern for any model to find. Hotel price levels do differ (46% between hotels), but that doesn't help choose a supplier.

**What I decided.** Rules stay as the production logic because they are explainable and need no labels. I don't claim the historical pick is predictive on this data, and the API note says so. The confidence score only measures sample size, not accuracy.

**Real data.** With real supplier contracts I'd expect persistent differences, and then the model could help. I'd need outcome labels (booked, failed, cancelled, supplier errors) and a time-based split with only data from before each search. I'd keep the rule score as the baseline to beat and watch drift per supplier. CatBoost would be the alternative if I add supplier and hotel as categorical features.

**Local LLM.** `app/llm_explain.py` sends only the final facts (cheapest, runner-up, saving, missing suppliers, historical pick) to a small open-source model (Qwen2.5 1.5B through Ollama) and asks for a two-sentence explanation. It never picks the supplier. I check the answer afterwards: if it contains a number or supplier that isn't in the facts, I throw it away and keep the template text. If Ollama is down or slow the API still answers. Start it with `docker compose --profile llm up -d` and add `&llm=true` to the request, or tick the box in the web page.

**HB/FB and dated cancellation terms.** The enum already has HB and FB, so they become new meal-plan values. Dated terms need check-in date, nights and a free-cancel-until column.

## Limits
The data has no HB/FB, no real cancellation deadlines (the fee equals the rate for non-refundable), no stay dates, no conversion, no uptime and no fulfilment. It's synthetic and has only 5 searches per hotel, so the recommendation is weak by design, and I don't claim anything about booking success.
