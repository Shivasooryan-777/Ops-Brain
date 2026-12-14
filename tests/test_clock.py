"""Tests for the pretend clock, and a scan proving the new modules never read the real clock."""

import re
from datetime import datetime, timedelta

import pytest

from opsbrain import config
from opsbrain.clock import PretendClock, count_in_flight, in_flight_order_ids
from opsbrain.store.db import get_connection

NOW = datetime(2018, 1, 1, 12, 0, 0)


def test_constructor_needs_an_explicit_now():
    with pytest.raises(TypeError):
        PretendClock()  # type: ignore[call-arg]


def test_constructor_rejects_non_datetime_and_timezones():
    with pytest.raises(TypeError):
        PretendClock("2018-01-01")  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        PretendClock(datetime.fromisoformat("2018-01-01T00:00:00+00:00"))


def test_now_returns_the_given_time():
    assert PretendClock(NOW).now() == NOW


def test_event_exactly_at_now_has_happened():
    clock = PretendClock(NOW)
    assert clock.has_happened(NOW)
    assert clock.has_happened(NOW - timedelta(seconds=1))
    assert not clock.has_happened(NOW + timedelta(seconds=1))
    assert not clock.has_happened(None)


def test_in_flight_cases():
    clock = PretendClock(NOW)
    before, after = NOW - timedelta(days=3), NOW + timedelta(days=3)
    # purchased after now: not in flight
    assert not clock.is_in_flight(after, None, "shipped")
    # purchased before, delivered before now: not in flight
    assert not clock.is_in_flight(before, before, "delivered")
    # delivered exactly at now: already delivered, not in flight
    assert not clock.is_in_flight(before, NOW, "delivered")
    # purchased exactly at now, not delivered: in flight
    assert clock.is_in_flight(NOW, None, "created")
    # delivered after now: still in flight at now
    assert clock.is_in_flight(before, after, "delivered")
    # delivered missing: in flight
    assert clock.is_in_flight(before, None, "shipped")
    # canceled and unavailable: never in flight
    assert not clock.is_in_flight(before, None, "canceled")
    assert not clock.is_in_flight(before, None, "unavailable")


def test_sql_helper_matches_the_python_rule(tmp_path):
    con = get_connection(tmp_path / "clock.duckdb")
    try:
        con.execute(
            "CREATE TABLE orders (order_id VARCHAR, order_status VARCHAR, "
            "order_purchase_timestamp TIMESTAMP, order_delivered_customer_date TIMESTAMP)"
        )
        rows = [
            ("a", "shipped", datetime(2017, 12, 30), None),
            ("b", "delivered", datetime(2017, 12, 30), datetime(2017, 12, 31)),
            ("c", "delivered", datetime(2017, 12, 30), NOW),
            ("d", "canceled", datetime(2017, 12, 30), None),
            ("e", "shipped", datetime(2018, 1, 5), None),
            ("f", "delivered", datetime(2017, 12, 30), datetime(2018, 1, 3)),
        ]
        con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?)", rows)
        clock = PretendClock(NOW)
        assert in_flight_order_ids(con, clock) == ["a", "f"]
        assert count_in_flight(con, clock) == 2
        expected = [r[0] for r in rows if clock.is_in_flight(r[2], r[3], r[1])]
        assert in_flight_order_ids(con, clock) == sorted(expected)
    finally:
        con.close()


# Calls that read the real clock. A method called now() on our own clock is fine.
# Patterns that never involve the time module:
CLOCK_PATTERNS_BASE = [
    r"\bdatetime\s*\.\s*(now|utcnow|today)\s*\(",
    r"\bdate\s*\.\s*today\s*\(",
    r"\butcnow\b",
    r"(?i)\bcurrent_(timestamp|date|time)\b",
    r"(?<![.\w])now\s*\(\s*\)",
]
# Patterns about the time module. perf_counter (a stopwatch that never reads the date) is allowed
# ONLY in the two files below; time.time and time.monotonic are never allowed.
CLOCK_PATTERNS_TIME_ALWAYS = [r"\btime\s*\.\s*(time|monotonic)\s*\("]
CLOCK_PATTERNS_TIME_STRICT = [
    r"\btime\s*\.\s*perf_counter\s*\(",
    r"\bperf_counter\b",
    r"\bimport\s+time\b",
    r"\bfrom\s+time\s+import\b",
]
CLOCK_PATTERNS = CLOCK_PATTERNS_BASE + CLOCK_PATTERNS_TIME_ALWAYS + CLOCK_PATTERNS_TIME_STRICT
PERF_COUNTER_ALLOWED = {"scripts/benchmark_one_order.py", "tests/test_one_order_speed.py",
                        "scripts/run_golden_eval.py", "scripts/run_attack_eval.py", "scripts/run_text_to_sql_eval.py", "scripts/time_risk_table.py"}  # fmt: skip


