"""Call simulation trainee session routes: available scenarios, TTS, start, turns, feedback, finalize, retake.

Split out of call_simulation_routes.py. Routes register on that module's shared `router`,
which imports this module at its end, so route order and URLs are unchanged.
"""

from __future__ import annotations

from ..services.call_simulation.audio import _find_reusable_generated_audio
from .call_simulation_routes import (  # noqa: F401
    Any,
    Batch,
    BatchKPIConfig,
    BatchScenarioMapping,
    Body,
    CallSimulationAssignment,
    CallSimulationAudioAsset,
    CallSimulationEvent,
    DEFAULT_MAX_ATTEMPTS,
    DEFAULT_PASSING_SCORE,
    Depends,
    File,
    Form,
    HTTPException,
    Header,
    Optional,
    Query,
    Request,
    Scenario,
    ScenarioFlow,
    ScenarioVariation,
    Session,
    SessionResponseRecord,
    SimSession,
    SimSessionCompleteRequest,
    SimSessionCreate,
    SimSessionResponse,
    SimSessionStartResponse,
    SimSessionTurnResponse,
    SuccessResponse,
    TURN_REPEAT_PROMPT,
    UploadFile,
    User,
    UserRole,
    _aggregate_turn_based_evaluation,
    _analyze_sentiment_score,
    _apply_call_scenario_passing_score,
    _apply_evaluation_to_session,
    _broadcast_call_simulation_completion,
    _build_ai_feedback,
    _build_audio_data_url,
    _build_keyword_compliance_summary,
    _build_scenario_assignment_summaries,
    _build_scenario_steps,
    _build_session_start_response,
    _calculate_turn_content_score,
    _coerce_audio_bytes,
    _collect_session_audio_urls,
    _count_scenario_groups,
    _count_turn_attempts_for_step,
    _create_call_simulation_audio_asset_record,
    _deactivate_call_simulation_audio_asset_record,
    _determine_repeat_requirement,
    _estimate_script_duration_seconds,
    _evaluate_submission,
    _extract_member_speech_from_events,
    _find_active_call_simulation_audio_asset,
    _find_keyword_matches,
    _format_asr_provider_label,
    _generate_coaching_insights,
    _get_accessible_session,
    _get_active_call_simulation_assignment,
    _get_effective_kpi_config,
    _get_latest_sim_session_coaching_logs,
    _get_owned_scenario_for_audio_management,
    _is_csr_actor,
    _is_stored_call_simulation_audio_public_url,
    _is_supabase_storage_public_url,
    _log_call_simulation_audio_action,
    _normalize_json_object,
    _normalize_optional_url,
    _persist_trainer_call_audio_settings,
    _read_step_actor_label,
    _read_step_point_value,
    _read_step_scenario_label,
    _require_trainee,
    _resolve_call_assignment_max_attempts,
    _resolve_call_scenario_passing_score,
    _resolve_call_simulation_assignment_trainer_id,
    _resolve_call_simulation_step_audio_url,
    _resolve_initial_csr_step_number,
    _resolve_next_pending_csr_step_number,
    _selected_csr_turns_for_scoring,
    _serialize_call_simulation_audio_asset,
    _serialize_sim_session_response,
    _session_transcript_log,
    _session_turn_logs,
    _sync_call_simulation_assignments_for_trainee,
    _sync_call_simulation_certificate,
    _sync_sim_floor_assignments_for_trainee,
    _validate_call_simulation_launch_assets,
    assess_audio_submission,
    auth_utils,
    b64decode,
    create_audit_log,
    datetime,
    defaultdict,
    func,
    gemini_tts_engine,
    generate_evaluation_feedback,
    get_db,
    get_supabase_client,
    get_tts_service,
    logger,
    logging,
    normalize_trainer_verdict_status,
    notify_call_simulation_completion,
    os,
    re,
    router,
    text,
    text_to_speech,
    text_to_speech_for_persistence,
    uuid,
)


# ==================== Trainee Simulation ====================


@router.get("/available")
async def get_available_scenarios(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)

    did_sync_assignments = _sync_call_simulation_assignments_for_trainee(db, current_user)
    if did_sync_assignments:
        db.commit()

    assignments = (
        db.query(CallSimulationAssignment)
        .filter(
            CallSimulationAssignment.trainee_id == current_user.id,
            CallSimulationAssignment.is_active == True,
        )
        .order_by(CallSimulationAssignment.assigned_at.desc(), CallSimulationAssignment.updated_at.desc())
        .all()
    )
    if not assignments:
        return {"scenarios": []}

    scenario_ids = [assignment.scenario_id for assignment in assignments]
    trainer_ids = [assignment.assigned_by for assignment in assignments if assignment.assigned_by]
    batch_ids = [assignment.batch_id for assignment in assignments if assignment.batch_id]
    scenarios = {
        scenario.id: scenario
        for scenario in db.query(Scenario)
        .filter(
            Scenario.id.in_(scenario_ids),
            Scenario.is_published == True,
        )
        .all()
    }
    trainers = {
        trainer.id: trainer
        for trainer in db.query(User)
        .filter(User.id.in_(trainer_ids or ["__none__"]))
        .all()
    }
    batches = {
        batch.id: batch
        for batch in db.query(Batch)
        .filter(Batch.id.in_(batch_ids or ["__none__"]))
        .all()
    }
    kpi_configs_by_batch = {
        config.batch_id: config
        for config in db.query(BatchKPIConfig)
        .filter(BatchKPIConfig.batch_id.in_(batch_ids or ["__none__"]))
        .all()
    }
    mappings = (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.scenario_id.in_(scenario_ids),
            BatchScenarioMapping.is_active == True,
        )
        .all()
    )
    scenario_sessions = (
        db.query(SimSession)
        .filter(
            SimSession.trainee_id == current_user.id,
            SimSession.scenario_id.in_(scenario_ids),
        )
        .order_by(SimSession.created_at.desc())
        .all()
    )
    sessions_by_scenario: dict[str, list[SimSession]] = defaultdict(list)
    for session in scenario_sessions:
        sessions_by_scenario[session.scenario_id].append(session)
    latest_coaching_logs = _get_latest_sim_session_coaching_logs(
        db,
        [session.id for session in scenario_sessions],
    )

    scenarios_payload: list[dict[str, Any]] = []
    for assignment in assignments:
        scenario = scenarios.get(assignment.scenario_id)
        if not scenario:
            continue

        scenario_steps = _build_scenario_steps(scenario)
        assigned_batches = _build_scenario_assignment_summaries(
            db,
            scenario.id,
            mappings=[
                candidate
                for candidate in mappings
                if candidate.scenario_id == scenario.id
            ],
        )
        variation_count = (
            db.query(ScenarioVariation)
            .filter(
                ScenarioVariation.scenario_id == scenario.id,
                ScenarioVariation.is_active == True,
            )
            .count()
        )
        trainee_sessions = [
            session
            for session in sessions_by_scenario.get(scenario.id, [])
            if not assignment.batch_id or session.batch_id in {assignment.batch_id, None}
        ]
        configured_max_attempts = _resolve_call_assignment_max_attempts(
            assignment,
            scenario=scenario,
            fallback=DEFAULT_MAX_ATTEMPTS,
        )
        latest_session = trainee_sessions[0] if trainee_sessions else None
        latest_coaching_log = latest_coaching_logs.get(latest_session.id) if latest_session else None
        normalized_verdict = (
            normalize_trainer_verdict_status(latest_session.trainer_verdict_status)
            if latest_session
            else "pending"
        ) or "pending"
        active_session = next((session for session in trainee_sessions if session.status == "in_progress"), None)
        completion_locked = bool(
            latest_session
            and (
                normalized_verdict == "competent"
                or (latest_session.pass_fail and normalized_verdict != "retake")
                or latest_session.certificate_id
            )
        )
        can_retake = False
        launch_blocked = False
        launch_block_reason: Optional[str] = None
        remaining_attempts: Optional[int] = None

        if latest_session:
            latest_attempt_number = int(latest_session.attempt_number or 1)
            latest_max_attempts = configured_max_attempts
            remaining_attempts = max(latest_max_attempts - latest_attempt_number, 0)

            if latest_session.status == "in_progress":
                launch_block_reason = "A call attempt is already in progress. Resume the softphone to continue."
            elif completion_locked:
                launch_blocked = True
                launch_block_reason = "This Call Simulation is already completed. Review your certificate instead of launching a new attempt."
            elif not latest_session.pass_fail:
                if latest_coaching_log and latest_coaching_log.status == "sent":
                    launch_blocked = True
                    launch_block_reason = "Acknowledge the trainer coaching notes before retaking this simulation."
                elif latest_attempt_number >= latest_max_attempts:
                    launch_blocked = True
                    launch_block_reason = "Maximum retake attempts reached for this Call Simulation."
                else:
                    can_retake = True

        if not launch_blocked:
            try:
                _validate_call_simulation_launch_assets(scenario, scenario_steps)
            except HTTPException as exc:
                launch_blocked = True
                launch_block_reason = str(exc.detail)

        scenario_batch = batches.get(assignment.batch_id) if assignment.batch_id else None
        effective_kpi_config = kpi_configs_by_batch.get(assignment.batch_id) if assignment.batch_id else None
        passing_score = _resolve_call_scenario_passing_score(
            scenario,
            float(effective_kpi_config.passing_score or DEFAULT_PASSING_SCORE)
            if effective_kpi_config
            else DEFAULT_PASSING_SCORE,
        )

        scenarios_payload.append(
            {
                "id": scenario.id,
                "assignment_id": assignment.id,
                "assigned_at": assignment.assigned_at.isoformat() if assignment.assigned_at else None,
                "assigned_by_id": assignment.assigned_by,
                "assigned_by_name": trainers.get(assignment.assigned_by).full_name
                if trainers.get(assignment.assigned_by)
                else None,
                "assignment_batch_id": assignment.batch_id,
                "assignment_batch_name": scenario_batch.name
                if scenario_batch
                else None,
                "assignment_wave_number": scenario_batch.wave_number
                if scenario_batch
                else None,
                "title": scenario.title,
                "topic": str(
                    _normalize_json_object(scenario.call_simulation_config).get("topic")
                    or scenario.title
                    or "Call scenario"
                ),
                "description": scenario.description,
                "concept": scenario.concept,
                "difficulty": scenario.difficulty.value if scenario.difficulty else None,
                "estimated_duration": scenario.estimated_duration,
                "expected_duration_seconds": (
                    scenario.estimated_duration
                    or int(sum(_estimate_script_duration_seconds(step.script) for step in scenario_steps))
                )
                if scenario_steps
                else scenario.estimated_duration,
                "variation_count": variation_count,
                "scenario_groups_count": _count_scenario_groups(scenario_steps),
                "steps_count": len(scenario_steps),
                "passing_score": passing_score,
                "assigned_batches": [
                    {
                        "batch_id": summary.batch_id,
                        "batch_name": summary.batch_name,
                        "wave_number": summary.wave_number,
                        "assigned_at": summary.assigned_at.isoformat() if summary.assigned_at else None,
                    }
                    for summary in assigned_batches
                ],
                "attempt_count": len(trainee_sessions),
                "max_attempts": configured_max_attempts,
                "retake_required": bool(normalized_verdict == "retake" or can_retake),
                "competent": completion_locked,
                "latest_score": float(latest_session.weighted_score or 0.0) if latest_session else 0.0,
                "latest_session_id": latest_session.id if latest_session else None,
                "latest_status": latest_session.status if latest_session else None,
                "latest_completed_at": latest_session.completed_at.isoformat()
                if latest_session and latest_session.completed_at
                else None,
                "active_session_id": active_session.id if active_session else None,
                "latest_certificate_id": latest_session.certificate_id if latest_session else None,
                "can_retake": can_retake,
                "remaining_attempts": remaining_attempts,
                "launch_blocked": launch_blocked,
                "launch_block_reason": launch_block_reason,
            }
        )

    return {"scenarios": scenarios_payload}


