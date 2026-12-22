from __future__ import annotations

from autoburn import demo


def test_demo_scenarios_all_pass(settings, capsys):
    code = demo.run(settings, verbose=False)
    assert code == 0
    report = (settings.data_dir / "demo" / "report.md").read_text(encoding="utf-8")
    assert "FAIL" not in report
    assert report.count("PASS") >= 15
    # Reset is visible: the demo clock is virtual and the 5-hour window reset.
    from autoburn.db import DB

    db = DB(settings.db_path)
    snapshot = db.one(
        "SELECT s.* FROM usage_snapshots s JOIN windows w ON w.id=s.window_id "
        "WHERE w.kind='5h' ORDER BY s.id DESC LIMIT 1"
    )
    assert snapshot is not None
    assert float(snapshot["used"]) < 20.0


def test_demo_advance_moves_virtual_clock(settings):
    demo.setup(settings)
    before = demo.Clock(demo._db(settings), 1.0).now()
    demo.advance(settings, 90)
    after = demo.Clock(demo._db(settings), 1.0).now()
    assert (after - before).total_seconds() >= 90 * 60
