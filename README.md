# SIGNALTRACE

Research platform for verifying claims about where, when, or whether a photo, video, or audio clip was made using physical evidence, calibrated uncertainty, and abstention.

See [AGENTS.md](AGENTS.md), [PRD.md](PRD.md), and [docs/TASKS.md](docs/TASKS.md) for project rules, requirements, and milestone plan.

## Development setup

```bash
make install   # create .venv and install pinned dependencies
make check     # run ruff, mypy, and pytest
make up        # start placeholder docker compose services
```

On Windows without `make`, run the equivalent commands via `.venv\Scripts\python.exe -m <ruff|mypy|pytest>`.
