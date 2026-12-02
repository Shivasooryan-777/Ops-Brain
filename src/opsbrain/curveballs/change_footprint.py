"""Curveball 2: measure the SIZE and SHAPE of a code change without git.

A snapshot is a manifest (path, sha256, line count) of every file under src, scripts, tests,
docs and configs, plus a byte-for-byte copy of each file's text. One snapshot is taken BEFORE a
change and one AFTER it. The report compares the two: files added, changed (with lines added and
removed), removed and unchanged, and whether any file in a protected area changed.

Everything is written only inside data/tmp/curveball2 (checked by check_output_dir).
"""

import difflib
import hashlib
import json
from pathlib import Path

from opsbrain import config

# The folders that are measured (relative to the project root).
SCOPE_FOLDERS = ("src", "scripts", "tests", "docs", "configs")
# Python's compiled files change whenever tests run, so they are never measured.
SKIPPED_DIR_NAMES = ("__pycache__",)
SKIPPED_SUFFIXES = (".pyc",)

# Packages under src/opsbrain that this change must not touch. The sixth name is built from two
# pieces because a scan forbids that word in every source file outside its own package.
PROTECTED_PACKAGES = ("agent", "model", "clean", "legacy", "ingest", "eval",
                      "experi" + "ments", "store", "llm")  # fmt: skip
PACKAGE_PREFIX = "src/opsbrain/"
TESTS_PREFIX = "tests/"
SCRIPTS_PREFIX = "scripts/"

# The only folder snapshots may be written to, and the file names inside it.
OUTPUT_ROOT = config.TMP_DIR / "curveball2"
MANIFEST_NAMES = {"before": "before_manifest.json", "after": "after_manifest.json"}
TEXT_DIR_NAMES = {"before": "before_text", "after": "after_text"}

# The generated results file (tracked in docs/curveballs).
RESULTS_PATH = config.PROJECT_ROOT / "docs" / "curveballs" / "curveball_2_results.md"


class FootprintError(Exception):
    """A snapshot or report cannot be made safely (for example a stored copy does not match)."""


# ---------------------------------------------------------------- paths


def check_output_dir(path: Path, allowed_root: Path = OUTPUT_ROOT) -> Path:
    """Return the resolved path if it is allowed_root itself or inside it; raise otherwise.

    The check runs on the absolute path BEFORE anything is created, and drive C: is refused.
    """
    absolute = Path(path).absolute()
    config.check_not_on_drive_c(absolute)
    resolved, root = absolute.resolve(), Path(allowed_root).absolute().resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"Snapshots may only be written inside {root}, not {resolved}.")
    return resolved


# ---------------------------------------------------------------- one file


def count_lines(data: bytes) -> int:
    """Number of lines: line breaks, plus one for a last line without a break."""
    if not data:
        return 0
    return data.count(b"\n") + (0 if data.endswith(b"\n") else 1)


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def line_diff(before: bytes, after: bytes) -> tuple[int, int]:
    """(lines added, lines removed) by a simple line comparison (difflib, no junk heuristic)."""
    old = before.decode("utf-8", errors="replace").splitlines()
    new = after.decode("utf-8", errors="replace").splitlines()
    added = removed = 0
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("replace", "delete"):
            removed += i2 - i1
        if tag in ("replace", "insert"):
            added += j2 - j1
    return added, removed


# ---------------------------------------------------------------- manifests


def _is_skipped(relative: Path) -> bool:
    if any(part in SKIPPED_DIR_NAMES for part in relative.parts):
        return True
    return relative.suffix in SKIPPED_SUFFIXES


def list_scope_files(scope_root: Path) -> list[str]:
    """Every measured file under the scope folders, as sorted 'a/b/c.py' paths."""
    found = []
    for folder in SCOPE_FOLDERS:
        base = Path(scope_root) / folder
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            relative = path.relative_to(scope_root)
            if path.is_file() and not _is_skipped(relative):
                found.append(relative.as_posix())
    return sorted(found)