def find_clock_offenders(text: str, allow_perf_counter: bool = False) -> list:
    """The patterns that match the text. With allow_perf_counter, a stopwatch is tolerated."""
    patterns = CLOCK_PATTERNS_BASE + CLOCK_PATTERNS_TIME_ALWAYS
    if not allow_perf_counter:
        patterns = patterns + CLOCK_PATTERNS_TIME_STRICT
    return [pattern for pattern in patterns if re.search(pattern, text)]


def _new_module_files():
    root = config.PROJECT_ROOT
    files = [root / "src" / "opsbrain" / "clock.py"]
    files += sorted((root / "src" / "opsbrain" / "olist").glob("*.py"))
    files += [root / "scripts" / "build_olist_silver.py"]
    files += [root / "scripts" / "report_split_candidates.py"]
    # Session 2.2: ontology, features, frames, baseline
    files += sorted((root / "src" / "opsbrain" / "ontology").glob("*.py"))
    files += sorted((root / "src" / "opsbrain" / "model").glob("*.py"))
    files += [root / "scripts" / "build_features.py", root / "scripts" / "run_baseline.py"]
    # Session 2.3
    files += [root / "scripts" / "fingerprint_features.py"]
    files += [root / "scripts" / "run_signal_diagnostics.py", root / "scripts" / "train_models.py"]
    # Session 2.3b
    files += [root / "scripts" / "train_models_v2.py"]
    files += [root / "scripts" / "fingerprint_model_outputs.py"]
    # Session 2.4
    files += [root / "scripts" / "run_ops_report.py", root / "scripts" / "explain_order.py"]
    files += [root / "scripts" / "benchmark_one_order.py"]
    files += [root / "tests" / "test_one_order_speed.py"]
    # everything else in src/ and scripts/ is scanned too (the clock rule is for all business code)
    files += sorted((root / "src").rglob("*.py")) + sorted((root / "scripts").glob("*.py"))
    return sorted(set(files))


def test_new_modules_never_read_the_real_clock():
    files = _new_module_files()
    assert len(files) >= 40, "the new modules are missing"
    offenders = []
    for path in files:
        rel = path.relative_to(config.PROJECT_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        for pattern in find_clock_offenders(text, allow_perf_counter=rel in PERF_COUNTER_ALLOWED):
            offenders.append((rel, pattern))
    assert offenders == []


def test_perf_counter_is_used_in_exactly_the_two_allowed_files():
    root = config.PROJECT_ROOT
    folders = [sorted((root / "src").rglob("*.py")), sorted((root / "scripts").glob("*.py")),
               sorted((root / "tests").glob("*.py"))]  # fmt: skip
    users = []
    for path in [p for folder in folders for p in folder]:
        if path.name == "test_clock.py":
            continue  # this file names the word in order to scan for it
        if "perf_counter" in path.read_text(encoding="utf-8"):
            users.append(path.relative_to(root).as_posix())
    assert set(users) == PERF_COUNTER_ALLOWED


def test_negative_control_the_scan_catches_planted_snippets(scratch):
    """Plant offending code in scratch files (data/tmp) and check the scan sees every one."""
    planted = {
        "now": "import datetime\nx = datetime.datetime.now()\n",
        "today": "from datetime import date\nx = date.today()\n",
        "utc": "from datetime import datetime\nx = datetime.utcnow()\n",
        "time_time": "import time\nx = time.time()\n",
        "perf": "import time\nx = time.perf_counter()\n",
        "perf_from": "from time import perf_counter\nx = perf_counter()\n",
    }
    for name, snippet in planted.items():
        path = scratch.path(name).with_suffix(".py")
        scratch.paths.append(path)  # the fixture deletes it afterwards
        path.write_text(snippet, encoding="utf-8")
        assert find_clock_offenders(path.read_text(encoding="utf-8")), name
    # perf_counter is caught in a non-allowed file, and tolerated only in an allowed one
    assert find_clock_offenders(planted["perf"]) != []
    assert find_clock_offenders(planted["perf"], allow_perf_counter=True) == []
    # but even an allowed file may not read the real date or use time.time
    assert find_clock_offenders(planted["time_time"], allow_perf_counter=True) != []
    assert find_clock_offenders(planted["now"], allow_perf_counter=True) != []
    # clean code passes
    assert find_clock_offenders("clock = PretendClock(now)\nvalue = clock.now()\n") == []
