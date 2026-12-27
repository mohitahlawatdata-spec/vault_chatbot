-- Creates the database tables. Paste this whole file into the Supabase
-- SQL Editor and press Run. It is safe to run more than once.

create table if not exists public.knowledge (
  id          bigint generated always as identity primary key,
  question    text not null,
  answer      text not null,
  topic       text not null default 'General',
  is_active   boolean not null default true,
  updated_at  timestamptz not null default now()
);

create table if not exists public.students (
  telegram_id bigint primary key,
  name        text not null default '',
  username    text,
  created_at  timestamptz not null default now()
);

create table if not exists public.messages (
  id          bigint generated always as identity primary key,
  telegram_id bigint not null references public.students (telegram_id) on delete cascade,
  role        text not null check (role in ('user', 'assistant')),
  text        text not null,
  created_at  timestamptz not null default now()
);
create index if not exists messages_student_idx on public.messages (telegram_id, id desc);
create index if not exists messages_created_idx on public.messages (created_at);

create table if not exists public.payments (
  id                  bigint generated always as identity primary key,
  razorpay_order_id   text not null unique,
  razorpay_payment_id text unique,
  name                text not null,
  email               text not null,
  phone               text not null,
  amount              integer not null check (amount > 0),  -- in paise: 49900 is Rs 499
  status              text not null default 'created'
                      check (status in ('created', 'failed', 'paid', 'removed')),
  invite_link         text unique,
  link_expires_at     timestamptz,
  joined_telegram_id  bigint,
  created_at          timestamptz not null default now()
);
create index if not exists payments_status_idx on public.payments (status);

-- What the owner changes on the admin page (price, texts, limits).
-- A setting that is not here uses the starting value from app/content.py.
create table if not exists public.settings (
  key         text primary key,
  value       text not null,
  updated_at  timestamptz not null default now()
);

-- Lock every table: no public access, only the server's secret key.
alter table public.knowledge enable row level security;
alter table public.students  enable row level security;
alter table public.messages  enable row level security;
alter table public.payments  enable row level security;
alter table public.settings  enable row level security;

revoke all on public.knowledge, public.students, public.messages, public.payments, public.settings
  from anon, authenticated;
grant select, insert, update, delete
  on public.knowledge, public.students, public.messages, public.payments, public.settings
  to service_role;
