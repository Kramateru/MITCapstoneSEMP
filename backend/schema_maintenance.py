"""Database schema maintenance: backfills columns, views and publications on an existing database.

Moved out of main.py, where it had no caller (startup stays light so the server binds its port
quickly on remote Postgres). The app only uses `ensure_profiles_table_exists` at startup.
Run the rest by hand, for example after restoring into a new Supabase project:

    python -m backend.schema_maintenance
"""

import logging

from sqlalchemy import inspect, text
from sqlalchemy.exc import OperationalError

from backend.database import SessionLocal, engine
from backend.services.sample_data_cleanup import cleanup_legacy_sample_dataset

logger = logging.getLogger(__name__)


def initialize_database_metadata() -> None:
    """Avoid a blocking create_all during FastAPI startup.

    Full ORM metadata creation is slow and can stall startup on Supabase/Postgres
    deployments. This backend performs targeted schema compatibility checks on
    demand, so startup should continue without attempting a full database scan.
    """
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        logger.info(
            "Database connectivity verified; skipping full Base.metadata.create_all() during startup "
            "to avoid remote Postgres introspection hangs."
        )
    except OperationalError:
        logger.exception(
            "Unable to verify the database schema during startup. Continuing in degraded mode until the database becomes reachable."
        )
    except Exception:
        logger.exception(
            "Unexpected error while verifying the database schema during startup. Continuing in degraded mode."
        )


def run_startup_database_maintenance() -> None:
    """Run startup schema and bootstrap checks after the app is already serving."""
    logger.info("Running deferred startup database maintenance...")
    initialize_database_metadata()
    ensure_user_settings_columns()
    ensure_profiles_table_exists()
    ensure_supabase_realtime_publication()
    ensure_microlearning_assessment_schema()
    ensure_microlearning_assignment_schema()
    ensure_microlearning_topic_category_schema()
    ensure_user_dismissed_notifications_column()
    ensure_batch_schema()
    ensure_call_simulation_session_schema()
    ensure_call_simulation_assignment_schema()
    ensure_call_simulation_scenario_schema()
    ensure_call_simulation_reporting_views()
    ensure_certification_schema()
    ensure_mcq_assessment_schema()
    cleanup_legacy_seed_data()


def ensure_user_settings_columns() -> None:
    """Backfill settings columns for existing databases created before UI settings were added."""
    try:
        inspector = inspect(engine)
        existing_columns = {column["name"] for column in inspector.get_columns("user")}
    except Exception:
        logger.exception("Unable to inspect user table for settings migration")
        return

    if not existing_columns:
        return

    column_definitions = {
        "lob": "VARCHAR(100)",
        "sidebar_state": "VARCHAR(20) DEFAULT 'default'",
        "big_font_scale": "FLOAT DEFAULT 1.0",
        "daltonism_mode": "VARCHAR(20) DEFAULT 'none'",
        "profile_image_url": "VARCHAR(500)",
        "ui_preferences": "JSONB DEFAULT '{}'::jsonb"
        if engine.dialect.name == "postgresql"
        else "JSON DEFAULT '{}'",
    }

    statements = [
        text(f'ALTER TABLE "user" ADD COLUMN {name} {definition}')
        for name, definition in column_definitions.items()
        if name not in existing_columns
    ]

    if not statements:
        return

    empty_json_literal = (
        "'{}'::jsonb" if engine.dialect.name == "postgresql" else "'{}'"
    )

    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(statement)

            connection.execute(
                text(
                    'UPDATE "user" SET '
                    "sidebar_state = COALESCE(sidebar_state, 'default'), "
                    "big_font_scale = COALESCE(big_font_scale, 1.0), "
                    "daltonism_mode = COALESCE(daltonism_mode, 'none'), "
                    f"ui_preferences = COALESCE(ui_preferences, {empty_json_literal})"
                )
            )
        logger.info("Applied user settings schema backfill for existing databases")
    except Exception:
        logger.exception("Failed to backfill user settings columns")


def ensure_profiles_table_exists() -> None:
    """Create a minimal `public.profiles` table if it does not exist.

    Some deployments may not have the Supabase auth/profile schema. The
    startup sync attempts to insert into `public.profiles`; creating a
    minimal compatible table prevents startup failures while preserving
    Supabase-compatible columns.
    """
    if engine.dialect.name != "postgresql":
        return

    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    """
                    CREATE TABLE IF NOT EXISTS public.profiles (
                        id UUID PRIMARY KEY,
                        full_name TEXT,
                        avatar_url TEXT,
                        role TEXT,
                        created_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
                        updated_at TIMESTAMP WITH TIME ZONE DEFAULT now()
                    )
                    """
                )
            )
        logger.info("Ensured minimal public.profiles table exists")
    except Exception:
        logger.exception("Failed to ensure public.profiles table exists")


def ensure_supabase_realtime_publication() -> None:
    """Register realtime-dependent tables in the Supabase publication when available."""
    if engine.dialect.name != "postgresql":
        return

    desired_tables = {
        "sim_session",
        "certificate_record",
        "coaching_log",
        "call_simulation_assignment",
        "notification_event",
    }

    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
        publishable_tables = sorted(desired_tables.intersection(existing_tables))
        if not publishable_tables:
            return

        with engine.begin() as connection:
            publication_exists = connection.execute(
                text("select 1 from pg_publication where pubname = 'supabase_realtime'")
            ).first()
            if not publication_exists:
                logger.info("Supabase realtime publication not found; skipping publication sync")
                return

            existing_publication_tables = {
                row.tablename
                for row in connection.execute(
                    text(
                        "select tablename from pg_publication_tables "
                        "where pubname = 'supabase_realtime' and schemaname = 'public'"
                    )
                )
            }

            for table_name in publishable_tables:
                if table_name in existing_publication_tables:
                    continue
                connection.execute(
                    text(f"alter publication supabase_realtime add table public.{table_name}")
                )

        logger.info(
            "Ensured Supabase realtime publication includes: %s",
            ", ".join(publishable_tables),
        )
    except Exception:
        logger.exception("Unable to synchronize Supabase realtime publication")


