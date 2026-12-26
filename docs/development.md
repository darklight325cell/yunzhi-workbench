# 开发指南

## 环境

- Python 3.9+（CI 覆盖 3.9–3.12，默认纯 Python `gmssl` 加密无需 Java），Node.js（仅用于 `scripts/check.py` 检查前端 JS，可选）
- JDK 17+（可选，仅在 Python 3.12 CI 与本地运行 Hutool 跨语言互操作测试时使用）

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
python -m pytest
python -m ruff check src tests
python scripts/check.py
```

## 目录约定

- Python 源码全部在 `src/yunzhi_workbench/`（src layout），测试在 `tests/`；
- 资源文件使用 `paths.py` 的常量定位，不写死相对路径或旧目录；
- 前端源码唯一位置 `src/yunzhi_workbench/webui/`（包数据），不要在其他目录放副本；
- 新 CLI 子命令：在 `src/yunzhi_workbench/cli.py` 的 `COMMANDS` 注册，模块 `main(argv=None)` 接受参数列表；
- 新资源：放 `assets/` 并在 `pyproject.toml` 的 `package-data` + `MANIFEST.in` 中声明。

## 分支与提交

- 从 `main` 切分支：`feat/xxx`、`fix/xxx`、`docs/xxx`；
- 提交信息使用 Conventional Commits 风格：`feat: ...`、`fix: ...`、`docs: ...`、`test: ...`、`chore: ...`；
- 每个提交保持可运行、测试通过；
- 不提交日志、临时导出、个人数据或真实目标地址。

## PR 检查清单

- [ ] `python -m pytest` 全部通过（66 tests）
- [ ] `python -m ruff check src tests` 通过
- [ ] `python scripts/check.py` 通过（覆盖 Python 编译、全部 9 个前端 JS 语法与全仓隐私/脱敏不变量）
- [ ] 若改动 `android/`：`cd android && ./gradlew testDebugUnitTest assembleDebug` 通过（20 JVM tests）
- [ ] 新功能有测试；文档/CHANGELOG 已更新
- [ ] 没有提交敏感数据、真实主机/账号、APK/密钥或临时文件
- [ ] 默认网络行为仍为 loopback；新增外联需显式开关并说明风险

## Android 客户端构建与测试

- 目录：`android/`（独立 Kotlin + Jetpack Compose + Gradle 9.7 工程，`compileSdk = 37`，`minSdk = 26`）
- 需要 JDK 17+（CI 使用 Temurin JDK 21）与 Android SDK；CI 自动使用预装 `$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager` 接受协议（不使用已废弃旧包的 `setup-android@v3`）。

```powershell
cd android
.\gradlew.bat --no-configuration-cache testDebugUnitTest assembleDebug
```

工作流：[.github/workflows/android-ci.yml](../.github/workflows/android-ci.yml)。

## 多端桌面与安卓发布流水线

```bash
pip install pyinstaller
python scripts/build_release.py          # 默认纯 Python 免 Java 构建
# Windows/macOS 输出 .zip，Linux 输出 .tar.gz
# 仅在需要旧版 JRE 时才传: --with-java-runtime
```

- `packaging/launcher.py`：可执行文件入口，等价于 `yunzhi-workbench web`（自动打开 `/`）。
- `packaging/README-使用说明.txt`：随包中文使用说明。
- 打包默认排除 `scipy`/`sklearn` 以及 `runtime/`/`assets/jars/`，大幅缩小包体。
- GitHub 上推送 `v*` tag 会触发 `.github/workflows/release.yml`：Windows、Linux 与 Android APK 为必选发布产物；`macos-latest` 以 `continue-on-error: true` 作为可选任务，避免托管 arm64 资源池拥堵阻塞发布。

## 发布流程（维护者）

1. 同步更新 `src/yunzhi_workbench/__init__.py`、`pyproject.toml`、`android/app/build.gradle.kts`（`versionCode` / `versionName`）、`.github/workflows/release.yml` fallback tag 与 `CHANGELOG.md`；
2. 本地跑通 `python scripts/check.py`、`python -m ruff check src tests`、`python -m pytest` 及 `android/` Gradle 单测与构建；
3. 打 annotated tag：`git tag -a vX.Y.Z -m "Yunzhi Workbench vX.Y.Z"`，推送 `main` 与标签触发自动发布；
4. 发布后核对 GitHub Releases 页面与产物完整性，必要时下架含缺陷的旧版 Release。

## 已知设计取舍

- 默认加密由 `core/crypto.py` 纯 Python `gmssl` 承担；`assets/jars/` 仅保留在源码仓库供 Hutool 跨语言互操作回归与 `YZ_CRYPTO_BACKEND=java` 回退使用，不再打进桌面发布包。
- 旧版 `deliverable/` 交付档案不在本仓库中；工作台版本（`yunzhi-workbench`）为独立 GitHub 仓库，旧 `yunzhi-run-page` 仅作历史存档。
- `presets.js`、`mapdata.js` 含大量演示数据；修改时注意同步测试的最小长度断言。
