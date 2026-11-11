"""The profile report is written, labelled preliminary, and has no run date."""

from pathlib import Path

from opsbrain import config
from opsbrain.ingest.bronze import load_bronze
from opsbrain.ingest.profile import write_report


def test_report_written_without_date():
    load_bronze()
    path = write_report()
    first = Path(path).read_text(encoding="utf-8")
    assert (config.REPORTS_DIR / "data_profile.md").exists()
    assert "PRELIMINARY PROFILE" in first
    assert "generated on" not in first.lower()
    # Running again must give the identical text: proves nothing in it depends on the clock.
    write_report()
    assert Path(path).read_text(encoding="utf-8") == first
