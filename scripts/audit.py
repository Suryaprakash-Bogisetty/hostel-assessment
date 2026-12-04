import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.engine import Store, load_csv

path = sys.argv[1] if len(sys.argv) > 1 else "dubai_training.csv"
offers = load_csv(path)
store = Store(offers)

checks = {
    "100,000 rows": len(offers) == 100000,
    "100 rows per hotel": set(Counter(o.hotel_id for o in offers).values()) == {100},
    "5 supplier slots per group": all(len(g) == 5 for g in store.groups.values()),
    "no duplicate keys": len({(o.search_id, o.hotel_id, o.meal_plan, o.policy, o.supplier) for o in offers}) == len(offers),
    "rate present only when AVAILABLE": all((o.status == "AVAILABLE") == (o.rate is not None) for o in offers),
    "only RO / BB": {o.meal_plan for o in offers} == {"RO", "BB"},
}
for name, ok in checks.items():
    print("PASS" if ok else "FAIL", name)

print("status counts:", dict(Counter(o.status for o in offers)))
print("missing by supplier:", dict(sorted(Counter(o.supplier for o in offers if not o.eligible).items())))
print("groups with no rate at all:", sum(1 for g in store.groups.values() if not any(o.eligible for o in g)))
sys.exit(0 if all(checks.values()) else 1)
