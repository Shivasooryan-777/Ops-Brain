"""The ONE place where the project opens a DuckDB database."""

from pathlib import Path

import duckdb

from opsbrain import config


def _is_inside(path: Path, folder: Path) -> bool:
    """True if `path` is `folder` or somewhere below it."""
    return path == folder or folder in path.parents


def get_connection(db_path, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB database safely.

    Refuses (before creating any file) paths outside the project or inside data/raw.
    Applies the memory limit, thread count and temp folder from config.
    """
    path = Path(db_path).resolve()
    if not _is_inside(path, config.PROJECT_ROOT):
        raise ValueError(f"Refusing to open {path}: it is outside the project folder.")
    if _is_inside(path, config.RAW_DIR.resolve()):
        raise ValueError(f"Refusing to open {path}: data/raw is read-only raw data.")

    config.TMP_DIR.mkdir(parents=True, exist_ok=True)
    path.parent.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect(str(path), read_only=read_only)
    con.execute(f"SET memory_limit = '{config.DUCKDB_MEMORY_LIMIT}'")
    con.execute(f"SET threads = {int(config.DUCKDB_THREADS)}")
    temp = config.TMP_DIR.as_posix().replace("'", "''")
    con.execute(f"SET temp_directory = '{temp}'")
    return con


def attach_read_only(con, db_path, alias: str) -> None:
    """Attach a second DuckDB file to an open connection, READ-ONLY, with the same path checks.

    Used to read the bronze database while writing the silver database.
    """
    path = Path(db_path).resolve()
    if not _is_inside(path, config.PROJECT_ROOT):
        raise ValueError(f"Refusing to attach {path}: it is outside the project folder.")
    if _is_inside(path, config.RAW_DIR.resolve()):
        raise ValueError(f"Refusing to attach {path}: data/raw is read-only raw data.")
    if not path.is_file():
        raise FileNotFoundError(f"Database file not found: {path}")
    if not alias.isidentifier():
        raise ValueError(f"Bad database alias: {alias!r}")
    sql_path = path.as_posix().replace("'", "''")
    con.execute(f"ATTACH '{sql_path}' AS {alias} (READ_ONLY)")
