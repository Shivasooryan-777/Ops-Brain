"""Session 4.4c: the CI setup. Tier lists, the workflow text and scans of the new files.

No YAML parser is on the approved package list, so the workflow is read as plain text, line by
line. That works because .github/workflows/ci.yml is written in one fixed, simple shape.
Words and names that the scans look for are built from pieces here, so this file (which is in
the CI tier itself) does not match its own scans. Network is blocked.
"""

import re

import pytest
from support_llm import block_network  # noqa: F401 - autouse network block
from test_clock import find_clock_offenders
from test_eval_reports import is_ignored

from opsbrain import config

ROOT = config.PROJECT_ROOT
TESTS_DIR = ROOT / "tests"
TIER_PATH = TESTS_DIR / "ci_tier.txt"
NOT_IN_TIER_PATH = TESTS_DIR / "ci_not_in_tier.txt"
WORKFLOW_PATH = ROOT / ".github" / "workflows" / "ci.yml"
SLOW_LIST_PATH = TESTS_DIR / "slow_tests_measured.txt"
FIXTURE_DIR = TESTS_DIR / "fixtures" / "ci"
SEPARATOR = " -- "
TEST_FILE_NAME = re.compile(r"^tests/test_\w+\.py$")
NOT_IN_TIER_CATEGORIES = ("real data", "mixed", "Windows-only", "golden or attack file", "needs Streamlit")  # fmt: skip
WINDOWS_ONLY = {"tests/test_app_db_safety.py", "tests/test_curveball_2.py"}
NEW_TEST_FILES = ["tests/test_ci_setup.py", "tests/test_ci_quality_bar.py"]
# The one CI-tier file whose own name holds a forbidden word (owner decision, gap 8.1).
HIDDEN_WORD_FILE = "tests/test_" + "answer" + "_key" + "_isolation.py"

# ---------------------------------------------------------------- the data-path scan
# A CI-tier file must not name a real data file or folder. The scan's patterns:
# 1. the settings that point at real databases or real data folders (DATA_SETTING_NAMES);
# 2. the text data/<folder> for every folder that holds real or frozen data (DATA_FOLDERS);
# 3. a path joined from the bare folder name data (slash, quoted data, slash);
# 4. the name of the frozen golden file.
# A file may be exempted only with a written reason (DATA_SCAN_EXEMPTIONS), and only while it
# really matches: an exemption that matches nothing fails the test, so the list stays current.
DATA_SETTING_NAMES = [
    "RAW" + "_DIR",
    "BRONZE" + "_DIR",
    "BRONZE" + "_DB",
    "SILVER" + "_DIR",
    "OLIST_SILVER" + "_DB",
    "SILVER_LEGACY" + "_DB",
    "OLIST_FEATURES" + "_DB",
    "OLIST_PREDICTIONS" + "_DB",
    "LEGACY" + "_DIR",
    "MODELS" + "_DIR",
    "ANSWER" + "_KEY_DIR",
    "GOLDEN" + "_PATH",
    "APP_DB" + "_PATH",
    "SMOKE_DB" + "_PATH",
    "OFFLINE_DB" + "_PATH",
]
DATA_FOLDERS = ["raw", "bronze", "silver", "legacy", "models", "app", "eval", "answer" + "_key"]
DATA_PATTERNS = (
    [r"\b" + name + r"\b" for name in DATA_SETTING_NAMES]
    + [r"\bDEMO_\w*DB_PATH\b"]
    + [r"\bdata/" + folder + r"\b" for folder in DATA_FOLDERS]
    + [r'/\s*"data"\s*/', r"\bgolden" + r"_v1\b"]
)
DATA_SCAN_EXEMPTIONS = {
    HIDDEN_WORD_FILE: "names protected folders only to scan source text for them",
    "tests/test_drive.py": "checks where the path settings point; opens nothing",
    "tests/test_db.py": "checks that a path in the raw folder is refused; creates nothing",
    "tests/test_eval_attack_isolation.py": "checks a .gitignore pattern; opens nothing",
    "tests/test_experiments_sql_experiment.py": "compares path settings; its runs use tmp_path",
    "tests/test_experiments_sql_safety.py": "the path is text in a SQL string that is refused",
}

