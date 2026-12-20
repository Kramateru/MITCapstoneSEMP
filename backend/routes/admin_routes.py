"""
Admin Portal Routes
Handles assessment categories, KPI configuration, and user management
"""

import csv
import io
import logging
import os
from datetime import datetime
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import func, or_, text
from sqlalchemy.orm import Session

from .. import auth_utils
from ..database import get_db
from ..default_credentials import ADMIN_PASSWORD, DEFAULT_TRAINEE_PASSWORD, TRAINER_PASSWORD
from ..models import (
    AssessmentCategory,
    Batch,
    FeedbackType,
    KPIConfiguration,
    LineOfBusiness,
    PracticeSession,
    Scenario,
    SystemLog,
    User,
    UserRole,
    batch_user_association,
)
from ..services.lob_catalog import list_active_lobs, rename_lob_references, serialize_lobs
from ..services.supabase_auth_service import SupabaseUserSyncError, sync_user_to_supabase_auth
from ..services.audit import create_audit_log
from ..services import recycle_bin
from ..services.recycle_bin import record_deletion
from ..supabase_client import get_supabase_client

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"])
DEFAULT_ADMIN_PASSWORD = ADMIN_PASSWORD
DEFAULT_TRAINER_PASSWORD = TRAINER_PASSWORD
ALL_LOB_ACCESS_LABEL = "All LOBs"
MIN_FULL_NAME_LENGTH = 2
MAX_FULL_NAME_LENGTH = 100
ADMIN_USER_SORT_COLUMNS = {
    "name": User.full_name,
    "email": User.email,
    "role": User.role,
    "created_at": User.created_at,
    "last_login": User.last_login,
    "status": User.is_active,
}


# ==================== Pydantic Models ====================


class AssessmentCategoryCreate(BaseModel):
    name: str
    category_type: FeedbackType
    description: Optional[str] = None
    min_score: float = 0.0
    max_score: float = 100.0
    passing_threshold: float = 70.0
    scoring_rules: Optional[dict] = None
    weight: float = 1.0


class AssessmentCategoryUpdate(BaseModel):
    name: Optional[str] = None
    category_type: Optional[FeedbackType] = None
    description: Optional[str] = None
    min_score: Optional[float] = None
    max_score: Optional[float] = None
    passing_threshold: Optional[float] = None
    scoring_rules: Optional[dict] = None
    weight: Optional[float] = None


class KPIConfigUpdate(BaseModel):
    accuracy_weight: Optional[float] = None
    fluency_weight: Optional[float] = None
    clarity_weight: Optional[float] = None
    keyword_adherence_weight: Optional[float] = None
    soft_skills_weight: Optional[float] = None
    npl_confidence_threshold: Optional[float] = None
    background_noise_sensitivity: Optional[str] = None
    min_response_duration: Optional[int] = None
    max_response_duration: Optional[int] = None
    passing_score: Optional[float] = None


class UserCreate(BaseModel):
    email: str
    full_name: str
    role: UserRole
    password: Optional[str] = None
    lob: Optional[str] = None
    department: Optional[str] = None
    language_dialect: str = "en-US"


class AdminUserUpdate(BaseModel):
    full_name: Optional[str] = None
    role: Optional[UserRole] = None
    is_active: Optional[bool] = None
    department: Optional[str] = None
    language_dialect: Optional[str] = None


class LineOfBusinessCreate(BaseModel):
    name: str
    description: Optional[str] = None


class LineOfBusinessUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None


# ==================== Helper Functions ====================


def verify_admin(
    current_user: User = Depends(auth_utils.get_current_user),
) -> User:
    # Dependency used only for authorization checks; response_model isn't generated
    """Verify that current user is admin"""
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(status_code=403, detail="Admin access required")
    return current_user


