"""Recently deleted items: soft-deleted records an admin can restore for 30 days.

Deletes only flip `is_active` to False. The audit trail row written with the delete
(action_type "record_deleted") is the recycle bin entry, so no extra table is needed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, Optional

from fastapi import Request
from sqlalchemy.orm import Session

from ..models import (
    AssessmentCategory,
    AuditLog,
    LineOfBusiness,
    MCQAssessment,
    MCQCategory,
    MCQQuestion,
    MicrolearningModule,
    MicrolearningTopicCategory,
    ScenarioVariation,
    User,
)
from .audit import create_audit_log

RETENTION_DAYS = 30
DELETED_ACTION = "record_deleted"
RESTORED_ACTION = "record_restored"
PURGED_ACTION = "record_purged"


def _restore_mcq_category_children(db: Session, record: Any, metadata: dict) -> None:
    question_ids = metadata.get("question_ids") or []
    assessment_ids = metadata.get("assessment_ids") or []
    if question_ids:
        db.query(MCQQuestion).filter(MCQQuestion.id.in_(question_ids)).update(
            {MCQQuestion.is_active: True}, synchronize_session=False
        )
    if assessment_ids:
        db.query(MCQAssessment).filter(MCQAssessment.id.in_(assessment_ids)).update(
            {MCQAssessment.is_active: True}, synchronize_session=False
        )


def _restore_mcq_question(db: Session, record: Any, metadata: dict) -> None:
    # The delete removed the question from its category's selection; put it back.
    category = db.query(MCQCategory).filter(MCQCategory.id == record.category_id).first()
    if category:
        selected = list(category.selected_question_ids or [])
        if record.id not in selected:
            category.selected_question_ids = selected + [record.id]


# entity_type -> (model, label attribute, extra restore step)
ENTITY_TYPES: dict[str, tuple[Any, str, Optional[Callable[[Session, Any, dict], None]]]] = {
    "user": (User, "email", None),
    "microlearning_module": (MicrolearningModule, "title", None),
    "microlearning_topic_category": (MicrolearningTopicCategory, "name", None),
    "assessment_category": (AssessmentCategory, "name", None),
    "lob": (LineOfBusiness, "name", None),
    "mcq_category": (MCQCategory, "name", _restore_mcq_category_children),
    "mcq_question": (MCQQuestion, "question_text", _restore_mcq_question),
    "mcq_assessment": (MCQAssessment, "title", None),
    "scenario_variation": (ScenarioVariation, "actor_name", None),
}


def _label(record: Any, attr: str) -> str:
    return str(getattr(record, attr, None) or getattr(record, "id", ""))[:200]


def record_deletion(
    db: Session,
    *,
    entity_type: str,
    record: Any,
    user: Any,
    request: Optional[Request] = None,
    metadata: Optional[dict] = None,
) -> None:
    """Add the recycle bin entry to the caller's transaction; the caller commits."""
    _, label_attr, _ = ENTITY_TYPES[entity_type]
    label = _label(record, label_attr)
    create_audit_log(
        db,
        user=user,
        request=request,
        action_type=DELETED_ACTION,
        module_name="Recently Deleted",
        entity_type=entity_type,
        entity_id=str(record.id),
        description=f"Deleted {entity_type.replace('_', ' ')} {label}. Restorable for {RETENTION_DAYS} days.",
        old_data={"is_active": True},
        new_data={"is_active": False},
        severity="warning",
        metadata={"label": label, **(metadata or {})},
    )


def _latest_deletions(db: Session, *, since: Optional[datetime] = None, before: Optional[datetime] = None):
    query = db.query(AuditLog).filter(AuditLog.action_type == DELETED_ACTION)
    if since is not None:
        query = query.filter(AuditLog.timestamp >= since)
    if before is not None:
        query = query.filter(AuditLog.timestamp < before)
    seen: set[tuple[str, str]] = set()
    for log in query.order_by(AuditLog.timestamp.desc()).all():
        key = (log.entity_type, log.entity_id)
        if key in seen or log.entity_type not in ENTITY_TYPES:
            continue
        seen.add(key)
        model = ENTITY_TYPES[log.entity_type][0]
        record = db.query(model).filter(model.id == log.entity_id).first()
        # Restored (or edited back to active) items are no longer in the bin.
        if record is None or getattr(record, "is_active", True):
            continue
        yield log, record


