"""Encode clothing tags with a stable stock-derived vocabulary."""
from collections import Counter
import re

from sklearn.preprocessing import MultiLabelBinarizer


def _tags(raw):
    parts = raw.split(".")
    if raw == "none":
        return frozenset()
    if "none" in parts or any(not re.fullmatch("[a-z][a-z0-9_]*", part) for part in parts):
        raise ValueError("Use dot-delimited tag names or the single value 'none'.")
    return frozenset(parts)


def evaluate(rows, params, catalog=None):
    if {row["kind"] for row in rows} != {"item", "request"}:
        raise ValueError("Include at least one inventory item and one request card.")
    labels = [_tags(row["tags"]) for row in rows]
    offer_counts = Counter(tag for row, tags in zip(rows, labels) if row["kind"] == "item" for tag in tags)
    if catalog is None:
        catalog = sorted(tag for tag, count in offer_counts.items() if count >= params.min_stock_support)
    else:
        catalog = list(catalog)
    if not catalog:
        raise ValueError("No stock tags meet the required inventory support.")
    if len(catalog) > 64:
        raise ValueError("A pack-list catalog supports up to 64 stock tags; reconcile the stock labels.")
    if len(set(catalog)) != len(catalog):
        raise ValueError("The label catalog must contain unique tag slots.")
    known = set(catalog)
    encoder = MultiLabelBinarizer(classes=catalog)
    vectors = encoder.fit_transform([tags & known for tags in labels])
    decoded = encoder.inverse_transform(vectors)
    if any(set(tags) != original & known for tags, original in zip(decoded, labels)):
        raise ValueError("The label catalog could not exactly encode the known tags.")
    missing = Counter()
    out = []
    for row, labels_in_row, vector in zip(rows, labels, vectors):
        unknown = labels_in_row - known
        missing.update(unknown)
        out.append({
            "id": row["id"], "kind": row["kind"], "location": row["location"], "size_band": row["size_band"],
            "queue_days": row["queue_days"], "priority": row["priority"], "unknown_tags": ".".join(sorted(unknown)),
            "tag_bitset": "".join(str(value) for value in vector), "review": bool(unknown),
        })
    tag_count = sum(map(len, labels))
    return {
        "metrics": {"catalog_tag_coverage": round(1 - missing.total() / tag_count, 8),
                    "catalog_tags": len(catalog), "unmapped_tag_assignments": missing.total()},
        "diagnostics": {"bit_order_left_to_right": catalog, "minimum_item_support": params.min_stock_support,
                        "item_support": dict(sorted(offer_counts.items())), "unmapped_tags": dict(sorted(missing.items()))},
        "records": out,
    }