def log_admin_action(
    db: Session,
    admin_id: str,
    action: str,
    entity_type: str,
    entity_id: str,
    changes: dict = None,
):
    """Log admin action to SystemLog and to the Audit Trail (AuditLog)."""
    log = SystemLog(
        admin_id=admin_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        changes=changes,
    )
    db.add(log)
    try:
        # {"field": {"from": a, "to": b}} becomes Before/After; any other shape is "after" only.
        old_data: dict = {}
        new_data: dict = {}
        for key, value in (changes or {}).items():
            if isinstance(value, dict) and set(value) == {"from", "to"}:
                old_data[key] = value["from"]
                new_data[key] = value["to"]
            else:
                new_data[key] = value
        risky = action.startswith(("deleted", "deactivated")) or "role" in (changes or {})
        create_audit_log(
            db,
            user=db.get(User, admin_id),
            action_type=action,
            module_name="Administration",
            entity_type=entity_type,
            entity_id=str(entity_id) if entity_id is not None else None,
            description=f"{action.replace('_', ' ').capitalize()} ({entity_type})",
            old_data=old_data,
            new_data=new_data,
            severity="warning" if risky else "info",
        )
    except Exception:
        logger.exception("Unable to add audit-trail entry for admin action %s", action)
    db.commit()


def _normalize_email(email: str) -> str:
    return email.strip().lower()


def _validate_password_or_raise(password: Optional[str], *, field_name: str = "Password") -> str:
    try:
        return auth_utils.validate_password_length(password, field_name=field_name)
    except auth_utils.PasswordValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validate_full_name_or_raise(value: Optional[str]) -> str:
    full_name = (value or "").strip()
    if len(full_name) < MIN_FULL_NAME_LENGTH:
        raise HTTPException(status_code=400, detail="Full name must be at least 2 characters.")
    if len(full_name) > MAX_FULL_NAME_LENGTH:
        raise HTTPException(status_code=400, detail="Full name must be 100 characters or fewer.")
    return full_name


def _serialize_admin_user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role.value if isinstance(user.role, UserRole) else str(user.role),
        "lob": user.lob,
        "department": user.department,
        "language_dialect": user.language_dialect,
        "profile_image_url": user.profile_image_url,
        "is_active": bool(user.is_active),
        "created_at": user.created_at,
        "updated_at": user.updated_at,
        "last_login": user.last_login,
    }


def _ensure_lob(db: Session, *, name: str, description: Optional[str]):
    lob = db.query(LineOfBusiness).filter(func.lower(LineOfBusiness.name) == name.lower()).first()
    created = lob is None

    if not lob:
        lob = LineOfBusiness(name=name, description=description)
        db.add(lob)
    else:
        lob.description = description
        lob.is_active = True

    db.flush()
    return lob, created


def _serialize_assessment_category(category: AssessmentCategory) -> dict:
    return {
        "id": category.id,
        "name": category.name,
        "category_type": category.category_type,
        "description": category.description,
        "min_score": category.min_score,
        "max_score": category.max_score,
        "passing_threshold": category.passing_threshold,
        "scoring_rules": category.scoring_rules,
        "weight": category.weight,
        "is_active": category.is_active,
        "created_by": category.created_by,
        "created_at": category.created_at,
        "updated_at": category.updated_at,
    }


def _format_system_log_action(action: Optional[str]) -> str:
    normalized = (action or "").replace("_", " ").strip()
    return normalized.title() if normalized else "Updated Record"


# ==================== Assessment Category Management ====================