def list_deleted(db: Session, *, now: Optional[datetime] = None) -> list[dict]:
    now = now or datetime.utcnow()
    items = []
    for log, record in _latest_deletions(db, since=now - timedelta(days=RETENTION_DAYS)):
        metadata = log.metadata_json or {}
        items.append(
            {
                "id": log.id,
                "entity_type": log.entity_type,
                "entity_id": log.entity_id,
                "label": metadata.get("label") or log.entity_id,
                "deleted_by": log.user_name or log.user_email,
                "deleted_at": log.timestamp.isoformat() if log.timestamp else None,
                "expires_at": (log.timestamp + timedelta(days=RETENTION_DAYS)).isoformat()
                if log.timestamp
                else None,
            }
        )
    return items


class RestoreError(LookupError):
    pass


def restore_deleted(db: Session, *, log_id: str, user: Any, request: Optional[Request] = None) -> dict:
    now = datetime.utcnow()
    log = db.query(AuditLog).filter(AuditLog.id == log_id, AuditLog.action_type == DELETED_ACTION).first()
    if log is None or log.entity_type not in ENTITY_TYPES:
        raise RestoreError("Deleted item not found")
    if log.timestamp and log.timestamp < now - timedelta(days=RETENTION_DAYS):
        raise RestoreError(f"This item was deleted more than {RETENTION_DAYS} days ago and can no longer be restored")
    model, label_attr, extra = ENTITY_TYPES[log.entity_type]
    record = db.query(model).filter(model.id == log.entity_id).first()
    if record is None or getattr(record, "is_active", True):
        raise RestoreError("Deleted item not found")

    record.is_active = True
    if hasattr(record, "updated_at"):
        record.updated_at = now
    if extra:
        extra(db, record, log.metadata_json or {})
    label = _label(record, label_attr)
    create_audit_log(
        db,
        user=user,
        request=request,
        action_type=RESTORED_ACTION,
        module_name="Recently Deleted",
        entity_type=log.entity_type,
        entity_id=log.entity_id,
        description=f"Restored {log.entity_type.replace('_', ' ')} {label}.",
        old_data={"is_active": False},
        new_data={"is_active": True},
        metadata={"label": label, "deletion_log_id": log.id},
    )
    db.commit()
    return {"status": "restored", "entity_type": log.entity_type, "entity_id": log.entity_id, "label": label}


def purge_expired(db: Session, *, user: Any, request: Optional[Request] = None, supabase_client: Any = None) -> dict:
    """Permanently remove expired microlearning modules; other types stay deactivated, as before.

    shortcut: only modules have a safe dependency-aware hard delete, add others when they get one.
    """
    from .microlearning_delete import delete_microlearning_module_and_dependencies

    cutoff = datetime.utcnow() - timedelta(days=RETENTION_DAYS)
    purged = []
    for log, record in list(_latest_deletions(db, before=cutoff)):
        if log.entity_type != "microlearning_module":
            continue
        # A newer deletion inside the window means it is still restorable.
        newer = (
            db.query(AuditLog.id)
            .filter(
                AuditLog.action_type == DELETED_ACTION,
                AuditLog.entity_type == log.entity_type,
                AuditLog.entity_id == log.entity_id,
                AuditLog.timestamp >= cutoff,
            )
            .first()
        )
        if newer:
            continue
        label = _label(record, "title")
        delete_microlearning_module_and_dependencies(db, module=record, supabase_client=supabase_client)
        create_audit_log(
            db,
            user=user,
            request=request,
            action_type=PURGED_ACTION,
            module_name="Recently Deleted",
            entity_type=log.entity_type,
            entity_id=log.entity_id,
            description=f"Permanently removed microlearning module {label} after {RETENTION_DAYS} days.",
            severity="warning",
            metadata={"label": label},
        )
        db.commit()
        purged.append({"entity_type": log.entity_type, "entity_id": log.entity_id, "label": label})
    return {"status": "purged", "purged": purged}
