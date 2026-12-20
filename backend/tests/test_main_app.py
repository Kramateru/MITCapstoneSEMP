"""main.py is app setup only: one /health, the speech socket on its own router, maintenance importable."""

from fastapi.testclient import TestClient

from backend.main import app


def test_single_health_route_reports_diagnostics():
    health_routes = [route for route in app.routes if getattr(route, "path", None) == "/health"]
    assert len(health_routes) == 1
    body = TestClient(app).get("/health").json()
    assert {"status", "database_reachable", "diagnostics"} <= set(body)


def test_speech_socket_still_answers_on_ws_speech():
    with TestClient(app).websocket_connect("/ws/speech") as socket:
        hello = socket.receive_json()
    assert hello["status"] == "ready"
    assert hello["pipeline"]["stages"] == ["audio_in", "asr", "processing", "tts", "audio_out"]


def test_schema_maintenance_is_a_separate_runnable_module():
    from backend import main, schema_maintenance

    assert callable(schema_maintenance.run_startup_database_maintenance)
    assert not hasattr(main, "run_startup_database_maintenance")
    assert main.ensure_profiles_table_exists is schema_maintenance.ensure_profiles_table_exists
