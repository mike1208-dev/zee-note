"use client";

import { useEffect, useState } from "react";
import { api, type GitHubState } from "@/lib/api";
import { goToGitHub } from "@/lib/github";
import { Icon } from "@/components/Icon";
import { Spinner } from "@/components/Spinner";

// A team's connection to ZeeNote's GitHub App, made once by a manager or the owner. With it, everyone's report takes
// its repo link from the team, and Write report takes the titles and states of PRs and issues from GitHub
export function GitHubCard({ teamId, canEdit }: { teamId: number; canEdit: boolean }) {
  const [state, setState] = useState<{ of: number; github: GitHubState } | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stale = false; // another team chosen before the reply came
    api<GitHubState>(`/teams/${teamId}/github?fresh=true`) // repos chosen on GitHub just now show at once
      .then((github) => !stale && setState({ of: teamId, github }))
      .catch((e) => !stale && setError(e.message));
    return () => {
      stale = true;
    };
  }, [teamId]);

  const github = state?.of === teamId ? state.github : null;

  // GitHub's sign-in first: with the app already installed, that's all. If not, /github goes on to install it
  function connect() {
    try {
      goToGitHub(github!.authorize_url, { team: teamId, authorize: github!.authorize_url, install: github!.install_url });
    } catch (e) {
      setError(`GitHub couldn't be opened: ${(e as Error).message}`);
    }
  }

  async function disconnect() {
    if (!confirm("Disconnect GitHub? Everyone in the team types their repo link again, and Write report asks for titles and statuses again.")) return;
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
          <p className="soft small">Connect the team once. Everyone&apos;s repo link is then filled in, and Write report takes the titles and statuses of PRs and issues from GitHub, so it asks fewer questions. ZeeNote only reads them.</p>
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
              <p>The team&apos;s repos: {github.repos.map((repo, i) => <span key={repo}>{i > 0 && ", "}<b>{repo}</b></span>)}</p>
            ) : (
              <p className="soft">ZeeNote can&apos;t read any repo yet. Choose them on GitHub.</p>
            )}
            {canEdit && (
              <div className="row" style={{ gap: 8 }}>
                {/* GitHub sends them back to /github after saving, and on here */}
                <a className="btn" href={github.install_url}>Choose repos on GitHub</a>
                <button type="button" className="btn ghost danger" disabled={busy} onClick={disconnect}>Disconnect</button>
              </div>
            )}
          </>
        )}
        {github?.available && !github.connected && (canEdit ? (
          <div>
            <button type="button" className="btn main" onClick={connect}>Connect GitHub</button>
            <p className="soft small" style={{ marginTop: 8 }}>You sign in to GitHub. If ZeeNote&apos;s app isn&apos;t on your account or organization yet, GitHub asks you to install it and choose the repos.</p>
          </div>
        ) : (
          <p className="soft">Not connected. A manager of the team can connect it.</p>
        ))}
      </div>
    </section>
  );
}
