#!/bin/sh
# runs once inside docker compose: creates the tables and loads the csv if the table is empty
set -e
CH="clickhouse-client --host clickhouse"

$CH --multiquery < /work/sql/01_schema.sql

rows=$($CH -q "SELECT count() FROM hotel_intel.supplier_offers")
if [ "$rows" != "0" ]; then
  echo "supplier_offers already has $rows rows, skipping load"
  exit 0
fi

echo "loading csv..."
tail -c +4 /work/dubai_training.csv | $CH --query "INSERT INTO hotel_intel.stg_supplier_offers FORMAT CSVWithNames"
$CH --multiquery < /work/sql/02_ingest.sql
echo "done: $($CH -q 'SELECT count() FROM hotel_intel.supplier_offers FINAL') rows"
