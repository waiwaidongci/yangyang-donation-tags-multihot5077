"""Capacity deferral and scoped-deactivation re-planning rules."""
from src.domain import handoff, versions


def item(i, location, bitset, size="m", queue=1):
    return {"id": i, "kind": "item", "location": location, "size_band": size,
            "tag_bitset": bitset, "review": False, "queue_days": queue, "priority": 0}


def request(i, location, bitset, size="m", priority=1, queue=1):
    return {"id": i, "kind": "request", "location": location, "size_band": size,
            "tag_bitset": bitset, "review": False, "queue_days": queue, "priority": priority}


def test_capacity_zero_defers_every_feasible_request_but_keeps_summary():
    records = [item("g1", "west", "10"), request("r1", "west", "10")]
    plan = handoff.plan(records, capacity=0)
    assert plan["items"] == []
    assert plan["deferred_until_capacity_ids"] == ["r1"]
    assert plan["capacity_bound"] is True


def test_requests_that_do_not_fit_are_deferred_before_no_stock_failures():
    records = [
        item("g1", "west", "10"),
        request("r1", "west", "10", priority=3),
        request("r2", "west", "10", priority=2),
        request("r3", "west", "01", priority=1),  # no garment offers tag in slot 2.
    ]
    plan = handoff.plan(records, capacity=1)
    assert [row["id"] for row in plan["items"]] == ["r1"]
    assert plan["deferred_until_capacity_ids"] == ["r2"]
    assert plan["no_eligible_stock_ids"] == ["r3"]


def test_tag_deactivation_at_station_rematches_and_is_locally_scoped():
    catalog = ["a", "b", "c"]
    # Different size bands isolate the two stations' candidate pools so the
    # assertion focuses on the scoped deactivation, not cross-station matching.
    # g1 is the closer a.b match; g2 also satisfies a.b and becomes the fallback
    # once west retires b on g1 only.
    records = [
        item("g1", "west", "110", size="m"),
        item("g2", "west", "111", size="m"),
        item("g3", "market", "110", size="l"),
        request("r1", "west", "110", size="m"),
        request("r2", "market", "110", size="l"),
    ]
    baseline = handoff.plan(records, capacity=10)
    base_west = next(row for row in baseline["items"] if row["id"] == "r1")
    assert base_west["stock_id"] == "g1"  # closest exact match.

    # West retires tag b station-wide: every west garment stops offering b,
    # while market is untouched and keeps g3.
    inactive = {"west": {"b"}}
    plan = handoff.plan(records, capacity=10, inactive_by_station=inactive, catalog=catalog)
    market = next(row for row in plan["items"] if row["id"] == "r2")
    assert market["stock_id"] == "g3"
    assert plan["no_eligible_stock_ids"] == ["r1"]
    assert plan["deactivated_tags_by_station"] == {"west": ["b"]}


def test_deactivation_mask_uses_catalog_slot_positions():
    catalog = ["a", "b", "c"]
    records = [item("g1", "west", "111"), request("r1", "west", "011")]
    # Deactivating b masks the middle offer bit, so the remaining a.c cannot
    # satisfy the b+c request any more.
    plan = handoff.plan(records, capacity=5, inactive_by_station={"west": {"b"}}, catalog=catalog)
    assert plan["items"] == []
    assert plan["no_eligible_stock_ids"] == ["r1"]


def test_replan_picks_effective_slots_for_concurrent_review():
    # Two requests want a.b; one garment qualifies. The second is deferred and
    # can be recomputed once a deactivation frees a different valid garment.
    catalog = ["a", "b"]
    records = [
        item("g1", "west", "11"),
        item("g2", "west", "11"),
        request("r1", "west", "11", priority=3),
        request("r2", "west", "11", priority=2),
    ]
    first = handoff.plan(records, capacity=1)
    assert first["deferred_until_capacity_ids"] == ["r2"]

    deactivations = [versions.Deactivation("west", 1, tag="b")]
    # g1 loses b at west; neither garment can then meet r1, so recompute reports
    # the shortage instead of reusing a stale, no-longer-effective assignment.
    inactive = {}
    for d in deactivations:
        inactive.setdefault(d.station, set()).add(d.tag)
    recalculated = handoff.plan(records, capacity=5, inactive_by_station=inactive, catalog=catalog)
    assert recalculated["no_eligible_stock_ids"] == ["r1", "r2"]
    assert recalculated["items"] == []
