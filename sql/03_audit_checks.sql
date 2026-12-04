-- each of these should come back empty / 0

-- hotels that don't have exactly 100 rows
SELECT hotel_id, count() c FROM hotel_intel.supplier_offers FINAL GROUP BY hotel_id HAVING c != 100;

-- groups that don't have 5 supplier slots
SELECT search_id, hotel_id, meal_plan, cancellation_policy, count() c
FROM hotel_intel.supplier_offers FINAL GROUP BY 1,2,3,4 HAVING c != 5;

-- duplicate keys before merge
SELECT hotel_id, search_id, meal_plan, cancellation_policy, supplier, count() c
FROM hotel_intel.supplier_offers GROUP BY 1,2,3,4,5 HAVING c > 1;

-- AVAILABLE rows must have a rate, the others must not
SELECT supplier_status, countIf(net_rate_aed IS NULL) null_rate, countIf(net_rate_aed <= 0) not_positive
FROM hotel_intel.supplier_offers FINAL GROUP BY supplier_status;

-- anything not AED
SELECT currency, count() FROM hotel_intel.supplier_offers FINAL GROUP BY currency HAVING currency != 'AED';

-- rates more than 3x the group median
SELECT count() FROM (
  SELECT net_rate_aed r, median(toFloat64(net_rate_aed)) OVER (PARTITION BY search_id, hotel_id, meal_plan, cancellation_policy) med
  FROM hotel_intel.supplier_offers FINAL WHERE is_eligible) WHERE r > 3 * med;

-- my winner vs the csv's own cheapest columns
SELECT count() FROM hotel_intel.best_offers AS b FINAL
JOIN hotel_intel.source_cheapest_oracle AS o FINAL USING (search_id, hotel_id, meal_plan, cancellation_policy)
WHERE ifNull(b.winner_rate_aed, -1) != ifNull(o.cheapest_rate_aed, -1);
