"""Call simulation scoring: turn evaluation, AI feedback, coaching insights, KPI rollups.

Moved out of routes/call_simulation_routes.py, which re-exports these names.
"""

from __future__ import annotations

from backend.models import BatchKPIConfig, SimSession
from backend.schemas import CallSimulationScenarioStepResponse
from backend.services.speech_assessment import tokenize_text
from collections import defaultdict
from sqlalchemy import text
from typing import Any, Optional
from .common import (
    DEFAULT_PASSING_SCORE,
    _build_default_kpi_config,
    _normalize_json_object,
    _normalize_keyword_list,
)


CONTENT_SCORE_WEIGHT = 0.5


KPI_SCORE_WEIGHT = 0.5


def _find_keyword_matches(text: str, keywords: Optional[list[str]]) -> list[str]:
    if not text or not keywords:
        return []
    normalized_text = text.lower()
    matches = {
        keyword.strip()
        for keyword in keywords
        if keyword and keyword.strip() and keyword.strip().lower() in normalized_text
    }
    return sorted(matches)


def _detect_forbidden_words(text: str, keywords: Optional[list[str]]) -> list[str]:
    return _find_keyword_matches(text, keywords)


def _score_aht(actual_seconds: int, target_seconds: int) -> float:
    if target_seconds <= 0:
        return 100.0
    if actual_seconds <= target_seconds:
        return 100.0
    overage_ratio = (actual_seconds - target_seconds) / target_seconds
    return round(max(0.0, 100.0 - (overage_ratio * 100.0)), 2)


def _score_target_delta(actual: float, target: float, penalty_multiplier: float = 100.0) -> float:
    if target <= 0:
        return 100.0
    delta_ratio = abs(actual - target) / target
    return round(max(0.0, 100.0 - (delta_ratio * penalty_multiplier)), 2)


def _score_dead_air(dead_air_seconds: float, target_dead_air_seconds: float) -> float:
    if target_dead_air_seconds <= 0:
        return 100.0 if dead_air_seconds <= 0 else 0.0
    if dead_air_seconds <= target_dead_air_seconds:
        return 100.0
    overage_ratio = (dead_air_seconds - target_dead_air_seconds) / target_dead_air_seconds
    return round(max(0.0, 100.0 - (overage_ratio * 55.0)), 2)


def _score_behavioral_hits(hit_count: int, keywords: Optional[list[str]]) -> float:
    normalized_keywords = _normalize_keyword_list(keywords)
    if not normalized_keywords:
        return 100.0
    target_hits = max(1, min(3, len(normalized_keywords)))
    return round(min(100.0, (hit_count / target_hits) * 100.0), 2)


def _estimate_dead_air_seconds(word_feedback: list[dict[str, Any]], response_duration: float) -> float:
    timed_words = []
    for item in word_feedback or []:
        start = item.get("start")
        end = item.get("end")
        if isinstance(start, (int, float)) and isinstance(end, (int, float)):
            timed_words.append((float(start), float(end)))

    if not timed_words or response_duration <= 0:
        return 0.0

    timed_words.sort(key=lambda item: item[0])
    dead_air = 0.0
    previous_end = 0.0
    for start, end in timed_words:
        gap = max(0.0, start - previous_end)
        if gap > 0.75:
            dead_air += gap
        previous_end = max(previous_end, end)

    tail_gap = max(0.0, response_duration - previous_end)
    if tail_gap > 1.0:
        dead_air += tail_gap

    return round(dead_air, 2)


def _average(values: list[float]) -> float:
    cleaned = [float(value) for value in values if value is not None]
    return round(sum(cleaned) / len(cleaned), 2) if cleaned else 0.0


def _estimate_script_duration_seconds(script: str) -> float:
    tokens = tokenize_text(script or "")
    if not tokens:
        return 1.5
    # Simulated member turns do not have reliable duration metadata, so estimate from word count.
    return round(max(1.5, len(tokens) / 2.6), 2)


def _sentiment_label(score: float) -> str:
    if score >= 0.3:
        return "positive"
    if score <= -0.3:
        return "at_risk"
    return "neutral"


