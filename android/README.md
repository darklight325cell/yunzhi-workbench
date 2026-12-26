# Yunzhi Workbench — Android 客户端（原生 Kotlin + Compose）

在手机本机独立完成 **免 Root 透明分流抓包 → 只读规则预检 → 锁定轨迹/用时/评分核对 → 原生国密 SM2/SM4 加密 → 前台保活实时伴随上传**，无需电脑、无需 Python/Java、无需 Root 或 CA 证书。

## 核心能力与安全护栏

- **原生国密引擎**（`crypto/YunzhiCrypto.kt`）：基于 BouncyCastle 轻量 API 实现与 Hutool 5.8.16 及 Python `core/crypto.py` 字节级兼容的 `SM2(C1C3C2, 0x04 前缀) + SM4-ECB-PKCS7 + Gzip + MD5 sign`；支持 Spring 返回的带引号/转义/换行 Base64 解包与容错去填充，gzip 解压限制 16 MB，不注册全局 Security Provider。
- **v4 400m 田径场物理引擎**（`engine/StadiumRouteEngine.kt`）：对齐 Python `route.py` 的双时钟（`wallMs` carry 补偿 + `uiMs` 滞后）、外道曲率折算（`1 + kap * lat`）、平滑换圈、切弯/绕人/看台多路径、暂停段碰撞减半、`T1` 自由跑空打卡表、线段距离打卡命中与擦边重试，以及非永真 Tier 1/2 本地门禁。
- **只读预检与所见即所得锁定**（`ui/WorkbenchViewModel.kt` + `protocol/YunzhiClient.kt`）：
  - 上传前可点击「预检凭据与任务规则（只读·不写库）」调用 `run/getHomeRunInfo`，校验 Token 有效性并一键同步学校真实任务（`raId`、`raRunArea`、`raType`、最低里程、围栏、打卡点）；
  - **预览即上传**：`RunUploadService` 严格复用 UI 锁定轨迹的 `seed` 与全部物理/任务参数，并在发起 `run/start` 前再次执行 Tier 1/2 与 `06:00–22:00` 北京时间窗口门禁；
  - 零 DNS 语法回环检测、禁用 OkHttp 自动重试（防单次 `uuid` 重放）、动态服务端时钟偏差补偿、`passPointNum` 自动重切片、取消前阻断 `run/finish`。
- **免 Root 自动抓包**（`capture/CaptureVpnService.kt` + `TunTcpCaptureForwarder.kt`）：
  - 纯 Kotlin IPv4/TCP 透明分流转发器（仅路由 `210.45.246.53/32`），零系统代理、免 CA 证书、放行 `AF_INET6` 与动态底层网络回调；
  - 跳过 TLS/443，支持 HTTP/1.1 Keep-Alive 与 `Transfer-Encoding: chunked`，抓到凭据后高优先级提醒并延迟 800ms 收尾关闭。
- **前台保活实时伴随**（`service/RunUploadService.kt`）：`dataSync` 前台服务（含 Android 15 `onTimeout` 安全处理）+ 动态时长 `PARTIAL_WAKE_LOCK` + 通知栏取消按钮；实时 1Hz 遥测 HUD（已耗时 / 下批倒计时 / 模拟里程 / 动态进度画布 / 可展开请求详情与复制日志）。
- **网络安全与凭据存储**：`network_security_config.xml` 将明文 HTTP 严格限制于 `210.45.246.53`、`127.0.0.1`、`localhost`；`CredentialStore` 通过 Android Keystore `AES-256-GCM` 线程安全加密保存凭据（支持密钥损坏自愈）并持久化参数与历史记录。

## 环境要求

- Android **8.0+**（`minSdk = 26`，透明分流抓包不依赖 `setHttpProxy`，全支持版本均可使用）
- 构建环境：JDK 17+（CI 使用 JDK 21）、Android SDK（`compileSdk = 37`, `buildToolsVersion = 36.0.0`）

## 本地构建与测试

```powershell
cd android
.\gradlew.bat testDebugUnitTest assembleDebug
```

产物位于：`android/app/build/outputs/apk/debug/app-debug.apk`。

可通过 USB 调试直接安装：

```powershell
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

## 安全边界与免责声明

- 所有抓包、预检与上传仅在手机本机直连目标服务器完成，不经过任何第三方中转服务器；
- 非回环目标强制 `REALTIME` 实时节奏上传，禁止快传；
- 生产记录创建后不可删除，仅供学习、研究与已获授权的自有环境测试使用。
