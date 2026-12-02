"""Service orchestration over an in-memory store (no PostgreSQL/Redis needed)."""
import sys
import types
from contextlib import contextmanager

# psycopg_pool ships inside the container but is absent on the host test runner.
if "psycopg_pool" not in sys.modules:
    stub = types.ModuleType("psycopg_pool")

    class PoolTimeout(Exception):
        pass

    class ConnectionPool:  # pragma: no cover - replaced per test
        def __init__(self, *args, **kwargs):
            pass

    stub.ConnectionPool = ConnectionPool
    stub.PoolTimeout = PoolTimeout
    sys.modules["psycopg_pool"] = stub

from src.domain.fixture import sample_rows  # noqa: E402
from src.domain import algorithm  # noqa: E402
from src.domain.contract import Parameters  # noqa: E402
from src.models import audit, catalogs as catalog_model, datasets  # noqa: E402
from src.services import catalogs as service, exports  # noqa: E402


class FakePool:
    @contextmanager
    def connection(self):
        yield object()


class Input:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


def build_state():
    rows = sample_rows()
    baseline = algorithm.evaluate(rows, Parameters(min_stock_support=3))
    return {
        "rows": rows,
        "versions": {},
        "holds": [],
        "deactivations": [],
        "next_deact_id": 1,
        "catalog_v1": tuple(baseline["diagnostics"]["bit_order_left_to_right"]),
    }


def install_fakes(monkeypatch, state):
    monkeypatch.setattr(service, "pool", FakePool())
    monkeypatch.setattr(exports, "pool", FakePool())
    monkeypatch.setattr(audit, "record", lambda *a, **k: None)
    monkeypatch.setattr(datasets, "retrieve", lambda conn, dataset_id: {
        "id": dataset_id, "rows": state["rows"], "checksum": "sha256", "row_count": len(state["rows"])})

    monkeypatch.setattr(catalog_model, "all_versions",
                        lambda conn: [state["versions"][v] for v in sorted(state["versions"])])
    monkeypatch.setattr(catalog_model, "latest_version",
                        lambda conn: max(state["versions"], default=None))
    monkeypatch.setattr(catalog_model, "get_version",
                        lambda conn, version: state["versions"].get(version))

    def insert_version(conn, version, slots, frozen_slots, support, actor_id):
        row = {"version": version, "slots": list(slots), "slot_count": len(slots),
               "frozen_slots": list(frozen_slots), "support": support}
        state["versions"][version] = row
        return row

    monkeypatch.setattr(catalog_model, "insert_version", insert_version)
    monkeypatch.setattr(catalog_model, "replace_holds",
                        lambda conn, version, stations, actor: state["holds"].extend(
                            {"station": s, "version": version} for s in stations))
    monkeypatch.setattr(catalog_model, "holds",
                        lambda conn: [dict(item) for item in state["holds"]])

    def add_deactivation(conn, station, version, tag, actor_id):
        if any(d["station"] == station and d["version"] == version and d["tag"] == tag
               for d in state["deactivations"]):
            return False
        state["deactivations"].append(
            {"id": state["next_deact_id"], "station": station, "version": version, "tag": tag})
        state["next_deact_id"] += 1
        return True

    monkeypatch.setattr(catalog_model, "add_deactivation", add_deactivation)

    def deactivations(conn, station=None, version=None):
        result = state["deactivations"]
        if station is not None:
            result = [d for d in result if d["station"] == station]
        if version is not None:
            result = [d for d in result if d["version"] == version]
        return [dict(d) for d in result]

    monkeypatch.setattr(catalog_model, "deactivations", deactivations)


STATIONS = ["hall_desk", "market_sort", "meal_desk", "west_sort"]


def test_propose_then_issue_freezes_slots_and_passes_gate(monkeypatch):
    state = build_state()
    install_fakes(monkeypatch, state)

    proposal = service.propose(Input(dataset_id="ds", min_stock_support=3), actor_id="analyst")
    assert proposal["eligible"] is True
    assert proposal["catalog"] == list(state["catalog_v1"])
    assert proposal["frozen_slots"] == []  # nothing held before the first issue.

    issued = service.issue(
        Input(dataset_id="ds", min_stock_support=3, stations=STATIONS), actor_id="reviewer")
    assert issued["version"] == 1 and issued["slot_count"] == len(state["catalog_v1"])
    assert {item["station"] for item in state["holds"]} == set(STATIONS)

    # A second proposal now sees every v1 slot as still held and therefore frozen.
    second = service.propose(Input(dataset_id="ds", min_stock_support=3), actor_id="analyst")
    assert set(second["frozen_slots"]) == set(range(len(state["catalog_v1"])))


def test_issue_rejects_when_stations_are_missing(monkeypatch):
    state = build_state()
    install_fakes(monkeypatch, state)
    from src.errors import Problem
    try:
        service.issue(Input(dataset_id="ds", min_stock_support=3,
                            stations=["west_sort"]), actor_id="reviewer")
    except Problem as problem:
        assert problem.code == "stations_not_covered"
    else:  # pragma: no cover
        raise AssertionError("issue must require coverage of every dataset station")


def test_whole_batch_confirmations_release_slots_for_next_version(monkeypatch):
    state = build_state()
    install_fakes(monkeypatch, state)
    service.issue(Input(dataset_id="ds", min_stock_support=3, stations=STATIONS), "reviewer")

    # Only some stations confirm: slots must stay frozen.
    for station in STATIONS[:2]:
        service.deactivate(Input(station=station, version=1, tag=None), "reviewer")
    partial = service.propose(Input(dataset_id="ds", min_stock_support=3), "analyst")
    assert set(partial["frozen_slots"]) == set(range(len(state["catalog_v1"])))

    # All holders confirm the whole batch: the next catalog is no longer frozen.
    for station in STATIONS[2:]:
        service.deactivate(Input(station=station, version=1, tag=None), "reviewer")
    released = service.propose(Input(dataset_id="ds", min_stock_support=3), "analyst")
    assert released["frozen_slots"] == []


def test_replan_applies_only_scoped_tag_deactivation(monkeypatch):
    state = build_state()
    install_fakes(monkeypatch, state)
    service.issue(Input(dataset_id="ds", min_stock_support=3, stations=STATIONS), "reviewer")
    result = algorithm.evaluate(state["rows"], Parameters(min_stock_support=3),
                                catalog=list(state["catalog_v1"]))

    monkeypatch.setattr(exports, "publication", lambda run_id: {
        "release_id": run_id, "dataset_sha256": "sha256", "catalog_version": 1,
        "artifact": {"columns": list(result["records"][0]), "records": result["records"]},
        "handoff": {"action": "release_multitag_pick_list"},
    })

    baseline = service.replan("run-1", capacity=5, actor_id="reviewer")
    assert baseline["deactivated_tags_by_station"] == {}

    service.deactivate(Input(station="west_sort", version=1, tag="warm"), "reviewer")
    recalculated = service.replan("run-1", capacity=5, actor_id="reviewer")
    assert recalculated["deactivated_tags_by_station"] == {"west_sort": ["warm"]}
    # Other stations never receive the late, station-scoped mask.
    assert all("warm" not in tags for station, tags in
               recalculated["deactivated_tags_by_station"].items() if station != "west_sort")
