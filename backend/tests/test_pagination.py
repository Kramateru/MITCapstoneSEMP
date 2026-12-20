"""Paged list endpoints: bounded inputs, every row exactly once, no rows from other users."""

import asyncio
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.models import Base, Batch, PracticeSession, User, UserRole

SAME_TIME = datetime(2026, 1, 1, 12, 0, 0)


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _user(db, email, role, name="Same Name"):
    user = User(email=email, full_name=name, password_hash="x", role=role, is_active=True, created_at=SAME_TIME)
    db.add(user)
    db.commit()
    return user


def _page_through(fetch, page_size, key):
    seen, skip = [], 0
    while True:
        rows = fetch(skip, page_size)
        seen.extend(row[key] for row in rows)
        if len(rows) < page_size:
            return seen
        skip += page_size


def test_every_paged_route_bounds_skip_and_limit():
    from backend.main import app

    checked = []
    for route in app.routes:
        params = {p.name: p for p in getattr(getattr(route, "dependant", None), "query_params", [])}
        for name, lower_only in (("skip", True), ("limit", False), ("page_size", False)):
            if name not in params:
                continue
            meta = params[name].field_info.metadata
            assert any(getattr(m, "ge", None) is not None for m in meta), f"{route.path} {name} has no lower bound"
            if not lower_only:
                assert any(getattr(m, "le", None) is not None for m in meta), f"{route.path} {name} has no upper bound"
            checked.append(route.path)
    assert len(set(checked)) >= 12


def test_admin_users_pages_cover_every_tied_row_once(db):
    from backend.routes.admin_routes import list_users

    admin = _user(db, "admin@example.test", UserRole.ADMIN)
    for index in range(11):
        _user(db, f"t{index:02d}@example.test", UserRole.TRAINEE)

    def fetch(skip, limit):
        return asyncio.run(list_users(current_user=admin, db=db, role=None, search=None, is_active=None,
                                      skip=skip, limit=limit, sort_by="created_at", sort_order="desc"))["users"]

    ids = _page_through(fetch, 5, "id")
    assert len(ids) == 12 and len(set(ids)) == 12


def test_admin_users_rejects_non_admin(db):
    from backend.routes.admin_routes import verify_admin

    trainer = _user(db, "trainer@example.test", UserRole.TRAINER)
    with pytest.raises(HTTPException) as caught:
        verify_admin(current_user=trainer)
    assert caught.value.status_code == 403


def test_trainer_batches_pages_are_complete_and_owner_only(db):
    from backend.routes.trainer_routes import list_batches

    trainer = _user(db, "trainer@example.test", UserRole.TRAINER)
    other = _user(db, "other@example.test", UserRole.TRAINER)
    for _ in range(7):
        db.add(Batch(name="Same", created_by=trainer.id, created_at=SAME_TIME))
    db.add(Batch(name="Same", created_by=other.id, created_at=SAME_TIME))
    db.commit()

    def fetch(skip, limit):
        return asyncio.run(list_batches(current_user=trainer, db=db, skip=skip, limit=limit))["batches"]

    ids = _page_through(fetch, 3, "id")
    assert len(ids) == 7 and len(set(ids)) == 7
    owned = {b.id for b in db.query(Batch).filter(Batch.created_by == trainer.id)}
    assert set(ids) == owned


def test_trainee_sessions_pages_are_complete_and_own_only(db):
    from backend.routes.trainee_routes import list_dashboard_sessions

    trainee = _user(db, "trainee@example.test", UserRole.TRAINEE)
    other = _user(db, "other@example.test", UserRole.TRAINEE)
    for owner, count in ((trainee, 9), (other, 4)):
        for _ in range(count):
            db.add(PracticeSession(user_id=owner.id, scenario_id="s1", created_at=SAME_TIME))
    db.commit()

    def fetch(skip, limit):
        return asyncio.run(list_dashboard_sessions(current_user=trainee, db=db, skip=skip, limit=limit))["sessions"]

    ids = _page_through(fetch, 4, "id")
    assert len(ids) == 9 and len(set(ids)) == 9
    own = {s.id for s in db.query(PracticeSession).filter(PracticeSession.user_id == trainee.id)}
    assert set(ids) == own