def ensure_microlearning_assessment_schema() -> None:
    """Backfill microlearning module columns for existing databases."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect microlearning tables for schema backfill")
        return

    if "microlearning_module" not in existing_tables:
        return

    current_columns = {
        column["name"] for column in inspector.get_columns("microlearning_module")
    }
    json_definition = (
        "JSONB DEFAULT '{}'::jsonb"
        if engine.dialect.name == "postgresql"
        else "JSON DEFAULT '{}'"
    )
    empty_json_literal = (
        "'{}'::jsonb" if engine.dialect.name == "postgresql" else "'{}'"
    )

    statements = []
    if "type" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN type VARCHAR(50) DEFAULT 'video'"
            )
        )
    if "content_data" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                f"ADD COLUMN content_data {json_definition}"
            )
        )
    if "passing_score" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN passing_score INTEGER DEFAULT 75"
            )
        )
    if "audio_url" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN audio_url VARCHAR(500)"
            )
        )
    if "audio_transcript" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN audio_transcript TEXT"
            )
        )
    if "audio_tts_url" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN audio_tts_url VARCHAR(500)"
            )
        )
    if "audio_duration_seconds" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN audio_duration_seconds INTEGER"
            )
        )
    if "audio_language" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN audio_language VARCHAR(10) DEFAULT 'en-US'"
            )
        )
    if "assessment_method_id" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_module "
                "ADD COLUMN assessment_method_id VARCHAR(36)"
            )
        )

    if not statements:
        return

    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(statement)
            connection.execute(
                text(
                    "UPDATE microlearning_module SET "
                    "type = COALESCE(type, 'video'), "
                    f"content_data = COALESCE(content_data, {empty_json_literal}), "
                    "passing_score = COALESCE(passing_score, 75), "
                    "audio_language = COALESCE(audio_language, 'en-US')"
                )
            )
        logger.info("Applied microlearning module schema backfill")
    except Exception:
        logger.exception("Failed to backfill microlearning module schema")


def ensure_microlearning_assignment_schema() -> None:
    """Backfill lifecycle columns for microlearning assignments."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect microlearning tables for assignment schema backfill")
        return

    if "microlearning_assignment" not in existing_tables:
        return

    try:
        current_columns = {
            column["name"] for column in inspector.get_columns("microlearning_assignment")
        }
    except Exception:
        logger.exception("Unable to inspect microlearning_assignment columns for schema backfill")
        return

    statements = []
    if "certificate_id" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_assignment "
                "ADD COLUMN certificate_id VARCHAR(36)"
            )
        )
    if "started_at" not in current_columns:
        statements.append(
            text(
                "ALTER TABLE microlearning_assignment "
                "ADD COLUMN started_at TIMESTAMP"
            )
        )

    if not statements:
        return

    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(statement)
        logger.info("Applied microlearning assignment lifecycle schema backfill")
    except Exception:
        logger.exception("Failed to backfill microlearning assignment lifecycle columns")


