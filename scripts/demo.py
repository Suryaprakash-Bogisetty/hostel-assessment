import json
import sys
from pathlib import Path

root = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(root))
from app.engine import Store, load_csv, recommend

store = Store(load_csv(root / "dubai_training.csv"))

cases = {
    "normal + supplier E missing": ("SRCH0000001", "DXB00001", "RO", "Non-Refundable"),
    "price tie": ("SRCH0000048", "DXB00010", "RO", "Refundable"),
    "no rate at all": ("SRCH0000859", "DXB00172", "BB", "Refundable"),
}
for title, key in cases.items():
    r = recommend(store, *key)
    print(f"\n--- {title}")
    print(r["explanation"])
    print("reasons:", r["reasonCodes"])
    print("confidence:", r["recommendationConfidence"])

print("\n--- full json for the first case")
print(json.dumps(recommend(store, *cases["normal + supplier E missing"]), indent=2))
