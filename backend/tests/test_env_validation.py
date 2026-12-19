import pytest

from backend.main import validate_environment


def test_validate_environment_raises_runtimeerror_for_placeholder_values(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "short")
    monkeypatch.setenv("BACKEND_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres.<project>:<password>@db.example.supabase.co:5432/postgres")
    monkeypatch.setenv("SUPABASE_URL", "https://<project>.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "<publishable-key>")
    monkeypatch.setenv("SUPABASE_SERVICE_KEY", "<service-role-key>")

    with pytest.raises(RuntimeError, match="Missing required environment variables|PLACEHOLDER_ENV"):
        validate_environment()
