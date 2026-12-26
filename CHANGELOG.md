# Changelog

All notable changes to this project are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/) and this project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [1.3.1] - 2026-12-26

### Fixed
- **Android rootless VPN capture (`TunTcpCaptureForwarder`, `CaptureVpnService`, `AndroidManifest`)** — verified on real device:
  - Bound each upstream `Socket()` to `0.0.0.0:0` **before** calling `VpnService.protect(sock)` so the OS allocates a real file descriptor first (calling `protect()` on an unbound socket returned `false` and threw before `connect()`, replying with `40B RST|ACK` to every Yunzhi SYN). Kept a non-fatal `Log.e` fallback when `protect()` still returns `false` because split-tunnel app exclusion already prevents routing loops.
  - Removed the unfiltered `registerNetworkWatcher()` / `setUnderlyingNetworks(arrayOf(network))` callback that hijacked VPN routing onto non-default / IMS interfaces on dual-stack OEM devices.
  - Restored `android:exported="true"` (protected by signature-only `android.permission.BIND_VPN_SERVICE`) and `<intent-filter><action android:name="android.net.VpnService" /></intent-filter>` on `CaptureVpnService`.
  - Filtered `configureDnsServers()` to routable IPv4 DNS only (no loopback / link-local / IPv6 inside the IPv4-only TUN), raised `MAX_WORKER_THREADS` from `32` to `128`, wired `targetHostFilter` into `HttpStreamSniffer`, extended post-capture auto-stop delay from `800ms` to `1500ms`, and held a 3.5-minute `PARTIAL_WAKE_LOCK` during active capture to prevent OEM process freezing while switched to Yunzhi.
  - Upgraded forwarder diagnostics logging to `Log.e` and added unit regression tests covering `sock.isBound` before `protect()`, non-fatal `protect() == false` forwarding, and `targetHostFilter` sniffing.

## [1.3.0] - 2026-12-26

### Added
- Native Kotlin + Jetpack Compose Android client (`android/`): HFUT 400m standard stadium v4 trajectory engine (`StadiumRouteEngine`), BouncyCastle SM2/SM4 crypto (`YunzhiCrypto`), rootless Layer 3/4 TUN TCP split-tunnel HTTP capture (`CaptureVpnService` / `TunTcpCaptureForwarder`), Foreground Service upload (`RunUploadService`), Android Keystore AES-256-GCM storage (`CredentialStore`), and 4-step WYSIWYG UI + Track Studio (`WorkbenchViewModel`, `QuickUploadScreen`, `TrackStudioScreen`, `StadiumTrackCanvas`, `SettingsScreen`).
- Per-run deterministic pace/run-time (`±8%`) and cadence (`±6%`) natural variation across both Android and WebUI, decoupled from checkpoint sampling via dedicated `jitterRng`, plus automatic seed rotation after each qualified upload (persisted via `lastRerolledRecordId` with confirmation reset).
- Android CI workflow (`.github/workflows/android-ci.yml`) and APK build job in `.github/workflows/release.yml`.

### Changed
- Aligned Android & WebUI/server default parameters (`pace_jitter = 0.08`, `cadence = 150`, `cadence_jitter = 0.06`, `pause_prob = 0.42`) and Python `route.py` v4 noise profiles (`honor_kirin`, `xiaomi_snapdragon`, `huawei_harmony`, `bbk_dimensity`).
- Hardened `.github/workflows/release.yml`: Windows, Linux, and Android builds are required while `macos-latest` runs with `continue-on-error: true` so hosted macOS arm64 runner capacity outages never block releasing other platforms.
- Extended `scripts/check.py` full-repo privacy/secret gate (covering `android/`, `src/`, `docs/`, `examples/`, `tests/`, `scripts/`, `packaging/`, `.github/`) and broadened `.gitignore` rules for keystores, nested `local.properties`, `push_config*.json`, APKs/AABs, `.env*`, and capture dumps.

