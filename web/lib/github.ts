// Connecting a person's GitHub in a team, from Write report (api: where the way back saves it; back: the page to
// return to). It starts with GitHub's sign-in: if the app is installed where they can see it, that's all. If not, they go on to install it, and GitHub sends them back again. Kept while
// they're on GitHub, to know on their way back (/github) which team it was, and that they started it here: a link
// from someone else has no such note. installation: the account they chose, when the app is on several
export const PENDING = "zeenote-github";
export type Pending = { team: number; state: string; authorize: string; install: string; api: string; back: string; installation?: number };
export const BACK_TO: Record<string, string> = { "/write": "Write report" };

// Opens GitHub's page, with a new state that the way back must bring
export function goToGitHub(page: string, pending: Omit<Pending, "state">) {
  const state = crypto.randomUUID();
  sessionStorage.setItem(PENDING, JSON.stringify({ ...pending, state }));
  const url = new URL(page); // GitHub's own page, not one of ours
  url.searchParams.set("state", state);
  window.location.assign(url);
}

export function repoLink(repo: string) {
  return `https://github.com/${repo}`;
}
