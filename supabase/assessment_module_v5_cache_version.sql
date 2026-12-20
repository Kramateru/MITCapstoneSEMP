-- Assessment workspace version counter for conditional (ETag / 304) responses.
--
-- The trainer bootstrap and trainee dashboard polls send If-None-Match; the backend answers
-- 304 when this version has not moved, skipping the full set of workspace queries.
-- A trigger bumps the version on every write to a table those responses read, whether the
-- write comes from the FastAPI backend, the Next.js routes or the Supabase dashboard.
--
-- Safe to run more than once. Without this file the backend simply always sends full responses.

create table if not exists public.cache_versions (
    scope text primary key,
    version bigint not null default 0,
    updated_at timestamptz not null default now()
);

insert into public.cache_versions (scope)
values ('assessment_workspace')
on conflict (scope) do nothing;

-- No policies: browsers never read or write this table. The backend uses the database owner
-- connection, and the trigger function below runs as its owner.
alter table public.cache_versions enable row level security;

-- security definer: writes made under a user's JWT (RLS) must still bump the version,
-- or a poll would keep answering 304 with stale data.
create or replace function public.bump_assessment_workspace_version()
returns trigger
language plpgsql
security definer
set search_path = public
as $$
begin
    update public.cache_versions
    set version = version + 1,
        updated_at = now()
    where scope = 'assessment_workspace';
    return null;
end;
$$;

revoke all on function public.bump_assessment_workspace_version() from public, anon, authenticated;

-- Every table read by get_trainer_workspace_bootstrap / get_trainee_workspace_dashboard,
-- including the base tables of training_assessment_attempt_feed and _question_report.
do $$
declare
    table_name text;
begin
    foreach table_name in array array[
        'training_assessment_categories',
        'training_assessments',
        'training_assessment_questions',
        'training_assessment_assignments',
        'training_assessment_assignment_questions',
        'training_assessment_attempts',
        'training_assessment_certificates',
        'batch',
        'batch_user',
        'user'
    ]
    loop
        execute format('drop trigger if exists bump_assessment_workspace_version on public.%I', table_name);
        execute format(
            'create trigger bump_assessment_workspace_version '
            'after insert or update or delete or truncate on public.%I '
            'for each statement execute function public.bump_assessment_workspace_version()',
            table_name
        );
    end loop;
end;
$$;
