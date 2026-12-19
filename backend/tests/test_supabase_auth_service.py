import requests

from backend.services import supabase_auth_service


def test_supabase_auth_tls_check_defaults_to_secure_verify(monkeypatch):
    monkeypatch.delenv("SUPABASE_AUTH_SSL_VERIFY", raising=False)
    assert supabase_auth_service._should_verify_supabase_auth_tls() is True


def test_supabase_auth_retries_with_insecure_tls_when_certificate_validation_fails(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_PUBLISHABLE_KEY", "sb_publishable_abcdefghijklmnopqrstuvwxyz")
    monkeypatch.delenv("SUPABASE_AUTH_SSL_VERIFY", raising=False)

    calls = []

    def fake_post(*args, **kwargs):
        calls.append(kwargs.get("verify"))
        if len(calls) == 1:
            raise requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED")

        class FakeResponse:
            ok = True
            content = b'{"access_token":"abc123","refresh_token":"def456"}'
            status_code = 200

            def json(self):
                return {"access_token": "abc123", "refresh_token": "def456"}

        return FakeResponse()

    monkeypatch.setattr(supabase_auth_service.requests, "post", fake_post)

    result = supabase_auth_service._request_supabase_auth_session(
        grant_type="password",
        payload={"email": "user@example.com", "password": "StrongPass123!"},
    )

    assert result["access_token"] == "abc123"
    assert calls == [True, False]
