"use client";

import { useState } from "react";
import type { Ask } from "@/lib/api";
import { Icon } from "@/components/Icon";
import { Select } from "@/components/Select";

const rowsOf = (ask: Ask) => (ask.items.length ? ask.items : [""]);

// A status is picked, so it's always a word the checker knows
const CHOICES: Record<string, string[]> = {
  "What is the status (Done or In progress)?": ["Done", "In progress"],
  "What is the status of the PR (for example Merged or In review)?": ["Merged", "In review", "Draft", "Open", "Closed"],
};

// Their answers go to the API on their own (titles, done_statuses), and code gives each to its task: as lines of the
// notes, the AI could put one on another task or make it a note of its own
const TITLE = "What is the title of:";
const STATUS = "What is the status (Done or In progress)?";

// Why an answer can't be a title, or "" when it can (as title_problem in checker/writer.py)
export function titleProblem(title: string): string {
  const text = title.trim();
  if (!/[\p{L}]/u.test(text)) return "Write the title in words, not only a number.";
  if (/[?？]$/.test(text) || /^(?:what|how|why|which|who|where|when)\s+(?:is|are|was|were|do|does|did|can|should)\s+(?:the|this|that|it|its|i|you|we)\b/i.test(text)) return "Write the title itself, not a question.";
  return "";
}

const problemOf = (ask: Ask, answer: string | undefined) => (ask.ask === TITLE && answer?.trim() ? titleProblem(answer) : "");

// The answers written as notes, "item: answer". An empty box is skipped, and so are the titles, the statuses and the
// rules' hints
export function answersAsNotes(asks: Ask[], answers: Record<string, string>): string[] {
  return asks.flatMap((ask, i) =>
    ask.hint || ask.ask === TITLE || ask.ask === STATUS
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

// Each item of a question has its own box. A failed rule is a hint, with nothing to answer: it shows what the report
// still lacks. "open" is what the written report still asks, or null before it's written
export function Questions({ asks, answers, onAnswer, open, disabled, writing, onWrite, onStop }: {
  asks: Ask[];
  answers: Record<string, string>;
  onAnswer: (key: string, value: string) => void;
  open: Ask[] | null;
  disabled: boolean;
  writing: boolean;
  onWrite: () => void;
  onStop: () => void; // while writing, the button stops it
}) {
  const [shown, setShown] = useState(false); // a title's problem shows under its box once Write report was clicked
  const answered = (ask: Ask, i: number, j: number) => Boolean(answers[`${i}-${j}`]?.trim()) && !problemOf(ask, answers[`${i}-${j}`]);
  const solved = (ask: Ask, item: string) => open !== null && !open.some((other) => other.ask === ask.ask && (!item || other.items.includes(item)));
  const questions = asks.filter((ask) => !ask.hint);
  const hints = asks.filter((ask) => ask.hint && !ask.skipped);
  const skipped = asks.filter((ask) => ask.skipped);
  const count = questions.reduce((sum, ask) => sum + rowsOf(ask).length, 0);
  // nothing to ask is a step of its own too: Write report shows the report, so each button does one thing
  const done = count === 0 || (open !== null && open.every((ask) => ask.hint));

  // A title that can't be one stops the writing, with the cursor in its box
  function write() {
    const wrong = asks.flatMap((ask, i) => rowsOf(ask).map((_, j) => (problemOf(ask, answers[`${i}-${j}`]) ? `${i}-${j}` : ""))).find(Boolean);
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
              {count === 0 ? "Your notes have everything the report needs. Click Write report to see it." : "Leave one empty to skip it. Changed your notes? Click Check notes again."}
            </p>
          </div>
        </div>
        {done && <span className="tag ok"><Icon name="check" size={12} /> {count === 0 ? "Nothing missing" : "All answered"}</span>}
      </div>
      {/* the part of the notes first, then the question about it; not a label, so a click on the words opens nothing.
          Many questions scroll inside the card, so Write report stays in reach */}
      <div className="question-list" tabIndex={-1}>
        {asks.map((ask, i) =>
          ask.hint ? null : rowsOf(ask).map((item, j) => {
            const key = `${i}-${j}`;
            const problem = problemOf(ask, answers[key]);
            return (
              <div key={key} className="question">
                {item && <span className="from">{item}</span>}
                <span id={`ask-${key}`} className="ask">
                  {ask.ask}
                  {(answered(ask, i, j) || solved(ask, item)) && <span className="solved" aria-label="Answered"><Icon name="check" size={14} /></span>}
                </span>
                {CHOICES[ask.ask] ? (
                  <Select labelledBy={`ask-${key}`} value={answers[key] ?? ""} onChange={(value) => onAnswer(key, value)} disabled={disabled}
                    options={[{ value: "", label: "Skip" }, ...CHOICES[ask.ask].map((choice) => ({ value: choice, label: choice }))]} />
                ) : (
                  <input id={`answer-${key}`} aria-labelledby={`ask-${key}`} value={answers[key] ?? ""} disabled={disabled}
                    aria-invalid={Boolean(problem && shown)} aria-describedby={problem && shown ? `problem-${key}` : undefined}
                    onChange={(event) => onAnswer(key, event.target.value)}
                    onKeyDown={(event) => event.key === "Enter" && event.preventDefault()} /* Enter would check the notes again */ />
                )}
                {problem && shown && <span id={`problem-${key}`} className="field-problem">{problem}</span>}
              </div>
            );
          }),
        )}
        {hints.length > 0 && (
          <div className="question hints">
            <span className="ask">The rules the draft doesn&apos;t pass yet</span>
            <p className="soft small">Nothing to answer here: the report shows them too, and Edit lets you fix them after it&apos;s written.</p>
            <ul className="hint-list">
              {hints.map((ask) => (
                <li key={ask.ask}><Icon name="alert" size={13} /> {ask.ask}</li>
              ))}
            </ul>
          </div>
        )}
        {/* rules that couldn't be checked, such as the AI's ones with it off: they didn't fail */}
        {skipped.length > 0 && (
          <div className="question hints">
            <span className="ask">Not checked</span>
            <ul className="hint-list">
              {skipped.map((ask) => (
                <li key={ask.ask}><Icon name="eye" size={13} /> {ask.ask}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
      <div className="card-foot">
        <span className="faint small">{count === 0 ? "Nothing to answer." : "Your answers are added to your notes."}</span>
        {writing ? (
          <button type="button" className="btn" onClick={onStop}>
            <span className="spinner sm" aria-hidden="true" /> Writing… Stop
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
