"""Every captured lead is also stored on this server (leads.db), whether or not the Google Sheet
write works: the admin dashboard reads that copy, and it is the safety net when the Sheet fails."""
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("SARVAM_API_KEY", "test")
import leads as L  # noqa: E402


def _rows(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("SELECT name, phone, in_sheet FROM leads ORDER BY id").fetchall()
    finally:
        con.close()


class _Sheet:
    def __init__(self, fail=False):
        self.fail, self.rows = fail, []

    def append_row(self, row):
        if self.fail:
            raise RuntimeError("quota")
        self.rows.append(row)


def test_lead_is_stored_locally_and_marked_when_the_sheet_takes_it(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_LEADS_DB", tmp_path / "leads.db")
    sheet = _Sheet()
    monkeypatch.setattr(L, "_get_worksheet", lambda: sheet)
    assert L.save_lead("Ravi", "9876543210", preferred_course="B.E. CSE") is True
    assert _rows(tmp_path / "leads.db") == [("Ravi", "9876543210", 1)]
    assert len(sheet.rows) == 1


def test_lead_is_kept_when_the_sheet_write_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_LEADS_DB", tmp_path / "leads.db")
    monkeypatch.setattr(L, "_get_worksheet", lambda: _Sheet(fail=True))
    assert L.save_lead("Priya", "9123456780") is False
    assert _rows(tmp_path / "leads.db") == [("Priya", "9123456780", 0)]


def test_lead_is_kept_when_no_sheet_is_set_up(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_LEADS_DB", tmp_path / "leads.db")
    monkeypatch.setattr(L, "_get_worksheet", lambda: None)
    assert L.save_lead("Anu", "9000000001") is False
    assert _rows(tmp_path / "leads.db") == [("Anu", "9000000001", 0)]


def test_a_broken_local_database_never_stops_the_sheet_write(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "_LEADS_DB", tmp_path / "no" / "such" / "dir" / "x.db")
    monkeypatch.setattr(L.Path, "mkdir", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only disk")))
    sheet = _Sheet()
    monkeypatch.setattr(L, "_get_worksheet", lambda: sheet)
    assert L.save_lead("Ravi", "9876543210") is True and len(sheet.rows) == 1