def ensure_microlearning_topic_category_schema() -> None:
    """Backfill topic category linkage for microlearning modules."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect microlearning tables for topic category backfill")
        return

    if "microlearning_module" not in existing_tables:
        return

    try:
        current_columns = {
            column["name"] for column in inspector.get_columns("microlearning_module")
        }
    except Exception:
        logger.exception("Unable to inspect microlearning_module columns for topic category backfill")
        return

    if "topic_category_id" in current_columns:
        return

    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE microlearning_module "
                    "ADD COLUMN topic_category_id VARCHAR(36)"
                )
            )
        logger.info("Applied microlearning topic category schema backfill")
    except Exception:
        logger.exception("Failed to backfill microlearning topic category schema")


def ensure_user_dismissed_notifications_column() -> None:
    """Backfill dismissed_notifications column for existing databases."""
    try:
        inspector = inspect(engine)
        existing_columns = {column["name"] for column in inspector.get_columns("user")}
    except Exception:
        logger.exception(
            "Unable to inspect user table for dismissed_notifications migration"
        )
        return

    if "dismissed_notifications" in existing_columns:
        return

    json_definition = (
        "JSONB DEFAULT '[]'::jsonb"
        if engine.dialect.name == "postgresql"
        else "JSON DEFAULT '[]'"
    )

    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    f'ALTER TABLE "user" ADD COLUMN dismissed_notifications {json_definition}'
                )
            )
        logger.info("Applied user dismissed_notifications schema backfill")
    except Exception:
        logger.exception("Failed to backfill dismissed_notifications column")


def ensure_batch_schema() -> None:
    """Backfill batch columns used by trainer assignment workflows."""
    try:
        inspector = inspect(engine)
        existing_columns = {column["name"] for column in inspector.get_columns("batch")}
    except Exception:
        logger.exception("Unable to inspect batch table for schema backfill")
        return

    statements = []
    if "is_active" not in existing_columns:
        statements.append(
            text('ALTER TABLE "batch" ADD COLUMN is_active BOOLEAN DEFAULT TRUE')
        )
    if "start_date" not in existing_columns:
        statements.append(
            text('ALTER TABLE "batch" ADD COLUMN start_date DATE')
        )
    if "end_date" not in existing_columns:
        statements.append(
            text('ALTER TABLE "batch" ADD COLUMN end_date DATE')
        )

    if not statements:
        return

    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(statement)
            connection.execute(
                text('UPDATE "batch" SET is_active = COALESCE(is_active, TRUE)')
            )
        logger.info("Applied batch schema backfill")
    except Exception:
        logger.exception("Failed to backfill batch schema")


def ensure_call_simulation_session_schema() -> None:
    """Backfill Call Simulation session columns for existing databases."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect Call Simulation tables for schema backfill")
        return

    if "sim_session" not in existing_tables:
        return

    try:
        existing_columns = {
            column["name"] for column in inspector.get_columns("sim_session")
        }
    except Exception:
        logger.exception("Unable to inspect sim_session columns for schema backfill")
        return

    json_definition = (
        "JSONB DEFAULT '[]'::jsonb"
        if engine.dialect.name == "postgresql"
        else "JSON DEFAULT '[]'"
    )
    json_object_definition = (
        "JSONB DEFAULT '{}'::jsonb"
        if engine.dialect.name == "postgresql"
        else "JSON DEFAULT '{}'"
    )

    statements = []
    if "coaching_notes" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN coaching_notes TEXT")
        )
    if "transcript_log" not in existing_columns:
        statements.append(
            text(f"ALTER TABLE sim_session ADD COLUMN transcript_log {json_definition}")
        )
    if "turn_logs" not in existing_columns:
        statements.append(
            text(f"ALTER TABLE sim_session ADD COLUMN turn_logs {json_definition}")
        )
    if "trainer_verdict_status" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN trainer_verdict_status VARCHAR(30) DEFAULT 'pending'")
        )
    if "trainer_verdict_notes" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN trainer_verdict_notes TEXT")
        )
    if "trainer_evaluated_by" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN trainer_evaluated_by VARCHAR(36)")
        )
    if "trainer_evaluated_at" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN trainer_evaluated_at TIMESTAMP")
        )
    if "certificate_id" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN certificate_id VARCHAR(36)")
        )
    if "assignment_id" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN assignment_id VARCHAR(36)")
        )
    if "assigned_by_id" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN assigned_by_id VARCHAR(36)")
        )
    if "sentiment_score" not in existing_columns:
        statements.append(
            text("ALTER TABLE sim_session ADD COLUMN sentiment_score FLOAT")
        )
    if "keyword_compliance" not in existing_columns:
        statements.append(
            text(f"ALTER TABLE sim_session ADD COLUMN keyword_compliance {json_object_definition}")
        )

    if not statements:
        return

    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(statement)
        logger.info("Applied Call Simulation session schema backfill")
    except Exception:
        logger.exception("Failed to backfill Call Simulation session schema")


def ensure_call_simulation_assignment_schema() -> None:
    """Backfill Call Simulation assignment columns for existing databases."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect Call Simulation assignment tables for schema backfill")
        return

    if "call_simulation_assignment" not in existing_tables:
        return

    try:
        existing_columns = {
            column["name"] for column in inspector.get_columns("call_simulation_assignment")
        }
    except Exception:
        logger.exception("Unable to inspect call_simulation_assignment columns for schema backfill")
        return

    statements = []
    if "max_attempts" not in existing_columns:
        statements.append(
            text("ALTER TABLE call_simulation_assignment ADD COLUMN max_attempts INTEGER DEFAULT 3")
        )

    if not statements:
        return

    try:
        with engine.begin() as connection:
            for statement in statements:
                connection.execute(statement)
        logger.info("Applied Call Simulation assignment schema backfill")
    except Exception:
        logger.exception("Failed to backfill Call Simulation assignment schema")


def ensure_call_simulation_scenario_schema() -> None:
    """Backfill Scenario and ScenarioFlow fields for multi-turn Call Simulation sessions."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect Call Simulation scenario tables for schema backfill")
        return

    json_object_definition = (
        "JSONB DEFAULT '{}'::jsonb"
        if engine.dialect.name == "postgresql"
        else "JSON DEFAULT '{}'"
    )

    try:
        with engine.begin() as connection:
            if "scenario" in existing_tables:
                scenario_columns = {
                    column["name"] for column in inspector.get_columns("scenario")
                }
                scenario_statements = []
                if "concept" not in scenario_columns:
                    scenario_statements.append(
                        text("ALTER TABLE scenario ADD COLUMN concept TEXT")
                    )
                if "member_profile" not in scenario_columns:
                    scenario_statements.append(
                        text(f"ALTER TABLE scenario ADD COLUMN member_profile {json_object_definition}")
                    )
                if "cxone_metadata" not in scenario_columns:
                    scenario_statements.append(
                        text(f"ALTER TABLE scenario ADD COLUMN cxone_metadata {json_object_definition}")
                    )
                if "call_simulation_config" not in scenario_columns:
                    scenario_statements.append(
                        text(f"ALTER TABLE scenario ADD COLUMN call_simulation_config {json_object_definition}")
                    )
                if "ringer_audio_url" not in scenario_columns:
                    scenario_statements.append(
                        text("ALTER TABLE scenario ADD COLUMN ringer_audio_url VARCHAR(500)")
                    )
                if "hold_audio_url" not in scenario_columns:
                    scenario_statements.append(
                        text("ALTER TABLE scenario ADD COLUMN hold_audio_url VARCHAR(500)")
                    )
                for statement in scenario_statements:
                    connection.execute(statement)

            if "scenario_flow" in existing_tables:
                flow_columns = {
                    column["name"] for column in inspector.get_columns("scenario_flow")
                }
                flow_statements = []
                if "speaker_role" not in flow_columns:
                    flow_statements.append(
                        text("ALTER TABLE scenario_flow ADD COLUMN speaker_role VARCHAR(20) DEFAULT 'member'")
                    )
                if "speaker_label" not in flow_columns:
                    flow_statements.append(
                        text("ALTER TABLE scenario_flow ADD COLUMN speaker_label VARCHAR(100)")
                    )
                if "step_metadata" not in flow_columns:
                    flow_statements.append(
                        text(f"ALTER TABLE scenario_flow ADD COLUMN step_metadata {json_object_definition}")
                    )
                for statement in flow_statements:
                    connection.execute(statement)
        logger.info("Applied Call Simulation scenario schema backfill")
    except Exception:
        logger.exception("Failed to backfill Call Simulation scenario schema")


