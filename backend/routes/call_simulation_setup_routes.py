"""Call simulation trainer setup routes: variations, batch mapping, assignments, KPI config, bulk upload, audio settings and assets.

Split out of call_simulation_routes.py. Routes register on that module's shared `router`,
which imports this module at its end, so route order and URLs are unchanged.
"""

from __future__ import annotations

from ..services.recycle_bin import record_deletion
from .call_simulation_routes import (  # noqa: F401
    Any,
    BatchKPIConfig,
    BatchKPIConfigCreate,
    BatchKPIConfigResponse,
    BatchKPIConfigUpdate,
    BatchScenarioMapping,
    BatchScenarioMappingCreate,
    Body,
    BulkUploadResponse,
    CallSimulationAssignment,
    CallSimulationAssignmentCreate,
    CallSimulationAssignmentResponse,
    CallSimulationAssignmentTargetResponse,
    CallSimulationAudioAsset,
    CallSimulationAudioAssetResponse,
    CallSimulationAudioAssetUploadResponse,
    CallSimulationAudioSettingsResponse,
    CallSimulationAudioSettingsUpdate,
    DEFAULT_MAX_ATTEMPTS,
    Depends,
    File,
    Form,
    HTTPException,
    Header,
    Optional,
    Query,
    Response,
    Scenario,
    ScenarioVariation,
    ScenarioVariationCreate,
    ScenarioVariationResponse,
    ScenarioVariationUpdate,
    Session,
    StreamingResponse,
    SuccessResponse,
    UploadFile,
    UserRole,
    Workbook,
    _UNSET,
    _apply_batch_kpi_to_call_simulation_config,
    _build_bulk_upload_rows_from_dataframe,
    _build_bulk_upload_rows_from_document,
    _build_call_simulation_row_assets,
    _create_call_simulation_audio_asset_record,
    _deactivate_call_simulation_audio_asset_record,
    _ensure_pandas,
    _extract_docx_paragraphs,
    _find_active_call_simulation_audio_asset,
    _get_accessible_batch,
    _get_accessible_scenario,
    _get_effective_kpi_config,
    _get_owned_scenario_for_audio_management,
    _get_trainer_call_audio_settings,
    _log_call_simulation_audio_action,
    _normalize_keyword_list,
    _normalize_optional_url,
    _normalize_uuid_candidate,
    _parse_uploaded_document_metadata,
    _persist_trainer_call_audio_settings,
    _prepare_call_simulation_audio_upload,
    _replace_scenario_steps,
    _require_trainer,
    _resolve_call_assignment_max_attempts,
    _serialize_call_simulation_audio_asset,
    _serialize_trainer_call_audio_settings,
    _sync_call_simulation_assignments_for_scenario,
    _sync_call_simulation_batch_mirror_or_raise,
    _sync_call_simulation_scenario_mirror_or_raise,
    _upsert_call_simulation_assignment,
    _validate_kpi_weights,
    auth_utils,
    datetime,
    get_db,
    get_supabase_client,
    io,
    router,
    uuid,
)


# ==================== Variation Management ====================


