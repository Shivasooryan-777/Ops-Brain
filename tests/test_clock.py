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
CLOCK_PATTERNS = [
    r"\bdatetime\s*\.\s*(now|utcnow|today)\s*\(",
    r"\bdate\s*\.\s*today\s*\(",
    r"\butcnow\b",
    r"\btime\s*\.\s*(time|monotonic|perf_counter)\s*\(",
    r"(?i)\bcurrent_(timestamp|date|time)\b",
    r"(?<![.\w])now\s*\(\s*\)",
    r"\bimport\s+time\b",
]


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
    return files


def test_new_modules_never_read_the_real_clock():
    files = _new_module_files()
    assert len(files) >= 40, "the new modules are missing"
    offenders = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        for pattern in CLOCK_PATTERNS:
            if re.search(pattern, text):
                offenders.append((path.name, pattern))
    assert offenders == []
