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
   `main`. Fill in the secrets Render asks for: `DATABASE_URL` (step 1), `ZEENOTE_ADMIN_PASSWORD`, `GROQ_API_KEY`, and
   `ZEENOTE_WEB_ORIGINS` (step 3). `https://<service>.onrender.com/api/health` answers
   `{"ok": true}` when it reaches the database.
3. **Web app:** Cloudflare → **Workers & Pages → Create → Pages → Connect to Git** → this repository:
   - Framework preset: **None**. Build command: `npm run build`. Build output: `out`. Root directory: `web`.
   - Variable: `NEXT_PUBLIC_API_URL=https://<service>.onrender.com`, the API of step 2.
   - Production branch: `main`. Each other branch and pull request gets a preview address of its own.
4. **Let the web app call the API:** on Render, set `ZEENOTE_WEB_ORIGINS` to the Pages addresses, such as
   `https://zeenote.pages.dev,https://*.zeenote.pages.dev` (the second for the previews), and save.
5. **First sign-in:** sign in on the Pages address as the admin, with `ZEENOTE_ADMIN_PASSWORD`. In the Overview, make
   each owner's **Sign-in link** and send it; each owner then makes their people's links in **Settings → Teams and
   people**. Nobody else has a password until they use their link.

## Moving from the shared password

A service set up before each person had a password of their own needs two changes on Render, **before** the update
is deployed:

1. **`ZEENOTE_ADMIN_PASSWORD` must pass the password rules:** 10 to 200 characters, without common words such as
   `password`, `zeenote` or `123456`. The API checks it when it starts and doesn't start with one that fails, even if
   it worked before. Change it first, so the deploy doesn't stop the service.
2. **After the deploy,** follow step 5 above: only the admin can sign in until the links are sent. Then delete
   `ZEENOTE_PASSWORD`; it opens nothing any more.

## Try it on this computer

The same plain files as Cloudflare gets: `npm run build` in `web` makes `web/out/`. Open them with any static server,
such as `npx serve out`, with the API running (the web app calls `http://127.0.0.1:8000` unless `NEXT_PUBLIC_API_URL`
says otherwise).

## Limits to know

- **Passwords.** Each person has their own, kept only as an argon2 hash, and set from a one-time link: a week for
  someone new, a day for a forgotten one. ZeeNote sends no email, so the owner (or the admin, for an owner) sends the
  link, privately. Never share the admin's password. A sign-in lasts two weeks, and ten wrong passwords for one email
  from one place make it wait 15 minutes, kept in the database, so a deploy doesn't reset it.
- **Whoever makes a link could use it.** Without email, the person who makes a link sees it: the admin could set an
  owner's password with it, and so read that company's reports, and an owner could do the same with their people.
  This is accepted until ZeeNote sends links by email. Until then, only trusted people should be admins, and a person
  who finds they can't sign in with their own password should ask for a new link at once: using it ends every other
  sign-in. Each password check takes 64 MiB, so no more than two run at once; many sign-ins together wait their turn.
- **After moving from the shared password:** delete `ZEENOTE_PASSWORD` from Render's Environment. It opens nothing now.
- The sign-in limit finds each visitor's own address behind Render's proxy: `ZEENOTE_PROXIES` is the number of proxies
  in front of the API (1 on Render, empty on this computer). Too high a number lets visitors write their own address.
- Only the addresses in `ZEENOTE_WEB_ORIGINS` may call the API from a browser. A new address of the web app, such as a
  custom domain, needs adding there.
- Without the local model, everything people write goes to Groq with the key, and they share its daily limit.
- `NEXT_PUBLIC_API_URL` (where the web app finds the API) is read when the web app is built, not when it runs: after
  changing it, deploy the web app again.
- A report's page is `/reports/view?id=42`: plain files have no page made in advance for each report.
- Supabase's free plan pauses a project after about a week without use; resume it in its dashboard.
