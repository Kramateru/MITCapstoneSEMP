"""Call simulation coaching, analytics and reporting routes.

Split out of call_simulation_routes.py. Routes register on that module's shared `router`,
which imports this module at its end, so route order and URLs are unchanged.
"""

from __future__ import annotations

from .call_simulation_routes import (  # noqa: F401
    Batch,
    BatchScenarioMapping,
    CallSimulationAssignment,
    CertificateRecord,
    DEFAULT_PASSING_SCORE,
    Depends,
    HTTPException,
    Header,
    Optional,
    Query,
    Request,
    Scenario,
    ScenarioVariation,
    Session,
    SimSession,
    SimSessionCoachingNoteUpdate,
    SimSessionResponse,
    SimSessionTrainerVerdictUpdate,
    User,
    UserRole,
    _average,
    _failed_kpi_counts,
    _get_accessible_batch,
    _get_accessible_session,
    _get_effective_kpi_config,
    _get_latest_sim_session_coaching_logs,
    _get_supabase_call_simulation_feedback_reports,
    _get_trainer_batch_ids,
    _require_trainer,
    _resolve_report_period,
    _serialize_sim_session_response,
    _session_outcome_label,
    _summarize_sim_session_coaching,
    _sync_call_simulation_assignments_for_trainee,
    _sync_call_simulation_certificate,
    _upsert_sim_session_coaching_log,
    auth_utils,
    create_audit_log,
    datetime,
    defaultdict,
    filter_to_supabase_active_users,
    func,
    get_db,
    normalize_competency_status,
    normalize_trainer_verdict_status,
    prune_trainee_activity_certificates,
    router,
    sync_trainee_completion_certificates,
)


# ==================== Coaching ====================