# ---------------------------------------------------------------- word scans
FORBIDDEN_WORDS = [
    "answer" + "_key",
    "attacks" + "_v1",
    "attack" + "_spec",
    "attack" + "_build",
    "synthetic_seller" + "_note",
    "seller" + "_notes",
    "open" + "ai",
    "gr" + "oq",
    "generative" + "ai",
]
SKIP_PATTERNS = [
    r"pytest\.skip" + r"\b",
    r"\bskip" + r"if\b",
    r"\bimportor" + r"skip\b",
    r"\bx" + r"fail\b",
    r"mark\.skip" + r"\b",
]
EXTRA_PYTHON_PATTERNS = [
    r"\b(import|from)\s+" + r"(random|uuid)\b",
    r"\bpick" + r"le\b",
    r"\bjob" + r"lib\b",
]


def read_list(path) -> list:
    """(test file, reason) pairs of a tier list. Comment lines and blank lines are skipped."""
    assert path.is_file(), f"Missing tier list: {path}"
    entries = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, separator, reason = line.partition(SEPARATOR)
        assert separator and name.strip() and reason.strip(), f"Bad line in {path.name}: {line!r}"
        entries.append((name.strip(), reason.strip()))
    return entries


def tier_files() -> list:
    return [name for name, _ in read_list(TIER_PATH)]


def data_hits(text: str) -> list:
    return [pattern for pattern in DATA_PATTERNS if re.search(pattern, text)]


def new_files() -> list:
    fixed = [
        WORKFLOW_PATH,
        TIER_PATH,
        NOT_IN_TIER_PATH,
        ROOT / "configs" / "quality_bar.toml",
        ROOT / "docs" / "ci.md",
    ]
    tests = [ROOT / name for name in NEW_TEST_FILES]
    fixtures = [p for p in sorted(FIXTURE_DIR.rglob("*")) if p.is_file()]
    return fixed + tests + fixtures


# ---------------------------------------------------------------- the tier lists (guard)


def test_every_test_file_is_classified_exactly_once():
    listed = tier_files() + [name for name, _ in read_list(NOT_IN_TIER_PATH)]
    on_disk = {p.relative_to(ROOT).as_posix() for p in TESTS_DIR.glob("test_*.py")}
    assert sorted({name for name in listed if listed.count(name) > 1}) == []  # both, or twice
    assert sorted(on_disk - set(listed)) == []  # in neither list
    assert sorted(set(listed) - on_disk) == []  # listed but missing


def test_the_lists_name_only_test_files_each_with_a_reason():
    for path in (TIER_PATH, NOT_IN_TIER_PATH):
        for name, reason in read_list(path):
            assert TEST_FILE_NAME.match(name), name
            assert len(reason) >= 8, name


def test_every_file_left_out_has_a_known_category():
    for name, reason in read_list(NOT_IN_TIER_PATH):
        category = reason.split(": ", 1)[0]
        assert category in NOT_IN_TIER_CATEGORIES and ": " in reason, name


def test_the_windows_only_files_are_exactly_the_two_drive_c_files():
    windows = {name for name, r in read_list(NOT_IN_TIER_PATH) if r.startswith("Windows-only")}
    assert windows == WINDOWS_ONLY


def test_the_new_test_files_are_in_the_tier():
    assert [name for name in NEW_TEST_FILES if name not in tier_files()] == []


def test_no_slow_test_is_in_the_tier():
    slow_files = set()
    for line in SLOW_LIST_PATH.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            slow_files.add(line.split("::", 1)[0].strip())
    assert slow_files, "the measured slow-test list is empty"
    assert sorted(slow_files & set(tier_files())) == []