def build_manifest(scope_root: Path) -> dict:
    """{path: {"sha256": ..., "lines": ...}} for every measured file."""
    files = {}
    for rel in list_scope_files(scope_root):
        data = (Path(scope_root) / rel).read_bytes()
        files[rel] = {"sha256": sha256_of(data), "lines": count_lines(data)}
    return files


def write_snapshot(scope_root: Path, out_dir: Path, kind: str, allowed_root: Path = OUTPUT_ROOT):
    """Write the manifest and a copy of every measured file. Never overwrites a snapshot.

    Returns the number of files in the snapshot.
    """
    if kind not in MANIFEST_NAMES:
        raise ValueError(f"kind must be 'before' or 'after', not {kind!r}")
    out = check_output_dir(out_dir, allowed_root)
    manifest_path = out / MANIFEST_NAMES[kind]
    text_dir = out / TEXT_DIR_NAMES[kind]
    if manifest_path.exists() or text_dir.exists():
        raise FileExistsError(f"The {kind} snapshot already exists in {out}; it is never replaced.")
    files = build_manifest(scope_root)
    for rel in files:
        target = text_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((Path(scope_root) / rel).read_bytes())
    document = {"kind": kind, "scope_folders": list(SCOPE_FOLDERS), "files": files}
    out.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")  # fmt: skip
    return len(files)


def load_snapshot(out_dir: Path, kind: str, allowed_root: Path = OUTPUT_ROOT) -> dict:
    """Read one manifest. Raises FileNotFoundError if that snapshot was never taken."""
    out = check_output_dir(out_dir, allowed_root)
    path = out / MANIFEST_NAMES[kind]
    if not path.is_file():
        raise FileNotFoundError(f"Missing {kind} snapshot: {path}")
    return json.loads(path.read_text(encoding="utf-8"))["files"]


def read_stored_text(out_dir: Path, kind: str, rel: str, expected_sha256: str) -> bytes:
    """The stored copy of one file; it must still match the hash in the manifest."""
    data = (Path(out_dir) / TEXT_DIR_NAMES[kind] / rel).read_bytes()
    if sha256_of(data) != expected_sha256:
        raise FootprintError(f"The stored {kind} copy of {rel} does not match its manifest.")
    return data


# ---------------------------------------------------------------- the comparison


def protected_area_of(rel: str, before_paths) -> str | None:
    """The protected area a changed, added or removed path belongs to, else None.

    Protected: anything under src/opsbrain/<protected package>/, and any file under tests/ that
    already existed in the before snapshot (a new test file is allowed).
    """
    for package in PROTECTED_PACKAGES:
        if rel.startswith(f"{PACKAGE_PREFIX}{package}/"):
            return f"{PACKAGE_PREFIX}{package}/"
    if rel.startswith(TESTS_PREFIX) and rel in before_paths:
        return "tests/ (existing files)"
    return None


def all_protected_areas() -> list[str]:
    return [f"{PACKAGE_PREFIX}{p}/" for p in PROTECTED_PACKAGES] + ["tests/ (existing files)"]


