"""``/admin/cleanup``: every synthesised tool, finished job and generated document goes; the native tools and the
running jobs stay. Rows are inserted directly and the handlers are called through ``routes.management``; the
documents folder is a temporary one instead of ``/app/documents``."""
from __future__ import annotations

import json

import pytest

from app.models import SynthesisJob, ToolRecord
from app.routes import management
from app.seed_native_tools import seed_native_tools
from app.services.synthesis_service import PREDEFINED_TOOL_NAMES
from app.synthesis import registry
from tests.samples import GOOD_GST, gst_spec


@pytest.fixture
def docs(tmp_path, monkeypatch):
    monkeypatch.setattr(management, "_DOCUMENTS_DIR", str(tmp_path))
    (tmp_path / "report.md").write_text("# generated", encoding="utf-8")
    (tmp_path / "letter.md").write_text("Dear …", encoding="utf-8")
    (tmp_path / "subfolder").mkdir()
    return tmp_path


def test_cleanup_keeps_the_native_tools_and_the_running_jobs(clean_db, docs):
    db = clean_db
    seed_native_tools(db)
    v1 = registry.create_version(db, gst_spec(), GOOD_GST, status="approved")
    registry.create_version(db, gst_spec(), GOOD_GST + "\n# v2\n", status="pending_approval")
    for jid, status in (("j-run", "running"), ("j-queued", "queued"), ("j-done", "approved"), ("j-bad", "failed")):
        db.add(SynthesisJob(id=jid, spec_hash=jid, name="apply_gst", status=status, spec_json=json.dumps({})))
    db.commit()

    counts = management.cleanup_counts(db=db)
    assert counts == {"tools": 1, "tool_versions": 2, "synthesis_jobs": 4, "documents": 2}

    out = management.cleanup(db=db)
    assert out == {"tools": 1, "tool_versions": 2, "synthesis_jobs": 2, "synthesis_jobs_kept_running": 2,
                   "documents": 2}
    left = {r.name for r in db.query(ToolRecord).all()}
    assert left == set(PREDEFINED_TOOL_NAMES)
    assert sorted(j.id for j in db.query(SynthesisJob).all()) == ["j-queued", "j-run"]
    assert [p.name for p in docs.iterdir()] == ["subfolder"]  # files only
    assert not __import__("os").path.exists(v1.module_path)
    assert management.cleanup_counts(db=db) == {"tools": 0, "tool_versions": 0, "synthesis_jobs": 2, "documents": 0}


def test_cleanup_reseeds_a_missing_native_tool(clean_db, docs):
    db = clean_db
    seed_native_tools(db)
    db.query(ToolRecord).filter(ToolRecord.name == "calculate").delete()
    db.commit()
    management.cleanup(db=db)
    calc = db.query(ToolRecord).filter(ToolRecord.name == "calculate").one()
    assert calc.status == "approved" and calc.is_active
