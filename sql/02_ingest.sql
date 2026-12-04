-- load the csv into staging first (file starts with a BOM, so skip 3 bytes):
--   tail -c +4 dubai_training.csv | clickhouse-client \
--     --query "INSERT INTO hotel_intel.stg_supplier_offers FORMAT CSVWithNames"

INSERT INTO hotel_intel.supplier_offers
    (search_id, hotel_id, hotel_name, city, child_id, meal_plan, cancellation_policy,
     supplier, supplier_hotel_id, supplier_status, net_rate_aed, cancellation_fee_aed,
     free_cancellation, currency, source_file, ingest_version)
SELECT
    Search_ID, Hotel_ID, Hotel_Name, City, Child_ID, Meal_Plan, Cancellation_Policy,
    Supplier, nullIf(Supplier_Hotel_ID, ''), Supplier_Status,
    if(Supplier_Status = 'AVAILABLE', toDecimal64OrNull(Net_Rate_AED, 2), NULL),
    if(Supplier_Status = 'AVAILABLE', toDecimal64OrNull(Cancellation_Fee_AED, 2), NULL),
    Free_Cancellation, Currency, 'dubai_training.csv', toUInt64(toUnixTimestamp(now()))
FROM hotel_intel.stg_supplier_offers;

INSERT INTO hotel_intel.source_cheapest_oracle
SELECT DISTINCT Search_ID, Hotel_ID, Meal_Plan, Cancellation_Policy,
       nullIf(Cheapest_Supplier, ''), toDecimal64OrNull(Cheapest_Rate_AED, 2)
FROM hotel_intel.stg_supplier_offers;

TRUNCATE TABLE hotel_intel.stg_supplier_offers;

INSERT INTO hotel_intel.best_offers
SELECT search_id, hotel_id, meal_plan, cancellation_policy, eligible_count,
       winner_supplier, winner_rate_aed, runner_up_supplier, runner_up_rate_aed,
       diff_aed, diff_pct, is_tie, missing_suppliers, primary_reason, now()
FROM hotel_intel.best_offers_v;

INSERT INTO hotel_intel.supplier_search_outcomes
SELECT o.hotel_id, o.search_id, o.meal_plan, o.cancellation_policy, o.supplier,
       o.is_eligible,
       toUInt8(o.is_eligible AND o.net_rate_aed = b.winner_rate_aed),
       if(o.is_eligible, round(toFloat64(o.net_rate_aed - b.winner_rate_aed) / toFloat64(b.winner_rate_aed) * 100, 4), NULL)
FROM hotel_intel.supplier_offers AS o FINAL
INNER JOIN hotel_intel.best_offers AS b FINAL
  ON o.hotel_id = b.hotel_id AND o.search_id = b.search_id
 AND o.meal_plan = b.meal_plan AND o.cancellation_policy = b.cancellation_policy;

INSERT INTO hotel_intel.global_win_rates (meal_plan, cancellation_policy, supplier, global_win_rate)
SELECT meal_plan, cancellation_policy, supplier, sum(is_win) / count()
FROM hotel_intel.supplier_search_outcomes FINAL
GROUP BY meal_plan, cancellation_policy, supplier;

-- re-ingesting: load the file again, newer ingest_version replaces the old row.
-- Use FINAL when reading until the background merge has run.
