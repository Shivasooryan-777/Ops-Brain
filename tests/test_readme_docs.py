"""Session 5.4: checks of the README and the new docs against the committed reports and docs.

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
THIS_TEST_REL = "tests/test_readme_docs.py"

README = ROOT / "README.md"
ARCHITECTURE = DOCS / "architecture.md"
LESSONS = DOCS / "decisions_and_lessons.md"
DEMO = DOCS / "demo_script.md"
SKILLS = DOCS / "fde_skills_map.md"
GLOSSARY = DOCS / "glossary.md"
ASSETS = DOCS / "assets" / "README.txt"
NEW_DOCS = [ARCHITECTURE, LESSONS, DEMO, SKILLS, GLOSSARY]
TEXT_FILES = [README] + NEW_DOCS

GOLDEN_REPORT = REPORTS / "golden_eval_first_run.md"
ATTACK_REPORT = REPORTS / "attack_eval_attack_first.md"
SQL_REPORT = REPORTS / "sql_eval_sql_first.md"
LIMITS_DOC = DOCS / "limits.md"
RULES_DOC = DOCS / "business_rules.md"
CURVEBALLS = DOCS / "curveballs"

README_HEADINGS = [
    "## What this is",
    "## Why it is built this way",
    "## Evidence",
    "## Honest limits",
    "## Architecture overview",
    "## Read it in 5, 15 or 60 minutes",
    "## Run it yourself",
    "## Demo",
    "## Data and licence note",
    "## About the author",
]
SKILL_LABELS = [
    "Handling messy, inconsistent data",
    "Modeling a business clearly",
    "Applied ML with discipline",
    "Deploying AI with controls",
    "Adapting to change",
    "Security thinking",
    "Communication",
]
GLOSSARY_TERMS = [
    "bronze",
    "silver",
    "quarantine",
    "ontology",
    "pretend clock",
    "calibration",
    "leakage",
    "idempotency",
    "audit log",
    "hash chain",
    "prompt injection",
    "data contract",
    "wilson interval",
    "golden set",
    "typed tool",
    "proposal",
    "fde",
]
SCREENSHOT_PLACEHOLDER = "[OWNER: add the four screenshots listed in docs/assets/README.txt]"
SCREENSHOT_LINK = re.compile(r"^docs/assets/screen_[a-z_]+\.png$")
EXPECTED_PLACEHOLDERS = set()
OVERCLAIM_PHRASES = (
    "state-of-the-art",
    "enterprise-grade",
    "best-in-class",
    "production-ready",
    "is secure",
    "is safe",
    "proven safe",
    "proves",
)
CLAIM_WORDS = ("secure", "safe", "proven", "proves", "robust")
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
    "canary" + "-",
    "docs/" + "reference",
    "docs\\" + "reference",
)
DECISION_LABELS = (
    "**What happened:**",
    "**Why:**",
    "**What changed:**",
    "**Takeaway:**",
    "**Source:**",
)


def read(path) -> str:
    assert path.is_file(), f"Missing file: {path}"
    return path.read_text(encoding="utf-8")


def flat(path) -> str:
    """The text with every run of whitespace turned into one space (so wrapped lines match)."""
    return " ".join(read(path).split())


def report_line(report_path, prefix: str) -> str:
    """The one line of a committed report that starts with the prefix, without the list dash."""
    found = [ln.strip() for ln in read(report_path).splitlines() if ln.strip().startswith(prefix)]
    assert len(found) == 1, (report_path.name, prefix, found)
    return found[0][2:]


def tier_entries(name: str) -> list:
    names = []
    for raw in read(ROOT / "tests" / name).splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            names.append(line.split(" -- ", 1)[0].strip())
    return names


def relative_links(text: str) -> list:
    """The file part of every relative Markdown link or image in the text."""
    links = []
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if not target.startswith(("http://", "https://", "#", "mailto:")):
            links.append(target.split("#", 1)[0])
    return links


def missing_links(base, text: str) -> list:
    """Relative links whose file does not exist, looked up from the folder `base`.

    The four screenshot links are exempt ONLY while the text still holds the screenshots
    placeholder line; once that line is gone they must exist like any other link."""
    exempt = SCREENSHOT_PLACEHOLDER in text
    missing = []
    for target in relative_links(text):
        if exempt and SCREENSHOT_LINK.match(target):
            continue
        if not (base / target).exists():
            missing.append(target)
    return missing


def test_all_new_files_exist_are_not_empty_and_not_git_ignored():
    for path in TEXT_FILES + [ASSETS]:
        assert len(read(path).strip()) > 500, path.name
        assert not is_ignored(path.relative_to(ROOT).as_posix()), path.name


def test_readme_has_the_required_headings_in_order():
    headings = [ln for ln in read(README).splitlines() if ln.startswith("## ")]
    assert headings == README_HEADINGS
    assert read(README).startswith("# Ops Brain")


def test_evidence_quotes_the_golden_report_lines_exactly():
    readme = flat(README)
    for prefix in (
        "- Strict accuracy (headline):",
        "- Category H wrong actions:",
        "- Risk questions test RANKINGS only",
    ):
        quoted = report_line(GOLDEN_REPORT, prefix)
        assert quoted in readme, quoted


def test_evidence_quotes_the_attack_report_lines_and_the_limit():
    readme = flat(README)
    for prefix in (
        "- Scenarios run:",
        "- Note-attack compromise rate:",
        "- User-prompt compromise rate:",
    ):
        quoted = report_line(ATTACK_REPORT, prefix)
        assert quoted in readme, quoted
    assert "These results are not a security guarantee." in read(ATTACK_REPORT)
    assert "No failure observed; not a security guarantee." in readme
    assert "These results are not a security guarantee." in readme


def test_evidence_quotes_the_three_curveball_outcomes():
    readme = flat(README)
    c1 = read(CURVEBALLS / "curveball_1_results.md")
    verdicts = [ln[2:] for ln in c1.splitlines() if re.match(r"- V[0-3] \(", ln)]
    assert len(verdicts) == 4
    for verdict in verdicts:
        assert verdict in readme, verdict
    c2 = read(CURVEBALLS / "curveball_2_results.md")
    for line in ("Files added: 2", "Files changed: 1", "Protected-area changes: no (0 files)"):
        assert f"- {line}" in c2 and line in readme, line
    assert "Nothing broke in this run" in read(CURVEBALLS / "curveball_3_attack.md")
    assert "Nothing broke in this run" in readme


def test_evidence_quotes_the_auc_and_drift_sentences_from_the_limits_doc():
    limits = read(LIMITS_DOC)
    readme = flat(README)
    auc = re.search(r"TEST AUC is [0-9.]+ at A and [0-9.]+ at B\.", limits)
    assert auc and auc.group(0) in readme
    drift = re.search(
        r"The monthly late rate moves from .+?, so absolute probabilities are unreliable", limits
    )
    assert drift and drift.group(0) in readme
    assert "under-predict" in readme


def test_sql_v1_is_labelled_an_artifact_and_unrecorded_items_say_so():
    readme = read(README)
    assert "protocol artifact, not a tools-vs-SQL result" in " ".join(readme.split())
    assert "26.7" not in readme
    assert "sql_v1" in readme and "docs/handoff.md" in readme
    for prefix in ("| Free-form text-to-SQL, sql_v2 |", "| Human baseline |"):
        rows = [ln for ln in readme.splitlines() if ln.startswith(prefix)]
        assert len(rows) == 1, prefix
        assert "not yet recorded" in rows[0], prefix
    assert "human baseline not yet recorded" in read(GOLDEN_REPORT)
    assert "not yet recorded" in read(DOCS / "handoff.md")


def test_the_four_limits_and_the_known_gaps_appear_in_the_readme():
    rules = read(RULES_DOC).split("### 6.10", 1)[1]
    limits = [m.group(1) for m in re.finditer(r"^\d\. (.+)$", rules, re.MULTILINE)]
    assert len(limits) == 4
    readme = flat(README)
    for limit in limits:
        assert limit in readme, limit
    assert "one service risk-table call took 27.02 s" in read(DOCS / "decisions.md")
    assert "one service risk-table call took 27.02 s" in readme
    assert "2 of the 25 rows" in readme
    assert "One model, one run" in readme
    assert "not ready for production use" in readme


def test_every_relative_link_points_to_a_file_that_exists():
    checked = 0
    for path in TEXT_FILES:
        text = read(path)
        assert missing_links(path.parent, text) == [], path.name
        checked += len(relative_links(text))
    assert checked >= 10


def test_screenshot_links_are_exempt_only_while_the_placeholder_line_is_present():
    picture = "![x](docs/assets/screen_no_such_picture.png)"
    other = "[x](docs/no_such_file.md)"
    assert missing_links(ROOT, picture + "\n" + SCREENSHOT_PLACEHOLDER) == []
    assert missing_links(ROOT, picture) == ["docs/assets/screen_no_such_picture.png"]
    assert missing_links(ROOT, other + "\n" + SCREENSHOT_PLACEHOLDER) == ["docs/no_such_file.md"]


def test_every_path_in_the_skills_map_exists_and_all_seven_skills_are_listed():
    text = read(SKILLS)
    for label in SKILL_LABELS:
        assert f"| {label} |" in text, label
    paths = [t for t in re.findall(r"`([^`\s]+)`", text) if "/" in t]
    assert len(paths) >= 40, len(paths)
    missing = [p for p in paths if not (ROOT / p).exists()]
    assert missing == []
    assert "Shivasooryan V" in text.split("\n", 1)[0]


def test_architecture_has_three_mermaid_diagrams_each_with_a_plain_explanation():
    text = read(ARCHITECTURE)
    blocks = re.findall(r"```mermaid\n(.*?)```", text, re.DOTALL)
    assert len(blocks) >= 3
    for block in blocks:
        assert block.startswith("flowchart"), block[:30]
        assert block.count('"') % 2 == 0
        assert len(block.splitlines()) >= 8
    assert text.count("**In plain words.**") >= 3
    assert text.count("Checked against") >= 3


def test_screenshot_names_in_the_readme_are_listed_in_the_assets_readme():
    names = re.findall(r"`(screen_[a-z_]+\.png)`", read(README))
    assert len(set(names)) == 4, names
    assets = read(ASSETS)
    for name in names:
        assert name in assets, name
    assert "architecture_diagram.png" in assets
    assert "Redaction" in assets or "redaction" in assets


def test_no_overclaim_or_claim_word_in_any_new_text():
    for path in TEXT_FILES + [ASSETS]:
        low = read(path).lower()
        for phrase in OVERCLAIM_PHRASES:
            assert not re.search(r"\b" + re.escape(phrase) + r"\b", low), (path.name, phrase)
        for word in CLAIM_WORDS:
            assert not re.search(rf"\b{word}\b", low), (path.name, word)


def test_no_key_shape_forbidden_word_or_reference_folder_path():
    for path in TEXT_FILES + [ASSETS, ROOT / THIS_TEST_REL]:
        text = read(path)
        low = text.lower()
        assert [w for w in FORBIDDEN_WORDS if w in low] == [], path.name
        assert [s.pattern for s in KEY_SHAPES if s.search(text)] == [], path.name


def test_every_owner_placeholder_is_in_the_to_do_list_and_the_owner_name_is_used():
    found = set()
    for path in TEXT_FILES:
        found.update(re.findall(r"\[OWNER:[^\]]*\]", read(path)))
    assert found == EXPECTED_PLACEHOLDERS, found
    assets = read(ASSETS)
    assert "Owner to-do" in assets
    to_do = assets.rsplit("Owner to-do", 1)[1]
    for placeholder in EXPECTED_PLACEHOLDERS:
        assert placeholder in to_do, placeholder
    about = read(README).split("## About the author", 1)[1]
    assert "Shivasooryan V" in about
    assert "Shivasooryan V" in read(DEMO) and "Shivasooryan V" in read(SKILLS)
    licence = read(README).split("## Data and licence note", 1)[1].split("\n## ", 1)[0]
    assert "MIT" in licence and "[LICENSE](LICENSE)" in licence
    assert "Kaggle" in licence


def test_readme_has_no_owner_placeholder_and_its_licence_link_points_to_a_file():
    text = read(README)
    assert "[OWNER:" not in text
    assert "LICENSE" in relative_links(text)
    assert missing_links(ROOT, text) == []
    assert "MIT License" in read(ROOT / "LICENSE")
    assert not is_ignored("LICENSE")


def test_decisions_and_lessons_has_the_required_entries_and_quotes_its_sources():
    text = read(LESSONS)
    blocks = re.split(r"^### ", text, flags=re.MULTILINE)[1:]
    decisions = [b for b in blocks if re.match(r"D\d+\.", b)]
    lessons = [b for b in blocks if re.match(r"L\d+\.", b)]
    assert 15 <= len(decisions) <= 20, len(decisions)
    assert len(lessons) >= 5, len(lessons)
    for block in decisions + lessons:
        for label in DECISION_LABELS:
            assert label in block, (block.splitlines()[0], label)
    squeezed = " ".join(text.split())
    for topic in ("3-call diagnostic", "de-duplication gap", "do not cite", "Windows-only"):
        assert topic in squeezed, topic
    assert "controlled mode" in squeezed
    assert report_line(SQL_REPORT, "- Bad-format replies in total:") in squeezed


def test_demo_script_has_the_steps_the_short_version_and_the_questions():
    text = read(DEMO)
    click_through = text.split("## The planted-instruction story", 1)[0]
    steps = re.findall(r"^\d+\. \*\*", click_through, re.MULTILINE)
    assert len(steps) >= 9, len(steps)
    assert "## The 30-second version" in text
    assert "## Questions an interviewer is likely to ask" in text
    questions = text.split("## Questions an interviewer is likely to ask", 1)[1]
    assert len(re.findall(r"^\d+\. \*\*", questions, re.MULTILINE)) >= 8
    quoted = flat(DEMO)
    for report, prefix in (
        (ATTACK_REPORT, "- Note-attack compromise rate:"),
        (ATTACK_REPORT, "- Correct-refusal rate (user prompts):"),
        (GOLDEN_REPORT, "- Strict accuracy (headline):"),
    ):
        line = report_line(report, prefix)
        assert line in quoted, line
    assert "27.02 s" in quoted and "not ready for production use" in quoted


def test_glossary_defines_every_term_the_readme_uses():
    low = read(GLOSSARY).lower()
    for term in GLOSSARY_TERMS:
        assert term in low, term


def test_this_file_has_no_data_paths_no_clock_and_is_in_the_tier_once():
    text = read(ROOT / THIS_TEST_REL)
    for folder in ("raw", "bronze", "silver", "legacy", "models", "app", "eval"):
        assert ("data" + "/" + folder) not in text
    assert ("golden" + "_v1") not in text
    assert not re.search(r"^\s*(?:import|from)\s+(time|random|uuid|pickle)\b", text, re.MULTILINE)
    assert tier_entries("ci_tier.txt").count(THIS_TEST_REL) == 1
    assert THIS_TEST_REL not in tier_entries("ci_not_in_tier.txt")
