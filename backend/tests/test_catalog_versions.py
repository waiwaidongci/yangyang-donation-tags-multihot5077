"""Rule-level tests for the fixed-slot catalog lifecycle."""
import pytest

from src.domain import handoff, versions


def make_row(kind, row_id, bitset, location, size="m", review=False, queue=1, priority=0):
    return {"id": row_id, "kind": kind, "location": location, "size_band": size,
            "tag_bitset": bitset, "review": review, "queue_days": queue, "priority": priority}


# Rule 1: fixed slot positions, read by the held bitmap, at most 64 slots.
def test_encode_decode_uses_fixed_slots_and_caps_at_64():
    catalog = tuple(f"tag{i:02d}" for i in range(64))
    bits, unknown = versions.encode({"tag00", "tag63", "temp"}, catalog)
    assert bits[0] == "1" and bits[-1] == "1" and bits.count("1") == 2
    assert unknown == frozenset({"temp"})
    assert versions.decode(bits, catalog) == ("tag00", "tag63")
    with pytest.raises(versions.CatalogCapacityError):
        versions.encode(set(), tuple(f"x{i}" for i in range(65)))


# Rule 2 + 4: a new catalog draws from supported tags but cannot redefine a
# slot that any station still reads.
def test_new_catalog_keeps_frozen_slots_and_appends_supported_tags():
    catalogs = {1: ("a", "b", "c")}
    holds = [versions.StationHold("west", 1)]
    # b and c fall below support; d becomes a qualifying stock tag.
    supported = ["a", "d"]
    catalog, frozen = versions.select_catalog(supported, catalogs[1], holds, catalogs, [])
    assert frozen == frozenset({0, 1, 2})
    assert catalog == ("a", "b", "c", "d")


def test_frozen_slot_never_redefined_even_when_tag_unsupported():
    catalogs = {1: ("a", "b", "c")}
    holds = [versions.StationHold("west", 1)]
    catalog, _ = versions.select_catalog(["a", "d"], catalogs[1], holds, catalogs, [])
    assert catalog[2] == "c"  # slot 2 keeps its old meaning instead of becoming d.


# Rule 3: whole-batch deactivation from every holding station releases slots.
def test_whole_batch_deactivation_unfreezes_only_after_all_holders_confirm():
    catalogs = {1: ("a", "b", "c")}
    holds = [versions.StationHold("west", 1), versions.StationHold("market", 1)]
    partial = [versions.Deactivation("west", 1)]
    catalog, frozen = versions.select_catalog(["a", "d"], catalogs[1], holds, catalogs, partial)
    assert frozen == frozenset({0, 1, 2}) and catalog[2] == "c"

    confirmed = partial + [versions.Deactivation("market", 1)]
    catalog, frozen = versions.select_catalog(["a", "d"], catalogs[1], holds, catalogs, confirmed)
    assert frozen == frozenset()
    assert catalog == ("a", "d")  # unsupported b and c are now replaced.


# Rule 5: a tag-only deactivation never releases the slot or changes meaning.
def test_tag_scoped_deactivation_does_not_release_slot():
    catalogs = {1: ("a", "b", "c")}
    holds = [versions.StationHold("west", 1)]
    deactivations = [versions.Deactivation("west", 1, tag="b")]
    catalog, frozen = versions.select_catalog(["a", "d"], catalogs[1], holds, catalogs, deactivations)
    assert frozen == frozenset({0, 1, 2})
    assert catalog == ("a", "b", "c", "d")


def test_over_capacity_is_suspended_not_silently_dropped():
    catalogs = {1: ("a", "b", "c")}
    holds = [versions.StationHold("west", 1)]  # three slots frozen.
    supported = [f"t{i}" for i in range(63)]   # cannot fit next to the frozen slots.
    with pytest.raises(versions.CatalogCapacityError):
        versions.select_catalog(supported, catalogs[1], holds, catalogs, [], limit=64)


# Rule 6: coverage gate is evaluated per station against its held catalog.
def test_station_coverage_gate_uses_each_held_catalog():
    rows = [
        {"location": "west", "tags": "a.b"},
        {"location": "market", "tags": "a.b"},
    ]
    catalogs = {1: ("a", "b"), 2: ("a",)}
    holds = [versions.StationHold("west", 1), versions.StationHold("market", 2)]
    result = versions.station_coverage(rows, holds, catalogs)
    assert result["coverage_by_station"] == {"market": 0.5, "west": 1.0}
    assert result["eligible"] is False
    assert result["unmapped_by_station"] == {"market": {"b": 1}}


def test_station_coverage_passes_when_every_station_meets_gate():
    rows = [{"location": "west", "tags": "a.b"}] * 19 + [{"location": "west", "tags": "temp"}]
    holds = [versions.StationHold("west", 1)]
    result = versions.station_coverage(rows, holds, {1: ("a", "b")})
    assert result["coverage_by_station"]["west"] >= 0.95
    assert result["eligible"] is True


# Rule 7: late deactivation only applies to the noted station and batch.
def test_active_tags_are_scoped_to_station_and_version():
    deactivations = [versions.Deactivation("west", 1, tag="b")]
    tags = {"a", "b"}
    assert versions.active_tags(tags, "west", 1, deactivations) == frozenset({"a"})
    assert versions.active_tags(tags, "market", 1, deactivations) == frozenset({"a", "b"})
    assert versions.active_tags(tags, "west", 2, deactivations) == frozenset({"a", "b"})


# Rule 8: old batches read back with the catalog issued at that time.
def test_legacy_batch_reads_with_its_own_catalog():
    catalog_v1 = ("a", "b", "c")
    catalog_v2 = ("a", "x", "c")
    bits, _ = versions.encode({"b"}, catalog_v1)
    # The same bitmap means b under v1 even though slot 1 is x under v2.
    assert versions.decode(bits, catalog_v1) == ("b",)
    assert versions.decode(bits, catalog_v2) == ("x",)


# Retention: among feasible catalogs the one keeping the most prior assignments
# wins, and frozen prefix slots never move even when the tail is compacted.
def test_selection_keeps_most_prior_assignments_and_freezes_prefix():
    catalogs = {1: ("a", "b", "c")}
    holds = [versions.StationHold("west", 1)]
    # b stays supported and must keep slot 1; unsupported c is frozen anyway.
    catalog, frozen = versions.select_catalog(["a", "b", "d"], catalogs[1], holds, catalogs, [])
    assert frozen == frozenset({0, 1, 2})
    assert catalog[:3] == ("a", "b", "c")
    assert catalog[3] == "d"


def test_pinned_catalog_may_keep_tags_below_current_support():
    # A frozen legacy slot can remain in an issued catalog even though its
    # current stock support is zero; encoding still maps it by fixed position.
    catalog = ("a", "legacy_b")
    rows = [
        {"id": "i1", "kind": "item", "tags": "a", "location": "west", "size_band": "m",
         "queue_days": 1, "priority": 0},
        {"id": "r1", "kind": "request", "tags": "legacy_b", "location": "west",
         "size_band": "m", "queue_days": 1, "priority": 0},
    ]
    from src.domain import algorithm
    from src.domain.contract import Parameters
    result = algorithm.evaluate(rows, Parameters(min_stock_support=1), catalog=list(catalog))
    by_id = {row["id"]: row for row in result["records"]}
    assert by_id["r1"]["tag_bitset"] == "01"  # legacy_b still occupies its fixed slot.
