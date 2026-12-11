"use client";

import { useState } from "react";
import type { Ask } from "@/lib/api";
import { Icon } from "@/components/Icon";
import { Select } from "@/components/Select";
import { Spinner } from "@/components/Spinner";

const rowsOf = (ask: Ask) => (ask.items.length ? ask.items : [""]);

// What to write in a box, shown in it until something is written
const HINTS: Record<string, string> = {
  "Which issue is this for?": "The issue number, such as 125. Tick Skip if there's none",
  "Which issue is this PR for?": "The issue number, such as 125",
  "What exactly was done, or will be done?": "Such as: Add email notifications for new orders",
  "What is the title of:": "Such as: Fix the login redirect",
  "This PR is under another issue in your notes. Which issue is it for?": "The issue number, such as 125",
  "Is this right? It isn't clearly in your notes:": "What you really did. Tick Skip if it's right",
  "Your notes say both that this is finished and that it isn't. Which is right?": "Done or In progress",
  "Which task is this status for? It matches none in the report:": "The task or its issue, such as issue 95",
  "Write this in English:": "The same words in English",
  "This looks like older work, so it isn't in the report. Should it be?": "Yes to add it. Tick Skip if not",
  "These plans are for later, so they aren't in the report. Should they be?": "Yes to add them. Tick Skip if not",
  "These remarks were left out of the report:": "Anything to add? Tick Skip if not",
  "This part of your notes may be missing in the report:": "How it should read in the report. Tick Skip if it's fine",
  "A reader who isn't technical may not know:": "A short meaning, such as: QA = testing before release",
};

// The hint for a question without its own: "Which one is right?" questions name both sides, so the answer is one of them
function hintOf(ask: string) {
  return HINTS[ask] ?? (/Which one is right\?$/.test(ask) ? "The right one, as it should be in the report" : "Type your answer, or tick Skip");
}

// A status is picked, so it's always a word the checker knows
const CHOICES: Record<string, string[]> = {
  "What is the status (Done or In progress)?": ["Done", "In progress"],
  "What is the status of the PR (for example Merged or In review)?": ["Merged", "Approved", "In review", "Draft", "Open", "Closed"],
  "Is this a plan, or is it done already?": ["Done already", "A plan for today"],
  "Is this a blocker?": ["Yes", "No"],
  "Your notes say this PR is merged, but GitHub says it isn't. Which is right?": ["Merged", "Not merged yet"],
  "This is finished on GitHub already. Is it still a plan for today?": ["Still a plan for today", "Done already"],
};

// Their answers go to the API on their own (titles, done_statuses), and code gives each to its task: as lines of the
// notes, the AI could put one on another task or make it a note of its own
const TITLE = "What is the title of:";
const STATUS = "What is the status (Done or In progress)?";
// the same for a vague task's clearer words, and the issue or PR of a task
export const BY_ITEM = {
  exact: "What exactly was done, or will be done?",
  issues: ["Which issue is this PR for?", "Which issue is this for?", "This PR is under another issue in your notes. Which issue is it for?"],
  days: ["Is this a plan, or is it done already?", "This is finished on GitHub already. Is it still a plan for today?"],
  blockers: "Is this a blocker?",
  // what GitHub says against the notes: answered, they aren't asked again
  prStatuses: "Your notes say this PR is merged, but GitHub says it isn't. Which is right?",
} as const;
const OWN_WAY = new Set<string>([TITLE, STATUS, ...Object.values(BY_ITEM).flat()]);

// Why an answer can't be a title, or "" when it can (as title_problem in checker/writer.py)
export function titleProblem(title: string): string {
  const text = title.trim();
  if (!/[\p{L}]/u.test(text)) return "Write the title in words, not only a number.";
  if (/[?？]$/.test(text) || /^(?:what|how|why|which|who|where|when)\s+(?:is|are|was|were|do|does|did|can|should)\s+(?:the|this|that|it|its|i|you|we)\b/i.test(text)) return "Write the title itself, not a question.";
  return "";
}

// a clearer task goes in the report as its words, so it's checked as a title is (as in checker/writer.py)
const problemOf = (ask: Ask, answer: string | undefined) => ((ask.ask === TITLE || ask.ask === BY_ITEM.exact) && answer?.trim() ? titleProblem(answer) : "");

// The answers written as notes, "item: answer". An empty box is skipped, and so are the answers that go on their own
// (titles, statuses, BY_ITEM) and the rules' hints
export function answersAsNotes(asks: Ask[], answers: Record<string, string>): string[] {
  return asks.flatMap((ask, i) =>
    ask.hint || ask.notice || OWN_WAY.has(ask.ask)
      ? []
      : rowsOf(ask).flatMap((item, j) => {
          const answer = answers[`${i}-${j}`]?.trim();
          return answer ? [item ? `${item}: ${answer}` : answer] : [];
        }),
  );
}

