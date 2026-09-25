# clipper

Pipeline di clipping gratuita e self-hosted. Piano: [docs/PLAN.md](docs/PLAN.md). Regole per agenti: [AGENTS.md](AGENTS.md).

```bash
cp .env.example .env
uv sync --all-extras
docker compose up -d
uv run clipper doctor
```