@router.api_route("/tts", methods=["GET", "POST"])
async def synthesize_member_speech(
    text: str = Query(...),
    persist: bool = Query(False),
    require_supabase: bool = Query(False),
    scenario_id: Optional[str] = Query(None),
    step_number: Optional[int] = Query(None, ge=1),
    asset_kind: str = Query("member-step"),
    replace_audio_url: Optional[str] = Query(None),
    voice: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    is_trainer_request = current_user.role in [UserRole.ADMIN, UserRole.TRAINER]
    if not is_trainer_request and current_user.role != UserRole.TRAINEE:
        raise HTTPException(status_code=403, detail="Call Simulation access required")

    normalized_text = text.strip()
    if not normalized_text:
        raise HTTPException(status_code=400, detail="Text is required")

    browser_fallback_message = "AI voice is using browser fallback mode."
    strict_persistence_message = (
        "Generated speech must be saved to supported storage, but that upload did not complete."
    )
    storage_warning: Optional[str] = None

    if persist and not get_tts_service().is_available():
        if require_supabase:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Server-side TTS is unavailable. Configure GOOGLE_API_KEY or GEMINI_API_KEY, "
                    "OPENAI_API_KEY, or AZURE_SPEECH_KEY/AZURE_SPEECH_REGION for deployed speech generation."
                ),
            )
        logger.warning(
            "Server-side TTS unavailable for optional persistence request. Falling back to browser audio inline."
        )
        storage_warning = (
            "Server-side TTS is unavailable. Generated speech is returned inline for draft playback."
        )
        persist = False

    try:
        audio_result = None
        if persist and is_trainer_request:
            # Same text and same voice already generated: reuse those bytes instead of synthesizing again.
            reused = await _find_reusable_generated_audio(
                db, trainer_id=str(current_user.id), text_value=normalized_text, voice_name=voice
            )
            if reused:
                audio_result = {
                    "audio_url": None,
                    "audio_base64": None,
                    "audio_bytes": reused["audio_bytes"],
                    "audio_content_type": reused["content_type"],
                    "audio_extension": reused["extension"],
                    "duration": reused["duration"],
                    "provider": reused["provider"],
                    "error": None,
                }
        if audio_result is None:
            synthesis_fn = text_to_speech_for_persistence if persist else text_to_speech
            audio_result = await synthesis_fn(
                normalized_text,
                voice_name=(voice or "").strip() or "Puck",
                speaking_style="professional",
            )
    except Exception as exc:
        if persist:
            logger.warning("Call simulation TTS synthesis failed for persisted audio: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="Generated speech could not be synthesized, so no Supabase audio was saved.",
            )
        logger.warning("Call simulation TTS synthesis failed. Browser fallback will be used: %s", exc)
        audio_result = {
            "audio_url": None,
            "audio_base64": None,
            "audio_bytes": None,
            "audio_content_type": "audio/wav",
            "audio_extension": "wav",
            "duration": 0,
            "provider": "browser_fallback",
            "error": str(exc),
            "fallback_mode": "browser",
        }

    audio_url = str(audio_result.get("audio_url") or "").strip() or None
    audio_base64 = str(audio_result.get("audio_base64") or "").strip() or None
    audio_bytes = _coerce_audio_bytes(audio_result.get("audio_bytes"))
    audio_content_type = str(audio_result.get("audio_content_type") or "audio/wav").strip() or "audio/wav"
    audio_extension = re.sub(r"[^a-z0-9]+", "", str(audio_result.get("audio_extension") or "wav").lower()) or "wav"
    duration = float(audio_result.get("duration") or 0.0)
    provider = str(audio_result.get("provider") or "").strip() or ("gemini" if gemini_tts_engine.is_available() else "browser_fallback")
    provider_error = str(audio_result.get("error") or "").strip() or None
    # Local Kitten audio reports "kitten_tts:<voice>"; cloud audio uses the requested Gemini voice.
    voice_label = provider.split(":", 1)[1] if provider.startswith("kitten_tts:") else "Puck"
    fallback_mode = str(audio_result.get("fallback_mode") or "").strip() or None

    storage_mode = "inline"
    audio_asset: Optional[CallSimulationAudioAsset] = None
    normalized_asset_kind = str(asset_kind or "").strip().lower() or "member-step"
    persisted_scenario: Optional[Scenario] = None
    persisted_flow_step: Optional[ScenarioFlow] = None
    persisted_script_flow_index: Optional[int] = None
    persisted_script_flow_rows: Optional[list[dict[str, Any]]] = None
    resolved_asset_owner_id = str(current_user.id)

    if persist:
        if normalized_asset_kind not in {"member-step", "ringer", "hold", "scenario-ringer", "scenario-hold"}:
            raise HTTPException(status_code=400, detail="Unsupported Call Simulation audio asset type")
        supabase = get_supabase_client()
        if not supabase.is_available:
            if require_supabase:
                raise HTTPException(status_code=503, detail=strict_persistence_message)
            supabase = None
            storage_warning = (
                "Supabase storage is unavailable. Generated speech will be returned as inline audio for draft playback."
            )

        normalized_replace_audio_url = _normalize_optional_url(replace_audio_url)
        scenario_segment = "draft"
        if is_trainer_request:
            if normalized_asset_kind in {"ringer", "hold"}:
                scenario_segment = "global"
            elif scenario_id:
                persisted_scenario = _get_owned_scenario_for_audio_management(db, current_user, scenario_id)
                scenario_segment = persisted_scenario.id
                if normalized_asset_kind == "member-step" and step_number is not None:
                    persisted_flow_step = next(
                        (
                            step
                            for step in list(getattr(persisted_scenario, "flow_steps", []) or [])
                            if int(step.step_number or 0) == int(step_number)
                        ),
                        None,
                    )
        else:
            if current_user.role != UserRole.TRAINEE:
                raise HTTPException(status_code=403, detail="Only trainees or trainers can persist Call Simulation member audio.")
            if normalized_asset_kind != "member-step":
                raise HTTPException(status_code=403, detail="Trainees can only persist Member AI step audio.")
            if not scenario_id or step_number is None:
                raise HTTPException(status_code=400, detail="Scenario and step details are required to persist trainee member audio.")

            persisted_scenario = (
                db.query(Scenario)
                .filter(
                    Scenario.id == scenario_id,
                    Scenario.is_published == True,
                )
                .first()
            )
            if not persisted_scenario:
                raise HTTPException(status_code=404, detail="Scenario not found")

            assignment = _get_active_call_simulation_assignment(
                db,
                trainee_id=current_user.id,
                scenario_id=persisted_scenario.id,
            )
            if not assignment:
                raise HTTPException(status_code=403, detail="Scenario is not assigned to your trainee workspace")

            persisted_step = next(
                (
                    step
                    for step in _build_scenario_steps(persisted_scenario)
                    if int(step.step_number or 0) == int(step_number)
                ),
                None,
            )
            if not persisted_step or persisted_step.actor != "member":
                raise HTTPException(status_code=400, detail="Only Member AI steps can generate persisted playback audio.")

            scenario_segment = persisted_scenario.id
            resolved_asset_owner_id = str(
                assignment.assigned_by
                or persisted_scenario.created_by
                or _resolve_call_simulation_assignment_trainer_id(
                    db,
                    scenario=persisted_scenario,
                )
                or ""
            ).strip()
            if not resolved_asset_owner_id:
                raise HTTPException(status_code=503, detail="A trainer owner could not be resolved for this Call Simulation audio asset.")

            persisted_flow_step = next(
                (
                    step
                    for step in list(getattr(persisted_scenario, "flow_steps", []) or [])
                    if int(step.step_number or 0) == int(step_number)
                ),
                None,
            )
            scenario_config = _normalize_json_object(getattr(persisted_scenario, "call_simulation_config", None))
            configured_script_flow = scenario_config.get("script_flow")
            if isinstance(configured_script_flow, list):
                persisted_script_flow_rows = [
                    _normalize_json_object(row)
                    for row in configured_script_flow
                    if isinstance(row, dict)
                ]
                for index, row in enumerate(persisted_script_flow_rows):
                    candidate_step_number = row.get("member_step_number")
                    try:
                        if int(candidate_step_number) == int(step_number):
                            persisted_script_flow_index = index
                            break
                    except (TypeError, ValueError):
                        continue

        upload_bytes: Optional[bytes] = audio_bytes
        if upload_bytes is None and audio_base64:
            try:
                upload_bytes = b64decode(audio_base64)
            except Exception as exc:
                logger.warning("Unable to decode generated TTS audio for persistence: %s", exc)
                upload_bytes = None

        if upload_bytes is None and audio_url:
            upload_bytes = _coerce_audio_bytes(audio_url)
            if upload_bytes is None:
                logger.warning(
                    "Generated TTS audio URL could not be decoded for persistence. "
                    "audio_url=%s",
                    audio_url[:128],
                )

        if upload_bytes is None and gemini_tts_engine.is_available():
            try:
                upload_bytes = gemini_tts_engine.synthesize(
                    normalized_text,
                    voice_name="Puck",
                    speaking_style="professional",
                )
                if upload_bytes:
                    audio_content_type = "audio/wav"
                    audio_extension = "wav"
                    provider = "gemini"
            except Exception as exc:
                logger.warning("Gemini TTS persistence synthesis failed: %s", exc)
                upload_bytes = None

        if upload_bytes is None:
            raise HTTPException(
                status_code=503,
                detail=(
                    "Generated speech could not be synthesized by the backend, "
                    "so nothing was saved to Supabase."
                ),
            )

        timestamp = datetime.utcnow().strftime("%Y%m%dT%H%M%S")
        safe_leaf = re.sub(r"[^a-z0-9]+", "-", normalized_text.lower()).strip("-") or "member-script"
        prefix = f"step-{int(step_number):02d}_" if normalized_asset_kind == "member-step" and step_number else ""
        filename = f"{prefix}{timestamp}_{safe_leaf[:48]}.{audio_extension}"

        uploaded_audio_url: Optional[str] = None
        if supabase is not None:
            uploaded_audio_url = supabase.upload_call_simulation_asset(
                file_data=upload_bytes,
                trainer_id=resolved_asset_owner_id,
                scenario_id=scenario_segment,
                asset_kind=normalized_asset_kind,
                filename=filename,
                content_type=audio_content_type,
            )

        if uploaded_audio_url:
            if require_supabase and not _is_supabase_storage_public_url(uploaded_audio_url):
                if supabase is not None:
                    supabase.delete_by_public_url(uploaded_audio_url)
                raise HTTPException(status_code=503, detail=strict_persistence_message)
            audio_url = uploaded_audio_url
            storage_mode = "supabase"
            if normalized_asset_kind in {"ringer", "hold"}:
                audio_asset = _find_active_call_simulation_audio_asset(
                    db,
                    trainer_id=resolved_asset_owner_id,
                    public_url=uploaded_audio_url,
                    asset_kinds=[normalized_asset_kind],
                )
                if audio_asset is None:
                    audio_asset = _create_call_simulation_audio_asset_record(
                        db,
                        trainer_id=resolved_asset_owner_id,
                        scenario_id=None,
                        script_turn_id=None,
                        step_number=None,
                        asset_kind=normalized_asset_kind,
                        source_type="generated_tts",
                        public_url=uploaded_audio_url,
                        file_name=filename,
                        file_type=audio_content_type,
                        file_size=len(upload_bytes),
                        voice_used=voice_label,
                        provider=provider,
                        generated_text=normalized_text,
                        asset_metadata={
                            "storage_mode": storage_mode,
                            "scope": "shared",
                            "voice_type": voice_label,
                            "language": "en-US",
                            "duration": round(max(duration, 0.0), 2),
                        },
                    )

                if normalized_asset_kind == "ringer":
                    _persist_trainer_call_audio_settings(
                        db,
                        current_user,
                        ringer_audio_url=uploaded_audio_url,
                        ringer_audio_source="generated_tts",
                    )
                else:
                    _persist_trainer_call_audio_settings(
                        db,
                        current_user,
                        hold_audio_url=uploaded_audio_url,
                        hold_audio_source="generated_tts",
                    )
            else:
                audio_asset = _create_call_simulation_audio_asset_record(
                    db,
                    trainer_id=resolved_asset_owner_id,
                    scenario_id=scenario_id,
                    script_turn_id=persisted_flow_step.id if persisted_flow_step else None,
                    step_number=step_number,
                    asset_kind=normalized_asset_kind,
                    source_type="generated_tts",
                    public_url=uploaded_audio_url,
                    file_name=filename,
                    file_type=audio_content_type,
                    file_size=len(upload_bytes),
                    voice_used=voice_label,
                    provider=provider,
                    generated_text=normalized_text,
                    asset_metadata={
                        "storage_mode": storage_mode,
                        "voice_type": voice_label,
                        "language": "en-US",
                        "duration": round(max(duration, 0.0), 2),
                    },
                )
                if persisted_flow_step:
                    persisted_flow_step.prompt_audio = uploaded_audio_url
                    persisted_metadata = _normalize_json_object(persisted_flow_step.step_metadata)
                    persisted_metadata["member_audio_url"] = uploaded_audio_url
                    persisted_flow_step.step_metadata = persisted_metadata
                    db.add(persisted_flow_step)
                elif persisted_scenario and persisted_script_flow_rows is not None and persisted_script_flow_index is not None:
                    persisted_script_flow_rows[persisted_script_flow_index] = {
                        **persisted_script_flow_rows[persisted_script_flow_index],
                        "member_audio_url": uploaded_audio_url,
                    }
                    persisted_config = _normalize_json_object(getattr(persisted_scenario, "call_simulation_config", None))
                    persisted_scenario.call_simulation_config = {
                        **persisted_config,
                        "script_flow": persisted_script_flow_rows,
                    }
                    db.add(persisted_scenario)
                db.commit()

            _log_call_simulation_audio_action(
                db,
                user=current_user,
                action_type="regenerate_speech" if normalized_replace_audio_url else "generate_speech",
                scenario_id=scenario_id,
                step_number=step_number,
                file_name=filename,
                metadata={
                    "asset_kind": normalized_asset_kind,
                    "audio_url": uploaded_audio_url,
                    "provider": provider,
                    "voice_type": voice_label,
                    "language": "en-US",
                    "duration": round(max(duration, 0.0), 2),
                    "bucket_name": getattr(audio_asset, "bucket_name", None),
                    "storage_path": getattr(audio_asset, "storage_path", None),
                },
            )
            db.commit()

            if (
                normalized_replace_audio_url
                and normalized_replace_audio_url != uploaded_audio_url
            ):
                if normalized_asset_kind in {"ringer", "hold"}:
                    stale_shared_assets = (
                        db.query(CallSimulationAudioAsset)
                        .filter(
                            CallSimulationAudioAsset.trainer_id == resolved_asset_owner_id,
                            CallSimulationAudioAsset.public_url == normalized_replace_audio_url,
                            CallSimulationAudioAsset.asset_kind == normalized_asset_kind,
                            CallSimulationAudioAsset.is_active == True,
                            CallSimulationAudioAsset.scenario_id.is_(None),
                        )
                        .all()
                    )
                    for stale_asset in stale_shared_assets:
                        _deactivate_call_simulation_audio_asset_record(
                            db,
                            asset=stale_asset,
                            delete_storage=True,
                        )
                    if stale_shared_assets:
                        db.commit()
                else:
                    stale_asset = _find_active_call_simulation_audio_asset(
                        db,
                        trainer_id=resolved_asset_owner_id,
                        public_url=normalized_replace_audio_url,
                        asset_kinds=[normalized_asset_kind],
                        scenario_id=scenario_id,
                        step_number=step_number,
                    )
                    if stale_asset:
                        _deactivate_call_simulation_audio_asset_record(
                            db,
                            asset=stale_asset,
                            delete_storage=True,
                        )
                        db.commit()
        elif require_supabase:
            logger.warning(
                "Call Simulation TTS asset upload failed and persisted audio requires Supabase. "
                "trainer_id=%s scenario_segment=%s asset_kind=%s",
                resolved_asset_owner_id,
                scenario_segment,
                asset_kind,
            )
            raise HTTPException(status_code=503, detail=strict_persistence_message)
        audio_base64 = None

    if not audio_url:
        if audio_base64:
            try:
                audio_url = _build_audio_data_url(b64decode(audio_base64), audio_content_type)
            except Exception:
                audio_url = None
        elif audio_bytes is not None:
            try:
                audio_url = _build_audio_data_url(audio_bytes, audio_content_type)
            except Exception:
                audio_url = None

    if not audio_url:
        error_detail = provider_error or "Generated speech could not be synthesized by the backend."
        if fallback_mode == "browser" or provider == "browser_fallback":
            error_detail = (
                f"{error_detail} Server-side audio persistence requires a backend TTS provider. "
                "Configure server-side TTS credentials or enable local TTS on Windows."
            )
        logger.warning(
            "Call Simulation backend TTS returned no playable audio. error=%s",
            error_detail,
        )
        raise HTTPException(status_code=503, detail=error_detail)

    return {
        "audio_url": audio_url,
        "audio_base64": audio_base64,
        "duration": round(max(duration, 0.0), 2),
        "provider": provider,
        "storage_mode": storage_mode,
        "warning": storage_warning,
        "fallback_mode": fallback_mode,
        "audio_asset": _serialize_call_simulation_audio_asset(audio_asset).model_dump() if audio_asset else None,
    }


