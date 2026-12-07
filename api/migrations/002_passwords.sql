-- A password for each person (issue #30), in place of the one every account shared

-- argon2 only, never the password itself. Null until the person sets one from their link
alter table users add column password_hash text;

-- Anyone with the shared password could sign in as anyone, so those sign-ins end: each person signs in again with their
-- own password. The admin's was their own already
delete from sessions where email not in (select email from users where admin);

-- The one-time links to set a password: for someone new, or after a forgotten one. Only a hash of the link's secret is
-- kept, so the table alone opens no account. A link works once, until expires_at
create table password_links (
    token_hash text primary key,
    email text not null references users (email) on delete cascade,
    created_at timestamptz not null default now(),
    expires_at timestamptz not null,
    used_at timestamptz
);
create index password_links_by_email on password_links (email);

-- Wrong passwords, by email and the address they come from, so the sign-in limit survives a restart of the API
create table login_failures (email text not null, address text not null, failed_at timestamptz not null default now());
create index login_failures_by_who on login_failures (email, address, failed_at);
create index login_failures_by_time on login_failures (failed_at);
