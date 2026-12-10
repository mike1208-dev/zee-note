-- The GitHub App installation a team is connected to (api/github.py), or none. Only its ID: tokens are made when needed
alter table teams add column github_installation bigint;
