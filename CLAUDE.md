# Outdaz

Personal project of José Borjas. **Not** a Servinteg / Kaizen360 project — see Routing below
before pushing or deploying anything.

The product, brand and future company are called **Outdaz** (renamed from Outdaxius on 2026-12-26).
Always write Outdaz in anything a person reads. The Vercel project is `outdaz`, served at
https://outdaz.vercel.app; https://outdaxius.vercel.app still works and must stay in `CORS_ORIGINS`
while it does. The GitHub repo is being renamed to `outdaz` by José (a session cannot do it), and
GitHub redirects the old name. Local database names keep `outdaxius`.

## Language

When writing in Spanish, use neutral, non-regional Spanish: replies, UI text, docs and messages.
No voseo or South American regionalisms ("tenés", "podés", "agendá", "dale", "acá"); write
"tienes", "puedes", "agrega", "aquí". Requested by José on 2026-12-26.

## Routing

| | |
| --- | --- |
| GitHub repo | `reyesborjas/outdaz` (`reyesborjas/outdaxius` until renamed) |
| GitHub account | **`reyesborjas`** (personal) — *not* `Servinteg` |
| Commit author | José Borjas `<reyesborjas@gmail.com>` |
| Deploy | Vercel, frontend and backend, from `main` (`vercel.json`) |
| AWS | **Not used.** AWS belongs to Servinteg and is for Kaizen360 only. |

If a push is refused with `403` and "Claude doesn't have GitHub access", work through these three
in order. All of them were needed once, and the third is the one that is easy to miss:

1. **The app is installed on the repo's owner.** It needs an installation on **`reyesborjas`**
   with this repo selected; one on `Servinteg` does not cover it. Both can be installed at
   once — they coexist, and GitHub applies whichever matches the repo's owner.
2. **No pending permission request.** At github.com/settings/installations → Claude, a banner
   reading "Claude is requesting an update to its permissions" means the app is still running on
   the older grant. The update includes *write access to code*, which is exactly what a push
   needs. Approve it.
3. **The connector is linked to the right GitHub user.** This is the one that actually blocked a
   whole session: the installation and permissions were both correct, but the token still
   identified as `Servinteg`, so every push 403'd. Reconnect at
   claude.ai → Settings → Connectors → GitHub, authorising as `reyesborjas`.
   `gh api user --jq .login` tells you which identity the session is holding.

A reconnection takes effect in the running session — the credential is not frozen at session
start, so there is no need to open a new one.

Note that `git fetch` succeeding proves nothing here: this repo is public, so reads need no
credential at all. Only `push` exercises authorization. Check it directly with
`gh api repos/{owner}/{repo} --jq .permissions.push`.

## Stack

- **Frontend** — React + Vite, Bootstrap, Leaflet (`frontend/`)
- **Backend** — FastAPI + SQLAlchemy + Alembic, PostgreSQL (`backend/`)

## Working on this

Full setup, demo logins and known issues: [docs/DEMO_SETUP.md](docs/DEMO_SETUP.md).
Phased plan toward a client-facing demo: [docs/DEMO_RUNBOOK.md](docs/DEMO_RUNBOOK.md).

```bash
cd backend
python -m pytest tests/ -q          # needs a Postgres; see docs/DEMO_SETUP.md
python -m scripts.seed_demo --reset # demo data
python -m scripts.verify_demo       # asserts the demo is showable
```

**`alembic upgrade head` does not work on an empty database.** `0000_baseline` is a deliberate
no-op, so `0001` immediately alters a `users` table nothing created. Use
`python -m scripts.bootstrap_schema` instead, which applies `schema.sql` and then migrates.
Regenerate that dump with `python -m scripts.dump_schema --from-scratch` whenever a migration
lands.

Environment variables are documented in `backend/.env.example` and `frontend/.env.example`.
`APP_ENV` must be `demo`/`dev`/`test` or the seeder refuses to run, and the backend will not boot
without `CREDENTIALS_ENCRYPTION_KEY`.
