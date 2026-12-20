"""ETag / 304 for the polled assessment workspace: matches, misses, per-user tags, no table."""

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.services import workspace_version as wv


class FakeRequest:
    def __init__(self, if_none_match=None):
        self.headers = {"if-none-match": if_none_match} if if_none_match else {}


class FakeUser:
    def __init__(self, user_id, role="TRAINER"):
        self.id, self.role = user_id, role


@pytest.fixture
def db():
    wv._missing_since = None
    session = sessionmaker(bind=create_engine("sqlite:///:memory:"))()
    yield session
    session.close()
    wv._missing_since = None


def _with_version_table(db, version=1):
    db.execute(text("create table cache_versions (scope text primary key, version integer not null)"))
    db.execute(text("insert into cache_versions values ('assessment_workspace', :v)"), {"v": version})
    db.commit()


def _respond(db, user, if_none_match=None):
    calls = []

    def build():
        calls.append(1)
        return {"categories": [], "for": user.id}

    return wv.conditional_workspace_response(FakeRequest(if_none_match), db, user, build), len(calls)


def test_without_the_version_table_every_response_is_built(db):
    body, builds = _respond(db, FakeUser("u1"))
    assert body == {"categories": [], "for": "u1"} and builds == 1
    assert wv._missing_since is not None  # remembered, so the next poll skips the failing query


def test_matching_tag_gets_304_without_building(db):
    _with_version_table(db)
    first, _ = _respond(db, FakeUser("u1"))
    etag = first.headers["etag"]
    assert first.status_code == 200 and first.headers["cache-control"] == "private, no-cache"

    second, builds = _respond(db, FakeUser("u1"), etag)
    assert second.status_code == 304 and builds == 0
    assert second.headers["etag"] == etag


def test_a_write_moves_the_version_and_the_next_poll_rebuilds(db):
    _with_version_table(db)
    etag = _respond(db, FakeUser("u1"))[0].headers["etag"]
    db.execute(text("update cache_versions set version = version + 1"))
    db.commit()
    response, builds = _respond(db, FakeUser("u1"), etag)
    assert response.status_code == 200 and builds == 1
    assert response.headers["etag"] != etag


def test_another_users_tag_never_matches(db):
    _with_version_table(db)
    etag = _respond(db, FakeUser("u1"))[0].headers["etag"]
    response, builds = _respond(db, FakeUser("u2"), etag)
    assert response.status_code == 200 and builds == 1
    assert _respond(db, FakeUser("u1", role="ADMIN"), etag)[0].status_code == 200  # role is part of the tag


def test_tag_lists_and_stale_tags(db):
    _with_version_table(db, version=7)
    etag = _respond(db, FakeUser("u1"))[0].headers["etag"]
    assert _respond(db, FakeUser("u1"), f'W/"old", {etag}')[0].status_code == 304
    assert _respond(db, FakeUser("u1"), 'W/"ws6-0000"')[0].status_code == 200
