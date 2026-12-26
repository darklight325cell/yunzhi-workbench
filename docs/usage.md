# 使用指南

所有命令都可以通过 `yunzhi-workbench <command> --help` 查看完整参数。

## 0. 小白一键上传（默认首页）

1. 下载对应平台 Release 包（Windows `.zip` / macOS `.zip` / Linux `.tar.gz`），解压后双击 `YunzhiWorkbench.exe`（或 `start.bat` / `start.command` / `start.sh`）。默认纯 Python 国密加密，无需安装 Python 或 Java。
2. 浏览器自动打开 `http://127.0.0.1:8765/`（一键上传页 `quick.html`）。
3. 点击「**开启自动抓包**」（手机与电脑连同一 Wi-Fi，按提示填代理 IP/端口刷新 App，抓到后自动填表并关闭代理），或手动粘贴抓包内容 / 单个 `ACCESS_TOKEN`。
4. 抓包没有机型信息时，可在下拉框选择内置机型（默认 `HONOR(XXX-AN10)`）。
5. 勾选确认 → 点击「**开始一键上传**」→ 等待约 11–13 分钟（2 km、T3、基准配速 `6.2` / 步频 `150`、自带 `±8%` / `±6%` 自然波动，页面实时显示已上报批次与剩余时间）。

- 上传目标内置为 HFUT：`http://210.45.246.53:8088/m-api/`；抓包中的 token/deviceId/deviceName/version/sysVersion/User-Agent 优先使用。
- 只填单 key 时：deviceId 每次随机生成 64 位 hex；机型/版本取自下拉选择。
- 高级功能：点页面底部链接或访问 `http://127.0.0.1:8765/studio.html`。

## 0.1 Android 原生客户端一键使用

1. 从 [Releases](../../releases) 下载 `YunzhiWorkbench-v1.3.1-Android.apk` 并安装（Android 8.0+；若曾安装过本地编译 debug 包，切换前请先卸载旧签名包）。
2. 点「**开启一键自动抓包**」并授权系统 VPN → 打开「云运动」刷新首页 → 抓到凭据后自动回填并收尾关闭隧道（免 Root、免装 CA 证书）。
3. 点击「**预检凭据与任务规则（只读·不写库）**」校验 Token 并同步学校围栏/打卡点/最低里程。
4. 核对 Step 03 **锁定轨迹预览 + 6 项达标门禁**（所见即所传；可在精调页调整配速/用时波动与步频波动）。
5. 勾选确认 → 开始前台保活实时上传；合格完成后会自动切换新种子并重置确认勾选框。详见 [android/README.md](../android/README.md)。

## 1. 启动工作台

```bash
yunzhi-workbench web [--host 127.0.0.1] [--port 8765] [--no-browser]
```

- 浏览器打开 `http://127.0.0.1:8765/`（根路径为一键上传页 `quick.html`）；高级工作台在 `http://127.0.0.1:8765/studio.html`。
- 手机详情复刻页：`http://127.0.0.1:8765/index.html`。
- 若端口被占用，服务会直接提示并以退出码 2 退出（不会静默双开）。
- 若页面样式异常，先 `Ctrl+F5` 硬刷新；若静态资源 404，请确认使用的是新版 `yunzhi-workbench web`。

工作台功能（顶部可一键切换深色遥测 / 浅色实验室主题，右侧为四标签检视器）：

1. **生成与体检（体检波形）**：左栏设置场景（`stadium` 400m 田径场 / `campus_osm` 校园 OSM 越野）、抽选打卡点数、目标里程/配速/步频与路径锚点，点击「生成与体检」查看 Tier 1~4 体检卡片、HiDPI 配速/步频交互波形图与上传时间轴。
2. **沙箱收发与只读查询（沙箱）**：默认目标为内置沙箱（`http://127.0.0.1:<当前端口>/m-api/`），支持一键收发、参数化测试服探测以及只读拉取规则/历史记录，不访问外部网络。
3. **离线导出与 CLI（导出）**：导出 GeoJSON、会话 Bundle JSON、上游 Config JSON 以及等效 `yunzhi-workbench` CLI 命令。
4. **生产推送（生产推送）**：预设 HFUT / 应用层两个生产目标，支持 JSON / cURL / 请求头智能解析与实时批次进度，仅在你勾选确认并二次弹窗确认后触发；也可切换本机沙箱演练。

## 2. 环境自检

```bash
yunzhi-workbench doctor
yunzhi-workbench doctor --json
```

检查 Python 版本、依赖（requests / gmssl / numpy / scipy / scikit-learn）、Java、jars、webui、`YZ_TOKEN` 是否设置（已脱敏）。退出码 0=可用，1=Python 过低，2=依赖缺失。

## 3. 离线生成轨迹 / Bundle

```bash
yunzhi-workbench run --help

# 离线生成 2km 默认轨迹并导出 bundle/预览
yunzhi-workbench run --offline --seed 1 \
  --dump-bundle session_bundle_1.json --preview route_preview.geojson

# 指定距离/配速/步频/抽选点数
yunzhi-workbench run --offline --route real --ra-type T3 --distance 3000 \
  --pace 6.2 --pace-jitter 0.08 --cadence 150 --cadence-jitter 0.06 \
  --select-checkpoints 5 --seed 2026 \
  --dump-bundle session_bundle_2026.json
```