### Fixed
- **Protocol & Crypto (4-way audit)**: unwrapped JSON-quoted SM4 Base64 responses (`Illegal base64 character 22` / `0x22`), replaced unsafe Gson casts with null-safe accessors, enforced strict batch business codes (`in {"1","200"}`), disabled `OkHttp` silent retries/3xx redirects, added read-only `run/getHomeRunInfo` pre-flight check, 06:00–22:00 window guard, server clock-skew compensation, native `Double.toString()` coordinates, and IEEE-754 float32 mileage serialization.
- **Physics & Scoring (4-way audit)**: fixed dual-clock causality inversion (`wall_span >= duration + pause`), outer-lane curvature scaling (`1 + κ·lat`), pause collision halving and `dtEff`, `T1` empty `manageOrder`, segment-distance checkpoint detection with grazing ambiguity retry, and non-tautological Tier 1/2 diagnostics.
- **VPN & Service Stability (4-way audit)**: fixed `TunTcpCaptureForwarder` socket FD leak, bounded thread/session/queue pools, decoupled lock ordering to avoid ANR, handled Android 15 `Service.onTimeout()`, wired immediate OkHttp `Call.cancel()` before `run/isStandard` and `run/finish`, added Keystore self-healing and dynamic WakeLock sizing (`pace * (1 + paceJitter)` + pause buffer).
- **CI**: fixed Python 3.9 Java-17 skip guards in `tests/test_crypto.py` and `tests/test_core.py`, and accepted Android SDK licenses automatically in CI/Release workflows.

### Security / Privacy
- Anonymized `src/yunzhi_workbench/assets/data/real_runs.json` (kept 13 valid records shuffled as `RUN_01..RUN_13`, shifted all timestamps into synthetic 2024-03..2024-05 dates preserving internal `dt_ts`/`wall_span`, unified `school="STADIUM_400M"`, `deviceName="HONOR(XXX-AN10)"`, `sysEdition="Android_15"`, `appEdition="3.6.8"`, `remake="0|{}"`) and rewrote repository history (`main`, `v1.1.0`, `v1.2.0`) so prior un-anonymized copies are no longer reachable.

## [1.2.0] - 2026-12-26

### Added
- Pure-Python SM2/SM4 cryptographic engine (`core/crypto.py`) using `gmssl` + `secrets` CSPRNG, byte-compatible with Hutool 5.8.16 (`0x04 || C1 || C3 || C2` + SM4-ECB-PKCS7 + gzip); removes Java/JRE dependency by default (`YZ_CRYPTO_BACKEND=java` retained as optional fallback).
- On-demand LAN HTTP auto-capture proxy (`server/capture.py`, `/api/capture/{status,start,stop,clear}`) integrated into `quick.html` and `studio.html`: rootless and certificate-free for plain-HTTP HFUT `/m-api/`, blind `CONNECT` passthrough for HTTPS, SSRF guard on loopback/link-local upstreams, in-memory only, auto-stops after capture or timeout.
- Cross-platform zero-Java desktop release pipeline: `scripts/build_release.py` and `.github/workflows/release.yml` build Windows `.zip`, macOS `.zip`, and Linux `.tar.gz` without JRE or `assets/jars/`.
- Tests: `tests/test_crypto.py` (including real Java Hutool cross-decrypt interop when JDK is present) and `tests/test_capture.py` (HTTP sniff + forward + auto-stop, `CONNECT` tunnel relay, SSRF guard, `/api/capture/*` lifecycle).
- Rewritten zero-build modular frontend (`theme.css`, `shared.js`, `studio_fallback.js`, `studio_canvas.js`, `studio_api.js`) with Dark Telemetry / Light Lab theme toggle, accessible confirmation modal, toast notifications, HiDPI interactive telemetry charts, 4-tab Studio inspector, anchor pill list, and file-drop/clipboard capture import on `quick.html`.
- Real batch progress reporting for background production pushes: `push.push_session_bundle` `progress_cb` updates `_PROD_JOBS[job_id]['progress']`, exposed via `GET /api/push/prod/status` and rendered live in both `quick.html` and `studio.html`.
- Regression tests covering `Cache-Control: no-store`, production job progress reporting, canonical `yunzhi-workbench` CLI prefix in frontend modules, and large-payload (>40 KB) stdin encryption in `push._java_encrypt`.

