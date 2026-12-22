-- The Scenario model maps `concept`, but databases created before it was added lack the column.
-- Every query that loads a scenario (call simulation pages, admin/trainer learning insights) then fails with
-- "column scenario.concept does not exist" (HTTP 500). Safe to run more than once.
alter table public.scenario add column if not exists concept text;
