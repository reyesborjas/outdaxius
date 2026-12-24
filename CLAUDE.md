# Outdaxius / Outdaz

Personal project of José Borjas. **Not** a Servinteg / Kaizen360 project — see Routing below
before pushing or deploying anything.

## Routing

| | |
| --- | --- |
| GitHub repo | `reyesborjas/outdaxius` |
| GitHub account | **`reyesborjas`** (personal) — *not* `Servinteg` |
| Commit author | José Borjas `<reyesborjas@gmail.com>` |
| Backend deploy | Render |
| Frontend deploy | Vercel |
| AWS | **Not used.** AWS belongs to Servinteg and is for Kaizen360 only. |

If a push is refused with `403` and "Claude doesn't have GitHub access", the Claude GitHub App is
installed on the wrong account. It needs an installation on **`reyesborjas`** with access to this
repo; an installation on `Servinteg` does not cover it. Both can be installed at once — they
coexist, and GitHub applies whichever matches the repo's owner, so nothing needs switching.

Note that `git fetch` succeeding proves nothing here: this repo is public, so reads need no
credential at all. Only `push` exercises authorization. Check it directly with
`gh api repos/reyesborjas/outdaxius --jq .permissions.push`.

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