// The answers to "What is the status (Done or In progress)?", by their item: the task, or "issue-96"
export function doneStatusesOf(asks: Ask[], answers: Record<string, string>): Record<string, string> {
  return Object.fromEntries(
    asks.flatMap((ask, i) =>
      ask.ask !== STATUS ? [] : ask.items.flatMap((item, j) => {
        const answer = answers[`${i}-${j}`]?.trim();
        return answer ? [[item, answer]] : [];
      }),
    ),
  );
}

// The answers to one or more of the BY_ITEM questions, by their item, such as { "PR #140": "131" }
export function answersTo(questions: string | readonly string[], asks: Ask[], answers: Record<string, string>): Record<string, string> {
  const wanted = typeof questions === "string" ? [questions] : questions;
  return Object.fromEntries(
    asks.flatMap((ask, i) =>
      !wanted.includes(ask.ask) ? [] : ask.items.flatMap((item, j) => {
        const answer = answers[`${i}-${j}`]?.trim();
        return answer ? [[item, answer]] : [];
      }),
    ),
  );
}

// The answers to "What is the title of", by their item ("issue-96"). One that can't be a title is left out
export function titlesOf(asks: Ask[], answers: Record<string, string>): Record<string, string> {
  return Object.fromEntries(
    asks.flatMap((ask, i) =>
      ask.ask !== TITLE ? [] : ask.items.flatMap((item, j) => {
        const answer = answers[`${i}-${j}`]?.trim();
        return answer && !titleProblem(answer) ? [[item, answer]] : [];
      }),
    ),
  );
}

// A question's item the person chose to skip: kept by its words, so it stays skipped when the notes are checked again
export const skipId = (ask: Ask, item: string) => `${ask.ask}\n${item}`;

// The answers without the skipped items: what's in a skipped box is never sent
export function withoutSkipped(asks: Ask[], answers: Record<string, string>, skips: Record<string, boolean>): Record<string, string> {
  return Object.fromEntries(Object.entries(answers).filter(([key]) => {
    const [i, j] = key.split("-").map(Number);
    const ask = asks[i];
    return !ask || !skips[skipId(ask, rowsOf(ask)[j] ?? "")];
  }));
}

