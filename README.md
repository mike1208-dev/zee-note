# ZeeNote

**Plain notes in, a daily report your team can trust out.**

ZeeNote turns a team member's rough notes into a daily report in the team's own format. It checks every fact against the
notes, asks about anything that is missing or doubtful, and never makes things up. The goal is to run it on **our own trained
AI**: a small model that sorts notes into the parts of a report, so notes can stay inside the company with no daily limit.

> Some files still use the earlier name, ZeeChecker.

## Features

- **Write a report in three steps:** write notes in any order → answer a few short questions about what's missing → get the
  finished report, shown as the Slack message it becomes, and copy it for Slack.
- **The team's own template and rules:** managers rename the report's sections, turn icons, hours, links and the greeting
  on or off with a live preview, and turn rules on or off or add their own AI rules.
- **Many companies:** each company sees only its own people, teams and reports. Owners add teams and people; a ZeeNote admin
  adds companies and sees numbers only, never reports.
- **My reports:** one report per person, team and day, grouped by month, to read again, copy or delete.
- **Light and dark**, keyboard friendly, and works on a phone.

## How it works

```
rough notes ──► AI sorts them into fields ──► code checks every field ──► questions about ──► code writes the report
                (tasks, statuses, PRs,        against the notes            what's missing      in the team's format,
                 plans, blockers)                                                              then checks the rules
```

**The main rule:** the AI only sorts the notes. Code writes the report, so the format is always the same, and a status, link
or number that the notes don't support is left out or asked about.

### Example

Notes:

```text
issue 95 fix booking list shows the wrong date, pr 102 merged
practiced the project presentation
today: issue 97 chore add validation to the password reset form
blocker: waiting for QA validation on staging
```

ZeeNote asks: *Practiced the project presentation: what is the status (Done or In progress)?* After the answer:

```text
✅ Yesterday (8 hours)
    issue-95 ― [FIX] Booking list shows the wrong date
        https://github.com/acme/app/pull/102 ― Merged
    Practiced the project presentation ― Done
🎯 Today (8 hours)
    issue-97 ― [CHORE] Add validation to the password reset form
🚧 Blockers / 📝 Notes
    Waiting for QA validation on staging
```

## Tech stack

