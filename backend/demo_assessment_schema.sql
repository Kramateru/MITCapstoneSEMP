-- Demo mode only: SQLite port of the Supabase assessment-module tables and the views the
-- backend reads (training_assessment_attempt_feed, training_assessment_question_report).
-- Ported from the live Supabase definitions. Column type names are chosen for database.py:
--   UUIDTEXT / JSONTEXT / TSTEXT have TEXT affinity, BOOLINT has INTEGER affinity,
--   and JSONTEXT / BOOLINT / TSTEXT get Python converters so rows look like psycopg rows.

CREATE TABLE IF NOT EXISTS training_assessment_categories (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    title TEXT NOT NULL,
    description TEXT,
    passing_score INTEGER NOT NULL DEFAULT 90,
    created_by TEXT NOT NULL,
    is_archived BOOLINT NOT NULL DEFAULT 0,
    created_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    updated_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    active_status BOOLINT NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS training_assessments (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    category_id UUIDTEXT NOT NULL,
    title TEXT NOT NULL,
    description TEXT,
    type TEXT NOT NULL DEFAULT 'multiple_choice',
    is_published BOOLINT NOT NULL DEFAULT 1,
    instant_feedback BOOLINT NOT NULL DEFAULT 1,
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    updated_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    is_primary BOOLINT NOT NULL DEFAULT 0,
    active_status BOOLINT NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS training_assessment_questions (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    assessment_id UUIDTEXT NOT NULL,
    question_text TEXT NOT NULL,
    question_type TEXT NOT NULL,
    options JSONTEXT NOT NULL DEFAULT '[]',
    correct_answer TEXT NOT NULL,
    explanation TEXT,
    order_index INTEGER NOT NULL DEFAULT 0,
    metadata JSONTEXT NOT NULL DEFAULT '{}',
    created_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    updated_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    category_id UUIDTEXT NOT NULL,
    question_number INTEGER NOT NULL,
    difficulty TEXT,
    active_status BOOLINT NOT NULL DEFAULT 1,
    created_by TEXT
);

CREATE TABLE IF NOT EXISTS training_assessment_assignments (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    category_id UUIDTEXT NOT NULL,
    assessment_id UUIDTEXT,
    batch_id TEXT,
    trainee_id TEXT,
    assigned_by TEXT NOT NULL,
    assigned_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    due_at TSTEXT,
    is_active BOOLINT NOT NULL DEFAULT 1,
    title TEXT,
    description TEXT,
    assignment_mode TEXT NOT NULL DEFAULT 'entire_category',
    question_count INTEGER,
    passing_score INTEGER NOT NULL DEFAULT 90,
    maximum_attempts INTEGER,
    time_limit_minutes INTEGER,
    shuffle_choices BOOLINT NOT NULL DEFAULT 1,
    shuffle_questions BOOLINT NOT NULL DEFAULT 0,
    updated_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    target_scope TEXT,
    wave_number INTEGER
);

CREATE TABLE IF NOT EXISTS training_assessment_assignment_questions (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    assignment_id UUIDTEXT NOT NULL,
    question_id UUIDTEXT NOT NULL,
    question_order INTEGER NOT NULL DEFAULT 0,
    created_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now'))
);

CREATE TABLE IF NOT EXISTS training_assessment_attempts (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    assignment_id UUIDTEXT,
    assessment_id UUIDTEXT NOT NULL,
    category_id UUIDTEXT NOT NULL,
    trainee_id TEXT NOT NULL,
    batch_id TEXT,
    attempt_no INTEGER NOT NULL,
    answers JSONTEXT NOT NULL DEFAULT '{}',
    question_results JSONTEXT NOT NULL DEFAULT '[]',
    total_questions INTEGER NOT NULL DEFAULT 0,
    correct_answers INTEGER NOT NULL DEFAULT 0,
    score REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    feedback TEXT,
    trainer_note TEXT,
    coached_by TEXT,
    coached_at TSTEXT,
    submitted_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    created_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    question_snapshot JSONTEXT NOT NULL DEFAULT '[]',
    choice_snapshot JSONTEXT NOT NULL DEFAULT '{}',
    analysis_summary JSONTEXT NOT NULL DEFAULT '{}',
    category_breakdown JSONTEXT NOT NULL DEFAULT '[]',
    time_spent_seconds INTEGER NOT NULL DEFAULT 0,
    incorrect_answers INTEGER NOT NULL DEFAULT 0,
    passing_score INTEGER,
    assignment_title TEXT,
    started_at TSTEXT,
    completed_at TSTEXT,
    certificate_status TEXT NOT NULL DEFAULT 'not_issued'
);

CREATE TABLE IF NOT EXISTS training_assessment_coaching_notes (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    attempt_id UUIDTEXT NOT NULL,
    trainer_id TEXT NOT NULL,
    trainee_id TEXT NOT NULL,
    note TEXT NOT NULL,
    action_items TEXT,
    visibility TEXT NOT NULL DEFAULT 'shared',
    created_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    updated_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now'))
);

CREATE TABLE IF NOT EXISTS training_assessment_certificates (
    id UUIDTEXT PRIMARY KEY NOT NULL DEFAULT (lower(hex(randomblob(4)) || '-' || hex(randomblob(2)) || '-4' || substr(hex(randomblob(2)), 2) || '-a' || substr(hex(randomblob(2)), 2) || '-' || hex(randomblob(6)))),
    trainee_id TEXT NOT NULL,
    category_id UUIDTEXT NOT NULL,
    assessment_id UUIDTEXT NOT NULL,
    attempt_id UUIDTEXT NOT NULL,
    certificate_code TEXT NOT NULL,
    earned_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    created_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now')),
    assignment_id UUIDTEXT,
    assignment_title TEXT,
    certificate_status TEXT NOT NULL DEFAULT 'issued',
    certificate_url TEXT,
    updated_at TSTEXT NOT NULL DEFAULT (strftime('%Y-%m-%d %H:%M:%f+00:00', 'now'))
);

CREATE VIEW IF NOT EXISTS training_assessment_attempt_feed AS
SELECT attempts.id,
    attempts.assignment_id,
    attempts.assessment_id,
    attempts.category_id,
    attempts.trainee_id,
    attempts.batch_id,
    attempts.attempt_no,
    attempts.score,
    attempts.status,
    attempts.feedback,
    attempts.trainer_note,
    attempts.submitted_at,
    attempts.started_at,
    attempts.completed_at,
    attempts.time_spent_seconds,
    attempts.total_questions,
    attempts.correct_answers,
    attempts.incorrect_answers,
    attempts.question_results,
    attempts.question_snapshot,
    attempts.choice_snapshot,
    attempts.analysis_summary,
    attempts.category_breakdown,
    attempts.assignment_title,
    categories.created_by AS trainer_id,
    categories.title AS category_title,
    COALESCE(attempts.passing_score, assignments.passing_score, categories.passing_score) AS passing_score,
    COALESCE(assignments.title, attempts.assignment_title, assessments.title, categories.title || ' Assessment') AS assessment_title,
    trainee.full_name AS trainee_name,
    trainee.email AS trainee_email,
    batch.name AS batch_name,
    batch.wave_number,
    cert.id AS certificate_id,
    cert.certificate_code,
    COALESCE(cert.certificate_status, attempts.certificate_status) AS certificate_status,
    cert.certificate_url
FROM training_assessment_attempts attempts
JOIN training_assessment_categories categories ON categories.id = attempts.category_id
JOIN training_assessments assessments ON assessments.id = attempts.assessment_id
JOIN "user" trainee ON trainee.id = attempts.trainee_id
LEFT JOIN training_assessment_assignments assignments ON assignments.id = attempts.assignment_id
LEFT JOIN batch ON batch.id = attempts.batch_id
LEFT JOIN training_assessment_certificates cert ON cert.attempt_id = attempts.id;

CREATE VIEW IF NOT EXISTS training_assessment_question_report AS
SELECT categories.created_by AS trainer_id,
    questions.id AS question_id,
    questions.category_id,
    categories.title AS category_title,
    questions.question_text,
    questions.question_number,
    questions.difficulty,
    count(*) AS answer_count,
    count(*) FILTER (WHERE (result.value ->> 'is_correct') IS TRUE) AS correct_count,
    count(*) FILTER (WHERE (result.value ->> 'is_correct') IS FALSE) AS incorrect_count,
    COALESCE(round(count(*) FILTER (WHERE (result.value ->> 'is_correct') IS FALSE) * 100.0 / NULLIF(count(*), 0), 2), 0) AS miss_rate
FROM training_assessment_attempts attempts
JOIN training_assessment_categories categories ON categories.id = attempts.category_id
JOIN json_each(attempts.question_results) AS result
JOIN training_assessment_questions questions ON questions.id = (result.value ->> 'question_id')
GROUP BY categories.created_by, questions.id, questions.category_id, categories.title, questions.question_text, questions.question_number, questions.difficulty;
