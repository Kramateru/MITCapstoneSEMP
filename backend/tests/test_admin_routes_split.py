"""admin_routes.py split: report routes still register on the shared router, nothing shadowed."""

import re

from starlette.routing import Match

from backend.routes import admin_routes


def test_report_routes_register_on_the_admin_router():
    paths = {route.path for route in admin_routes.router.routes}
    assert len(admin_routes.router.routes) == 25
    assert {
        "/api/admin/microlearning-reports/overview",
        "/api/admin/reports/trainer/{trainer_id}",
        "/api/admin/reports/batch/{batch_id}/pdf",
        "/api/admin/recycle-bin/{log_id}/restore",
    } <= paths


def test_no_admin_route_is_shadowed_by_an_earlier_param_route():
    routes = admin_routes.router.routes
    for index, route in enumerate(routes):
        concrete_path = re.sub(r"\{[^}]+\}", "x1", route.path)
        for method in route.methods - {"HEAD"}:
            scope = {"type": "http", "path": concrete_path, "method": method, "root_path": ""}
            earlier = [r.path for r in routes[:index] if r.matches(scope)[0] == Match.FULL]
            assert not earlier, f"{method} {route.path} is captured by {earlier[0]}"


def test_seed_helpers_moved_to_the_sample_dataset_service():
    from backend.services import sample_dataset

    assert callable(sample_dataset._seed_sample_dataset)
    assert not hasattr(admin_routes, "_seed_sample_dataset")
