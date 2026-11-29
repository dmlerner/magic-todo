import json
import os
import sqlite3

import pytest
from fastapi.testclient import TestClient

from magictodo import outbox, server
from magictodo.store import Store


def test_outbox_lists_send_refusal_page_and_ticket(tmp_path, monkeypatch):
    monkeypatch.setenv("MAGICTODO_OUTBOX_NO_GMAIL", "1")
    monkeypatch.setenv("HOME", str(tmp_path))
    g, w = tmp_path / "guard.jsonl", tmp_path / "pages.jsonl"
    monkeypatch.setenv("MAGICTODO_GMAIL_LOG", str(g))
    monkeypatch.setenv("MAGICTODO_WEBDRIVE_LOG", str(w))
    monkeypatch.setenv("MAGICTODO_FAX_LOG", str(tmp_path / "faxes.jsonl"))
    now = outbox.dt.datetime.now().astimezone()
    t = now.strftime("%Y-%m-%dT%H:%M:%S")
    g.write_text("\n".join(json.dumps(e) for e in [
        {"time": t, "job": "zz-out", "action": "sent", "to": ["you@example.com"], "subject": "ZZ hello", "reason": "", "id": "abc"},
        {"time": t, "job": "zz-out", "action": "refused", "to": ["x@y.com"], "subject": "ZZ no", "reason": "loop cap", "id": ""},
    ]) + "\n")
    w.write_text(json.dumps({"time": t, "job": "zz-out", "cmd": "goto", "url": "www.chase.com/x", "money": True,
                             "allowed": False, "reason": "not in sites"}) + "\n")
    proj = tmp_path / "proj"
    (proj / ".pebble").mkdir(parents=True)
    (proj / ".pebble/issues.jsonl").write_text(json.dumps({"id": "ZZ-1", "title": "Ask Alex: ZZ", "createdAt": now.isoformat()}) + "\n")
    (tmp_path / "faxes.jsonl").write_text(json.dumps({"time": t, "job": "zz-out", "to": "5551234567", "file": "x"}) + "\n")
    store = Store(tmp_path / "data")
    from magictodo import jobs
    jobs.add(store, "zz-out", cwd=str(proj), purpose="test")
    jobs.report(store, "zz-out", "done", summary="ok")
    app = server.create_app(tmp_path / "data", cfg=tmp_path / "cfg", state=tmp_path / "state", web=tmp_path)
    token = (tmp_path / "cfg" / "token").read_text().strip()
    r = TestClient(app).get("/api/outbox", headers={"Authorization": f"Bearer {token}"})
    es = r.json()["entries"]
    kinds = sorted((e["kind"], e["job"]) for e in es)
    assert ("mail", "zz-out") in kinds and ("refused", "zz-out") in kinds and ("fax", "zz-out") in kinds
    assert sum(k == "refused" for k, _ in kinds) == 2          # the refused mail and the refused page
    assert ("ticket", "zz-out") in kinds