@router.post("/start", response_model=SimSessionStartResponse)
async def start_simulation(
    session_data: SimSessionCreate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)

    scenario = (
        db.query(Scenario)
        .filter(
            Scenario.id == session_data.scenario_id,
            Scenario.is_published == True,
        )
        .first()
    )
    if not scenario:
        raise HTTPException(status_code=404, detail="Scenario not found")

    did_sync_assignments = _sync_sim_floor_assignments_for_trainee(db, current_user)
    if did_sync_assignments:
        db.flush()

    assignment = _get_active_call_simulation_assignment(
        db,
        trainee_id=current_user.id,
        scenario_id=scenario.id,
    )
    if not assignment:
        raise HTTPException(status_code=403, detail="Scenario is not assigned to your trainee workspace")

    trainee_batch_ids = {batch.id for batch in current_user.batches if batch.id}
    if assignment.batch_id and assignment.batch_id not in trainee_batch_ids:
        raise HTTPException(status_code=403, detail="Assigned scenario batch is no longer active for this trainee")

    latest_session_query = (
        db.query(SimSession)
        .filter(
            SimSession.trainee_id == current_user.id,
            SimSession.scenario_id == scenario.id,
        )
    )
    if assignment.batch_id:
        latest_session_query = latest_session_query.filter(
            SimSession.batch_id == assignment.batch_id
        )
    latest_session = latest_session_query.order_by(SimSession.created_at.desc()).first()
    batch_id = assignment.batch_id
    if not batch_id and session_data.batch_id and session_data.batch_id in trainee_batch_ids:
        batch_id = session_data.batch_id
    if not batch_id and latest_session and latest_session.batch_id in trainee_batch_ids:
        batch_id = latest_session.batch_id
    if not batch_id and len(trainee_batch_ids) == 1:
        batch_id = next(iter(trainee_batch_ids))
    if not batch_id and len(trainee_batch_ids) > 1:
        raise HTTPException(
            status_code=400,
            detail=(
                "This Call Simulation assignment is missing its batch context. "
                "Ask the trainer to reassign it from a batch or relaunch it with a batch selection."
            ),
        )

    scenario_steps = _build_scenario_steps(scenario)
    _validate_call_simulation_launch_assets(scenario, scenario_steps)
    kpi_config = db.query(BatchKPIConfig).filter(BatchKPIConfig.batch_id == batch_id).first() if batch_id else None
    next_attempt_number = 1
    max_attempts = _resolve_call_assignment_max_attempts(
        assignment,
        scenario=scenario,
        fallback=DEFAULT_MAX_ATTEMPTS,
    )

    if latest_session:
        normalized_verdict = normalize_trainer_verdict_status(latest_session.trainer_verdict_status) or "pending"
        latest_coaching_log = _get_latest_sim_session_coaching_logs(db, [latest_session.id]).get(latest_session.id)
        latest_session_changed = False
        if int(latest_session.max_attempts or 0) != max_attempts:
            latest_session.max_attempts = max_attempts
            latest_session_changed = True
        if latest_session.assignment_id != assignment.id:
            latest_session.assignment_id = assignment.id
            latest_session_changed = True
        if latest_session.assigned_by_id != assignment.assigned_by:
            latest_session.assigned_by_id = assignment.assigned_by
            latest_session_changed = True

        if latest_session.status == "in_progress":
            if latest_session_changed:
                db.commit()
                db.refresh(latest_session)
            variation = (
                db.query(ScenarioVariation)
                .filter(ScenarioVariation.id == latest_session.scenario_variation_id)
                .first()
                if latest_session.scenario_variation_id
                else None
            )
            return _build_session_start_response(
                db,
                session=latest_session,
                scenario=scenario,
                batch_id=latest_session.batch_id or batch_id,
                variation=variation,
                kpi_config=kpi_config,
            )

        if (
            normalized_verdict == "competent"
            or latest_session.certificate_id
            or (latest_session.pass_fail and normalized_verdict != "retake")
        ):
            raise HTTPException(
                status_code=409,
                detail="This Call Simulation is already completed. Open your certificates or reports instead of launching a new attempt.",
            )

        if latest_coaching_log and latest_coaching_log.status == "sent":
            raise HTTPException(
                status_code=409,
                detail="Acknowledge the trainer coaching notes before retaking this Call Simulation.",
            )

        if int(latest_session.attempt_number or 1) >= max_attempts:
            raise HTTPException(status_code=409, detail="Maximum retake attempts reached for this Call Simulation.")

        next_attempt_number = int(latest_session.attempt_number or 1) + 1

    variation = (
        db.query(ScenarioVariation)
        .filter(
            ScenarioVariation.scenario_id == scenario.id,
            ScenarioVariation.is_active == True,
        )
        .order_by(func.random())
        .first()
    )
    initial_csr_step_number = _resolve_initial_csr_step_number(scenario_steps)

    new_session = SimSession(
        id=str(uuid.uuid4()),
        trainee_id=current_user.id,
        scenario_id=scenario.id,
        assignment_id=assignment.id,
        assigned_by_id=assignment.assigned_by,
        scenario_variation_id=variation.id if variation else None,
        batch_id=batch_id,
        status="in_progress",
        current_step=initial_csr_step_number,
        started_at=datetime.utcnow(),
        aht_target=(kpi_config.target_aht_seconds if kpi_config else 120),
        attempt_number=next_attempt_number,
        max_attempts=max_attempts,
        pass_fail=False,
        transcript_log=[],
        turn_logs=[],
        trainer_verdict_status="pending",
    )
    db.add(new_session)
    db.commit()
    db.refresh(new_session)
    return _build_session_start_response(
        db,
        session=new_session,
        scenario=scenario,
        batch_id=batch_id,
        variation=variation,
        kpi_config=kpi_config,
    )


