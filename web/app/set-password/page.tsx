"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { api, ApiError, setToken } from "@/lib/api";
import { Icon } from "@/components/Icon";
import { Spinner } from "@/components/Spinner";

// /set-password#token=…: the one-time link the owner sends to someone new, or after a forgotten password. The API
// keeps only a hash of the token, and the link works once. After the #, the token stays in the browser: it isn't sent
// to Cloudflare with the page, nor kept in its logs
export default function SetPasswordPage() {
  return (
    <Suspense>
      <SetPassword />
    </Suspense>
  );
}

type Whose = { email: string; name: string; new: boolean };
const SHORTEST = 10; // as in api/passwords.py, which checks it again

function SetPassword() {
  const [token, setTokenFromLink] = useState<string | null>(null); // null until the page has read its own address
  const router = useRouter();
  const [whose, setWhose] = useState<Whose | null>(null);
  const [linkError, setLinkError] = useState("");
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [shown, setShown] = useState(false);
  const [problems, setProblems] = useState<{ password?: string; again?: string }>({});
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setTokenFromLink(new URLSearchParams(window.location.hash.slice(1)).get("token") ?? "");
  }, []);

  useEffect(() => {
    if (token === null) return;
    let stale = false;
    (token ? api<Whose>("/links/check", { body: { token } }) : Promise.reject(new Error("This link isn't complete. Copy the whole link and open it again.")))
      .then((data) => !stale && setWhose(data))
      .catch((e) => !stale && setLinkError(e.message));
    return () => {
      stale = true;
    };
  }, [token]);

  function fieldsOk(): boolean {
    const found = {
      password: password.length < SHORTEST ? `Use ${SHORTEST} characters or more.` : undefined,
      again: !again ? "Write the password again." : again !== password ? "The two passwords are different." : undefined,
    };
    setProblems(found);
    const first = found.password ? "password" : found.again ? "again" : "";
    if (first) document.getElementById(`new-${first}`)?.focus();
    return !first;
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    if (!fieldsOk()) return;
    setBusy(true);
    try {
      const { token: session } = await api<{ token: string }>("/password", { body: { token, password } });
      setToken(session);
      router.replace("/write");
    } catch (e) {
      const field = e instanceof ApiError ? e.fields.password : undefined;
      if (field) {
        setProblems({ password: field });
        document.getElementById("new-password")?.focus();
      } else if (e instanceof ApiError && e.status === 404) setLinkError(e.message); // used in another tab, or ran out meanwhile
      else setError((e as Error).message);
      setBusy(false);
    }
  }

  const input = (key: "password" | "again", label: string, value: string, change: (value: string) => void) => (
    <label>
      {label}
      <input id={`new-${key}`} type={shown ? "text" : "password"} value={value} autoComplete="new-password" disabled={busy}
        onChange={(event) => { change(event.target.value); setProblems({ ...problems, [key]: undefined }); }}
        aria-invalid={Boolean(problems[key])} aria-describedby={problems[key] ? `new-${key}-problem` : key === "password" ? "new-password-rule" : undefined} />
      {problems[key] ? <span id={`new-${key}-problem`} className="field-problem">{problems[key]}</span>
        : key === "password" && <span id="new-password-rule" className="faint small" style={{ fontWeight: 400 }}>{SHORTEST} characters or more, without common words such as password or 123456.</span>}
    </label>
  );

  return (
    <div className="center">
      <div className="stack" style={{ width: "min(100%, 420px)" }}>
        <div className="brand" style={{ justifyContent: "center", fontSize: 24 }}>
          <img src="/zeenote-mark.png" alt="" /> ZeeNote
        </div>
        {linkError ? (
          <div className="card stack">
            <h1>This link doesn&apos;t work</h1>
            <p className="notice bad row" role="alert" style={{ gap: 8 }}><Icon name="alert" size={15} /> {linkError}</p>
            <Link href="/login" className="btn">Go to sign in</Link>
          </div>
        ) : !whose ? (
          <div className="card empty"><Spinner />Checking the link…</div>
        ) : (
          <form className="card stack" onSubmit={submit} noValidate>
            <div>
              <h1>{whose.new ? `Welcome, ${whose.name}` : "Set a new password"}</h1>
              <p className="soft small">
                {whose.new ? "Set your password to start using ZeeNote." : "Your old password works until you set this one."} You sign in with <b>{whose.email}</b>.
              </p>
            </div>
            {/* the email, for the browser's password manager to keep with the new password */}
            <input type="email" value={whose.email} autoComplete="username" readOnly hidden />
            {input("password", "New password", password, setPassword)}
            {input("again", "Again", again, setAgain)}
            <label className="row" style={{ gap: 8, fontWeight: 400 }}>
              <input type="checkbox" checked={shown} onChange={(event) => setShown(event.target.checked)} /> Show the passwords
            </label>
            {error && <p className="notice bad row" role="alert" style={{ gap: 8 }}><Icon name="alert" size={15} /> {error}</p>}
            <button className="btn main" disabled={busy}>{busy ? "Saving…" : "Set password and sign in"}</button>
          </form>
        )}
      </div>
    </div>
  );
}
