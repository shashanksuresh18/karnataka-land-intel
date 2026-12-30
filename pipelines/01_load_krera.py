"""Download the K-RERA Parquet snapshot, inspect it, and load it into rera_projects.

Idempotent: each run upserts by rera_id and removes rows absent from the snapshot.
"""
import sys
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download

from landdb import ROOT, connect

sys.stdout.reconfigure(encoding="utf-8")

RAW = ROOT / "data" / "raw" / "k_rera_parquet"
REPO = "askrera/karnataka-rera-registered-projects"
REVISION = "refs/convert/parquet"

EXPECTED_TYPES = {
    "Plotted Development",
    "Residential/Group Housing",
    "Mixed Development",
    "Commercial",
}

# Normalization is limited to these aliases. Raw values stay in *_raw.
# "Bengaluru North" is an alias at DISTRICT level only (Bengaluru Rural was renamed
# in July 2025); the taluk of that name, in Bengaluru Urban, is left alone.
DISTRICT_ALIASES = {
    "bangalore rural": "Bengaluru Rural",
    "bengaluru rural": "Bengaluru Rural",
    "bangalore north": "Bengaluru Rural",
    "bengaluru north": "Bengaluru Rural",
    "bangalore urban": "Bengaluru Urban",
}
TALUK_ALIASES = {
    "hosakote": "Hoskote",
    "hoskote": "Hoskote",
}


def download() -> list[Path]:
    """Save the snapshot under its commit hash, so older raw files are never overwritten."""
    api = HfApi()
    sha = api.dataset_info(REPO, revision=REVISION).sha
    names = [
        f
        for f in api.list_repo_files(REPO, repo_type="dataset", revision=sha)
        if f.startswith("default/") and f.endswith(".parquet")
    ]
    if not names:
        raise SystemExit(f"No default/ Parquet files in {REPO}@{REVISION}")
    print(f"Revision {sha}: {names}")
    return [
        Path(hf_hub_download(REPO, n, repo_type="dataset", revision=sha, local_dir=RAW / sha[:12]))
        for n in names
    ]


def alias_sql(column: str, aliases: dict[str, str]) -> str:
    whens = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in aliases.items())
    return f"CASE lower(trim({column})) {whens} ELSE trim({column}) END"


def main() -> None:
    files = [p.as_posix() for p in download()]

    con = connect()

    con.execute(
        "CREATE TEMP TABLE src AS SELECT * FROM read_parquet(?, filename = 'src_file')", [files]
    )
    raw = con.sql("SELECT * EXCLUDE (src_file) FROM src")
    print("\n== Columns and types ==")
    for name, dtype in zip(raw.columns, raw.types):
        print(f"  {name}: {dtype}")
    n = con.execute("SELECT count(*) FROM src").fetchall()[0][0]
    print(f"\n== Statewide rows: {n} ==\n\n== 5 raw rows ==")
    for row in raw.limit(5).fetchall():
        print(dict(zip(raw.columns, row)))

    print("\n== Distinct project_type values ==")
    con.sql("SELECT project_type, count(*) n FROM src GROUP BY 1 ORDER BY 2 DESC").show()
    types = {t for (t,) in con.execute("SELECT DISTINCT project_type FROM src").fetchall()}
    if types != EXPECTED_TYPES:
        raise SystemExit(
            f"project_type values changed; review is_plotted. Difference: {types ^ EXPECTED_TYPES}"
        )

    # Strict casts: an unexpected date or unit value stops the load instead of becoming NULL.
    con.execute("BEGIN")
    con.execute(f"""
        INSERT OR REPLACE INTO rera_projects BY NAME
        SELECT
            rera_id, project_name, promoter_name,
            {alias_sql('district', DISTRICT_ALIASES)}            AS district,
            {alias_sql('taluk', TALUK_ALIASES)}                  AS taluk,
            NULL                                                 AS village_or_address,
            project_type,
            project_type = 'Plotted Development'                 AS is_plotted,
            status,
            registration_date::DATE                              AS approval_date,
            original_completion::DATE                            AS original_completion_date,
            proposed_completion::DATE                            AS revised_completion_date,
            round(date_diff('day', original_completion::DATE, proposed_completion::DATE)
                  / 30.4375, 1)                                  AS delay_months,
            total_units::INTEGER                                 AS total_units,
            as_of::DATE                                          AS raw_source_date,
            now()::TIMESTAMP                                     AS ingested_at,
            district AS district_raw, taluk AS taluk_raw, pincode,
            split_part(replace(src_file, '\\', '/'), '/k_rera_parquet/', 2) AS source_file
        FROM src
    """)
    con.execute("DELETE FROM rera_projects WHERE rera_id NOT IN (SELECT rera_id FROM src)")
    con.execute("COMMIT")

    loaded = con.execute("SELECT count(*) FROM rera_projects").fetchall()[0][0]
    if loaded != n:
        raise SystemExit(f"Row mismatch: source {n}, table {loaded}")
    print(f"Loaded {loaded} rows into rera_projects")
    print("\n== Normalizations applied ==")
    con.sql("""
        SELECT district_raw, district, taluk_raw, taluk, count(*) n FROM rera_projects
        WHERE district_raw <> district OR taluk_raw <> taluk GROUP BY ALL ORDER BY n DESC
    """).show()
    con.close()


if __name__ == "__main__":
    main()