def ensure_call_simulation_reporting_views() -> None:
    """Expose stable Supabase-facing reporting views for the Call Simulation module."""
    if engine.dialect.name != "postgresql":
        return

    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect Call Simulation tables for reporting views")
        return

    view_statements: list[str] = []

    if "scenario" in existing_tables:
        view_statements.append(
            """
            CREATE OR REPLACE VIEW public.call_simulation_scenarios AS
            SELECT
              id,
              title,
              description,
              COALESCE(NULLIF(call_simulation_config ->> 'topic', ''), title) AS topic,
              opening_prompt,
              expected_keywords,
              estimated_duration,
              difficulty,
              purpose,
              member_profile,
              cxone_metadata,
              call_simulation_config,
              call_simulation_config -> 'script_flow' AS script_flow,
              call_simulation_config -> 'target_kpis' AS target_kpis,
              ringer_audio_url,
              hold_audio_url,
              created_by AS trainer_id,
              is_published,
              is_draft,
              created_at,
              updated_at
            FROM public.scenario
            """
        )

    if "scenario_flow" in existing_tables:
        view_statements.append(
            """
            CREATE OR REPLACE VIEW public.call_simulation_script_turns AS
            SELECT
              id,
              scenario_id,
              step_number,
              COALESCE(NULLIF(speaker_role, ''), 'member') AS actor,
              speaker_label,
              COALESCE(NULLIF(prompt_text, ''), NULLIF(expected_response, ''), '') AS script,
              expected_keywords_for_step AS expected_keywords,
              prompt_audio AS audio_url,
              step_metadata,
              COALESCE(
                NULLIF(step_metadata ->> 'member_audio_url', ''),
                NULLIF(step_metadata ->> 'audio_url', ''),
                prompt_audio
              ) AS member_audio_url,
              created_at,
              updated_at
            FROM public.scenario_flow
            """
        )

    if "batch_kpi_config" in existing_tables:
        view_statements.append(
            """
            CREATE OR REPLACE VIEW public.call_simulation_kpis AS
            SELECT
              id,
              batch_id,
              speech_to_text_weight,
              aht_weight,
              rate_of_speech_weight,
              dead_air_weight,
              empathy_statements_weight,
              probing_questions_weight,
              grammar_weight,
              pronunciation_weight,
              pacing_weight,
              forbidden_words_penalty,
              passing_score,
              forbidden_words,
              empathy_keywords,
              probing_keywords,
              target_aht_seconds,
              target_ros_words_per_min,
              target_dead_air_seconds,
              jsonb_build_object(
                'speech_to_text_weight', speech_to_text_weight,
                'aht_weight', aht_weight,
                'rate_of_speech_weight', rate_of_speech_weight,
                'dead_air_weight', dead_air_weight,
                'empathy_statements_weight', empathy_statements_weight,
                'probing_questions_weight', probing_questions_weight,
                'grammar_weight', grammar_weight,
                'pronunciation_weight', pronunciation_weight,
                'pacing_weight', pacing_weight,
                'forbidden_words_penalty', forbidden_words_penalty,
                'passing_score', passing_score,
                'forbidden_words', forbidden_words,
                'empathy_keywords', empathy_keywords,
                'probing_keywords', probing_keywords,
                'target_aht_seconds', target_aht_seconds,
                'target_ros_words_per_min', target_ros_words_per_min,
                'target_dead_air_seconds', target_dead_air_seconds
              ) AS criteria_payload,
              created_at,
              updated_at
            FROM public.batch_kpi_config
            """
        )

    if "call_simulation_assignment" in existing_tables:
        if "sim_session" in existing_tables:
            view_statements.append(
                """
                CREATE OR REPLACE VIEW public.call_simulation_assignments AS
                SELECT
                  assignment.id,
                  assignment.scenario_id,
                  assignment.trainee_id,
                  assignment.assigned_by AS trainer_id,
                  assignment.batch_id,
                  assignment.max_attempts,
                  assignment.trainer_notes,
                  assignment.is_active,
                  assignment.assigned_at,
                  assignment.updated_at,
                  COALESCE(session_stats.latest_attempt_number, 0) AS latest_attempt_number,
                  GREATEST(COALESCE(session_stats.latest_attempt_number, 0) - 1, 0) AS retake_count,
                  latest_session.id AS latest_session_id,
                  latest_session.status AS latest_session_status,
                  latest_session.pass_fail AS latest_pass_fail,
                  latest_session.weighted_score AS latest_score,
                  latest_session.completed_at AS latest_completed_at,
                  latest_session.audio_url AS latest_recording_url
                FROM public.call_simulation_assignment AS assignment
                LEFT JOIN LATERAL (
                  SELECT
                    session.id,
                    session.status,
                    session.pass_fail,
                    session.weighted_score,
                    session.completed_at,
                    session.audio_url
                  FROM public.sim_session AS session
                  WHERE CAST(session.assignment_id AS text) = CAST(assignment.id AS text)
                  ORDER BY COALESCE(session.completed_at, session.created_at) DESC, session.attempt_number DESC
                  LIMIT 1
                ) AS latest_session ON TRUE
                LEFT JOIN LATERAL (
                  SELECT COALESCE(MAX(session.attempt_number), 0) AS latest_attempt_number
                  FROM public.sim_session AS session
                  WHERE CAST(session.assignment_id AS text) = CAST(assignment.id AS text)
                ) AS session_stats ON TRUE
                """
            )
        else:
            view_statements.append(
                """
                CREATE OR REPLACE VIEW public.call_simulation_assignments AS
                SELECT
                  id,
                  scenario_id,
                  trainee_id,
                  assigned_by AS trainer_id,
                  batch_id,
                  max_attempts,
                  trainer_notes,
                  is_active,
                  assigned_at,
                  updated_at,
                  CAST(0 AS integer) AS latest_attempt_number,
                  CAST(0 AS integer) AS retake_count,
                  CAST(NULL AS text) AS latest_session_id,
                  CAST(NULL AS text) AS latest_session_status,
                  CAST(NULL AS boolean) AS latest_pass_fail,
                  CAST(NULL AS numeric) AS latest_score,
                  CAST(NULL AS timestamp) AS latest_completed_at,
                  CAST(NULL AS text) AS latest_recording_url
                FROM public.call_simulation_assignment
                """
            )

    if "sim_session" in existing_tables:
        if "call_simulation_scores" in existing_tables:
            view_statements.append(
                """
                CREATE OR REPLACE VIEW public.call_simulation_attempts AS
                SELECT
                  session.id,
                  session.trainee_id,
                  session.scenario_id,
                  session.assignment_id,
                  session.assigned_by_id AS trainer_id,
                  session.batch_id,
                  session.status,
                  session.attempt_number,
                  GREATEST(COALESCE(session.attempt_number, 1) - 1, 0) AS retake_count,
                  session.max_attempts,
                  session.transcript,
                  session.transcript_log,
                  session.turn_logs,
                  session.audio_url,
                  session.audio_url AS recording_url,
                  session.audio_duration_seconds AS call_duration_seconds,
                  session.speech_to_text_accuracy,
                  session.grammar_score,
                  session.pronunciation_score,
                  session.pacing_score,
                  session.rate_of_speech,
                  session.dead_air_seconds,
                  session.sentiment_score,
                  session.keyword_compliance,
                  session.weighted_score AS final_score,
                  session.pass_fail,
                  session.ai_feedback,
                  score.id AS supabase_score_record_id,
                  score.passing_score,
                  COALESCE(score.full_transcript, session.transcript) AS full_transcript,
                  score.feedback_report AS evaluation_payload,
                  session.coaching_notes,
                  session.trainer_verdict_status,
                  session.trainer_verdict_notes,
                  session.trainer_evaluated_by,
                  session.trainer_evaluated_at,
                  session.certificate_id,
                  session.started_at,
                  session.completed_at,
                  session.created_at,
                  session.updated_at
                FROM public.sim_session AS session
                LEFT JOIN public.call_simulation_scores AS score
                  ON CAST(score.session_id AS text) = CAST(session.id AS text)
                """
            )
        else:
            view_statements.append(
                """
                CREATE OR REPLACE VIEW public.call_simulation_attempts AS
                SELECT
                  session.id,
                  session.trainee_id,
                  session.scenario_id,
                  session.assignment_id,
                  session.assigned_by_id AS trainer_id,
                  session.batch_id,
                  session.status,
                  session.attempt_number,
                  GREATEST(COALESCE(session.attempt_number, 1) - 1, 0) AS retake_count,
                  session.max_attempts,
                  session.transcript,
                  session.transcript_log,
                  session.turn_logs,
                  session.audio_url,
                  session.audio_url AS recording_url,
                  session.audio_duration_seconds AS call_duration_seconds,
                  session.speech_to_text_accuracy,
                  session.grammar_score,
                  session.pronunciation_score,
                  session.pacing_score,
                  session.rate_of_speech,
                  session.dead_air_seconds,
                  session.sentiment_score,
                  session.keyword_compliance,
                  session.weighted_score AS final_score,
                  session.pass_fail,
                  session.ai_feedback,
                  CAST(NULL AS text) AS supabase_score_record_id,
                  CAST(NULL AS numeric) AS passing_score,
                  session.transcript AS full_transcript,
                  CAST(NULL AS jsonb) AS evaluation_payload,
                  session.coaching_notes,
                  session.trainer_verdict_status,
                  session.trainer_verdict_notes,
                  session.trainer_evaluated_by,
                  session.trainer_evaluated_at,
                  session.certificate_id,
                  session.started_at,
                  session.completed_at,
                  session.created_at,
                  session.updated_at
                FROM public.sim_session AS session
                """
            )

        view_statements.append(
            """
            CREATE OR REPLACE VIEW public.call_simulation_recordings AS
            SELECT
              session.id,
              session.trainee_id,
              session.scenario_id,
              session.assignment_id,
              session.batch_id,
              session.audio_url AS recording_url,
              session.audio_url AS recording_path,
              session.audio_duration_seconds AS call_duration_seconds,
              session.transcript,
              session.transcript_log,
              session.turn_logs,
              session.weighted_score AS final_score,
              session.pass_fail,
              session.attempt_number,
              GREATEST(COALESCE(session.attempt_number, 1) - 1, 0) AS retake_count,
              session.started_at,
              session.completed_at,
              session.created_at,
              session.updated_at
            FROM public.sim_session AS session
            WHERE session.audio_url IS NOT NULL
            """
        )

    if "call_simulation_scores" in existing_tables:
        if "sim_session" in existing_tables:
            view_statements.append(
                """
                CREATE OR REPLACE VIEW public.call_simulation_ai_evaluations AS
                SELECT
                  score.id,
                  score.session_id,
                  score.scenario_id,
                  score.call_scenario_id,
                  score.trainee_id,
                  score.trainee_name,
                  score.scenario_topic,
                  score.total_score,
                  score.passing_score,
                  score.is_passed,
                  COALESCE(score.full_transcript, session.transcript) AS full_transcript,
                  session.transcript_log,
                  session.turn_logs,
                  session.audio_url AS recording_url,
                  session.audio_duration_seconds AS call_duration_seconds,
                  session.attempt_number,
                  GREATEST(COALESCE(session.attempt_number, 1) - 1, 0) AS retake_count,
                  session.max_attempts,
                  session.batch_id,
                  session.assignment_id,
                  session.coaching_notes,
                  session.trainer_verdict_status,
                  session.trainer_verdict_notes,
                  session.completed_at,
                  score.feedback_report AS evaluation_payload,
                  score.certificate_id,
                  score.supabase_certificate_id,
                  score.created_at,
                  score.updated_at
                FROM public.call_simulation_scores AS score
                LEFT JOIN public.sim_session AS session
                  ON CAST(session.id AS text) = CAST(score.session_id AS text)
                """
            )
        else:
            view_statements.append(
                """
                CREATE OR REPLACE VIEW public.call_simulation_ai_evaluations AS
                SELECT
                  id,
                  session_id,
                  scenario_id,
                  call_scenario_id,
                  trainee_id,
                  trainee_name,
                  scenario_topic,
                  total_score,
                  passing_score,
                  is_passed,
                  full_transcript,
                  CAST(NULL AS jsonb) AS transcript_log,
                  CAST(NULL AS jsonb) AS turn_logs,
                  CAST(NULL AS text) AS recording_url,
                  CAST(NULL AS integer) AS call_duration_seconds,
                  CAST(NULL AS integer) AS attempt_number,
                  CAST(0 AS integer) AS retake_count,
                  CAST(NULL AS integer) AS max_attempts,
                  CAST(NULL AS text) AS batch_id,
                  CAST(NULL AS text) AS assignment_id,
                  CAST(NULL AS text) AS coaching_notes,
                  CAST(NULL AS text) AS trainer_verdict_status,
                  CAST(NULL AS text) AS trainer_verdict_notes,
                  CAST(NULL AS timestamp) AS completed_at,
                  feedback_report AS evaluation_payload,
                  certificate_id,
                  supabase_certificate_id,
                  created_at,
                  updated_at
                FROM public.call_simulation_scores
                """
            )

    if "coaching_log" in existing_tables:
        view_statements.append(
            """
            CREATE OR REPLACE VIEW public.call_simulation_coaching_notes AS
            SELECT
              coaching.id,
              coaching.coaching_id,
              coaching.sim_session_id AS session_id,
              coaching.trainer_id,
              coaching.trainee_id,
              coaching.batch_name,
              coaching.lob,
              coaching.coaching_minutes,
              coaching.strengths,
              coaching.opportunities,
              coaching.action_plan,
              coaching.target_date,
              coaching.status,
              coaching.competency_status,
              coaching.trainer_remarks,
              coaching.acknowledged_at,
              session.scenario_id,
              session.batch_id,
              session.audio_url AS recording_url,
              session.transcript,
              session.attempt_number,
              session.pass_fail,
              session.trainer_verdict_status,
              session.completed_at,
              coaching.created_at,
              coaching.updated_at
            FROM public.coaching_log AS coaching
            LEFT JOIN public.sim_session AS session
              ON CAST(session.id AS text) = CAST(coaching.sim_session_id AS text)
            """
        )
    elif "coaching_logs" in existing_tables:
        view_statements.append(
            """
            CREATE OR REPLACE VIEW public.call_simulation_coaching_notes AS
            SELECT
              coaching.id,
              coaching.coaching_id,
              coaching.session_id,
              coaching.trainer_id,
              coaching.trainee_id,
              CAST(NULL AS text) AS batch_name,
              CAST(NULL AS text) AS lob,
              CAST(NULL AS integer) AS coaching_minutes,
              coaching.strengths,
              coaching.opportunities,
              coaching.action_plan,
              CAST(coaching.target_date AS timestamp) AS target_date,
              coaching.status,
              CAST(NULL AS text) AS competency_status,
              CAST(NULL AS text) AS trainer_remarks,
              coaching.acknowledged_at,
              session.scenario_id,
              session.batch_id,
              session.audio_url AS recording_url,
              session.transcript,
              session.attempt_number,
              session.pass_fail,
              session.trainer_verdict_status,
              session.completed_at,
              coaching.created_at,
              coaching.updated_at
            FROM public.coaching_logs AS coaching
            LEFT JOIN public.sim_session AS session
              ON CAST(session.id AS text) = CAST(coaching.session_id AS text)
            """
        )

    if not view_statements:
        return

    reporting_view_names = (
        "public.call_simulation_assignments",
        "public.call_simulation_attempts",
        "public.call_simulation_recordings",
        "public.call_simulation_ai_evaluations",
        "public.call_simulation_coaching_notes",
        "public.call_simulation_kpis",
    )

    try:
        with engine.begin() as connection:
            for statement in view_statements:
                view_name = next(
                    (candidate for candidate in reporting_view_names if candidate in statement),
                    None,
                )
                # Postgres rejects CREATE OR REPLACE VIEW when column names or order
                # change. These reporting views are derived, so rebuild them cleanly.
                if engine.dialect.name == "postgresql" and view_name and "CREATE OR REPLACE VIEW" in statement:
                    try:
                        connection.execute(text(f"DROP VIEW IF EXISTS {view_name} CASCADE"))
                    except Exception:
                        logger.debug("Drop of %s view failed or unnecessary", view_name)
                    create_stmt = statement.replace("CREATE OR REPLACE VIEW", "CREATE VIEW")
                    connection.execute(text(create_stmt))
                else:
                    connection.execute(text(statement))
        logger.info("Ensured Call Simulation reporting views are available in Supabase Postgres")
    except Exception:
        logger.exception("Failed to create Call Simulation reporting views")


