import csv
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

SUPPLIERS = ["Supplier A", "Supplier B", "Supplier C", "Supplier D", "Supplier E"]
SHRINK_M = 3
GAP_CAP_PCT = 25.0
CONF_K = 5


@dataclass(frozen=True)
class Offer:
    search_id: str
    hotel_id: str
    meal_plan: str
    policy: str
    supplier: str
    status: str
    rate: Optional[Decimal]
    free_cancellation: str = "N/A"

    @property
    def eligible(self):
        return self.status == "AVAILABLE" and self.rate is not None and self.rate > 0


def load_csv(path):
    offers = []
    # utf-8-sig because the file starts with a BOM
    with open(path, newline="", encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            rate = None
            if r["Supplier_Status"] == "AVAILABLE" and r["Net_Rate_AED"]:
                rate = Decimal(r["Net_Rate_AED"])
            offers.append(Offer(r["Search_ID"], r["Hotel_ID"], r["Meal_Plan"],
                                r["Cancellation_Policy"], r["Supplier"],
                                r["Supplier_Status"], rate, r["Free_Cancellation"]))
    return offers


def compare(offers):
    """Pick the cheapest eligible offer inside one group (same search/hotel/meal/policy)."""
    keys = {(o.search_id, o.hotel_id, o.meal_plan, o.policy) for o in offers}
    if len(keys) != 1:
        raise ValueError("offers are from different comparison groups")
    sid, hid, meal, pol = keys.pop()

    # lowest rate wins, tie -> supplier name order
    ranked = sorted((o for o in offers if o.eligible), key=lambda o: (o.rate, o.supplier))
    missing = sorted((o for o in offers if not o.eligible), key=lambda o: o.supplier)

    res = {"searchId": sid, "hotelId": hid, "mealPlan": meal, "cancellationPolicy": pol,
           "currency": "AED", "cheapestSupplier": None, "cheapestRateAED": None,
           "runnerUpSupplier": None, "runnerUpRateAED": None,
           "savingVsRunnerUpAED": None, "savingVsRunnerUpPct": None}
    reasons = []

    if not ranked:
        reasons.append("NO_ELIGIBLE_RATE")
    else:
        best = ranked[0]
        res["cheapestSupplier"] = best.supplier
        res["cheapestRateAED"] = float(best.rate)
        if len(ranked) == 1:
            reasons.append("SINGLE_ELIGIBLE_SUPPLIER")
        else:
            second = ranked[1]
            diff = second.rate - best.rate
            res["runnerUpSupplier"] = second.supplier
            res["runnerUpRateAED"] = float(second.rate)
            res["savingVsRunnerUpAED"] = float(diff)
            res["savingVsRunnerUpPct"] = float(round(diff / second.rate * 100, 2))
            reasons.append("TIE_BROKEN_BY_SUPPLIER_ORDER" if diff == 0 else "LOWEST_ELIGIBLE_RATE")

    for o in missing:
        reasons.append(o.supplier.upper().replace(" ", "_") + "_" + o.status)

    res["supplierOffers"] = [
        {"supplier": o.supplier, "status": o.status, "rateAED": float(o.rate), "rank": i + 1,
         "gapToCheapestAED": float(o.rate - ranked[0].rate), "freeCancellation": o.free_cancellation}
        for i, o in enumerate(ranked)
    ] + [{"supplier": o.supplier, "status": o.status, "rateAED": None, "rank": None} for o in missing]
    res["missingSuppliers"] = [{"supplier": o.supplier, "status": o.status} for o in missing]
    res["reasonCodes"] = reasons
    res["explanation"] = explain(res)
    return res


def explain(r):
    if r["cheapestSupplier"] is None:
        return "No supplier has an eligible AED rate for this meal plan and cancellation policy."
    text = f"{r['cheapestSupplier']} is cheapest at AED {r['cheapestRateAED']:.2f}"
    if r["runnerUpSupplier"]:
        text += (f", runner-up {r['runnerUpSupplier']} at AED {r['runnerUpRateAED']:.2f} "
                 f"(saves AED {r['savingVsRunnerUpAED']:.2f}, {r['savingVsRunnerUpPct']:.2f}%).")
        if r["savingVsRunnerUpAED"] == 0:
            text += " Same price, picked by supplier name."
    else:
        text += ", the only supplier with a rate, so no runner-up."
    if r["missingSuppliers"]:
        text += " Left out: " + ", ".join(f"{m['supplier']} ({m['status']})" for m in r["missingSuppliers"]) + "."
    return text


class Store:
    def __init__(self, offers):
        self.groups = defaultdict(list)
        for o in offers:
            self.groups[(o.search_id, o.hotel_id, o.meal_plan, o.policy)].append(o)

        self.hotels = set()
        self.searches = set()
        self.searches_by_cat = defaultdict(list)    # (hotel, meal, policy) -> search ids
        for sid, hid, meal, pol in self.groups:
            self.hotels.add(hid)
            self.searches.add(sid)
            self.searches_by_cat[(hid, meal, pol)].append(sid)

        # per group, per supplier: (has_rate, won, gap_pct)
        self.outcome = {}
        wins = defaultdict(int)
        total = defaultdict(int)
        for key, offs in self.groups.items():
            rates = [o.rate for o in offs if o.eligible]
            lowest = min(rates) if rates else None
            res = {}
            for o in offs:
                if o.eligible:
                    res[o.supplier] = (True, o.rate == lowest, round(float((o.rate - lowest) / lowest * 100), 4))
                else:
                    res[o.supplier] = (False, False, None)
                wins[(key[2], key[3], o.supplier)] += res[o.supplier][1]
                total[(key[2], key[3], o.supplier)] += 1
            self.outcome[key] = res
        self.global_win = {k: wins[k] / total[k] for k in total}

    def group(self, search_id, hotel_id, meal, pol):
        return self.groups.get((search_id, hotel_id, meal, pol))

    def history(self, hotel_id, meal, pol, exclude_search):
        # skip the current search so it doesn't vote on its own result
        sids = [s for s in self.searches_by_cat.get((hotel_id, meal, pol), []) if s != exclude_search]
        sids = [s for s in sids if any(v[0] for v in self.outcome[(s, hotel_id, meal, pol)].values())]
        n = len(sids)

        rows = []
        for sup in SUPPLIERS:
            have_rate = wins = 0
            gaps = []
            for s in sids:
                has, won, gap = self.outcome[(s, hotel_id, meal, pol)].get(sup, (False, False, None))
                have_rate += has
                wins += won
                if gap is not None:
                    gaps.append(gap)

            prior = self.global_win.get((meal, pol, sup), 0.0)
            win_rate = (wins + SHRINK_M * prior) / (n + SHRINK_M)
            avg_gap = sum(gaps) / len(gaps) if gaps else None
            price_adv = 1 - min((avg_gap if avg_gap is not None else GAP_CAP_PCT) / GAP_CAP_PCT, 1)
            coverage = have_rate / n if n else 0.0
            score = 0.5 * win_rate + 0.3 * price_adv + 0.2 * coverage

            rows.append({"supplier": sup, "searchesObserved": n, "eligibleSearches": have_rate,
                         "wins": wins, "shrunkWinRate": round(win_rate, 4),
                         "avgPriceGapPct": None if avg_gap is None else round(avg_gap, 2),
                         "priceAdvantage": round(price_adv, 4), "coverage": round(coverage, 4),
                         "score": round(score, 4)})
        rows.sort(key=lambda r: (-r["score"], r["supplier"]))
        return rows


def confidence_label(c):
    if c >= 0.6:
        return "HIGH"
    return "MEDIUM" if c >= 0.3 else "LOW"


def recommend(store, search_id, hotel_id, meal, pol):
    offers = store.group(search_id, hotel_id, meal, pol)
    if offers is None:
        raise KeyError((search_id, hotel_id, meal, pol))

    out = compare(offers)
    hist = store.history(hotel_id, meal, pol, exclude_search=search_id)
    n = hist[0]["searchesObserved"]
    has_rate_now = {o["supplier"] for o in out["supplierOffers"] if o["rateAED"] is not None}

    if n == 0:
        basis, conf = "GLOBAL_PRIOR_COLD_START", 0.0
        out["reasonCodes"].append("COLD_START_NO_HOTEL_HISTORY")
    else:
        basis, conf = "HOTEL_HISTORY_LEAVE_ONE_OUT", round(n / (n + CONF_K), 4)
        if n < 3:
            out["reasonCodes"].append("LOW_SAMPLE_SIZE")

    ranking = [dict(r, currentlyEligible=r["supplier"] in has_rate_now) for r in hist]
    pick = next((r for r in ranking if r["currentlyEligible"]), None)

    if pick is None:
        out["historicalRecommendation"] = None
        out["recommendationConfidence"] = None
    else:
        out["historicalRecommendation"] = {
            "supplier": pick["supplier"], "basis": basis, "searchesObserved": n, "ranking": ranking,
            "agreesWithCurrentCheapest": pick["supplier"] == out["cheapestSupplier"],
            "note": "Based on price and coverage only. Booking success / uptime are not in the data. "
                    "Confidence only reflects sample size: a backtest on this synthetic data found "
                    "history predicts the cheapest supplier no better than chance.",
        }
        out["recommendationConfidence"] = {"score": conf, "label": confidence_label(conf),
                                           "searchesObserved": n}

    if "SUPPLIER_D_NOT_MAPPED" in out["reasonCodes"] or "SUPPLIER_D_NO_RATE" in out["reasonCodes"]:
        out["reasonCodes"].append("SUPPLIER_D_MISSING_RECOMMENDATION_EXCLUDES_D")
    return out
