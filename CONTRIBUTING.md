# Contributing

Thanks for considering a contribution to **Yunzhi Workbench**!

## Before you start

- Read [docs/development.md](docs/development.md) and [SECURITY.md](SECURITY.md).
- Use issues for bug reports / feature requests (templates are provided).
- For security-sensitive changes (network guards, crypto, upload paths), describe the threat model in the PR.

## Development setup

```bash
git clone https://github.com/<your-account>/yunzhi-workbench.git
cd yunzhi-workbench
python -m venv .venv
# Windows: .venv\Scripts\activate ; macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
python -m ruff check src tests
```

A JDK 17+ is required for the SM2/SM4 Java bridge tests. Node.js is only needed for `node --check` (optional).

## Pull request checklist

- [ ] Tests added/updated for the change
- [ ] `python -m pytest` passes locally
- [ ] `python -m ruff check src tests` passes
- [ ] Docs / CHANGELOG updated when behavior changes
- [ ] No personal data, real tokens, real production hosts or generated artifacts committed
- [ ] Defaults remain loopback-only; any external network behavior is opt-in and documented

## Style

- Python: 4 spaces, line length <= 130 (ruff config in `pyproject.toml`), type hints welcome on new code.
- Commits: Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- Keep changes focused; avoid mixing refactor + feature in one PR.

## Code of Conduct

By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
