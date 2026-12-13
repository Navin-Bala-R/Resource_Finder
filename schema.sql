-- Run in Supabase: SQL Editor
create table if not exists searches (
  id bigint generated always as identity primary key,
  kind text not null,            -- 'text' or 'file'
  query text not null,
  result jsonb,
  created_at timestamptz default now()
);
