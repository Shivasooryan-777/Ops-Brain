"""End-to-end tests for the legacy cleaning pipeline (real legacy data, temp silver databases)."""

import hashlib
import shutil

import pytest

from opsbrain import config
from opsbrain.clean import contracts, pipeline
from opsbrain.clean.pipeline import TABLES, run_legacy_pipeline
from opsbrain.store.db import get_connection

ALLOWED_REASONS = {
    "ORDER_REF_BLANK",
    "REQUIRED_VALUE_MISSING",
    "LINE_NO_INVALID",
    "DATE_FORMAT_MISMATCH",
    "DATE_IMPOSSIBLE",
    "STATUS_UNMAPPED",
    "PAYMENT_UNMAPPED",
    "AMOUNT_UNPARSEABLE",
    "SELLER_CODE_UNKNOWN",
    "COURIER_STATUS_UNMAPPED",
    "DELIVERED_BEFORE_HANDOVER",
    "CONFLICTING_DUPLICATES",
}


@pytest.fixture(scope="module")
def real_run(tmp_path_factory):
    """Run the pipeline once on the real legacy data (fails, not skips, if it is missing)."""
    assert (config.LEGACY_DIR / "source_manifest.json").is_file(), "data/legacy is missing"
    db = tmp_path_factory.mktemp("silver") / "silver.duckdb"
    counts = run_legacy_pipeline(config.LEGACY_DIR, db)
    return db, counts


def query(db, sql):
    con = get_connection(db, read_only=True)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def test_every_table_exists_and_accounting_holds(real_run):
    db, counts = real_run
    assert set(counts) == set(TABLES)
    summary = dict(query(db, "SELECT name, value FROM run_summary"))
    for prefix in ("order_lines", "dispatch"):
        total = (
            summary[f"{prefix}.silver_rows"]
            + summary[f"{prefix}.quarantine_rows"]
            + summary[f"{prefix}.dropped_rows"]
        )
        assert summary[f"{prefix}.rows_read"] == total
    for name in TABLES:
        assert query(db, f"SELECT count(*) FROM {name}")[0][0] == counts[name]


def test_quarantine_reasons_are_allowed(real_run):
    db, _ = real_run
    for table in ("quarantine_order_lines", "quarantine_dispatch"):
        reasons = {r[0] for r in query(db, f"SELECT DISTINCT reason FROM {table}")}
        assert reasons <= ALLOWED_REASONS


def copy_legacy(tmp_path):
    folder = tmp_path / "legacy_copy"
    shutil.copytree(config.LEGACY_DIR, folder)
    return folder


def edit_first_line(path, old, new):
    text = path.read_text(encoding="utf-8")
    first, rest = text.split("\n", 1)
    assert old in first
    path.write_text(first.replace(old, new) + "\n" + rest, encoding="utf-8", newline="")


def expect_drift(folder, tmp_path):
    out = tmp_path / "out" / "silver.duckdb"
    with pytest.raises(contracts.SchemaDriftError):
        run_legacy_pipeline(folder, out)
    assert not out.exists()


def test_renamed_header_stops_pipeline(tmp_path):
    folder = copy_legacy(tmp_path)
    edit_first_line(folder / "erp_order_lines.csv", "freight_inr", "freight_rupees")
    expect_drift(folder, tmp_path)


def test_extra_column_stops_pipeline(tmp_path):
    folder = copy_legacy(tmp_path)
    edit_first_line(folder / "warehouse_dispatch.csv", "last_updated", "last_updated,extra")
    expect_drift(folder, tmp_path)


def test_missing_file_stops_pipeline(tmp_path):
    folder = copy_legacy(tmp_path)
    (folder / "erp_sellers.csv").unlink()
    expect_drift(folder, tmp_path)


def test_unsupported_date_format_stops_pipeline(tmp_path):
    folder = copy_legacy(tmp_path)
    manifest = folder / "source_manifest.json"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("%d/%m/%Y", "%m/%d/%Y"), encoding="utf-8"
    )
    expect_drift(folder, tmp_path)


def test_missing_manifest_stops_pipeline(tmp_path):
    folder = copy_legacy(tmp_path)
    (folder / "source_manifest.json").unlink()
    expect_drift(folder, tmp_path)


def test_wrong_field_count_stops_pipeline(tmp_path):
    folder = copy_legacy(tmp_path)
    with open(folder / "erp_sellers.csv", "a", encoding="utf-8", newline="") as handle:
        handle.write("SLR-99999,Only,Three\n")
    expect_drift(folder, tmp_path)


def test_broken_contract_writes_nothing(tmp_path, monkeypatch):
    real_build = pipeline._build_silver_frames

    def broken(order_rows, dispatch_rows):
        order_lines, dispatch = real_build(order_rows, dispatch_rows)
        order_lines.loc[1, "line_key"] = order_lines.loc[0, "line_key"]  # duplicate line_key
        return order_lines, dispatch

    monkeypatch.setattr(pipeline, "_build_silver_frames", broken)
    out = tmp_path / "out" / "silver.duckdb"
    with pytest.raises(contracts.ContractError, match="silver_order_lines"):
        run_legacy_pipeline(config.LEGACY_DIR, out)
    assert not out.exists()


def test_row_accounting_mismatch_is_a_contract_error():
    with pytest.raises(contracts.ContractError):
        contracts.check_row_accounting("order lines", 10, 5, 2, 2)
    contracts.check_row_accounting("order lines", 10, 5, 3, 2)


def table_hash(db, name):
    rows = query(db, f"SELECT * FROM {name} ORDER BY ALL")
    return hashlib.sha256(repr(rows).encode("utf-8")).hexdigest()


def test_two_runs_give_identical_tables(real_run, tmp_path):
    db1, _ = real_run
    db2 = tmp_path / "second.duckdb"
    run_legacy_pipeline(config.LEGACY_DIR, db2)
    for name in TABLES:
        assert table_hash(db1, name) == table_hash(db2, name), name


@pytest.mark.parametrize(
    "target",
    [
        config.PROJECT_ROOT.parent / "outside_ops_brain_test" / "s.duckdb",
        config.RAW_DIR / "refuse_test" / "s.duckdb",
        config.LEGACY_DIR / "refuse_test" / "s.duckdb",
        config.ANSWER_KEY_DIR / "refuse_test" / "s.duckdb",
    ],
)
def test_refuses_bad_output_paths(target):
    with pytest.raises(ValueError):
        run_legacy_pipeline(config.LEGACY_DIR, target)
    assert not target.parent.exists()