@router.post("/assessment-categories", response_model=dict)
async def create_assessment_category(
    category: AssessmentCategoryCreate,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Create a new assessment category"""
    new_category = AssessmentCategory(
        name=category.name,
        category_type=category.category_type,
        description=category.description,
        min_score=category.min_score,
        max_score=category.max_score,
        passing_threshold=category.passing_threshold,
        scoring_rules=category.scoring_rules,
        weight=category.weight,
        created_by=current_user.id,
    )

    db.add(new_category)
    db.commit()

    log_admin_action(
        db,
        current_user.id,
        "created_assessment_category",
        "AssessmentCategory",
        new_category.id,
        {"name": category.name},
    )

    return {
        "id": new_category.id,
        "name": new_category.name,
        "category_type": new_category.category_type,
        "category": _serialize_assessment_category(new_category),
        "status": "created",
    }


@router.get("/assessment-categories")
async def list_assessment_categories(
    current_user: Any = Depends(verify_admin), db: Session = Depends(get_db)
):
    """List all assessment categories"""
    categories = (
        db.query(AssessmentCategory).filter(AssessmentCategory.is_active == True).all()
    )

    return {
        "count": len(categories),
        "categories": [_serialize_assessment_category(category) for category in categories],
    }


@router.put("/assessment-categories/{category_id}")
async def update_assessment_category(
    category_id: str,
    category_update: AssessmentCategoryUpdate,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Update an assessment category"""
    category = (
        db.query(AssessmentCategory)
        .filter(
            AssessmentCategory.id == category_id,
            AssessmentCategory.is_active == True,
        )
        .first()
    )

    if not category:
        raise HTTPException(status_code=404, detail="Assessment category not found")

    changes = {}
    update_data = category_update.model_dump(exclude_unset=True)

    for field, value in update_data.items():
        previous_value = getattr(category, field)
        if previous_value != value:
            setattr(category, field, value)
            changes[field] = {"old": previous_value, "new": value}

    if not changes:
        return {"status": "unchanged", "category": _serialize_assessment_category(category)}

    category.updated_at = datetime.utcnow()
    db.commit()
    db.refresh(category)

    log_admin_action(
        db,
        current_user.id,
        "updated_assessment_category",
        "AssessmentCategory",
        category.id,
        changes,
    )

    return {"status": "updated", "category": _serialize_assessment_category(category)}


@router.delete("/assessment-categories/{category_id}")
async def delete_assessment_category(
    category_id: str,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Deactivate an assessment category"""
    category = (
        db.query(AssessmentCategory)
        .filter(
            AssessmentCategory.id == category_id,
            AssessmentCategory.is_active == True,
        )
        .first()
    )

    if not category:
        raise HTTPException(status_code=404, detail="Assessment category not found")

    category.is_active = False
    category.updated_at = datetime.utcnow()
    record_deletion(db, entity_type="assessment_category", record=category, user=current_user)
    db.commit()

    log_admin_action(
        db,
        current_user.id,
        "deleted_assessment_category",
        "AssessmentCategory",
        category.id,
        {"name": category.name},
    )

    return {"status": "deleted", "category_id": category.id}

# ==================== KPI Configuration ====================


@router.get("/kpi-config")
async def get_kpi_config(
    current_user: Any = Depends(verify_admin), db: Session = Depends(get_db)
):
    """Get current KPI configuration"""
    config = db.query(KPIConfiguration).first()

    if not config:
        # Create default config if doesn't exist
        config = KPIConfiguration()
        db.add(config)
        db.commit()

    return {
        "id": config.id,
        "accuracy_weight": config.accuracy_weight,
        "fluency_weight": config.fluency_weight,
        "clarity_weight": config.clarity_weight,
        "keyword_adherence_weight": config.keyword_adherence_weight,
        "soft_skills_weight": config.soft_skills_weight,
        "npl_confidence_threshold": config.npl_confidence_threshold,
        "background_noise_sensitivity": config.background_noise_sensitivity,
        "min_response_duration": config.min_response_duration,
        "max_response_duration": config.max_response_duration,
        "passing_score": config.passing_score,
    }


@router.put("/kpi-config")
async def update_kpi_config(
    config_update: KPIConfigUpdate,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Update KPI configuration (The "Brain")"""
    config = db.query(KPIConfiguration).first()

    if not config:
        config = KPIConfiguration()
        db.add(config)

    changes = {}

    # Update weights
    if config_update.accuracy_weight is not None:
        changes["accuracy_weight"] = {
            "old": config.accuracy_weight,
            "new": config_update.accuracy_weight,
        }
        config.accuracy_weight = config_update.accuracy_weight

    if config_update.fluency_weight is not None:
        changes["fluency_weight"] = {
            "old": config.fluency_weight,
            "new": config_update.fluency_weight,
        }
        config.fluency_weight = config_update.fluency_weight

    if config_update.clarity_weight is not None:
        changes["clarity_weight"] = {
            "old": config.clarity_weight,
            "new": config_update.clarity_weight,
        }
        config.clarity_weight = config_update.clarity_weight

    if config_update.keyword_adherence_weight is not None:
        changes["keyword_adherence_weight"] = {
            "old": config.keyword_adherence_weight,
            "new": config_update.keyword_adherence_weight,
        }
        config.keyword_adherence_weight = config_update.keyword_adherence_weight

    if config_update.soft_skills_weight is not None:
        changes["soft_skills_weight"] = {
            "old": config.soft_skills_weight,
            "new": config_update.soft_skills_weight,
        }
        config.soft_skills_weight = config_update.soft_skills_weight

    # Update ASR settings
    if config_update.npl_confidence_threshold is not None:
        changes["npl_confidence_threshold"] = {
            "old": config.npl_confidence_threshold,
            "new": config_update.npl_confidence_threshold,
        }
        config.npl_confidence_threshold = config_update.npl_confidence_threshold

    if config_update.background_noise_sensitivity is not None:
        changes["background_noise_sensitivity"] = {
            "old": config.background_noise_sensitivity,
            "new": config_update.background_noise_sensitivity,
        }
        config.background_noise_sensitivity = config_update.background_noise_sensitivity

    if config_update.min_response_duration is not None:
        config.min_response_duration = config_update.min_response_duration

    if config_update.max_response_duration is not None:
        config.max_response_duration = config_update.max_response_duration

    if config_update.passing_score is not None:
        changes["passing_score"] = {
            "old": config.passing_score,
            "new": config_update.passing_score,
        }
        config.passing_score = config_update.passing_score

    config.updated_at = datetime.utcnow()
    db.commit()

    log_admin_action(
        db,
        current_user.id,
        "updated_kpi_config",
        "KPIConfiguration",
        config.id,
        changes,
    )

    return {"status": "updated", "message": "KPI configuration updated successfully"}


# ==================== User Management ====================


@router.post("/users", response_model=dict)
async def create_user(
    user_data: UserCreate,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Create a new user (admin can create any role)"""
    if user_data.role not in {UserRole.ADMIN, UserRole.TRAINER}:
        raise HTTPException(
            status_code=400,
            detail="Admin user management only creates Admin or Trainer accounts.",
        )

    # Check if email exists
    normalized_email = _normalize_email(user_data.email)
    existing_user = db.query(User).filter(func.lower(User.email) == normalized_email).first()
    if existing_user:
        raise HTTPException(status_code=400, detail="Email already exists")

    default_passwords = {
        UserRole.ADMIN: DEFAULT_ADMIN_PASSWORD,
        UserRole.TRAINER: DEFAULT_TRAINER_PASSWORD,
    }
    temporary_password = _validate_password_or_raise(
        user_data.password or default_passwords[user_data.role]
    )

    new_user = User(
        email=normalized_email,
        full_name=_validate_full_name_or_raise(user_data.full_name),
        password_hash=auth_utils.hash_password(temporary_password),
        role=user_data.role,
        lob=ALL_LOB_ACCESS_LABEL,
        department=None,
        language_dialect=user_data.language_dialect,
    )

    db.add(new_user)
    db.flush()

    try:
        sync_user_to_supabase_auth(db, new_user, update_password=True)
    except SupabaseUserSyncError as exc:
        db.rollback()
        raise HTTPException(
            status_code=503,
            detail=str(exc),
        ) from exc

    db.commit()

    log_admin_action(
        db,
        current_user.id,
        "created_user",
        "User",
        new_user.id,
        {"email": normalized_email, "role": user_data.role, "lob": ALL_LOB_ACCESS_LABEL},
    )

    return {
        "id": new_user.id,
        "email": new_user.email,
        "role": new_user.role,
        "temporary_password": temporary_password,
        "status": "created",
    }


@router.post("/users/bulk-upload")
async def bulk_upload_users(
    file: UploadFile = File(...),
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Bulk upload users via CSV"""
    try:
        content = await file.read()
        stream = io.StringIO(content.decode("utf8"))
        csv_reader = csv.DictReader(stream)

        created_count = 0
        errors = []

        for idx, row in enumerate(csv_reader, start=2):  # Start at 2 (after header)
            try:
                # Validate required fields
                if not row.get("email") or not row.get("full_name"):
                    errors.append(f"Row {idx}: Missing email or full_name")
                    continue

                # Check if user exists
                existing = db.query(User).filter(User.email == row["email"]).first()
                if existing:
                    errors.append(f"Row {idx}: Email {row['email']} already exists")
                    continue

                # Create user
                role = UserRole[row.get("role", "TRAINEE").upper()]
                temporary_password = (
                    row.get("password")
                    or (DEFAULT_TRAINEE_PASSWORD if role == UserRole.TRAINEE else "ChangeMe@123")
                )
                temporary_password = auth_utils.validate_password_length(temporary_password)
                with db.begin_nested():
                    new_user = User(
                        email=row["email"].strip().lower(),
                        full_name=row["full_name"],
                        password_hash=auth_utils.hash_password(temporary_password),
                        role=role,
                        lob=row.get("lob"),
                        department=row.get("department"),
                        language_dialect=row.get("language_dialect", "en-US"),
                    )

                    db.add(new_user)
                    db.flush()
                    sync_user_to_supabase_auth(db, new_user, update_password=True)

                created_count += 1

            except KeyError as e:
                errors.append(f"Row {idx}: Invalid role value")
            except SupabaseUserSyncError as e:
                errors.append(f"Row {idx}: {str(e)}")
            except Exception as e:
                errors.append(f"Row {idx}: {str(e)}")

        db.commit()

        log_admin_action(
            db,
            current_user.id,
            "bulk_upload_users",
            "User",
            "",
            {"created": created_count, "errors": len(errors)},
        )

        return {
            "status": "completed",
            "created": created_count,
            "errors": errors if errors else None,
        }

    except Exception as e:
        raise HTTPException(status_code=400, detail=f"File processing error: {str(e)}")


@router.get("/users")
async def list_users(
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
    role: Optional[UserRole] = None,
    search: Optional[str] = None,
    is_active: Optional[bool] = None,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=100),
    sort_by: str = "created_at",
    sort_order: str = "desc",
):
    """List users with search, filters, sorting, and pagination."""
    safe_limit = max(1, min(limit, 100))
    safe_skip = max(0, skip)

    query = db.query(User)

    if role:
        query = query.filter(User.role == role)
    if is_active is not None:
        query = query.filter(User.is_active == is_active)
    if search:
        term = f"%{search.strip().lower()}%"
        query = query.filter(
            or_(
                func.lower(User.full_name).like(term),
                func.lower(User.email).like(term),
            )
        )

    total = query.count()
    sort_column = ADMIN_USER_SORT_COLUMNS.get(sort_by, User.created_at)
    if sort_order.lower() == "asc":
        query = query.order_by(sort_column.asc().nullslast(), User.full_name.asc(), User.id)
    else:
        query = query.order_by(sort_column.desc().nullslast(), User.full_name.asc(), User.id)

    users = query.offset(safe_skip).limit(safe_limit).all()

    return {
        "count": len(users),
        "total": total,
        "skip": safe_skip,
        "limit": safe_limit,
        "users": [_serialize_admin_user(user) for user in users],
    }


@router.put("/users/{user_id}")
async def update_admin_user(
    user_id: str,
    payload: AdminUserUpdate,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Update role, profile details, or account status for any user."""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    changes: dict[str, Any] = {}

    if payload.full_name is not None:
        next_name = _validate_full_name_or_raise(payload.full_name)
        if next_name != user.full_name:
            changes["full_name"] = {"from": user.full_name, "to": next_name}
            user.full_name = next_name

    if payload.role is not None and payload.role != user.role:
        changes["role"] = {
            "from": user.role.value if isinstance(user.role, UserRole) else str(user.role),
            "to": payload.role.value,
        }
        user.role = payload.role

    if payload.is_active is not None and bool(payload.is_active) != bool(user.is_active):
        if user.id == current_user.id and not payload.is_active:
            raise HTTPException(status_code=400, detail="Admins cannot deactivate their own account.")
        changes["is_active"] = {"from": bool(user.is_active), "to": bool(payload.is_active)}
        user.is_active = bool(payload.is_active)

    if payload.department is not None:
        user.department = payload.department.strip() or None
    if payload.language_dialect is not None:
        user.language_dialect = payload.language_dialect.strip() or "en-US"

    try:
        sync_user_to_supabase_auth(db, user, update_password=False)
    except SupabaseUserSyncError as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    db.commit()
    db.refresh(user)

    if changes:
        log_admin_action(
            db,
            current_user.id,
            "updated_user",
            "User",
            user.id,
            changes,
        )

    return {"status": "updated", "user": _serialize_admin_user(user)}


# ==================== Line of Business Management ====================


@router.post("/lob", response_model=dict)
async def create_lob(
    lob_data: LineOfBusinessCreate,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Create a new Line of Business"""
    existing = (
        db.query(LineOfBusiness)
        .filter(func.lower(LineOfBusiness.name) == lob_data.name.strip().lower())
        .first()
    )
    if existing and existing.is_active:
        raise HTTPException(status_code=400, detail="LOB name already exists")

    normalized_name = lob_data.name.strip()
    normalized_description = (lob_data.description or "").strip() or None

    if existing:
        existing.name = normalized_name
        existing.description = normalized_description
        existing.is_active = True
        db.commit()
        db.refresh(existing)
        log_admin_action(
            db,
            current_user.id,
            "reactivated_lob",
            "LineOfBusiness",
            existing.id,
            {"name": existing.name},
        )
        return {
            "status": "reactivated",
            "lob": serialize_lobs(db, [existing])[0],
        }

    new_lob = LineOfBusiness(name=normalized_name, description=normalized_description)

    db.add(new_lob)
    db.commit()
    db.refresh(new_lob)

    log_admin_action(db, current_user.id, "created_lob", "LineOfBusiness", new_lob.id)

    return {
        "status": "created",
        "lob": serialize_lobs(db, [new_lob])[0],
    }


@router.get("/lob")
async def list_lobs(
    current_user: Any = Depends(verify_admin), db: Session = Depends(get_db)
):
    """List all Lines of Business"""
    lobs = list_active_lobs(db)

    return {
        "count": len(lobs),
        "lobs": serialize_lobs(db, lobs),
    }


@router.put("/lob/{lob_id}", response_model=dict)
async def update_lob(
    lob_id: str,
    lob_data: LineOfBusinessUpdate,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Update an existing Line of Business"""
    lob = db.query(LineOfBusiness).filter(LineOfBusiness.id == lob_id).first()
    if not lob or not lob.is_active:
        raise HTTPException(status_code=404, detail="LOB not found")

    changes = {}

    if lob_data.name is not None:
        normalized_name = lob_data.name.strip()
        if not normalized_name:
            raise HTTPException(status_code=400, detail="LOB name is required")

        duplicate = (
            db.query(LineOfBusiness)
            .filter(
                func.lower(LineOfBusiness.name) == normalized_name.lower(),
                LineOfBusiness.id != lob_id,
            )
            .first()
        )
        if duplicate:
            raise HTTPException(status_code=400, detail="LOB name already exists")

        if lob.name != normalized_name:
            previous_name = lob.name
            changes["name"] = {"from": lob.name, "to": normalized_name}
            lob.name = normalized_name
            propagated = rename_lob_references(
                db,
                old_name=previous_name,
                new_name=normalized_name,
            )
            if any(propagated.values()):
                changes["propagated_records"] = propagated

    if lob_data.description is not None:
        normalized_description = lob_data.description.strip() or None
        if (lob.description or None) != normalized_description:
            changes["description"] = {
                "from": lob.description,
                "to": normalized_description,
            }
            lob.description = normalized_description

    if not changes:
        return {"status": "unchanged", "lob": serialize_lobs(db, [lob])[0]}

    db.commit()
    db.refresh(lob)

    log_admin_action(
        db,
        current_user.id,
        "updated_lob",
        "LineOfBusiness",
        lob.id,
        changes,
    )

    return {"status": "updated", "lob": serialize_lobs(db, [lob])[0]}


@router.delete("/lob/{lob_id}", response_model=dict)
async def deactivate_lob(
    lob_id: str,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Deactivate a Line of Business"""
    lob = db.query(LineOfBusiness).filter(LineOfBusiness.id == lob_id).first()
    if not lob or not lob.is_active:
        raise HTTPException(status_code=404, detail="LOB not found")

    lob.is_active = False
    record_deletion(db, entity_type="lob", record=lob, user=current_user)
    db.commit()

    log_admin_action(
        db,
        current_user.id,
        "deactivated_lob",
        "LineOfBusiness",
        lob.id,
        {"name": lob.name},
    )

    return {"status": "deactivated", "lob_id": lob.id}


@router.get("/dashboard")
async def admin_dashboard(
    current_user: Any = Depends(verify_admin), db: Session = Depends(get_db)
):
    """Admin dashboard with system overview"""
    summary = {
        "completion_rate": 0.0,
        "completed_modules": 0,
        "completed_assessments": 0,
        "completed_call_simulations": 0,
        "assigned_module_records": 0,
        "assigned_assessment_records": 0,
        "assigned_call_simulation_records": 0,
        "pending_items": 0,
        "failed_items": 0,
        "overall_score": 0.0,
        "pass_rate": 0.0,
        "intervention_needed_count": 0,
    }

    total_users = db.query(User).filter(User.is_active.is_(True)).count()
    total_scenarios = db.query(Scenario).filter(Scenario.is_published.is_(True)).count()
    trainee_count = (
        db.query(User)
        .filter(User.role == UserRole.TRAINEE, User.is_active.is_(True))
        .count()
    )
    trainer_count = (
        db.query(User)
        .filter(User.role == UserRole.TRAINER, User.is_active.is_(True))
        .count()
    )
    # Count batches with at least one trainee directly in SQL to avoid loading every
    # batch and relationship collection into Python on each dashboard refresh.
    active_batches = (
        db.query(func.count(func.distinct(Batch.id)))
        .select_from(Batch)
        .join(batch_user_association, batch_user_association.c.batch_id == Batch.id)
        .join(User, User.id == batch_user_association.c.user_id)
        .filter(User.role == UserRole.TRAINEE, User.is_active.is_(True))
        .scalar()
        or 0
    )
    average_completion = float(summary.get("completion_rate") or 0.0)

    total_completed_activities = (
        int(summary.get("completed_modules") or 0)
        + int(summary.get("completed_assessments") or 0)
        + int(summary.get("completed_call_simulations") or 0)
    )
    avg_score = float(summary.get("overall_score") or 0.0)
    audio_sessions = (
        db.query(func.count(PracticeSession.audio_file_url))
        .filter(PracticeSession.audio_file_url.isnot(None))
        .scalar()
        or 0
    )
    practice_sessions = db.query(func.count(PracticeSession.id)).scalar() or 0
    audio_coverage = round((int(audio_sessions) / int(practice_sessions) * 100) if practice_sessions else 0.0, 2)

    database_status = {
        "status": "connected",
        "detail": "Primary database connection is healthy.",
    }
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        database_status = {
            "status": "error",
            "detail": str(exc),
        }

    supabase = get_supabase_client()
    openai_key_configured = bool(os.getenv("OPENAI_API_KEY"))
    recent_logs = (
        db.query(SystemLog, User.full_name.label("actor_name"))
        .outerjoin(User, User.id == SystemLog.admin_id)
        .order_by(SystemLog.created_at.desc())
        .limit(8)
        .all()
    )

    return {
        "total_users": total_users,
        "total_trainees": trainee_count,
        "total_trainers": trainer_count,
        "total_scenarios": total_scenarios,
        "total_sessions": total_completed_activities,
        "total_completed_activities": total_completed_activities,
        "total_assigned_activities": (
            int(summary.get("assigned_module_records") or 0)
            + int(summary.get("assigned_assessment_records") or 0)
            + int(summary.get("assigned_call_simulation_records") or 0)
        ),
        "total_pending_activities": int(summary.get("pending_items") or 0),
        "total_failed_activities": int(summary.get("failed_items") or 0),
        "average_score": round(avg_score, 2),
        "active_batches": active_batches,
        "average_completion": round(float(average_completion or 0), 2),
        "passing_rate": round(float(summary.get("pass_rate") or 0.0), 2),
        "intervention_needed_count": int(summary.get("intervention_needed_count") or 0),
        "system_status": {
            "asr_engine": {
                "status": "configured" if openai_key_configured else "fallback_only",
                "detail": (
                    "OpenAI transcription is configured for live assessment."
                    if openai_key_configured
                    else "Live ASR credentials are missing, so heuristic fallback scoring is active."
                ),
            },
            "nlp_processing": {
                "status": "active",
                "detail": "Database-backed scoring, keyword matching, and coaching insights are enabled.",
            },
            "database": database_status,
            "audio_storage": {
                "status": "connected" if supabase.is_available else "not_configured",
                "provider": "supabase" if supabase.is_available else "unavailable",
                "detail": (
                    "Audio uploads are stored through Supabase."
                    if supabase.is_available
                    else getattr(
                        supabase,
                        "status_detail",
                        "Supabase storage is not configured, so audio uploads are blocked.",
                    )
                ),
                "utilization": {
                    "sessions_with_audio": int(audio_sessions),
                    "coverage_percentage": audio_coverage,
                },
            },
        },
        "recent_activity": [
            {
                "id": log.id,
                "action": log.action,
                "label": _format_system_log_action(log.action),
                "entity_type": log.entity_type,
                "entity_id": log.entity_id,
                "actor_name": actor_name or "System",
                "created_at": log.created_at,
                "changes": log.changes or {},
            }
            for log, actor_name in recent_logs
        ],
        "timestamp": datetime.utcnow(),
    }


# Admin Reports and Data Access Routes
@router.get("/trainers")
async def get_all_trainers(
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db)
):
    """Get all trainers for admin reports"""
    trainers = db.query(User).filter(User.role == UserRole.TRAINER).all()
    
    trainer_data = []
    for trainer in trainers:
        trainer_batches = db.query(Batch).filter(Batch.created_by == trainer.id).all()
        trainee_count = sum(
            1
            for batch in trainer_batches
            for trainee in batch.users
            if trainee.role == UserRole.TRAINEE
        )
        
        trainer_data.append({
            "id": trainer.id,
            "full_name": trainer.full_name,
            "email": trainer.email,
            "batches_count": len(trainer_batches),
            "trainees_count": trainee_count,
        })
    
    return {"trainers": trainer_data}


@router.get("/batches")
async def get_all_batches(
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db)
):
    """Get all batches for admin reports"""
    batches = db.query(Batch).all()
    
    batch_data = []
    for batch in batches:
        trainer = db.query(User).filter(User.id == batch.created_by).first()
        trainee_count = len(
            [user for user in batch.users if user.role == UserRole.TRAINEE]
        )
        
        batch_data.append({
            "id": batch.id,
            "name": batch.name,
            "wave_number": batch.wave_number,
            "users_count": trainee_count,
            "description": batch.description,
            "lob": batch.lob,
            "trainer_id": batch.created_by,
            "trainer_name": trainer.full_name if trainer else "Unknown",
        })
    
    return {"batches": batch_data}


# ==================== Recently Deleted ====================


@router.get("/recycle-bin")
async def list_recycle_bin(
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Items deleted in the last 30 days that can still be restored."""
    return {"items": recycle_bin.list_deleted(db), "retention_days": recycle_bin.RETENTION_DAYS}


@router.post("/recycle-bin/purge-expired")
async def purge_recycle_bin(
    request: Request,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    """Permanently remove microlearning modules deleted more than 30 days ago."""
    try:
        return recycle_bin.purge_expired(
            db, user=current_user, request=request, supabase_client=get_supabase_client()
        )
    except Exception as exc:  # storage or DB failure mid-purge; earlier items stay purged
        db.rollback()
        raise HTTPException(status_code=502, detail=f"Purge stopped: {exc}") from exc


@router.post("/recycle-bin/{log_id}/restore")
async def restore_recycle_bin_item(
    log_id: str,
    request: Request,
    current_user: Any = Depends(verify_admin),
    db: Session = Depends(get_db),
):
    try:
        return recycle_bin.restore_deleted(db, log_id=log_id, user=current_user, request=request)
    except recycle_bin.RestoreError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


from . import admin_reporting_routes  # noqa: E402,F401  (registers report routes on router)