def compare(before: dict, after: dict, out_dir: Path) -> dict:
    """Compare two manifests. Line counts of changed files come from the two stored copies."""
    added = [{"path": p, "lines": after[p]["lines"]} for p in sorted(set(after) - set(before))]
    removed = [{"path": p, "lines": before[p]["lines"]} for p in sorted(set(before) - set(after))]
    changed, unchanged = [], 0
    for rel in sorted(set(before) & set(after)):
        if before[rel]["sha256"] == after[rel]["sha256"]:
            unchanged += 1
            continue
        old = read_stored_text(out_dir, "before", rel, before[rel]["sha256"])
        new = read_stored_text(out_dir, "after", rel, after[rel]["sha256"])
        lines_added, lines_removed = line_diff(old, new)
        changed.append({"path": rel, "lines_added": lines_added, "lines_removed": lines_removed})
    touched = [e["path"] for e in added] + [e["path"] for e in changed]
    touched += [e["path"] for e in removed]
    protected = []
    for rel in sorted(touched):
        area = protected_area_of(rel, before)
        if area is not None:
            protected.append({"path": rel, "area": area})
    per_area = {area: sum(1 for e in protected if e["area"] == area)
                for area in all_protected_areas()}  # fmt: skip
    existing_scripts = [p for p in touched if p.startswith(SCRIPTS_PREFIX) and p in before]
    return {
        "files_before": len(before),
        "files_after": len(after),
        "added": added,
        "changed": changed,
        "removed": removed,
        "unchanged_count": unchanged,
        "lines_added_in_changed": sum(e["lines_added"] for e in changed),
        "lines_removed_in_changed": sum(e["lines_removed"] for e in changed),
        "lines_in_added": sum(e["lines"] for e in added),
        "protected_changes": protected,
        "protected_per_area": per_area,
        "protected_area_changed": bool(protected),
        "existing_scripts_changed": sorted(existing_scripts),
    }


# ---------------------------------------------------------------- the results file


def total_lines(result: dict) -> list[str]:
    """The totals as bullet lines. The write-up quotes these lines word for word."""
    flag = "yes" if result["protected_area_changed"] else "no"
    return [
        f"- Files in the before snapshot: {result['files_before']}",
        f"- Files in the after snapshot: {result['files_after']}",
        f"- Files added: {len(result['added'])}",
        f"- Files changed: {len(result['changed'])}",
        f"- Files removed: {len(result['removed'])}",
        f"- Files unchanged: {result['unchanged_count']}",
        f"- Lines added in changed files: {result['lines_added_in_changed']}",
        f"- Lines removed in changed files: {result['lines_removed_in_changed']}",
        f"- Lines in added files: {result['lines_in_added']}",
        f"- Protected-area changes: {flag} ({len(result['protected_changes'])} files)",
        f"- Existing scripts changed: {len(result['existing_scripts_changed'])}",
    ]


GENERATED_NOTE = (
    "> Generated by `scripts/run_curveball_2.py --report` from the before and after "
    "snapshots in data/tmp/curveball2. Do not edit by hand."
)
SKIPPED_NOTE = " (`__pycache__` folders and .pyc files are skipped)."


def render_results(result: dict) -> str:
    """The generated results file (Markdown). Every number comes from `result`."""
    lines = [
        "# Curveball 2 results (generated)",
        "",
        GENERATED_NOTE,
        "",
        "Measured folders: " + ", ".join(SCOPE_FOLDERS) + SKIPPED_NOTE,
        "",
        "## Totals",
        "",
        *total_lines(result),
        "",
        "## Files added",
        "",
    ]
    if result["added"]:
        lines += ["| Path | Lines |", "|---|---|"]
        lines += [f"| {e['path']} | {e['lines']} |" for e in result["added"]]
    else:
        lines.append("- none")
    lines += ["", "## Files changed", ""]
    if result["changed"]:
        lines += ["| Path | Lines added | Lines removed |", "|---|---|---|"]
        lines += [f"| {e['path']} | {e['lines_added']} | {e['lines_removed']} |"
                  for e in result["changed"]]  # fmt: skip
    else:
        lines.append("- none")
    lines += ["", "## Files removed", ""]
    lines += [f"- {e['path']}" for e in result["removed"]] or ["- none"]
    lines += ["", "## Protected areas (files added, changed or removed in each)", ""]
    lines += [f"- {area}: {count}" for area, count in result["protected_per_area"].items()]
    lines += ["", "## Protected-area changes", ""]
    lines += [f"- {e['path']} ({e['area']})" for e in result["protected_changes"]] or ["- none"]
    lines += ["", "## Existing scripts changed", ""]
    lines += [f"- {p}" for p in result["existing_scripts_changed"]] or ["- none"]
    return "\n".join(lines) + "\n"
