# clipper

Pipeline di clipping gratuita e self-hosted. Piano: [docs/PLAN.md](docs/PLAN.md). Regole per agenti: [AGENTS.md](AGENTS.md). Setup sulla macchina Windows: [docs/SETUP-windows.md](docs/SETUP-windows.md).

```bash
cp .env.example .env
uv sync --all-extras
docker compose up -d
uv run clipper doctor
uv run clipper db upgrade
```