### Changed
- `yunzhi-workbench web` now prints both URLs and opens `/` (`quick.html`) by default, matching `README.md` and `packaging/README-使用说明.txt`.
- CI workflow now runs `python scripts/check.py` to syntax-check all 9 frontend JS files plus Python compilation and privacy/preset invariants.
- Refreshed `docs/images/` screenshots and synced `README.md`, `docs/architecture.md`, `docs/usage.md`, `docs/development.md`, and `packaging/README-使用说明.txt`.

### Fixed
- Added `Cache-Control: no-store` header across `StudioHandler` responses so browsers and `#phoneFrame` never serve stale cached HTML/JS after upgrades.
- `push._java_encrypt` now passes plaintext over `stdin` (`-`) matching `session._java_encrypt`, eliminating Windows 32 KB argv limit failures on long-distance payloads.
- Fixed `wasHiddenViewport` TDZ `ReferenceError` in `index.html` and unified legacy `yz-workbench` CLI prefixes to `yunzhi-workbench` in frontend generators.

## [1.1.0] - 2026-12-22

### Added
- **Quick-start page** (`quick.html/.css/.js`, served at `/`): paste capture content or a single ACCESS_TOKEN → auto-parse token/device fields → generate 2 km → upload to HFUT with one click.
- Capture parser now accepts full request JSON, cURL command, raw request-header text, or a bare token (`push.parse_capture_text`); new endpoint `POST /api/quick/parse`.
- HFUT production endpoint restored as the default target/preset (`http://210.45.246.53:8088/m-api/`); app-layer preset `https://sports.aiyyd.com:9011/api/` also kept.
- Built-in device model choices in the quick page; when only a token is given, a random 64-hex deviceId is generated and the selected model supplies deviceName/versions.
- Windows novice release: `scripts/build_release.py` builds a PyInstaller onedir exe + trimmed JRE (`runtime/` via jlink) + ZIP; `packaging/` launcher and Chinese usage README; `release.yml` workflow to attach ZIP to a GitHub Release on `v*` tags.
- Tests for quick-parse (JSON/cURL/headers/token), quick page serving, HFUT presets, capture device-field priority, and privacy invariants.

### Changed
- `session.DEFAULT_BASE` now points to HFUT (`YZ_BASE` can override); push module's own test target remains loopback.
- Capture device fields (`deviceName`, `sysVersion`, `deviceId`) now take priority over generated defaults when building push config.
- `find_java()` prefers bundled `runtime/bin/java` next to the exe (or `_MEIPASS`) before PATH.

