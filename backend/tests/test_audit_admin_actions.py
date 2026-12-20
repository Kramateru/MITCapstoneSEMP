from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.models import AuditLog, Base, SystemLog
from backend.routes.admin_routes import log_admin_action
from backend.services.audit import (
    action_from_request,
    current_request_id,
    resolve_request_id,
    should_audit_request,
)


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_admin_action_reaches_audit_trail_with_before_after():
    db = _db()
    token = current_request_id.set("req-123")
    try:
        log_admin_action(db, "admin-1", "updated_user", "User", "u-9",
                         {"role": {"from": "trainee", "to": "trainer"}, "note": "x"})
    finally:
        current_request_id.reset(token)
    assert db.query(SystemLog).count() == 1
    entry = db.query(AuditLog).one()
    assert entry.action_type == "updated_user"
    assert entry.old_data == {"role": "trainee"}
    assert entry.new_data == {"role": "trainer", "note": "x"}
    assert entry.severity == "warning"
    assert entry.request_id == "req-123"


def _request(path, method="GET"):
    return SimpleNamespace(method=method, url=SimpleNamespace(path=path))


def test_audit_export_is_audited_but_other_audit_reads_are_not():
    assert should_audit_request(_request("/api/audit/export"))
    assert not should_audit_request(_request("/api/audit/logs"))
    assert action_from_request("GET", "/api/audit/export") == "audit_export"


def test_request_id_rejects_unsafe_header():
    assert resolve_request_id("abc-123") == "abc-123"
    assert resolve_request_id("bad id\n") != "bad id\n"
    assert len(resolve_request_id(None)) == 36
