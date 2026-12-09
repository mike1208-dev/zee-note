"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { api, type ReportRow } from "@/lib/api";
import { tasksOf } from "@/lib/reports";
import { useSession } from "@/lib/session";
import { Icon } from "@/components/Icon";
import { PageHead } from "@/components/Shell";
import { Spinner } from "@/components/Spinner";

const dateOf = (day: string) => new Date(`${day}T00:00`);
const PAGE = 30; // reports loaded at a time: the page stays quick however many there are

export default function ReportsPage() {
  const { team, teams } = useSession();
  // the reports loaded, with the team they're for: another team's list isn't shown while the new one loads
  const [list, setList] = useState<{ of: number | undefined; rows: ReportRow[] } | null>(null);
  const [more, setMore] = useState(false); // older reports are left to load
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  // with several teams, the list shows the team chosen in the menu, and the reports of teams the person has left
  const forTeam = teams.length > 1 ? team?.id : undefined;

  // the team on screen now: a reply for a team that's no longer chosen is dropped, so it never shows under another team
  const teamNow = useRef(forTeam);
  useEffect(() => {
    teamNow.current = forTeam;
  }, [forTeam]);

  // one more than a page, to know whether there are older ones without asking again
  const load = (before?: number) =>
    api<ReportRow[]>(`/reports?limit=${PAGE + 1}${before ? `&before=${before}` : ""}${forTeam ? `&team_id=${forTeam}` : ""}`);

  useEffect(() => {
    let stale = false; // another team chosen before the reply came
    load()
      .then((page) => {
        if (stale) return;
        setList({ of: forTeam, rows: page.slice(0, PAGE) });
        setMore(page.length > PAGE);
        setError("");
      })
      .catch((e) => !stale && setError(e.message));
    return () => {
      stale = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- load only changes with the team
  }, [forTeam]);

  async function older() {
    const of = forTeam;
    setLoading(true);
    try {
      const page = await load(rows!.at(-1)!.id);
      if (teamNow.current !== of) return; // another team was chosen while it loaded: its own list is shown
      setList((now) => (now && now.of === of ? { of, rows: [...now.rows, ...page.slice(0, PAGE)] } : now));
      setMore(page.length > PAGE);
    } catch (e) {
      if (teamNow.current === of) setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  const rows = list && list.of === forTeam ? list.rows : null;
  const shown = rows ?? [];
  const months = [...new Set(shown.map((row) => dateOf(row.day).toLocaleDateString("en-US", { month: "long", year: "numeric" })))];

  return (
    <>
      <PageHead title="My reports" sub={<>{teams.length > 1 && team ? `${team.name} · ` : ""}Every report you saved, newest first.</>}>
        <Link href="/write" className="btn main">
          <Icon name="write" size={14} /> Write report
        </Link>
      </PageHead>
      <main className="content" style={{ maxWidth: 880 }}>
        {error && <p className="notice bad">{error}</p>}
        {rows === null && !error && <div className="empty"><Spinner />Loading your reports…</div>}
        {rows !== null && shown.length === 0 && (
          <div className="card empty">
            <span className="icon-ring"><Icon name="reports" size={20} /></span>
            <b>No reports yet</b>
            <span className="small">Reports you save are kept here.</span>
            <Link href="/write" className="btn main" style={{ marginTop: 10 }}>Write your first report</Link>
          </div>
        )}
        {months.map((month) => (
          <section key={month} className="stack" style={{ gap: 8 }}>
            <h2 className="month">{month}</h2>
            <ul className="card flush report-list">
              {shown.filter((row) => dateOf(row.day).toLocaleDateString("en-US", { month: "long", year: "numeric" }) === month).map((row) => {
                const date = dateOf(row.day);
                return (
                  <li key={row.id}>
                    <Link href={`/reports/view?id=${row.id}`}>
                      <span className="date-tile" aria-hidden="true">
                        <small>{date.toLocaleDateString("en-US", { month: "short" })}</small>
                        <b>{date.getDate()}</b>
                      </span>
                      <span style={{ minWidth: 0 }}>
                        <span className="row" style={{ gap: 8 }}>
                          <b style={{ fontWeight: 500 }}>{date.toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" })}</b>
                          {(teams.length > 1 || row.team_id !== team?.id) && <span className="tag off">{row.team}</span>}
                        </span>
                        <span className="snippet" style={{ display: "block" }}>{tasksOf(row.text)}</span>
                      </span>
                      <span className="faint"><Icon name="next" /></span>
                    </Link>
                  </li>
                );
              })}
            </ul>
          </section>
        ))}
        {rows !== null && more && (
          <div style={{ textAlign: "center", marginTop: 16 }}>
            <button type="button" className="btn" onClick={older} disabled={loading}>
              {loading ? "Loading…" : "Show older reports"}
            </button>
          </div>
        )}
      </main>
    </>
  );
}