// Each item of a question has its own box. A failed rule is a hint, with nothing to answer: it shows what the report
// still lacks. "open" is what the written report still asks, or null before it's written
export function Questions({ asks, answers, onAnswer, skips, onSkip, open, disabled, writing, waiting, onWrite, onStop }: {
  asks: Ask[];
  answers: Record<string, string>;
  onAnswer: (key: string, value: string) => void;
  skips: Record<string, boolean>; // the items skipped on purpose (skipId): handled, and not shown again as open points
  onSkip: (id: string, skipped: boolean) => void;
  open: Ask[] | null;
  disabled: boolean;
  writing: boolean;
  onWrite: () => void;
  onStop: () => void; // while writing, the button stops it
  waiting: boolean; // the notes are being checked: it shows over the questions, which are about to change
}) {
  const [shown, setShown] = useState(false); // a title's problem shows under its box once Write report was clicked
  const answered = (ask: Ask, i: number, j: number) => Boolean(answers[`${i}-${j}`]?.trim()) && !problemOf(ask, answers[`${i}-${j}`]);
  const solved = (ask: Ask, item: string) => open !== null && !open.some((other) => other.ask === ask.ask && (!item || other.items.includes(item)));
  const questions = asks.filter((ask) => !ask.hint && !ask.notice);
  const notices = asks.filter((ask) => ask.notice);
  const count = questions.reduce((sum, ask) => sum + rowsOf(ask).length, 0);
  const skipped = (ask: Ask, item: string) => Boolean(skips[skipId(ask, item)]);
  // nothing to ask is a step of its own too: Write report shows the report, so each button does one thing. Every item
  // answered or skipped is done too. Once the report is written, only what it no longer asks is answered: the checker may
  // not take an answer, such as an issue with no number
  const handled = asks.every((ask, i) => ask.hint || ask.notice || rowsOf(ask).every((item, j) => skipped(ask, item) || (open === null ? answered(ask, i, j) : solved(ask, item))));
  const done = count === 0 || handled || (open !== null && open.every((ask) => ask.hint || ask.notice || rowsOf(ask).every((item) => skipped(ask, item))));

  // A title that can't be one stops the writing, with the cursor in its box
  function write() {
    const wrong = asks.flatMap((ask, i) => rowsOf(ask).map((item, j) => (!skipped(ask, item) && problemOf(ask, answers[`${i}-${j}`]) ? `${i}-${j}` : ""))).find(Boolean);
    if (wrong) {
      setShown(true);
      document.getElementById(`answer-${wrong}`)?.focus();
      return;
    }
    onWrite();
  }

  return (
    <section id="questions" className={`card flush questions ${done ? "done" : ""}`} aria-live="polite">
      <div className="card-head">
        <div className="title-row">
          <span className="badge-num">2</span>
          <div>
            <h2>{count === 0 ? "No questions" : count === 1 ? "1 question" : `${count} questions`}</h2>
            <p className="soft small">
              {count === 0 ? "Your notes have everything the report needs. Click Write report to see it." : "Tick Skip for one you don't need. Changed your notes? Click Check notes again."}
            </p>
          </div>
        </div>
        {done && <span className="tag ok"><Icon name="check" size={12} /> {count === 0 ? "Nothing missing" : "All done"}</span>}
      </div>
      {/* the part of the notes first, then the question about it; not a label, so a click on the words opens nothing.
          Many questions scroll inside the card, so Write report stays in reach */}
      <div className="question-body">
      {waiting && (
        <div className="question-wait" role="status">
          <Spinner />
          <b>Checking your notes…</b>
        </div>
      )}
      <div className="question-list" tabIndex={-1}>
        {/* a warning, such as a long day in the settings, is said first, with nothing to answer */}
        {notices.map((ask) => (
          <div key={ask.ask} className="question">
            <span className="notice row" style={{ gap: 8 }}><Icon name="alert" size={14} /> {ask.ask}</span>
          </div>
        ))}
        {asks.map((ask, i) =>
          ask.hint || ask.notice ? null : rowsOf(ask).map((item, j) => {
            const key = `${i}-${j}`;
            const off = skipped(ask, item);
            const problem = off ? "" : problemOf(ask, answers[key]);
            return (
              <div key={key} className={`question ${off ? "skipped" : ""}`}>
                {item && <span className="from">{item}</span>}
                <span className="ask-row">
                  <span id={`ask-${key}`} className="ask">
                    {ask.ask}
                    {!off && (answered(ask, i, j) || solved(ask, item)) && <span className="solved" aria-label="Answered"><Icon name="check" size={14} /></span>}
                  </span>
                  {/* not needed: handled without an answer, and not shown again as a point still open */}
                  <label className="skip">
                    <input type="checkbox" checked={off} disabled={disabled} aria-label={`Skip: ${ask.ask}${item ? ` ${item}` : ""}`} onChange={(event) => onSkip(skipId(ask, item), event.target.checked)} /> Skip
                  </label>
                </span>
                {CHOICES[ask.ask] ? (
                  <Select labelledBy={`ask-${key}`} value={off ? "" : answers[key] ?? ""} onChange={(value) => onAnswer(key, value)} disabled={disabled || off}
                    options={[{ value: "", label: "Choose…" }, ...CHOICES[ask.ask].map((choice) => ({ value: choice, label: choice }))]} />
                ) : (
                  <input id={`answer-${key}`} aria-labelledby={`ask-${key}`} value={off ? "" : answers[key] ?? ""} disabled={disabled || off} placeholder={off ? "Skipped" : hintOf(ask.ask)}
                    aria-invalid={Boolean(problem && shown)} aria-describedby={problem && shown ? `problem-${key}` : undefined}
                    onChange={(event) => onAnswer(key, event.target.value)}
                    onKeyDown={(event) => event.key === "Enter" && event.preventDefault()} /* Enter would check the notes again */ />
                )}
                {problem && shown && <span id={`problem-${key}`} className="field-problem">{problem}</span>}
              </div>
            );
          }),
        )}
        {/* the rules' hints aren't listed here: they're questions to nobody. The report shows them, as points still open
            and in its rule list, where Edit can fix them */}
      </div>
      </div>
      <div className="card-foot">
        <span className="faint small">{count === 0 ? "Nothing to answer." : "Your answers are added to your notes."}</span>
        {writing ? (
          <button type="button" className="btn" onClick={onStop}>
            <Icon name="stop" size={12} /> Stop
          </button>
        ) : (
          <button type="button" className="btn main" onClick={write} disabled={disabled}>
            Write report <Icon name="arrow" size={14} />
          </button>
        )}
      </div>
    </section>
  );
}
