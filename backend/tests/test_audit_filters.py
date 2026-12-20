from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.models import AuditLog, Base
from backend.routes.audit_routes import _filtered_query


def _session_with_logs():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add_all([
        AuditLog(action_type="view", status="success"),
        AuditLog(action_type="view", status="failed"),
        AuditLog(action_type="update", status="success"),
        AuditLog(action_type="login", status="failed"),
    ])
    db.commit()
    return db


def test_hide_views_drops_only_successful_views():
    db = _session_with_logs()
    kept = {(log.action_type, log.status) for log in _filtered_query(db, hide_views=True).all()}
    assert kept == {("view", "failed"), ("update", "success"), ("login", "failed")}


def test_views_shown_by_default():
    db = _session_with_logs()
    assert _filtered_query(db).count() == 4


def _page(db, page, **filters):
    import asyncio
    from types import SimpleNamespace
    from backend.routes.audit_routes import list_audit_logs

    defaults = dict(search=None, role=None, module=None, action_type=None, severity=None, status=None,
                    batch_id=None, trainee_id=None, trainer_id=None, endpoint=None, request_id=None,
                    start_date=None, end_date=None, hide_views=False, sort="newest")
    defaults.update(filters)
    return asyncio.run(list_audit_logs(**defaults, page=page, page_size=2, db=db,
                                       current_user=SimpleNamespace(id="admin")))


def test_pages_with_equal_timestamps_cover_every_row_once():
    from datetime import datetime

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    same_time = datetime(2026, 1, 1)
    db.add_all([AuditLog(action_type="update", status="success", timestamp=same_time) for _ in range(5)])
    db.commit()

    pages = [_page(db, n) for n in (1, 2, 3)]
    ids = [log["id"] for p in pages for log in p["logs"]]
    assert len(ids) == len(set(ids)) == 5
    assert pages[0]["total_pages"] == 3 and len(pages[2]["logs"]) == 1  # last page is partial
    assert _page(db, 1, action_type="login")["total"] == 0  # filter change resets the count
