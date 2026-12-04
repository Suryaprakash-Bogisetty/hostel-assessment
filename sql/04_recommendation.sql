-- historical ranking for one hotel / meal / policy.
-- params: hotel_id, meal_plan, policy, search_id
-- the current search is left out so it doesn't count toward its own recommendation.
-- score = 0.5 * win rate + 0.3 * price advantage + 0.2 * coverage
-- win rate is pulled toward the global win rate (m = 3) because n is tiny
WITH hist AS (
    SELECT supplier,
           count()                         AS n,
           sum(is_eligible)                AS eligible_n,
           sum(is_win)                     AS wins,
           avgIf(gap_pct, is_eligible = 1) AS avg_gap_pct
    FROM hotel_intel.supplier_search_outcomes FINAL
    WHERE hotel_id = {hotel_id:String} AND meal_plan = {meal_plan:String}
      AND cancellation_policy = {policy:String} AND search_id != {search_id:String}
      AND search_id IN (SELECT search_id FROM hotel_intel.best_offers FINAL
                        WHERE hotel_id = {hotel_id:String} AND meal_plan = {meal_plan:String}
                          AND cancellation_policy = {policy:String} AND eligible_count > 0)
    GROUP BY supplier
),
glob AS (
    SELECT supplier, global_win_rate
    FROM hotel_intel.global_win_rates FINAL
    WHERE meal_plan = {meal_plan:String} AND cancellation_policy = {policy:String}
)
SELECT g.supplier,
       h.n, h.eligible_n, h.wins,
       (ifNull(h.wins, 0) + 3 * g.global_win_rate) / (ifNull(h.n, 0) + 3)                    AS shrunk_win_rate,
       1 - least(ifNull(h.avg_gap_pct, 25) / 25, 1)                                           AS price_advantage,
       if(ifNull(h.n, 0) = 0, 0, h.eligible_n / h.n)                                          AS coverage,
       round(0.5 * shrunk_win_rate + 0.3 * price_advantage + 0.2 * coverage, 4)               AS score,
       ifNull(h.n, 0) / (ifNull(h.n, 0) + 5)                                                  AS confidence,
       h.avg_gap_pct
FROM glob g LEFT JOIN hist h USING (supplier)
ORDER BY score DESC, g.supplier ASC;
