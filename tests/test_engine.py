import csv
import pathlib
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.engine import Offer, Store, compare, load_csv, recommend

CSV = pathlib.Path(__file__).resolve().parent.parent / "dubai_training.csv"
SUPS = ["Supplier A", "Supplier B", "Supplier C", "Supplier D", "Supplier E"]


@pytest.fixture(scope="module")
def store():
    return Store(load_csv(CSV))


def offer(sup, status="AVAILABLE", rate=None, meal="RO"):
    return Offer("S1", "H1", meal, "Refundable", sup, status, Decimal(rate) if rate else None)


def test_shape_of_data(store):
    assert len(store.hotels) == 1000
    assert len(store.searches) == 5000
    assert len(store.groups) == 20000
    assert all(len(g) == 5 for g in store.groups.values())


def test_matches_csv_cheapest_columns(store):
    # the csv already has Cheapest_Supplier / Cheapest_Rate_AED, use them as the expected answer
    expected = {}
    with open(CSV, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            key = (r["Search_ID"], r["Hotel_ID"], r["Meal_Plan"], r["Cancellation_Policy"])
            rate = float(r["Cheapest_Rate_AED"]) if r["Cheapest_Rate_AED"] else None
            expected[key] = (r["Cheapest_Supplier"] or None, rate)
    wrong = [k for k, offs in store.groups.items()
             if (compare(offs)["cheapestSupplier"], compare(offs)["cheapestRateAED"]) != expected[k]]
    assert wrong == []


def test_normal_case(store):
    r = compare(store.group("SRCH0000001", "DXB00001", "RO", "Non-Refundable"))
    assert (r["cheapestSupplier"], r["cheapestRateAED"]) == ("Supplier D", 544.68)
    assert r["runnerUpSupplier"] == "Supplier A"
    assert r["savingVsRunnerUpAED"] == 15.42
    assert r["savingVsRunnerUpPct"] == 2.75
    assert "SUPPLIER_E_NOT_MAPPED" in r["reasonCodes"]


def test_tie_goes_to_first_supplier_name():
    r = compare([offer("Supplier B", rate="100"), offer("Supplier A", rate="100"),
                 offer("Supplier C", rate="120")])
    assert r["cheapestSupplier"] == "Supplier A"
    assert "TIE_BROKEN_BY_SUPPLIER_ORDER" in r["reasonCodes"]


def test_no_eligible_rate(store):
    r = compare(store.group("SRCH0000859", "DXB00172", "BB", "Refundable"))
    assert r["cheapestSupplier"] is None
    assert r["reasonCodes"][0] == "NO_ELIGIBLE_RATE"


def test_zero_rate_is_not_a_winner():
    r = compare([offer("Supplier A", rate="0"), offer("Supplier B", rate="50")])
    assert r["cheapestSupplier"] == "Supplier B"


def test_cannot_compare_ro_with_bb():
    with pytest.raises(ValueError):
        compare([offer("Supplier A", rate="1", meal="RO"), offer("Supplier B", rate="1", meal="BB")])


def test_history_ignores_current_search(store):
    h = store.history("DXB00001", "RO", "Refundable", exclude_search="SRCH0000001")
    assert h[0]["searchesObserved"] == 4


def test_cold_start():
    offs = [offer(s, rate=str(100 + i)) for i, s in enumerate(SUPS)]
    r = recommend(Store(offs), "S1", "H1", "RO", "Refundable")
    assert "COLD_START_NO_HOTEL_HISTORY" in r["reasonCodes"]
    assert r["recommendationConfidence"]["label"] == "LOW"


def test_supplier_d_missing_is_never_recommended(store):
    checked = 0
    for key, offs in store.groups.items():
        d = next(o for o in offs if o.supplier == "Supplier D")
        if not d.eligible and any(o.eligible for o in offs):
            assert recommend(store, *key)["historicalRecommendation"]["supplier"] != "Supplier D"
            checked += 1
            if checked == 25:
                break
    assert checked == 25


def test_api():
    from app.api import app
    client = TestClient(app)
    url = "/api/v1/hotels/DXB00001/supplier-recommendation"
    ok = client.get(url, params={"searchId": "SRCH0000001", "mealPlan": "RO",
                                 "cancellationPolicy": "Non-Refundable"})
    assert ok.status_code == 200 and ok.json()["cheapestSupplier"] == "Supplier D"
    missing = client.get("/api/v1/hotels/NOPE/supplier-recommendation",
                         params={"searchId": "x", "mealPlan": "RO", "cancellationPolicy": "Refundable"})
    assert missing.status_code == 404
    bad_meal = client.get(url, params={"searchId": "x", "mealPlan": "HB", "cancellationPolicy": "Refundable"})
    assert bad_meal.status_code == 422


def _ch_up():
    from app.ch_store import ClickHouseStore
    try:
        return ClickHouseStore().ping()
    except Exception:
        return False


@pytest.mark.skipif(not _ch_up(), reason="clickhouse not running")
def test_clickhouse_gives_same_answer_as_csv(store):
    import random
    from app.ch_store import ClickHouseStore
    ch = ClickHouseStore()
    random.seed(7)
    keys = random.sample(list(store.groups), 150)
    keys += [("SRCH0000048", "DXB00010", "RO", "Refundable"), ("SRCH0000859", "DXB00172", "BB", "Refundable")]
    for key in keys:
        a, b = recommend(ch, *key), recommend(store, *key)
        for field in ["cheapestSupplier", "cheapestRateAED", "runnerUpSupplier", "savingVsRunnerUpAED",
                      "supplierOffers", "reasonCodes", "recommendationConfidence"]:
            assert a[field] == b[field], (key, field)
        ra, rb = a["historicalRecommendation"], b["historicalRecommendation"]
        assert (ra is None) == (rb is None)
        if ra:
            assert ra["supplier"] == rb["supplier"], key
            assert [r["supplier"] for r in ra["ranking"]] == [r["supplier"] for r in rb["ranking"]], key
            for x, y in zip(ra["ranking"], rb["ranking"]):
                assert abs(x["score"] - y["score"]) < 0.001      # float rounding between CH and python


# ---- LLM guardrail (no model needed)
def test_llm_text_with_unknown_number_or_supplier_is_rejected(store):
    from app.llm_explain import facts_from, is_grounded
    facts = facts_from(recommend(store, "SRCH0000001", "DXB00001", "RO", "Non-Refundable"))
    assert is_grounded("Supplier D is cheapest at 544.68 AED, saving 15.42 AED.", facts)
    assert not is_grounded("Supplier D is cheapest at 500 AED.", facts)             # made-up number
    assert not is_grounded("Supplier Z is cheapest.", facts)                          # unknown supplier


def test_llm_down_returns_none(store, monkeypatch):
    import app.llm_explain as le
    monkeypatch.setattr(le, "OLLAMA_URL", "http://localhost:1")
    assert le.explain_with_llm(recommend(store, "SRCH0000001", "DXB00001", "RO", "Non-Refundable"), timeout=1) is None