@router.post("/variations", response_model=ScenarioVariationResponse, status_code=201)
async def create_variation(
    variation_data: ScenarioVariationCreate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    _get_accessible_scenario(db, current_user, variation_data.scenario_id)

    new_variation = ScenarioVariation(
        id=str(uuid.uuid4()),
        scenario_id=variation_data.scenario_id,
        actor_name=variation_data.actor_name.strip(),
        script=variation_data.script.strip(),
        score=variation_data.score,
        branching_logic=variation_data.branching_logic,
        is_active=True,
    )
    db.add(new_variation)
    db.commit()
    db.refresh(new_variation)
    return ScenarioVariationResponse.model_validate(new_variation)


@router.get("/variations/{variation_id}", response_model=ScenarioVariationResponse)
async def get_variation(
    variation_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    variation = db.query(ScenarioVariation).filter(ScenarioVariation.id == variation_id).first()
    if not variation:
        raise HTTPException(status_code=404, detail="Variation not found")

    _get_accessible_scenario(db, current_user, variation.scenario_id)
    return ScenarioVariationResponse.model_validate(variation)


@router.put("/variations/{variation_id}", response_model=ScenarioVariationResponse)
async def update_variation(
    variation_id: str,
    variation_update: ScenarioVariationUpdate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    variation = db.query(ScenarioVariation).filter(ScenarioVariation.id == variation_id).first()
    if not variation:
        raise HTTPException(status_code=404, detail="Variation not found")

    _get_accessible_scenario(db, current_user, variation.scenario_id)

    if variation_update.actor_name is not None:
        variation.actor_name = variation_update.actor_name.strip()
    if variation_update.script is not None:
        variation.script = variation_update.script.strip()
    if variation_update.score is not None:
        variation.score = variation_update.score
    if variation_update.branching_logic is not None:
        variation.branching_logic = variation_update.branching_logic
    if variation_update.is_active is not None:
        variation.is_active = variation_update.is_active

    db.commit()
    db.refresh(variation)
    return ScenarioVariationResponse.model_validate(variation)


@router.delete("/variations/{variation_id}", response_model=SuccessResponse)
async def delete_variation(
    variation_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    variation = db.query(ScenarioVariation).filter(ScenarioVariation.id == variation_id).first()
    if not variation:
        raise HTTPException(status_code=404, detail="Variation not found")

    _get_accessible_scenario(db, current_user, variation.scenario_id)
    variation.is_active = False
    record_deletion(db, entity_type="scenario_variation", record=variation, user=current_user)
    db.commit()
    return SuccessResponse(message="Variation archived successfully")


@router.get("/scenarios/{scenario_id}/variations", response_model=list[ScenarioVariationResponse])
async def list_variations(
    scenario_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    _get_accessible_scenario(db, current_user, scenario_id)

    variations = (
        db.query(ScenarioVariation)
        .filter(
            ScenarioVariation.scenario_id == scenario_id,
            ScenarioVariation.is_active == True,
        )
        .order_by(ScenarioVariation.created_at.asc())
        .all()
    )
    return [ScenarioVariationResponse.model_validate(variation) for variation in variations]


# ==================== Batch Mapping ====================


@router.post("/batch-mapping", response_model=BatchScenarioMappingCreate)
async def create_batch_mapping(
    mapping_data: BatchScenarioMappingCreate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    _get_accessible_batch(db, current_user, mapping_data.batch_id)
    _get_accessible_scenario(db, current_user, mapping_data.scenario_id)

    existing = (
        db.query(BatchScenarioMapping)
        .filter(
            BatchScenarioMapping.batch_id == mapping_data.batch_id,
            BatchScenarioMapping.scenario_id == mapping_data.scenario_id,
        )
        .first()
    )
    if existing:
        existing.is_active = True
        existing.assigned_by = current_user.id
        existing.assigned_at = datetime.utcnow()
    else:
        db.add(
            BatchScenarioMapping(
                id=str(uuid.uuid4()),
                batch_id=mapping_data.batch_id,
                scenario_id=mapping_data.scenario_id,
                assigned_by=current_user.id,
                is_active=True,
            )
        )

    db.flush()
    _sync_call_simulation_assignments_for_scenario(db, mapping_data.scenario_id)
    scenario = db.query(Scenario).filter(Scenario.id == mapping_data.scenario_id).first()
    if scenario:
        _sync_call_simulation_scenario_mirror_or_raise(
            db,
            scenario=scenario,
            trainer_id=str(scenario.created_by or current_user.id),
            batch_id=mapping_data.batch_id,
            detail="Supabase sync is required before updating the Call Simulation batch mapping.",
        )
    db.commit()
    return BatchScenarioMappingCreate(
        batch_id=mapping_data.batch_id,
        scenario_id=mapping_data.scenario_id,
    )


@router.get("/assignment-targets", response_model=list[CallSimulationAssignmentTargetResponse])
async def get_assignment_targets(
    scenario_id: str = Query(...),
    batch_id: str = Query(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    _get_accessible_scenario(db, current_user, scenario_id)
    batch = _get_accessible_batch(db, current_user, batch_id)

    trainees = sorted(
        [user for user in batch.users if user.role == UserRole.TRAINEE and user.is_active],
        key=lambda trainee: (trainee.full_name or "").lower(),
    )
    trainee_ids = [trainee.id for trainee in trainees]
    assignments = (
        db.query(CallSimulationAssignment)
        .filter(
            CallSimulationAssignment.scenario_id == scenario_id,
            CallSimulationAssignment.batch_id == batch.id,
            CallSimulationAssignment.trainee_id.in_(trainee_ids or ["__none__"]),
        )
        .order_by(CallSimulationAssignment.updated_at.desc(), CallSimulationAssignment.assigned_at.desc())
        .all()
    )
    latest_assignments: dict[str, CallSimulationAssignment] = {}
    for assignment in assignments:
        if assignment.trainee_id not in latest_assignments:
            latest_assignments[assignment.trainee_id] = assignment

    return [
        CallSimulationAssignmentTargetResponse(
            trainee_id=trainee.id,
            trainee_name=trainee.full_name,
            trainee_email=trainee.email,
            language_dialect=trainee.language_dialect,
            batch_id=batch.id,
            batch_name=batch.name,
            wave_number=batch.wave_number,
            is_assigned=bool(latest_assignments.get(trainee.id) and latest_assignments[trainee.id].is_active),
            assignment_id=latest_assignments.get(trainee.id).id if latest_assignments.get(trainee.id) else None,
            assigned_at=latest_assignments.get(trainee.id).assigned_at if latest_assignments.get(trainee.id) else None,
            max_attempts=latest_assignments.get(trainee.id).max_attempts if latest_assignments.get(trainee.id) else None,
        )
        for trainee in trainees
    ]


@router.post("/assignments", response_model=CallSimulationAssignmentResponse)
async def assign_call_simulation_to_trainees(
    payload: CallSimulationAssignmentCreate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    scenario = _get_accessible_scenario(db, current_user, payload.scenario_id)
    batch = _get_accessible_batch(db, current_user, payload.batch_id)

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
    else:
        existing_mapping = BatchScenarioMapping(
            id=str(uuid.uuid4()),
            batch_id=batch.id,
            scenario_id=scenario.id,
            assigned_by=current_user.id,
            is_active=True,
        )
        db.add(existing_mapping)

    batch_trainees = [
        trainee
        for trainee in batch.users
        if trainee.role == UserRole.TRAINEE and trainee.is_active
    ]
    batch_trainee_ids = {trainee.id for trainee in batch_trainees}
    requested_trainee_ids = {trainee_id for trainee_id in payload.trainee_ids if trainee_id}
    if requested_trainee_ids:
        invalid_ids = sorted(requested_trainee_ids.difference(batch_trainee_ids))
        if invalid_ids:
            raise HTTPException(
                status_code=400,
                detail="One or more selected trainees do not belong to the chosen batch.",
            )
        selected_trainee_ids = requested_trainee_ids
    else:
        selected_trainee_ids = set(batch_trainee_ids)

    existing_assignments = (
        db.query(CallSimulationAssignment)
        .filter(
            CallSimulationAssignment.scenario_id == scenario.id,
            CallSimulationAssignment.trainee_id.in_(list(batch_trainee_ids) or ["__none__"]),
        )
        .all()
    )
    assignment_lookup = {
        assignment.trainee_id: assignment for assignment in existing_assignments
    }

    assignments_created = 0
    assignments_updated = 0
    assignments_deactivated = 0
    assigned_at = datetime.utcnow()
    resolved_max_attempts = _resolve_call_assignment_max_attempts(
        None,
        scenario=scenario,
        fallback=payload.max_attempts or DEFAULT_MAX_ATTEMPTS,
    )

    for trainee_id in sorted(selected_trainee_ids):
        assignment, changed = _upsert_call_simulation_assignment(
            assignment=assignment_lookup.get(trainee_id),
            scenario_id=scenario.id,
            trainee_id=trainee_id,
            trainer_id=current_user.id,
            batch_id=batch.id,
            assigned_at=assigned_at,
            max_attempts=resolved_max_attempts,
        )
        if assignment_lookup.get(trainee_id) is None:
            db.add(assignment)
            assignment_lookup[trainee_id] = assignment
            assignments_created += 1
        elif changed:
            assignments_updated += 1

    for trainee_id in sorted(batch_trainee_ids.difference(selected_trainee_ids)):
        assignment = assignment_lookup.get(trainee_id)
        if assignment and assignment.is_active and assignment.batch_id == batch.id:
            assignment.is_active = False
            assignments_deactivated += 1

    db.flush()
    _sync_call_simulation_assignments_for_scenario(db, scenario.id)
    _sync_call_simulation_scenario_mirror_or_raise(
        db,
        scenario=scenario,
        trainer_id=str(scenario.created_by or current_user.id),
        batch_id=batch.id,
        detail="Supabase sync is required before saving Call Simulation assignments.",
    )
    db.commit()

    return CallSimulationAssignmentResponse(
        scenario_id=scenario.id,
        batch_id=batch.id,
        assigned_trainee_ids=sorted(selected_trainee_ids),
        max_attempts=resolved_max_attempts,
        assignments_created=assignments_created,
        assignments_updated=assignments_updated,
        assignments_deactivated=assignments_deactivated,
    )


# ==================== KPI Configuration ====================


@router.post("/kpi-config", response_model=BatchKPIConfigResponse, status_code=201)
async def create_kpi_config(
    config_data: BatchKPIConfigCreate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    _get_accessible_batch(db, current_user, config_data.batch_id)
    _validate_kpi_weights(config_data)

    existing = (
        db.query(BatchKPIConfig)
        .filter(BatchKPIConfig.batch_id == config_data.batch_id)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="KPI config already exists for this batch")

    new_config = BatchKPIConfig(
        id=str(uuid.uuid4()),
        batch_id=config_data.batch_id,
        speech_to_text_weight=config_data.speech_to_text_weight,
        aht_weight=config_data.aht_weight,
        rate_of_speech_weight=config_data.rate_of_speech_weight,
        dead_air_weight=config_data.dead_air_weight,
        empathy_statements_weight=config_data.empathy_statements_weight,
        probing_questions_weight=config_data.probing_questions_weight,
        grammar_weight=config_data.grammar_weight,
        pronunciation_weight=config_data.pronunciation_weight,
        pacing_weight=config_data.pacing_weight,
        forbidden_words_penalty=config_data.forbidden_words_penalty,
        passing_score=config_data.passing_score,
        forbidden_words=_normalize_keyword_list(config_data.forbidden_words),
        empathy_keywords=_normalize_keyword_list(config_data.empathy_keywords),
        probing_keywords=_normalize_keyword_list(config_data.probing_keywords),
        target_aht_seconds=config_data.target_aht_seconds,
        target_ros_words_per_min=config_data.target_ros_words_per_min,
        target_dead_air_seconds=config_data.target_dead_air_seconds,
    )
    db.add(new_config)
    db.flush()
    _sync_call_simulation_batch_mirror_or_raise(
        db,
        batch_id=config_data.batch_id,
        fallback_trainer_id=str(current_user.id),
        detail="Supabase sync is required before creating the Call Simulation KPI rubric.",
    )
    db.commit()
    db.refresh(new_config)
    return BatchKPIConfigResponse.model_validate(new_config)


@router.get("/kpi-config/{batch_id}", response_model=BatchKPIConfigResponse)
async def get_kpi_config(
    batch_id: str,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    if current_user.role in [UserRole.ADMIN, UserRole.TRAINER]:
        _get_accessible_batch(db, current_user, batch_id)
    elif current_user.role == UserRole.TRAINEE:
        if batch_id not in {batch.id for batch in current_user.batches}:
            raise HTTPException(status_code=403, detail="Access denied")

    config = db.query(BatchKPIConfig).filter(BatchKPIConfig.batch_id == batch_id).first()
    if not config:
        raise HTTPException(status_code=404, detail="KPI config not found")
    return BatchKPIConfigResponse.model_validate(config)


@router.put("/kpi-config/{batch_id}", response_model=BatchKPIConfigResponse)
async def update_kpi_config(
    batch_id: str,
    config_update: BatchKPIConfigUpdate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    _get_accessible_batch(db, current_user, batch_id)

    config = db.query(BatchKPIConfig).filter(BatchKPIConfig.batch_id == batch_id).first()
    if not config:
        raise HTTPException(status_code=404, detail="KPI config not found")

    update_data = config_update.model_dump(exclude_unset=True)
    list_fields = {"forbidden_words", "empathy_keywords", "probing_keywords"}
    for field, value in update_data.items():
        setattr(config, field, _normalize_keyword_list(value) if field in list_fields else value)

    _validate_kpi_weights(config)
    db.flush()
    _sync_call_simulation_batch_mirror_or_raise(
        db,
        batch_id=batch_id,
        fallback_trainer_id=str(current_user.id),
        detail="Supabase sync is required before updating the Call Simulation KPI rubric.",
    )
    db.commit()
    db.refresh(config)
    return BatchKPIConfigResponse.model_validate(config)


# ==================== Bulk Upload ====================


@router.post("/bulk-upload", response_model=BulkUploadResponse)
async def bulk_upload_scenarios(
    batch_id: str,
    scenario_title: Optional[str] = None,
    file: UploadFile = File(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    batch = _get_accessible_batch(db, current_user, batch_id)
    trainer_audio_settings = _get_trainer_call_audio_settings(current_user)

    filename = file.filename or ""
    normalized_filename = filename.lower()
    document_metadata = _parse_uploaded_document_metadata(filename)
    document_title = document_metadata["title"]
    document_topic = document_metadata["topic"]
    document_description = document_metadata["description"]
    description_override: Optional[str] = None

    try:
        contents = await file.read()
        pd = _ensure_pandas()
        if normalized_filename.endswith(".csv"):
            if pd is None:
                raise HTTPException(status_code=503, detail='Pandas is required to parse CSV uploads.')
            dataframe = pd.read_csv(io.BytesIO(contents))
            script_rows, failed_rows, errors = _build_bulk_upload_rows_from_dataframe(dataframe)
        elif normalized_filename.endswith(".xlsx") or normalized_filename.endswith(".xls"):
            if pd is None:
                raise HTTPException(status_code=503, detail='Pandas is required to parse Excel uploads.')
            dataframe = pd.read_excel(io.BytesIO(contents))
            script_rows, failed_rows, errors = _build_bulk_upload_rows_from_dataframe(dataframe)
        elif normalized_filename.endswith(".txt"):
            paragraphs = [
                line.strip()
                for line in contents.decode("utf-8-sig", errors="ignore").splitlines()
                if line.strip()
            ]
            script_rows, failed_rows, errors, description_override = _build_bulk_upload_rows_from_document(
                paragraphs=paragraphs,
                filename=filename,
            )
            pd = _ensure_pandas()
            if pd is None:
                # build dataframe-like list-of-dicts fallback when pandas not present
                dataframe = script_rows
            else:
                dataframe = pd.DataFrame(script_rows)
        elif normalized_filename.endswith(".docx"):
            paragraphs = _extract_docx_paragraphs(contents)
            script_rows, failed_rows, errors, description_override = _build_bulk_upload_rows_from_document(
                paragraphs=paragraphs,
                filename=filename,
            )
            dataframe = pd.DataFrame(script_rows)
        else:
            try:
                dataframe = pd.read_csv(io.BytesIO(contents))
                script_rows, failed_rows, errors = _build_bulk_upload_rows_from_dataframe(dataframe)
            except Exception:
                try:
                    dataframe = pd.read_excel(io.BytesIO(contents))
                    script_rows, failed_rows, errors = _build_bulk_upload_rows_from_dataframe(dataframe)
                except Exception as exc:
                    raise HTTPException(
                        status_code=400,
                        detail=(
                            "Error reading upload. Provide a valid CSV, Excel, TXT, or DOCX file "
                            f"that contains Actor, Script, Score, and Scenario rows: {exc}"
                        ),
                    ) from exc
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=(
                "Error reading upload. Provide a valid CSV, Excel, TXT, or DOCX file "
                f"that contains Actor, Script, Score, and Scenario rows: {exc}"
            ),
        ) from exc

    if not script_rows:
        raise HTTPException(
            status_code=400,
            detail="No valid scenario rows were found. Provide Actor, Script, Score, and Scenario values.",
        )

    row_assets = _build_call_simulation_row_assets(rows=script_rows)
    grouped_rows = row_assets["scenario_groups"]
    template_columns = (
        list(dataframe.columns)
        if {"Actor", "Script", "Score", "Scenario"}.issubset(set(dataframe.columns))
        else ["Actor", "Script", "Score", "Scenario"]
    )

    scenario_title_text = str(scenario_title or "").strip() or document_title
    first_group = grouped_rows[0]
    first_csr_row = row_assets["first_csr_row"]
    first_member_row = row_assets["first_member_row"]
    existing_mappings = (
        db.query(BatchScenarioMapping)
        .join(Scenario, Scenario.id == BatchScenarioMapping.scenario_id)
        .filter(
            BatchScenarioMapping.batch_id == batch.id,
            Scenario.title == scenario_title_text,
            Scenario.created_by == current_user.id,
        )
        .order_by(BatchScenarioMapping.assigned_at.desc())
        .all()
    )
    retired_scenario_ids = {
        str(mapping.scenario_id)
        for mapping in existing_mappings
        if mapping.scenario_id
    }
    for mapping in existing_mappings:
        mapping.is_active = False

    target_scenario = Scenario(
        id=str(uuid.uuid4()),
        title=scenario_title_text,
        created_by=current_user.id,
        concept=(document_description or description_override or document_topic or "").strip() or None,
        opening_prompt="Answer the call, review the member context, and deliver the expected CSR spiel.",
    )
    db.add(target_scenario)
    db.flush()

    target_scenario.title = scenario_title_text
    target_scenario.description = (
        document_description
        or (description_override or "").strip()
        or f"Bulk uploaded scenario - {scenario_title_text}"
    )
    target_scenario.concept = (document_description or description_override or document_topic or target_scenario.concept or "").strip() or None
    target_scenario.opening_prompt = (
        "Answer the call, review the member context, and deliver the expected CSR spiel."
    )
    target_scenario.difficulty = target_scenario.difficulty
    target_scenario.purpose = target_scenario.purpose
    target_scenario.lob = batch.lob
    target_scenario.expected_keywords = []
    target_scenario.member_profile = {
        "name": first_member_row["actor"] if first_member_row else "Member",
        "member_id": None,
        "plan_type": None,
        "verification_status": None,
        "concept": (document_description or description_override or document_topic or target_scenario.concept or "").strip() or None,
        "problem_statement": first_member_row["script"] if first_member_row else first_csr_row["script"],
    }
    target_scenario.cxone_metadata = {
        "workspace_label": "MAX Mock Call",
        "crm_section": "Member Details",
        "source_template": file.filename,
        "document_title": document_title,
        "document_topic": document_topic,
        "document_description": document_description or description_override,
        "member_name": first_member_row["actor"] if first_member_row else "Member",
        "concept": (document_description or description_override or document_topic or target_scenario.concept or "").strip() or None,
        "problem_statement": first_member_row["script"] if first_member_row else first_csr_row["script"],
    }
    target_scenario.call_simulation_config = _apply_batch_kpi_to_call_simulation_config(
        {
            "source": "bulk_upload",
            "source_file_name": filename,
            "source_document_title": document_title,
            "source_document_topic": document_topic,
            "source_document_description": document_description or description_override,
            "use_google_asr": True,
            "template_columns": template_columns,
            "topic": document_topic or scenario_title_text,
            "script_rows": row_assets["script_rows"],
            "scenario_groups": grouped_rows,
            "script_flow": row_assets["script_flow"],
            "interface": "nice-cxone",
            "show_actor_script_overlay": True,
            "require_hold_before_member_response": True,
        },
        kpi_config=_get_effective_kpi_config(db, batch.id),
        batch_id=batch.id,
    )
    target_scenario.ringer_audio_url = trainer_audio_settings.get("ringer_audio_url")
    target_scenario.hold_audio_url = trainer_audio_settings.get("hold_audio_url")
    target_scenario.is_published = True
    target_scenario.is_draft = False

    db.add(
        BatchScenarioMapping(
            id=str(uuid.uuid4()),
            batch_id=batch.id,
            scenario_id=target_scenario.id,
            assigned_by=current_user.id,
            is_active=True,
        )
    )

    uploaded_steps = row_assets["steps"]
    variations_created = 0
    for row in row_assets["variations"]:
        db.add(
            ScenarioVariation(
                id=str(uuid.uuid4()),
                scenario_id=target_scenario.id,
                actor_name=row["actor_name"],
                script=row["script"],
                score=row["score"],
                branching_logic=row["branching_logic"],
                is_active=True,
            )
        )
        variations_created += 1

    class _StepProxy:
        def __init__(self, payload: dict[str, Any]) -> None:
            for key, value in payload.items():
                setattr(self, key, value)

    await _replace_scenario_steps(
        db,
        scenario=target_scenario,
        steps=[_StepProxy(step) for step in uploaded_steps],
    )

    _sync_call_simulation_assignments_for_scenario(db, target_scenario.id)
    for retired_scenario_id in retired_scenario_ids:
        if retired_scenario_id != target_scenario.id:
            _sync_call_simulation_assignments_for_scenario(db, retired_scenario_id)
    db.flush()
    _sync_call_simulation_scenario_mirror_or_raise(
        db,
        scenario=target_scenario,
        trainer_id=str(current_user.id),
        batch_id=batch.id,
        detail="Supabase sync is required before finishing the Call Simulation bulk upload.",
    )
    db.commit()

    return BulkUploadResponse(
        scenario_id=target_scenario.id,
        variations_created=variations_created,
        failed_rows=failed_rows,
        errors=errors,
    )


@router.get("/bulk-upload-template")
async def get_bulk_upload_template(
    format: str = Query("csv", pattern="^(csv|xlsx|txt)$"),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    rows = [
        ["Actor", "Script", "Score", "Scenario"],
        ["CSR", "Thank you for calling member support. May I have your full name?", 3, 1],
        ["CSR", "For security, may I verify your member ID?", 2, 1],
        ["Member", "I need help checking my account and a recent order.", "", 1],
        ["CSR", "I can help with that. May I verify your date of birth?", 3, 2],
        ["CSR", "Do you also have the order or reference number available?", 2, 2],
        ["Member", "I have the order number ready if you need it.", "", 2],
    ]

    if format == "txt":
        txt_lines = [
            "Call Verification and Account Support",
            "Member needs help verifying the account and checking a recent order.",
            "Actor | Script | Score | Scenario",
            "CSR | Thank you for calling member support. May I have your full name? | 3 | 1",
            "CSR | For security, may I verify your member ID? | 2 | 1",
            "Member | I need help checking my account and a recent order. | 0 | 1",
            "CSR | I can help with that. May I verify your date of birth? | 3 | 2",
            "Member | I have the order number ready if you need it. | 0 | 2",
        ]
        return Response(
            content="\n".join(txt_lines),
            media_type="text/plain",
            headers={"Content-Disposition": "attachment; filename=call-simulation-template.txt"},
        )

    if format == "csv":
        csv_lines = [
            ",".join(
                '"' + str(value).replace('"', '""') + '"' if isinstance(value, str) else str(value)
                for value in row
            )
            for row in rows
        ]
        return Response(
            content="\n".join(csv_lines),
            media_type="text/csv",
            headers={"Content-Disposition": "attachment; filename=call-simulation-template.csv"},
        )

    workbook = Workbook()
    worksheet = workbook.active
    worksheet.title = "Scenarios"
    for row in rows:
        worksheet.append(row)

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)

    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=call-simulation-template.xlsx"},
    )


# ==================== Trainer Asset Uploads ====================


@router.get("/audio-settings", response_model=CallSimulationAudioSettingsResponse)
async def get_call_simulation_audio_settings(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)
    return _serialize_trainer_call_audio_settings(current_user)


@router.put("/audio-settings", response_model=CallSimulationAudioSettingsResponse)
async def update_call_simulation_audio_settings(
    payload: CallSimulationAudioSettingsUpdate,
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    update_data = payload.model_dump(exclude_unset=True)
    if not update_data:
        raise HTTPException(status_code=400, detail="No Call Simulation audio changes were provided.")

    return _persist_trainer_call_audio_settings(
        db,
        current_user,
        ringer_audio_url=update_data.get("ringer_audio_url", _UNSET),
        hold_audio_url=update_data.get("hold_audio_url", _UNSET),
        ringer_audio_source="manual" if "ringer_audio_url" in update_data else _UNSET,
        hold_audio_source="manual" if "hold_audio_url" in update_data else _UNSET,
    )


@router.delete("/audio-settings", response_model=CallSimulationAudioSettingsResponse)
async def delete_call_simulation_audio_setting(
    asset_kind: str = Query(..., pattern="^(ringer|hold)$"),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    if asset_kind == "ringer":
        return _persist_trainer_call_audio_settings(db, current_user, ringer_audio_url=None, ringer_audio_source=None)
    return _persist_trainer_call_audio_settings(db, current_user, hold_audio_url=None, hold_audio_source=None)


@router.get("/audio-assets", response_model=list[CallSimulationAudioAssetResponse])
async def list_call_simulation_audio_assets(
    scenario_id: Optional[str] = Query(None),
    scope: Optional[str] = Query(None),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    normalized_scope = str(scope or "").strip().lower()
    if scenario_id:
        _get_accessible_scenario(db, current_user, scenario_id)

    query = (
        db.query(CallSimulationAudioAsset)
        .filter(
            CallSimulationAudioAsset.trainer_id == current_user.id,
            CallSimulationAudioAsset.is_active == True,
        )
        .order_by(CallSimulationAudioAsset.updated_at.desc(), CallSimulationAudioAsset.created_at.desc())
    )

    if scenario_id:
        query = query.filter(CallSimulationAudioAsset.scenario_id == scenario_id)
    elif normalized_scope == "shared":
        query = query.filter(
            CallSimulationAudioAsset.scenario_id.is_(None),
            CallSimulationAudioAsset.asset_kind.in_(["ringer", "hold"]),
        )

    assets = query.all()
    return [_serialize_call_simulation_audio_asset(asset) for asset in assets]


@router.post("/assets/audio", response_model=CallSimulationAudioAssetUploadResponse)
async def upload_call_simulation_audio_asset(
    asset_kind: str = Form(...),
    scenario_id: Optional[str] = Form(None),
    step_number: Optional[int] = Form(None),
    replace_audio_url: Optional[str] = Form(None),
    file: UploadFile = File(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    normalized_asset_kind = (asset_kind or "").strip().lower()
    allowed_asset_kinds = {"member-step", "ringer", "hold", "scenario-ringer", "scenario-hold"}
    if normalized_asset_kind not in allowed_asset_kinds:
        raise HTTPException(status_code=400, detail="Unsupported Call Simulation audio asset type")

    scenario_segment = "draft"
    if normalized_asset_kind in {"ringer", "hold"}:
        scenario_segment = "global"
    elif scenario_id:
        scenario = _get_owned_scenario_for_audio_management(db, current_user, scenario_id)
        scenario_segment = scenario.id

    file_bytes = await file.read()
    upload_meta = _prepare_call_simulation_audio_upload(
        file=file,
        file_bytes=file_bytes,
        fallback_stem="call-simulation-asset",
    )
    step_prefix = (
        f"step-{max(int(step_number or 0), 0):02d}_"
        if normalized_asset_kind == "member-step" and step_number
        else ""
    )
    storage_leaf = (
        f"{step_prefix}{datetime.utcnow().strftime('%Y%m%dT%H%M%S')}_{upload_meta['sanitized_stem']}{upload_meta['extension']}"
    )

    supabase = get_supabase_client()
    audio_url = supabase.upload_call_simulation_asset(
        file_data=file_bytes,
        trainer_id=current_user.id,
        scenario_id=scenario_segment,
        asset_kind=normalized_asset_kind,
        filename=storage_leaf,
        content_type=str(upload_meta["content_type"]),
    )
    if not audio_url:
        raise HTTPException(
            status_code=503,
            detail="Supabase storage could not save the call simulation audio asset.",
        )

    settings_payload: Optional[CallSimulationAudioSettingsResponse] = None
    audio_asset: Optional[CallSimulationAudioAsset] = None
    if normalized_asset_kind in {"ringer", "hold"}:
        if normalized_asset_kind == "ringer":
            settings_payload = _persist_trainer_call_audio_settings(
                db,
                current_user,
                ringer_audio_url=audio_url,
                ringer_audio_source="upload",
            )
        else:
            settings_payload = _persist_trainer_call_audio_settings(
                db,
                current_user,
                hold_audio_url=audio_url,
                hold_audio_source="upload",
            )
        audio_asset = _find_active_call_simulation_audio_asset(
            db,
            trainer_id=current_user.id,
            public_url=audio_url,
            asset_kinds=[normalized_asset_kind],
        )
        if audio_asset is None:
            audio_asset = _create_call_simulation_audio_asset_record(
                db,
                trainer_id=current_user.id,
                scenario_id=None,
                script_turn_id=None,
                step_number=None,
                asset_kind=normalized_asset_kind,
                source_type="upload",
                public_url=audio_url,
                file_name=storage_leaf,
                file_type=str(upload_meta["content_type"]),
                file_size=int(upload_meta["file_size"]),
                asset_metadata={
                    "uploaded_filename": file.filename or storage_leaf,
                    "scope": "shared",
                },
            )
    else:
        audio_asset = _create_call_simulation_audio_asset_record(
            db,
            trainer_id=current_user.id,
            scenario_id=scenario_id,
            script_turn_id=None,
            step_number=step_number,
            asset_kind=normalized_asset_kind,
            source_type="upload",
            public_url=audio_url,
            file_name=storage_leaf,
            file_type=str(upload_meta["content_type"]),
            file_size=int(upload_meta["file_size"]),
            asset_metadata={
                "uploaded_filename": file.filename or storage_leaf,
            },
        )
        db.commit()

    if replace_audio_url and replace_audio_url != audio_url:
        if normalized_asset_kind in {"ringer", "hold"}:
            stale_shared_assets = (
                db.query(CallSimulationAudioAsset)
                .filter(
                    CallSimulationAudioAsset.trainer_id == current_user.id,
                    CallSimulationAudioAsset.public_url == replace_audio_url,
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
                trainer_id=current_user.id,
                public_url=replace_audio_url,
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

    _log_call_simulation_audio_action(
        db,
        user=current_user,
        action_type="upload_audio" if not replace_audio_url else "replace_audio",
        scenario_id=None if scenario_segment in {"draft", "global"} else scenario_segment,
        step_number=step_number,
        file_name=storage_leaf,
        metadata={
            "asset_kind": normalized_asset_kind,
            "audio_url": audio_url,
            "bucket_name": getattr(audio_asset, "bucket_name", None),
            "storage_path": getattr(audio_asset, "storage_path", None),
            "file_size": int(upload_meta["file_size"]),
            "content_type": str(upload_meta["content_type"]),
        },
    )
    db.commit()

    return CallSimulationAudioAssetUploadResponse(
        audio_url=audio_url,
        asset_kind=normalized_asset_kind,
        filename=storage_leaf,
        scenario_id=None if scenario_segment in {"draft", "global"} else scenario_segment,
        settings=settings_payload,
        audio_asset=_serialize_call_simulation_audio_asset(audio_asset) if audio_asset else None,
    )


@router.delete("/audio-assets", response_model=SuccessResponse)
async def delete_call_simulation_audio_asset(
    payload: dict[str, Any] = Body(...),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
):
    current_user = await auth_utils.get_current_user(authorization, db)
    _require_trainer(current_user)

    normalized_asset_kind = str(payload.get("asset_kind") or "").strip().lower()
    allowed_asset_kinds = {"member-step", "ringer", "hold", "scenario-ringer", "scenario-hold"}
    if normalized_asset_kind not in allowed_asset_kinds:
        raise HTTPException(status_code=400, detail="Unsupported Call Simulation audio asset type")

    scenario_id = _normalize_uuid_candidate(payload.get("scenario_id"))
    if scenario_id and normalized_asset_kind not in {"ringer", "hold"}:
        _get_owned_scenario_for_audio_management(db, current_user, scenario_id)

    audio_url = _normalize_optional_url(payload.get("audio_url"))
    if not audio_url:
        raise HTTPException(status_code=400, detail="Audio URL is required to remove the asset.")

    step_number_value = payload.get("step_number")
    step_number = int(step_number_value) if isinstance(step_number_value, int) or str(step_number_value or "").isdigit() else None

    query = db.query(CallSimulationAudioAsset).filter(
        CallSimulationAudioAsset.trainer_id == current_user.id,
        CallSimulationAudioAsset.public_url == audio_url,
        CallSimulationAudioAsset.asset_kind == normalized_asset_kind,
        CallSimulationAudioAsset.is_active == True,
    )
    if scenario_id:
        query = query.filter(
            (CallSimulationAudioAsset.scenario_id == scenario_id)
            | (CallSimulationAudioAsset.scenario_id.is_(None))
        )
    if step_number is not None:
        query = query.filter(CallSimulationAudioAsset.step_number == step_number)

    matching_assets = query.all()
    if not matching_assets:
        get_supabase_client().delete_by_public_url(audio_url)
        return SuccessResponse(message="Audio asset removed.")

    matching_ids = {asset.id for asset in matching_assets}
    is_still_referenced = (
        db.query(CallSimulationAudioAsset)
        .filter(
            CallSimulationAudioAsset.trainer_id == current_user.id,
            CallSimulationAudioAsset.public_url == audio_url,
            CallSimulationAudioAsset.is_active == True,
            ~CallSimulationAudioAsset.id.in_(matching_ids),
        )
        .first()
        is not None
    )

    for asset in matching_assets:
        _deactivate_call_simulation_audio_asset_record(
            db,
            asset=asset,
            delete_storage=not is_still_referenced,
        )

    _log_call_simulation_audio_action(
        db,
        user=current_user,
        action_type="delete_audio",
        scenario_id=scenario_id,
        step_number=step_number,
        file_name=matching_assets[0].file_name if matching_assets else None,
        metadata={
            "asset_kind": normalized_asset_kind,
            "audio_url": audio_url,
            "deleted_storage": not is_still_referenced,
        },
    )
    db.commit()
    return SuccessResponse(message="Audio asset removed.")
