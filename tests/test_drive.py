"""Nothing may live on drive C:, and every path must be inside the project."""

from opsbrain import config

PATHS = [
    config.RAW_DIR, config.BRONZE_DIR, config.SILVER_DIR, config.TMP_DIR,
    config.REPORTS_DIR, config.BRONZE_DB,
]  # fmt: skip


def test_project_root_not_on_c():
    assert config.PROJECT_ROOT.drive.upper() != "C:"


def test_all_paths_inside_project():
    for p in PATHS:
        assert config.PROJECT_ROOT in p.resolve().parents


def test_tmp_dir_inside_project():
    assert config.PROJECT_ROOT in config.TMP_DIR.resolve().parents
