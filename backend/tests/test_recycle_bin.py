from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.models import AuditLog, Base, MCQCategory, MCQQuestion, User, UserRole
from backend.services import recycle_bin


@pytest.fixture()
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


def _user(db, email, role=UserRole.TRAINER):
    user = User(email=email, full_name=email.split("@")[0], password_hash="x", role=role, is_active=True)
    db.add(user)
    db.commit()
    return user


def _question(db, category, text, owner):
    q = MCQQuestion(
        category_id=category.id, question_text=text, option_a="a", option_b="b",
        option_c="c", option_d="d", correct_option="A", created_by=owner.id, is_active=True,
    )
    db.add(q)
    db.commit()
    return q


def test_deleted_user_is_listed_then_restored_with_audit_entries(db):
    admin = _user(db, "admin@example.test", UserRole.ADMIN)
    target = _user(db, "trainer@example.test")

    target.is_active = False
    recycle_bin.record_deletion(db, entity_type="user", record=target, user=admin)
    db.commit()

    items = recycle_bin.list_deleted(db)
    assert [(i["entity_type"], i["label"]) for i in items] == [("user", "trainer@example.test")]

    result = recycle_bin.restore_deleted(db, log_id=items[0]["id"], user=admin)
    assert result["status"] == "restored"
    db.refresh(target)
    assert target.is_active is True
    assert recycle_bin.list_deleted(db) == []
    actions = [log.action_type for log in db.query(AuditLog).order_by(AuditLog.timestamp).all()]
    assert actions == ["record_deleted", "record_restored"]


def test_items_older_than_retention_are_hidden_and_not_restorable(db):
    admin = _user(db, "admin@example.test", UserRole.ADMIN)
    target = _user(db, "old@example.test")
    target.is_active = False
    recycle_bin.record_deletion(db, entity_type="user", record=target, user=admin)
    db.commit()
    log = db.query(AuditLog).one()
    log.timestamp = datetime.utcnow() - timedelta(days=recycle_bin.RETENTION_DAYS + 1)
    db.commit()

    assert recycle_bin.list_deleted(db) == []
    with pytest.raises(recycle_bin.RestoreError):
        recycle_bin.restore_deleted(db, log_id=log.id, user=admin)


def test_restoring_mcq_category_brings_back_only_children_it_deactivated(db):
    trainer = _user(db, "trainer@example.test")
    category = MCQCategory(name="Billing", created_by=trainer.id, is_active=True)
    db.add(category)
    db.commit()
    live = _question(db, category, "kept", trainer)
    already_gone = _question(db, category, "deleted before", trainer)
    already_gone.is_active = False
    db.commit()

    category.is_active = False
    recycle_bin.record_deletion(
        db, entity_type="mcq_category", record=category, user=trainer,
        metadata={"question_ids": [live.id], "assessment_ids": []},
    )
    live.is_active = False
    db.commit()

    item = recycle_bin.list_deleted(db)[0]
    recycle_bin.restore_deleted(db, log_id=item["id"], user=trainer)
    db.refresh(live)
    db.refresh(already_gone)
    assert (category.is_active, live.is_active, already_gone.is_active) == (True, True, False)


def test_reactivated_record_drops_out_of_the_bin(db):
    admin = _user(db, "admin@example.test", UserRole.ADMIN)
    target = _user(db, "back@example.test")
    target.is_active = False
    recycle_bin.record_deletion(db, entity_type="user", record=target, user=admin)
    db.commit()
    target.is_active = True  # e.g. re-activated from User Management
    db.commit()
    assert recycle_bin.list_deleted(db) == []
