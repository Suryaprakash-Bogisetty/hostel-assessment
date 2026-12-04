"""Is there anything in the history for a model to learn? Run: python3 ml/signal_check.py"""
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from app.engine import Store, load_csv

store = Store(load_csv(root / "dubai_training.csv"))
past, now = [], []
by_supplier = defaultdict(list)

for (sid, hid, meal, pol), offers in store.groups.items():
    eligible = [o for o in offers if o.eligible]
    if len(eligible) < 2:
        continue
    lowest = min(o.rate for o in eligible)
    hist = {r["supplier"]: r for r in store.history(hid, meal, pol, sid)}
    for o in eligible:
        gap = float((o.rate - lowest) / lowest * 100)
        by_supplier[o.supplier].append(gap)
        if hist[o.supplier]["avgPriceGapPct"] is not None:
            past.append(hist[o.supplier]["avgPriceGapPct"])
            now.append(gap)

print("correlation between a supplier's gap in other searches and its gap now: %.3f" % np.corrcoef(past, now)[0, 1])
print("(near 0 means history says nothing about the next search)\n")
for sup in sorted(by_supplier):
    g = np.array(by_supplier[sup])
    print(f"{sup}: mean gap {g.mean():.1f}%, cheapest in {np.mean(g == 0):.1%} of groups")
