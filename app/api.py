import os
import random
import time
from enum import Enum
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Response
from fastapi.responses import FileResponse

from .ch_store import ClickHouseStore
from .engine import Store, load_csv, recommend
from .llm_explain import explain_with_llm

CSV = os.environ.get("DATA_CSV", str(Path(__file__).resolve().parent.parent / "dubai_training.csv"))
LATENCY_TARGET_MS = 100
INDEX_HTML = Path(__file__).resolve().parent / "static" / "index.html"

app = FastAPI(title="Dubai Hotel Supplier Intelligence")
ch = ClickHouseStore()
_csv_store = None


def get_csv_store():
    # fallback only, loaded the first time ClickHouse is not reachable
    global _csv_store
    if _csv_store is None:
        _csv_store = Store(load_csv(CSV))
    return _csv_store


class Meal(str, Enum):
    RO = "RO"
    BB = "BB"


class Policy(str, Enum):
    Refundable = "Refundable"
    NonRefundable = "Non-Refundable"


@lru_cache(maxsize=50000)
def ch_recommend(search_id, hotel_id, meal, pol):
    return recommend(ch, search_id, hotel_id, meal, pol)


_llm_memo = {}


def llm_text(search_id, hotel_id, meal, pol, body):
    key = (search_id, hotel_id, meal, pol)
    if key not in _llm_memo:
        text = explain_with_llm(body)
        if text is None:
            return None         # failures are not remembered, so it retries next time
        _llm_memo[key] = text
    return _llm_memo[key]


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(INDEX_HTML)


@app.get("/api/v1/sample")
def sample():
    # a random valid group, handy for the UI
    try:
        return ch.sample()
    except Exception:
        h, s, m, p = random.choice(list(get_csv_store().groups))
        return {"hotelId": h, "searchId": s, "mealPlan": m, "cancellationPolicy": p}


@app.get("/health")
def health():
    try:
        hotels, searches = ch.counts()
        return {"status": "ok", "backend": "clickhouse", "hotels": hotels, "searches": searches}
    except Exception:
        s = get_csv_store()
        return {"status": "degraded", "backend": "csv-fallback",
                "hotels": len(s.hotels), "searches": len(s.searches)}


@app.get("/api/v1/hotels/{hotelId}/supplier-recommendation")
def supplier_recommendation(hotelId: str, response: Response,
                            searchId: str = Query(..., min_length=1),
                            mealPlan: Meal = Query(...),
                            cancellationPolicy: Policy = Query(...),
                            llm: bool = Query(False)):
    start = time.perf_counter()
    args = (searchId, hotelId, mealPlan.value, cancellationPolicy.value)
    source = "clickhouse"
    try:
        body = ch_recommend(*args)
    except KeyError:
        raise HTTPException(404, detail={"error": "NO_OFFER_GROUP",
                                         "message": "No offers for this hotel/search/mealPlan/policy"})
    except Exception:
        # clickhouse down or too slow -> answer from the csv copy instead of failing
        source = "csv-fallback"
        try:
            body = recommend(get_csv_store(), *args)
        except KeyError:
            raise HTTPException(404, detail={"error": "NO_OFFER_GROUP",
                                             "message": "No offers for this hotel/search/mealPlan/policy"})
    body = dict(body)       # the cached dict is shared, so copy before adding to it
    if llm:
        text = llm_text(searchId, hotelId, mealPlan.value, cancellationPolicy.value, body)
        body["explanationLlm"] = text
        body["explanationSource"] = "local-llm" if text else "template (llm unavailable or rejected)"
    ms = (time.perf_counter() - start) * 1000
    response.headers["X-Latency-Ms"] = f"{ms:.2f}"
    response.headers["Cache-Control"] = "private, max-age=60"
    return {**body, "meta": {"source": source, "latencyTargetMs": LATENCY_TARGET_MS,
                             "latencyMs": round(ms, 2)}}