def _calculate_weighted_score(
    *,
    speech_to_text_accuracy: float,
    aht_score: float,
    rate_of_speech_score: float,
    dead_air_score: float,
    empathy_score: float,
    probing_score: float,
    grammar_score: float,
    pronunciation_score: float,
    pacing_score: float,
    forbidden_word_penalty: float,
    kpi_config: BatchKPIConfig,
) -> float:
    weighted = (
        speech_to_text_accuracy * (float(kpi_config.speech_to_text_weight or 0.0) / 100.0)
        + aht_score * (float(kpi_config.aht_weight or 0.0) / 100.0)
        + rate_of_speech_score * (float(kpi_config.rate_of_speech_weight or 0.0) / 100.0)
        + dead_air_score * (float(kpi_config.dead_air_weight or 0.0) / 100.0)
        + empathy_score * (float(kpi_config.empathy_statements_weight or 0.0) / 100.0)
        + probing_score * (float(kpi_config.probing_questions_weight or 0.0) / 100.0)
        + grammar_score * (float(kpi_config.grammar_weight or 0.0) / 100.0)
        + pronunciation_score * (float(kpi_config.pronunciation_weight or 0.0) / 100.0)
        + pacing_score * (float(kpi_config.pacing_weight or 0.0) / 100.0)
    )
    return round(max(0.0, weighted - forbidden_word_penalty), 2)


