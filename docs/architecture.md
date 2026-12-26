# 架构说明

## 1. 设计目标

Yunzhi Workbench 是一个**本机运行**的跑步轨迹仿真与协议研发工具：

- 默认零外部网络：Web 服务/沙箱只绑定 `127.0.0.1`，生成、校验、演示全部离线；
- 单一源码包：Python 与随包资源全部位于 `src/yunzhi_workbench/`，不再维护多份副本；
- 可安装、可测试、可贡献：`pyproject.toml` + console script + `pytest` + CI；
- 兼容旧协议语义：合成引擎、校验规则、HTTP 路由与 JSON 字段保持稳定。

## 2. 包结构

```
src/yunzhi_workbench/
├─ __init__.py          版本号
├─ __main__.py          python -m yunzhi_workbench
├─ cli.py               统一命令行入口（web/mock/run/push/adaptive/validate/cleanup/doctor）
├─ doctor.py            环境自检（只读）
├─ paths.py             包内资源路径唯一来源
├─ core/
│  ├─ crypto.py         纯 Python SM2/SM4/Gzip 加密引擎（默认免 Java；保留可选 java 回退）
│  ├─ route.py          轨迹合成引擎（400m 跑道 / OSM 越野 / 跑走 HSMM / GNSS / f32 里程）
│  ├─ session.py        会话 Bundle 组装、Client、离线 CLI main
│  ├─ push.py           协议封装 / 目标护栏 / 分批加密推送 / 回执
│  ├─ osm.py            OSM 解析、WGS84→GCJ02、建筑水体避障路径规划
│  ├─ mock_server.py    本地国密沙箱（SM2+SM4+Gzip+MD5）
│  ├─ validator.py      四级端到端校验（Tier 1~4）
│  ├─ adaptive.py       只读拉取 → 统计 → 规划 → 闭环
│  ├─ query.py          只读查询（规则/历史/统计）
│  └─ cleanup.py        删除测试记录（默认 dry-run）
├─ server/
│  ├─ server.py         StudioHandler、独占端口服务器、create_server、main
│  ├─ generation.py     /api/ping、/api/generate、/api/quick/parse（抓包解析）
│  ├─ sandbox.py        /api/sandbox/*、/api/oneclick、/api/rules、/api/history
│  ├─ prod.py           后台生产推送任务 + 真实批次进度轮询
│  ├─ capture.py        按需启停的局域网 HTTP 自动抓包代理（免 Root / 免证书）
│  ├─ state.py          进程状态/常量（MOCK_ENGINE、锁、缓存、TTL）
│  ├─ utils.py          回环判断、seed 解析、OSM 图缓存、CLI 文本
│  └─ config.py         兼容路径别名（转发自 paths.py）
├─ webui/               前端静态文件（theme.css、shared.js、quick.*、studio.*、studio_{fallback,canvas,api}.js、index.html、map_adapter.js、mapdata.js、presets.js）
└─ assets/
   ├─ osm_big.xml       校园 OSM 路网数据
   ├─ data/real_runs.json  13 条脱敏基线记录（2024 合成日期，Tier 3/4 对照）
   └─ jars/             bcprov / hutool / YzCrypto.class（仅可选 Java 回退 / 互操作回归）

android/                原生 Kotlin + Compose 安卓客户端（独立 Gradle 工程）
└─ app/src/main/java/com/yunzhi/workbench/
   ├─ crypto/           BouncyCastle SM2/SM4/Gzip/MD5 国密引擎（YunzhiCrypto）
   ├─ engine/           400m 流形 v4 引擎 + 双时钟 + 单源步频/配速波动（StadiumRouteEngine）
   ├─ protocol/         抓包解析 / 会话组装 / 只读预检与实时上传（CaptureParser / SessionBundle / YunzhiClient）
   ├─ capture/          免 Root IPv4/TCP 透明分流抓包（CaptureVpnService / TunTcpCaptureForwarder）
   ├─ service/          dataSync 前台保活上传服务与动态 WakeLock（RunUploadService）
   ├─ storage/          Keystore AES-256-GCM 凭据/参数/历史存储（CredentialStore）
   └─ ui/               ViewModel + 4 步所见即所得上传页 / Track Studio / 缓存画布 / 设置页
```

依赖方向（无循环）：

```
cli → server.server → {generation, prod, sandbox} → {core.route, core.session, core.validator, core.push}
                      ↘ server.state → core.mock_server
core.* → paths
```

## 3. 数据流

### 3.0 一键上传（小白）