def test_no_tier_file_skips_or_expects_a_failure():
    offenders = []
    for name in tier_files():
        text = (ROOT / name).read_text(encoding="utf-8")
        offenders += [(name, p) for p in SKIP_PATTERNS if re.search(p, text)]
    assert offenders == []


def test_tier_files_name_no_data_path_outside_the_written_exemptions():
    offenders = []
    for name in tier_files():
        hits = data_hits((ROOT / name).read_text(encoding="utf-8"))
        if hits and name not in DATA_SCAN_EXEMPTIONS:
            offenders.append((name, hits))
    assert offenders == []


def test_every_data_scan_exemption_is_in_the_tier_and_still_needed():
    for name, reason in DATA_SCAN_EXEMPTIONS.items():
        assert name in tier_files(), name
        assert reason.strip(), name
        assert data_hits((ROOT / name).read_text(encoding="utf-8")), f"stale exemption: {name}"


def test_negative_control_the_scans_catch_planted_text():
    planted = [
        "con = get_connection(config." + DATA_SETTING_NAMES[4] + ")",
        "path = 'data/" + "raw/orders.csv'",
        'path = ROOT / "da' + 'ta" / "eval" / "x.json"',
        "name = 'golden" + "_v1.json'",
        "x = config.DEMO_" + "TOOLS_DB_PATH",
    ]
    for text in planted:
        assert data_hits(text), text
    assert data_hits("payload['data']['rows'] and data/tmp") == []
    assert re.search(SKIP_PATTERNS[1], "@pytest.mark." + "skip" + "if(True)")
    assert not re.search(SKIP_PATTERNS[3], "--max" + "fail")
    assert re.search(EXTRA_PYTHON_PATTERNS[0], "import " + "random")


# ---------------------------------------------------------------- the workflow (S5)


def workflow_text() -> str:
    assert WORKFLOW_PATH.is_file(), f"Missing workflow: {WORKFLOW_PATH}"
    return WORKFLOW_PATH.read_text(encoding="utf-8")


def workflow_lines() -> list:
    """The workflow without blank lines and comment lines (the comment block is checked apart)."""
    lines = workflow_text().splitlines()
    return [line for line in lines if line.strip() and not line.lstrip().startswith("#")]


def steps() -> list:
    """Each step as (name, its lines), in order."""
    found = []
    for line in workflow_lines():
        match = re.match(r"^\s*- name:\s*(.+)$", line)
        if match:
            found.append((match.group(1).strip(), []))
        elif found:
            found[-1][1].append(line.strip())
    return found


def test_workflow_has_exactly_the_four_top_level_keys():
    keys = [line.split(":", 1)[0] for line in workflow_lines() if not line.startswith(" ")]
    assert keys == ["name", "on", "permissions", "jobs"]


def test_workflow_triggers_are_push_and_pull_request_only():
    text = workflow_text()
    assert "on: [push, pull_request]" in workflow_lines()
    for word in ("pull_request" + "_target", "schedule", "workflow_dispatch", "workflow_run"):
        assert word not in text, word


def test_workflow_permissions_are_read_only_at_the_top_level():
    lines = workflow_lines()
    start = lines.index("permissions:")
    block = []
    for line in lines[start + 1 :]:
        if not line.startswith(" "):
            break
        block.append(line)
    assert block == ["  contents: read"]
    assert workflow_text().count("permissions") == 1  # no job may widen it
    assert [line for line in lines if "write" in line] == []


def test_workflow_uses_no_secret_env_key_or_expression():
    text = workflow_text()
    assert "secrets" + "." not in text
    assert "${" + "{" not in text
    assert [line for line in workflow_lines() if re.match(r"^\s*env:", line)] == []


