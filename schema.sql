-- Run in Supabase: SQL Editor
create table if not exists searches (
  id bigint generated always as identity primary key,
  kind text not null,            -- 'text' or 'file'
  query text not null,
  result jsonb,
  created_at timestamptz default now()
);

create table if not exists ai_conversations (
  id text primary key,
  title text not null,
  subject text not null default '',
  topic text not null default '',
  level text not null default '',
  languages jsonb not null default '[]'::jsonb,
  messages jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
