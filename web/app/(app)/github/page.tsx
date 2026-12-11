"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, type GitHubState } from "@/lib/api";
import { BACK_TO, FRESH, PENDING, goToGitHub, type Pending } from "@/lib/github";
import { PageHead } from "@/components/Shell";
import { Spinner } from "@/components/Spinner";

// GitHub sends the person here (the app's "Redirect URI") after they install ZeeNote's app or choose its repos, with
// the installation's ID and a one-time code, or after they sign in, with the code alone. The API checks with GitHub
// that the installation is theirs before the team is connected. After a change to an install that was already there,
// GitHub sends the ID alone: the person then signs in for the code
export default function GitHubPage() {
  return (
    <Suspense>
      <Connecting />
    </Suspense>
  );
}

type Choice = { id: number; account: string };
type Outcome = { ok: boolean; text: string; back: string } | { pending: Omit<Pending, "state">; choices: Choice[] } | null; // null: on to GitHub

// One attempt for each way back from GitHub, kept here: React runs the page's effect twice while developing, and the
// note and the code can each be used only once
const attempts = new Map<string, Promise<Outcome>>();

async function attempt(query: URLSearchParams): Promise<Outcome> {
  const pending = JSON.parse(sessionStorage.getItem(PENDING) ?? "null") as Pending | null;
  sessionStorage.removeItem(PENDING); // used once
  const installation = Number(query.get("installation_id")) || pending?.installation;
  const code = query.get("code") ?? "";
  const state = query.get("state");
  // back from changing the app's repos on GitHub: Write report reads the repos again. Started with Change repos, they
  // sign in again, so the repos they can open are kept anew
  if (query.get("setup_action") === "update") {
    if (!pending || !installation) return { ok: true, text: "Your repo choice is saved on GitHub. Going back to Write report…", back: "/write" };
    goToGitHub(pending.authorize, { team: pending.team, authorize: pending.authorize, install: pending.install, api: pending.api, back: pending.back, installation });
    return null;
  }
  // an organization member who isn't an owner can only ask its owners for the app: nothing is installed yet
  if (query.get("setup_action") === "request") {
    return { ok: false, text: "Your request went to the organization's owners. Once they approve it, click sign in next to Connect GitHub on Write report.", back: pending?.back ?? "/write" };
  }
  // only a connection started on this browser's Write report, so a link from someone else connects nothing
  // a code needs this tab's state back; GitHub's ID alone only leads on to signing in, which brings a new state
  if (!pending || (code && state !== pending.state) || (!code && !installation)) {
    return { ok: false, text: "Nothing was connected. Start again with Connect GitHub on Write report.", back: pending?.back ?? "/write" };
  }
  const next = { team: pending.team, authorize: pending.authorize, install: pending.install, api: pending.api, back: pending.back };
  if (!code) {
    goToGitHub(pending.authorize, { ...next, installation }); // the ID alone: sign in for the code
    return null;
  }
  try {
    const github = await api<GitHubState>(pending.api, { method: "POST", body: { code, installation_id: installation || undefined } });
    if (github.connected) return { ok: true, text: `GitHub is connected. Going back to ${BACK_TO[pending.back]}…`, back: pending.back };
    if (github.choices?.length) return { pending: next, choices: github.choices };
    goToGitHub(pending.install, next); // not installed where they can see it: install it, and GitHub sends them back
    return null;
  } catch (e) {
    return { ok: false, text: (e as Error).message, back: pending.back };
  }
}

function Connecting() {
  const query = useSearchParams();
  const router = useRouter();
  const [result, setResult] = useState<{ ok: boolean; text: string; back: string } | null>(null);
  const [choose, setChoose] = useState<{ pending: Omit<Pending, "state">; choices: Choice[] } | null>(null);

  useEffect(() => {
    const key = query.toString();
    if (!attempts.has(key)) attempts.set(key, attempt(new URLSearchParams(key)));
    let stale = false;
    attempts.get(key)!.then((outcome) => {
      if (stale || !outcome) return;
      if ("choices" in outcome) return setChoose(outcome);
      setResult(outcome);
      if (outcome.ok) {
        sessionStorage.setItem(FRESH, "1");
        router.replace(outcome.back);
      } // the repo link is filled in there, or the card shows the repos
    });
    return () => {
      stale = true;
    };
  }, [query, router]);

  return (
    <>
      <PageHead title="Connect GitHub" />
      <main className="content" style={{ maxWidth: 640 }}>
        {!result && !choose && <div className="empty"><Spinner />Connecting to GitHub…</div>}
        {choose && (
          <div className="stack">
            <p>ZeeNote&apos;s app is on more than one of your GitHub accounts. Which one has this team&apos;s repos?</p>
            <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
              {/* signing in again brings a new code for the one chosen */}
              {choose.choices.map((choice) => (
                <button key={choice.id} type="button" className="btn" onClick={() => goToGitHub(choose.pending.authorize, { ...choose.pending, installation: choice.id })}>{choice.account || `Install ${choice.id}`}</button>
              ))}
            </div>
          </div>
        )}
        {result && (
          <div className="stack">
            <p className={`notice ${result.ok ? "" : "bad"}`} role={result.ok ? "status" : "alert"}>{result.text}</p>
            <div>
              <Link href={result.back} className="btn main">Back to {BACK_TO[result.back]}</Link>
            </div>
          </div>
        )}
      </main>
    </>
  );
}
