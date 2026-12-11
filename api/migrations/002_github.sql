-- The GitHub App installation each person connected in a team (api/github.py), used for their reports. Only its ID:
-- tokens are made when needed
create table github_links (
    email text not null references users (email),
    team_id bigint not null references teams (id),
    installation bigint not null,
    primary key (email, team_id)
);