| Part | Built with |
| --- | --- |
| Web app | Next.js 16, React 19, TypeScript (`web/`) |
| API | FastAPI, Postgres (`api/`): Supabase for the team, a local one for working on the app |
| Report writer and checks | Python (`checker/`) |
| AI | Our own model trained with LoRA in Google Colab (`training/`), run in the app with llama.cpp; [Groq](https://console.groq.com) without it |

## Quick start

Needs **Python 3.11**, **Node.js 20.9 or newer** and **PostgreSQL** (15 or newer; on Windows, the installer from
https://www.postgresql.org/download/windows/). The commands are for Windows (Command Prompt). In Git Bash, use
forward slashes (`.venv/Scripts/python`) and `cp`; on macOS or Linux use `source .venv/bin/activate` and `cp`.

```cmd
git clone https://github.com/mike1208-dev/zee-note.git
cd zee-note
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
copy .env.example .env
notepad .env
cd web
npm install
```

In `.env`, put a Groq key after `GROQ_API_KEY=` (free key: https://console.groq.com/keys), a password of your own of 10
characters or more after `ZEENOTE_PASSWORD=`, without common words such as `password` or `123456` (the API doesn't
start without one), and a different one for the ZeeNote admin
after `ZEENOTE_ADMIN_PASSWORD=`. **Never commit `.env` or share a key.**

Make an empty database (`psql` asks for the password you chose when installing PostgreSQL):

```cmd
psql -U postgres -c "create database zeenote"
```

and put its address in `.env`:

```text
DATABASE_URL=postgresql://postgres:<your password>@localhost:5432/zeenote
TEST_DATABASE_URL=postgresql://postgres:<your password>@localhost:5432/zeenote
```

`TEST_DATABASE_URL` is for the tests. It can be the same local database: each test works in a schema of its own and
drops it after. It is never the team's database, even when `DATABASE_URL` is.

Run the API and the web app, each in its own window:

```cmd
.venv\Scripts\python -m uvicorn api.main:app --reload
```

```cmd
cd web
npm run dev
```

Open http://localhost:3000 and sign in with a sample account. Every account uses the `ZEENOTE_PASSWORD` from `.env`,
except the ZeeNote admin, who signs in only with `ZEENOTE_ADMIN_PASSWORD`.

| Account | Role | Can do |
| --- | --- | --- |
| `dan@zeenote.ai` | Company owner | Every team's template and rules; the company's name, teams and people |
| `illia@zeenote.ai` | Team manager of three teams | Write reports; their teams' template and rules |
| `mike@zeenote.ai` | Team member of two teams | Write reports, see their own reports |
| `admin@zeenote.ai` | ZeeNote admin | Every company's numbers, never its reports; adding a company |

The API makes its tables and the sample companies the first time it starts. To start again from nothing, stop the
API, then `psql -U postgres -c "drop database zeenote"` and `create database zeenote` again.

**Changing the tables:** add a new numbered file to `api/migrations/`, such as `002_add_report_notes.sql`. The API
applies each file once, in order, when it starts, and keeps the done ones in `schema_migrations`. Never edit a file
that is already merged: the databases that ran it won't run it again.

### Share it for a trial

A [Cloudflare quick tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/do-more-with-tunnels/trycloudflare/)
gives the app on your computer a public `https://….trycloudflare.com` address while your computer and three windows are on:

```cmd
set ZEENOTE_BEHIND_CLOUDFLARE=1
.venv\Scripts\python -m uvicorn api.main:app
```

```cmd
cd web
npm run build
npm start
```

```cmd
cloudflared tunnel --url http://localhost:3000
```

Limits to know:

- **One password for everyone.** v1 has no real accounts: every person, in every company, signs in with the same
  `ZEENOTE_PASSWORD`, so anyone who has it can sign in as anyone. Use it only with made-up data, never real reports, until
  each person has a password of their own. Share the link only with people you trust, send the password privately, and change it after a trial. Never share the
  admin's password. A sign-in lasts two weeks, and ten wrong passwords for one email from one place make it wait 15 minutes.
  `ZEENOTE_BEHIND_CLOUDFLARE=1` tells the API that "one place" is the person's own address, which only Cloudflare knows; set
  it only with the tunnel.
- Without the local model, everything people write goes to Groq with the key in `.env`, and they share its daily limit.
- `ZEENOTE_API_URL` (where the web app finds the API) is read by `npm run build`, not by `npm start`.
- A quick tunnel cuts a request after about 100 seconds. If the AI is slow, writing a report can fail with "Something went
  wrong (524)"; trying again usually works.

## Project layout

| Path | Purpose |
| --- | --- |
| `web/app/` | The pages: sign in, Write report, My reports, Template and rules, Settings, the admin overview |
| `web/components/`, `web/lib/` | Shared parts (menu, dropdown, questions, theme switch) and the API client and session |
| `api/main.py` | The API: sign-in, companies, teams and people, templates and rules, writing and saving reports |
| `api/db.py`, `api/migrations/` | The Postgres connection, the tables (numbered SQL files) and the sample companies |
| `checker/writer.py` | Asks the AI for the fields, checks them against the notes, asks about gaps, and writes the report |
| `checker/statuses.py` | Finds which statuses and PR or issue numbers the notes support |
| `checker/markup.py` | The report's Markdown as HTML (preview) and in Slack's format (copy) |
| `checker/report.py`, `basic_checks.py`, `llm_checks.py`, `validation.py` | Runs the rules, by code and by AI, and checks rules before they're saved |
| `rules/*.yaml` | The built-in rules |
| `training/` | Made-up notes with known answers, scoring, and the Colab training notebook |
| `tests/` | pytest tests, with stand-ins for the AI: no API key or network needed |
| `app.py`, `views/` | The first prototype, in Streamlit (see below) |

## Tests

```cmd
.venv\Scripts\python -m pip install ruff==0.12.0
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m pytest -q
cd web
npm run lint
npm run type-check
npm run build
```

The API tests use `TEST_DATABASE_URL` from `.env` (see Quick start), and skip without it. Each test makes a schema of
its own in that database and drops it after, so the app's own tables and data are never touched.

GitHub Actions runs the same checks on every pull request and push to `develop` and `main`
(`.github/workflows/ci.yml`), with a Postgres of its own. They need no API key or `.env`.

## Report rules

| Rule | Checked by | A report passes when… |
| --- | --- | --- |
| `has_sections` | code | It has the team's sections: Yesterday (or Weekend), Today, and Blockers / Notes |
| `tags_reviewer` | code | It tags the reviewer at the top |
| `has_hours` | code | It gives hours for both Yesterday and Today |
| `concrete_tasks` | AI | Each task says what was done or will be done |
| `status_or_result` | AI | Each finished task has a status or result |
| `clear_and_short` | AI | It is easy to read, with no repeated lines or needless detail |
| `terms_explained` | AI | New, advanced or internal terms are explained |
| `real_blockers` | AI | Blockers are stated clearly, or "None" when there are none |

A team can have up to 40 rules, 10 of them AI rules: each AI rule is one call to the AI for every report.

## Our own AI

The model has one job: rough notes in, the parts of a report out, as JSON. A small model can learn one job well, and it can
run on our own server.

1. **Training data:** code makes rough notes from fields it chose first, so every answer is known and no AI writes them.
   Typos, mixed order, emojis, missing parts and Japanese words are added on purpose.
2. **Training:** a LoRA fine-tune of Qwen2.5-1.5B-Instruct in Google Colab (free T4 GPU): open `training/notes_lora.ipynb`,
   choose **Runtime → Change runtime type → T4 GPU**, and run the cells from top to bottom.
3. **Scoring:** the app's own code scores the model before and after training:
   `python -m training.score_notes --name <name> --gguf <model file>`, or `--groq <model>`.
   Then `python -m training.compare_models untrained trained groq-20b --trained trained --cloud groq-20b` puts the
   scores side by side and checks the goals below on the made-up notes. Notes written by hand decide the default model.
4. **In the app:** in `.env`, set `LOCAL_MODEL_REPO` and `LOCAL_MODEL_FILE` (the private repository and the GGUF file the
   notebook printed), `LOCAL_MODEL_LABEL` and `HF_TOKEN`, or `LOCAL_MODEL_PATH` for a file on this computer, and restart the
   API. The web app then writes reports with the trained model, with the short prompt it learned, and nothing is sent to
   Groq. AI rule checks are off with it, because it isn't trained for them yet; the other checks still run. The model loads
   on the first report and answers one question at a time. On a CPU, the q4 file (`llama_model_quantize` from the q8 one)
   is about twice as fast as q8, with almost the same scores. On notes written by hand it still makes more mistakes than
   Groq (#9), so the team keeps Groq (no `LOCAL_MODEL_*` in `.env`) until it is trained on more real styles of notes.

| Goal | Value |
| --- | --- |
| Reports with a wrong fact and no warning | At most 2 of 100 |
| Right fields | Within 5 points of the best cloud model |
| Time per report on our own server | Under 30 seconds |

## The Streamlit prototype

The first version runs as a single Streamlit page: `.venv\Scripts\python -m streamlit run app.py`, then open
http://localhost:8501. Its rules can come from a Supabase database (`SUPABASE_URL`, `SUPABASE_KEY`, `EDITOR_PASSWORD` in
`.env`, tables in `supabase/migrations/`), or from `rules/*.yaml` without one. The cloud models are set in `.env`
(`GROQ_MODEL`, `GROQ_MODELS`); see `.env.example`.

## Privacy

- Notes and reports are sent to the AI service while a cloud AI is used. The page says so.
- Text that looks like a key or a password is never sent to the AI.
- Only made-up notes are used for training in the cloud. Real reports and notes stay private: keep them in `data/`, which Git
  ignores, never in this repository.

## Contributing

- Start each piece of work from a GitHub issue titled `[TYPE] Short description` (`[FIX]`, `[FEAT]`, `[REFACTOR]`,
  `[CHORE]`), with a `## What` checklist and a `## DoD` checklist.
- Work on a branch from `develop` named `type/issue-<number>-short-description`, such as `fix/issue-12-date-after-page-change`.
- Commit messages are one line, such as `feat: add the team feed` or `fix: keep the date after another page`.
- Never push directly to `main` or `develop`: every change goes through a pull request into `develop`.
- Pull request titles use the same style as commits. The description has `## What changed` and `## How tested` (say plainly
  what you couldn't test), and ends with `Closes #<issue>`, or `Part of #<issue>` when it does only part of it.
- Run the checks in [Tests](#tests) before opening a pull request. CI runs them again, and a red check must be fixed before merging.
