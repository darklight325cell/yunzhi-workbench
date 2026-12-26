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

Pure-Python `gmssl` crypto is the default, so no Java is needed for standard Python development or tests. A JDK 17+ is only required for the optional Hutool cross-language interop tests (`YZ_CRYPTO_BACKEND=java`) or building the Android client (`android/`). Node.js is only needed for `scripts/check.py` JS syntax checks (optional).

## Pull request checklist

- [ ] Tests added/updated for the change
- [ ] `python -m pytest` passes locally
- [ ] `python -m ruff check src tests` passes
- [ ] `python scripts/check.py` passes (compile, JS syntax, repo-wide privacy/anonymization)
- [ ] `cd android && ./gradlew testDebugUnitTest` passes (if `android/` changed)
- [ ] Docs / CHANGELOG updated when behavior changes
- [ ] No personal data, real tokens, real production hosts, APKs/keystores or generated artifacts committed
- [ ] Defaults remain loopback-only; any external network behavior is opt-in and documented

## Style

- Python: 4 spaces, line length <= 130 (ruff config in `pyproject.toml`), type hints welcome on new code.
- Commits: Conventional Commits (`feat:`, `fix:`, `docs:`, `test:`, `chore:`).
- Keep changes focused; avoid mixing refactor + feature in one PR.

## Code of Conduct

By participating you agree to follow the [Code of Conduct](CODE_OF_CONDUCT.md).
