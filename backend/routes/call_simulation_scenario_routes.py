"""Call simulation trainer scenario routes: create, list, update, delete and sync scenarios, KPI and audio.

Split out of call_simulation_routes.py. Routes register on that module's shared `router`,
which imports this module at its end, so route order and URLs are unchanged.
"""

from __future__ import annotations

from .call_simulation_routes import (  # noqa: F401
    Any,
    Batch,
    BatchScenarioMapping,
    Body,
    CallSimulationScenarioCreate,
    CallSimulationScenarioResponse,
    CallSimulationScenarioUpdate,
    DEFAULT_PASSING_SCORE,
    Depends,
    HTTPException,
    Header,
    Optional,
    Query,
    Scenario,
    ScenarioVariation,
    Session,
    SuccessResponse,
    UserRole,
    _UNSET,
    _apply_batch_kpi_to_call_simulation_config,
    _build_call_simulation_row_assets,
    _cleanup_removed_scenario_audio_assets,
    _coerce_audio_bytes,
    _coerce_call_simulation_bool,
    _coerce_nonnegative_float,
    _collect_scenario_audio_bindings,
    _deactivate_scenario_variations,
    _delete_call_simulation_scenario_mirror_or_raise,
    _delete_supabase_scenario_mirror,
    _get_accessible_batch,
    _get_accessible_scenario,
    _get_effective_kpi_config,
    _get_owned_scenario_for_audio_management,
    _get_trainer_batch_ids,
    _get_trainer_call_audio_settings,
    _is_missing_supabase_table_error,
    _legacy_call_simulation_mirror_relations_ready,
    _log_legacy_supabase_mirror_skip,
    _normalize_json_object,
    _normalize_keyword_list,
    _normalize_optional_url,
    _normalize_uuid_candidate,
    _replace_scenario_steps,
    _require_supabase_storage,
    _require_supabase_storage_public_url,
    _require_trainer,
    _resolve_call_scenario_passing_score,
    _resolve_call_simulation_config,
    _resolve_call_simulation_config_for_batch,
    _resolve_scenario_audio_urls,
    _sanitize_supabase_script_flow,
    _serialize_scenario,
    _sync_call_simulation_assignments_for_scenario,
    _sync_call_simulation_audio_assets_for_scenario,
    _sync_call_simulation_scenario_mirror_or_raise,
    _sync_call_simulation_scenario_to_supabase_from_db,
    _sync_supabase_scenario_authoring_tables,
    _validate_call_simulation_member_audio_assets,
    auth_utils,
    b64decode,
    datetime,
    get_db,
    get_supabase_client,
    get_tts_service,
    logger,
    router,
    text_to_speech_for_persistence,
    uuid,
)


# ==================== Trainer Scenario Management ====================


