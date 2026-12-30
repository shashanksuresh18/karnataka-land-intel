"""Open the project database with the current schema and views applied."""
from pathlib import Path

import duckdb
import pyarrow as pa

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "land_intel.duckdb"

# An asking price is dated by its posting day, or by the day it was captured if that is unknown.
ASKING_DATE = "COALESCE(listing_date, captured_date)"
STALE_DAYS = 180  # an older asking price is STALE

# Tables rebuilt by the Milestone 2 migration, children before their parent.
M2_TABLES = (
    "guidance_values",
    "registered_transactions",
    "asking_prices",
    "ground_truth_notes",
    "locations_crosswalk",
)


def _migrate_m2(con: duckdb.DuckDBPyConnection) -> None:
    """Rebuild the Milestone 1 land tables once, only while they are all empty.

    DuckDB cannot alter a CHECK constraint, and Milestone 2 widens two of them.
    rera_projects is never touched.
    """
    columns = {
        c for (c,) in con.execute(
            "SELECT column_name FROM duckdb_columns() WHERE table_name = 'guidance_values'"
        ).fetchall()
    }
    if not columns or "raw_serial_no" in columns:
        return
    for table in M2_TABLES:
        if con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0]:
            raise SystemExit(f"Migration stopped: {table} has rows. Nothing was changed.")
    for (view,) in con.execute(
        "SELECT view_name FROM duckdb_views() WHERE NOT internal AND schema_name = 'main'"
    ).fetchall():
        con.execute(f"DROP VIEW {view}")
    for table in M2_TABLES:
        con.execute(f"DROP TABLE {table}")
    print("Migrated empty Milestone 1 land tables to the Milestone 2 schema")


def _migrate_m7a(con: duckdb.DuckDBPyConnection) -> None:
    """Rebuild infra_catalysts once, keeping its rows, so that its CHECK accepts STALLED."""
    found = con.execute("SELECT sql FROM duckdb_tables() WHERE table_name = 'infra_catalysts'").fetchall()
    if not found or "'STALLED'" in found[0][0]:
        return
    ddl = found[0][0].replace("'COMPLETED'", "'COMPLETED', 'STALLED'")
    if ddl == found[0][0]:
        raise SystemExit("Migration stopped: infra_catalysts has an unexpected status CHECK. Nothing was changed.")
    con.execute("BEGIN")
    con.execute("CREATE TEMP TABLE catalysts_backup AS SELECT * FROM infra_catalysts")
    con.execute("DROP TABLE infra_catalysts")
    con.execute(ddl)
    con.execute("INSERT INTO infra_catalysts BY NAME SELECT * FROM catalysts_backup")
    con.execute("DROP TABLE catalysts_backup")
    con.execute("COMMIT")
    print("Migrated infra_catalysts: status STALLED is now allowed")


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(str(DB))
    _migrate_m2(con)
    _migrate_m7a(con)
    for script in ("01_schema.sql", "02_views.sql", "03_analytics.sql", "04_historical_velocity.sql"):
        con.execute((ROOT / "sql" / script).read_text(encoding="utf-8"))
    return con


def load_guidance(sro_name: str, locations: list[dict], rows: list[dict]) -> None:
    """Replace one SRO's guidance rows for one financial year in a single transaction.

    Existing crosswalk rows are kept as they are, so manual additions survive a re-run.
    """
    (fiscal_year,) = {r["fiscal_year"] for r in rows}
    con = connect()
    con.execute("BEGIN")
    for table, records, verb, conflict in (
        ("locations_crosswalk", locations, "INSERT", "ON CONFLICT (location_id) DO NOTHING"),
        ("guidance_values", rows, "INSERT OR REPLACE", ""),
    ):
        if not records:
            continue
        con.register("incoming", pa.Table.from_pylist(records))
        con.execute(f"{verb} INTO {table} BY NAME SELECT * FROM incoming {conflict}")
        con.unregister("incoming")
    con.execute(
        "DELETE FROM guidance_values WHERE sro_name = ? AND fiscal_year = ? AND NOT list_contains(?, gv_id)",
        [sro_name, fiscal_year, [r["gv_id"] for r in rows]],
    )
    con.execute("COMMIT")
    n = con.execute(
        "SELECT count(*) FROM guidance_values WHERE sro_name = ? AND fiscal_year = ?", [sro_name, fiscal_year]
    ).fetchall()[0][0]
    if n != len(rows):
        raise SystemExit(f"Row mismatch: parsed {len(rows)}, table {n}")
    print(f"Loaded {n} guidance rows and {len(locations)} locations for {sro_name} {fiscal_year}")
    con.close()
