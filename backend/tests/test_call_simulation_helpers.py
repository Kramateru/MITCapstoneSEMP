from backend.routes import call_simulation_routes
from backend.schemas import CallSimulationScenarioCreate


def test_count_turn_attempts_for_step_counts_matching_step_only():
    turn_logs = [
        {"step_number": 1, "turn_attempt_number": 1},
        {"step_number": 2, "turn_attempt_number": 1},
        {"step_number": 1, "turn_attempt_number": 2},
        {"step_number": 1, "turn_attempt_number": 3},
    ]

    assert call_simulation_routes._count_turn_attempts_for_step(turn_logs, 1) == 3
    assert call_simulation_routes._count_turn_attempts_for_step(turn_logs, 2) == 1
    assert call_simulation_routes._count_turn_attempts_for_step(turn_logs, 99) == 0


def test_select_latest_csr_attempt_prefers_last_accepted_attempt():
    attempts = [
        {"accepted_for_progress": False, "turn_attempt_number": 1},
        {"accepted_for_progress": True, "turn_attempt_number": 2},
        {"accepted_for_progress": False, "turn_attempt_number": 3},
    ]

    selected = call_simulation_routes._select_latest_csr_attempt(attempts)

    assert selected["turn_attempt_number"] == 2


def test_call_simulation_scenario_create_supports_concept_payload():
    scenario = CallSimulationScenarioCreate(
        title="Refund escalation",
        batch_id="batch-123",
        opening_prompt="You are calling a telecom provider to dispute a charge.",
        concept="The customer is upset, wants a refund immediately, and is prepared to escalate if the agent delays.",
        member_profile={
            "name": "Dana Lee",
            "concept": "The customer is upset and wants a quick refund.",
        },
        cxone_metadata={
            "member_name": "Dana Lee",
            "concept": "Customer wants a fast resolution and threatens escalation.",
        },
        call_simulation_config={
            "concept": "The customer is impatient and will escalate if not handled quickly.",
        },
    )

    assert scenario.concept == "The customer is upset, wants a refund immediately, and is prepared to escalate if the agent delays."
    assert scenario.member_profile["concept"] == "The customer is upset and wants a quick refund."
    assert scenario.cxone_metadata["concept"] == "Customer wants a fast resolution and threatens escalation."
    assert scenario.call_simulation_config["concept"] == "The customer is impatient and will escalate if not handled quickly."


def test_trainer_verdict_status_accepts_business_aliases():
    assert call_simulation_routes.normalize_trainer_verdict_status("competent") == "competent"
    assert call_simulation_routes.normalize_trainer_verdict_status("not_yet_competent") == "retake"
    assert call_simulation_routes.normalize_trainer_verdict_status("retake_required") == "retake"
    assert call_simulation_routes.normalize_trainer_verdict_status("not_competent") == "retake"
    assert call_simulation_routes.normalize_trainer_verdict_status("pending") == "pending"
