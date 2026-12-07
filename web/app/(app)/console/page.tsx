"use client";

import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { Icon } from "@/components/Icon";
import { PageHead } from "@/components/Shell";
import { Spinner } from "@/components/Spinner";
import { ToastMessage, useToast } from "@/components/Toast";
import { LinkBox, makeLink, type MadeLink } from "@/components/LinkBox";

// owner_ready: the owner has set a password, so a new link is for a forgotten one
type Company = { id: number; name: string; owner: string; owner_email: string | null; owner_ready: boolean; people: number; teams: number; reports: number; reports_today: number };
type NewCompany = { name: string; owner_name: string; owner_email: string };
const EMPTY: NewCompany = { name: "", owner_name: "", owner_email: "" };

// ZeeNote's own overview: every company, in numbers only, never a company's reports or notes
export default function ConsolePage() {
  const [companies, setCompanies] = useState<Company[] | null>(null);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState<NewCompany>(EMPTY);
  const [problems, setProblems] = useState<Partial<NewCompany>>({});
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState("");
  const [toast, setToast] = useToast(4000);
  const [link, setLink] = useState<MadeLink | null>(null);

  // throws when it fails, so adding a company only says it's done once the list shows it
  async function load() {
    setCompanies((await api<{ companies: Company[] }>("/console")).companies);
  }

  useEffect(() => {
    load().catch((e) => setError(e.message));
  }, []);

  async function add(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setProblems({});
    setFormError("");
    let created: { name: string };
    const owner = { email: form.owner_email.trim().toLowerCase(), name: form.owner_name.trim() };
    try {
      created = await api<{ name: string }>("/companies", { body: form });
    } catch (e) {
      // the API checks the fields, and says what's wrong with each
      const fields = e instanceof ApiError ? (e.fields as Partial<NewCompany>) : {};
      setProblems(fields);
      const first = (Object.keys(EMPTY) as (keyof NewCompany)[]).find((key) => fields[key]);
      if (first) document.getElementById(`new-${first}`)?.focus();
      else setFormError((e as Error).message);
      setBusy(false);
      return;
    }
    setForm(EMPTY);
    setAdding(false);
    setBusy(false);
    try {
      await load();
      // the owner's link at once, to send them. If it can't be made, the company is still added: the owner's
      // Sign-in link button makes it again
      const made = await makeLink(owner.email, owner.name).catch((e: Error) => e);
      if (made instanceof Error) {
        setToast({ text: `${created.name} is added, but ${owner.name}'s link couldn't be made: ${made.message} Use Sign-in link to try again.`, bad: true });
      } else {
        setLink(made);
        setToast({ text: `${created.name} is added. Send ${owner.name} the link to set their password.` });
      }
    } catch (e) {
      setError(`${created.name} is added, but the list couldn't be loaded again: ${(e as Error).message}`);
    }
  }

  const field = (key: keyof NewCompany, label: string, placeholder: string) => (
    <label>
      <span>{label}</span>
      <input id={`new-${key}`} value={form[key]} placeholder={placeholder} disabled={busy}
        onChange={(event) => { setForm({ ...form, [key]: event.target.value }); setProblems({ ...problems, [key]: undefined }); }}
        aria-invalid={Boolean(problems[key])} aria-describedby={problems[key] ? `new-${key}-problem` : undefined} />
      {problems[key] && <span id={`new-${key}-problem`} className="field-problem">{problems[key]}</span>}
    </label>
  );

  const [making, setMaking] = useState<number | null>(null); // the company whose owner's link is being made

  async function ownerLink(company: Company) {
    setMaking(company.id);
    try {
      setLink(await makeLink(company.owner_email!, company.owner));
    } catch (e) {
      setToast({ text: (e as Error).message, bad: true });
    } finally {
      setMaking(null);
    }
  }

  const total = (key: keyof Company) => (companies ?? []).reduce((sum, company) => sum + Number(company[key]), 0);
  return (
    <>
      <PageHead title="Overview" sub="Every company that uses ZeeNote. Staff see numbers, never a company's reports.">
        {!adding && (
          <button className="btn main" onClick={() => setAdding(true)}>
            <Icon name="building" size={14} /> Add company
          </button>
        )}
      </PageHead>
      <main className="content">
        {error && <p className="notice bad">{error}</p>}
        {!companies && !error && <div className="empty"><Spinner />Loading the companies…</div>}
        {adding && (
          <form className="card flush" onSubmit={add} noValidate>
            <div className="card-head">
              <div>
                <h2>Add a company</h2>
                <p className="soft small">You get a link for the owner to set their password. They then add teams and people in Settings.</p>
              </div>
            </div>
            <div className="card-body">
              {field("name", "Company name", "e.g. Northwind")}
              <div className="cols2">
                {field("owner_name", "Owner's name", "e.g. Nora")}
                {field("owner_email", "Owner's email", "e.g. nora@northwind.ai")}
              </div>
              {formError && <p className="notice bad row" role="alert" style={{ gap: 8 }}><Icon name="alert" size={15} /> {formError}</p>}
            </div>
            <div className="card-foot">
              <button type="button" className="btn ghost" onClick={() => { setAdding(false); setProblems({}); setFormError(""); }} disabled={busy}>
                Cancel
              </button>
              <button className="btn main" disabled={busy}>{busy ? "Adding…" : "Add company"}</button>
            </div>
          </form>
        )}
        {/* a new key for each link, so "Copied" never carries over to another owner's one */}
        {link && <LinkBox key={link.url} link={link} onClose={() => setLink(null)} />}
        {companies && (
          <>
            <div className="cols4">
              {([["Companies", companies.length], ["People", total("people")], ["Reports", total("reports")], ["Reports today", total("reports_today")]] as const).map(([label, value]) => (
                <div key={label} className="card">
                  <p className="soft small">{label}</p>
                  <p style={{ fontSize: 26, fontWeight: 600, letterSpacing: "-.01em" }}>{value}</p>
                </div>
              ))}
            </div>
            <div className="card flush scroll">
              <table className="companies">
                <thead>
                  <tr><th>Company</th><th>Owner</th><th>People</th><th>Teams</th><th>Reports</th><th>Today</th><th><span className="sr-only">Owner&apos;s link</span></th></tr>
                </thead>
                <tbody>
                  {companies.map((company) => (
                    <tr key={company.id}>
                      <td>
                        <span className="row" style={{ gap: 10 }}>
                          <span className="team-mark" aria-hidden="true">{company.name[0]}</span>
                          <b style={{ fontWeight: 500 }}>{company.name}</b>
                        </span>
                      </td>
                      <td>{company.owner || <span className="faint">None</span>}</td>
                      <td>{company.people}</td>
                      <td>{company.teams}</td>
                      <td>{company.reports}</td>
                      <td>{company.reports_today}</td>
                      <td>
                        {company.owner_email && (
                          <button className="btn ghost sm" onClick={() => ownerLink(company)} disabled={making !== null}
                            title={company.owner_ready ? "A link for the owner to set a new password, for a forgotten one" : "A link for the owner to set their password"}>
                            <Icon name="lock" size={13} /> {company.owner_ready ? "Reset link" : "Sign-in link"}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </main>
      <ToastMessage toast={toast} onClose={() => setToast(null)} />
    </>
  );
}
