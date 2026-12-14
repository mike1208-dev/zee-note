"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, STOPPED, type Ask, type Checked, type GitHubState, type Layout, type MySettings, type RuleResult, type SavedTemplate, type Written } from "@/lib/api";
import { copyReport } from "@/lib/copy";
import { draftKey, loadDraft, removeDraft, saveDraft, today } from "@/lib/drafts";
import { useSession } from "@/lib/session";
import { FRESH, goToGitHub, repoLink } from "@/lib/github";
import { EditableReport } from "@/components/EditableReport";
import { BY_ITEM, Questions, answersAsNotes, answersTo, doneStatusesOf, skipId, titlesOf, withoutSkipped } from "@/components/Questions";
import { RuleList } from "@/components/RuleList";
import { Waiting, WaitingLine } from "@/components/Waiting";
import { Icon } from "@/components/Icon";
import { Select } from "@/components/Select";
import { Spinner } from "@/components/Spinner";
import { PageHead } from "@/components/Shell";
import { ToastMessage, useToast } from "@/components/Toast";

const SAMPLE = `issue 95 fix booking list shows the wrong date, pr 102 merged
issue 96 feat send an email when the password is reset, pr 101 in review
practiced the project presentation
today: issue 97 chore add validation to the password reset form
blocker: waiting for QA validation on staging`;

// The page stops waiting after this, so a stuck request ends with a clear message and Try again (lib/api.ts)
const AI_TIMEOUT = 115_000;

type Rendered = { text: string; html: string; slack: string };

type Field = "reviewer" | "day" | "done" | "plan" | "repo" | "greeting";
const REPO = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/?$/; // as REPO in api/main.py

// What a person was doing in each team, so switching teams or pages, or reloading the page, loses nothing (lib/drafts.ts)
type Draft = { notes: string; asked: Written | null; answers: Record<string, string>; skips?: Record<string, boolean>; written: Written | null; checked: Checked | null; text: string; rendered: Rendered | null };

// The AI rules that look at the same thing as a question (as SAME_POINT in checker/points.py)
const SAME_POINT: Record<string, string> = { status_or_result: "What is the status", concrete_tasks: "What exactly", terms_explained: "A reader who", real_blockers: "Do you have any blockers" };

// The AI rules ran when the notes were checked, so writing with the answers doesn't run them again. A rule that failed
// passes now when the answers solved its question
function withEarlierRules(result: Written, earlier: Written): Written {
  const solved = (id: string) => id in SAME_POINT && earlier.points.some((point) => point.startsWith(SAME_POINT[id])) && !result.points.some((point) => point.startsWith(SAME_POINT[id]));
  const before = (rule: RuleResult) => {
    const old = earlier.rules.find((other) => other.id === rule.id) ?? rule;
    return old.status !== "PASS" && old.status !== "SKIP" && solved(rule.id) ? { ...old, status: "PASS" as const } : old;
  };
  const rules = result.rules.map((rule) => (rule.status === "SKIP" ? before(rule) : rule));
  const run = rules.filter((rule) => rule.status !== "SKIP");
  const notRun = rules.length - run.length;
  const summary = (run.length ? `${run.filter((rule) => rule.status === "PASS").length} of ${run.length} rules passed` : "No rules checked") + (notRun ? `, ${notRun} not checked` : "");
  // A failed AI rule that the answers didn't solve stays open, so it isn't shown as answered
  const points = [...result.points];
  const asks = [...result.asks];
  for (const rule of rules) {
    const skipped = result.rules.find((other) => other.id === rule.id)?.status === "SKIP";
    const at = earlier.points.findIndex((point) => point.startsWith(`${rule.title}:`));
    if (skipped && rule.status !== "PASS" && rule.status !== "SKIP" && at >= 0 && !points.includes(earlier.points[at])) {
      points.push(earlier.points[at]);
      asks.push(earlier.asks[at]);
    }
  }
  return { ...result, rules, summary, points, asks };
}

// The repo links the person's GitHub connection reads, or none without one
function linksOf(github: GitHubState | null) {
  return github?.connected ? (github.repos ?? []).map(repoLink) : [];
}

