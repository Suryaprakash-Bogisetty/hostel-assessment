CREATE DATABASE IF NOT EXISTS hotel_intel;

-- csv goes in here first, all text, so a bad value can't kill the load
CREATE TABLE IF NOT EXISTS hotel_intel.stg_supplier_offers
(
    Search_ID String, Hotel_ID String, Hotel_Name String, City String,
    Child_ID String, Meal_Plan String, Cancellation_Policy String,
    Supplier String, Supplier_Hotel_ID Nullable(String), Supplier_Status String,
    Available String, Net_Rate_AED Nullable(String), Cancellation_Fee_AED Nullable(String),
    Free_Cancellation String, Cheapest_Supplier Nullable(String),
    Cheapest_Rate_AED Nullable(String), Is_Cheapest String,
    Price_Difference_From_Cheapest_AED Nullable(String),
    Comparison_Key String, Currency String
)
ENGINE = Memory;

-- one row per supplier offer. net_rate_aed is Nullable so missing stays NULL, not 0.
-- ReplacingMergeTree + ingest_version lets me reload the same file without duplicates.
-- No date column in this data, so I partition on a hash of hotel_id (16 buckets).
CREATE TABLE IF NOT EXISTS hotel_intel.supplier_offers
(
    search_id            LowCardinality(String),
    hotel_id             LowCardinality(String),
    hotel_name           String,
    city                 LowCardinality(String),
    child_id             String,
    meal_plan            Enum8('RO' = 1, 'BB' = 2, 'HB' = 3, 'FB' = 4),
    cancellation_policy  Enum8('Refundable' = 1, 'Non-Refundable' = 2),
    supplier             LowCardinality(String),
    supplier_hotel_id    Nullable(String),
    supplier_status      Enum8('AVAILABLE' = 1, 'NO_RATE' = 2, 'NOT_MAPPED' = 3),
    net_rate_aed         Nullable(Decimal64(2)),
    cancellation_fee_aed Nullable(Decimal64(2)),
    free_cancellation    Enum8('Yes' = 1, 'No' = 2, 'N/A' = 3),
    currency             FixedString(3),
    is_eligible UInt8 MATERIALIZED
        (supplier_status = 'AVAILABLE') AND net_rate_aed IS NOT NULL AND net_rate_aed > 0,
    hotel_bucket UInt8 MATERIALIZED toUInt8(cityHash64(hotel_id) % 16),
    source_file          LowCardinality(String),
    ingest_version       UInt64,
    ingested_at          DateTime DEFAULT now()
)
ENGINE = ReplacingMergeTree(ingest_version)
PARTITION BY hotel_bucket
ORDER BY (hotel_id, search_id, meal_plan, cancellation_policy, supplier);

-- the csv's own cheapest answer, only kept to compare against my result
CREATE TABLE IF NOT EXISTS hotel_intel.source_cheapest_oracle
(
    search_id String, hotel_id String, meal_plan String, cancellation_policy String,
    cheapest_supplier Nullable(String), cheapest_rate_aed Nullable(Decimal64(2))
)
ENGINE = ReplacingMergeTree
ORDER BY (hotel_id, search_id, meal_plan, cancellation_policy);

-- best offer per group. sorting (rate, supplier) tuples = lowest rate, ties by supplier name
CREATE VIEW IF NOT EXISTS hotel_intel.best_offers_v AS
SELECT
    search_id, hotel_id, meal_plan, cancellation_policy,
    length(ranked)                                                      AS eligible_count,
    if(eligible_count >= 1, ranked[1].2, NULL)                          AS winner_supplier,
    if(eligible_count >= 1, ranked[1].1, NULL)                          AS winner_rate_aed,
    if(eligible_count >= 2, ranked[2].2, NULL)                          AS runner_up_supplier,
    if(eligible_count >= 2, ranked[2].1, NULL)                          AS runner_up_rate_aed,
    if(eligible_count >= 2, runner_up_rate_aed - winner_rate_aed, NULL) AS diff_aed,
    if(eligible_count >= 2,
       round(toFloat64(runner_up_rate_aed - winner_rate_aed) / toFloat64(runner_up_rate_aed) * 100, 2), NULL) AS diff_pct,
    toUInt8(eligible_count >= 2 AND ranked[1].1 = ranked[2].1)          AS is_tie,
    missing_suppliers,
    multiIf(eligible_count = 0, 'NO_ELIGIBLE_RATE',
            eligible_count = 1, 'SINGLE_ELIGIBLE_SUPPLIER',
            is_tie = 1,         'TIE_BROKEN_BY_SUPPLIER_ORDER',
                                'LOWEST_ELIGIBLE_RATE')                 AS primary_reason
FROM
(
    SELECT search_id, hotel_id, meal_plan, cancellation_policy,
           arraySort(groupArrayIf((net_rate_aed, supplier), is_eligible = 1)) AS ranked,
           arraySort(groupArrayIf(supplier, is_eligible = 0))                 AS missing_suppliers
    FROM hotel_intel.supplier_offers FINAL
    GROUP BY search_id, hotel_id, meal_plan, cancellation_policy
);

-- stored copy of the view so the API doesn't aggregate on every call
CREATE TABLE IF NOT EXISTS hotel_intel.best_offers
(
    search_id String, hotel_id String, meal_plan String, cancellation_policy String,
    eligible_count UInt8,
    winner_supplier Nullable(String), winner_rate_aed Nullable(Decimal64(2)),
    runner_up_supplier Nullable(String), runner_up_rate_aed Nullable(Decimal64(2)),
    diff_aed Nullable(Decimal64(2)), diff_pct Nullable(Float64),
    is_tie UInt8, missing_suppliers Array(String), primary_reason LowCardinality(String),
    refreshed_at DateTime DEFAULT now()
)
ENGINE = ReplacingMergeTree(refreshed_at)
ORDER BY (hotel_id, search_id, meal_plan, cancellation_policy);

-- how each supplier did in every past group, used for the recommendation
CREATE TABLE IF NOT EXISTS hotel_intel.supplier_search_outcomes
(
    hotel_id String, search_id String, meal_plan String, cancellation_policy String,
    supplier LowCardinality(String),
    is_eligible UInt8,
    is_win UInt8,
    gap_pct Nullable(Float64)
)
ENGINE = ReplacingMergeTree
ORDER BY (hotel_id, meal_plan, cancellation_policy, search_id, supplier);

-- global win rate per supplier / meal / policy, refreshed at ingest (tiny table, used as the prior)
CREATE TABLE IF NOT EXISTS hotel_intel.global_win_rates
(
    meal_plan String, cancellation_policy String, supplier LowCardinality(String),
    global_win_rate Float64, refreshed_at DateTime DEFAULT now()
)
ENGINE = ReplacingMergeTree(refreshed_at)
ORDER BY (meal_plan, cancellation_policy, supplier);