### Fixed (CI / cross-platform)
- All persisted/server-visible timestamps now use fixed Beijing time (UTC+8) helpers (`timeutil.py`) instead of host-local timezone: fixes Tier 1 baseline zero-false-positive test on UTC runners (previously 8h offset).
- Recompiled `YzCrypto.class` with `--release 17` (was Java 25 bytecode → `UnsupportedClassVersionError` on CI's JDK 17; caused sandbox check HTTP 400).
- CLI reconfigures redirected stdout/stderr to UTF-8, fixing Windows cp1252 `UnicodeEncodeError` in `--help` tests.
- CI: Python 3.9 job runs on `ubuntu-22.04` (3.9 not available on ubuntu-26.04/latest); added `PYTHONUTF8=1` env to CI/Release workflows.
- Added `timeutil.py` and packaged dynamically.

### UI (小白友好)
- Redesigned quick page into a 3-step wizard: ① 粘贴抓包/单 key → 自动识别并显示 token(脱敏)/机型/设备ID 摘要 + 使用帮助；② 机型选择（抓包有设备信息时自动优先）；③ 目标/不可删除提示 + 勾选确认 + 进度条 + 结果卡片。
- 输入框自动识别（防抖）、按钮仅在已识别 token 且勾选确认后可用；未识别/缺 token 给出明确中文提示；新增“没有抓包？怎么找 token”折叠指引；单 key 自动随机 deviceId。
- `/api/quick/parse` 兼容 request.json、cURL、原始请求头、裸 token；更新 README 截图。

### Security / Privacy
- Removed the author's original device model string and real record ids from `assets/data/real_runs.json` and `route.py` device pool: record ids → `RUN_01..RUN_16`, deviceName → `HONOR(XXX-AN10)`, device id default → 64 zeros.
- Removed the last real-looking record id from `cleanup.py` usage example (now `<RECORD_ID>`); repository git history rebuilt from a fresh initial commit so old copies are no longer reachable from main/tag.
- Audit: no real ACCESS_TOKEN / UUID token / personal deviceId in current tree or git history; examples use placeholder tokens; protocol SM2/SM4 keys remain as required protocol constants (not user credentials) and are env-overridable.
- The validator's heavy scipy/sklearn imports are lazy so the release exe only needs numpy; full validation CLI still uses scipy/sklearn from a normal install.
- Git history rewritten as a single fresh commit so no old device identifiers remain in earlier commits.

## [1.0.0] - 2026-12-22

### Added
- Complete GitHub repository form: `src/yunzhi_workbench/` package layout with `core/`, `server/`, `webui/`, `assets/`.
- Unified CLI `yunzhi-workbench` (`web`, `mock`, `run`, `push`, `adaptive`, `validate`, `cleanup`, `doctor`) and `python -m yunzhi_workbench`.
- `paths.py` single source of package resources; `assets/` bundles OSM data, real-run baseline and SM2/SM4 Java jars.
- Repository health files: LICENSE (MIT), CONTRIBUTING, CODE_OF_CONDUCT, SECURITY, docs, issue/PR templates, GitHub Actions CI, dependabot, Makefile, MANIFEST.in.
- Tests: structure/security invariants, HTTP integration, core regressions (real baseline zero FP, Tier1/2 pauses, T4 order, manageList index regression, OSM avoidance, persona diversity, pacing guard), loopback sandbox check/push, CLI smoke.
- `doctor` environment self-check.

### Changed
- Migrated from `yunzhi-run-page/deliverable/07-*` layout into an installable package; renamed modules:
  `yz_route→core.route`, `yz_run→core.session`, `yz_push→core.push`, `yz_osm→core.osm`,
  `yz_mock_server→core.mock_server`, `yz_adaptive→core.adaptive`, `yz_query→core.query`,
  `yz_cleanup→core.cleanup`, `validate_payload→core.validator`, `yzweb→server`.
- Default target base is now the local sandbox `http://127.0.0.1:8766/m-api/` (was a fixed external host).
- Default device id is a zero placeholder; device model uses a neutral `HONOR(XXX-AN10)`.
- Frontend `studio.html` production presets no longer prefill real hosts; CLI hints point to the new `yunzhi-workbench` commands.

### Fixed
- `manageList[*].index` keeps the original checkpoint slot for T3 subsets (6 choose 5) — fixes Tier 1 "index 与点位不匹配" false failures.
- `server.py` main accepts `argv` so `yunzhi-workbench web --help/--port` works.
- `_build_cli_command` local variable no longer shadows `route` module.
- Server handler validates loopback `Host`/`Origin`, rejects non-JSON unknown API paths with JSON 404.

## [0.3.0] - 2026-12-18
### Changed
- Workbench project split into frontend single source (`src/web`) and `yzweb` server package; single-port exclusive binding; 19 structural/HTTP tests.
- Front-end mobile/narrow viewport responsive fixes; Tier 1 failure root cause fixed.

## [0.2.0] - 2026-12-08
### Changed
- `studio.html` split into `studio.html` + `studio.css` + `studio.js`; header/legend responsiveness.
- Production push moved to background job with `GET /api/push/prod/status`; JSON error handling hardened.

## [0.1.0] - 2026-11-22
### Added
- Initial local workbench prototype: trajectory synthesis (stadium/OSM), four-tier validator, local SM2/SM4 sandbox server, 1:1 phone detail replica page.