def _evaluate_submission(
    *,
    transcript: str,
    audio_duration_seconds: int,
    kpi_config: BatchKPIConfig,
    assessment: Optional[dict[str, Any]] = None,
    overrides: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    assessment = assessment or {}
    overrides = overrides or {}
    scores = assessment.get("scores") or {}

    transcript_confidence = float(
        overrides.get("transcript_confidence")
        if overrides.get("transcript_confidence") is not None
        else assessment.get("transcription_confidence") or 0.0
    )

    provider_confidence_score = float(
        overrides.get("speech_to_text_accuracy")
        if overrides.get("speech_to_text_accuracy") is not None
        else scores.get("transcription_confidence") or (transcript_confidence * 100.0)
    )
    alignment_accuracy = float(assessment.get("accuracy_percentage") or 0.0)
    if overrides.get("speech_to_text_accuracy") is not None:
        speech_to_text_accuracy = float(overrides["speech_to_text_accuracy"])
    elif provider_confidence_score or alignment_accuracy:
        speech_to_text_accuracy = round(
            (provider_confidence_score * 0.55) + (alignment_accuracy * 0.45),
            2,
        )
    else:
        speech_to_text_accuracy = 0.0

    rate_of_speech = overrides.get("rate_of_speech")
    if rate_of_speech is None:
        rate_of_speech = scores.get("speech_rate_wpm")
    if rate_of_speech is None and transcript and audio_duration_seconds > 0:
        rate_of_speech = round(
            (len(transcript.split()) / max(audio_duration_seconds, 1)) * 60.0,
            2,
        )
    rate_of_speech = float(rate_of_speech or 0.0)

    dead_air_seconds = overrides.get("dead_air_seconds")
    if dead_air_seconds is None:
        dead_air_seconds = _estimate_dead_air_seconds(
            assessment.get("word_feedback") or [],
            float(audio_duration_seconds),
        )
    dead_air_seconds = float(dead_air_seconds or 0.0)

    grammar_score = float(
        overrides.get("grammar_score")
        if overrides.get("grammar_score") is not None
        else scores.get("grammar_precision") or 0.0
    )
    pronunciation_score = float(
        overrides.get("pronunciation_score")
        if overrides.get("pronunciation_score") is not None
        else scores.get("phonetic_accuracy") or alignment_accuracy or 0.0
    )

    fluency_score = float(scores.get("fluency") or 0.0)
    ros_score = _score_target_delta(
        rate_of_speech,
        float(kpi_config.target_ros_words_per_min or 150.0),
        penalty_multiplier=95.0,
    ) if rate_of_speech > 0 else 0.0
    pacing_score = float(
        overrides.get("pacing_score")
        if overrides.get("pacing_score") is not None
        else round((fluency_score + ros_score) / 2.0, 2)
        if (fluency_score or ros_score)
        else 0.0
    )

    empathy_matches = _find_keyword_matches(transcript, kpi_config.empathy_keywords)
    probing_matches = _find_keyword_matches(transcript, kpi_config.probing_keywords)
    forbidden_matches = sorted(
        set(
            _detect_forbidden_words(transcript, kpi_config.forbidden_words)
            + list(overrides.get("detected_forbidden_words") or [])
        )
    )

    aht_actual = int(round(audio_duration_seconds))
    aht_target = int(kpi_config.target_aht_seconds or 120)
    aht_score = _score_aht(aht_actual, aht_target)
    dead_air_score = _score_dead_air(
        dead_air_seconds,
        float(kpi_config.target_dead_air_seconds or 3.0),
    )
    empathy_score = _score_behavioral_hits(
        len(empathy_matches),
        kpi_config.empathy_keywords,
    )
    probing_score = _score_behavioral_hits(
        len(probing_matches),
        kpi_config.probing_keywords,
    )
    forbidden_penalty = min(
        100.0,
        len(forbidden_matches) * float(kpi_config.forbidden_words_penalty or 0.0),
    )

    weighted_score = _calculate_weighted_score(
        speech_to_text_accuracy=speech_to_text_accuracy,
        aht_score=aht_score,
        rate_of_speech_score=ros_score,
        dead_air_score=dead_air_score,
        empathy_score=empathy_score,
        probing_score=probing_score,
        grammar_score=grammar_score,
        pronunciation_score=pronunciation_score,
        pacing_score=pacing_score,
        forbidden_word_penalty=forbidden_penalty,
        kpi_config=kpi_config,
    )

    pass_fail = weighted_score >= float(kpi_config.passing_score or DEFAULT_PASSING_SCORE)

    return {
        "transcript_confidence": transcript_confidence,
        "speech_to_text_accuracy": speech_to_text_accuracy,
        "aht_actual": aht_actual,
        "aht_score": aht_score,
        "aht_target": aht_target,
        "rate_of_speech": rate_of_speech,
        "rate_of_speech_score": ros_score,
        "dead_air_seconds": dead_air_seconds,
        "dead_air_score": dead_air_score,
        "empathy_matches": empathy_matches,
        "empathy_count": len(empathy_matches),
        "empathy_score": empathy_score,
        "probing_matches": probing_matches,
        "probing_count": len(probing_matches),
        "probing_score": probing_score,
        "grammar_score": grammar_score,
        "pronunciation_score": pronunciation_score,
        "pacing_score": pacing_score,
        "forbidden_matches": forbidden_matches,
        "forbidden_penalty": forbidden_penalty,
        "weighted_score": weighted_score,
        "pass_fail": pass_fail,
    }


def _build_ai_feedback(
    *,
    evaluation: dict[str, Any],
    kpi_config: BatchKPIConfig,
    assessment: Optional[dict[str, Any]] = None,
    fallback_message: Optional[str] = None,
) -> str:
    parts: list[str] = []
    passing_score = float(
        evaluation.get("passing_score")
        or kpi_config.passing_score
        or DEFAULT_PASSING_SCORE
    )
    weighted_score = float(evaluation.get("weighted_score") or 0.0)
    scenario_score = float(evaluation.get("scenario_score") or 0.0)
    kpi_score = float(evaluation.get("kpi_score") or 0.0)
    scenario_points_earned = float(evaluation.get("scenario_points_earned") or 0.0)
    scenario_points_total = float(evaluation.get("scenario_points_total") or 0.0)

    if fallback_message:
        parts.append(fallback_message)
    elif evaluation.get("pass_fail"):
        parts.append(
            f"Passed - Ready for coaching. Final score {weighted_score:.1f}% against a {passing_score:.0f}% target."
        )
    else:
        parts.append(
            f"Failed - Retake required. Final score {weighted_score:.1f}% and the target is {passing_score:.0f}%."
        )

    if scenario_points_total > 0:
        parts.append(
            f"Scenario score {scenario_score:.1f}% ({scenario_points_earned:.1f} of {scenario_points_total:.1f} points) and KPI score {kpi_score:.1f}% were combined for the final result."
        )

    if evaluation.get("forbidden_matches"):
        parts.append(
            "Forbidden words detected: "
            + ", ".join(evaluation["forbidden_matches"][:5])
            + "."
        )

    if not evaluation.get("empathy_count") and _normalize_keyword_list(kpi_config.empathy_keywords):
        parts.append("Add at least one empathy statement before moving into resolution.")

    if not evaluation.get("probing_count") and _normalize_keyword_list(kpi_config.probing_keywords):
        parts.append("Use more probing questions to confirm the customer's exact need.")

    keyword_compliance = _normalize_json_object(evaluation.get("keyword_compliance"))
    missing_items = list(keyword_compliance.get("missing") or [])
    if missing_items:
        parts.append(
            "Missing required call phrases: " + ", ".join(missing_items[:3]) + "."
        )

    sentiment_score = evaluation.get("sentiment_score")
    if isinstance(sentiment_score, (int, float)):
        parts.append(
            f"Sentiment score {float(sentiment_score):.2f} ({_sentiment_label(float(sentiment_score))})."
        )

    coaching_tips = list((assessment or {}).get("coaching_tips") or [])
    if coaching_tips:
        parts.append("Focus next on: " + " ".join(coaching_tips[:2]))

    if not parts:
        parts.append("Session completed.")

    return " ".join(part.strip() for part in parts if part and part.strip())


def _session_turn_logs(session: SimSession) -> list[dict[str, Any]]:
    return list(session.turn_logs or []) if isinstance(session.turn_logs, list) else []


def _select_latest_csr_attempt(attempts: list[dict[str, Any]]) -> dict[str, Any]:
    latest_accepted: Optional[dict[str, Any]] = None
    for item in attempts:
        if bool(item.get("accepted_for_progress")):
            latest_accepted = item
    return latest_accepted or attempts[-1] if attempts else {}


def _selected_csr_turns_for_scoring(session: SimSession) -> list[dict[str, Any]]:
    grouped_turns: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in _session_turn_logs(session):
        if str(item.get("actor", "")).lower() != "csr":
            continue
        step_number = int(item.get("step_number") or 0)
        if step_number <= 0:
            continue
        grouped_turns[step_number].append(item)

    selected_turns: list[dict[str, Any]] = []
    for step_number in sorted(grouped_turns):
        attempts = grouped_turns[step_number]
        selected_turns.append(_select_latest_csr_attempt(attempts))
    return selected_turns


def _calculate_turn_content_score(turn_log: dict[str, Any]) -> dict[str, float]:
    max_points = max(0.0, float(turn_log.get("point_value") or 0.0))
    if max_points <= 0:
        return {
            "point_value": 0.0,
            "earned_points": 0.0,
            "content_score_percent": 0.0,
        }

    similarity_percent = max(0.0, min(100.0, float(turn_log.get("script_similarity") or 0.0)))
    speech_accuracy = max(0.0, min(100.0, float(turn_log.get("speech_to_text_accuracy") or 0.0)))
    grammar_score = max(0.0, min(100.0, float(turn_log.get("grammar_score") or 0.0)))
    pronunciation_score = max(0.0, min(100.0, float(turn_log.get("pronunciation_score") or 0.0)))
    pacing_score = max(0.0, min(100.0, float(turn_log.get("pacing_score") or 0.0)))

    expected_keywords = _normalize_keyword_list(list(turn_log.get("expected_keywords") or []))
    matched_keywords = _normalize_keyword_list(list(turn_log.get("matched_keywords") or []))
    keyword_score = (
        min(100.0, (len(matched_keywords) / len(expected_keywords)) * 100.0)
        if expected_keywords
        else similarity_percent
    )

    content_score_percent = round(
        (similarity_percent * 0.5)
        + (keyword_score * 0.2)
        + (speech_accuracy * 0.15)
        + (grammar_score * 0.05)
        + (pronunciation_score * 0.05)
        + (pacing_score * 0.05),
        2,
    )
    content_score_percent = max(0.0, min(100.0, content_score_percent))
    earned_points = round(max_points * (content_score_percent / 100.0), 2)
    return {
        "point_value": round(max_points, 2),
        "earned_points": earned_points,
        "content_score_percent": content_score_percent,
    }


def _generate_coaching_insights(session: SimSession) -> dict[str, Any]:
    """
    Phase 5 Enhancement: Generate turn-level coaching insights for trainers.
    Analyzes turn logs to identify specific areas where trainee needs coaching.
    """
    insights = {
        "turns_requiring_focus": [],
        "common_issues": [],
        "strengths_to_build_on": [],
        "recommended_coaching_areas": [],
    }

    turn_logs = _session_turn_logs(session)
    if not turn_logs:
        return insights

    # Analyze turns for coaching opportunities
    low_performing_turns = []
    high_performing_turns = []

    for turn in turn_logs:
        if str(turn.get("actor", "")).lower() != "csr":
            continue

        content_score = float(turn.get("content_score_percent") or 0.0)
        step_number = turn.get("step_number")
        speaker_label = turn.get("speaker_label", "CSR")

        if content_score < 70:
            low_performing_turns.append({
                "step": step_number,
                "speaker": speaker_label,
                "score": round(content_score, 1),
                "similarity": float(turn.get("script_similarity") or 0.0),
                "reason": _identify_turn_weakness(turn),
            })
        elif content_score >= 85:
            high_performing_turns.append({
                "step": step_number,
                "speaker": speaker_label,
                "score": round(content_score, 1),
            })

    # Build coaching recommendations
    if low_performing_turns:
        insights["turns_requiring_focus"] = low_performing_turns
        insights["recommended_coaching_areas"] = list(set(
            t.get("reason") for t in low_performing_turns if t.get("reason")
        ))

    if high_performing_turns:
        insights["strengths_to_build_on"] = [
            f"Turn {t['step']}: Delivered well ({t['score']}%)"
            for t in high_performing_turns
        ]

    # Identify common issues across turns
    grammar_issues = sum(1 for t in turn_logs if float(t.get("grammar_score") or 0.0) < 75)
    pronunciation_issues = sum(1 for t in turn_logs if float(t.get("pronunciation_score") or 0.0) < 75)
    pacing_issues = sum(1 for t in turn_logs if float(t.get("pacing_score") or 0.0) < 75)

    if grammar_issues > 0:
        insights["common_issues"].append(f"Grammar/clarity issues in {grammar_issues} turn(s)")
    if pronunciation_issues > 0:
        insights["common_issues"].append(f"Pronunciation issues in {pronunciation_issues} turn(s)")
    if pacing_issues > 0:
        insights["common_issues"].append(f"Pacing/timing issues in {pacing_issues} turn(s)")

    return insights


def _identify_turn_weakness(turn: dict[str, Any]) -> str:
    """Identify the primary weakness in a turn for coaching purposes."""
    script_similarity = float(turn.get("script_similarity") or 0.0)
    grammar_score = float(turn.get("grammar_score") or 0.0)
    pronunciation_score = float(turn.get("pronunciation_score") or 0.0)
    pacing_score = float(turn.get("pacing_score") or 0.0)

    if script_similarity < 60:
        return "Script accuracy - did not follow the expected statement"
    elif grammar_score < 70:
        return "Grammar and clarity - focus on proper phrasing"
    elif pronunciation_score < 70:
        return "Pronunciation - practice clearer enunciation"
    elif pacing_score < 70:
        return "Pacing and timing - speed up or slow down delivery"
    else:
        return "Overall quality - needs refinement"


def _aggregate_turn_based_evaluation(
    *,
    session: SimSession,
    kpi_config: BatchKPIConfig,
    scenario_steps: Optional[list[CallSimulationScenarioStepResponse]] = None,
) -> tuple[str, int, dict[str, Any], str]:
    csr_turns = _selected_csr_turns_for_scoring(session)
    combined_transcript = " ".join(
        str(item.get("transcript") or item.get("text") or "").strip()
        for item in csr_turns
        if str(item.get("transcript") or item.get("text") or "").strip()
    ).strip()
    spoken_turn_duration = int(round(sum(float(item.get("duration_seconds") or 0.0) for item in csr_turns)))

    if not csr_turns:
        evaluation = _evaluate_submission(
            transcript=combined_transcript,
            audio_duration_seconds=0,
            kpi_config=kpi_config,
            overrides={
                "speech_to_text_accuracy": 0.0,
                "rate_of_speech": 0.0,
                "dead_air_seconds": 0.0,
                "grammar_score": 0.0,
                "pronunciation_score": 0.0,
                "pacing_score": 0.0,
            },
        )
        evaluation["weighted_score"] = 0.0
        evaluation["kpi_score"] = 0.0
        evaluation["scenario_score"] = 0.0
        evaluation["scenario_points_earned"] = 0.0
        evaluation["scenario_points_total"] = 0.0
        evaluation["pass_fail"] = False
        ai_feedback = _build_ai_feedback(
            evaluation=evaluation,
            kpi_config=kpi_config,
            fallback_message="No CSR turn was recorded for this attempt.",
        )
        return combined_transcript, spoken_turn_duration, evaluation, ai_feedback

    speech_accuracy = _average([float(item.get("speech_to_text_accuracy") or 0.0) for item in csr_turns])
    grammar_score = _average([float(item.get("grammar_score") or 0.0) for item in csr_turns])
    pronunciation_score = _average([float(item.get("pronunciation_score") or 0.0) for item in csr_turns])
    pacing_score = _average([float(item.get("pacing_score") or 0.0) for item in csr_turns])
    dead_air_seconds = round(sum(float(item.get("dead_air_seconds") or 0.0) for item in csr_turns), 2)
    total_words = len(combined_transcript.split())
    rate_of_speech = round((total_words / max(spoken_turn_duration, 1)) * 60.0, 2) if spoken_turn_duration else 0.0

    evaluation = _evaluate_submission(
        transcript=combined_transcript,
        audio_duration_seconds=spoken_turn_duration,
        kpi_config=kpi_config,
        overrides={
            "speech_to_text_accuracy": speech_accuracy,
            "rate_of_speech": rate_of_speech,
            "dead_air_seconds": dead_air_seconds,
            "grammar_score": grammar_score,
            "pronunciation_score": pronunciation_score,
            "pacing_score": pacing_score,
            "detected_forbidden_words": sorted(
                {
                    word
                    for item in csr_turns
                    for word in list(item.get("forbidden_matches") or [])
                }
            ),
        },
    )
    estimated_member_duration = 0.0
    if scenario_steps:
        max_recorded_csr_step = max(
            (int(item.get("step_number") or 0) for item in csr_turns),
            default=0,
        )
        estimated_member_duration = sum(
            _estimate_script_duration_seconds(step.script)
            for step in scenario_steps
            if str(step.actor or "").strip().lower() != "csr"
            and int(step.step_number or 0) <= max_recorded_csr_step
        )
    session_level_duration = int(
        round(
            (
                spoken_turn_duration
                + float(dead_air_seconds or 0.0)
                + estimated_member_duration
            )
            if scenario_steps
            else (
                float(session.audio_duration_seconds or 0.0)
                or sum(float(item.get("duration_seconds") or 0.0) for item in _session_turn_logs(session))
                or spoken_turn_duration
            )
        )
    )
    evaluation["aht_actual"] = session_level_duration
    evaluation["aht_score"] = _score_aht(
        session_level_duration,
        int(kpi_config.target_aht_seconds or evaluation.get("aht_target") or 120),
    )
    kpi_weighted_score = _calculate_weighted_score(
        speech_to_text_accuracy=float(evaluation.get("speech_to_text_accuracy") or 0.0),
        aht_score=float(evaluation.get("aht_score") or 0.0),
        rate_of_speech_score=float(evaluation.get("rate_of_speech_score") or 0.0),
        dead_air_score=float(evaluation.get("dead_air_score") or 0.0),
        empathy_score=float(evaluation.get("empathy_score") or 0.0),
        probing_score=float(evaluation.get("probing_score") or 0.0),
        grammar_score=float(evaluation.get("grammar_score") or 0.0),
        pronunciation_score=float(evaluation.get("pronunciation_score") or 0.0),
        pacing_score=float(evaluation.get("pacing_score") or 0.0),
        forbidden_word_penalty=float(evaluation.get("forbidden_penalty") or 0.0),
        kpi_config=kpi_config,
    )
    scenario_points_total = 0.0
    scenario_points_earned = 0.0
    for turn in csr_turns:
        content_score = _calculate_turn_content_score(turn)
        scenario_points_total += float(content_score["point_value"])
        scenario_points_earned += float(content_score["earned_points"])

    scenario_score = round(
        (scenario_points_earned / scenario_points_total) * 100.0,
        2,
    ) if scenario_points_total > 0 else round(kpi_weighted_score, 2)

    overall_weighted_score = round(
        (scenario_score * CONTENT_SCORE_WEIGHT) + (kpi_weighted_score * KPI_SCORE_WEIGHT),
        2,
    ) if scenario_points_total > 0 else round(kpi_weighted_score, 2)

    evaluation["kpi_score"] = round(kpi_weighted_score, 2)
    evaluation["scenario_score"] = round(scenario_score, 2)
    evaluation["scenario_points_earned"] = round(scenario_points_earned, 2)
    evaluation["scenario_points_total"] = round(scenario_points_total, 2)
    evaluation["weighted_score"] = overall_weighted_score
    evaluation["pass_fail"] = evaluation["weighted_score"] >= float(
        kpi_config.passing_score or DEFAULT_PASSING_SCORE
    )
    ai_feedback = _build_ai_feedback(
        evaluation=evaluation,
        kpi_config=kpi_config,
    )
    return combined_transcript, session_level_duration, evaluation, ai_feedback


def _failed_kpi_counts(
    sessions: list[SimSession],
    batch_kpi_config: Optional[BatchKPIConfig] = None,
) -> dict[str, int]:
    kpi_config = batch_kpi_config or _build_default_kpi_config()
    target_ros = float(kpi_config.target_ros_words_per_min or 150.0)
    target_dead_air = float(kpi_config.target_dead_air_seconds or 3.0)

    return {
        "speech_to_text_accuracy": sum(
            1
            for session in sessions
            if session.speech_to_text_accuracy is not None
            and session.speech_to_text_accuracy < 80
        ),
        "grammar": sum(
            1
            for session in sessions
            if session.grammar_score is not None and session.grammar_score < 80
        ),
        "pronunciation": sum(
            1
            for session in sessions
            if session.pronunciation_score is not None
            and session.pronunciation_score < 80
        ),
        "pacing": sum(
            1
            for session in sessions
            if session.pacing_score is not None and session.pacing_score < 80
        ),
        "aht": sum(
            1
            for session in sessions
            if session.aht_actual is not None
            and session.aht_target is not None
            and session.aht_actual > session.aht_target
        ),
        "rate_of_speech": sum(
            1
            for session in sessions
            if session.rate_of_speech is not None
            and _score_target_delta(session.rate_of_speech, target_ros, 95.0) < 80
        ),
        "dead_air": sum(
            1
            for session in sessions
            if session.dead_air_seconds is not None and session.dead_air_seconds > target_dead_air
        ),
        "empathy": sum(1 for session in sessions if (session.empathy_statements_count or 0) == 0),
        "probing": sum(1 for session in sessions if (session.probing_questions_count or 0) == 0),
        "forbidden_words": sum(1 for session in sessions if (session.forbidden_words_count or 0) > 0),
    }
