# Deploying ZeeNote

The database is on **Supabase** and the API on **Render**, both in Singapore. The web app is plain files on
**Cloudflare Pages**, and the browser calls the API itself:

```
browser ──► Cloudflare Pages (web/out: the pages)
   └──────► Render (api/, render.yaml) ──► Supabase (Postgres)
```

## Steps

1. **Database:** a Supabase project in Southeast Asia (Singapore), with the Data API off. Copy **Connect → Session
   pooler** with the database password: the direct address needs IPv6, and the transaction pooler doesn't keep
   prepared statements. The API makes the tables when it first starts.
2. **API:** Render → **New → Blueprint** → this repository. `render.yaml` sets a web service in Singapore that runs
   `develop`. Fill in the secrets Render asks for: `DATABASE_URL` (step 1), `ZEENOTE_PASSWORD`, `ZEENOTE_ADMIN_PASSWORD`,
   `GROQ_API_KEY`, and `ZEENOTE_WEB_ORIGINS` (step 3). `https://<service>.onrender.com/api/health` answers
   `{"ok": true}` when it reaches the database.
3. **Web app:** Cloudflare → **Workers & Pages → Create → Pages → Connect to Git** → this repository:
   - Framework preset: **None**. Build command: `npm run build`. Build output: `out`. Root directory: `web`.
   - Variable: `NEXT_PUBLIC_API_URL=https://<service>.onrender.com`, the API of step 2.
   - Production branch: `main`. Each other branch and pull request gets a preview address of its own.
4. **Let the web app call the API:** on Render, set `ZEENOTE_WEB_ORIGINS` to the Pages addresses, such as
   `https://zeenote.pages.dev,https://*.zeenote.pages.dev` (the second for the previews), and save. Then sign in on the
   Pages address.

5. **GitHub App (optional):** with it, Write report takes the titles and states of PRs and issues from GitHub, so it
   asks fewer questions. On GitHub → **Settings → Developer settings → GitHub Apps → New GitHub App**:
   - Homepage URL: the Pages address. **Redirect URI:** `https://<pages address>/github` first, since GitHub sends people
     back to the first one, and `http://localhost:3000/github` after it to try it on this computer. Tick **Request user
     authorization (OAuth) during installation**.
   - Webhook: untick **Active**. ZeeNote asks GitHub when it writes a report; it needs no events.
   - Repository permissions, all **Read-only**: **Metadata**, **Issues**, **Pull requests**. Nothing else.
   - Where it can be installed: **Any account**, so other accounts and organizations can install it. An app made for
     **Only on this account** can be changed later under **Advanced → Make public**.
   - After creating it: note the **App ID**, the **Client ID** and the app's short name in its public link
     (`github.com/apps/<slug>`); **Generate a new client secret** and **Generate a private key** (a `.pem` file).
   - On Render, set `GITHUB_APP_ID`, `GITHUB_APP_SLUG`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_CLIENT_SECRET`, and
     `GITHUB_APP_PRIVATE_KEY`: the `.pem` file's text, with its line breaks as `\n`. Never commit the key.
   - Each person then clicks **Connect GitHub** under **GitHub repo link** on Write report. GitHub asks where to install
     the app and which repos it reads; on an account that already has it, they click **Configure**, choose the repos and
     click **Save**, as GitHub only sends them back after a save. Their link is then filled in from those repos, and
     their reports look up PRs and issues with it. In an organization, only an owner can install the app; when an owner
     already did, anyone else clicks **sign in** next to Connect GitHub instead, which connects them to the repos they
     can open there. **Change repos** opens GitHub's page again, **Disconnect** goes back to typing the link, and
     **Remove** opens GitHub's page of the install, where the account's owner can uninstall the app. Once it's
     uninstalled, the connections to it show as not connected, to connect again.
6. **Alerts:** so a problem is seen before the team reports it.
   - **Errors in the API → Sentry** (free plan): sentry.io → create a project, platform **FastAPI**. Copy its **DSN** to
     `SENTRY_DSN` on Render and save. Each error then arrives with its stack trace, and Sentry emails the project's
     members. Only the error's type, its stack trace and the address called are sent: never its message, notes, reports,
     passwords, tokens or keys (`api/alerts.py`). Leave `SENTRY_DSN` empty on this computer.
   - **Is the API up → UptimeRobot** (free plan): uptimerobot.com → **New monitor**, type **HTTP(s)**, URL
     `https://<service>.onrender.com/api/health`, every **5 minutes**, alerts by email. It fails when the API doesn't
     run or can't reach the database.

## The Render plan

The API stays on Render's **free** plan for now. The 5-minute check above keeps it awake, so nobody waits for it to
start, and it reaches the database each time, so Supabase shouldn't pause for lack of use. Kept awake, it uses about 744 of
the workspace's 750 free hours a month, so it must be the only free service there. Move to **Starter** (`plan: starter`
in `render.yaml`, and on Render) when real teams use it every day: it has more memory and never stops.

## When an alert comes

- **UptimeRobot says the API is down:**
  1. Open `https://<service>.onrender.com/api/health`. `{"ok": true}`: it was short and is over.
  2. Render → the service → **Events** and **Logs**: a deploy that failed, or the service out of memory or free hours.
     A failed deploy: fix it on a branch, or **Rollback** to the last one that worked.
  3. Supabase → the project: **paused** → **Resume**. Its status page, for an outage on their side.
- **Sentry shows a new error:** open it to see where it broke. Try the same thing on this computer, fix it on a branch with
  a test, and mark the error **Resolved** once the fix is live. Sentry tells again if it comes back.

## Try it on this computer

The same plain files as Cloudflare gets: `npm run build` in `web` makes `web/out/`. Open them with any static server,
such as `npx serve out`, with the API running (the web app calls `http://127.0.0.1:8000` unless `NEXT_PUBLIC_API_URL`
says otherwise).

## Limits to know

- **One password for everyone.** v1 has no real accounts: every person, in every company, signs in with the same
  `ZEENOTE_PASSWORD`, so anyone who has it can sign in as anyone. Use it only with made-up data, never real reports, until
  each person has a password of their own. Share the link only with people you trust, send the password privately, and
  change it after a trial. Never share the admin's password. A sign-in lasts two weeks, and ten wrong passwords for one
  email from one place make it wait 15 minutes.
- The sign-in limit finds each visitor's own address behind Render's proxy: `ZEENOTE_PROXIES` is the number of proxies
  in front of the API (1 on Render, empty on this computer). Too high a number lets visitors write their own address.
- Only the addresses in `ZEENOTE_WEB_ORIGINS` may call the API from a browser. A new address of the web app, such as a
  custom domain, needs adding there.
- Without the local model, everything people write goes to Groq with the key, and they share its daily limit.
- `NEXT_PUBLIC_API_URL` (where the web app finds the API) is read when the web app is built, not when it runs: after
  changing it, deploy the web app again.
- A report's page is `/reports/view?id=42`: plain files have no page made in advance for each report.
- Supabase's free plan pauses a project after about a week without use. The health check of step 6 should prevent
  it; if it pauses anyway, resume it in its dashboard.
- GitHub: only titles, states, review results and closing issues are read, and only for the numbers in the notes. Code
  uses them to write the report, but the titles are then part of the report, and with AI checks on (the default) the
  report goes to the AI service to check its rules. So a private repo's PR and issue titles go there too, and a title
  someone else wrote can sway those rule checks. They're only advice; the checks in code aren't affected. If GitHub
  doesn't answer within 8 seconds, the report is written without it.
- GitHub: a person's reports read only the repos they could open on GitHub when they connected; Change repos keeps the new ones.
