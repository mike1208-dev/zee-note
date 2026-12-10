"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, type GitHubState } from "@/lib/api";
import { PENDING, goToGitHub, type Pending } from "@/components/GitHubCard";
import { PageHead } from "@/components/Shell";
import { Spinner } from "@/components/Spinner";

// GitHub sends the person here (the app's "Redirect URI") after they install ZeeNote's app, with the installation's ID
// and a one-time code, or after they sign in, with the code alone. The API checks with GitHub that the installation is
// theirs before the team is connected. After a change to an install that was already there, GitHub sends the ID
// alone: the person then signs in for the code
export default function GitHubPage() {
  return (
    <Suspense>
      <Connecting />
    </Suspense>
  );
}

function Connecting() {
  const query = useSearchParams();
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    const pending = JSON.parse(sessionStorage.getItem(PENDING) ?? "null") as Pending | null;
    sessionStorage.removeItem(PENDING); // used once
    const installation = Number(query.get("installation_id")) || pending?.installation;
    const code = query.get("code") ?? "";
    const state = query.get("state");
    let stale = false;
    // only a connection started from this browser's Template page, so a link from someone else connects nothing
    // a code needs this tab's state back; GitHub's ID alone only leads on to signing in, which brings a new state
    if (!pending || (code && state !== pending.state) || (!code && !installation)) {
      queueMicrotask(() => !stale && setResult({ ok: false, text: "Nothing was connected. Start again with Connect GitHub on Template and rules." }));
    } else if (!code) {
      goToGitHub(pending.authorize, { team: pending.team, authorize: pending.authorize, installation }); // the ID alone: sign in for the code
    } else {
      api<GitHubState>(`/teams/${pending.team}/github`, { method: "POST", body: { code, installation_id: installation || undefined } })
        .then((github) => !stale && setResult({ ok: true, text: github.repos?.length ? `GitHub is connected. ZeeNote can read ${github.repos.join(", ")}.` : "GitHub is connected." }))
        .catch((e) => !stale && setResult({ ok: false, text: e.message }));
    }
    return () => {
      stale = true;
    };
  }, [query]);

  return (
    <>
      <PageHead title="Connect GitHub" />
      <main className="content" style={{ maxWidth: 640 }}>
        {!result && <div className="empty"><Spinner />Connecting to GitHub…</div>}
        {result && (
          <div className="stack">
            <p className={`notice ${result.ok ? "" : "bad"}`} role={result.ok ? "status" : "alert"}>{result.text}</p>
            <div>
              <Link href="/templates" className="btn main">Back to Template and rules</Link>
            </div>
          </div>
        )}
      </main>
    </>
  );
}