def test_workflow_uses_only_checkout_and_setup_python_at_major_tags():
    uses = re.findall(r"^\s*uses:\s*(\S+)\s*$", workflow_text(), flags=re.MULTILINE)
    assert [u.split("@", 1)[0] for u in uses] == ["actions/checkout", "actions/setup-python"]
    assert uses[0] == "actions/checkout@v7"  # owner decision
    assert all(re.fullmatch(r"[\w/-]+@v\d+", u) for u in uses)  # a major tag, no invented SHA


def test_workflow_has_the_owner_must_verify_comment():
    sentence = (
        "OWNER MUST VERIFY: current major versions; "
        + "pin to full commit SHA before relying on this."
    )
    assert sentence in workflow_text()


def test_workflow_has_a_timeout():
    found = re.findall(r"^\s*timeout-minutes:\s*(\d+)\s*$", workflow_text(), flags=re.MULTILINE)
    assert len(found) == 1 and 1 <= int(found[0]) <= 60


def test_workflow_never_hides_a_failure():
    text = workflow_text()
    for word in ("|| " + "true", "continue-" + "on-error", "set " + "+e"):
        assert word not in text, word


def test_workflow_has_no_cache_artifact_service_or_container():
    text = workflow_text()
    for word in ("actions/" + "cache", "upload-" + "artifact", "cache:", "services:", "container:"):
        assert word not in text, word


def test_workflow_steps_are_in_the_decided_order():
    assert [name for name, _ in steps()] == [
        "Check out the repository",
        "Set up Python 3.13",
        "Install the pinned requirements",
        "Ruff check",
        "Ruff format check",
        "Run the CI tier of tests",
        "Print the number of CI-tier test files",
    ]


def test_workflow_step_contents():
    body = {name: lines for name, lines in steps()}
    assert "persist-credentials: false" in body["Check out the repository"]
    assert 'python-version: "3.13"' in body["Set up Python 3.13"]
    install = "run: pip install --no-cache-dir --disable-pip-version-check -r requirements.txt"
    assert body["Install the pinned requirements"] == [install]
    assert body["Ruff check"] == ["run: ruff check ."]
    assert body["Ruff format check"] == ["run: ruff format --check ."]


def test_workflow_runs_exactly_the_tier_without_deselection():
    lines = dict(steps())["Run the CI tier of tests"]
    text = " ".join(lines)
    assert "tests/ci_tier.txt" in text
    pytest_lines = [line for line in lines if "pytest" in line]
    assert len(pytest_lines) == 1
    words = pytest_lines[0].split()
    tokens = words[words.index("pytest") + 1 :]  # the options given to pytest itself
    assert "-q" in tokens and "--basetemp=.pytest_tmp" in tokens
    for flag in ("-m", "-k", "--deselect", "--ignore", "-x", "--maxfail", "--lf"):
        assert flag not in tokens, flag


def test_workflow_ends_by_printing_the_tier_file_count():
    _, lines = steps()[-1]
    text = " ".join(lines)
    assert "tests/ci_tier.txt" in text and "echo" in text


# ---------------------------------------------------------------- scans of the new files


def test_the_new_files_exist_and_are_not_git_ignored():
    for path in new_files():
        assert path.is_file(), f"Missing file: {path}"
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


@pytest.mark.parametrize("path", new_files(), ids=lambda p: p.name)
def test_new_files_have_no_forbidden_word(path):
    text = path.read_text(encoding="utf-8")
    if path in (TIER_PATH, NOT_IN_TIER_PATH):
        text = text.replace(HIDDEN_WORD_FILE, "")  # the one allowed file name (gap 8.1)
    low = text.lower()
    assert [word for word in FORBIDDEN_WORDS if word in low] == []


@pytest.mark.parametrize("name", NEW_TEST_FILES)
def test_new_python_files_have_no_real_clock_random_or_pickle(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    assert find_clock_offenders(text) == []
    assert [p for p in EXTRA_PYTHON_PATTERNS if re.search(p, text)] == []
