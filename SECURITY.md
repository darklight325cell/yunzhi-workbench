# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| 1.0.x   | :white_check_mark: |
| < 1.0   | :x: (historical archive, not maintained) |

## Reporting a Vulnerability

Please **do not** open a public issue for security vulnerabilities.
Use GitHub's private vulnerability reporting (Security -> Report a vulnerability)
or contact the maintainers directly. Include:

- affected version and component
- reproduction steps / minimal PoC
- impact assessment
- suggested fix (if any)

We will acknowledge within 7 days and aim to provide a fix or mitigation within 30 days.

## Security Model & Responsible Use

Yunzhi Workbench is a **local** simulation and protocol-research toolkit:

- The web workbench and mock sandbox bind `127.0.0.1` only; non-loopback Host headers are rejected.
- All generation / validation / adaptive commands are offline.
- The UI ships with the HFUT production preset `http://210.45.246.53:8088/m-api/` (and an app-layer preset) as requested by the project. Uploads only happen after the user ticks the irreversible-record confirmation and clicks the upload button; records cannot be deleted.
- CLI `push` defaults to the local sandbox `http://127.0.0.1:8766/m-api/`; sending to any non-loopback target requires explicit flags, and non-loopback uploads are restricted to realtime pacing.
- Production push from the UI requires an explicit confirmation checkbox, a confirm phrase
  (`YZ_PROD_CONFIRM`, default `PRODUCTION_WRITE_CONFIRMED`), a non-loopback URL and a token.
- No real account tokens or personal device identifiers are shipped. The default device id is a zero placeholder; real device fields come from the user's pasted capture or a random 64-hex id plus a built-in model choice. Bundled real-run baseline records have anonymized ids (`RUN_01…`) and device name (`HONOR(XXX-AN10)`).
- The HFUT endpoint is intentionally kept as a built-in target preset per project requirement; it is a production service and creating records there is irreversible. Protocol constants (keys/IVs) are reverse-engineered data and can be overridden via environment variables.

**Use this project only for education, research, or systems you own or are explicitly authorized to test.**
Do not use the push/upload features against third-party production services without permission.
You are responsible for complying with applicable laws, target terms of service, and academic policies.

## Secrets

Never commit tokens, cookies, personal identifiers or real hostnames. Use environment variables
or a local `.env` (not tracked). If you accidentally commit a secret, rotate it immediately and
report it via the private channel above.
