# Tracebook

Error tracking with memory: your projects report their exceptions, each unique bug becomes one
ticket, and a retrieval chatbot tells you how you fixed similar bugs before.

[![CI](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml/badge.svg)](https://github.com/rihankalal/tracebook/actions/workflows/ci.yml)

> Status: phase 1 (foundation). The API, database schema, Docker setup and CI are in place.
> Error capture, deduplication, retrieval and the dashboard follow in later phases.

## The problem

Every project throws errors, and the fixes get lost in terminal scrollback, so the same bug gets
solved twice. Companies use ticketing tools and error trackers for this. Tracebook is a small
version of both, with memory of how each bug was fixed.

## Quick start

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD
docker compose up --build
```

- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/api/v1/health
- Dashboard: http://localhost:8501

Register a project and get its API key (shown once; only its hash is stored):

```bash
curl -X POST http://localhost:8000/api/v1/projects \
  -H "Content-Type: application/json" -d '{"name": "my-app"}'
```

## Repository layout

| Path | What it is |
| --- | --- |
| `server/` | FastAPI app, SQLAlchemy models, Alembic migrations, tests |
| `client/` | `tracebook-client`, the pip-installable package your projects use |
| `ui/` | Streamlit dashboard |
| `eval/` | Fixed retrieval evaluation set and the script that reproduces every number |
| `docs/` | Architecture notes and the [decision log](docs/decisions.md) |
| `examples/` | A demo project that fails on purpose |

## Development

Tests run against Postgres with pgvector. Start just the database, then run the suite:

```bash
docker compose up -d db
docker compose exec db createdb -U tracebook tracebook_test
pip install -e "server[dev]" -e "client[dev]"
export TEST_DATABASE_URL=postgresql+psycopg://tracebook:<password>@localhost:5432/tracebook_test
(cd server && pytest)
ruff check . && ruff format --check .
```

The test suite drops and recreates the schema in the database at `TEST_DATABASE_URL`, so
never point it at real data.

Schema changes always go through Alembic:

```bash
cd server
alembic revision --autogenerate -m "describe the change"
alembic upgrade head
```

## Backups

```bash
docker compose exec db pg_dump -U tracebook -Fc tracebook > tracebook.dump
```

## Design decisions

See [docs/decisions.md](docs/decisions.md).

## Licence

MIT. See [LICENSE](LICENSE).