```
浏览器 quick.html
  → POST /api/quick/parse {input}
       → push.parse_capture_text(input)  支持 request.json / cURL / 请求头 / 单 key
       → { token, device_id, device_name, app_version, sys_version, user_agent, token_masked, ... }
  → 仅 token 时：deviceId = 随机 64 hex；机型取下拉 → 补齐 deviceName/sysVersion
  → POST /api/push/prod { ...默认参数, target{hfut base, token, key_profile=official,
       time_anchor=server, pace_mode=realtime, allow_non_test_target=true, device_*}, confirm }
       → 后台线程生成 2km → 推送 HFUT → GET /api/push/prod/status 轮询
```

抓包字段优先：`_resolve_target_cfg` 中 `tc.device_name / cap_fields.device_name` 若存在，覆盖生成默认值。

### 3.1 生成与体检

```
POST /api/generate
  → handle_generate(params)
  → route.synth_points_real(...)            轨迹点 + meta（manage_order 等）
  → session.assemble_session_bundle(...)    headers / start / batches / isStandard / finish
  → validator.check_tier1_protocol(...)     协议量化门禁
  → validator.check_tier2_physics(...)      物理/草坪门禁
  → validator.extract_run_observables(...)  Tier 3 指标
  → JSON { ok, seed, summary, points, checkpoints, bundle, validation, geojson, ... }
```

关键不变量：`finish_payload.manageList[*].index` 必须是该点在 `checkpoints` 数组中的**原始下标**，且 `point == checkpoints[index]`。

### 3.2 沙箱收发

```
POST /api/sandbox/check | /api/push/check
  → _entry_target_guard（仅回环/可受控目标）
  → core.push.check_target(cfg)             只读 run/getHomeRunInfo

POST /api/sandbox/push | /api/push/send
  → handle_generate → core.push.push_session_bundle(bundle, cfg)
  → 内置沙箱 MOCK_ENGINE 或外部测试服；返回回执 + 沙箱状态

POST /api/oneclick
  → MOCK_ENGINE.reset() → 生成 → push 到 http://127.0.0.1:<port>/m-api/
```

### 3.3 生产推送（显式确认）

```
POST /api/push/prod {confirm:..., target:{base, token, ...}}
  → 校验 confirm / 非回环目标 / token
  → 生成 bundle，后台线程 push（realtime，约 12 分钟）
  → 立即返回 {ok, job_id}
GET /api/push/prod/status?id=<job_id> → 进度/最终回执（JSON）
```

## 4. HTTP 路由

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 一键上传页面（`webui/quick.html`） |
| GET | `/studio.html` | 高级参数工作台（`webui/studio.html`） |
| GET | `/theme.css`、`/shared.js`、`/quick.html`、`/quick.css`、`/quick.js`、`/studio.css`、`/studio_fallback.js`、`/studio_canvas.js`、`/studio_api.js`、`/studio.js`、`/index.html`、`/map_adapter.js`、`/mapdata.js`、`/presets.js` | 静态白名单资源（均带 `Cache-Control: no-store`） |
| GET | `/api/ping` | 场景/设备/AMap 环境 + 进程指纹 + `targets{hfut,app_layer,sandbox}` |
| POST | `/api/quick/parse` | 解析抓包文本（JSON / cURL / 请求头 / 单 token） |
| GET | `/api/capture/status` | 自动抓包代理状态与已捕获字段 |
| POST | `/api/capture/start`、`/api/capture/stop`、`/api/capture/clear` | 按需启停并清理临时局域网 HTTP 代理 |
| GET | `/api/sandbox/status`、`/api/sandbox/last-request` | 沙箱状态 / 最近抓包回显 |
| GET | `/api/push/prod/status?id=…`、`/api/push/status?id=…` | 后台任务轮询 |
| POST | `/api/generate` | 生成 + 四级体检 |
| POST | `/api/sandbox/check`、`/api/sandbox/push`、`/api/oneclick` | 沙箱收发 |
| POST | `/api/push/prod` | 生产推送（显式 confirm） |
| POST | `/api/rules`、`/api/history` | 只读查询 |
| POST | `/api/sandbox/reset` | 重置沙箱 |
| * | 未匹配 `/api/*` | JSON 404（不会返回 HTML） |

安全措施：

- `create_server` 强制 loopback host；`ExclusiveThreadingHTTPServer` 关闭 `SO_REUSEADDR` 并在 Windows 设置 `SO_EXCLUSIVEADDRUSE`，端口占用直接失败退出码 2；
- POST 校验 `Host`/`Origin` 必须为回环，否则 403；
- 请求体 ≤ 5MB，POST JSON 需 `Content-Type: application/json`；
- 生产地址黑名单仅用于拒绝误用；默认目标全部为本地沙箱。

## 5. 关键实现说明

### 5.1 资源路径

