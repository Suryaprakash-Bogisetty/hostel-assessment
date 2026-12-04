"""
Can a model pick the cheapest supplier better than my rule score?

Target: for a search, which supplier ends up cheapest. Features come only from the
hotel's OTHER searches (same leave-one-out as the rule score) and from which suppliers
have a rate right now. I don't use the current prices, because then the answer is
just "lowest price" and there is nothing to learn.

Useful case: deciding which suppliers to call first when quotes are slow or costly.

Run: .venv/bin/python ml/train.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import lightgbm as lgb
from sklearn.model_selection import GroupKFold

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from app.engine import SUPPLIERS, Store, load_csv

FEATURES = ["supplier", "meal", "policy", "n_hist", "wins", "win_rate", "avg_gap", "coverage",
            "global_win", "n_eligible_now", "hist_best_gap"]


def build_dataset(store):
    rows, labels, groups, keys = [], [], [], []
    for key, offers in store.groups.items():
        sid, hid, meal, pol = key
        eligible = [o for o in offers if o.eligible]
        if len(eligible) < 2:          # nothing to rank
            continue
        lowest = min(o.rate for o in eligible)
        hist = {r["supplier"]: r for r in store.history(hid, meal, pol, sid)}
        for o in eligible:
            h = hist[o.supplier]
            gaps = [r["avgPriceGapPct"] for r in hist.values() if r["avgPriceGapPct"] is not None]
            rows.append([
                SUPPLIERS.index(o.supplier), 0 if meal == "RO" else 1, 0 if pol == "Refundable" else 1,
                h["searchesObserved"], h["wins"], h["shrunkWinRate"],
                h["avgPriceGapPct"] if h["avgPriceGapPct"] is not None else np.nan,
                h["coverage"], store.global_win.get((meal, pol, o.supplier), 0.0),
                len(eligible), min(gaps) if gaps else np.nan,
            ])
            labels.append(int(o.rate == lowest))
            groups.append(hid)
            keys.append(key)
    return np.array(rows, dtype=float), np.array(labels), np.array(groups), keys


def top1_accuracy(scores, labels, keys):
    """share of groups where the highest-scored supplier is a cheapest one"""
    best = {}
    for s, y, k in zip(scores, labels, keys):
        if k not in best or s > best[k][0]:
            best[k] = (s, y)
    return float(np.mean([v[1] for v in best.values()]))


def run():
    store = Store(load_csv(root / "dubai_training.csv"))
    X, y, hotels, keys = build_dataset(store)
    keys_arr = np.empty(len(keys), dtype=object)
    keys_arr[:] = keys
    print(f"{len(set(keys))} groups, {len(y)} supplier rows, {y.mean():.1%} are winners")

    # a "search group" = consecutive rows with the same key; LightGBM wants group sizes in order
    def group_sizes(idx):
        sizes, last = [], None
        for i in idx:
            if keys[i] == last:
                sizes[-1] += 1
            else:
                sizes.append(1)
                last = keys[i]
        return sizes

    rule_col = FEATURES.index("win_rate")
    results = {"model": [], "rule_score": [], "most_wins": [], "random": []}
    importances = np.zeros(len(FEATURES))

    # split by hotel so a hotel is never in both train and test
    for fold, (tr, te) in enumerate(GroupKFold(n_splits=5).split(X, y, hotels)):
        model = lgb.LGBMRanker(n_estimators=150, learning_rate=0.05, num_leaves=15,
                               min_child_samples=40, subsample=0.8, colsample_bytree=0.8,
                               objective="lambdarank", verbose=-1, random_state=fold)
        model.fit(X[tr], y[tr], group=group_sizes(tr))
        importances += model.booster_.feature_importance("gain")
        te_keys = [keys[i] for i in te]
        results["model"].append(top1_accuracy(model.predict(X[te]), y[te], te_keys))

        # baselines on the same test rows
        rule = [store_rule_score(store, keys[i], X[i], FEATURES) for i in te]
        results["rule_score"].append(top1_accuracy(rule, y[te], te_keys))
        results["most_wins"].append(top1_accuracy(X[te][:, FEATURES.index("wins")], y[te], te_keys))
        # random pick: expected accuracy = mean of 1/n_eligible weighted by winners per group
        rng = np.random.default_rng(fold)
        results["random"].append(top1_accuracy(rng.random(len(te)), y[te], te_keys))

    print("\ntop-1 accuracy (is the picked supplier a cheapest one?), 5-fold by hotel")
    for name, v in results.items():
        print(f"  {name:11s} {np.mean(v):.3f}  (+/- {np.std(v):.3f})")

    imp = importances / importances.sum()
    print("\nfeature importance (gain share)")
    for f, v in sorted(zip(FEATURES, imp), key=lambda t: -t[1]):
        print(f"  {f:15s} {v:.3f}")

    out = {k: round(float(np.mean(v)), 4) for k, v in results.items()}
    out["std_model"] = round(float(np.std(results["model"])), 4)
    out["groups"] = len(set(keys))
    (root / "ml" / "results.json").write_text(json.dumps(out, indent=2))


def store_rule_score(store, key, row, features):
    """the score from the rules (same formula as engine.history), rebuilt from the features"""
    f = dict(zip(features, row))
    avg_gap = f["avg_gap"]
    price_adv = 1 - min((avg_gap if not np.isnan(avg_gap) else 25.0) / 25.0, 1)
    return 0.5 * f["win_rate"] + 0.3 * price_adv + 0.2 * f["coverage"]


if __name__ == "__main__":
    run()