@router.post("/scenarios", response_model=CallSimulationScenarioResponse, status_code=201)
async def create_call_simulation_scenario(
    scenario_data: CallSimulationScenarioCreate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    batch = _get_accessible_batch(db, current_user, scenario_data.batch_id)
    trainer_audio_settings = _get_trainer_call_audio_settings(current_user)
    normalized_expected_keywords = _normalize_keyword_list(scenario_data.expected_keywords)
    row_assets = (
        _build_call_simulation_row_assets(
            rows=list(scenario_data.script_rows or []),
            expected_keywords=normalized_expected_keywords,
        )
        if scenario_data.script_rows
        else None
    )
    member_profile = _normalize_json_object(scenario_data.member_profile)
    cxone_metadata = _normalize_json_object(scenario_data.cxone_metadata)
    call_simulation_config = _normalize_json_object(scenario_data.call_simulation_config)

    if row_assets:
        _validate_call_simulation_member_audio_assets(row_assets)
        first_member_row = row_assets.get("first_member_row")
        first_csr_row = row_assets.get("first_csr_row")
        default_problem_statement = (
            str(first_member_row.get("script") or "").strip()
            if isinstance(first_member_row, dict)
            else str(first_csr_row.get("script") or "").strip()
        )
        default_member_name = (
            str(first_member_row.get("actor_name") or "").strip()
            if isinstance(first_member_row, dict)
            else "Scenario Member"
        ) or "Scenario Member"

        member_profile = {
            **member_profile,
            "name": str(member_profile.get("name") or default_member_name).strip() or default_member_name,
            "concept": str(member_profile.get("concept") or scenario_data.concept or "").strip() or None,
            "problem_statement": str(
                member_profile.get("problem_statement") or default_problem_statement
            ).strip() or default_problem_statement,
        }
        cxone_metadata = {
            **cxone_metadata,
            "member_name": str(cxone_metadata.get("member_name") or member_profile.get("name") or default_member_name).strip() or default_member_name,
            "concept": str(cxone_metadata.get("concept") or scenario_data.concept or "").strip() or None,
            "problem_statement": str(
                cxone_metadata.get("problem_statement")
                or member_profile.get("problem_statement")
                or default_problem_statement
            ).strip() or default_problem_statement,
        }
        call_simulation_config = {
            **call_simulation_config,
            "mode": "dialer_call_scenario",
            "concept": str(call_simulation_config.get("concept") or scenario_data.concept or "").strip() or None,
            "topic": str(call_simulation_config.get("topic") or scenario_data.title.strip()).strip(),
            "script_rows": row_assets["script_rows"],
            "scenario_groups": row_assets["scenario_groups"],
            "script_flow": row_assets["script_flow"],
            "show_actor_script_overlay": True,
            "require_hold_before_member_response": True,
        }

    call_simulation_config = _apply_batch_kpi_to_call_simulation_config(
        call_simulation_config,
        kpi_config=_get_effective_kpi_config(db, batch.id),
        batch_id=batch.id,
    )
    call_simulation_config = {
        **call_simulation_config,
        "use_shared_ringer_audio": _coerce_call_simulation_bool(
            call_simulation_config.get("use_shared_ringer_audio"),
            fallback=True,
        ),
        "use_shared_hold_audio": _coerce_call_simulation_bool(
            call_simulation_config.get("use_shared_hold_audio"),
            fallback=True,
        ),
    }
    resolved_ringer_audio_url, resolved_hold_audio_url = _resolve_scenario_audio_urls(
        call_simulation_config=call_simulation_config,
        trainer_audio_settings=trainer_audio_settings,
        incoming_ringer_audio_url=scenario_data.ringer_audio_url,
        incoming_hold_audio_url=scenario_data.hold_audio_url,
    )
    _require_supabase_storage_public_url(
        resolved_ringer_audio_url,
        label="Trainer-uploaded ringer audio",
    )

    new_scenario = Scenario(
        id=str(uuid.uuid4()),
        title=scenario_data.title.strip(),
        description=scenario_data.description,
        concept=(scenario_data.concept or "").strip() or None,
        purpose=scenario_data.purpose,
        difficulty=scenario_data.difficulty,
        lob=batch.lob,
        opening_prompt=scenario_data.opening_prompt.strip(),
        expected_keywords=normalized_expected_keywords,
        estimated_duration=scenario_data.estimated_duration,
        member_profile=member_profile,
        cxone_metadata=cxone_metadata,
        call_simulation_config=call_simulation_config,
        ringer_audio_url=resolved_ringer_audio_url,
        hold_audio_url=resolved_hold_audio_url,
        created_by=current_user.id,
        is_published=True,
        is_draft=False,
    )
    db.add(new_scenario)
    db.flush()

    # Generate TTS audio for opening prompt if not provided and TTS is available
    if not new_scenario.opening_prompt_audio:
        if get_tts_service().is_available():
            try:
                tts_result = await text_to_speech_for_persistence(
                    new_scenario.opening_prompt,
                    voice_name="Kore",
                    speaking_style="professionally",
                )
                upload_bytes = _coerce_audio_bytes(tts_result.get("audio_bytes"))
                if upload_bytes is None and isinstance(tts_result.get("audio_base64"), str) and tts_result.get("audio_base64").strip():
                    try:
                        upload_bytes = b64decode(tts_result.get("audio_base64"))
                    except Exception:
                        upload_bytes = None

                if upload_bytes:
                    supabase_client = get_supabase_client()
                    audio_url = supabase_client.upload_call_simulation_asset(
                        file_data=upload_bytes,
                        trainer_id=current_user.id,
                        asset_kind="opening-prompts",
                        filename=f"{new_scenario.id}_opening.wav",
                        scenario_id=new_scenario.id,
                        content_type=str(tts_result.get("audio_content_type") or "audio/wav").strip() or "audio/wav",
                    )
                    if audio_url:
                        new_scenario.opening_prompt_audio = audio_url
            except Exception as exc:
                logger.warning("Failed to generate TTS for opening prompt: %s", exc)
        else:
            logger.info(
                "Skipping opening prompt TTS generation for new scenario %s because no server-side TTS provider is available.",
                new_scenario.id,
            )

    mapping = BatchScenarioMapping(
        id=str(uuid.uuid4()),
        batch_id=batch.id,
        scenario_id=new_scenario.id,
        assigned_by=current_user.id,
        is_active=True,
    )
    db.add(mapping)

    created_variations: list[ScenarioVariation] = []
    variation_payloads = row_assets["variations"] if row_assets else list(scenario_data.variations)
    for variation_data in variation_payloads:
        variation = ScenarioVariation(
            id=str(uuid.uuid4()),
            scenario_id=new_scenario.id,
            actor_name=str(getattr(variation_data, "actor_name", None) or variation_data["actor_name"]).strip(),
            script=str(getattr(variation_data, "script", None) or variation_data["script"]).strip(),
            score=_coerce_nonnegative_float(getattr(variation_data, "score", None) if not isinstance(variation_data, dict) else variation_data.get("score")),
            branching_logic=getattr(variation_data, "branching_logic", None) if not isinstance(variation_data, dict) else variation_data.get("branching_logic"),
            is_active=True,
        )
        db.add(variation)
        created_variations.append(variation)

    if row_assets:
        class _StepProxy:
            def __init__(self, payload: dict[str, Any]) -> None:
                for key, value in payload.items():
                    setattr(self, key, value)

        await _replace_scenario_steps(
            db,
            scenario=new_scenario,
            steps=[_StepProxy(step) for step in row_assets["steps"]],
        )
    elif scenario_data.steps:
        await _replace_scenario_steps(
            db,
            scenario=new_scenario,
            steps=scenario_data.steps,
        )

    _sync_call_simulation_audio_assets_for_scenario(
        db,
        scenario=new_scenario,
        trainer_id=str(current_user.id),
        use_shared_ringer_audio=_coerce_call_simulation_bool(
            call_simulation_config.get("use_shared_ringer_audio"),
            fallback=True,
        ),
        use_shared_hold_audio=_coerce_call_simulation_bool(
            call_simulation_config.get("use_shared_hold_audio"),
            fallback=True,
        ),
    )

    db.flush()
    _sync_call_simulation_assignments_for_scenario(db, new_scenario.id)
    _sync_call_simulation_scenario_mirror_or_raise(
        db,
        scenario=new_scenario,
        trainer_id=str(current_user.id),
        batch_id=batch.id,
        detail="Supabase sync is required before creating a Call Simulation scenario.",
    )
    db.commit()
    db.refresh(new_scenario)
    db.refresh(mapping)

    return _serialize_scenario(
        db,
        new_scenario,
        batch=batch,
        mapping=mapping,
        variations=created_variations,
        highlighted_batch_id=batch.id,
    )


@router.get("/scenarios", response_model=list[CallSimulationScenarioResponse])
async def list_trainer_scenarios(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    if current_user.role == UserRole.ADMIN:
        scenarios = (
            db.query(Scenario)
            .filter(Scenario.is_published == True)
            .order_by(Scenario.updated_at.desc())
            .all()
        )
    else:
        trainer_batch_ids = _get_trainer_batch_ids(db, current_user)
        mapped_scenario_ids = [
            scenario_id
            for (scenario_id,) in db.query(BatchScenarioMapping.scenario_id)
            .filter(
                BatchScenarioMapping.batch_id.in_(trainer_batch_ids or ["__none__"]),
                BatchScenarioMapping.is_active == True,
            )
            .distinct()
            .all()
        ]
        created_scenario_ids = [
            scenario_id
            for (scenario_id,) in db.query(Scenario.id)
            .filter(
                Scenario.created_by == current_user.id,
                Scenario.is_published == True,
            )
            .all()
        ]
        accessible_ids = sorted(set(mapped_scenario_ids + created_scenario_ids))
        if not accessible_ids:
            return []
        scenarios = (
            db.query(Scenario)
            .filter(Scenario.id.in_(accessible_ids))
            .order_by(Scenario.updated_at.desc())
            .all()
        )

    payload: list[CallSimulationScenarioResponse] = []
    for scenario in scenarios:
        variations = (
            db.query(ScenarioVariation)
            .filter(
                ScenarioVariation.scenario_id == scenario.id,
                ScenarioVariation.is_active == True,
            )
            .order_by(ScenarioVariation.created_at.asc())
            .all()
        )
        payload.append(_serialize_scenario(db, scenario, variations=variations))

    return payload


@router.get("/batch/{batch_id}/scenarios", response_model=list[CallSimulationScenarioResponse])
async def get_batch_scenarios(
    batch_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    batch = _get_accessible_batch(db, current_user, batch_id)

    mappings = (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.batch_id == batch_id,
            BatchScenarioMapping.is_active == True,
        )
        .order_by(BatchScenarioMapping.assigned_at.desc())
        .all()
    )

    results: list[CallSimulationScenarioResponse] = []
    for mapping in mappings:
        scenario = db.query(Scenario).filter(Scenario.id == mapping.scenario_id).first()
        if not scenario:
            continue
        variations = (
            db.query(ScenarioVariation)
            .filter(
                ScenarioVariation.scenario_id == scenario.id,
                ScenarioVariation.is_active == True,
            )
            .all()
        )
        results.append(
            _serialize_scenario(
                db,
                scenario,
                batch=batch,
                mapping=mapping,
                variations=variations,
                highlighted_batch_id=batch.id,
            )
        )

    return results


# Registered before the /scenarios/{scenario_id} routes, which would otherwise capture DELETE /scenarios/sync.
@router.delete("/scenarios/sync", response_model=SuccessResponse)
async def delete_scenario_from_supabase(
    sync_data: dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    scenario_id = str(sync_data.get("scenarioId") or "").strip()
    if not scenario_id:
        raise HTTPException(status_code=400, detail="scenarioId required")

    scenario = db.query(Scenario).filter(Scenario.id == scenario_id).first()
    if scenario is not None:
        _get_accessible_scenario(db, current_user, scenario_id)

    try:
        supabase = _require_supabase_storage(
            "Supabase sync is required for call simulation scenario cleanup."
        )
        _delete_supabase_scenario_mirror(
            db,
            supabase,
            source_scenario_id=scenario_id,
        )
        return SuccessResponse(message="Scenario cleanup completed successfully")
    except Exception as exc:
        logger.error("Error deleting scenario from Supabase: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to delete scenario from Supabase: {str(exc)}"
        ) from exc


@router.get("/scenarios/{scenario_id}", response_model=CallSimulationScenarioResponse)
async def get_call_simulation_scenario(
    scenario_id: str,
    batch_id: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    scenario = _get_accessible_scenario(db, current_user, scenario_id)

    batch = _get_accessible_batch(db, current_user, batch_id) if batch_id else None
    mapping = None
    if batch is not None:
        mapping = (
            db.query(BatchScenarioMapping)
            .filter(
                BatchScenarioMapping.scenario_id == scenario.id,
                BatchScenarioMapping.batch_id == batch.id,
                BatchScenarioMapping.is_active == True,
            )
            .order_by(BatchScenarioMapping.assigned_at.desc())
            .first()
        )

    if mapping is None:
        if batch is not None:
            batch = None
        mapping = (
            db.query(BatchScenarioMapping)
            .filter(
                BatchScenarioMapping.scenario_id == scenario.id,
                BatchScenarioMapping.is_active == True,
            )
            .order_by(BatchScenarioMapping.assigned_at.desc())
            .first()
        )
        if batch is None and mapping is not None:
            batch = db.query(Batch).filter(Batch.id == mapping.batch_id).first()
    variations = (
        db.query(ScenarioVariation)
        .filter(
            ScenarioVariation.scenario_id == scenario.id,
            ScenarioVariation.is_active == True,
        )
        .order_by(ScenarioVariation.created_at.asc())
        .all()
    )
    return _serialize_scenario(
        db,
        scenario,
        batch=batch,
        mapping=mapping,
        variations=variations,
        highlighted_batch_id=batch.id if batch else None,
    )


@router.put("/scenarios/{scenario_id}", response_model=CallSimulationScenarioResponse)
async def update_call_simulation_scenario(
    scenario_id: str,
    scenario_update: CallSimulationScenarioUpdate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    scenario = _get_owned_scenario_for_audio_management(db, current_user, scenario_id)
    previous_config = _resolve_call_simulation_config(scenario)
    previous_audio_bindings = _collect_scenario_audio_bindings(
        scenario,
        use_shared_ringer_audio=_coerce_call_simulation_bool(
            previous_config.get("use_shared_ringer_audio"),
            fallback=True,
        ),
        use_shared_hold_audio=_coerce_call_simulation_bool(
            previous_config.get("use_shared_hold_audio"),
            fallback=True,
        ),
    )
    trainer_audio_settings = _get_trainer_call_audio_settings(current_user)
    update_fields = set(scenario_update.model_fields_set or set())
    normalized_expected_keywords = (
        _normalize_keyword_list(scenario_update.expected_keywords)
        if scenario_update.expected_keywords is not None
        else list(scenario.expected_keywords or [])
    )
    row_assets = (
        _build_call_simulation_row_assets(
            rows=list(scenario_update.script_rows or []),
            expected_keywords=normalized_expected_keywords,
        )
        if scenario_update.script_rows is not None
        else None
    )

    if scenario_update.title is not None:
        scenario.title = scenario_update.title.strip()
    if scenario_update.description is not None:
        scenario.description = scenario_update.description
    if scenario_update.concept is not None:
        scenario.concept = (scenario_update.concept or "").strip() or None
    if scenario_update.opening_prompt is not None:
        scenario.opening_prompt = scenario_update.opening_prompt.strip()
        # Regenerate TTS for opening prompt if changed and no audio provided
        if not scenario.opening_prompt_audio:
            if get_tts_service().is_available():
                try:
                    tts_result = await text_to_speech_for_persistence(
                        scenario.opening_prompt,
                        voice_name="Kore",
                        speaking_style="professionally",
                    )
                    upload_bytes = _coerce_audio_bytes(tts_result.get("audio_bytes"))
                    if upload_bytes is None and isinstance(tts_result.get("audio_base64"), str) and tts_result.get("audio_base64").strip():
                        try:
                            upload_bytes = b64decode(tts_result.get("audio_base64"))
                        except Exception:
                            upload_bytes = None

                    if upload_bytes:
                        supabase_client = get_supabase_client()
                        audio_url = supabase_client.upload_call_simulation_asset(
                            file_data=upload_bytes,
                            trainer_id=current_user.id,
                            asset_kind="opening-prompts",
                            filename=f"{scenario.id}_opening.wav",
                            scenario_id=scenario.id,
                            content_type=str(tts_result.get("audio_content_type") or "audio/wav").strip() or "audio/wav",
                        )
                        if audio_url:
                            scenario.opening_prompt_audio = audio_url
                except Exception as exc:
                    logger.warning("Failed to generate TTS for updated opening prompt: %s", exc)
            else:
                logger.info(
                    "Skipping opening prompt TTS generation for updated scenario %s because no server-side TTS provider is available.",
                    scenario.id,
                )
    if scenario_update.difficulty is not None:
        scenario.difficulty = scenario_update.difficulty
    if scenario_update.purpose is not None:
        scenario.purpose = scenario_update.purpose
    if scenario_update.expected_keywords is not None:
        scenario.expected_keywords = normalized_expected_keywords
    if scenario_update.estimated_duration is not None:
        scenario.estimated_duration = scenario_update.estimated_duration
    if scenario_update.member_profile is not None:
        scenario.member_profile = _normalize_json_object(scenario_update.member_profile)
    if scenario_update.cxone_metadata is not None:
        scenario.cxone_metadata = _normalize_json_object(scenario_update.cxone_metadata)
    if scenario_update.call_simulation_config is not None:
        scenario.call_simulation_config = _normalize_json_object(scenario_update.call_simulation_config)
    if scenario_update.is_published is not None:
        scenario.is_published = scenario_update.is_published
        scenario.is_draft = not scenario_update.is_published

    if row_assets:
        _validate_call_simulation_member_audio_assets(row_assets)
        first_member_row = row_assets.get("first_member_row")
        first_csr_row = row_assets.get("first_csr_row")
        default_problem_statement = (
            str(first_member_row.get("script") or "").strip()
            if isinstance(first_member_row, dict)
            else str(first_csr_row.get("script") or "").strip()
        )
        default_member_name = (
            str(first_member_row.get("actor_name") or "").strip()
            if isinstance(first_member_row, dict)
            else "Scenario Member"
        ) or "Scenario Member"

        scenario.member_profile = {
            **_normalize_json_object(scenario.member_profile),
            "name": str(_normalize_json_object(scenario.member_profile).get("name") or default_member_name).strip() or default_member_name,
            "concept": str(_normalize_json_object(scenario.member_profile).get("concept") or scenario.concept or "").strip() or None,
            "problem_statement": str(
                _normalize_json_object(scenario.member_profile).get("problem_statement") or default_problem_statement
            ).strip() or default_problem_statement,
        }
        scenario.cxone_metadata = {
            **_normalize_json_object(scenario.cxone_metadata),
            "member_name": str(_normalize_json_object(scenario.cxone_metadata).get("member_name") or scenario.member_profile.get("name") or default_member_name).strip() or default_member_name,
            "concept": str(_normalize_json_object(scenario.cxone_metadata).get("concept") or scenario.concept or "").strip() or None,
            "problem_statement": str(
                _normalize_json_object(scenario.cxone_metadata).get("problem_statement")
                or scenario.member_profile.get("problem_statement")
                or default_problem_statement
            ).strip() or default_problem_statement,
        }
        scenario.call_simulation_config = {
            **_normalize_json_object(scenario.call_simulation_config),
            "mode": "dialer_call_scenario",
            "concept": str(_normalize_json_object(scenario.call_simulation_config).get("concept") or scenario.concept or "").strip() or None,
            "topic": str(
                _normalize_json_object(scenario.call_simulation_config).get("topic")
                or scenario.title
            ).strip() or scenario.title,
            "script_rows": row_assets["script_rows"],
            "scenario_groups": row_assets["scenario_groups"],
            "script_flow": row_assets["script_flow"],
            "show_actor_script_overlay": True,
            "require_hold_before_member_response": True,
        }

    scenario.call_simulation_config = {
        **_normalize_json_object(scenario.call_simulation_config),
        "use_shared_ringer_audio": _coerce_call_simulation_bool(
            _normalize_json_object(scenario.call_simulation_config).get("use_shared_ringer_audio"),
            fallback=True,
        ),
        "use_shared_hold_audio": _coerce_call_simulation_bool(
            _normalize_json_object(scenario.call_simulation_config).get("use_shared_hold_audio"),
            fallback=True,
        ),
    }
    scenario.ringer_audio_url, scenario.hold_audio_url = _resolve_scenario_audio_urls(
        call_simulation_config=scenario.call_simulation_config,
        trainer_audio_settings=trainer_audio_settings,
        current_ringer_audio_url=scenario.ringer_audio_url,
        current_hold_audio_url=scenario.hold_audio_url,
        incoming_ringer_audio_url=scenario_update.ringer_audio_url if "ringer_audio_url" in update_fields else _UNSET,
        incoming_hold_audio_url=scenario_update.hold_audio_url if "hold_audio_url" in update_fields else _UNSET,
    )
    _require_supabase_storage_public_url(
        scenario.ringer_audio_url,
        label="Trainer-uploaded ringer audio",
    )

    active_mapping = (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.scenario_id == scenario.id,
            BatchScenarioMapping.is_active == True,
        )
        .order_by(BatchScenarioMapping.assigned_at.desc())
        .first()
    )
    batch = db.query(Batch).filter(Batch.id == active_mapping.batch_id).first() if active_mapping else None

    if scenario_update.batch_id:
        batch = _get_accessible_batch(db, current_user, scenario_update.batch_id)
        existing_mapping = (
            db.query(BatchScenarioMapping)
            .filter(
                BatchScenarioMapping.scenario_id == scenario.id,
                BatchScenarioMapping.batch_id == batch.id,
            )
            .first()
        )
        if existing_mapping:
            existing_mapping.is_active = True
            existing_mapping.assigned_by = current_user.id
            existing_mapping.assigned_at = datetime.utcnow()
            active_mapping = existing_mapping
        else:
            active_mapping = BatchScenarioMapping(
                id=str(uuid.uuid4()),
                batch_id=batch.id,
                scenario_id=scenario.id,
                assigned_by=current_user.id,
                is_active=True,
            )
            db.add(active_mapping)

        scenario.lob = batch.lob

    resolved_batch_id = batch.id if batch else active_mapping.batch_id if active_mapping else None
    if resolved_batch_id:
        scenario.call_simulation_config = _apply_batch_kpi_to_call_simulation_config(
            scenario.call_simulation_config,
            kpi_config=_get_effective_kpi_config(db, resolved_batch_id),
            batch_id=resolved_batch_id,
        )

    if scenario_update.variations is not None:
        _deactivate_scenario_variations(
            db,
            scenario_id=scenario.id,
        )

        for variation_data in scenario_update.variations:
            db.add(
                ScenarioVariation(
                    id=str(uuid.uuid4()),
                    scenario_id=scenario.id,
                    actor_name=variation_data.actor_name.strip(),
                    script=variation_data.script.strip(),
                    score=variation_data.score,
                    branching_logic=variation_data.branching_logic,
                    is_active=True,
                )
            )
    elif row_assets:
        _deactivate_scenario_variations(
            db,
            scenario_id=scenario.id,
        )
        for variation_data in row_assets["variations"]:
            db.add(
                ScenarioVariation(
                    id=str(uuid.uuid4()),
                    scenario_id=scenario.id,
                    actor_name=str(variation_data["actor_name"]).strip(),
                    script=str(variation_data["script"]).strip(),
                    score=_coerce_nonnegative_float(variation_data.get("score")),
                    branching_logic=variation_data.get("branching_logic"),
                    is_active=True,
                )
            )

    if row_assets:
        class _StepProxy:
            def __init__(self, payload: dict[str, Any]) -> None:
                for key, value in payload.items():
                    setattr(self, key, value)

        await _replace_scenario_steps(
            db,
            scenario=scenario,
            steps=[_StepProxy(step) for step in row_assets["steps"]],
        )
    elif scenario_update.steps is not None:
        await _replace_scenario_steps(
            db,
            scenario=scenario,
            steps=scenario_update.steps,
        )

    current_use_shared_ringer_audio = _coerce_call_simulation_bool(
        _normalize_json_object(scenario.call_simulation_config).get("use_shared_ringer_audio"),
        fallback=True,
    )
    current_use_shared_hold_audio = _coerce_call_simulation_bool(
        _normalize_json_object(scenario.call_simulation_config).get("use_shared_hold_audio"),
        fallback=True,
    )
    _sync_call_simulation_audio_assets_for_scenario(
        db,
        scenario=scenario,
        trainer_id=str(scenario.created_by or current_user.id),
        use_shared_ringer_audio=current_use_shared_ringer_audio,
        use_shared_hold_audio=current_use_shared_hold_audio,
    )
    current_audio_bindings = _collect_scenario_audio_bindings(
        scenario,
        use_shared_ringer_audio=current_use_shared_ringer_audio,
        use_shared_hold_audio=current_use_shared_hold_audio,
    )
    _cleanup_removed_scenario_audio_assets(
        db,
        trainer_id=str(scenario.created_by or current_user.id),
        scenario_id=scenario.id,
        previous_bindings=previous_audio_bindings,
        current_bindings=current_audio_bindings,
    )

    db.flush()
    _sync_call_simulation_assignments_for_scenario(db, scenario.id)
    _sync_call_simulation_scenario_mirror_or_raise(
        db,
        scenario=scenario,
        trainer_id=str(scenario.created_by or current_user.id),
        batch_id=resolved_batch_id,
        detail="Supabase sync is required before updating a Call Simulation scenario.",
    )
    db.commit()
    db.refresh(scenario)

    variations = (
        db.query(ScenarioVariation)
        .filter(
            ScenarioVariation.scenario_id == scenario.id,
            ScenarioVariation.is_active == True,
        )
        .order_by(ScenarioVariation.created_at.asc())
        .all()
    )
    if active_mapping and not batch:
        batch = db.query(Batch).filter(Batch.id == active_mapping.batch_id).first()

    return _serialize_scenario(
        db,
        scenario,
        batch=batch,
        mapping=active_mapping,
        variations=variations,
        highlighted_batch_id=batch.id if batch else None,
    )


@router.delete("/scenarios/{scenario_id}", response_model=SuccessResponse)
async def delete_call_simulation_scenario(
    scenario_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    scenario = _get_owned_scenario_for_audio_management(db, current_user, scenario_id)

    scenario.is_published = False
    scenario.is_draft = True

    mappings = (
        db.query(BatchScenarioMapping)
        .filter(BatchScenarioMapping.scenario_id == scenario.id)
        .all()
    )
    for mapping in mappings:
        mapping.is_active = False

    variations = (
        db.query(ScenarioVariation)
        .filter(ScenarioVariation.scenario_id == scenario.id)
        .all()
    )
    for variation in variations:
        variation.is_active = False

    _sync_call_simulation_assignments_for_scenario(db, scenario.id)
    _delete_call_simulation_scenario_mirror_or_raise(
        db,
        source_scenario_id=scenario.id,
        detail="Supabase sync is required before archiving a Call Simulation scenario.",
    )
    db.commit()
    return SuccessResponse(message="Scenario archived successfully")


@router.post("/scenarios/sync", response_model=SuccessResponse)
async def sync_scenario_to_supabase(
    sync_data: dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """Sync scenario data to Supabase"""
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    try:
        supabase = _require_supabase_storage(
            "Supabase sync is required for call simulation scenario mirroring."
        )

        # Handle syncFromDatabase flag for bulk upload scenarios
        if sync_data.get("syncFromDatabase"):
            scenario_id = sync_data.get("scenarioId")
            if not scenario_id:
                raise HTTPException(status_code=400, detail="scenarioId required when syncFromDatabase is true")

            # Validate scenario exists and belongs to trainer
            scenario = _get_accessible_scenario(db, current_user, scenario_id)
            logger.debug("Syncing scenario %s from database to Supabase", scenario_id)
            sync_batch_id = sync_data.get("batchId")
            if sync_batch_id:
                _get_accessible_batch(db, current_user, str(sync_batch_id))
            elif sync_data.get("batch_id"):
                sync_batch_id = sync_data.get("batch_id")
                _get_accessible_batch(db, current_user, str(sync_batch_id))
            else:
                latest_mapping = (
                    db.query(BatchScenarioMapping)
                    .filter(
                        BatchScenarioMapping.scenario_id == scenario.id,
                        BatchScenarioMapping.is_active == True,
                    )
                    .order_by(BatchScenarioMapping.assigned_at.desc())
                    .first()
                )
                sync_batch_id = latest_mapping.batch_id if latest_mapping else None

            scenario_config = _resolve_call_simulation_config_for_batch(
                db,
                scenario,
                batch_id=str(sync_batch_id) if sync_batch_id else None,
            )
            sanitized_script_flow = _sanitize_supabase_script_flow(
                scenario_config.get("script_flow")
            )
            passing_score = _resolve_call_scenario_passing_score(
                scenario,
                float(
                    _get_effective_kpi_config(db, str(sync_batch_id) if sync_batch_id else None).passing_score
                    or DEFAULT_PASSING_SCORE
                ),
            )
            
            # Build scenario data from database scenario
            scenario_sync_data = {
                "source_scenario_id": str(scenario.id),
                "trainer_id": str(current_user.id),
                "title": scenario.title,
                "topic": str(scenario_config.get("topic") or scenario.lob or scenario.title),
                "description": scenario.description,
                "target_kpis": _normalize_json_object(scenario_config.get("target_kpis")),
                "script_flow": sanitized_script_flow,
                "ringer_audio_url": scenario.ringer_audio_url,
                "hold_audio_url": scenario.hold_audio_url,
                "difficulty": scenario.difficulty or "intermediate",
                "estimated_duration_seconds": scenario.estimated_duration or 300,
                "passing_score": passing_score,
                "is_published": bool(scenario.is_published),
                "is_active": True,
                "metadata": scenario_config,
            }
        else:
            # Handle full scenario data sync from frontend
            scenario_data = sync_data.get("scenario")
            if not scenario_data:
                raise HTTPException(status_code=400, detail="scenario data required")
            if not isinstance(scenario_data, dict):
                raise HTTPException(status_code=400, detail="scenario data must be an object")

            logger.debug("Syncing scenario data to Supabase: %s", scenario_data.get("scenarioId"))
            sanitized_script_flow = _sanitize_supabase_script_flow(
                scenario_data.get("scriptFlow")
            )

            scenario_sync_data = {
                "source_scenario_id": str(scenario_data.get("scenarioId")),
                "trainer_id": str(current_user.id),
                "title": str(scenario_data.get("title", "")),
                "topic": str(scenario_data.get("topic", "")),
                "description": scenario_data.get("description"),
                "target_kpis": _normalize_json_object(scenario_data.get("targetKpis")),
                "script_flow": sanitized_script_flow,
                "ringer_audio_url": scenario_data.get("ringerAudioUrl"),
                "hold_audio_url": scenario_data.get("holdAudioUrl"),
                "difficulty": scenario_data.get("difficulty") or "intermediate",
                "estimated_duration_seconds": scenario_data.get("estimatedDurationSeconds") or 300,
                "passing_score": float(scenario_data.get("passingScore", 80)),
                "is_published": bool(scenario_data.get("isPublished", True)),
                "is_active": bool(scenario_data.get("isActive", True)),
                "metadata": _normalize_json_object(scenario_data.get("metadata")),
            }

        if not _legacy_call_simulation_mirror_relations_ready(
            db,
            ("call_scenarios",),
            context=f"manual scenario sync for {scenario_sync_data.get('source_scenario_id')}",
        ):
            return SuccessResponse(
                message="Scenario data already persists through the primary Supabase Postgres connection. Legacy mirror tables are not enabled in this project."
            )

        try:
            # Try to upsert the scenario record - Supabase will use the unique index on source_scenario_id
            result = supabase.table("call_scenarios").upsert(
                scenario_sync_data,
                ignore_duplicates=False
            ).execute()
            
            logger.info("Synced scenario %s to Supabase", scenario_sync_data.get("source_scenario_id"))
        except Exception as supabase_error:
            if _is_missing_supabase_table_error(supabase_error):
                _log_legacy_supabase_mirror_skip(
                    f"manual scenario sync for {scenario_sync_data.get('source_scenario_id')}",
                    supabase_error,
                )
                return SuccessResponse(
                    message="Scenario saved through the primary Supabase Postgres connection. Legacy mirror tables are not enabled in this project."
                )
            # If upsert fails, try insert or update separately
            logger.warning("Upsert failed, trying insert/update approach: %s", supabase_error)
            try:
                # Check if record exists
                existing = supabase.table("call_scenarios").select("id").eq(
                    "source_scenario_id", scenario_sync_data["source_scenario_id"]
                ).execute()
                
                if existing.data and len(existing.data) > 0:
                    # Update existing
                    result = supabase.table("call_scenarios").update(
                        scenario_sync_data
                    ).eq("source_scenario_id", scenario_sync_data["source_scenario_id"]).execute()
                    logger.info("Updated scenario %s in Supabase", scenario_sync_data.get("source_scenario_id"))
                else:
                    # Insert new
                    result = supabase.table("call_scenarios").insert(
                        scenario_sync_data
                    ).execute()
                    logger.info("Inserted scenario %s into Supabase", scenario_sync_data.get("source_scenario_id"))
            except Exception as fallback_error:
                if _is_missing_supabase_table_error(fallback_error):
                    _log_legacy_supabase_mirror_skip(
                        f"manual scenario sync fallback for {scenario_sync_data.get('source_scenario_id')}",
                        fallback_error,
                    )
                    return SuccessResponse(
                        message="Scenario saved through the primary Supabase Postgres connection. Legacy mirror tables are not enabled in this project."
                    )
                logger.error("Fallback insert/update failed: %s", fallback_error)
                raise fallback_error

        _sync_supabase_scenario_authoring_tables(
            db,
            supabase,
            source_scenario_id=scenario_sync_data["source_scenario_id"],
            trainer_id=scenario_sync_data["trainer_id"],
            title=scenario_sync_data.get("title"),
            description=scenario_sync_data.get("description"),
            topic=str(scenario_sync_data.get("topic") or ""),
            target_kpis=_normalize_json_object(scenario_sync_data.get("target_kpis")),
            script_flow=_sanitize_supabase_script_flow(scenario_sync_data.get("script_flow")),
            ringer_audio_url=_normalize_optional_url(scenario_sync_data.get("ringer_audio_url")),
            hold_audio_url=_normalize_optional_url(scenario_sync_data.get("hold_audio_url")),
            difficulty=_normalize_optional_url(scenario_sync_data.get("difficulty")),
            estimated_duration_seconds=scenario_sync_data.get("estimated_duration_seconds"),
            is_published=bool(scenario_sync_data.get("is_published", True)),
            metadata=_normalize_json_object(scenario_sync_data.get("metadata")),
        )

        return SuccessResponse(message="Scenario sync completed successfully")
    except Exception as exc:
        logger.error("Error syncing scenario to Supabase: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to sync scenario to Supabase: {str(exc)}"
        ) from exc


@router.post("/kpi/sync", response_model=SuccessResponse)
async def sync_kpi_to_supabase(
    sync_data: dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """Sync KPI data to Supabase"""
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    try:
        supabase = _require_supabase_storage(
            "Supabase sync is required for call simulation KPI mirroring."
        )

        scenario_group_ids = sync_data.get("scenarioGroupIds", [])
        metrics = sync_data.get("metrics", [])

        if not isinstance(scenario_group_ids, list) or not scenario_group_ids:
            raise HTTPException(status_code=400, detail="scenarioGroupIds required")
        if not isinstance(metrics, list) or not metrics:
            raise HTTPException(status_code=400, detail="metrics required")

        normalized_scenario_group_ids = [
            scenario_group_id
            for scenario_group_id in (
                _normalize_uuid_candidate(value) for value in scenario_group_ids
            )
            if scenario_group_id
        ]
        if not normalized_scenario_group_ids:
            raise HTTPException(
                status_code=400,
                detail="scenarioGroupIds must contain at least one UUID-shaped scenario id",
            )

        normalized_metrics: list[dict[str, Any]] = []
        for metric in metrics:
            if not isinstance(metric, dict):
                continue
            metric_name = str(metric.get("metricName") or "").strip()
            if not metric_name:
                continue
            try:
                weight_value = float(metric.get("weightPercentage") or 0)
            except (TypeError, ValueError):
                weight_value = 0.0
            normalized_metrics.append(
                {
                    "metric_name": metric_name,
                    "weight_percentage": max(0, round(weight_value)),
                }
            )

        if not normalized_metrics:
            raise HTTPException(status_code=400, detail="metrics must contain at least one named KPI weight")

        if not _legacy_call_simulation_mirror_relations_ready(
            db,
            ("kpi_metrics",),
            context=f"kpi sync for scenario groups {', '.join(normalized_scenario_group_ids)}",
        ):
            return SuccessResponse(
                message="KPI settings are already saved in Supabase Postgres. Legacy mirror tables are not enabled in this project."
            )

        try:
            supabase.table("kpi_metrics").delete().in_(
                "scenario_group_id",
                normalized_scenario_group_ids,
            ).execute()

            metric_rows = [
                {
                    "scenario_group_id": scenario_group_id,
                    **metric,
                }
                for scenario_group_id in normalized_scenario_group_ids
                for metric in normalized_metrics
            ]
            supabase.table("kpi_metrics").insert(metric_rows).execute()
        except Exception as exc:
            if _is_missing_supabase_table_error(exc):
                _log_legacy_supabase_mirror_skip(
                    f"kpi sync for scenario groups {', '.join(normalized_scenario_group_ids)}",
                    exc,
                )
                return SuccessResponse(
                    message="KPI settings are already saved in Supabase Postgres. Legacy mirror tables are not enabled in this project."
                )
            raise

        return SuccessResponse(message="KPI sync completed successfully")
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error syncing KPI to Supabase: %s", exc)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to sync KPI to Supabase: {str(exc)}"
        ) from exc


@router.post("/audio/sync", response_model=SuccessResponse)
async def sync_call_audio_to_supabase(
    sync_data: dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    """Mirror updated trainer call-tone settings to the Supabase scenario records."""
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    try:
        supabase = _require_supabase_storage(
            "Supabase sync is required for Call Simulation audio mirroring."
        )
        requested_ids = sync_data.get("scenario_ids") or sync_data.get("scenarioIds") or []
        normalized_requested_ids = [
            scenario_id
            for scenario_id in (
                _normalize_uuid_candidate(value) for value in requested_ids
            )
            if scenario_id
        ]

        scenario_query = db.query(Scenario).filter(
            Scenario.created_by == current_user.id,
            Scenario.is_published == True,
        )
        if normalized_requested_ids:
            scenario_query = scenario_query.filter(Scenario.id.in_(normalized_requested_ids))

        scenarios = scenario_query.order_by(Scenario.updated_at.desc()).all()
        synced_count = 0

        for scenario in scenarios:
            latest_mapping = (
                db.query(BatchScenarioMapping)
                .filter(
                    BatchScenarioMapping.scenario_id == scenario.id,
                    BatchScenarioMapping.is_active == True,
                )
                .order_by(BatchScenarioMapping.assigned_at.desc())
                .first()
            )
            _sync_call_simulation_scenario_to_supabase_from_db(
                supabase,
                db=db,
                scenario=scenario,
                trainer_id=current_user.id,
                batch_id=latest_mapping.batch_id if latest_mapping else None,
            )
            synced_count += 1

        logger.info(
            "Synchronized Call Simulation audio settings to Supabase for %s scenario(s) owned by trainer %s",
            synced_count,
            current_user.id,
        )
        return SuccessResponse(
            message=f"Call audio sync completed for {synced_count} Call Simulation scenario(s)"
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error syncing Call Simulation audio to Supabase: %s", exc, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to sync Call Simulation audio to Supabase: {str(exc)}",
        ) from exc
