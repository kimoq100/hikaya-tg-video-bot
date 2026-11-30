-- Run once in Supabase: SQL Editor -> New query -> paste -> Run.
create table if not exists users (
  id bigserial primary key,
  telegram_id bigint not null unique,
  username text,
  first_name text,
  registered_at timestamptz not null default now(),
  is_banned boolean not null default false,
  banned_at timestamptz,
  banned_by bigint
);
create table if not exists downloads (
  id bigserial primary key,
  telegram_id bigint not null,
  platform text,
  media_type text,
  quality text,
  status text not null,
  file_size_bytes bigint,
  duration_seconds integer,
  error_code text,
  created_at timestamptz not null default now()
);
create index if not exists downloads_tg on downloads (telegram_id);
create index if not exists downloads_created on downloads (created_at);
create index if not exists downloads_platform on downloads (platform);
create index if not exists downloads_status on downloads (status);
create table if not exists settings (
  setting_key text primary key,
  setting_value text,
  updated_at timestamptz not null default now(),
  updated_by bigint
);
create table if not exists feature_flags (
  feature_key text primary key,
  enabled boolean not null,
  updated_at timestamptz not null default now(),
  updated_by bigint
);
create table if not exists platform_settings (
  platform_key text primary key,
  enabled boolean not null,
  updated_at timestamptz not null default now(),
  updated_by bigint
);
create table if not exists admin_logs (
  id bigserial primary key,
  admin_telegram_id bigint,
  action text not null,
  target_telegram_id bigint,
  details text,
  created_at timestamptz not null default now()
);
create index if not exists admin_logs_created on admin_logs (created_at);
create table if not exists bot_errors (
  id bigserial primary key,
  telegram_id bigint,
  platform text,
  error_type text,
  safe_message text,
  created_at timestamptz not null default now()
);
create index if not exists bot_errors_created on bot_errors (created_at);
create table if not exists broadcasts (
  id bigserial primary key,
  message_type text,
  content_reference text,
  total_recipients integer default 0,
  sent_count integer default 0,
  failed_count integer default 0,
  status text,
  created_at timestamptz not null default now(),
  completed_at timestamptz
);
create table if not exists broadcast_recipients (
  id bigserial primary key,
  broadcast_id bigint not null,
  telegram_id bigint not null,
  status text,
  error_code text,
  sent_at timestamptz default now(),
  unique (broadcast_id, telegram_id)
);
-- Lock the tables: only the service-role key (kept in GitHub Secrets) can read/write.
alter table users enable row level security;
alter table downloads enable row level security;
alter table settings enable row level security;
alter table feature_flags enable row level security;
alter table platform_settings enable row level security;
alter table admin_logs enable row level security;
alter table bot_errors enable row level security;
alter table broadcasts enable row level security;
alter table broadcast_recipients enable row level security;
grant usage on schema public to service_role;
grant all on all tables in schema public to service_role;
grant all on all sequences in schema public to service_role;
