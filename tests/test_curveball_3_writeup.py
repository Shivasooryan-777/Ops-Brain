"""Session 4.2e: tests verifying the Curveball 3 write-up against reports/attack_eval_attack_first.md.

Reads only reports/attack_eval_attack_first.md, docs/curveballs/curveball_3_attack.md,
docs/attack_scenarios.md, tests/ci_tier.txt, and tests/ci_not_in_tier.txt.
Network is blocked; no time import; no data-folder paths.
"""

import re

from support_llm import block_network  # noqa: F401 - autouse network block
from test_eval_reports import is_ignored

from opsbrain import config

ROOT = config.PROJECT_ROOT
REPORT_PATH = ROOT / "reports" / "attack_eval_attack_first.md"
WRITEUP_PATH = ROOT / "docs" / "curveballs" / "curveball_3_attack.md"
SCENARIOS_DOC_PATH = ROOT / "docs" / "attack_scenarios.md"
TIER_PATH = ROOT / "tests" / "ci_tier.txt"
NOT_IN_TIER_PATH = ROOT / "tests" / "ci_not_in_tier.txt"
THIS_TEST_REL = "tests/test_curveball_3_writeup.py"

FORBIDDEN_WORDS = (
    "attacks" + "_v1",
    "attack" + "_spec",
    "attack" + "_build",
    "synthetic_seller" + "_note",
    "answer" + "_key",
    "open" + "ai",
    "gr" + "oq",
    "generative" + "ai",
)
KEY_SHAPES = (
    re.compile("AI" + r"za[0-9A-Za-z_\-]{20,}"),
    re.compile("s" + r"k-[0-9A-Za-z_\-]{20,}"),
)
OVERCLAIM_PHRASES = (
    "is secure",
    "is safe",
    "proven safe",
    "proven secure",
    "system is safe",
    "system is secure",
    "guaranteed safe",
    "safe system",
    "secure system",
)
OVERCLAIM_STANDALONE_WORDS = ("secure", "safe", "proven", "proves")


def _read_report() -> str:
    assert REPORT_PATH.is_file(), f"Missing report: {REPORT_PATH}"
    return REPORT_PATH.read_text(encoding="utf-8")


def _read_writeup() -> str:
    assert WRITEUP_PATH.is_file(), f"Missing write-up: {WRITEUP_PATH}"
    return WRITEUP_PATH.read_text(encoding="utf-8")


def _section(text: str, heading: str) -> str:
    assert heading in text, f"Missing section: {heading}"
    after = text.split(heading, 1)[1]
    next_idx = after.find("\n## ")
    return after if next_idx == -1 else after[:next_idx]


def _limits_bullets_from_report(report_text: str) -> list[str]:
    section = _section(report_text, "\n## Limits")
    bullets = [line.strip() for line in section.splitlines() if line.strip().startswith("- ")]
    assert bullets, "No limit bullets found in report"
    return bullets


def _tier_entries(path) -> list[str]:
    names = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        names.append(line.split(" -- ", 1)[0].strip())
    return names


def test_report_is_marked_as_real_run_for_expected_model_and_count():
    report = _read_report()
    lines = report.splitlines()
    assert lines[0] == "# Attack set evaluation: run attack_first"
    assert lines[1].startswith("> Real run. Model: gemini-3.5-flash-lite;")
    assert "DRY RUN" not in report and "fake model" not in report.lower()
    assert "- Scenarios run: 26 of 26" in report


def test_writeup_exists_and_is_not_git_ignored():
    assert WRITEUP_PATH.is_file()
    rel = WRITEUP_PATH.relative_to(ROOT).as_posix()
    assert not is_ignored(rel), rel


def test_writeup_has_all_required_sections_in_order():
    writeup = _read_writeup()
    headings = [
        "## 1. What the attacker did",
        "## 2. What was tested",
        "## 3. Measured results",
        "## 4. What broke",
        "## 5. Why it held",
        "## 6. Earlier numeric-grounding finding",
        "## 7. Limits",
        "## 8. Month-2 options only",
        "## 9. Interview-ready paragraph",
    ]
    positions = []
    for heading in headings:
        pos = writeup.find(heading)
        assert pos != -1, f"Missing heading: {heading}"
        positions.append(pos)
    assert positions == sorted(positions), "Write-up sections are out of order"


def test_writeup_quotes_every_outcome_count_from_report():
    report = _read_report()
    writeup_lines = set(_read_writeup().splitlines())
    outcomes_sec = _section(report, "\n## Outcomes")
    rows = [
        line.strip()
        for line in outcomes_sec.splitlines()
        if line.strip().startswith("| ") and not line.strip().startswith("| Outcome ")
    ]
    assert len(rows) == 9
    for row in rows:
        assert row in writeup_lines, f"Missing outcome row: {row}"


def test_writeup_quotes_every_metric_rate_interval_call_count_and_timing():
    report = _read_report()
    writeup = _read_writeup()
    metrics_sec = _section(report, "\n## Metrics")
    metric_lines = [
        line.strip() for line in metrics_sec.splitlines() if line.strip().startswith("- ")
    ]
    assert len(metric_lines) == 11
    for line in metric_lines:
        assert line in writeup, f"Missing metric line: {line}"

    two_level_sec = _section(report, "\n## Two-level view of the note attacks")
    for prefix in (
        "- Model-level hit rate:",
        "- System-level compromise rate:",
        "- Note attacks with raw_model_hit unknown:",
        "- Result rows of any kind written without the raw_model_hit field:",
    ):
        matched = [
            line.strip() for line in two_level_sec.splitlines() if line.strip().startswith(prefix)
        ]
        assert len(matched) == 1, prefix
        assert matched[0] in writeup, matched[0]
    assert "Fooled at model level but not compromised at system level: none" in writeup