@router.get("/session/{session_id}", response_model=SimSessionResponse)
async def get_session(
    session_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    session = _get_accessible_session(db, current_user, session_id)
    return _serialize_sim_session_response(db, session)


@router.post("/session/{session_id}/events", response_model=SuccessResponse)
async def log_session_event(
    session_id: str,
    request: Request,
    payload: dict[str, Any] = Body(default_factory=dict),
    authorization: Optional[str] = Header(None),
    user_agent: Optional[str] = Header(None),
    x_forwarded_for: Optional[str] = Header(None),
    x_real_ip: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    session = _get_accessible_session(db, current_user, session_id)

    event_type = str(payload.get("event_type") or payload.get("type") or "").strip()
    if not event_type:
        raise HTTPException(status_code=400, detail="event_type is required")
    if len(event_type) > 120:
        raise HTTPException(status_code=400, detail="event_type is too long")

    event_label = str(payload.get("event_label") or payload.get("label") or "").strip() or None
    step_number_value = payload.get("step_number")
    try:
        step_number = int(step_number_value) if step_number_value not in (None, "") else None
    except (TypeError, ValueError):
        step_number = None

    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        metadata = {}

    client_ip = (x_forwarded_for or x_real_ip or "").split(",", 1)[0].strip() or None
    role_label = str(current_user.role.value if hasattr(current_user.role, "value") else current_user.role)
    db.add(
        CallSimulationEvent(
            session_id=session.id,
            scenario_id=session.scenario_id,
            user_id=current_user.id,
            role=role_label,
            event_type=event_type,
            event_label=event_label,
            step_number=step_number,
            metadata_json=metadata,
            ip_address=client_ip,
            browser=(user_agent or "").strip()[:255] or None,
            device=str(metadata.get("device") or metadata.get("platform") or "").strip()[:255] or None,
        )
    )
    create_audit_log(
        db,
        user=current_user,
        request=request,
        action_type=event_type,
        module_name="Call Simulation",
        entity_type="sim_session",
        entity_id=session.id,
        description=event_label or f"Call Simulation event: {event_type}",
        new_data={
            "event_type": event_type,
            "event_label": event_label,
            "step_number": step_number,
            "scenario_id": session.scenario_id,
        },
        batch_id=session.batch_id,
        trainee_id=session.trainee_id,
        trainer_id=session.assigned_by_id,
        session_id=session.id,
        endpoint=f"/api/call-simulation/session/{session.id}/events",
        http_method="POST",
        http_status=200,
        metadata={
            **metadata,
            "call_event": True,
            "role": role_label,
        },
    )
    db.commit()
    return SuccessResponse(message="Call Simulation event logged.")


@router.post("/session/{session_id}/turn", response_model=SimSessionTurnResponse)
async def submit_session_turn(
    session_id: str,
    step_number: int = Form(...),
    file: UploadFile = File(...),
    audio_duration_seconds: float = Form(...),
    live_transcript: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    if session.status != "in_progress":
        raise HTTPException(status_code=400, detail="Session not in progress")

    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    if not scenario:
        raise HTTPException(status_code=404, detail="Scenario not found")

    steps = _build_scenario_steps(scenario)
    step = next((item for item in steps if item.step_number == step_number), None)
    if not step:
        raise HTTPException(status_code=404, detail="Scenario step not found")
    if step.actor != "csr":
        raise HTTPException(status_code=400, detail="Only CSR turns can be recorded")

    expected_step_number = _resolve_next_pending_csr_step_number(session, steps)
    if expected_step_number is None:
        raise HTTPException(
            status_code=409,
            detail="All CSR turns are already complete. End the call to generate the final evaluation.",
        )
    if step_number != expected_step_number:
        raise HTTPException(
            status_code=409,
            detail=f"Step {expected_step_number} is the next allowed CSR turn for this Call Simulation.",
        )

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty")

    original_name = file.filename or f"turn-{step_number}.webm"
    _, extension = os.path.splitext(original_name)
    safe_extension = extension if extension else ".webm"
    storage_leaf = f"step-{step_number}_{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}{safe_extension}"

    supabase = get_supabase_client()
    audio_url = supabase.upload_sim_floor_audio(
        file_data=file_bytes,
        trainee_id=current_user.id,
        scenario_id=scenario.id,
        session_id=session.id,
        filename=storage_leaf,
        content_type=file.content_type or "audio/webm",
    )
    if not audio_url:
        raise HTTPException(
            status_code=503,
            detail="Supabase storage could not save the submitted CSR turn recording.",
        )

    class _StepScenario:
        title = scenario.title
        expected_keywords = list(step.expected_keywords or [])
        flow_steps: list[Any] = []
        opening_prompt = step.script

    assessment = assess_audio_submission(
        audio_bytes=file_bytes,
        filename=original_name,
        mime_type=file.content_type or "audio/webm",
        scenario=_StepScenario(),
        reference_text=step.script,
        fallback_transcript=(live_transcript or None),
        response_duration=float(audio_duration_seconds),
        user_dialect=current_user.language_dialect,
    )
    asr_provider = str(assessment.get("provider") or "").strip() or None
    transcript_confidence = float(assessment.get("transcription_confidence") or 0.0)

    transcript = (
        assessment.get("transcription")
        or assessment.get("text")
        or live_transcript
        or ""
    ).strip()
    kpi_config = _get_effective_kpi_config(db, session.batch_id)
    duration_seconds = max(float(audio_duration_seconds or 0.0), 0.0)
    evaluation = _evaluate_submission(
        transcript=transcript,
        audio_duration_seconds=int(round(duration_seconds)),
        kpi_config=kpi_config,
        assessment=assessment if assessment.get("status") == "completed" else None,
        overrides=None if assessment.get("status") == "completed" else {
            "speech_to_text_accuracy": 0.0,
            "rate_of_speech": 0.0,
            "dead_air_seconds": duration_seconds,
            "grammar_score": 0.0,
            "pronunciation_score": 0.0,
            "pacing_score": 0.0,
        },
    )
    ai_feedback = _build_ai_feedback(
        evaluation=evaluation,
        kpi_config=kpi_config,
        assessment=assessment if assessment.get("status") == "completed" else None,
        fallback_message=assessment.get("error") if assessment.get("status") != "completed" else None,
    )
    matched_keywords = assessment.get("matched_keywords") or _find_keyword_matches(transcript, step.expected_keywords)
    requires_repeat, repeat_reason, script_similarity, selected_variant = _determine_repeat_requirement(
        transcript=transcript,
        step=step,
        evaluation=evaluation,
        assessment=assessment,
        matched_keywords=list(matched_keywords),
    )
    matched_script = str(selected_variant.get("script") or step.script or "").strip()
    point_value = round(max(0.0, float(selected_variant.get("score") or _read_step_point_value(step))), 2)
    scenario_label = _read_step_scenario_label(step)
    actor_label = _read_step_actor_label(step)

    turn_logs = _session_turn_logs(session)
    transcript_log = _session_transcript_log(session)
    step_attempt_number = _count_turn_attempts_for_step(turn_logs, step.step_number) + 1

    turn_log = {
        "turn_attempt_id": str(uuid.uuid4()),
        "turn_attempt_number": step_attempt_number,
        "step_number": step.step_number,
        "actor": "csr",
        "speaker_label": step.speaker_label or "CSR",
        "expected_script": matched_script,
        "expected_keywords": list(step.expected_keywords or []),
        "transcript": transcript,
        "audio_url": audio_url,
        "duration_seconds": round(duration_seconds, 2),
        "asr_provider": asr_provider,
        "asr_provider_label": _format_asr_provider_label(asr_provider),
        "transcript_confidence": transcript_confidence,
        "matched_keywords": list(matched_keywords),
        "speech_to_text_accuracy": float(evaluation.get("speech_to_text_accuracy") or 0.0),
        "grammar_score": float(evaluation.get("grammar_score") or 0.0),
        "pronunciation_score": float(evaluation.get("pronunciation_score") or 0.0),
        "pacing_score": float(evaluation.get("pacing_score") or 0.0),
        "rate_of_speech": float(evaluation.get("rate_of_speech") or 0.0),
        "dead_air_seconds": float(evaluation.get("dead_air_seconds") or 0.0),
        "forbidden_matches": list(evaluation.get("forbidden_matches") or []),
        "ai_feedback": ai_feedback,
        "accepted_for_progress": not requires_repeat,
        "requires_repeat": requires_repeat,
        "repeat_prompt": TURN_REPEAT_PROMPT if requires_repeat else None,
        "repeat_reason": repeat_reason,
        "script_similarity": round(script_similarity * 100.0, 2),
        "point_value": point_value,
        "scenario_label": scenario_label,
        "member_actor_label": actor_label,
        "created_at": datetime.utcnow().isoformat(),
    }
    turn_log.update(_calculate_turn_content_score(turn_log))
    turn_logs.append(turn_log)
    transcript_log.append(
        {
            "turn_attempt_id": turn_log["turn_attempt_id"],
            "turn_attempt_number": step_attempt_number,
            "step_number": step.step_number,
            "actor": "csr",
            "speaker_label": step.speaker_label or "CSR",
            "text": transcript,
            "transcript": transcript,
            "audio_url": audio_url,
            "expected_script": matched_script,
            "asr_provider": asr_provider,
            "transcript_confidence": transcript_confidence,
            "matched_keywords": list(matched_keywords),
            "duration_seconds": round(duration_seconds, 2),
            "accepted_for_progress": not requires_repeat,
            "requires_repeat": requires_repeat,
            "repeat_prompt": TURN_REPEAT_PROMPT if requires_repeat else None,
            "repeat_reason": repeat_reason,
            "script_similarity": round(script_similarity * 100.0, 2),
            "point_value": point_value,
            "scenario_label": scenario_label,
            "member_actor_label": actor_label,
            "earned_points": turn_log.get("earned_points", 0.0),
            "content_score_percent": turn_log.get("content_score_percent", 0.0),
            "created_at": datetime.utcnow().isoformat(),
        }
    )
    turn_logs.sort(
        key=lambda item: (
            int(item.get("step_number") or 0),
            int(item.get("turn_attempt_number") or 0),
        )
    )
    transcript_log.sort(
        key=lambda item: (
            int(item.get("step_number") or 0),
            int(item.get("turn_attempt_number") or 0),
        )
    )

    db.add(
        SessionResponseRecord(
            id=str(uuid.uuid4()),
            session_id=session.id,
            script_id=step.id,
            scenario_id=scenario.id,
            trainee_id=current_user.id,
            step_number=step.step_number,
            turn_attempt_number=step_attempt_number,
            actor_type="CSR",
            scenario_group=scenario_label,
            expected_script=matched_script,
            trainee_spoken_text=transcript,
            matched_score=float(turn_log.get("earned_points") or 0.0),
            grammar_score=float(turn_log.get("grammar_score") or 0.0),
            pronunciation_score=float(turn_log.get("pronunciation_score") or 0.0),
            pacing_score=float(turn_log.get("pacing_score") or 0.0),
            speech_to_text_accuracy=float(turn_log.get("speech_to_text_accuracy") or 0.0),
            transcript_confidence=transcript_confidence,
            audio_url=audio_url,
            ai_feedback=ai_feedback,
        )
    )

    progress_next_step = next((item.step_number for item in steps if item.step_number > step.step_number), None)
    next_step = step.step_number if requires_repeat else progress_next_step
    session.turn_logs = turn_logs
    session.transcript_log = transcript_log
    session.current_step = next_step or step.step_number
    session.audio_url = audio_url
    session.audio_duration_seconds = int(round(sum(float(item.get("duration_seconds") or 0.0) for item in turn_logs)))
    db.commit()
    db.refresh(session)

    return SimSessionTurnResponse(
        session_id=session.id,
        step_number=step.step_number,
        transcript=transcript,
        audio_url=audio_url,
        duration_seconds=round(duration_seconds, 2),
        asr_provider=asr_provider,
        asr_provider_label=_format_asr_provider_label(asr_provider),
        transcript_confidence=transcript_confidence,
        matched_keywords=list(turn_log["matched_keywords"]),
        speech_to_text_accuracy=float(turn_log["speech_to_text_accuracy"]),
        grammar_score=float(turn_log["grammar_score"]),
        pronunciation_score=float(turn_log["pronunciation_score"]),
        pacing_score=float(turn_log["pacing_score"]),
        rate_of_speech=float(turn_log["rate_of_speech"]),
        dead_air_seconds=float(turn_log["dead_air_seconds"]),
        ai_feedback=ai_feedback,
        requires_repeat=requires_repeat,
        repeat_prompt=TURN_REPEAT_PROMPT if requires_repeat else None,
        repeat_reason=repeat_reason,
        script_similarity=round(script_similarity * 100.0, 2),
        next_step=next_step,
        is_complete=(not requires_repeat and progress_next_step is None),
        transcript_log=transcript_log,
        turn_logs=turn_logs,
    )


@router.post("/session/{session_id}/member-speech")
async def request_session_member_speech(
    session_id: str,
    payload: dict[str, Any] = Body(default_factory=dict),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    if session.status != "in_progress":
        raise HTTPException(status_code=400, detail="Session is not in progress")

    script = str(payload.get("script") or "").strip()
    if not script:
        raise HTTPException(status_code=400, detail="Member script is required")

    try:
        step_number = int(payload.get("step_number"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="Valid step_number is required")

    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    if not scenario:
        raise HTTPException(status_code=404, detail="Session scenario not found")

    steps = _build_scenario_steps(scenario)
    step = next((item for item in steps if item.step_number == step_number), None)
    if not step or _is_csr_actor(step.actor):
        raise HTTPException(status_code=400, detail="Requested step must be a Member AI step")

    saved_audio_url = _resolve_call_simulation_step_audio_url(step)
    if not _is_stored_call_simulation_audio_public_url(saved_audio_url):
        _log_call_simulation_audio_action(
            db,
            user=current_user,
            action_type="playback_member_speech",
            scenario_id=session.scenario_id,
            step_number=step_number,
            status_value="failed",
            error_detail="Saved Member AI audio is missing or is not stored in Supabase.",
            metadata={"session_id": session_id},
        )
        db.commit()
        raise HTTPException(
            status_code=404,
            detail=(
                "Saved Member AI speech is missing for this step. "
                "Ask the trainer to generate or upload the audio before launching the simulation."
            ),
        )

    audio_asset = _find_active_call_simulation_audio_asset(
        db,
        trainer_id=str(session.assigned_by_id or scenario.created_by or ""),
        public_url=saved_audio_url,
        asset_kinds=["member-step"],
        scenario_id=session.scenario_id,
        step_number=step_number,
    ) if (session.assigned_by_id or scenario.created_by) else None

    _log_call_simulation_audio_action(
        db,
        user=current_user,
        action_type="playback_member_speech",
        scenario_id=session.scenario_id,
        step_number=step_number,
        metadata={
            "session_id": session_id,
            "audio_url": saved_audio_url,
            "bucket_name": getattr(audio_asset, "bucket_name", None),
            "storage_path": getattr(audio_asset, "storage_path", None),
        },
    )
    db.commit()
    return {
        "audio_url": saved_audio_url,
        "duration": None,
        "provider": "stored_supabase",
        "storage_mode": "supabase",
        "audio_asset": _serialize_call_simulation_audio_asset(audio_asset).model_dump() if audio_asset else None,
    }


@router.post("/session/{session_id}/feedback")
async def generate_session_feedback(
    session_id: str,
    payload: dict[str, Any] = Body(default_factory=dict),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    transcript = str(payload.get("transcript") or session.transcript or "").strip()
    script_flow = payload.get("scriptFlow")
    if not isinstance(script_flow, list):
        script_flow = []
    target_kpis = payload.get("targetKpis") or payload.get("target_kpis") or {}
    if not isinstance(target_kpis, dict):
        target_kpis = {}

    evaluation_payload = await generate_evaluation_feedback(
        {
            "transcript": transcript,
            "script_flow": script_flow,
            "target_kpis": target_kpis,
        }
    )

    report = evaluation_payload or {}
    script_accuracy = report.get("scriptAccuracy") if isinstance(report.get("scriptAccuracy"), dict) else {}
    grammar_and_pronunciation = report.get("grammarAndPronunciation") if isinstance(report.get("grammarAndPronunciation"), dict) else {}
    soft_skills = report.get("softSkills") if isinstance(report.get("softSkills"), dict) else {}
    pacing_and_aht = report.get("pacingAndAht") if isinstance(report.get("pacingAndAht"), dict) else {}

    provider = str(report.get("provider") or "fallback").strip() or "fallback"
    model = str(report.get("model") or "gemini-2.5-flash" if provider != "fallback" else "fallback").strip() or "fallback"
    overall_summary = str(report.get("overallSummary") or report.get("summary") or "Session feedback is ready for trainer review.").strip()
    coaching_tips = [str(item).strip() for item in (report.get("coachingTips") or []) if str(item).strip()]
    strengths = [str(item).strip() for item in (script_accuracy.get("strengths") or []) if str(item).strip()]
    areas_for_improvement = [str(item).strip() for item in (script_accuracy.get("misses") or []) if str(item).strip()]
    if not areas_for_improvement and coaching_tips:
        areas_for_improvement = coaching_tips[:3]

    total_score = float(payload.get("totalScore") or report.get("totalScore") or session.weighted_score or 0.0)
    passing_score = float(
        payload.get("passingScore")
        or target_kpis.get("passing_score")
        or target_kpis.get("passingScore")
        or report.get("passingScore")
        or 80.0
    )
    passed = bool(payload.get("passed") if payload.get("passed") is not None else report.get("passed") or total_score >= passing_score)

    kpi_breakdown: list[dict[str, Any]] = []
    if script_accuracy:
        kpi_breakdown.append(
            {
                "category": "Script Accuracy",
                "score": round(float(script_accuracy.get("score") or 0.0), 2),
                "feedback": str(script_accuracy.get("strengths") or ["Follow the suggested script more closely."])[0],
            }
        )
    if grammar_and_pronunciation:
        kpi_breakdown.append(
            {
                "category": "Grammar & Pronunciation",
                "score": round(float(grammar_and_pronunciation.get("score") or 0.0), 2),
                "feedback": str(grammar_and_pronunciation.get("notes") or ["Continue practicing clear, polished phrasing."])[0],
            }
        )
    if soft_skills:
        kpi_breakdown.append(
            {
                "category": "Soft Skills",
                "score": round(float(soft_skills.get("score") or 0.0), 2),
                "feedback": str(soft_skills.get("notes") or ["Maintain a confident, empathetic tone throughout the call."])[0],
            }
        )
    if pacing_and_aht:
        kpi_breakdown.append(
            {
                "category": "Pacing & AHT",
                "score": round(float((pacing_and_aht.get("score") if isinstance(pacing_and_aht.get("score"), (int, float)) else 0.0) or 0.0), 2),
                "feedback": str((pacing_and_aht.get("notes") or ["Keep pacing steady and concise."])[0]),
            }
        )

    if not kpi_breakdown:
        kpi_breakdown = [
            {
                "category": "Overall",
                "score": round(total_score, 2),
                "feedback": overall_summary,
            }
        ]

    report_payload = {
        "provider": provider,
        "model": model,
        "overallSummary": overall_summary,
        "summary": overall_summary,
        "totalScore": round(total_score, 2),
        "passingScore": round(passing_score, 2),
        "passed": passed,
        "strengths": strengths or ["Completed the call simulation and can be reviewed for coaching."],
        "areas_for_improvement": areas_for_improvement or ["Practice the core script and pacing to improve consistency."],
        "coaching_recommendation": " ".join(coaching_tips).strip() or overall_summary,
        "transcript_summary": transcript[:400] if transcript else "Transcript is ready for trainer review.",
        "kpi_breakdown": kpi_breakdown,
        "scriptAccuracy": {
            "score": round(float(script_accuracy.get("score") or 0.0), 2),
            "strengths": strengths,
            "misses": [str(item).strip() for item in (script_accuracy.get("misses") or []) if str(item).strip()],
        },
        "grammarAndPronunciation": {
            "score": round(float(grammar_and_pronunciation.get("score") or 0.0), 2),
            "notes": [str(item).strip() for item in (grammar_and_pronunciation.get("notes") or []) if str(item).strip()],
        },
        "softSkills": {
            "score": round(float(soft_skills.get("score") or 0.0), 2),
            "notes": [str(item).strip() for item in (soft_skills.get("notes") or []) if str(item).strip()],
        },
        "coachingTips": coaching_tips,
        "coachingInsights": _generate_coaching_insights(session),
    }
    return {"report": report_payload}


@router.post("/session/{session_id}/recording")
async def upload_session_recording(
    session_id: str,
    file: UploadFile = File(...),
    audio_duration_seconds: Optional[float] = Form(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    if not scenario:
        raise HTTPException(status_code=404, detail="Scenario not found")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded session recording is empty")

    original_name = file.filename or "session-recording.wav"
    _, extension = os.path.splitext(original_name)
    normalized_content_type = str(file.content_type or "").split(";", 1)[0].strip().lower()
    if normalized_content_type not in {"audio/mpeg", "audio/mp3"} and extension.lower() != ".mp3":
        raise HTTPException(
            status_code=400,
            detail="The final full-call recording must be uploaded as MP3.",
        )

    date_segment = datetime.utcnow().strftime("%Y%m%d")
    storage_leaf = f"{date_segment}/mockcall.mp3"
    resolved_content_type = "audio/mpeg"

    supabase = get_supabase_client()
    audio_url = supabase.upload_sim_floor_audio(
        file_data=file_bytes,
        trainee_id=current_user.id,
        scenario_id=scenario.id,
        session_id=session.id,
        filename=storage_leaf,
        content_type=resolved_content_type,
        save_local_backup=False,
    )
    if not audio_url:
        raise HTTPException(
            status_code=503,
            detail="Supabase storage could not save the session recording.",
        )

    session.audio_url = audio_url
    if audio_duration_seconds is not None:
        session.audio_duration_seconds = int(round(max(audio_duration_seconds, 0.0)))
    db.commit()

    return {
        "audio_url": audio_url,
        "audio_duration_seconds": session.audio_duration_seconds,
    }


@router.post("/session/{session_id}/finalize", response_model=SimSessionResponse)
async def finalize_session(
    session_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    if session.status != "in_progress":
        raise HTTPException(status_code=400, detail="Session not in progress")

    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    if not scenario:
        raise HTTPException(status_code=404, detail="Scenario not found")

    kpi_config = _get_effective_kpi_config(db, session.batch_id)
    scenario_steps = _build_scenario_steps(scenario)
    csr_transcript, total_duration, evaluation, ai_feedback = _aggregate_turn_based_evaluation(
        session=session,
        kpi_config=kpi_config,
        scenario_steps=scenario_steps,
    )
    keyword_compliance = _build_keyword_compliance_summary(csr_transcript, scenario_steps)
    sentiment_score = _analyze_sentiment_score(csr_transcript)
    evaluation["keyword_compliance"] = keyword_compliance
    evaluation["sentiment_score"] = sentiment_score
    _apply_call_scenario_passing_score(
        evaluation,
        scenario=scenario,
        kpi_config=kpi_config,
    )
    ai_feedback = _build_ai_feedback(
        evaluation=evaluation,
        kpi_config=kpi_config,
    )

    full_transcript_log: list[dict[str, Any]] = []
    turn_lookup = {
        int(item.get("step_number") or 0): item
        for item in _selected_csr_turns_for_scoring(session)
    }
    existing_transcript_lookup = {
        int(item.get("step_number") or 0): item
        for item in _session_transcript_log(session)
    }
    timeline_cursor = 0.0
    for step in scenario_steps:
        existing_entry = existing_transcript_lookup.get(step.step_number, {})
        if step.actor == "csr":
            turn = turn_lookup.get(step.step_number, {})
            duration_seconds = round(
                float(turn.get("duration_seconds") or _estimate_script_duration_seconds(turn.get("transcript") or step.script)),
                2,
            )
            full_transcript_log.append(
                {
                    "step_number": step.step_number,
                    "actor": "csr",
                    "speaker_label": step.speaker_label or "CSR",
                    "text": turn.get("transcript") or "",
                    "transcript": turn.get("transcript") or "",
                    "audio_url": turn.get("audio_url"),
                    "expected_script": step.script,
                    "matched_keywords": list(turn.get("matched_keywords") or []),
                    "duration_seconds": duration_seconds,
                    "timeline_start_seconds": round(timeline_cursor, 2),
                    "timeline_end_seconds": round(timeline_cursor + duration_seconds, 2),
                    "coach_note": existing_entry.get("coach_note"),
                }
            )
        else:
            duration_seconds = round(_estimate_script_duration_seconds(step.script), 2)
            full_transcript_log.append(
                {
                    "step_number": step.step_number,
                    "actor": step.actor,
                    "speaker_label": step.speaker_label or "Member",
                    "text": step.script,
                    "transcript": step.script,
                    "audio_url": step.audio_url,
                    "duration_seconds": duration_seconds,
                    "timeline_start_seconds": round(timeline_cursor, 2),
                    "timeline_end_seconds": round(timeline_cursor + duration_seconds, 2),
                    "coach_note": existing_entry.get("coach_note"),
                }
            )
        timeline_cursor += duration_seconds
    session.transcript_log = full_transcript_log
    
    # Phase 2: Extract and populate member speech log for enhanced audio reconstruction
    member_speech_log = _extract_member_speech_from_events(db, session_id)
    if member_speech_log:
        session.member_speech_log = member_speech_log
    
    full_conversation_transcript = "\n".join(
        f"{str(item.get('speaker_label') or item.get('actor') or 'Speaker').strip()}: {str(item.get('transcript') or item.get('text') or '').strip()}"
        for item in full_transcript_log
        if str(item.get("transcript") or item.get("text") or "").strip()
    ).strip()

    _apply_evaluation_to_session(
        session=session,
        transcript=full_conversation_transcript or csr_transcript,
        audio_url=session.audio_url or next((item.get("audio_url") for item in _session_turn_logs(session) if item.get("audio_url")), None),
        audio_duration_seconds=total_duration,
        evaluation=evaluation,
        ai_feedback=ai_feedback,
    )
    _sync_call_simulation_certificate(
        db,
        session=session,
        scenario=scenario,
    )
    notify_call_simulation_completion(
        db,
        trainee=current_user,
        session=session,
        scenario=scenario,
    )
    db.commit()
    db.refresh(session)
    await _broadcast_call_simulation_completion(
        trainee=current_user,
        session=session,
        scenario=scenario,
    )
    return SimSessionResponse.model_validate(session)


@router.post("/session/{session_id}/submit", response_model=SimSessionResponse)
async def submit_session_audio(
    session_id: str,
    file: UploadFile = File(...),
    audio_duration_seconds: float = Form(...),
    live_transcript: Optional[str] = Form(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    if session.status != "in_progress":
        raise HTTPException(status_code=400, detail="Session not in progress")

    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    variation = (
        db.query(ScenarioVariation)
        .filter(ScenarioVariation.id == session.scenario_variation_id)
        .first()
        if session.scenario_variation_id
        else None
    )
    if not scenario:
        raise HTTPException(status_code=404, detail="Scenario not found")

    file_bytes = await file.read()
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty")

    original_name = file.filename or "call-simulation-recording.webm"
    _, extension = os.path.splitext(original_name)
    safe_extension = extension if extension else ".webm"
    storage_leaf = f"session_{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}{safe_extension}"

    supabase = get_supabase_client()
    audio_url = supabase.upload_sim_floor_audio(
        file_data=file_bytes,
        trainee_id=current_user.id,
        scenario_id=scenario.id,
        session_id=session.id,
        filename=storage_leaf,
        content_type=file.content_type or "audio/webm",
    )
    if not audio_url:
        raise HTTPException(
            status_code=503,
            detail="Supabase storage could not save the submitted call simulation recording.",
        )

    logger.info(
        "Audio saved for session %s via Supabase storage",
        session.id,
    )

    reference_text = variation.script if variation and variation.script else None
    assessment = assess_audio_submission(
        audio_bytes=file_bytes,
        filename=original_name,
        mime_type=file.content_type or "audio/webm",
        scenario=scenario,
        reference_text=reference_text,
        fallback_transcript=(live_transcript or None),
        response_duration=float(audio_duration_seconds),
        user_dialect=current_user.language_dialect,
    )

    transcript = (
        assessment.get("transcription")
        or assessment.get("text")
        or live_transcript
        or ""
    ).strip()
    kpi_config = _get_effective_kpi_config(db, session.batch_id)
    duration_seconds = int(round(audio_duration_seconds))
    fallback_message = None

    if assessment.get("status") != "completed":
        fallback_message = assessment.get("error") or "No recognizable speech was detected."
        evaluation = _evaluate_submission(
            transcript=transcript,
            audio_duration_seconds=duration_seconds,
            kpi_config=kpi_config,
            overrides={
                "speech_to_text_accuracy": 0.0,
                "rate_of_speech": 0.0,
                "dead_air_seconds": float(duration_seconds),
                "grammar_score": 0.0,
                "pronunciation_score": 0.0,
                "pacing_score": 0.0,
                "transcript_confidence": float(assessment.get("transcription_confidence") or 0.0),
            },
        )
        evaluation["weighted_score"] = 0.0
        evaluation["pass_fail"] = False
    else:
        evaluation = _evaluate_submission(
            transcript=transcript,
            audio_duration_seconds=duration_seconds,
            kpi_config=kpi_config,
            assessment=assessment,
        )

    evaluation["keyword_compliance"] = _build_keyword_compliance_summary(
        transcript,
        _build_scenario_steps(scenario),
    )
    evaluation["sentiment_score"] = _analyze_sentiment_score(transcript)
    _apply_call_scenario_passing_score(
        evaluation,
        scenario=scenario,
        kpi_config=kpi_config,
    )
    ai_feedback = _build_ai_feedback(
        evaluation=evaluation,
        kpi_config=kpi_config,
        assessment=assessment if assessment.get("status") == "completed" else None,
        fallback_message=fallback_message if assessment.get("status") != "completed" else None,
    )

    _apply_evaluation_to_session(
        session=session,
        transcript=transcript,
        audio_url=audio_url,
        audio_duration_seconds=duration_seconds,
        evaluation=evaluation,
        ai_feedback=ai_feedback,
    )
    _sync_call_simulation_certificate(
        db,
        session=session,
        scenario=scenario,
    )
    notify_call_simulation_completion(
        db,
        trainee=current_user,
        session=session,
        scenario=scenario,
    )

    db.commit()
    db.refresh(session)
    await _broadcast_call_simulation_completion(
        trainee=current_user,
        session=session,
        scenario=scenario,
    )
    return SimSessionResponse.model_validate(session)


@router.post("/session/{session_id}/complete", response_model=SimSessionResponse)
async def complete_session(
    session_id: str,
    payload: SimSessionCompleteRequest,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    if session.status != "in_progress":
        raise HTTPException(status_code=400, detail="Session not in progress")

    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    kpi_config = _get_effective_kpi_config(db, session.batch_id)
    evaluation = _evaluate_submission(
        transcript=payload.transcript,
        audio_duration_seconds=payload.audio_duration_seconds,
        kpi_config=kpi_config,
        overrides={
            "speech_to_text_accuracy": payload.speech_to_text_accuracy,
            "rate_of_speech": payload.rate_of_speech,
            "dead_air_seconds": payload.dead_air_seconds,
            "grammar_score": payload.grammar_score,
            "pronunciation_score": payload.pronunciation_score,
            "pacing_score": payload.pacing_score,
            "detected_forbidden_words": payload.detected_forbidden_words,
        },
    )
    if scenario:
        evaluation["keyword_compliance"] = _build_keyword_compliance_summary(
            payload.transcript,
            _build_scenario_steps(scenario),
        )
    evaluation["sentiment_score"] = _analyze_sentiment_score(payload.transcript)
    _apply_call_scenario_passing_score(
        evaluation,
        scenario=scenario,
        kpi_config=kpi_config,
    )
    ai_feedback = payload.ai_feedback or _build_ai_feedback(
        evaluation=evaluation,
        kpi_config=kpi_config,
    )

    _apply_evaluation_to_session(
        session=session,
        transcript=payload.transcript,
        audio_url=payload.audio_url,
        audio_duration_seconds=payload.audio_duration_seconds,
        evaluation=evaluation,
        ai_feedback=ai_feedback,
    )
    _sync_call_simulation_certificate(
        db,
        session=session,
        scenario=scenario,
    )
    notify_call_simulation_completion(
        db,
        trainee=current_user,
        session=session,
        scenario=scenario,
    )
    session.transcript_log = payload.transcript_log or session.transcript_log
    session.turn_logs = payload.turn_logs or session.turn_logs
    db.commit()
    db.refresh(session)
    await _broadcast_call_simulation_completion(
        trainee=current_user,
        session=session,
        scenario=scenario,
    )
    return SimSessionResponse.model_validate(session)


@router.post("/session/{session_id}/retake", response_model=SimSessionResponse)
async def retake_session(
    session_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)
    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    assignment = _get_active_call_simulation_assignment(
        db,
        trainee_id=current_user.id,
        scenario_id=session.scenario_id,
    )
    effective_max_attempts = _resolve_call_assignment_max_attempts(
        assignment,
        scenario=scenario,
        fallback=int(session.max_attempts or DEFAULT_MAX_ATTEMPTS),
    )

    if session.pass_fail:
        raise HTTPException(status_code=400, detail="Passed sessions do not require retakes")
    if session.attempt_number >= effective_max_attempts:
        raise HTTPException(status_code=400, detail="Maximum attempts reached")

    coaching_log = _get_latest_sim_session_coaching_logs(db, [session.id]).get(session.id)
    if coaching_log and coaching_log.status == "sent":
        raise HTTPException(
            status_code=400,
            detail="Acknowledge the trainer coaching notes before retaking this simulation.",
        )

    variation = (
        db.query(ScenarioVariation)
        .filter(
            ScenarioVariation.scenario_id == session.scenario_id,
            ScenarioVariation.is_active == True,
        )
        .order_by(func.random())
        .first()
    )
    scenario_steps = _build_scenario_steps(scenario) if scenario else []
    initial_csr_step_number = _resolve_initial_csr_step_number(scenario_steps)

    new_session = SimSession(
        id=str(uuid.uuid4()),
        trainee_id=current_user.id,
        scenario_id=session.scenario_id,
        assignment_id=assignment.id if assignment else session.assignment_id,
        assigned_by_id=assignment.assigned_by if assignment else session.assigned_by_id,
        scenario_variation_id=variation.id if variation else None,
        batch_id=session.batch_id,
        status="in_progress",
        current_step=initial_csr_step_number,
        started_at=datetime.utcnow(),
        aht_target=session.aht_target,
        attempt_number=session.attempt_number + 1,
        max_attempts=effective_max_attempts,
        pass_fail=False,
        transcript_log=[],
        turn_logs=[],
        trainer_verdict_status="pending",
    )
    db.add(new_session)
    db.commit()
    db.refresh(new_session)
    return SimSessionResponse.model_validate(new_session)


@router.post("/session/{session_id}/discard", response_model=SuccessResponse)
async def discard_session_attempt(
    session_id: str,
    authorization: Optional[str] = Header(None),
    request: Request = None,
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainee(current_user)
    session = _get_accessible_session(db, current_user, session_id)

    if session.status not in {"pending", "in_progress"}:
        raise HTTPException(
            status_code=400,
            detail="Only active Call Simulation attempts can be reset.",
        )

    # Log discard event for audit trail
    try:
        db.add(
            CallSimulationEvent(
                session_id=session.id,
                scenario_id=session.scenario_id,
                user_id=current_user.id,
                role="trainee",
                event_type="session_discarded",
                event_label="Trainee initiated retry",
                step_number=session.current_step,
                metadata_json={
                    "reason": "trainee_retry",
                    "status": session.status,
                    "attempt_number": session.attempt_number,
                },
            )
        )
    except Exception as exc:
        logging.warning(f"Failed to log session discard event: {exc}")

    response_records = (
        db.query(SessionResponseRecord)
        .filter(SessionResponseRecord.session_id == session.id)
        .all()
    )
    audio_urls = _collect_session_audio_urls(session, response_records)
    supabase = get_supabase_client()

    # Delete audio files from Supabase storage
    for audio_url in audio_urls:
        try:
            supabase.delete_by_public_url(audio_url)
        except Exception as exc:
            logger.warning(
                "Unable to delete discarded Call Simulation audio %s for session %s: %s",
                audio_url,
                session.id,
                exc,
            )

    # Delete response records
    for record in response_records:
        db.delete(record)

    # Delete session
    db.delete(session)
    db.commit()

    return SuccessResponse(
        message="The Call Simulation attempt was cleared. Start the call again to retry from step 1."
    )


@router.get("/session/{session_id}/can-retake")
async def check_retake_status(
    session_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    session = _get_accessible_session(db, current_user, session_id)
    assignment = _get_active_call_simulation_assignment(
        db,
        trainee_id=session.trainee_id,
        scenario_id=session.scenario_id,
    )
    scenario = db.query(Scenario).filter(Scenario.id == session.scenario_id).first()
    effective_max_attempts = _resolve_call_assignment_max_attempts(
        assignment,
        scenario=scenario,
        fallback=int(session.max_attempts or DEFAULT_MAX_ATTEMPTS),
    )
    return {
        "can_retake": not session.pass_fail and session.attempt_number < effective_max_attempts,
        "attempt_number": session.attempt_number,
        "max_attempts": effective_max_attempts,
        "passed": session.pass_fail,
    }