常用参数：`--offline`（纯离线）、`--seed`、`--distance`（米）、`--pace`（min/km）、`--cadence`（spm）、`--sample-seconds`、`--pause-prob`、`--select-checkpoints`、`--device-profile`、`--start-point`、`--via-points`、`--end-point`、`--lane-mode`、`--time-mode`、`--start-time`、`--dump-bundle`、`--preview`。

> 非回环目标只允许 realtime 节奏（节奏护栏）；离线生成不受影响。

## 4. 本地国密沙箱

```bash
# 独立沙箱服务（默认 127.0.0.1:8766，仅本地）
yunzhi-workbench mock --port 8766
```

- 支持 `--allow-lan`（显式允许局域网/容器）。
- 支持 `--clock "2026-11-27 15:00:00"` 固定测试时钟。
- 工作台自身内嵌了沙箱（`/m-api/*` 由 `StudioHandler` 处理），因此只启动 `yunzhi-workbench web` 也可以使用「一键生成 + 收发」。

## 5. 推送 Bundle

```bash
# 只读检查
yunzhi-workbench push --bundle session_bundle_1.json \
  --base http://127.0.0.1:8766/m-api/ --token TEST_SERVER_TOKEN --check

# 真实推送到本地沙箱
yunzhi-workbench push --bundle session_bundle_1.json \
  --base http://127.0.0.1:8766/m-api/ --token TEST_SERVER_TOKEN --send

# 用配置文件
yunzhi-workbench push --config examples/push_config.example.json --bundle ... --check
```

- 默认 `--base` 为 `http://127.0.0.1:8766/m-api/`，默认 `key_profile=sandbox`。
- 非回环目标必须 `--allow-non-test-target`，且强制 realtime 节奏；已知生产主机默认拦截。
- 支持 `--request-json` / `--use-capture-url` 从抓包样例提取身份（样例见 `examples/request.capture.example.json`）。
- 未传 `--check` / `--send` 时为 dry-run 预检，不发网络请求。

## 6. 自适应闭环

```bash
yunzhi-workbench adaptive demo --out work_dir/adaptive_demo
yunzhi-workbench adaptive stats --history-dir tasks_else --out work_dir/profile.json
yunzhi-workbench adaptive plan --profile work_dir/profile.json
yunzhi-workbench adaptive loop --history-dir tasks_else --out work_dir/adaptive_run
yunzhi-workbench adaptive selfcheck
```

`fetch` 是唯一联网子命令（只读接口，需要 `YZ_TOKEN`）；本模块没有上传能力。

## 7. 四级校验

```bash
yunzhi-workbench validate --out validation_report.json
yunzhi-workbench validate --real-json path/to/real_runs.json --seed 2026 --out report.json
```

默认使用包内 `assets/data/real_runs.json`（13 条已脱敏基线记录，合成 2024 日期）做基线对照。退出码 1 表示 `overall_passed=False`。

## 8. 清理测试记录

```bash
yunzhi-workbench cleanup --base http://127.0.0.1:8766/m-api/ --token TEST_SERVER_TOKEN --id 1 2 3
```

默认 dry-run；真正执行需 `--execute`；非回环目标还需 `--allow-non-test-target`。部分后端未实现删除接口（404），脚本保留用于有该接口的后端。

## 9. 环境变量

| 变量 | 说明 |
|---|---|
| `YZ_BASE` | `run` 默认目标基址（默认 HFUT `http://210.45.246.53:8088/m-api/`，可覆盖） |
| `YZ_TOKEN` | ACCESS_TOKEN（只读/联网命令才使用） |
| `YZ_DEVICE_ID` / `YZ_DEVICE_NAME` | 设备头（默认全零占位 / `HONOR(XXX-AN10)`） |
| `YZ_APP_VERSION` / `YZ_SYS_VERSION` | App / 系统版本头 |
| `YZ_PUSH_BASE` / `YZ_PUSH_TOKEN` / `YZ_PUSH_KEY_PROFILE` | `push` 默认配置 |
| `YZ_PUSH_PUB_KEY` / `YZ_PUSH_PRIV_KEY` / `YZ_PUSH_AUTH_KEY` | 覆盖加密材料 |
| `YZ_PROD_CONFIRM` | Web 生产推送 confirm 口令 |
| `YZ_SANDBOX_UTC_WINDOW` | 沙箱 UTC 窗口容差（秒，默认 300） |
| `AMAP_WEB_KEY` / `AMAP_SECURITY_CODE` | 可选高德 JS API（前端地图） |
| `YZ_CRYPTO_BACKEND` | 国密后端：`python`（默认纯 Python `gmssl`，免 Java）/ `java`（旧版回退） |
| `JAVA_EXE` | 仅 `YZ_CRYPTO_BACKEND=java` 时使用的 Java 路径 |

## 10. 常见问题

- **启动报端口占用**：旧进程还在运行。Windows: `netstat -ano | findstr :8765` 找到 PID，`taskkill /PID <pid> /F`；Linux/macOS: `lsof -i :8765`。
- **需要使用旧版 Java 加密桥时**：安装 JDK 17+，设置 `YZ_CRYPTO_BACKEND=java`（可选 `JAVA_EXE`）；默认纯 Python 后端无需 Java。
- **浏览器页面仍是旧版**：`Ctrl+F5`；并确认没有旧版服务占用同一端口。
- **`/api/generate` 返回错误**：查看响应中 `validation.tier1.issues`；`seed` 可复现问题，便于提交 Issue。