`paths.py` 是唯一来源：`PACKAGE_DIR`（包根）、`ASSETS_DIR`、`WEBUI_DIR`、`DATA_DIR`、`JARS_DIR`、`OSM_XML_PATH`、`REAL_RUNS_JSON`、`REPO_ROOT`。所有资源随包分发（`pyproject.toml` `package-data` + `MANIFEST.in`）。

### 5.2 纯 Python 国密引擎（免 Java）

默认由 `core/crypto.py` 使用 `gmssl` + `secrets` CSPRNG 实现与 Hutool 5.8.16 字节级兼容的 `SM2(0x04||C1||C3||C2) + SM4-ECB + Gzip`，无需安装 JDK/JRE，且打包发布体积大幅减小。可通过 `YZ_CRYPTO_BACKEND=java` 切换回旧版 `assets/jars/YzCrypto.class` 加密桥（并保留 Hutool 跨语言互操作回归测试）。

### 5.3 默认值与环境变量

`YZ_BASE=https://...` 可覆盖默认目标（`session.DEFAULT_BASE` 默认 HFUT `http://210.45.246.53:8088/m-api/`；`push` CLI 自身默认仍为回环沙箱）；`YZ_TOKEN`、`YZ_DEVICE_ID`、`YZ_DEVICE_NAME`、`YZ_APP_VERSION`、`YZ_SYS_VERSION` 等可覆盖协议头；`YZ_SANDBOX_UTC_WINDOW` 调整沙箱时钟容差；`AMAP_WEB_KEY`/`AMAP_SECURITY_CODE` 供前端地图使用。默认设备 ID 为全零占位，不包含任何真实设备指纹。

### 5.4 前端

- 零构建模块化原生架构：`theme.css`（深浅双主题 CSS 变量）+ `shared.js`（`window.YZShared`：fetch 解析、Toast、确认弹窗、主题切换、滑块填充）+ `quick.*`（默认首页 `/`）+ `studio.*` / `studio_fallback.js` / `studio_canvas.js` / `studio_api.js`（高级工作台 `/studio.html`，无内联 `<style>` / `<script>` / `style=`）。
- 静态响应统一附加 `Cache-Control: no-store`，避免升级后 iframe（`#phoneFrame`）或浏览器复用旧版 HTML/JS 缓存。
- 生产推送任务 `handle_prod_push` 将 `push.push_session_bundle(..., progress_cb=...)` 实时写入 `_PROD_JOBS[job_id]['progress']`，`GET /api/push/prod/status` 返回真实已完成批次数、总批次数、预估时长与最近批次状态。
- WebUI（`quick.js` / `studio.html` / `studio.js` / `studio_fallback.js`）、`server/generation.py` 与 Android `RunParams` 统一默认参数：`pace_jitter = 0.08`、`cadence = 150`、`cadence_jitter = 0.06`、`pause_prob = 0.42`。
- API 容错：非 JSON 响应统一 `parseJsonResponse` 提示 HTTP 状态/Content-Type/片段；旧版同步后端（无 `job_id`）兼容直接展示回执。
- 按项目要求，生产地址预设为 HFUT `http://210.45.246.53:8088/m-api/`（默认选中）与应用层 `https://sports.aiyyd.com:9011/api/`，本机沙箱保留为第三选项。

## 6. 测试策略

- `scripts/check.py`：全仓静态编译、9 个前端 JS `node --check`、预设完整性、密钥/本机路径/ADB 序列号与 `real_runs.json` 脱敏不变量；
- `tests/test_structure.py`：文件结构、前端外链约束、无生产主机预填、包导出、默认回环、健康文件齐全；
- `tests/test_web.py`：真实 HTTP 集成（静态资源、ping、状态、防缓存、未知路由 JSON 404、generate、Host 校验 403、生产任务进度）；
- `tests/test_core.py` / `tests/test_validator_tiers.py`：13 条脱敏基线零误报、Tier 1–4 校验回归、T4 顺序、manageList index、OSM 避障、节奏护栏；
- `tests/test_crypto.py` / `tests/test_capture.py`：纯 Python 国密（含可选 Java Hutool 跨语言互操作）、局域网 HTTP 代理抓包与 `CONNECT` 透传、SSRF 防护；
- `tests/test_sandbox.py` / `tests/test_cli.py`：本地回环 SM2/SM4 沙箱 check + push 全流程、统一 CLI smoke；
- `android/app/src/test/`（5 suites，20 tests）：`TunTcpCaptureForwarderTest`（含 `bind` 先于 `protect()`、`protect()==false` 降级与 `targetHostFilter`）、`YunzhiCryptoTest`、`CaptureParserTest`、`YunzhiClientTest`、`StadiumRouteEngineTest`（含每局波动确定性、边界配速与旧 JSON 迁移）。
