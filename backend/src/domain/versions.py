"""Catalog-version lifecycle for the fixed-slot multi-tag bitmap.

A catalog is an ordered tuple of at most 64 tag names.  Every station reads
its bitmap against the catalog version it holds (see ``station_holds``), so a
slot must keep its meaning while any station still reads an older batch.

Rules implemented here:

* bitmaps are read by fixed slot positions, at most 64 slots;
* a new catalog is chosen from stock tags that reach the support threshold;
* per-station tag coverage must stay at or above 95%;
* slots still held by a station are frozen and cannot be redefined until every
  station holding that batch confirms a whole-batch deactivation;
* deactivation records are scoped to the noted station and batch only;
* old batches are always decoded with the catalog issued at that time.
"""
from collections import Counter
from dataclasses import dataclass


MAX_SLOTS = 64
COVERAGE_GATE = 0.95


class CatalogCapacityError(ValueError):
    """Raised when the supported tags cannot fit inside the 64-slot catalog."""


@dataclass(frozen=True)
class StationHold:
    station: str
    version: int


@dataclass(frozen=True)
class Deactivation:
    station: str
    version: int
    # ``tag is None`` means the whole batch is retired at that station, which
    # releases its frozen slots.  A tag name only masks that one tag and never
    # releases the slot.
    tag: str | None = None


def _catalog_tuple(catalog):
    slots = tuple(catalog)
    if len(slots) > MAX_SLOTS:
        raise CatalogCapacityError("A catalog supports at most 64 tag slots.")
    if len(set(slots)) != len(slots):
        raise ValueError("Catalog slots must be unique.")
    return slots


def retired_holds(deactivations):
    """Whole-batch (station, version) pairs confirmed as stopped."""
    return {(d.station, d.version) for d in deactivations if d.tag is None}


def frozen_positions(holds, catalogs, deactivations):
    """Slot indices whose meaning no new batch may change.

    A slot is frozen while at least one station still holds a catalog long
    enough to contain it and has not retired that whole batch.
    """
    retired = retired_holds(deactivations)
    frozen = set()
    for hold in holds:
        if (hold.station, hold.version) in retired:
            continue
        held = catalogs.get(hold.version)
        if held is None:
            raise ValueError(f"Station {hold.station!r} holds unknown catalog version {hold.version}.")
        frozen.update(range(len(held)))
    return frozen


def select_catalog(supported, previous, holds, catalogs, deactivations, limit=MAX_SLOTS):
    """Build the next catalog while preserving every still-held slot.

    ``supported`` are the stock tags that reached the support threshold.
    ``previous`` is the catalog currently issued.  Among the catalogs that
    respect the frozen slots and the slot limit, the one keeping the most
    previous tag-to-slot assignments is returned; ties break lexicographically.
    """
    if limit > MAX_SLOTS:
        raise CatalogCapacityError("A catalog supports at most 64 tag slots.")
    supported = sorted(set(supported))
    previous = _catalog_tuple(previous)
    frozen = frozen_positions(holds, catalogs, deactivations)

    # Frozen slots stay at their exact index.  Every other slot is rebuilt from
    # the supported vocabulary, which compacts holes left by retired batches.
    result = [None] * len(previous)
    used = set()
    for index in frozen:
        tag = previous[index]
        result[index] = tag
        used.add(tag)

    # Keep still-supported, non-frozen assignments first to maximize retention.
    retained = [tag for tag in previous if tag in supported and tag not in used]
    remaining = [tag for tag in supported if tag not in used and tag not in retained]
    fillable = retained + remaining

    free_positions = [i for i, tag in enumerate(result) if tag is None]
    free_positions.extend(range(len(result), limit))
    if len(fillable) > len(free_positions):
        raise CatalogCapacityError(
            "Supported tags exceed the 64-slot catalog; reconcile paper labels before issuing."
        )
    for position, tag in zip(free_positions, fillable):
        if position < len(result):
            result[position] = tag
        else:
            result.append(tag)
    return tuple(tag for tag in result if tag is not None), frozenset(frozen)


def encode(tags, catalog):
    """Encode a tag collection into the fixed-order bitmap of ``catalog``."""
    catalog = _catalog_tuple(catalog)
    known = set(catalog)
    unknown = set(tags) - known
    bits = "".join("1" if slot in tags else "0" for slot in catalog)
    return bits, frozenset(unknown)


def decode(bitset, catalog):
    """Read a bitmap back using exactly the catalog issued for that batch."""
    catalog = _catalog_tuple(catalog)
    if len(bitset) != len(catalog) or any(bit not in "01" for bit in bitset):
        raise ValueError("The bitmap does not match the catalog slot count.")
    return tuple(tag for bit, tag in zip(bitset, catalog) if bit == "1")


def _tags_of(row):
    raw = row["tags"]
    if raw == "none":
        return frozenset()
    return frozenset(part for part in raw.split(".") if part)


def station_coverage(rows, holds, catalogs):
    """Coverage of every station against the catalog version it still holds.

    Coverage is encoded tag assignments divided by all tag assignments on that
    station's cards.  Unmapped tags are listed for manual reconciliation.
    """
    held = {hold.station: hold.version for hold in holds}
    locations = {row["location"] for row in rows}
    missing_stations = locations - set(held)
    if missing_stations:
        raise ValueError(f"No catalog hold registered for stations: {sorted(missing_stations)}.")

    totals = Counter()
    mapped = Counter()
    unknown = {}
    for row in rows:
        version = held[row["location"]]
        catalog = catalogs.get(version)
        if catalog is None:
            raise ValueError(f"Unknown catalog version {version} held by {row['location']!r}.")
        tags = _tags_of(row)
        totals[row["location"]] += len(tags)
        known = set(catalog)
        mapped[row["location"]] += len(tags & known)
        for tag in tags - known:
            unknown.setdefault(row["location"], Counter())[tag] += 1

    coverage = {}
    for station in sorted(locations):
        total = totals[station]
        coverage[station] = round(mapped[station] / total, 8) if total else 1.0
    unmapped = {station: dict(counter) for station, counter in sorted(unknown.items())}
    eligible = all(value >= COVERAGE_GATE for value in coverage.values())
    return {"coverage_by_station": coverage, "unmapped_by_station": unmapped,
            "gate": COVERAGE_GATE, "eligible": eligible}


def active_tags(tags, station, version, deactivations):
    """Remove tags deactivated for this exact station and batch only."""
    masked = {d.tag for d in deactivations
              if d.station == station and d.version == version and d.tag is not None}
    return frozenset(set(tags) - masked)