def ensure_certification_schema() -> None:
    """Backfill certificate settings and certificate record columns for older databases."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect certification tables for schema backfill")
        return

    json_definition = (
        "JSONB DEFAULT '{}'::jsonb"
        if engine.dialect.name == "postgresql"
        else "JSON DEFAULT '{}'"
    )
    empty_json_literal = (
        "'{}'::jsonb" if engine.dialect.name == "postgresql" else "'{}'"
    )

    certification_columns = {
        "logo_url": "TEXT",
        "manager_signature_url": "TEXT",
        "dry_seal_url": "TEXT",
        "signatory_title": "VARCHAR(255) DEFAULT 'Authorized Signatory'",
        "certificate_prefix": "VARCHAR(50) DEFAULT 'SPV'",
        "certificate_title": "VARCHAR(255) DEFAULT 'Certificate of Completion'",
        "certificate_subtitle": "VARCHAR(255) DEFAULT 'Issued for completed trainee tasks and assessments'",
        "certificate_intro": "TEXT DEFAULT 'This certificate is proudly presented to'",
        "certificate_outro": (
            "TEXT DEFAULT 'for successfully completing the training requirement shown below "
            "through St. Peter Velle Technical Training Center, Inc.'"
        ),
        "certificate_footer": (
            "TEXT DEFAULT 'This certificate is stored in the platform database and may be "
            "verified through the official certificate record.'"
        ),
    }

    certificate_record_columns = {
        "source_type": "VARCHAR(50) DEFAULT 'competency_verdict'",
        "source_id": "VARCHAR(36)",
        "achievement_type": "VARCHAR(50) DEFAULT 'completion'",
        "template_snapshot": json_definition,
    }
    coaching_log_columns = {
        "source_type": "VARCHAR(30) DEFAULT 'practice_session'",
        "sim_session_id": "VARCHAR(36)",
        "competency_status": "VARCHAR(20) DEFAULT 'pending'",
    }

    try:
        with engine.begin() as connection:
            if "certification_settings" in existing_tables:
                current_columns = {
                    column["name"]
                    for column in inspector.get_columns("certification_settings")
                }
                for name, definition in certification_columns.items():
                    if name not in current_columns:
                        connection.execute(
                            text(
                                f"ALTER TABLE certification_settings ADD COLUMN {name} {definition}"
                            )
                        )
                    elif (
                        engine.dialect.name == "postgresql"
                        and name in {"logo_url", "manager_signature_url", "dry_seal_url"}
                    ):
                        column_info = next(
                            column
                            for column in inspector.get_columns("certification_settings")
                            if column["name"] == name
                        )
                        if "VARCHAR" in str(column_info["type"]).upper():
                            connection.execute(
                                text(
                                    f"ALTER TABLE certification_settings ALTER COLUMN {name} TYPE TEXT"
                                )
                            )

                connection.execute(
                    text(
                        "UPDATE certification_settings SET "
                        "signatory_title = COALESCE(signatory_title, 'Authorized Signatory'), "
                        "certificate_prefix = COALESCE(certificate_prefix, 'SPV'), "
                        "certificate_title = COALESCE(certificate_title, 'Certificate of Completion'), "
                        "certificate_subtitle = COALESCE(certificate_subtitle, 'Issued for completed trainee tasks and assessments'), "
                        "certificate_intro = COALESCE(certificate_intro, 'This certificate is proudly presented to'), "
                        "certificate_outro = COALESCE(certificate_outro, 'for successfully completing the training requirement shown below through St. Peter Velle Technical Training Center, Inc.'), "
                        "certificate_footer = COALESCE(certificate_footer, 'This certificate is stored in the platform database and may be verified through the official certificate record.')"
                    )
                )

            if "certificate_record" in existing_tables:
                current_columns = {
                    column["name"]
                    for column in inspector.get_columns("certificate_record")
                }
                for name, definition in certificate_record_columns.items():
                    if name not in current_columns:
                        connection.execute(
                            text(
                                f"ALTER TABLE certificate_record ADD COLUMN {name} {definition}"
                            )
                        )

                connection.execute(
                    text(
                        "UPDATE certificate_record SET "
                        "source_type = COALESCE(source_type, 'competency_verdict'), "
                        "source_id = COALESCE(source_id, verdict_id), "
                        "achievement_type = COALESCE(achievement_type, 'competency'), "
                        f"template_snapshot = COALESCE(template_snapshot, {empty_json_literal})"
                    )
                )

            if "coaching_log" in existing_tables:
                current_columns = {
                    column["name"] for column in inspector.get_columns("coaching_log")
                }
                for name, definition in coaching_log_columns.items():
                    if name not in current_columns:
                        connection.execute(
                            text(
                                f"ALTER TABLE coaching_log ADD COLUMN {name} {definition}"
                            )
                        )

                connection.execute(
                    text(
                        "UPDATE coaching_log SET "
                        "source_type = COALESCE(source_type, CASE WHEN sim_session_id IS NOT NULL THEN 'sim_floor_session' ELSE 'practice_session' END), "
                        "competency_status = COALESCE(competency_status, 'pending')"
                    )
                )
        logger.info("Applied certification schema backfill for existing databases")
    except Exception:
        logger.exception("Failed to backfill certification schema")


def ensure_mcq_assessment_schema() -> None:
    """Backfill MCQ navigation columns for persisted assessment data."""
    try:
        inspector = inspect(engine)
        existing_tables = set(inspector.get_table_names())
    except Exception:
        logger.exception("Unable to inspect MCQ assessment schema")
        return

    if not {"mcq_category", "mcq_assessment", "mcq_submission"}.intersection(existing_tables):
        return

    try:
        empty_array_literal = "'[]'::jsonb" if engine.dialect.name == "postgresql" else "'[]'"
        with engine.begin() as connection:
            if "certification_settings" in existing_tables:
                settings_columns = {
                    column["name"] for column in inspector.get_columns("certification_settings")
                }
                if "mcq_passing_threshold" in settings_columns:
                    connection.execute(
                        text(
                            "UPDATE certification_settings SET "
                            "mcq_passing_threshold = CASE "
                            "WHEN mcq_passing_threshold IS NULL OR mcq_passing_threshold < 90 THEN 90 "
                            "ELSE mcq_passing_threshold "
                            "END"
                        )
                    )

            if "mcq_category" in existing_tables:
                category_columns = {
                    column["name"] for column in inspector.get_columns("mcq_category")
                }
                if "selected_question_ids" not in category_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE mcq_category "
                            "ADD COLUMN selected_question_ids JSONB DEFAULT '[]'::jsonb"
                            if engine.dialect.name == "postgresql"
                            else "ALTER TABLE mcq_category "
                            "ADD COLUMN selected_question_ids JSON DEFAULT '[]'"
                        )
                    )
                connection.execute(
                    text(
                        "UPDATE mcq_category SET "
                        f"selected_question_ids = COALESCE(selected_question_ids, {empty_array_literal}), "
                        "passing_threshold = CASE "
                        "WHEN passing_threshold IS NULL OR passing_threshold < 90 THEN 90 "
                        "ELSE passing_threshold "
                        "END"
                    )
                )

            if "mcq_assessment" in existing_tables:
                assessment_columns = {
                    column["name"] for column in inspector.get_columns("mcq_assessment")
                }
                if "time_limit_minutes" not in assessment_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE mcq_assessment "
                            "ADD COLUMN time_limit_minutes INTEGER DEFAULT 30"
                        )
                    )
                if "question_snapshot" not in assessment_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE mcq_assessment "
                            "ADD COLUMN question_snapshot JSONB DEFAULT '[]'::jsonb"
                            if engine.dialect.name == "postgresql"
                            else "ALTER TABLE mcq_assessment "
                            "ADD COLUMN question_snapshot JSON DEFAULT '[]'"
                        )
                    )
                connection.execute(
                    text(
                        "UPDATE mcq_assessment SET "
                        "time_limit_minutes = COALESCE(time_limit_minutes, 30), "
                        f"question_snapshot = COALESCE(question_snapshot, {empty_array_literal})"
                    )
                )

            if "mcq_submission" in existing_tables:
                submission_columns = {
                    column["name"] for column in inspector.get_columns("mcq_submission")
                }
                if "review" not in submission_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE mcq_submission "
                            "ADD COLUMN review JSONB DEFAULT '[]'::jsonb"
                            if engine.dialect.name == "postgresql"
                            else "ALTER TABLE mcq_submission "
                            "ADD COLUMN review JSON DEFAULT '[]'"
                        )
                    )
                if "attempt_count" not in submission_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE mcq_submission "
                            "ADD COLUMN attempt_count INTEGER DEFAULT 1"
                        )
                    )
                connection.execute(
                    text(
                        "UPDATE mcq_submission SET "
                        f"review = COALESCE(review, {empty_array_literal}), "
                        "attempt_count = CASE "
                        "WHEN attempt_count IS NULL OR attempt_count < 1 THEN 1 "
                        "ELSE attempt_count "
                        "END"
                    )
                )
            if {"mcq_submission", "mcq_assessment", "mcq_category"}.issubset(existing_tables):
                connection.execute(
                    text(
                        "UPDATE mcq_submission SET "
                        "is_passed = CASE "
                        "WHEN COALESCE(score_percentage, 0) >= COALESCE(("
                        "  SELECT CASE "
                        "    WHEN c.passing_threshold IS NULL OR c.passing_threshold < 90 THEN 90 "
                        "    ELSE c.passing_threshold "
                        "  END "
                        "  FROM mcq_assessment AS a "
                        "  JOIN mcq_category AS c ON c.id = a.category_id "
                        "  WHERE a.id = mcq_submission.assessment_id"
                        "), 90) "
                        "THEN TRUE ELSE FALSE END"
                    )
                )
        logger.info("Applied MCQ assessment navigation schema backfill")
    except Exception:
        logger.exception("Failed to backfill MCQ assessment navigation schema")


def cleanup_legacy_seed_data() -> None:
    """Keep retired sample/demo content out of the live product views."""
    db = SessionLocal()
    try:
        cleanup_summary = cleanup_legacy_sample_dataset(db)
        db.commit()
        if cleanup_summary.get("changed"):
            logger.info("Legacy sample cleanup applied: %s", cleanup_summary)
    except Exception:
        db.rollback()
        logger.exception("Failed to clean up legacy sample data")
    finally:
        db.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_startup_database_maintenance()
