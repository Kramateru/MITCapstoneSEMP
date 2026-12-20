from backend.services.audit import sanitize_for_audit


def test_redacts_sensitive_keys_at_any_depth():
    payload = {
        "email": "user@example.com",
        "temporary_password": "Secret123!",
        "Authorization": "Bearer abc",
        "nested": {"api_key": "k", "service_role_key": "s", "client_secret": "c"},
        "items": [{"refresh_token": "r", "score": 90}],
    }

    result = sanitize_for_audit(payload)

    assert result["email"] == "user@example.com"
    assert result["temporary_password"] == "[redacted]"
    assert result["Authorization"] == "[redacted]"
    assert result["nested"]["api_key"] == "[redacted]"
    assert result["nested"]["client_secret"] == "[redacted]"
    assert result["items"][0] == {"refresh_token": "[redacted]", "score": 90}


def test_keeps_plain_values():
    assert sanitize_for_audit({"full_name": "A", "role": "trainee"}) == {"full_name": "A", "role": "trainee"}
