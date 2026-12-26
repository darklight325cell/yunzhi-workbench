# Yunzhi Workbench

[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](#安装)
[![Android 8.0+](https://img.shields.io/badge/Android-8.0%2B-3DDC84?logo=android&logoColor=white)](android/README.md)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Tests: pytest](https://img.shields.io/badge/Tests-pytest-0A9EDC?logo=pytest&logoColor=white)](#测试与质量)
[![Release v1.3.1](https://img.shields.io/badge/Release-v1.3.1-blue)](#成品下载与一键使用)

> 云运动 v4 轨迹生成 · 四级端到端校验 · 纯 Python / 原生 Kotlin 国密 · 桌面与安卓双端免 Root 抓包
> 支持**桌面端本地工作台**与**手机端原生 Android 客户端**，粘贴抓包/单 key 或免 Root 自动抓包即可一键上传的跑步轨迹仿真与协议研发工具包。

![Yunzhi Workbench 一键上传页](docs/images/quick-page.png)

## 成品下载与一键使用

从 [Releases](../../releases) 下载对应平台包（当前最新 **`v1.3.1`**）：

- **Android 原生客户端**：`YunzhiWorkbench-v1.3.1-Android.apk`（约 20 MB，Android 8.0+，免电脑、免 Root、免装 CA 证书，详见 [android/README.md](android/README.md)）
- **桌面免 Java 版**：`YunzhiWorkbench-v1.3.1-Windows-x64.zip` / `YunzhiWorkbench-v1.3.1-Linux-x64.tar.gz`（macOS 为 CI 可选构建包；均采用纯 Python `gmssl` 国密，**无需安装 Python 或 Java**）

桌面端解压后双击 `YunzhiWorkbench.exe`（或 `start.bat` / `start.command` / `start.sh`），浏览器会自动打开 <http://127.0.0.1:8765/>：

1. 开启**局域网自动抓包**，或粘贴**抓包内容**（整段 `request.json` / cURL / 请求头）/ **只填一个 `ACCESS_TOKEN`**；
2. 抓包未带机型时，在下拉框选一个内置机型（不选则默认 `HONOR(XXX-AN10)`）；
3. 勾选确认 → 点击「**开始一键上传**」，内置目标为 HFUT `http://210.45.246.53:8088/m-api/`（默认 2 km、T3、基准配速 `6.2` / 步频 `150`，自带每局配速 `±8%` 与步频 `±6%` 自然波动，实时节奏约 11–13 分钟）。

- **抓包优先**：抓包里的 `token / deviceId / deviceName / version / sysVersion / User-Agent` 会直接使用；只有单 key 时，deviceId 随机生成 64 位 hex，机型取下拉选择。
- **完全免 Java**：默认纯 Python `gmssl` 国密加密（不再捆绑 `runtime/` JRE 与 `assets/jars/`）；高级功能可点页面底部「打开高级工作台」或访问 `/studio.html`。
- 记录创建后不可删除；请确认填写正确后再点击上传。


## 功能特性

- **图形化参数工作台**（`src/yunzhi_workbench/webui/`）：三栏布局（参数 / 地图+手机实景 / 右侧四标签检视器：体检波形 / 沙箱 / 导出 / 生产推送），统一深浅双主题切换（`theme.css`）、HiDPI 交互波形图、田径场与校园 OSM 越野、T1/T3/T4 打卡规则、随机种子与实时同步预览。
- **v4 轨迹合成引擎**（`core/route.py`）：400m 跑道流形 + OSM 建筑/水体避障、跑走两态生物力学、GNSS 滤波、IEEE-754 float32 里程与配速格点、动态打卡表。
- **四级端到端校验**（`core/validator.py`）：Tier 1 协议量化指纹、Tier 2 物理/草坪门禁、Tier 3 统计与频谱、Tier 4 C2ST 红蓝对抗；支持对真实基准（13 条记录）做零误报回归。
- **本地国密沙箱**（`core/mock_server.py`）：`SM2 + SM4 + Gzip + MD5 sign` 完整收发闭环，默认仅监听 `127.0.0.1:8766`，不写任何外部服务。
- **会话 Bundle 组装**（`core/session.py`）：headers / start / splitPointCheating 批次 / isStandard / finish 一次生成，可导出 JSON。
- **自适应闭环**（`core/adaptive.py`）：只读拉取历史 → 统计画像 → 参数规划 → 本地回环迭代收敛。
- **纯 Python 国密加密**（`core/crypto.py`）：默认以纯 Python `gmssl` + `secrets` CSPRNG 实现与 Hutool 字节级兼容的 `SM2(C1C3C2) + SM4-ECB + Gzip + MD5 sign`，**彻底免 Java/JRE**（可用 `YZ_CRYPTO_BACKEND=java` 回退至旧版 Java 桥）。
- **局域网一键自动抓包**（`server/capture.py`）：面向 HFUT 明文 HTTP `/m-api/` 的临时按需代理，免 Root、免装 CA 证书；抓到凭据或 3 分钟超时自动关闭，HTTPS 流量原样透传不解密。
- **原生 Kotlin Android 客户端**（`android/`）：独立在手机端完成免 Root `VpnService` 透明分流抓包（`210.45.246.53/32`、`bind()` 后 `protect()`、IPv4 DNS 过滤、抓包防冻结 WakeLock）、只读 `run/getHomeRunInfo` 规则预检、**预览即上传** 4 步管线与 6 项达标门禁、原生 BouncyCastle `SM2/SM4` 加密、前台保活实时 1Hz 上传 HUD，以及上传完成后自动换种子。
- **每局自然波动**：WebUI 与 Android 端统一默认 `pace_jitter = ±8%`、`cadence = 150 spm`、`cadence_jitter = ±6%`、`pause_prob = 0.42`（与 Python `route.py` 对齐），每次生成都有独立的用时/配速与步频起伏，且同一 seed 下预览与上传完全一致。
- **小白一键页**（`quick.html/.css/.js`）：一键开启自动抓包 / 粘贴抓包 / 拖入文件 / 一键粘贴剪贴板或单 key → 自动识别 → 选择机型卡片 → 一键上传 HFUT（实时显示后端批次进度）。
- **安全护栏**：服务只回环绑定、端口独占、请求 Host/Origin 校验、生产推送需显式 confirm + 页面勾选、密码学相关常量均可由环境变量覆盖。
- **双前端**：`quick.html` 小白一键页 + `studio.html` 高级工作台 + `index.html` 1:1 手机详情复刻页；响应式布局适配窄窗口/浏览器高倍缩放。

## 安全边界

- Web 服务只绑定 `127.0.0.1`（代码内 `_is_loopback_host` 强校验），浏览器只在本机访问页面。
- 所有生成/校验/演示命令均**离线**执行，不发起任何网络请求。
- 按项目要求，页面内置 **HFUT 生产目标** `http://210.45.246.53:8088/m-api/` 与 `https://sports.aiyyd.com:9011/api/` 预设；只有你在「一键生成并上传」/「推送到生产」勾选确认并点击后才会向生产发请求，**新增记录不可删除**。高级工作台仍保留本地沙箱（`127.0.0.1:8766`）供演练。
- CLI `push` 默认目标仍为本地沙箱 `http://127.0.0.1:8766/m-api/`；访问外部目标需显式参数。
- 默认设备 ID 为 64 个 0 占位，设备机型为 `HONOR(XXX-AN10)`；合成记录使用**用户粘贴的抓包内容**或随机 deviceId + 内置机型，不包含作者真实设备指纹；`assets/data/real_runs.json` 已脱敏为 **13 条有效基线记录**（`RUN_01…RUN_13`，日期整体平移至虚构的 2024 年 3–5 月并打乱顺序，统一 `school="STADIUM_400M"`、`deviceName="HONOR(XXX-AN10)"`、`sysEdition="Android_15"`、`appEdition="3.6.8"`、`remake="0|{}"`），且已通过历史重写移除旧样本。
- 全仓防泄露检查由 `scripts/check.py` 守卫（覆盖 `src/`、`android/`、`docs/`、`examples/`、`tests/`、`scripts/`、`packaging/`、`.github/` 与根目录文件）。
- 协议公钥/密钥是逆向协议常量，可通过环境变量覆盖。
- **仅供学习、研究与已获授权的自有环境测试使用**。请勿在未授权情况下对任何生产服务使用上传/推送功能。

## 安装

- **小白用户**：直接下载对应平台发布包即可（Windows `.zip` / macOS `.zip` / Linux `.tar.gz`），**无需安装 Python 或 Java**。

从源码运行/开发：需要 Python **3.9+**（已默认使用纯 Python `gmssl` 加密，**无需 Java**；仅当显式设置 `YZ_CRYPTO_BACKEND=java` 或跑 Hutool 跨语言互操作测试时才需要 JDK 17+）。

```bash
git clone https://github.com/<your-account>/yunzhi-workbench.git
cd yunzhi-workbench
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
yunzhi-workbench doctor
```

依赖：`requests`、`gmssl`、`numpy`、`scipy`、`scikit-learn`；开发依赖：`pytest`、`ruff`。
Windows 也可以 `pip install -e .` 后直接使用 `yunzhi-workbench` 命令。

## 快速开始

```bash
# 1) 启动工作台（默认 http://127.0.0.1:8765/）
yunzhi-workbench web
# 或指定端口 / 不自动打开浏览器
yunzhi-workbench web --port 8765 --no-browser

# 2) 环境自检（只读）
yunzhi-workbench doctor

# 3) 离线生成一份轨迹 + 会话 Bundle
yunzhi-workbench run --offline --seed 1 --dump-bundle session_bundle_1.json --preview route_preview.geojson

# 4) 启动独立国密沙箱（可选；工作台自身也内嵌沙箱）
yunzhi-workbench mock --port 8766

# 5) 把 bundle 推到本地沙箱（先 --check 后 --send）
yunzhi-workbench push --bundle session_bundle_1.json --base http://127.0.0.1:8766/m-api/ --check
yunzhi-workbench push --bundle session_bundle_1.json --base http://127.0.0.1:8766/m-api/ --send

# 6) 跑四级校验 / 自适应闭环
yunzhi-workbench validate --out validation_report.json
yunzhi-workbench adaptive demo
```

`python -m yunzhi_workbench <command>` 与 `yunzhi-workbench <command>` 等价；每个子命令都支持 `--help`。

### 图形化工作台

| 页面 | 地址 | 说明 |
|---|---|---|
| 一键上传（默认首页） | <http://127.0.0.1:8765/> | 粘贴抓包/单 key → 生成 → 上传 HFUT |
| 高级参数工作台 | <http://127.0.0.1:8765/studio.html> | 参数 → 生成 → 四级体检 → 导出 / 沙箱收发 / 更多机型 |
| 手机详情复刻页 | `/index.html` | 1256×2808 设计尺度 1:1 预览，可携带轨迹跳转 |
| 只读接口 | `/api/ping` | 场景/设备配置 + 进程指纹（pid/started_at/code_mtime） |

> 窄窗口或浏览器放大时页面会自动切换单列布局（见 [docs/images/responsive.webp](docs/images/responsive.webp)）。如果加载到旧样式，请 `Ctrl+F5` 强制刷新。

## CLI 命令一览

| 命令 | 作用 |
|---|---|
| `yunzhi-workbench web` | 启动本地 Web 工作台（默认 `127.0.0.1:8765`） |
| `yunzhi-workbench mock` | 启动独立本地沙箱服务（默认 `127.0.0.1:8766`） |
| `yunzhi-workbench run` | 轨迹合成 + 会话 Bundle 组装 / 导出、只读查询 |
| `yunzhi-workbench push` | 将 Bundle 推送到本地沙箱或指定可控目标 |
| `yunzhi-workbench adaptive` | 拉取→统计→规划→迭代的自适应闭环 |
| `yunzhi-workbench validate` | 四级端到端校验与对抗基准 |
| `yunzhi-workbench cleanup` | 删除测试记录（默认 dry-run，需显式执行） |
| `yunzhi-workbench doctor` | 环境自检（只读） |

## 环境变量

| 变量 | 默认值 | 说明 |
|---|---|---|
| `YZ_BASE` | `http://210.45.246.53:8088/m-api/` | `run` 默认目标基址（HFUT；可用环境变量覆盖） |
| `YZ_TOKEN` | 空 | 读取 / 宿主要求的 ACCESS_TOKEN（只在显式联网命令中使用） |
| `YZ_DEVICE_ID` / `YZ_DEVICE_NAME` | 全零占位 / `HONOR(XXX-AN10)` | 设备指纹（默认值非真实设备） |
| `YZ_APP_VERSION` / `YZ_SYS_VERSION` | `3.6.8` / `17` | 版本头 |
| `YZ_PUSH_BASE` / `YZ_PUSH_TOKEN` | 本地沙箱 / `TEST_SERVER_TOKEN` | `push` 默认目标 |
| `YZ_PUSH_KEY_PROFILE` | `sandbox` | 密钥档位：`sandbox` / `official` |
| `YZ_PROD_CONFIRM` | `PRODUCTION_WRITE_CONFIRMED` | 页面/接口生产推送确认口令 |
| `YZ_SANDBOX_UTC_WINDOW` | `300` | 沙箱允许的时钟偏差（秒） |
| `AMAP_WEB_KEY` / `AMAP_SECURITY_CODE` | 空 | 可选高德 JS API 配置（前端地图） |
| `YZ_CRYPTO_BACKEND` | `python` | 国密加密后端：`python`（默认纯 Python `gmssl`，免 Java）/ `java`（旧版 Hutool 桥回退） |
| `JAVA_EXE` | 自动探测 | 仅 `YZ_CRYPTO_BACKEND=java` 时使用的 Java 路径 |

更多变量见 `yunzhi-workbench <command> --help` 与 [docs/usage.md](docs/usage.md)。

## HTTP API（工作台）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | 一键上传页面（`quick.html`） |
| GET | `/studio.html` | 高级参数工作台（`studio.html`） |
| GET | `/theme.css`、`/shared.js`、`/quick.html`、`/quick.css`、`/quick.js`、`/studio.html`、`/studio.css`、`/studio_fallback.js`、`/studio_canvas.js`、`/studio_api.js`、`/studio.js`、`/index.html`、`/map_adapter.js`、`/mapdata.js`、`/presets.js` | 静态白名单资源（包内 `webui/`，统一带 `Cache-Control: no-store` 防旧缓存） |
| GET | `/api/ping` | 能力/场景/设备配置 + 进程指纹 + 目标预设 `targets{hfut,app_layer,sandbox}` |
| POST | `/api/quick/parse` | 解析抓包输入（JSON / cURL / 请求头 / 单 token）→ token/device 字段 |
| GET | `/api/capture/status` | 局域网自动抓包代理状态 / 实时请求计数 / 已捕获凭据 |
| POST | `/api/capture/start`、`/api/capture/stop`、`/api/capture/clear` | 按需开启/关闭/清空临时局域网 HTTP 自动抓包代理 |
| GET | `/api/sandbox/status`、`/api/sandbox/last-request` | 内置沙箱状态 / 最近抓包回显 |
| GET | `/api/push/prod/status?id=…` | 生产推送后台任务轮询（JSON） |
| POST | `/api/generate` | 生成轨迹 + Bundle + Tier 1/2/3 指标 |
| POST | `/api/sandbox/check`、`/api/sandbox/push`、`/api/oneclick` | 本地沙箱收发 |
| POST | `/api/push/prod` | 生产推送（必须显式 confirm；后台 job） |
| POST | `/api/rules`、`/api/history` | 只读查询（内置沙箱） |
| POST | `/api/sandbox/reset` | 重置内置沙箱状态 |
| * | 未匹配的 `/api/*` | JSON 404（不会返回 HTML） |

请求体上限 5MB；POST JSON 需 `Content-Type: application/json`；非回环 `Host`/`Origin` 会被拒绝（403）。详见 [docs/architecture.md](docs/architecture.md)。

## 项目结构

```
yunzhi-workbench/
├─ src/yunzhi_workbench/
│  ├─ __init__.py / __main__.py / cli.py / doctor.py / paths.py
│  ├─ core/            # crypto 纯Python国密 · route 合成 · session 组装 · validator 四级校验 · osm · mock_server · push · adaptive · query · cleanup
│  ├─ server/          # HTTP 服务：server / generation / sandbox / prod / capture / state / utils
│  ├─ webui/           # theme.css · shared.js · quick.*（一键页）· studio.* + studio_{fallback,canvas,api}.js（高级工作台）· index.html · map_adapter.js · mapdata.js · presets.js
│  └─ assets/          # osm_big.xml · data/real_runs.json · jars/（SM2/SM4 Java 加密桥）
├─ android/           # 原生 Kotlin + Compose 安卓客户端（免 Root VPN 抓包 / BouncyCastle 国密 / 前台保活）
├─ tests/             # 结构 / Web 集成 / 核心 / 加密 / 抓包 / 校验层级 / CLI 测试
├─ docs/              # 架构、使用、开发文档 + 截图
├─ examples/          # 示例配置 / 抓包样例 / 校园围栏
├─ scripts/           # check.py（全仓静态与隐私门禁）· build_release.py（纯 Python 免 Java 桌面打包）
├─ packaging/         # launcher.py · README-使用说明.txt
├─ .github/           # workflows/{ci,android-ci,release}.yml、Issue / PR 模板
├─ pyproject.toml / MANIFEST.in / requirements*.txt
├─ README.md / LICENSE / CHANGELOG.md / CONTRIBUTING.md / SECURITY.md / CODE_OF_CONDUCT.md
└─ Makefile / .editorconfig / .gitignore / .gitattributes
```

## 测试与质量

```bash
# Python 与前端静态/隐私校验
python -m pytest            # 结构 + HTTP 集成 + 核心回归 + 国密 + 抓包 + CLI（66 tests）
python -m ruff check src tests
python scripts/check.py     # 编译全部 Python、检查全部 9 个前端 JS、全仓隐私与脱敏断言

# Android 单元测试（需 JDK 17+ 与 Android SDK）
cd android && ./gradlew testDebugUnitTest   # 20 JVM tests（5 suites）
```

CI 配置见 [.github/workflows/ci.yml](.github/workflows/ci.yml)（Python 3.9–3.12）、[.github/workflows/android-ci.yml](.github/workflows/android-ci.yml) 与 [.github/workflows/release.yml](.github/workflows/release.yml)（Windows / Linux / Android 必选发布，`macos-latest` 可选构建）。

## 文档

- [Android 原生客户端（免 Root 抓包 / 原生国密）](android/README.md)
- [架构与数据流](docs/architecture.md)
- [使用指南（CLI / API / 参数）](docs/usage.md)
- [开发与贡献](docs/development.md)
- [安全策略与负责任使用](SECURITY.md)
- [变更记录](CHANGELOG.md)
- [贡献指南](CONTRIBUTING.md) · [行为准则](CODE_OF_CONDUCT.md)

## 许可

[MIT](LICENSE) © 2026 Yunzhi Workbench Contributors

> 本项目与任何学校、运动 App 或地图服务商无关联；所有轨迹、设备与协议常量仅用于本地仿真与研究。地图底图由第三方服务提供，需遵守其使用条款。
