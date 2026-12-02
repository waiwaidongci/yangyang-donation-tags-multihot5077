from psycopg.types.json import Jsonb


def latest_version(conn):
    return conn.execute("SELECT max(version) AS version FROM catalog_versions").fetchone()["version"]


def insert_version(conn, version, slots, frozen_slots, support, actor_id):
    conn.execute(
        """INSERT INTO catalog_versions(version, slots, slot_count, frozen_slots, support, created_by)
        VALUES (%s,%s,%s,%s,%s,%s)""",
        (version, Jsonb(list(slots)), len(slots), Jsonb(sorted(frozen_slots)), support, actor_id),
    )
    return get_version(conn, version)


def get_version(conn, version):
    return conn.execute("SELECT * FROM catalog_versions WHERE version=%s", (version,)).fetchone()


def all_versions(conn):
    return conn.execute("SELECT * FROM catalog_versions ORDER BY version").fetchall()


def replace_holds(conn, version, stations, actor_id):
    conn.execute(
        """INSERT INTO station_holds(station, version, updated_at)
        SELECT s, %s, now() FROM unnest(%s::text[]) AS s
        ON CONFLICT (station, version) DO UPDATE SET updated_at=now()""",
        (version, stations),
    )


def holds(conn):
    return conn.execute(
        "SELECT station, version FROM station_holds ORDER BY station, version"
    ).fetchall()


def add_deactivation(conn, station, version, tag, actor_id):
    existing = conn.execute(
        "SELECT 1 FROM deactivations WHERE station=%s AND version=%s AND tag IS NOT DISTINCT FROM %s",
        (station, version, tag),
    ).fetchone()
    if existing is not None:
        return False
    conn.execute(
        "INSERT INTO deactivations(station, version, tag, recorded_by) VALUES (%s,%s,%s,%s)",
        (station, version, tag, actor_id),
    )
    return True


def deactivations(conn, station=None, version=None):
    clauses, args = [], []
    if station is not None:
        clauses.append("station=%s")
        args.append(station)
    if version is not None:
        clauses.append("version=%s")
        args.append(version)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    return conn.execute(
        f"SELECT id, station, version, tag, created_at FROM deactivations{where} ORDER BY id", args
    ).fetchall()
