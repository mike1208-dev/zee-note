"use client";

import { useEffect, useState } from "react";
import { api, type GitHubState } from "@/lib/api";
import { Icon } from "@/components/Icon";
import { Spinner } from "@/components/Spinner";

// Kept while the person is on GitHub, to know on their way back (/github) which team they connected, and that they
// started it here: a link from someone else has no such note. GitHub's sign-in page is kept too, for an account that
// already has the app: GitHub then sends only the installation back, and the code comes from signing in
export const PENDING = "zeenote-github";
export type Pending = { team: number; state: string; authorize: string; installation?: number };

// Opens GitHub's page, with a new state that the way back must bring
export function goToGitHub(page: string, pending: Omit<Pending, "state">) {
  const state = crypto.randomUUID();
  sessionStorage.setItem(PENDING, JSON.stringify({ ...pending, state }));
  const url = new URL(page); // GitHub's own page, not one of ours
  url.searchParams.set("state", state);
  window.location.assign(url);
}

// A team's connection to ZeeNote's GitHub App. With it, Write report takes the titles and states of PRs and issues
// from GitHub, so it asks fewer questions
export function GitHubCard({ teamId, canEdit }: { teamId: number; canEdit: boolean }) {
  const [state, setState] = useState<{ of: number; github: GitHubState } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stale = false; // another team chosen before the reply came
    api<GitHubState>(`/teams/${teamId}/github`)
      .then((github) => !stale && setState({ of: teamId, github }))
      .catch((e) => !stale && setError(e.message));
    return () => {
      stale = true;
    };
  }, [teamId]);

  const github = state?.of === teamId ? state.github : null;

  function connect(page: string) {
    goToGitHub(page, { team: teamId, authorize: github!.authorize_url });
  }

  async function disconnect() {
    if (!confirm("Disconnect GitHub? Write report will ask for titles and statuses again.")) return;
    setBusy(true);
    try {
      setState({ of: teamId, github: await api<GitHubState>(`/teams/${teamId}/github`, { method: "DELETE" }) });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="card flush">
      <div className="card-head">
        <div>
          <h2>GitHub</h2>
          <p className="soft small">With GitHub connected, Write report takes the titles and statuses of PRs and issues from GitHub, so it asks fewer questions. ZeeNote only reads them.</p>
        </div>
        {github?.connected && <span className="tag ok"><Icon name="check" size={12} /> Connected</span>}
      </div>
      <div className="card-body stack" style={{ gap: 10 }}>
        {error && <p className="notice bad" role="alert">{error}</p>}
        {!github && !error && <div className="row" style={{ gap: 8 }}><Spinner /> Loading…</div>}
        {github && !github.available && <p className="soft">GitHub isn&apos;t set up for ZeeNote yet. Ask the person who runs ZeeNote.</p>}
        {github?.available && github.connected && (
          <>
            {github.repos === null ? (
              <p className="soft">GitHub didn&apos;t answer, so the repos can&apos;t be shown now. Try again later.</p>
            ) : github.repos.length ? (
              <p>ZeeNote can read: {github.repos.map((repo, i) => <span key={repo}>{i > 0 && ", "}<b>{repo}</b></span>)}</p>
            ) : (
              <p className="soft">ZeeNote can&apos;t read any repo yet. Choose them on GitHub.</p>
            )}
            <p className="soft small">Each person&apos;s GitHub repo link on Write report must be one of these. Other repos are checked as before.</p>
            {canEdit && (
              <div className="row" style={{ gap: 8 }}>
                <a className="btn" href={github.install_url} target="_blank" rel="noreferrer">Choose repos on GitHub</a>
                <button type="button" className="btn ghost danger" disabled={busy} onClick={disconnect}>Disconnect</button>
              </div>
            )}
          </>
        )}
        {github?.available && !github.connected && (canEdit ? (
          <div>
            <button type="button" className="btn main" onClick={() => connect(github.install_url)}>Connect GitHub</button>
            <p className="soft small" style={{ marginTop: 8 }}>
              You install ZeeNote&apos;s app on your GitHub account or organization, choose the repos, and come back here.
              Already installed?{" "}
              <button type="button" className="link" onClick={() => connect(github.authorize_url)}>Sign in with GitHub to connect it</button>.
            </p>
          </div>
        ) : (
          <p className="soft">Not connected. A manager of the team can connect it.</p>
        ))}
      </div>
    </section>
  );
}