export default function WritePage() {
  const { me, team } = useSession();
  const [notes, setNotes] = useState("");
  const [day, setDay] = useState(today);
  const [firstSection, setFirstSection] = useState<"Yesterday" | "Weekend">("Yesterday");
  const [hours, setHours] = useState<[string, string]>(["", ""]);
  const [mine, setMine] = useState({ reviewer: "", repo: "", greeting: "" });
  const [github, setGitHub] = useState<GitHubState | null>(null); // this person's GitHub connection in the team
  const [settingsOf, setSettingsOf] = useState<number | null>(null); // the team whose settings are on screen
  const [gitHubOf, setGitHubOf] = useState<number | null>(null); // the team whose GitHub answer came, for the repo link
  const [busy, setBusy] = useState<"" | "checking" | "writing">("");
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState("");
  const [failed, setFailed] = useState<"" | "checking" | "writing">(""); // the step the error is from
  const [asked, setAsked] = useState<Written | null>(null); // the check of the notes, while its questions are open
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [skips, setSkips] = useState<Record<string, boolean>>({}); // the question items skipped on purpose (skipId)
  const [draftOf, setDraftOf] = useState(""); // the team whose draft the page shows
  const [written, setWritten] = useState<Written | null>(null);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [text, setText] = useState("");
  const [rendered, setRendered] = useState<Rendered | null>(null);
  const [tab, setTab] = useState<"preview" | "markdown">("preview");
  const [renderFailed, setRenderFailed] = useState<string | null>(null); // the text whose drawing failed, until Try again
  const [showRules, setShowRules] = useState(false);
  const [toast, setToast] = useToast();
  const [problems, setProblems] = useState<Partial<Record<Field, string>>>({});
  const [layout, setLayout] = useState<Layout | null>(null); // the team's format: which settings its reports use
  const [saving, setSaving] = useState(false);
  const [savedText, setSavedText] = useState(""); // the text last saved to My reports: Save again only after an edit
  const [confirmingClear, setConfirmingClear] = useState(false);
  const clearButton = useRef<HTMLButtonElement>(null);
  const stopper = useRef<AbortController | null>(null); // stops the AI call being waited for
  const askedWith = useRef(""); // the settings Check notes wrote the report with
  const notesBox = useRef<HTMLTextAreaElement>(null);
  // the team on screen now: a reply for a team that's no longer chosen is dropped, so it never shows under another team
  const teamNow = useRef<number | undefined>(undefined);
  useEffect(() => {
    teamNow.current = team?.id; // once the new team is on screen: React doesn't allow changing a ref while it draws
  }, [team]);

  // Each team's report starts from what this person used last time
  useEffect(() => {
    if (!team) return;
    let stale = false; // another team chosen before the reply came
    // the settings show at once; the repo link waits for GitHub, which can take a few seconds. With GitHub connected,
    // it's one of the repos the connection reads: the one used last, or the first
    setGitHub(null);
    setGitHubOf(null);
    setSettingsOf(null);
    const settings = api<MySettings>(`/teams/${team.id}/settings`);
    const fresh = sessionStorage.getItem(FRESH) ? "?fresh=true" : ""; // back from GitHub: repos just changed there show at once
    const connection = api<GitHubState>(`/teams/${team.id}/github${fresh}`).catch(() => null);
    settings
      .then((data) => {
        if (stale) return;
        setFirstSection(data.first_section);
        setHours([data.done_hours?.toString() ?? "", data.plan_hours?.toString() ?? ""]);
        setMine({ reviewer: data.reviewer, repo: data.repo, greeting: data.greeting });
      })
      .catch((e) => !stale && setError(e.message));
    Promise.all([settings, connection])
      .then(([data, found]) => {
        if (stale) return;
        // a connected repo fills an empty link, or one kept from before when they've just connected. Otherwise their
        // own link stays, as one of the choices
        const links = linksOf(found);
        if (links.length && !links.includes(data.repo) && (!data.repo || fresh)) setMine((now) => ({ ...now, repo: links[0] }));
        sessionStorage.removeItem(FRESH);
        setGitHub(found);
        setGitHubOf(team.id);
        setSettingsOf(team.id); // kept as they change from now on
      })
      .catch(() => !stale && setGitHubOf(team.id)); // the settings failed: the repo link shows, to type, and isn't saved
    setLayout(null);
    api<SavedTemplate>(`/teams/${team.id}/template`).then((data) => !stale && setLayout(data.layout)).catch(() => {});
    const key = draftKey(me.email, team.id);
    const saved = loadDraft<Draft>(key);
    setNotes(saved?.notes ?? "");
    setAsked(saved?.asked ?? null);
    setAnswers(saved?.answers ?? {});
    setSkips(saved?.skips ?? {});
    setWritten(saved?.written ?? null);
    setChecked(saved?.checked ?? null);
    setText(saved?.text ?? "");
    setRendered(saved?.rendered ?? null);
    setTab("preview");
    setError("");
    setFailed("");
    setConfirmingClear(false);
    setDraftOf(key);
    return () => {
      stale = true;
    };
  }, [team, me.email]);

  // The settings are kept as they change, so a reload shows them before a report is written. Only the team's own, once
  // they're on screen, and not while a link is half typed
  useEffect(() => {
    if (!team || settingsOf !== team.id || (mine.repo.trim() && !REPO.test(mine.repo.trim()))) return;
    const number = (value: string) => (value === "" ? null : Number(value));
    const wait = setTimeout(() => {
      api(`/teams/${team.id}/settings`, { method: "PUT", body: { first_section: firstSection, done_hours: number(hours[0]), plan_hours: number(hours[1]), ...mine } }).catch(() => {});
    }, 600);
    return () => clearTimeout(wait);
  }, [team, settingsOf, firstSection, hours, mine]);

  // Saved only once the team's own draft is shown, so one team's work is never kept as another's. An empty page keeps none
  useEffect(() => {
    if (!team || draftOf !== draftKey(me.email, team.id)) return;
    if (notes || asked || written) saveDraft<Draft>(draftOf, { notes, asked, answers, skips, written, checked, text, rendered });
    else removeDraft(draftOf);
  }, [team, me.email, draftOf, notes, asked, answers, skips, written, checked, text, rendered]);

  // The preview follows the edits, a moment after typing stops
  useEffect(() => {
    if (!written || rendered?.text === text || renderFailed === text) return;
    const timer = setTimeout(() => {
      api<{ html: string; slack: string }>("/render", { body: { text } }).then((data) => setRendered({ text, ...data })).catch(() => setRenderFailed(text));
    }, 400);
    return () => clearTimeout(timer);
  }, [text, written, rendered, renderFailed]);

  if (!team) return <main className="content"><p className="soft">You aren&apos;t in a team yet. Ask your company&apos;s owner to add you.</p></main>;

  const writing = busy !== "";

  // The questions stay open, so an answer can be changed and the report written again
  function show(result: Written) {
    setWritten(result);
    setChecked(result);
    setText(result.text);
    setRendered({ text: result.text, html: result.html, slack: result.slack });
    setTab("preview");
  }

  // The settings are checked here, so each problem shows under its own field
  const usesHours = layout?.hours ?? true;
  const usesLinks = layout?.links ?? true;
  const usesGreeting = layout?.greeting ?? true;

  function settingsOk(): boolean {
    const hoursProblem = (value: string) => (value === "" || Number(value) < 0 || Number(value) > 24 ? "Enter 0–24 hours." : "");
    const found: Partial<Record<Field, string>> = {
      reviewer: mine.reviewer.trim() ? "" : "Write who checks your report.",
      day: day ? "" : "Pick the date of the report.",
      // what the team's format leaves out of the report isn't needed
      done: usesHours ? hoursProblem(hours[0]) : "",
      plan: usesHours ? hoursProblem(hours[1]) : "",
      repo: !mine.repo.trim() ? (usesLinks ? "Write your GitHub repo link." : "") : REPO.test(mine.repo.trim()) ? "" : "Write a link such as https://github.com/acme/app.",
      greeting: !usesGreeting || mine.greeting.trim() ? "" : "Write a greeting.",
    };
    const open = Object.fromEntries(Object.entries(found).filter(([, problem]) => problem));
    setProblems(open);
    const first = Object.keys(open)[0];
    if (first) document.getElementById(`field-${first}`)?.focus();
    return !first;
  }

  const clear = (name: Field) => problems[name] && setProblems({ ...problems, [name]: "" });
  const links = linksOf(github);
  // the connection's repos, and the person's own link when it isn't one of them
  const repoChoices = links.length && mine.repo && !links.includes(mine.repo) ? [mine.repo, ...links] : links;

  // the person's GitHub for this team: GitHub's page where they choose an account and its repos, also the first time,
  // so a repo they only review isn't connected for them. The notes stay in this page's draft while they're on GitHub
  function connectGitHub(page: string) {
    try {
      goToGitHub(page, { team: team!.id, authorize: github!.authorize_url, install: github!.install_url, api: `/teams/${team!.id}/github`, back: "/write" });
    } catch (e) {
      setToast({ text: `GitHub couldn't be opened: ${(e as Error).message}`, bad: true });
    }
  }

  async function disconnectGitHub() {
    try {
      setGitHub(await api<GitHubState>(`/teams/${team!.id}/github`, { method: "DELETE" })); // the link stays, to change by hand
    } catch (e) {
      setToast({ text: (e as Error).message, bad: true });
    }
  }

  // GitHub's page of their installation opens in a new tab, where the account's owner can uninstall the app. Nothing
  // changes here until they do: back on this tab, the connection is read again, and the API forgets it once GitHub
  // says the install is gone
  function removeGitHub(page: string) {
    const teamId = team!.id;
    window.addEventListener(
      "focus",
      () => {
        api<GitHubState>(`/teams/${teamId}/github?fresh=true`)
          .then((found) => team?.id === teamId && setGitHub(found))
          .catch(() => {});
      },
      { once: true },
    );
    window.open(page, "_blank", "noopener,noreferrer");
  }

  const field = (name: Field) => ({ id: `field-${name}`, "aria-invalid": Boolean(problems[name]), "aria-describedby": problems[name] ? `problem-${name}` : undefined });
  const problem = (name: Field) => problems[name] && <span id={`problem-${name}`} className="field-problem">{problems[name]}</span>;

  // Stop while the AI works: the page goes back to how it was, with the notes, answers and settings kept. The API may
  // still finish the call, but nothing waits for it
  function stop() {
    stopper.current?.abort();
  }

  function startCall(): AbortSignal {
    stopper.current?.abort();
    stopper.current = new AbortController();
    return stopper.current.signal;
  }

  const stopped = (e: unknown) => (e as { status?: number }).status === STOPPED;

  // The team, notes and settings the report was written with, so Write report can show it as it is when nothing changed
  // since. Notes edited after Check notes are written again, with the AI
  const settingsNow = () => JSON.stringify({ team: team!.id, notes, day, firstSection, hours, mine });

  // What failed, so Try again does it again. The notes, questions and answers stay
  function fail(step: "checking" | "writing", error: Error) {
    setError(error.message);
    setFailed(step);
  }

  // own: the answers the API gives to their tasks itself, by their item (titles, done_statuses, exact, issues, days, blockers)
  async function writeReport(answered: string[], own: Record<string, Record<string, string>>, check_ai: boolean, signal: AbortSignal) {
    const number = (value: string) => (value === "" ? null : Number(value));
    return api<Written>("/reports/write", {
      body: { team_id: team!.id, notes, answers: answered, ...own, day, first_section: firstSection, done_hours: number(hours[0]), plan_hours: number(hours[1]), ...mine, check_ai },
      timeout: AI_TIMEOUT,
      signal,
    });
  }

  // First the notes are checked. With nothing to ask, the report is ready; otherwise the questions come first
  async function checkNotes(event?: React.FormEvent) {
    event?.preventDefault();
    if (!settingsOk()) return;
    setBusy("checking");
    setError("");
    setFailed("");
    const before = { written, checked, asked };
    setWritten(null);
    setChecked(null);
    const forTeam = team!.id;
    const signal = startCall();
    try {
      const result = await writeReport([], {}, true, signal);
      if (teamNow.current !== forTeam) return;
      if (JSON.stringify(result.asks) !== JSON.stringify(asked?.asks)) setAnswers({}); // the same questions keep their answers
      // always the questions next, even with none to answer: Check notes checks, and Write report writes. The report is
      // in this result already, so Write report shows it without asking the AI again
      setAsked(result);
      askedWith.current = settingsNow();
      setTimeout(() => {
        const card = document.getElementById("questions");
        card?.scrollIntoView({ behavior: "smooth", block: "start" });
        card?.querySelector<HTMLElement>("input, [role=combobox], .card-foot .btn.main")?.focus({ preventScroll: true });
      });
    } catch (e) {
      // stopped after another team was chosen: that team's page is its own, so nothing is put back into it
      if (stopped(e)) {
        if (teamNow.current === forTeam) {
          setWritten(before.written);
          setChecked(before.checked);
          setAsked(before.asked);
        }
      } else if (teamNow.current === forTeam) fail("checking", e as Error);
    } finally {
      setBusy("");
    }
  }

  async function writeWithAnswers() {
    if (!settingsOk()) return;
    const asks = asked!.asks;
    const given = withoutSkipped(asks, answers, skips); // a skipped item's box is never sent
    const answered = answersAsNotes(asks, given);
    const own = {
      titles: titlesOf(asks, given),
      done_statuses: doneStatusesOf(asks, given),
      exact: answersTo(BY_ITEM.exact, asks, given),
      issues: answersTo(BY_ITEM.issues, asks, given),
      days: answersTo(BY_ITEM.days, asks, given),
      blockers: answersTo(BY_ITEM.blockers, asks, given),
      pr_statuses: answersTo(BY_ITEM.prStatuses, asks, given),
    };
    // no answers, and the same settings: the report Check notes wrote is the one, at once and without the AI
    if (!answered.length && Object.values(own).every((given) => !Object.keys(given).length) && askedWith.current === settingsNow()) {
      setError("");
      setFailed("");
      show(asked!);
      return;
    }
    setBusy("writing");
    setError("");
    setFailed("");
    const before = { written, checked };
    setWritten(null);
    setChecked(null);
    const forTeam = team!.id;
    const signal = startCall();
    try {
      const result = await writeReport(answered, own, false, signal);
      if (teamNow.current === forTeam) show(withEarlierRules(result, asked!));
    } catch (e) {
      if (stopped(e)) {
        if (teamNow.current === forTeam) {
          setWritten(before.written);
          setChecked(before.checked);
        }
      } else if (teamNow.current === forTeam) fail("writing", e as Error);
    } finally {
      setBusy("");
    }
  }

  async function checkAgain() {
    setChecking(true);
    const forTeam = team!.id;
    try {
      const result = await api<Checked>("/reports/check", { body: { team_id: forTeam, text, questions: written!.questions }, timeout: AI_TIMEOUT, signal: startCall() });
      if (teamNow.current !== forTeam) return;
      // a rule the edits broke opens the rule list, which says why
      const problem = (rule: RuleResult) => rule.status === "FAIL" || rule.status === "WARN";
      if (result.rules.some((rule) => problem(rule) && !checked?.rules.some((old) => old.id === rule.id && problem(old)))) setShowRules(true);
      setChecked(result);
    } catch (e) {
      if (!stopped(e) && teamNow.current === forTeam) setToast({ text: (e as Error).message, bad: true });
    } finally {
      setChecking(false);
    }
  }

  // Copy and Save are apart: copying only copies, and saving only keeps it in My reports
  async function copy() {
    const fresh = rendered?.text === text ? rendered : null;
    const copied = await copyReport({ text, html: fresh?.html, slack: fresh?.slack });
    setToast(copied ? { text: "Copied. Paste it into Slack." } : { text: "This browser didn't allow copying, so copy it from Markdown.", bad: true });
  }

  async function save() {
    if (saving || text === savedText) return; // a second click while saving would report the new report as "updated"
    setSaving(true);
    try {
      // with the answers, for the day it was written for. One report per day: saving again updates it
      const { replaced } = await api<{ replaced: boolean }>("/reports", { body: { team_id: team!.id, day: written!.day, notes: written!.notes, text } });
      setSavedText(text);
      removeDraft(draftOf); // it's in My reports now. The page keeps it until another page or a reload
      setToast({ text: replaced ? "Saved. This day's report in My reports is updated." : "Saved in My reports." });
    } catch (e) {
      setToast({ text: `Not saved: ${(e as Error).message}`, bad: true });
    } finally {
      setSaving(false);
    }
  }

  function cancelClear() {
    setConfirmingClear(false);
    setTimeout(() => clearButton.current?.focus()); // back where the person was, once the button is shown again
  }

  // Starts again from empty notes, once the person said yes. The report settings stay
  function clearDraft() {
    setConfirmingClear(false);
    setNotes("");
    setAsked(null);
    setAnswers({});
    setSkips({});
    setWritten(null);
    setChecked(null);
    setText("");
    setRendered(null);
    setTab("preview");
    setError("");
    setFailed("");
    setTimeout(() => notesBox.current?.focus()); // the Clear button is gone, so the focus goes where the next notes are written
  }

  const edited = written !== null && text !== written.text;
  // a rule skipped for the AI service's limit can run again after a minute, so Check again shows for it too
  const limited = checked?.rules.some((rule) => rule.status === "SKIP" && /limit is reached/.test(rule.message ?? "")) ?? false;
  const toFill = /\[add (?:your tasks|your blockers, or None|the title)\]/.test(text);
  const step = written ? 3 : asked ? 2 : 1;
  const longDay = day ? new Date(`${day}T00:00`).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" }) : "";
  const run = checked?.rules.filter((rule) => rule.status !== "SKIP") ?? [];
  const passed = run.filter((rule) => rule.status === "PASS").length;
  // the points that aren't questions (the API gives each point its ask, in the same order), and the questions that came
  // up only with the written report, such as the status of a PR the AI found this time; without the questions, all
  const isNew = (ask: Ask) => !asked!.asks.some((old) => old.ask === ask.ask && ask.items.every((item) => old.items.includes(item)));
  // a question whose items were all skipped on purpose isn't a point still open
  const allSkipped = (ask: Ask) => (ask.items.length ? ask.items : [""]).every((item) => skips[skipId(ask, item)]);
  const openPoints = checked?.points.filter((_, i) => !asked || checked.asks[i]?.hint || (checked.asks[i] && !checked.asks[i].notice && !allSkipped(checked.asks[i]) && isNew(checked.asks[i]))) ?? [];

  return (
    <>
      <PageHead title="Write report" sub={<>{team.name}{longDay && ` · ${longDay}`}</>}>
        <ol className="steps" aria-label="Steps">
          {["Notes", "Questions", "Report"].map((name, i) => (
            <li key={name} className={i + 1 === step ? "now" : i + 1 < step ? "past" : ""} aria-current={i + 1 === step ? "step" : undefined}>
              <span className="dot">{i + 1 < step ? <Icon name="check" size={12} /> : i + 1}</span>
              <span className="label">{name}</span>
            </li>
          ))}
        </ol>
      </PageHead>

      <main className="content">
        <form className="write" onSubmit={checkNotes} noValidate>
          <div className="stack" style={{ gap: 20 }}>
            <section className="card flush composer">
              <div className="card-head">
                <div className="title-row">
                  <span className="badge-num">1</span>
                  <div>
                    <h2>Your notes</h2>
                    <p className="soft small">What you did, what you&apos;ll do, and any blockers. Any order is fine.</p>
                  </div>
                </div>
                {(notes || asked || written) && !confirmingClear && (
                  <button ref={clearButton} type="button" className="btn sm ghost" onClick={() => setConfirmingClear(true)} disabled={writing}>
                    <Icon name="trash" size={14} /> Clear
                  </button>
                )}
                {/* asked in the page, not in the browser's own box, as Delete on a report */}
                {(notes || asked || written) && confirmingClear && (
                  <div className="confirm" role="alert">
                    <span>Clear everything?</span>
                    <button type="button" className="btn sm" onClick={cancelClear} autoFocus>
                      Cancel
                    </button>
                    <button type="button" className="btn sm danger-solid" onClick={clearDraft}>
                      Clear
                    </button>
                  </div>
                )}
              </div>
              <textarea ref={notesBox} rows={8} value={notes} onChange={(event) => setNotes(event.target.value)} placeholder={"yesterday: fixed issue 95, pr 102 merged\ntoday: issue 97 add validation\nblocker: none"} disabled={writing} aria-label="Your notes" />
              <div className="card-foot">
                <div className="row" style={{ gap: 12 }}>
                  {/* easy to find for someone new: an accent button, and named in the empty report below */}
                  <button type="button" className="btn sm accent" onClick={() => setNotes(SAMPLE)} disabled={writing}>
                    <Icon name="sparkle" size={14} /> Try sample notes
                  </button>
                  <span className="faint small">{notes.length.toLocaleString("en-US")} / 8,000</span>
                </div>
                {/* while checking, the same place stops it. Only "Stop": the report card below shows that it's checking.
                    Two buttons with their own keys, never one that changes: the click on Stop ends the check, the page
                    draws Check notes again before the click is done, and the browser would take it as a submit */}
                {busy === "checking" ? (
                  <button key="stop" type="button" className="btn" onClick={(event) => { event.preventDefault(); stop(); }}>
                    <Icon name="stop" size={12} /> Stop
                  </button>
                ) : (
                  <button key="check" className="btn main" disabled={writing || !notes.trim()} aria-describedby="check-notes-does">
                    Check notes <Icon name="arrow" size={14} />
                  </button>
                )}
              </div>
            </section>
            {/* what comes after Check notes: the questions, even none, then Write report */}
            <p id="check-notes-does" className="hint" style={{ marginTop: -10 }}>
              <Icon name="file" size={13} /> Check notes reads your notes and asks about anything missing. Then Write report shows the report.
            </p>
            <p className="hint" style={{ marginTop: -14 }}>
              <Icon name="lock" size={13} /> Don&apos;t write keys or passwords: your notes are sent to an AI service.
            </p>

            {/* the notes stay editable: Check notes again asks again */}
            {asked && (
              <Questions asks={asked.asks} answers={answers} onAnswer={(key, value) => setAnswers({ ...answers, [key]: value })}
                skips={skips} onSkip={(id, on) => setSkips({ ...skips, [id]: on })} open={checked?.asks ?? null}
                disabled={writing} writing={busy === "writing"} onWrite={writeWithAnswers} onStop={stop}
                waiting={busy === "checking"} />
            )}
            {/* before the first check too, so the three steps are all on the page; the wait shows here */}
            {!asked && (
              <section className="card flush" aria-live="polite">
                <div className="card-head">
                  <div className="title-row">
                    <span className="badge-num">2</span>
                    <div>
                      <h2>Questions</h2>
                      <p className="soft small">What your notes are missing, to answer before the report is written.</p>
                    </div>
                  </div>
                </div>
                {busy === "checking" ? (
                  <Waiting title="Checking your notes…" doing="ZeeNote sorts your notes, checks every fact against them, then checks the team's rules." />
                ) : (
                  <div className="empty">
                    <span className="icon-ring"><Icon name="file" size={20} /></span>
                    <b>Your questions show up here</b>
                    <span className="small">Click <b>Check notes</b>. ZeeNote asks about anything missing, or says there&apos;s nothing to ask.</span>
                  </div>
                )}
              </section>
            )}

            <section className="card flush" aria-live="polite">
              <div className="card-head">
                <div className="title-row">
                  <span className="badge-num">3</span>
                  <div>
                    <h2>Daily report</h2>
                    <p className="soft small">How it will look in Slack. Save it to keep it in <Link href="/reports">My reports</Link>.</p>
                  </div>
                </div>
                {written && (
                  <div className="segmented" role="tablist">
                    {(["preview", "markdown"] as const).map((name) => (
                      <button key={name} type="button" role="tab" aria-selected={tab === name} onClick={() => setTab(name)}>
                        {name === "preview" ? "Report" : "Markdown"}
                      </button>
                    ))}
                  </div>
                )}
              </div>
              {error && (
                <div className="card-body">
                  <div className="notice bad row" role="alert" style={{ justifyContent: "space-between", gap: 12 }}>
                    <span>{error}</span>
                    {failed && (
                      <button type="button" className="btn sm" onClick={() => (failed === "checking" ? checkNotes() : writeWithAnswers())}>
                        <Icon name="refresh" size={14} /> Try again
                      </button>
                    )}
                  </div>
                </div>
              )}
              {/* the check's wait shows in the questions step */}
              {busy === "writing" && <Waiting title="Writing your daily report…" doing="ZeeNote adds your answers and writes the report in your team's format." />}
              {busy !== "writing" && !written && !error && (
                <div className="empty">
                  <span className="icon-ring"><Icon name="file" size={20} /></span>
                  <b>{!asked ? "Your report shows up here" : asked.asks.some((ask) => !ask.hint && !ask.notice) ? "Answer the questions first" : "Your report is ready"}</b>
                  <span className="small">
                    {asked ? <>{asked.asks.some((ask) => !ask.hint && !ask.notice) ? "Then click" : "Click"} <b>Write report</b> to see it.</> : <>Write your notes and click <b>Check notes</b>. ZeeNote asks about anything missing, then <b>Write report</b> shows the report.</>}
                  </span>
                  {!asked && !notes.trim() && (
                    <button type="button" className="btn sm accent" style={{ marginTop: 10 }} onClick={() => setNotes(SAMPLE)}>
                      <Icon name="sparkle" size={14} /> New here? Try sample notes
                    </button>
                  )}
                </div>
              )}
              {written && checked && (
                <>
                  {/* the points with nothing to answer, such as a failed rule: the questions card lists only questions,
                      so they show here */}
                  {openPoints.length > 0 && (
                    <div className="card-body" style={{ paddingBottom: 0 }}>
                      <div className="notice">
                        <b>{openPoints.length} point{openPoints.length === 1 ? " is" : "s are"} still open.</b> Fix {openPoints.length === 1 ? "it" : "them"} in the report, or copy and save it as it is.
                        <ul className="points">
                          {openPoints.map((point) => <li key={point}>{point}</li>)}
                        </ul>
                      </div>
                    </div>
                  )}
                  {tab === "preview" ? (
                    <div className="message">
                      <span className="avatar lg" aria-hidden="true">{me.name[0]}</span>
                      <div>
                        <div className="meta">
                          <b>{me.name}</b>
                          <span className="faint small">{new Date().toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}</span>
                        </div>
                        {/* typed in like Slack's message box; locked while it's checked, as the Markdown is */}
                        <EditableReport html={rendered?.text === text ? rendered.html : null} onChange={setText} disabled={checking} failed={renderFailed === text} onRetry={() => setRenderFailed(null)} />
                      </div>
                    </div>
                  ) : (
                    // locked while it's checked, so the result is about the text on screen
                    <textarea className="markdown" rows={18} value={text} onChange={(event) => setText(event.target.value)} disabled={checking} aria-label="Daily report in Markdown" placeholder="Write or paste the daily report here" />
                  )}
                  {toFill && <p className="error" style={{ padding: "0 20px 14px" }}>Fill in the parts in [brackets] before you post it.</p>}
                  {showRules && (
                    <div id="rule-list" className="card-body" style={{ borderTop: "1px solid var(--line)" }}>
                      <RuleList rules={checked.rules} />
                    </div>
                  )}
                  {checking && <WaitingLine title="Checking your edits…" usually="5–20 seconds" />}
                  <div className="card-foot">
                    {/* a button that looks like one, so it's clear the rules can be opened */}
                    <button type="button" className="btn sm rules-toggle" aria-expanded={showRules} aria-controls="rule-list" onClick={() => setShowRules(!showRules)}>
                      <span className={`tag ${!run.length ? "off" : passed === run.length ? "ok" : "warn"}`}>
                        <Icon name={!run.length ? "next" : passed === run.length ? "check" : "alert"} size={12} /> {checked.summary}
                      </span>
                      {showRules ? "Hide rules" : "Show rules"}
                      <span className="select-chevron"><Icon name="chevron" size={14} /></span>
                    </button>
                    <div className="row">
                      {(edited || limited || checking) && (
                        <button type="button" className="btn" onClick={checking ? stop : checkAgain}>
                          {checking ? <><Icon name="stop" size={12} /> Stop</> : <><Icon name="refresh" size={14} /> Check again</>}
                        </button>
                      )}
                      <button type="button" className="btn" onClick={save} disabled={saving || text === savedText}>
                        {text === savedText ? <><Icon name="check" size={14} /> Saved</> : saving ? "Saving…" : <><Icon name="reports" size={14} /> Save</>}
                      </button>
                      <button type="button" className="btn main" onClick={copy}>
                        <Icon name="copy" size={14} /> Copy for Slack
                      </button>
                    </div>
                  </div>
                </>
              )}
            </section>
          </div>

          <aside className="card stack" onKeyDown={(event) => event.key === "Enter" && (event.target as HTMLElement).tagName === "INPUT" && event.preventDefault()}>
            <div>
              <h2>Report settings</h2>
              <p className="soft small">All fields are required. ZeeNote keeps them for your next report.{layout && (!usesHours || !usesGreeting) ? " Your team's template leaves the others out." : ""}</p>
            </div>
            <label>
              <span>Reviewer (tagged at the top)</span>
              <input {...field("reviewer")} value={mine.reviewer} onChange={(event) => { setMine({ ...mine, reviewer: event.target.value }); clear("reviewer"); }} placeholder="e.g. Illia" disabled={writing} />
              {problem("reviewer")}
            </label>
            <label>
              <span>Date</span>
              <input {...field("day")} type="date" value={day} onChange={(event) => { setDay(event.target.value); clear("day"); }} disabled={writing} />
              {problem("day")}
            </label>
            <div className="stack" style={{ gap: 6 }}>
              <span id="first-section" style={{ fontSize: 13, fontWeight: 500 }}>First section</span>
              <Select labelledBy="first-section" value={firstSection} onChange={(value) => setFirstSection(value as "Yesterday" | "Weekend")} disabled={writing}
                options={[{ value: "Yesterday", label: "Yesterday" }, { value: "Weekend", label: "Weekend" }]} />
            </div>
            {usesHours && (
              <div className="cols2 hours">
                {(["done", "plan"] as const).map((name, i) => (
                  <label key={name}>
                    <span>{i === 0 ? firstSection : "Today"} (hours)</span>
                    <input {...field(name)} type="number" inputMode="decimal" min={0} max={24} step={0.5} value={hours[i]} placeholder="e.g. 8" disabled={writing}
                      onChange={(event) => { setHours(i === 0 ? [event.target.value, hours[1]] : [hours[0], event.target.value]); clear(name); }} />
                    {problem(name)}
                  </label>
                ))}
              </div>
            )}
            <div className="stack" style={{ gap: 6 }}>
              <span id="repo-link" style={{ fontSize: 13, fontWeight: 500 }}>GitHub repo link{usesLinks ? "" : " (optional)"}</span>
              {gitHubOf !== team?.id ? (
                // GitHub's answer can take a few seconds: no link to edit or check until it's known
                <div className="row soft small" style={{ gap: 8, minHeight: 38 }} role="status"><Spinner /> Checking GitHub…</div>
              ) : repoChoices.length === 1 ? (
                // from the GitHub connection: Disconnect to type another
                <input {...field("repo")} aria-labelledby="repo-link" value={links[0].replace("https://github.com/", "")} readOnly title={links[0]} />
              ) : repoChoices.length ? (
                <Select id="field-repo" labelledBy="repo-link" value={mine.repo} onChange={(value) => { setMine({ ...mine, repo: value }); clear("repo"); }} disabled={writing}
                  options={repoChoices.map((link) => ({ value: link, label: link.replace("https://github.com/", "") }))} />
              ) : (
                <input {...field("repo")} aria-labelledby="repo-link" value={mine.repo} onChange={(event) => { setMine({ ...mine, repo: event.target.value }); clear("repo"); }} placeholder="https://github.com/acme/app" disabled={writing} />
              )}
              {problem("repo")}
              {github?.available && (
                <span className="faint small">
                  {github.connected ? (
                    <>
                      {!links.length && <>{github.repos === null ? "GitHub didn't answer, so type the link for now." : "No repo connected yet."}<br /></>}
                      {/* GitHub's page for the repos ZeeNote's app reads, as Connect GitHub; it sends them back to /github, and on here */}
                      <button type="button" className="link" onClick={() => connectGitHub(github.install_url)} disabled={writing}>Change repos</button>
                      {" · "}
                      <button type="button" className="link" onClick={disconnectGitHub} disabled={writing}>Disconnect</button>
                      {github.settings_url && (
                        <>
                          {" · "}
                          <button type="button" className="link" onClick={() => removeGitHub(github.settings_url)} disabled={writing} title="Opens GitHub, where the account's owner can uninstall ZeeNote's app">Remove</button>
                        </>
                      )}
                    </>
                  ) : (
                    <>
                      {/* GitHub sends them back only after they install the app or save on Configure. sign in: for
                          someone whose organization's owner already installed it, which they can't configure */}
                      <button type="button" className="link" onClick={() => connectGitHub(github.install_url)} disabled={writing} title="On an account that already has the app, click Configure, then Save">Connect GitHub</button> to fill it in, or{" "}
                      <button type="button" className="link" onClick={() => connectGitHub(github.authorize_url)} disabled={writing} title="When your organization's owner already installed ZeeNote's app">sign in</button> if your company already has it.
                    </>
                  )}
                </span>
              )}
            </div>
            {usesGreeting && (
              <label>
                <span>Greeting</span>
                <textarea {...field("greeting")} rows={3} value={mine.greeting} onChange={(event) => { setMine({ ...mine, greeting: event.target.value }); clear("greeting"); }} placeholder="e.g. Good morning. Please confirm the daily report." disabled={writing} />
                {problem("greeting")}
              </label>
            )}
          </aside>
        </form>
      </main>
      <ToastMessage toast={toast} onClose={() => setToast(null)} />
    </>
  );
}
