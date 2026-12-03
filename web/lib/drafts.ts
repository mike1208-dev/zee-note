// Each person's draft on the Write page, for each team, kept in this browser so a reload or a closed tab loses nothing.
// Never sent to the server. A draft is only for the day it was made, and signing out removes every draft

const PREFIX = "zeenote-draft-";

export const today = () => new Date().toLocaleDateString("sv"); // YYYY-MM-DD in this computer's time zone

export const draftKey = (email: string, teamId: number) => `${PREFIX}${email}-${teamId}`;

type Saved<T> = { on: string; draft: T };
const memory = new Map<string, Saved<unknown>>(); // when the browser doesn't allow storage, as in a private window

export function loadDraft<T>(key: string): T | null {
  let saved = memory.get(key) as Saved<T> | undefined;
  try {
    const raw = localStorage.getItem(key);
    if (raw) saved = JSON.parse(raw); // with nothing stored, as when saving failed, the copy in memory stays
  } catch {}
  if (saved?.on === today()) return saved.draft;
  removeDraft(key); // an older day's draft
  return null;
}

export function saveDraft<T>(key: string, draft: T) {
  const saved = { on: today(), draft };
  memory.set(key, saved);
  try {
    localStorage.setItem(key, JSON.stringify(saved));
  } catch {}
}

export function removeDraft(key: string) {
  memory.delete(key);
  try {
    localStorage.removeItem(key);
  } catch {}
}

// At start-up: the drafts of earlier days, also of people who don't come back or whose sign-in ran out
export function removeOldDrafts() {
  try {
    for (const key of Object.keys(localStorage).filter((key) => key.startsWith(PREFIX))) {
      let on;
      try {
        on = JSON.parse(localStorage.getItem(key) ?? "null")?.on;
      } catch {}
      if (on !== today()) localStorage.removeItem(key);
    }
  } catch {}
}

export function removeAllDrafts() {
  memory.clear();
  try {
    Object.keys(localStorage).filter((key) => key.startsWith(PREFIX)).forEach((key) => localStorage.removeItem(key));
  } catch {}
}
