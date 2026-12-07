"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, type TeamDay } from "@/lib/api";
import { dayOf, tasksOf } from "@/lib/reports";
import { useSession } from "@/lib/session";
import { Icon } from "@/components/Icon";
import { PageHead } from "@/components/Shell";
import { Spinner } from "@/components/Spinner";

// The team's reports for one day, for its managers and the company's owner, and who hasn't written one yet. The day is
// in the address (?day=2026-12-07), so the way back from a report comes to the same day
export default function TeamReportsPage() {
  return (
    <Suspense>
      <TeamReports />
    </Suspense>
  );
}

const longDay = (day: string) => new Date(`${day}T00:00`).toLocaleDateString("en-US", { weekday: "long", month: "long", day: "numeric" });
const DAY_BUTTONS = 10; // with the chosen day; the API sends the 14 newest days with reports (REPORT_DAYS in api/main.py)
const shortDay = (day: string) => new Date(`${day}T00:00`).toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });

function TeamReports() {
  const { me, team } = useSession();
  const router = useRouter();
  const asked = useSearchParams().get("day") ?? "";
  const today = dayOf(new Date());
  // a day that exists and isn't ahead, or today: 2026-02-30 would be read as March 2, so it must come back the same
  const day = /^\d{4}-\d{2}-\d{2}$/.test(asked) && dayOf(new Date(`${asked}T00:00`)) === asked && asked <= today ? asked : today;
  const [data, setData] = useState<TeamDay | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!team) return;
    let stale = false; // another team or day chosen before the reply came
    setData(null);
    setError("");
    api<TeamDay>(`/teams/${team.id}/reports?day=${day}`).then((found) => !stale && setData(found)).catch((e) => !stale && setError(e.message));
    return () => {
      stale = true;
    };
  }, [team, day]);

  const choose = (next: string) => next && router.replace(next === today ? "/team-reports" : `/team-reports?day=${next}`);
  // the chosen day is always among the days to pick, even without reports
  const recent = data ? [...new Set([today, ...data.days.map((item) => item.day)])].sort().reverse().slice(0, DAY_BUTTONS - 1) : [];
  const days = data ? [...new Set([...recent, day])].sort().reverse() : [];
  const count = (item: string) => data?.days.find((found) => found.day === item)?.reports ?? 0;

  if (!team) {
    return (
      <>
        <PageHead title="Team reports" />
        <main className="content">
          <div className="card empty">
            <span className="icon-ring"><Icon name="building" size={20} /></span>
            <b>No teams yet</b>
            {me.owner && <span className="small">Add your company&apos;s teams in <Link href="/settings">Settings</Link>.</span>}
          </div>
        </main>
      </>
    );
  }

  return (
    <>
      <PageHead title="Team reports" sub={<>{team.name} · {day === today ? "Today" : longDay(day)}</>}>
        <input type="date" aria-label="Day" value={day} max={today} onChange={(event) => choose(event.target.value)} />
      </PageHead>
      <main className="content" style={{ maxWidth: 880 }}>
        {data && (
          <nav className="day-chips" aria-label="Days with reports">
            {days.map((item) => (
              <button key={item} type="button" className="btn sm" aria-pressed={item === day} onClick={() => choose(item)}>
                {item === today ? "Today" : shortDay(item)}
                <span className="faint">{count(item)}</span>
              </button>
            ))}
          </nav>
        )}
        {error && <p className="notice bad">{error}</p>}
        {!data && !error && <div className="empty"><Spinner />Loading the team&apos;s reports…</div>}
        {data && (
          <>
            <section className="stack" style={{ gap: 8 }}>
              <h2 className="month">Reports · {data.reports.length}</h2>
              {data.reports.length === 0 ? (
                <div className="card empty">
                  <span className="icon-ring"><Icon name="reports" size={20} /></span>
                  <b>No reports for this day yet</b>
                  <span className="small">A report shows here once its writer copies it for Slack.</span>
                </div>
              ) : (
                <ul className="card flush report-list">
                  {data.reports.map((row) => (
                    <li key={row.id}>
                      <Link href={`/team-reports/view?id=${row.id}`}>
                        <span className="avatar lg" aria-hidden="true">{row.name[0]}</span>
                        <span style={{ minWidth: 0 }}>
                          <span className="row" style={{ gap: 8 }}>
                            <b style={{ fontWeight: 500 }}>{row.name}</b>
                            <span className="faint small">
                              {new Date(`${row.created_at.replace(" ", "T")}Z`).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}
                            </span>
                          </span>
                          <span className="snippet" style={{ display: "block" }}>{tasksOf(row.text)}</span>
                        </span>
                        <span className="faint"><Icon name="next" /></span>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </section>
            <section className="stack" style={{ gap: 8 }}>
              <h2 className="month">No report yet · {data.missing.length}</h2>
              {data.missing.length === 0 ? (
                <p className="notice ok row" style={{ gap: 8 }}><Icon name="check" size={15} /> Everyone in the {team.name} has a report for this day.</p>
              ) : (
                <ul className="people">
                  {data.missing.map((person) => (
                    <li key={person.email}>
                      <span className="avatar" aria-hidden="true">{person.name[0]}</span>
                      <span className="grow">
                        <b>{person.name}</b>
                        <span className="faint small">{person.email}</span>
                      </span>
                      <span className={`tag ${person.role === "Manager" ? "" : "off"}`}>{person.role}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          </>
        )}
      </main>
    </>
  );
}
