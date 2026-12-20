"""Demo mode must never point at production and must log in without Supabase."""

from pathlib import Path

from backend import env_loader


def test_demo_environment_blanks_external_services_and_uses_sqlite(monkeypatch, tmp_path):
    import os

    monkeypatch.setattr(os, "environ", dict(os.environ))  # keep the blanking out of other tests
    for key, value in {
        "DATABASE_URL": "postgresql://user:pw@aws-1-us-east-1.pooler.supabase.com/postgres",
        "SUPABASE_URL": "https://example.supabase.co",
        "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY": "sb_publishable_x",
        "AZURE_SPEECH_KEY": "azure",
        "GEMINI_API_KEY": "gemini",
        "GOOGLE_SPEECH_API_KEY": "google",
        "OPENAI_API_KEY": "openai",
        "DEEPGRAM_API_KEY": "deepgram",
        "FRONTEND_URL": "http://127.0.0.1:3000",
    }.items():
        os.environ[key] = value

    env_loader._apply_demo_environment(tmp_path)

    for key in ("SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY", "AZURE_SPEECH_KEY", "GEMINI_API_KEY",
                "GOOGLE_SPEECH_API_KEY", "OPENAI_API_KEY", "DEEPGRAM_API_KEY"):
        assert os.environ[key] == "", key
    assert os.environ["DATABASE_URL"] == f"sqlite:///{(tmp_path / 'demo' / 'demo.db').as_posix()}"
    assert os.environ["FRONTEND_URL"] == "http://127.0.0.1:3000"  # unrelated settings are kept
    assert os.environ["SINGLE_SESSION_MODE"] == "replace"


def test_demo_flag_is_off_unless_explicitly_enabled(monkeypatch):
    monkeypatch.delenv("DEMO_MODE", raising=False)
    assert not env_loader.is_demo_mode()
    monkeypatch.setenv("DEMO_MODE", "0")
    assert not env_loader.is_demo_mode()
    monkeypatch.setenv("DEMO_MODE", "1")
    assert env_loader.is_demo_mode()


def test_demo_login_checks_the_local_password_hash(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend import auth_utils
    from backend.models import Base, User, UserRole
    from backend.services import supabase_auth_service as service

    monkeypatch.setattr(service, "is_demo_mode", lambda: True)
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(User(id="u1", email="trainee@spv-demo.edu.ph", full_name="Demo", role=UserRole.TRAINEE,
                password_hash=auth_utils.hash_password("DemoTrainee2026"), is_active=True))
    db.commit()

    session = service.authenticate_supabase_credentials(db, "Trainee@spv-demo.edu.ph", "DemoTrainee2026")
    assert session == {"user": {"id": "u1", "email": "trainee@spv-demo.edu.ph"}}
    try:
        service.authenticate_supabase_credentials(db, "trainee@spv-demo.edu.ph", "WrongPassword1")
    except service.SupabaseAuthenticationError:
        pass
    else:
        raise AssertionError("wrong password was accepted")


def test_demo_schema_file_exists_next_to_main():
    assert (Path(env_loader.__file__).resolve().parent / "demo_assessment_schema.sql").is_file()


def test_demo_content_gives_the_trainee_modules_and_a_call_simulation():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from backend.default_credentials import TRAINEE_EMAIL, TRAINER_EMAIL
    from backend.models import (
        Base, Batch, CallSimulationAssignment, MicrolearningAssignment, Scenario, User, UserRole,
    )
    from backend.seed_microlearning_demo_data import seed_demo_mode_content

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    trainer = User(email=TRAINER_EMAIL, full_name="Trainer", role=UserRole.TRAINER, password_hash="x", is_active=True)
    trainee = User(email=TRAINEE_EMAIL, full_name="Trainee", role=UserRole.TRAINEE, password_hash="x", is_active=True)
    db.add_all([trainer, trainee])
    db.flush()
    db.add(Batch(name="Wave 1", created_by=trainer.id, users=[trainee]))
    db.add(Scenario(title="Billing Dispute Resolution", opening_prompt="Hi", created_by=trainer.id))
    db.commit()

    assert seed_demo_mode_content(db) == {"modules_assigned": 3, "call_simulations_assigned": 1}
    db.commit()
    statuses = sorted(row.status for row in db.query(MicrolearningAssignment).all())
    assert statuses == ["assigned", "completed", "in_progress"]
    call_sim = db.query(CallSimulationAssignment).one()
    assert (call_sim.trainee_id, call_sim.assigned_by) == (trainee.id, trainer.id)
    assert call_sim.batch_id is not None

    assert seed_demo_mode_content(db)["call_simulations_assigned"] == 0  # second run adds nothing
    db.commit()
    assert db.query(MicrolearningAssignment).count() == 3
    assert db.query(CallSimulationAssignment).count() == 1
