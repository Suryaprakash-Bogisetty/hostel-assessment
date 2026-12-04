import json
import os
import re
import urllib.request

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434")
MODEL = os.environ.get("OLLAMA_MODEL", "qwen2.5:1.5b")


def facts_from(result):
    """only these facts go to the model, it never sees raw data and never chooses anything"""
    h = result.get("historicalRecommendation")
    facts = {
        "meal_plan": result["mealPlan"], "cancellation_policy": result["cancellationPolicy"],
        "cheapest_supplier": result["cheapestSupplier"], "cheapest_rate_aed": result["cheapestRateAED"],
        "runner_up_supplier": result["runnerUpSupplier"], "runner_up_rate_aed": result["runnerUpRateAED"],
        "saving_aed": result["savingVsRunnerUpAED"], "saving_pct": result["savingVsRunnerUpPct"],
        "suppliers_without_rate": [f"{m['supplier']} ({m['status']})" for m in result["missingSuppliers"]],
    }
    if h:
        facts["historical_pick"] = h["supplier"]
        facts["history_searches"] = h["searchesObserved"]
        facts["confidence"] = result["recommendationConfidence"]["label"]
    return facts


def build_prompt(facts):
    return (
        "You write short notes for a hotel booking team. Use ONLY the facts below. "
        "Do not add any number, supplier name or claim that is not in the facts. "
        "Write 2 sentences. Mention that missing suppliers were left out, not treated as zero. "
        "If the historical pick differs from the cheapest supplier, say so.\n\nFacts:\n"
        + json.dumps(facts, indent=1)
    )


def _numbers(text):
    return set(re.findall(r"\d+(?:\.\d+)?", text))


def is_grounded(text, facts):
    """reject the answer if it mentions a number or supplier that is not in the facts"""
    allowed_numbers = _numbers(json.dumps(facts))
    for n in _numbers(text):
        if n in allowed_numbers or n.rstrip("0").rstrip(".") in allowed_numbers:
            continue
        # allow the number when it is the same value with different formatting, e.g. 560.1 / 560.10
        if any(abs(float(n) - float(a)) < 0.005 for a in allowed_numbers):
            continue
        return False
    allowed_suppliers = set(re.findall(r"Supplier [A-Z]", json.dumps(facts)))
    return set(re.findall(r"Supplier [A-Z]", text)) <= allowed_suppliers


def explain_with_llm(result, timeout=20):
    """returns the text, or None if the model is down, slow, or made things up"""
    facts = facts_from(result)
    body = json.dumps({"model": MODEL, "prompt": build_prompt(facts), "stream": False,
                       "options": {"temperature": 0.1, "num_predict": 120}}).encode()
    try:
        req = urllib.request.Request(OLLAMA_URL + "/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = json.load(resp)["response"].strip()
    except Exception:
        return None
    return text if text and is_grounded(text, facts) else None
