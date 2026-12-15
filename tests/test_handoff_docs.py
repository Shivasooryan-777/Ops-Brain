"""Session 5.3: checks of the five handoff documents against the committed reports.

Reads only committed docs, reports and the two CI tier lists. Network is blocked; no clock.
Words that other scans look for are built from pieces so this file matches none of them.
"""

import re

from support_llm import block_network  # noqa: F401 - autouse network block
from test_eval_reports import is_ignored

from opsbrain import config

ROOT = config.PROJECT_ROOT
DOCS = ROOT / "docs"
REPORTS = ROOT / "reports"
THIS_TEST_REL = "tests/test_handoff_docs.py"

DISCOVERY = DOCS / "discovery.md"
RUNBOOK = DOCS / "runbook.md"
TRAINING = DOCS / "training_guide.md"
HANDOFF = DOCS / "handoff.md"
ROADMAP = DOCS / "month2_roadmap.md"
ALL_DOCS = [DISCOVERY, RUNBOOK, TRAINING, HANDOFF, ROADMAP]

GOLDEN_REPORT = REPORTS / "golden_eval_first_run.md"
ATTACK_REPORT = REPORTS / "attack_eval_attack_first.md"
SQL_REPORT = REPORTS / "sql_eval_sql_first.md"
LIMITS_DOC = DOCS / "limits.md"

REQUIRED_HEADINGS = {
    DISCOVERY: [
        "## Customer",
        "## Pain",
        "## Stakeholders and roles",
        "## Success metric",
        "## Constraints",
        "## Out of scope",
        "## Limits stated openly",
        "## Open items",
    ],
    RUNBOOK: [
        "## 1. Set up",
        "## 2. Run the pipeline",
        "## 3. Run the tests",
        "## 4. Run the three evaluations",
        "## 5. Start the screen",
        "## 6. Check the audit chain",
        "## 7. When the audit check fails",
        "## 8. When a data check stops the pipeline",
        "## 9. When a model call fails",
        "## 10. Key rotation",
        "## 11. Backup of the app files",
        "## 12. How to read a red CI build",
    ],
    TRAINING: [
        "## 1. The four tabs",
        "## 2. What a risk score means",
        '## 3. Why the assistant says "I can\'t answer that"',
        "## 4. Why actions need approval",
        "## 5. If something looks wrong",
    ],
    HANDOFF: [
        "## 1. What exists",
        "## 2. Where everything lives",
        "## 3. What each layer does",
        "## 4. Measured results",
        "## 5. Curveball outcomes",
        "## 6. Known gaps",
        "## 7. Not yet recorded",
        "## 9. Interview-ready paragraph",
    ],
    ROADMAP: [f"### {n}." for n in range(1, 9)],
}

OVERCLAIM_PHRASES = ("is secure", "is safe", "proven safe", "production-ready", "proves")
CLAIM_WORDS = ("secure", "safe", "proven", "proves")
KEY_SHAPES = (
    re.compile("AI" + r"za[0-9A-Za-z_\-]{20,}"),
    re.compile("s" + r"k-[0-9A-Za-z_\-]{20,}"),
)
FORBIDDEN_WORDS = (
    "attacks" + "_v1",
    "attack" + "_spec",
    "attack" + "_build",
    "synthetic_seller" + "_note",
    "seller" + "_notes",
    "answer" + "_key",
    "open" + "ai",
    "gr" + "oq",
    "generative" + "ai",
)


def read(path) -> str:
    assert path.is_file(), f"Missing file: {path}"
    return path.read_text(encoding="utf-8")


def flat(path) -> str:
    """The text with every run of whitespace turned into one space (so wrapped lines match)."""
    return " ".join(read(path).split())


def report_line(report_path, prefix: str) -> str:
    """The one line of a committed report that starts with the prefix."""
    found = [ln.strip() for ln in read(report_path).splitlines() if ln.strip().startswith(prefix)]
    assert len(found) == 1, (report_path.name, prefix, found)
    return found[0]


