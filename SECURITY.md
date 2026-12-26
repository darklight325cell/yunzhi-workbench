# Security Policy

## Supported Versions

| Version | Supported |
|---|---|
| 1.3.x   | :white_check_mark: |
| < 1.3   | :x: (historical archive, not maintained) |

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
- No real account tokens or personal device identifiers are shipped. The default device id is a zero placeholder; real device fields come from the user's pasted capture or a random 64-hex id plus a built-in model choice. Bundled real-run baseline records (`assets/data/real_runs.json`) have been reduced to 13 valid runs with anonymized ids (`RUN_01…RUN_13`), synthetic 2024 timestamps shifted uniformly per run, and unified metadata (`school="STADIUM_400M"`, `deviceName="HONOR(XXX-AN10)"`, `sysEdition="Android_15"`, `appEdition="3.6.8"`, `remake="0|{}"`). Prior un-anonymized copies were rewritten out of repository git history.
- The Android client (`android/`) runs all capture, pre-flight, and upload traffic directly on-device with no third-party relay: `CaptureVpnService` is protected by signature-only `android.permission.BIND_VPN_SERVICE` and routes only `210.45.246.53/32`; `network_security_config.xml` restricts cleartext HTTP to `210.45.246.53`, `127.0.0.1`, and `localhost`; credentials are encrypted via Android Keystore `AES-256-GCM`.
- `scripts/check.py` enforces repository-wide secret, path, ADB serial, key, and `real_runs.json` anonymization invariants across Python, web, Android, docs, examples, tests, packaging, and workflow files.
- The HFUT endpoint is intentionally kept as a built-in target preset per project requirement; it is a production service and creating records there is irreversible. Protocol constants (keys/IVs) are reverse-engineered data and can be overridden via environment variables.

**Use this project only for education, research, or systems you own or are explicitly authorized to test.**
Do not use the push/upload features against third-party production services without permission.
You are responsible for complying with applicable laws, target terms of service, and academic policies.

## Secrets

Never commit tokens, cookies, personal identifiers or real hostnames. Use environment variables
or a local `.env` (not tracked). If you accidentally commit a secret, rotate it immediately and
report it via the private channel above.
