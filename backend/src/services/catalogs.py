"""Catalog-version issuance, scoped deactivation and re-planning."""
from src.database import pool
from src.domain import algorithm, handoff, versions
from src.domain.contract import Parameters
from src.errors import Problem
from src.models import audit, catalogs, datasets
from src.services import exports


def _catalogs_map(conn):
    return {row["version"]: tuple(row["slots"]) for row in catalogs.all_versions(conn)}


def _holds(conn):
    return [versions.StationHold(row["station"], row["version"]) for row in catalogs.holds(conn)]


def _deactivation_objects(conn):
    return [versions.Deactivation(row["station"], row["version"], row["tag"])
            for row in catalogs.deactivations(conn)]


def _previous_catalog(catalogs_map):
    latest = max(catalogs_map) if catalogs_map else None
    return catalogs_map[latest] if latest is not None else (), latest


def _prospective_holds(holds, stations, next_version):
    """Stations receiving the new version hold it; the rest keep their current one."""
    updated = set(stations)
    kept = [hold for hold in holds if hold.station not in updated]
    kept.extend(versions.StationHold(station, next_version) for station in updated)
    return kept


def propose(data, actor_id):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, data.dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        rows = dataset["rows"]
        catalogs_map = _catalogs_map(conn)
        holds = _holds(conn)
        deactivations = _deactivation_objects(conn)
        previous, _ = _previous_catalog(catalogs_map)
        next_version = (max(catalogs_map) if catalogs_map else 0) + 1

        params = Parameters(min_stock_support=data.min_stock_support)
        support = algorithm.evaluate(
            rows, params, catalog=list(previous) if previous else None,
        )["diagnostics"]["item_support"]
        supported = sorted(tag for tag, count in support.items() if count >= data.min_stock_support)
        try:
            catalog, frozen = versions.select_catalog(
                supported, previous, holds, catalogs_map, deactivations,
            )
        except versions.CatalogCapacityError as error:
            raise Problem(409, "catalog_over_capacity", str(error)) from None

        stations = sorted({row["location"] for row in rows})
        prospective = _prospective_holds(holds, stations, next_version)
        coverage = versions.station_coverage(
            rows, prospective, {**catalogs_map, next_version: catalog},
        )
        if not coverage["eligible"]:
            audit.record(conn, actor_id, "catalog.proposal_blocked", data.dataset_id,
                         {"coverage": coverage["coverage_by_station"]})
        proposal = {
            "next_version": next_version,
            "catalog": list(catalog), "slot_count": len(catalog),
            "frozen_slots": sorted(frozen), "supported_tags": supported,
            "min_stock_support": data.min_stock_support,
            "station_coverage": coverage, "eligible": coverage["eligible"],
        }
        audit.record(conn, actor_id, "catalog.proposed", data.dataset_id,
                     {"next_version": next_version})
        return proposal


def issue(data, actor_id):
    with pool.connection() as conn:
        dataset = datasets.retrieve(conn, data.dataset_id)
        if dataset is None:
            raise Problem(404, "dataset_missing", "Observation batch was not found.")
        current = catalogs.latest_version(conn)
        next_version = (current or 0) + 1
        if catalogs.get_version(conn, next_version) is not None:
            raise Problem(409, "catalog_version_conflict", "That catalog version already exists.")
        catalogs_map = _catalogs_map(conn)
        holds = _holds(conn)
        deactivations = _deactivation_objects(conn)
        previous, _ = _previous_catalog(catalogs_map)

        dataset_stations = {row["location"] for row in dataset["rows"]}
        missing = sorted(dataset_stations - set(data.stations))
        if missing:
            raise Problem(422, "stations_not_covered",
                          f"The issue must cover every dataset station; missing: {missing}.")

        params = Parameters(min_stock_support=data.min_stock_support)
        support = algorithm.evaluate(
            dataset["rows"], params, catalog=list(previous) if previous else None,
        )["diagnostics"]["item_support"]
        supported = sorted(tag for tag, count in support.items() if count >= data.min_stock_support)
        try:
            catalog, frozen = versions.select_catalog(
                supported, previous, holds, catalogs_map, deactivations,
            )
        except versions.CatalogCapacityError as error:
            raise Problem(409, "catalog_over_capacity", str(error)) from None

        prospective = _prospective_holds(holds, data.stations, next_version)
        coverage = versions.station_coverage(
            dataset["rows"], prospective, {**catalogs_map, next_version: catalog},
        )
        if not coverage["eligible"]:
            raise Problem(409, "station_coverage_gate",
                          "At least one station stays below the 95% tag-coverage gate.")
        record = catalogs.insert_version(
            conn, next_version, catalog, frozen, data.min_stock_support, actor_id,
        )
        catalogs.replace_holds(conn, next_version, sorted(set(data.stations)), actor_id)
        audit.record(conn, actor_id, "catalog.issued", next_version,
                     {"slot_count": len(catalog), "stations": data.stations})
        return {
            "version": record["version"], "slots": record["slots"],
            "slot_count": record["slot_count"], "frozen_slots": record["frozen_slots"],
            "station_coverage": coverage,
        }


def deactivate(data, actor_id):
    with pool.connection() as conn:
        if catalogs.get_version(conn, data.version) is None:
            raise Problem(404, "catalog_version_missing", "The noted catalog version was not found.")
        if data.tag is not None and data.tag not in catalogs.get_version(conn, data.version)["slots"]:
            raise Problem(422, "unknown_slot_tag", "The deactivated tag is not part of that catalog.")
        created = catalogs.add_deactivation(conn, data.station, data.version, data.tag, actor_id)
        audit.record(conn, actor_id, "catalog.deactivated", f"{data.station}:v{data.version}",
                     {"tag": data.tag, "applied": created})
        return {
            "station": data.station, "version": data.version, "tag": data.tag,
            "scope": "whole_batch" if data.tag is None else "tag", "applied": created,
        }


def replan(run_id, capacity, actor_id):
    released = exports.publication(run_id)
    version = released.get("catalog_version")
    with pool.connection() as conn:
        catalogs_map = _catalogs_map(conn)
        scoped = catalogs.deactivations(conn, version=version) if version is not None else []
        inactive = {}
        for row in scoped:
            if row["tag"] is not None:
                inactive.setdefault(row["station"], set()).add(row["tag"])
        catalog = catalogs_map.get(version, ())
    plan = handoff.plan(
        released["artifact"]["records"], capacity,
        inactive_by_station=inactive, catalog=list(catalog),
    )
    with pool.connection() as conn:
        audit.record(conn, actor_id, "catalog.replanned", run_id,
                     {"capacity": capacity, "version": version})
    return {**plan, "capacity": capacity, "release_id": released["release_id"],
            "dataset_sha256": released["dataset_sha256"], "catalog_version": version}


def snapshot():
    with pool.connection() as conn:
        return {
            "versions": catalogs.all_versions(conn),
            "holds": catalogs.holds(conn),
            "deactivations": catalogs.deactivations(conn),
        }