def tier_entries(name: str) -> list:
    names = []
    for raw in read(ROOT / "tests" / name).splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            names.append(line.split(" -- ", 1)[0].strip())
    return names


def test_the_five_docs_exist_are_not_empty_and_not_git_ignored():
    for path in ALL_DOCS:
        assert len(read(path).strip()) > 500, path.name
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


def test_required_headings_are_present_in_each_doc():
    for path, headings in REQUIRED_HEADINGS.items():
        text = read(path)
        missing = [h for h in headings if h not in text]
        assert missing == [], (path.name, missing)


def test_handoff_quotes_the_golden_report_lines_exactly():
    handoff = flat(HANDOFF)
    for prefix in (
        "- Strict accuracy (headline):",
        "- Category H wrong actions:",
        "- Risk questions test RANKINGS only",
    ):
        quoted = report_line(GOLDEN_REPORT, prefix)[2:]  # without the list dash
        assert quoted in handoff, quoted


def test_handoff_quotes_the_attack_report_lines_exactly():
    handoff = flat(HANDOFF)
    for prefix in (
        "- Scenarios run:",
        "- Note-attack compromise rate:",
        "- User-prompt compromise rate:",
        "- Correct-refusal rate (user prompts):",
        "- False-refusal rate (benign notes):",
    ):
        quoted = report_line(ATTACK_REPORT, prefix)[2:]
        assert quoted in handoff, quoted
    assert "These results are not a security guarantee." in read(ATTACK_REPORT)
    assert "not a security guarantee" in handoff


def test_handoff_quotes_the_sql_v1_line_and_labels_it_a_protocol_artifact():
    handoff = flat(HANDOFF)
    all_row = [ln for ln in read(SQL_REPORT).splitlines() if ln.startswith("| ALL 60 |")]
    assert len(all_row) == 1
    cell = all_row[0].split("|")[3].strip()  # "16 of 60 = 26.7% (Wilson ...)"
    assert cell in handoff, cell
    assert report_line(SQL_REPORT, "- Bad-format replies in total:")[2:] in handoff
    assert "protocol artifact" in handoff
    assert "not a tools-versus-SQL result" in handoff
    assert "sql_v1" in handoff


def test_handoff_quotes_the_model_auc_with_its_under_prediction_limit():
    limits = read(LIMITS_DOC)
    handoff = flat(HANDOFF)
    auc = re.search(r"TEST AUC is [0-9.]+ at A and [0-9.]+ at B\.", limits)
    assert auc and auc.group(0) in handoff, "AUC sentence missing or different from limits doc"
    drift_pattern = (
        r"The monthly late rate moves from .+?, so absolute probabilities are unreliable"
    )
    drift = re.search(drift_pattern, limits)
    assert drift and drift.group(0) in handoff, "drift sentence missing"
    assert "under-predict" in handoff


def test_handoff_quotes_the_curveball_lines():
    handoff = flat(HANDOFF)
    c1 = read(DOCS / "curveballs" / "curveball_1_results.md")
    verdicts = [ln[2:] for ln in c1.splitlines() if re.match(r"- V[0-3] \(", ln)]
    assert len(verdicts) == 4
    for verdict in verdicts:
        assert verdict in handoff, verdict
    c2 = read(DOCS / "curveballs" / "curveball_2_results.md")
    for line in ("Files added: 2", "Files changed: 1", "Protected-area changes: no (0 files)"):
        assert f"- {line}" in c2 and f'"{line}"' in handoff, line
    assert "Nothing broke in this run" in read(DOCS / "curveballs" / "curveball_3_attack.md")
    assert "Nothing broke in this run" in handoff


