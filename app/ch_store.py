import json
import os
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal
from pathlib import Path

from .engine import Offer

CH_URL = os.environ.get("CH_URL", "http://localhost:18123")
DB = "hotel_intel"
SQL_DIR = Path(__file__).resolve().parent.parent / "sql"


def _history_sql():
    # reuse the same file I tested in clickhouse-client, just without comments / trailing ;
    lines = [l for l in (SQL_DIR / "04_recommendation.sql").read_text().splitlines()
             if not l.lstrip().startswith("--")]
    return "\n".join(lines).strip().rstrip(";")


HISTORY_SQL = _history_sql()

OFFERS_SQL = f"""
SELECT search_id, hotel_id, meal_plan, cancellation_policy, supplier, supplier_status,
       net_rate_aed, free_cancellation
FROM {DB}.supplier_offers FINAL
WHERE hotel_id = {{hotel_id:String}} AND search_id = {{search_id:String}}
  AND meal_plan = {{meal_plan:String}} AND cancellation_policy = {{policy:String}}
"""


class ClickHouseStore:
    def __init__(self, url=CH_URL, timeout=2):
        self.url = url
        self.timeout = timeout

    def _query(self, sql, **params):
        qs = {"default_format": "JSON", "database": DB}
        qs.update({f"param_{k}": v for k, v in params.items()})
        req = urllib.request.Request(self.url + "/?" + urllib.parse.urlencode(qs),
                                     data=sql.encode(), method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.load(resp)["data"]

    def ping(self):
        return self._query("SELECT 1")[0] is not None

    def counts(self):
        row = self._query(f"SELECT uniqExact(hotel_id) h, uniqExact(search_id) s FROM {DB}.supplier_offers")[0]
        return int(row["h"]), int(row["s"])

    def sample(self):
        r = self._query(f"SELECT hotel_id, search_id, meal_plan, cancellation_policy FROM {DB}.best_offers FINAL ORDER BY rand() LIMIT 1")[0]
        return {"hotelId": r["hotel_id"], "searchId": r["search_id"],
                "mealPlan": r["meal_plan"], "cancellationPolicy": r["cancellation_policy"]}

    def group(self, search_id, hotel_id, meal, pol):
        rows = self._query(OFFERS_SQL, hotel_id=hotel_id, search_id=search_id, meal_plan=meal, policy=pol)
        if not rows:
            return None
        offers = []
        for r in rows:
            rate = None
            if r["supplier_status"] == "AVAILABLE" and r["net_rate_aed"] is not None:
                rate = Decimal(str(r["net_rate_aed"]))
            offers.append(Offer(r["search_id"], r["hotel_id"], r["meal_plan"], r["cancellation_policy"],
                                r["supplier"], r["supplier_status"], rate, r["free_cancellation"]))
        return offers

    def history(self, hotel_id, meal, pol, exclude_search):
        rows = self._query(HISTORY_SQL, hotel_id=hotel_id, meal_plan=meal, policy=pol,
                           search_id=exclude_search)
        out = []
        for r in rows:
            gap = r["avg_gap_pct"]
            out.append({"supplier": r["supplier"], "searchesObserved": int(r["n"] or 0),
                        "eligibleSearches": int(r["eligible_n"] or 0), "wins": int(r["wins"] or 0),
                        "shrunkWinRate": round(r["shrunk_win_rate"], 4),
                        "avgPriceGapPct": None if gap is None else round(gap, 2),
                        "priceAdvantage": round(r["price_advantage"], 4),
                        "coverage": round(r["coverage"], 4), "score": round(r["score"], 4)})
        return out
