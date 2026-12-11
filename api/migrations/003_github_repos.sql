-- The repos in a person's GitHub installation that they could open when they connected: the only ones their reports
-- read. A connection made before this has none, so it reads none until they connect again
alter table github_links add column repos text[] not null default '{}';