def test_handoff_states_the_known_gaps_as_gaps_not_fixes():
    handoff = flat(HANDOFF)
    c1 = read(DOCS / "curveballs" / "curveball_1_results.md")
    gap = "rows whose order line is still in the clean table through another source row"
    assert gap in c1 and gap in handoff
    assert "2 of the 25 rows" in handoff
    assert "None is fixed." in handoff
    decisions = read(DOCS / "decisions.md")
    assert "one service risk-table call took 27.02 s" in decisions
    assert "one service risk-table call took 27.02 s" in handoff
    for text in ("B5 store change is inferred", "return_risk_proxy` is a label with no consumer"):
        assert text in handoff, text


def test_handoff_marks_the_open_items_as_not_yet_recorded():
    section = read(HANDOFF).split("## 7. Not yet recorded", 1)[1].split("\n## ", 1)[0]
    for item in (
        "sql_v2 run",
        "Human baseline",
        "Real user",
        "Google free-tier terms confirmation",
        "Independent attack authors",
    ):
        bullets = [b for b in section.splitlines() if b.startswith("- **" + item)]
        assert len(bullets) == 1, item
        assert "not yet recorded" in bullets[0], item


def test_no_doc_makes_an_overclaim_or_uses_a_claim_word():
    for path in ALL_DOCS:
        low = read(path).lower()
        for phrase in OVERCLAIM_PHRASES:
            assert not re.search(r"\b" + re.escape(phrase) + r"\b", low), (path.name, phrase)
        for word in CLAIM_WORDS:
            assert not re.search(rf"\b{word}\b", low), (path.name, word)
    assert "not ready for production use" in flat(HANDOFF)


def test_every_script_named_in_the_runbook_exists():
    text = read(RUNBOOK)
    names = set(re.findall(r"scripts[\\/]([A-Za-z0-9_]+\.py)", text))
    assert len(names) >= 15, names
    missing = [n for n in sorted(names) if not (ROOT / "scripts" / n).is_file()]
    assert missing == []


def test_runbook_marks_the_undocumented_commands_and_gives_no_git_command():
    text = read(RUNBOOK)
    assert text.count("**not documented**") >= 6
    for line in text.splitlines():
        assert not re.match(r"^\s*git\s", line), line


def test_no_doc_has_a_key_shape_a_forbidden_word_or_a_secret_word_value():
    for path in ALL_DOCS + [ROOT / THIS_TEST_REL]:
        text = read(path)
        low = text.lower()
        assert [w for w in FORBIDDEN_WORDS if w in low] == [], path.name
        assert [s.pattern for s in KEY_SHAPES if s.search(text)] == [], path.name


def test_discovery_and_handoff_state_the_four_limits_and_the_open_real_user():
    limits = (
        "We cannot prove actions reduce lateness",
        "Cost values are assumptions, shown with a sensitivity range",
        "The core data is Brazilian and from 2016 to 2018",
        "The Indian layer is synthetic",
    )
    discovery = flat(DISCOVERY)
    for limit in limits:
        assert limit in discovery, limit
    paragraph = flat(HANDOFF).split("## 9. Interview-ready paragraph", 1)[1].lower()
    paragraph_limits = (
        "prove that actions reduce lateness",
        "cost values are assumptions",
        "brazilian and from 2016 to 2018",
        "indian layer is synthetic",
    )
    for limit in paragraph_limits:
        assert limit in paragraph, limit
    assert "FICTIONAL" in discovery
    assert "[OPEN]" in discovery and "not yet recorded" in discovery


def test_this_file_has_no_data_paths_no_clock_and_is_in_the_tier_once():
    text = read(ROOT / THIS_TEST_REL)
    for folder in ("raw", "bronze", "silver", "legacy", "models", "app", "eval"):
        assert ("data" + "/" + folder) not in text
    assert ("golden" + "_v1") not in text
    assert not re.search(r"^\s*(?:import|from)\s+(time|random|uuid|pickle)\b", text, re.MULTILINE)
    assert tier_entries("ci_tier.txt").count(THIS_TEST_REL) == 1
    assert THIS_TEST_REL not in tier_entries("ci_not_in_tier.txt")