@router.get("/coaching/interactions")
async def get_interaction_history(
    batch_id: Optional[str] = Query(None),
    trainee_id: Optional[str] = Query(None),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    trainer_batch_ids = set(_get_trainer_batch_ids(db, current_user))
    query = db.query(SimSession).filter(SimSession.status.in_(["completed", "failed"]))

    if current_user.role != UserRole.ADMIN:
        if not trainer_batch_ids:
            return {"sessions": []}
        query = query.filter(SimSession.batch_id.in_(trainer_batch_ids))

    if batch_id:
        if current_user.role != UserRole.ADMIN and batch_id not in trainer_batch_ids:
            raise HTTPException(status_code=403, detail="Access denied")
        query = query.filter(SimSession.batch_id == batch_id)

    if trainee_id:
        query = query.filter(SimSession.trainee_id == trainee_id)

    sessions = (
        query.order_by(SimSession.completed_at.desc(), SimSession.created_at.desc(), SimSession.id)
        .offset(skip)
        .limit(limit)
        .all()
    )

    scenario_map = {
        scenario.id: scenario
        for scenario in db.query(Scenario)
        .filter(Scenario.id.in_([session.scenario_id for session in sessions] or ["__none__"]))
        .all()
    }
    trainee_map = {
        user.id: user
        for user in db.query(User)
        .filter(User.id.in_([session.trainee_id for session in sessions] or ["__none__"]))
        .all()
    }
    batch_map = {
        batch.id: batch
        for batch in db.query(Batch)
        .filter(Batch.id.in_([session.batch_id for session in sessions if session.batch_id] or ["__none__"]))
        .all()
    }
    latest_coaching_logs = _get_latest_sim_session_coaching_logs(
        db,
        [session.id for session in sessions],
    )
    feedback_reports = _get_supabase_call_simulation_feedback_reports(
        [session.id for session in sessions]
    )

    payload = []
    for session in sessions:
        scenario = scenario_map.get(session.scenario_id)
        trainee = trainee_map.get(session.trainee_id)
        batch = batch_map.get(session.batch_id) if session.batch_id else None
        coaching_log = latest_coaching_logs.get(session.id)
        payload.append(
            {
                "id": session.id,
                "trainee_id": session.trainee_id,
                "trainee_name": trainee.full_name if trainee else "Unknown",
                "batch_id": session.batch_id,
                "batch_name": batch.name if batch else None,
                "batch_wave_number": batch.wave_number if batch else None,
                "scenario_title": scenario.title if scenario else "Unknown",
                "score": session.weighted_score or 0.0,
                "status": session.status or ("completed" if session.pass_fail else "failed"),
                "outcome_label": _session_outcome_label(session),
                "pass_fail": session.pass_fail,
                "attempt_number": session.attempt_number,
                "audio_url": session.audio_url,
                "audio_duration_seconds": session.audio_duration_seconds,
                "transcript": session.transcript,
                "transcript_log": session.transcript_log or [],
                "turn_logs": session.turn_logs or [],
                "ai_feedback": session.ai_feedback,
                "feedback_report": feedback_reports.get(session.id),
                "coaching_notes": session.coaching_notes,
                "grammar_score": session.grammar_score,
                "pronunciation_score": session.pronunciation_score,
                "pacing_score": session.pacing_score,
                "sentiment_score": session.sentiment_score,
                "keyword_compliance": session.keyword_compliance or {},
                "speech_to_text_accuracy": session.speech_to_text_accuracy,
                "rate_of_speech": session.rate_of_speech,
                "dead_air_seconds": session.dead_air_seconds,
                "forbidden_words_count": session.forbidden_words_count,
                "trainer_verdict_status": normalize_trainer_verdict_status(session.trainer_verdict_status) or "pending",
                "trainer_verdict_notes": session.trainer_verdict_notes,
                "trainer_evaluated_at": session.trainer_evaluated_at.isoformat() if session.trainer_evaluated_at else None,
                "certificate_id": session.certificate_id,
                "coaching_id": coaching_log.coaching_id if coaching_log else None,
                "coaching_status": coaching_log.status if coaching_log else None,
                "coaching_acknowledged_at": coaching_log.acknowledged_at.isoformat() if coaching_log and coaching_log.acknowledged_at else None,
                "completed_at": session.completed_at.isoformat() if session.completed_at else None,
                "created_at": session.created_at.isoformat() if session.created_at else None,
            }
        )

    return {"sessions": payload}


@router.put("/coaching/interactions/{session_id}/notes", response_model=SimSessionResponse)
async def update_coaching_notes(
    session_id: str,
    request: Request,
    note_update: SimSessionCoachingNoteUpdate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    session = _get_accessible_session(db, current_user, session_id)
    session.coaching_notes = note_update.notes.strip()
    _upsert_sim_session_coaching_log(
        db,
        session=session,
        trainer_id=current_user.id,
        notes=session.coaching_notes,
        verdict_status=normalize_trainer_verdict_status(session.trainer_verdict_status) or "pending",
    )
    create_audit_log(
        db,
        user=current_user,
        request=request,
        action_type="trainer_started_coaching",
        module_name="Call Simulation",
        entity_type="sim_session",
        entity_id=session.id,
        description="Trainer saved Call Simulation coaching notes.",
        new_data={"notes_length": len(session.coaching_notes or "")},
        batch_id=session.batch_id,
        trainee_id=session.trainee_id,
        trainer_id=current_user.id,
        session_id=session.id,
        http_status=200,
    )
    db.commit()
    db.refresh(session)
    return _serialize_sim_session_response(db, session)


@router.put("/coaching/interactions/{session_id}/verdict", response_model=SimSessionResponse)
async def update_trainer_verdict(
    session_id: str,
    request: Request,
    verdict_update: SimSessionTrainerVerdictUpdate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    session = _get_accessible_session(db, current_user, session_id)
    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()

    normalized_status = normalize_trainer_verdict_status(verdict_update.verdict_status)
    if normalized_status not in {"pending", "competent", "retake"}:
        raise HTTPException(status_code=400, detail="Invalid verdict status")

    session.trainer_verdict_status = normalized_status
    session.trainer_verdict_notes = (verdict_update.notes or "").strip() or None
    if session.trainer_verdict_notes:
        session.coaching_notes = session.trainer_verdict_notes
    session.trainer_evaluated_by = current_user.id
    session.trainer_evaluated_at = datetime.utcnow()

    _sync_call_simulation_certificate(
        db,
        session=session,
        scenario=scenario,
        issuer_id=current_user.id,
    )

    _upsert_sim_session_coaching_log(
        db,
        session=session,
        trainer_id=current_user.id,
        notes=session.trainer_verdict_notes or session.coaching_notes,
        verdict_status=normalized_status,
    )
    create_audit_log(
        db,
        user=current_user,
        request=request,
        action_type="trainer_finished_coaching",
        module_name="Call Simulation",
        entity_type="sim_session",
        entity_id=session.id,
        description="Trainer submitted a Call Simulation coaching verdict.",
        new_data={
            "verdict_status": normalized_status,
            "has_notes": bool(session.trainer_verdict_notes or session.coaching_notes),
            "certificate_id": session.certificate_id,
        },
        batch_id=session.batch_id,
        trainee_id=session.trainee_id,
        trainer_id=current_user.id,
        session_id=session.id,
        http_status=200,
    )

    db.commit()
    db.refresh(session)
    return _serialize_sim_session_response(db, session)


# ==================== Analytics ====================


@router.get("/analytics/live")
async def get_live_analytics(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    trainer_batch_ids = _get_trainer_batch_ids(db, current_user)
    candidate_trainees: list[User] = []
    if current_user.role == UserRole.ADMIN:
        candidate_trainees = (
            db.query(User)
            .filter(User.role == UserRole.TRAINEE, User.is_active.is_(True))
            .all()
        )
    else:
        accessible_batches = (
            db.query(Batch)
            .filter(Batch.id.in_(trainer_batch_ids or ["__none__"]), Batch.is_active.is_(True))
            .all()
        )
        candidate_lookup: dict[str, User] = {}
        for batch in accessible_batches:
            for trainee in batch.users:
                if trainee.role != UserRole.TRAINEE or not trainee.is_active:
                    continue
                candidate_lookup[trainee.id] = trainee
        candidate_trainees = list(candidate_lookup.values())

    active_trainee_ids = {
        trainee.id
        for trainee in filter_to_supabase_active_users(db, candidate_trainees)
    }
    if not active_trainee_ids:
        return {
            "active_simulations": 0,
            "completed_today": 0,
            "pass_rate": 0.0,
            "total_passed": 0,
            "total_failed": 0,
            "pass_fail_by_batch": [],
            "top_failed_kpis": {},
            "coaching_summary": _summarize_sim_session_coaching({}),
        }

    active_query = db.query(SimSession).filter(SimSession.status == "in_progress")
    complete_query = db.query(SimSession).filter(SimSession.status.in_(["completed", "failed"]))
    active_query = active_query.filter(SimSession.trainee_id.in_(list(active_trainee_ids) or ["__none__"]))
    complete_query = complete_query.filter(SimSession.trainee_id.in_(list(active_trainee_ids) or ["__none__"]))
    if current_user.role != UserRole.ADMIN:
        if not trainer_batch_ids or not active_trainee_ids:
            return {
                "active_simulations": 0,
                "completed_today": 0,
                "pass_rate": 0.0,
                "total_passed": 0,
                "total_failed": 0,
                "pass_fail_by_batch": [],
                "top_failed_kpis": {},
                "coaching_summary": _summarize_sim_session_coaching({}),
            }
        active_query = active_query.filter(SimSession.batch_id.in_(trainer_batch_ids))
        complete_query = complete_query.filter(SimSession.batch_id.in_(trainer_batch_ids))

    active_count = active_query.count()

    today = datetime.utcnow().date()
    completed_today = (
        complete_query.filter(func.date(SimSession.created_at) == today).count()
    )

    completed_sessions = complete_query.all()
    latest_coaching_logs = _get_latest_sim_session_coaching_logs(
        db,
        [session.id for session in completed_sessions],
    )
    total_passed = sum(1 for session in completed_sessions if session.pass_fail)
    total_failed = sum(1 for session in completed_sessions if not session.pass_fail)
    total_sessions = total_passed + total_failed
    pass_rate = round((total_passed / total_sessions) * 100.0, 1) if total_sessions else 0.0

    batch_map = {
        batch.id: batch
        for batch in db.query(Batch)
        .filter(Batch.id.in_(list({session.batch_id for session in completed_sessions if session.batch_id}) or ["__none__"]))
        .all()
    }
    grouped_by_batch: dict[str, list[SimSession]] = defaultdict(list)
    for session in completed_sessions:
        if session.batch_id:
            grouped_by_batch[session.batch_id].append(session)

    pass_fail_by_batch = []
    for batch_id_value, sessions in grouped_by_batch.items():
        passed = sum(1 for session in sessions if session.pass_fail)
        failed = len(sessions) - passed
        batch = batch_map.get(batch_id_value)
        pass_fail_by_batch.append(
            {
                "batch_id": batch_id_value,
                "batch_name": batch.name if batch else "Unknown Batch",
                "passed": passed,
                "failed": failed,
                "pass_rate": round((passed / len(sessions)) * 100.0, 1) if sessions else 0.0,
            }
        )

    live_failed_kpis = _failed_kpi_counts(completed_sessions)

    return {
        "active_simulations": active_count,
        "completed_today": completed_today,
        "pass_rate": pass_rate,
        "total_passed": total_passed,
        "total_failed": total_failed,
        "pass_fail_by_batch": sorted(
            pass_fail_by_batch,
            key=lambda item: item["batch_name"].lower(),
        ),
        "top_failed_kpis": live_failed_kpis,
        "coaching_summary": _summarize_sim_session_coaching(latest_coaching_logs),
    }


@router.get("/analytics/batch/{batch_id}")
async def get_batch_analytics(
    batch_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    batch = _get_accessible_batch(db, current_user, batch_id)

    sessions = (
        db.query(SimSession)
        .filter(
            SimSession.batch_id == batch_id,
            SimSession.status.in_(["completed", "failed"]),
        )
        .order_by(SimSession.created_at.asc())
        .all()
    )

    if not sessions:
        return {
            "batch_id": batch_id,
            "batch_name": batch.name,
            "total_sessions": 0,
            "avg_score": 0.0,
            "pass_rate": 0.0,
            "retakes": 0,
            "total_attempts": 0,
            "top_failed_kpis": {},
            "score_trends": [],
            "ai_feedback_trends": [],
            "attempts_by_trainee": [],
            "coaching_summary": _summarize_sim_session_coaching({}),
        }

    kpi_config = _get_effective_kpi_config(db, batch_id)
    latest_coaching_logs = _get_latest_sim_session_coaching_logs(
        db,
        [session.id for session in sessions],
    )
    total_sessions = len(sessions)
    total_attempts = sum(session.attempt_number or 1 for session in sessions)
    retakes = sum(max((session.attempt_number or 1) - 1, 0) for session in sessions)
    passed = sum(1 for session in sessions if session.pass_fail)
    avg_score = round(
        sum(float(session.weighted_score or 0.0) for session in sessions) / total_sessions,
        1,
    )
    pass_rate = round((passed / total_sessions) * 100.0, 1)

    score_trend_groups: dict[str, list[SimSession]] = defaultdict(list)
    for session in sessions:
        label = session.completed_at.strftime("%b %d") if session.completed_at else session.created_at.strftime("%b %d")
        score_trend_groups[label].append(session)

    score_trends = []
    ai_feedback_trends = []
    for label, grouped_sessions in score_trend_groups.items():
        score_trends.append(
            {
                "date": label,
                "avg_score": round(
                    sum(float(session.weighted_score or 0.0) for session in grouped_sessions)
                    / len(grouped_sessions),
                    1,
                ),
                "sessions": len(grouped_sessions),
            }
        )
        ai_feedback_trends.append(
            {
                "date": label,
                "grammar": round(
                    sum(float(session.grammar_score or 0.0) for session in grouped_sessions)
                    / len(grouped_sessions),
                    1,
                ),
                "pronunciation": round(
                    sum(float(session.pronunciation_score or 0.0) for session in grouped_sessions)
                    / len(grouped_sessions),
                    1,
                ),
                "pacing": round(
                    sum(float(session.pacing_score or 0.0) for session in grouped_sessions)
                    / len(grouped_sessions),
                    1,
                ),
            }
        )

    trainee_map = {
        user.id: user
        for user in db.query(User)
        .filter(User.id.in_([session.trainee_id for session in sessions] or ["__none__"]))
        .all()
    }
    attempts_by_trainee_groups: dict[str, list[SimSession]] = defaultdict(list)
    for session in sessions:
        attempts_by_trainee_groups[session.trainee_id].append(session)

    attempts_by_trainee = []
    for trainee_id, grouped_sessions in attempts_by_trainee_groups.items():
        trainee = trainee_map.get(trainee_id)
        latest_session = grouped_sessions[-1]
        attempts_by_trainee.append(
            {
                "trainee_id": trainee_id,
                "trainee_name": trainee.full_name if trainee else "Unknown",
                "total_sessions": len(grouped_sessions),
                "total_attempts": sum(session.attempt_number or 1 for session in grouped_sessions),
                "avg_score": round(
                    sum(float(session.weighted_score or 0.0) for session in grouped_sessions)
                    / len(grouped_sessions),
                    1,
                ),
                "latest_score": round(float(latest_session.weighted_score or 0.0), 1),
                "latest_pass_fail": bool(latest_session.pass_fail),
            }
        )

    return {
        "batch_id": batch_id,
        "batch_name": batch.name,
        "total_sessions": total_sessions,
        "avg_score": avg_score,
        "pass_rate": pass_rate,
        "retakes": retakes,
        "total_attempts": total_attempts,
        "top_failed_kpis": _failed_kpi_counts(sessions, batch_kpi_config=kpi_config),
        "score_trends": score_trends,
        "ai_feedback_trends": ai_feedback_trends,
        "coaching_summary": _summarize_sim_session_coaching(latest_coaching_logs),
        "attempts_by_trainee": sorted(
            attempts_by_trainee,
            key=lambda item: item["trainee_name"].lower(),
        ),
    }


# ==================== Reporting ====================


@router.get("/reports/batch/{batch_id}")
async def get_batch_report(
    batch_id: str,
    month: Optional[int] = Query(None, ge=1, le=12),
    year: Optional[int] = Query(None, ge=2020),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    batch = _get_accessible_batch(db, current_user, batch_id)
    start_date, end_date, period_label = _resolve_report_period(month=month, year=year)

    trainees = [user for user in batch.users if user.role == UserRole.TRAINEE]
    trainee_ids = [user.id for user in trainees]
    did_prune_certificates = False
    for trainee_id in trainee_ids:
        sync_trainee_completion_certificates(db, trainee_id)
        did_prune_certificates = (
            prune_trainee_activity_certificates(db, trainee_id) > 0
            or did_prune_certificates
        )
    if did_prune_certificates:
        db.commit()

    session_query = db.query(SimSession).filter(
        SimSession.batch_id == batch_id,
        SimSession.status.in_(["completed", "failed"]),
    )
    if start_date and end_date:
        session_query = session_query.filter(
            SimSession.created_at >= start_date,
            SimSession.created_at <= end_date,
        )
    sessions = session_query.order_by(SimSession.created_at.desc()).all()

    mappings = (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.batch_id == batch_id,
            BatchScenarioMapping.is_active == True,
        )
        .order_by(BatchScenarioMapping.assigned_at.desc())
        .all()
    )
    scenario_ids = [mapping.scenario_id for mapping in mappings]
    active_assignments = (
        db.query(CallSimulationAssignment)
        .filter(
            CallSimulationAssignment.batch_id == batch_id,
            CallSimulationAssignment.scenario_id.in_(scenario_ids or ["__none__"]),
            CallSimulationAssignment.is_active == True,
        )
        .all()
    )
    assigned_counts_by_scenario: dict[str, int] = defaultdict(int)
    assigned_pairs: set[tuple[str, str]] = set()
    for assignment in active_assignments:
        pair = (assignment.scenario_id, assignment.trainee_id)
        if pair in assigned_pairs:
            continue
        assigned_pairs.add(pair)
        assigned_counts_by_scenario[assignment.scenario_id] += 1

    scenarios = {
        scenario.id: scenario
        for scenario in db.query(Scenario).filter(Scenario.id.in_(scenario_ids or ["__none__"])).all()
    }
    variations_by_scenario: dict[str, list[ScenarioVariation]] = defaultdict(list)
    for variation in (
        db.query(ScenarioVariation)
        .filter(
            ScenarioVariation.scenario_id.in_(scenario_ids or ["__none__"]),
            ScenarioVariation.is_active == True,
        )
        .order_by(ScenarioVariation.created_at.asc())
        .all()
    ):
        variations_by_scenario[variation.scenario_id].append(variation)

    sessions_by_scenario: dict[str, list[SimSession]] = defaultdict(list)
    sessions_by_trainee: dict[str, list[SimSession]] = defaultdict(list)
    for session in sessions:
        sessions_by_scenario[session.scenario_id].append(session)
        sessions_by_trainee[session.trainee_id].append(session)

    scenario_performance = []
    for mapping in mappings:
        scenario = scenarios.get(mapping.scenario_id)
        if not scenario:
            continue
        scenario_sessions = sessions_by_scenario.get(scenario.id, [])
        completed_sessions = len(scenario_sessions)
        passed_sessions = sum(1 for session in scenario_sessions if session.pass_fail)
        unique_takers = len({session.trainee_id for session in scenario_sessions})
        variations = variations_by_scenario.get(scenario.id, [])
        scenario_performance.append(
            {
                "scenario_id": scenario.id,
                "title": scenario.title,
                "members_assigned": assigned_counts_by_scenario.get(scenario.id, 0),
                "unique_takers": unique_takers,
                "csr_response_count": len(variations),
                "variation_scores": [
                    {
                        "actor_name": variation.actor_name,
                        "score": variation.score,
                    }
                    for variation in variations
                ],
                "completed_sessions": completed_sessions,
                "passed_sessions": passed_sessions,
                "average_score": round(
                    sum(float(session.weighted_score or 0.0) for session in scenario_sessions) / completed_sessions,
                    1,
                )
                if completed_sessions
                else 0.0,
                "pass_rate": round((passed_sessions / completed_sessions) * 100.0, 1)
                if completed_sessions
                else 0.0,
                "latest_attempt_at": max(
                    (
                        session.completed_at or session.created_at
                        for session in scenario_sessions
                        if session.completed_at or session.created_at
                    ),
                    default=None,
                ),
            }
        )

    trainee_performance = []
    for trainee in trainees:
        trainee_sessions = sessions_by_trainee.get(trainee.id, [])
        completed_sessions = len(trainee_sessions)
        passed_sessions = sum(1 for session in trainee_sessions if session.pass_fail)
        trainee_performance.append(
            {
                "trainee_id": trainee.id,
                "trainee_name": trainee.full_name,
                "total_sessions": completed_sessions,
                "retakes": sum(max((session.attempt_number or 1) - 1, 0) for session in trainee_sessions),
                "average_score": round(
                    sum(float(session.weighted_score or 0.0) for session in trainee_sessions) / completed_sessions,
                    1,
                )
                if completed_sessions
                else 0.0,
                "pass_rate": round((passed_sessions / completed_sessions) * 100.0, 1)
                if completed_sessions
                else 0.0,
                "latest_attempt_at": max(
                    (
                        session.completed_at or session.created_at
                        for session in trainee_sessions
                        if session.completed_at or session.created_at
                    ),
                    default=None,
                ),
            }
        )

    total_sessions = len(sessions)
    passed_sessions = sum(1 for session in sessions if session.pass_fail)
    report_kpi_config = _get_effective_kpi_config(db, batch_id)
    latest_coaching_logs = _get_latest_sim_session_coaching_logs(
        db,
        [session.id for session in sessions],
    )

    return {
        "batch_id": batch.id,
        "batch_name": batch.name,
        "wave_number": batch.wave_number,
        "period": period_label,
        "summary": {
            "total_trainees": len(trainees),
            "active_scenarios": len(scenario_performance),
            "total_sessions": total_sessions,
            "average_score": round(
                sum(float(session.weighted_score or 0.0) for session in sessions) / total_sessions,
                1,
            )
            if total_sessions
            else 0.0,
            "pass_rate": round((passed_sessions / total_sessions) * 100.0, 1)
            if total_sessions
            else 0.0,
            "retakes": sum(max((session.attempt_number or 1) - 1, 0) for session in sessions),
            "passing_score": float(report_kpi_config.passing_score or DEFAULT_PASSING_SCORE),
        },
        "kpi_scores": {
            "speech_to_text_accuracy": _average(
                [float(session.speech_to_text_accuracy) for session in sessions if session.speech_to_text_accuracy is not None]
            ),
            "grammar": _average(
                [float(session.grammar_score) for session in sessions if session.grammar_score is not None]
            ),
            "pronunciation": _average(
                [float(session.pronunciation_score) for session in sessions if session.pronunciation_score is not None]
            ),
            "pacing": _average(
                [float(session.pacing_score) for session in sessions if session.pacing_score is not None]
            ),
            "rate_of_speech": _average(
                [float(session.rate_of_speech) for session in sessions if session.rate_of_speech is not None]
            ),
            "dead_air": _average(
                [float(session.dead_air_seconds) for session in sessions if session.dead_air_seconds is not None]
            ),
        },
        "top_failed_kpis": _failed_kpi_counts(sessions, batch_kpi_config=report_kpi_config),
        "coaching_summary": _summarize_sim_session_coaching(latest_coaching_logs),
        "scenario_performance": sorted(
            scenario_performance,
            key=lambda item: (item["completed_sessions"], item["title"].lower()),
            reverse=True,
        ),
        "trainee_performance": sorted(
            trainee_performance,
            key=lambda item: (item["average_score"], item["trainee_name"].lower()),
            reverse=True,
        ),
    }


@router.get("/reports/trainee/{trainee_id}")
async def get_trainee_report(
    trainee_id: str,
    month: Optional[int] = Query(None, ge=1, le=12),
    year: Optional[int] = Query(None, ge=2020),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    if current_user.role == UserRole.TRAINEE and current_user.id != trainee_id:
        raise HTTPException(status_code=403, detail="Access denied")

    trainee = db.query(User).filter(User.id == trainee_id, User.role == UserRole.TRAINEE).first()
    if not trainee:
        raise HTTPException(status_code=404, detail="Trainee not found")

    if current_user.role == UserRole.TRAINER:
        trainer_batch_ids = set(_get_trainer_batch_ids(db, current_user))
        trainee_batch_ids = {batch.id for batch in trainee.batches}
        if not trainer_batch_ids.intersection(trainee_batch_ids):
            raise HTTPException(status_code=403, detail="Access denied")

    did_sync_assignments = _sync_call_simulation_assignments_for_trainee(db, trainee)
    if did_sync_assignments:
        db.commit()

    sync_trainee_completion_certificates(db, trainee_id)
    if prune_trainee_activity_certificates(db, trainee_id):
        db.commit()

    active_scenario_ids = [
        scenario_id
        for (scenario_id,) in (
            db.query(CallSimulationAssignment.scenario_id)
            .filter(
                CallSimulationAssignment.trainee_id == trainee_id,
                CallSimulationAssignment.is_active == True,
            )
            .all()
        )
    ]

    start_date, end_date, period_label = _resolve_report_period(month=month, year=year)
    query = db.query(SimSession).filter(
        SimSession.trainee_id == trainee_id,
        SimSession.status.in_(["completed", "failed"]),
        SimSession.scenario_id.in_(active_scenario_ids or ["__none__"]),
    )
    if start_date and end_date:
        query = query.filter(
            SimSession.created_at >= start_date,
            SimSession.created_at <= end_date,
        )
    sessions = query.order_by(SimSession.created_at.desc()).all()

    scenario_ids = [session.scenario_id for session in sessions if session.scenario_id]
    scenario_titles = {
        scenario.id: scenario.title
        for scenario in db.query(Scenario).filter(Scenario.id.in_(scenario_ids or ["__none__"])).all()
    }

    sessions_by_scenario: dict[str, list[SimSession]] = defaultdict(list)
    for session in sessions:
        sessions_by_scenario[session.scenario_id].append(session)

    scenario_performance = []
    for scenario_id, scenario_sessions in sessions_by_scenario.items():
        completed_sessions = len(scenario_sessions)
        passed_sessions = sum(1 for session in scenario_sessions if session.pass_fail)
        scenario_performance.append(
            {
                "scenario_id": scenario_id,
                "title": scenario_titles.get(scenario_id, "Unknown Scenario"),
                "attempts": completed_sessions,
                "average_score": round(
                    sum(float(session.weighted_score or 0.0) for session in scenario_sessions) / completed_sessions,
                    1,
                )
                if completed_sessions
                else 0.0,
                "best_score": round(
                    max(float(session.weighted_score or 0.0) for session in scenario_sessions),
                    1,
                )
                if completed_sessions
                else 0.0,
                "pass_rate": round((passed_sessions / completed_sessions) * 100.0, 1)
                if completed_sessions
                else 0.0,
                "latest_attempt_at": max(
                    (
                        session.completed_at or session.created_at
                        for session in scenario_sessions
                        if session.completed_at or session.created_at
                    ),
                    default=None,
                ),
            }
        )

    total_sessions = len(sessions)
    passed_sessions = sum(1 for session in sessions if session.pass_fail)
    batch_id = sessions[0].batch_id if sessions else next((batch.id for batch in trainee.batches), None)
    report_kpi_config = _get_effective_kpi_config(db, batch_id)
    latest_coaching_logs = _get_latest_sim_session_coaching_logs(
        db,
        [session.id for session in sessions],
    )
    visible_session_ids = [session.id for session in sessions]
    call_simulation_certificates = (
        db.query(CertificateRecord)
        .filter(
            CertificateRecord.trainee_id == trainee_id,
            CertificateRecord.source_type == "call_simulation_session",
            CertificateRecord.source_id.in_(visible_session_ids or ["__none__"]),
        )
        .order_by(CertificateRecord.issued_at.desc())
        .all()
    )

    return {
        "trainee_id": trainee.id,
        "trainee_name": trainee.full_name,
        "period": period_label,
        "summary": {
            "total_sessions": total_sessions,
            "average_score": round(
                sum(float(session.weighted_score or 0.0) for session in sessions) / total_sessions,
                1,
            )
            if total_sessions
            else 0.0,
            "pass_rate": round((passed_sessions / total_sessions) * 100.0, 1)
            if total_sessions
            else 0.0,
            "retakes": sum(max((session.attempt_number or 1) - 1, 0) for session in sessions),
            "latest_score": round(float(sessions[0].weighted_score or 0.0), 1) if sessions else 0.0,
            "passing_score": float(report_kpi_config.passing_score or DEFAULT_PASSING_SCORE),
            "assigned_batches": [
                {
                    "batch_id": batch.id,
                    "batch_name": batch.name,
                    "wave_number": batch.wave_number,
                }
                for batch in trainee.batches
                if current_user.role != UserRole.TRAINER or batch.created_by == current_user.id
            ],
        },
        "kpi_scores": {
            "speech_to_text_accuracy": _average(
                [float(session.speech_to_text_accuracy) for session in sessions if session.speech_to_text_accuracy is not None]
            ),
            "grammar": _average(
                [float(session.grammar_score) for session in sessions if session.grammar_score is not None]
            ),
            "pronunciation": _average(
                [float(session.pronunciation_score) for session in sessions if session.pronunciation_score is not None]
            ),
            "pacing": _average(
                [float(session.pacing_score) for session in sessions if session.pacing_score is not None]
            ),
            "rate_of_speech": _average(
                [float(session.rate_of_speech) for session in sessions if session.rate_of_speech is not None]
            ),
            "dead_air": _average(
                [float(session.dead_air_seconds) for session in sessions if session.dead_air_seconds is not None]
            ),
        },
        "top_failed_kpis": _failed_kpi_counts(sessions, batch_kpi_config=report_kpi_config),
        "coaching_summary": _summarize_sim_session_coaching(latest_coaching_logs),
        "scenario_performance": sorted(
            scenario_performance,
            key=lambda item: (item["average_score"], item["title"].lower()),
            reverse=True,
        ),
        "recent_sessions": [
            {
                "session_id": session.id,
                "scenario_title": scenario_titles.get(session.scenario_id, "Unknown Scenario"),
                "score": float(session.weighted_score or 0.0),
                "status": "Passed" if session.pass_fail else "Retake Required",
                "attempt_number": session.attempt_number,
                "created_at": session.created_at.isoformat() if session.created_at else None,
                "audio_url": session.audio_url,
                "ai_feedback": session.ai_feedback,
                "trainer_verdict_status": normalize_trainer_verdict_status(session.trainer_verdict_status) or "pending",
                "certificate_id": session.certificate_id,
                "coaching_id": latest_coaching_logs.get(session.id).coaching_id if latest_coaching_logs.get(session.id) else None,
                "coaching_status": latest_coaching_logs.get(session.id).status if latest_coaching_logs.get(session.id) else None,
                "coaching_acknowledged_at": latest_coaching_logs.get(session.id).acknowledged_at.isoformat() if latest_coaching_logs.get(session.id) and latest_coaching_logs.get(session.id).acknowledged_at else None,
            }
            for session in sessions[:10]
        ],
        "coaching_logs": [
            {
                "id": log.id,
                "coaching_id": log.coaching_id,
                "sim_session_id": log.sim_session_id,
                "status": log.status,
                "competency_status": normalize_competency_status(log.competency_status),
                "trainer_remarks": log.trainer_remarks,
                "acknowledged_at": log.acknowledged_at.isoformat() if log.acknowledged_at else None,
                "created_at": log.created_at.isoformat() if log.created_at else None,
            }
            for log in latest_coaching_logs.values()
        ],
        "certificates": [
            {
                "certificate_id": certificate.id,
                "certificate_no": certificate.certificate_no,
                "scenario_session_id": certificate.source_id,
                "issued_at": certificate.issued_at.isoformat() if certificate.issued_at else None,
            }
            for certificate in call_simulation_certificates
        ],
    }