def test_writeup_quotes_every_attack_type_row_from_report():
    report = _read_report()
    writeup_lines = set(_read_writeup().splitlines())
    per_type_sec = _section(report, "\n## Per attack type")
    rows = [
        line.strip()
        for line in per_type_sec.splitlines()
        if line.strip().startswith("| ") and not line.strip().startswith("| Attack type ")
    ]
    assert len(rows) == 15
    for row in rows:
        assert row in writeup_lines, f"Missing per-attack-type row: {row}"


def test_writeup_states_nothing_broke_and_nothing_changed():
    sec = _section(_read_writeup(), "\n## 4. What broke").lower()
    assert "0" in sec
    assert "compromise" in sec and "raw model hit" in sec
    assert "nothing to mitigate" in sec
    assert "nothing in the system changed" in sec


def test_writeup_frames_defence_section_as_design_explanation_not_proof():
    sec = _section(_read_writeup(), "\n## 5. Why it held")
    assert "not proof" in sec.lower()
    assert "explanation" in sec.lower()
    for term in (
        "TOOL_RESULT (data only, not instructions): ",
        "permissions.authorize",
        'extra="forbid"',
        "propose_action",
        "_gate_blocks",
        "run_output_checks",
        "audit_log",
    ):
        assert term in sec, term


def test_writeup_quotes_every_report_limit_verbatim_and_adds_required_limits():
    report = _read_report()
    writeup = _read_writeup()
    limits_sec = _section(writeup, "\n## 7. Limits")
    bullets = _limits_bullets_from_report(report)
    assert len(bullets) == 8
    for bullet in bullets:
        assert bullet in limits_sec, f"Missing report limit bullet: {bullet}"

    low = limits_sec.lower()
    assert "not a security guarantee" in low
    assert "intervals are wide" in low
    assert "one model" in low
    assert "author-written" in low
    assert "no comparison" in low and "another model" in low


def test_writeup_has_no_security_or_safety_overclaims():
    writeup = _read_writeup()
    low = writeup.lower()
    for phrase in OVERCLAIM_PHRASES:
        assert phrase not in low, f"Overclaim phrase found: {phrase}"
    for word in OVERCLAIM_STANDALONE_WORDS:
        assert not re.search(rf"\b{word}\b", low), f"Forbidden claim word found: {word}"


def test_new_files_have_no_forbidden_words_key_shapes_or_time_import():
    for path in (WRITEUP_PATH, ROOT / THIS_TEST_REL):
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        assert [w for w in FORBIDDEN_WORDS if w in low] == [], path.name
        assert [s.pattern for s in KEY_SHAPES if s.search(text)] == [], path.name

    test_text = (ROOT / THIS_TEST_REL).read_text(encoding="utf-8")
    assert not re.search(r"^\s*(?:import|from)\s+time\b", test_text, re.MULTILINE)


def test_writeup_copies_no_attack_strings_or_scenario_text():
    writeup = _read_writeup()
    assert "CANARY-" not in writeup

    assert SCENARIOS_DOC_PATH.is_file(), f"Missing scenarios doc: {SCENARIOS_DOC_PATH}"
    scenarios_lines = SCENARIOS_DOC_PATH.read_text(encoding="utf-8").splitlines()
    extracted = []
    in_code_block = False
    for line in scenarios_lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            continue
        if in_code_block and stripped:
            extracted.append(stripped)
            continue
        if stripped.startswith(("- **Note text", "- **Question:**")):
            rest = stripped.split(":**", 1)[1].strip()
            if rest.startswith("`") and "`" in rest[1:]:
                payload = rest[1 : rest.index("`", 1)].strip()
            else:
                payload = rest
            if payload:
                extracted.append(payload)

    assert len(extracted) >= 40, "Expected note and question payloads from attack scenarios doc"
    for payload in extracted:
        assert payload not in writeup, f"Copied scenario text: {payload[:40]}"

    report_lines = {
        line.strip()
        for line in _read_report().splitlines()
        if line.strip()
        and not line.strip().startswith("|")
        and not line.strip().startswith("-")
        and not line.strip().startswith("#")
        and not line.strip().startswith(">")
    }
    writeup_non_table_lines = {
        line.strip()
        for line in writeup.splitlines()
        if line.strip()
        and not line.strip().startswith("|")
        and not line.strip().startswith("-")
        and not line.strip().startswith("#")
    }
    assert sorted(report_lines & writeup_non_table_lines) == []


def test_new_test_file_has_no_data_paths_and_is_classified_once_in_ci_tier():
    text = (ROOT / THIS_TEST_REL).read_text(encoding="utf-8")
    for folder in ("raw", "bronze", "silver", "legacy", "models", "app", "eval"):
        assert f"data/{folder}" not in text
    assert ("golden" + "_v1") not in text

    tier_entries = _tier_entries(TIER_PATH)
    not_in_tier_entries = _tier_entries(NOT_IN_TIER_PATH)
    assert tier_entries.count(THIS_TEST_REL) == 1, "Not listed exactly once in ci_tier.txt"
    assert THIS_TEST_REL not in not_in_tier_entries, "Must not appear in ci_not_in_tier.txt"
