package com.yunzhi.workbench.protocol

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.yunzhi.workbench.crypto.YunzhiCrypto
import com.yunzhi.workbench.engine.LonLat
import kotlinx.coroutines.delay
import okhttp3.Call
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.net.URI
import java.nio.charset.StandardCharsets
import java.util.Locale
import java.util.UUID
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.max

enum class PaceMode { REALTIME, BURST }

data class TargetConfig(
    val baseUrl: String = YunzhiClient.HFUT_BASE,
    val token: String,
    val deviceId: String,
    val deviceName: String,
    val appVersion: String = SessionBundleBuilder.DEFAULT_APP_VERSION,
    val sysVersion: String = SessionBundleBuilder.DEFAULT_SYS_VERSION,
    val userAgent: String = "okhttp/4.9.1",
    val pubKeyBase64: String = YunzhiCrypto.PUBLIC_KEY_OFFICIAL,
    val authKey: String = YunzhiCrypto.AUTH_KEY_DEFAULT,
    val paceMode: PaceMode = PaceMode.REALTIME,
)

data class SchoolTaskRule(
    val id: String,
    val raName: String,
    val raType: String,
    val raRunArea: String,
    val minDistanceKm: Double,
    val maxDistanceKm: Double?,
    val cardRangeM: Double,
    val checkpointsRequired: Int?,
    val faceStatus: String,
    val timeWindow: String,
    val fence: List<LonLat>,
    val points: List<LonLat>,
)

data class PreflightReport(
    val ok: Boolean,
    val httpCode: Int?,
    val elapsedMs: Long,
    val message: String,
    val tasks: List<SchoolTaskRule> = emptyList(),
    val schoolId: String = "",
    val userName: String = "",
    val rawSnippet: String = "",
)

data class ApiReply(
    val httpCode: Int?,
    val json: JsonObject? = null,
    val error: String? = null,
    val rawText: String = "",
)

data class UploadStepLog(
    val stage: String,
    val httpCode: Int?,
    val bizCode: String,
    val points: Int = 0,
    val detail: String = "",
    val isError: Boolean = false,
    val tsEpochS: Long = System.currentTimeMillis() / 1000L,
)

data class UploadProgressMeta(
    val completedBatches: Int,
    val totalBatches: Int,
    val step: UploadStepLog,
    val recordId: String = "",
    val startEpochS: Long = 0L,
    val endEpochS: Long = 0L,
    val nextBatchEpochS: Long = 0L,
    val warnContent: String = "",
)

data class PushResult(
    val ok: Boolean,
    val qualified: String?,
    val recordId: String,
    val recordStartTime: String,
    val recordEndTime: String,
    val message: String,
    val steps: List<UploadStepLog>,
)

object YunzhiClient {
    const val HFUT_BASE = "http://210.45.246.53:8088/m-api/"
    const val APP_LAYER_BASE = "https://sports.aiyyd.com:9011/api/"
    const val SANDBOX_BASE = "http://127.0.0.1:8766/m-api/"

    private val JSON_MEDIA = "application/json; charset=utf-8".toMediaType()
    private val IPV4_LOOPBACK = Regex("^127\\.(?:\\d{1,3})\\.(?:\\d{1,3})\\.(?:\\d{1,3})$")
    private val IPV6_MAPPED_LOOPBACK = Regex("^::ffff:127\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}$", RegexOption.IGNORE_CASE)

    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(30, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .retryOnConnectionFailure(false)
        .followRedirects(false)
        .followSslRedirects(false)
        .build()

    /**
     * Zero-DNS syntactic loopback check (`localhost`, `127.0.0.0/8`, `::1`, `::ffff:127.x.x.x`).
     * Safe to call on Android UI thread and immune to DNS-rebinding bypasses.
     */
    fun isLoopback(baseUrl: String): Boolean {
        val raw = baseUrl.trim()
        if (raw.isEmpty()) return false
        val host = runCatching { URI(raw).host?.trim('[', ']')?.lowercase(Locale.US) }.getOrNull() ?: return false
        if (host == "localhost" || host == "::1" || host == "0:0:0:0:0:0:0:1") return true
        if (IPV4_LOOPBACK.matches(host)) {
            return host.split('.').all { seg -> seg.toIntOrNull()?.let { it in 0..255 } == true }
        }
        if (IPV6_MAPPED_LOOPBACK.matches(host)) {
            val tail = host.substringAfterLast(':')
            return tail.split('.').all { seg -> seg.toIntOrNull()?.let { it in 0..255 } == true }
        }
        return false
    }

    fun isValidHttpUrl(baseUrl: String): Boolean {
        val u = runCatching { URI(baseUrl.trim()) }.getOrNull() ?: return false
        val scheme = u.scheme?.lowercase(Locale.US) ?: return false
        return (scheme == "http" || scheme == "https") && !u.host.isNullOrBlank()
    }

    fun enforceUploadPacing(baseUrl: String, paceMode: PaceMode) {
        if (!isLoopback(baseUrl) && paceMode != PaceMode.REALTIME) {
            throw IllegalArgumentException("非回环目标必须使用实时节奏 (REALTIME)，禁止快传")
        }
    }

    fun normalizeBase(url: String): String {
        val trimmed = url.trim()
        if (trimmed.isEmpty()) return ""
        return if (trimmed.endsWith("/")) trimmed else "$trimmed/"
    }

    private fun sanitizeHeader(value: String): String =
        value.replace("\r", "").replace("\n", "").trim()

    fun call(
        cfg: TargetConfig,
        path: String,
        payloadJson: String,
        gzipReq: Boolean = false,
        gzipResp: Boolean = false,
        utcOverride: Long? = null,
        activeCallRef: AtomicReference<Call?>? = null,
    ): ApiReply {
        var httpCode: Int? = null
        var rawSnippet = ""
        return try {
            val base = normalizeBase(cfg.baseUrl)
            if (!isValidHttpUrl(base)) {
                return ApiReply(null, error = "目标 URL 非法: ${cfg.baseUrl}")
            }
            val env = YunzhiCrypto.encryptPayload(payloadJson, gzip = gzipReq, pubKeyBase64 = cfg.pubKeyBase64)
            val bodyObj = JsonObject().apply {
                addProperty("content", env.content)
                addProperty("cipherKey", env.cipherKey)
            }
            val utc = (utcOverride ?: (System.currentTimeMillis() / 1000L)).toString()
            val uuid = UUID.randomUUID().toString().uppercase(Locale.US)
            val cleanSys = SessionBundleBuilder.normalizeSysVersion(cfg.sysVersion)
            val sign = YunzhiCrypto.md5Sign("android", utc, uuid, cfg.authKey)

            val req = Request.Builder()
                .url(base + path.trimStart('/'))
                .post(bodyObj.toString().toRequestBody(JSON_MEDIA))
                .header("token", sanitizeHeader(cfg.token))
                .header("isApp", "app")
                .header("deviceId", sanitizeHeader(cfg.deviceId))
                .header("deviceName", sanitizeHeader(cfg.deviceName))
                .header("version", sanitizeHeader(cfg.appVersion))
                .header("sysVersion", sanitizeHeader(cleanSys))
                .header("platform", "android")
                .header("uuid", uuid)
                .header("utc", utc)
                .header("sign", sign)
                .header("User-Agent", sanitizeHeader(cfg.userAgent).ifBlank { "okhttp/4.9.1" })
                .build()

            val call = httpClient.newCall(req)
            activeCallRef?.set(call)
            try {
                call.execute().use { resp ->
                    httpCode = resp.code
                    val text = resp.body?.string()?.trim().orEmpty()
                    rawSnippet = text.take(200)

                    if (resp.code in 300..399) {
                        val loc = resp.header("Location").orEmpty()
                        return ApiReply(resp.code, error = "收到重定向 HTTP ${resp.code} → $loc，拒绝跟随", rawText = rawSnippet)
                    }
                    if (text.isEmpty() || text.startsWith("<")) {
                        return ApiReply(resp.code, error = "非加密响应（HTTP ${resp.code}）", rawText = rawSnippet)
                    }
                    parseResponseBody(resp.code, text, env.keyBase64, gzipResp)
                }
            } finally {
                activeCallRef?.compareAndSet(call, null)
            }
        } catch (exc: Exception) {
            val detail = exc.message ?: exc.javaClass.simpleName
            ApiReply(httpCode, error = detail, rawText = rawSnippet)
        }
    }

    internal fun parseResponseBody(
        httpCode: Int,
        rawTrimmed: String,
        sm4KeyBase64: String,
        gzipResp: Boolean,
    ): ApiReply {
        val rawSnippet = rawTrimmed.take(200)
        // 1) Plain JSON object or array
        if (rawTrimmed.startsWith("{")) {
            return parseJsonObjectReply(httpCode, rawTrimmed, "明文响应 JSON 解析失败")
        }
        if (rawTrimmed.startsWith("[")) {
            return ApiReply(httpCode, error = "响应为 JSON 数组而非对象", rawText = rawSnippet)
        }

        // 2) Spring/Jackson JSON-quoted string wrapper (e.g. "\"<base64>\"")
        val cipherText = if (rawTrimmed.startsWith("\"") && rawTrimmed.endsWith("\"") && rawTrimmed.length >= 2) {
            val unwrapped = runCatching {
                val el = JsonParser.parseString(rawTrimmed)
                if (el.isJsonPrimitive && el.asJsonPrimitive.isString) el.asString.trim() else rawTrimmed
            }.getOrDefault(rawTrimmed)
            if (unwrapped.startsWith("{")) {
                return parseJsonObjectReply(httpCode, unwrapped, "解包后明文响应 JSON 解析失败")
            }
            if (unwrapped.startsWith("[")) {
                return ApiReply(httpCode, error = "解包后响应为 JSON 数组而非对象", rawText = unwrapped.take(200))
            }
            unwrapped
        } else {
            rawTrimmed
        }

        // 3) Encrypted SM4-ECB Base64 payload
        val decRaw = try {
            YunzhiCrypto.sm4DecryptEcbTolerant(sm4KeyBase64, cipherText)
        } catch (exc: Exception) {
            return ApiReply(httpCode, error = "SM4 解密失败: ${exc.message ?: exc.javaClass.simpleName}", rawText = rawSnippet)
        }
        if (decRaw.isEmpty()) {
            return ApiReply(httpCode, error = "解密响应体为空", rawText = rawSnippet)
        }

        val payloadBytes = if (gzipResp || YunzhiCrypto.isGzipMagic(decRaw)) {
            runCatching { YunzhiCrypto.gunzipBytes(decRaw) }.getOrDefault(decRaw)
        } else {
            decRaw
        }
        val decoded = String(payloadBytes, StandardCharsets.UTF_8).trim()
        if (decoded.isEmpty()) {
            return ApiReply(httpCode, error = "空响应体", rawText = rawSnippet)
        }

        val firstTry = parseJsonObjectReply(httpCode, decoded, "响应不是合法 JSON 对象")
        if (firstTry.json != null) return firstTry

        // Fallback matching session.py:242-249 for residual 1..16 padding bytes or NUL tail
        val lastByte = payloadBytes.last().toInt() and 0xFF
        if (lastByte in 1..16 && payloadBytes.size > lastByte) {
            val stripped = String(payloadBytes.copyOfRange(0, payloadBytes.size - lastByte), StandardCharsets.UTF_8).trim()
            val retry = parseJsonObjectReply(httpCode, stripped, "响应不是合法 JSON 对象")
            if (retry.json != null) return retry
        }
        val noNul = decoded.trimEnd('\u0000').trim()
        if (noNul != decoded && noNul.isNotEmpty()) {
            val retry = parseJsonObjectReply(httpCode, noNul, "响应不是合法 JSON 对象")
            if (retry.json != null) return retry
        }
        return firstTry
    }

    private fun parseJsonObjectReply(httpCode: Int, text: String, errPrefix: String): ApiReply {
        return try {
            val el = JsonParser.parseString(text)
            if (el.isJsonObject) {
                ApiReply(httpCode, el.asJsonObject, rawText = text)
            } else {
                ApiReply(httpCode, error = "$errPrefix（非对象节点）", rawText = text.take(200))
            }
        } catch (exc: Exception) {
            ApiReply(httpCode, error = "$errPrefix: ${exc.message}", rawText = text.take(200))
        }
    }

    private fun parseLonLatPipe(raw: String): List<LonLat> {
        if (raw.isBlank()) return emptyList()
        return raw.split('|').mapNotNull { seg ->
            val parts = seg.trim().split(',')
            if (parts.size < 2) return@mapNotNull null
            val lon = parts[0].trim().toDoubleOrNull() ?: return@mapNotNull null
            val lat = parts[1].trim().toDoubleOrNull() ?: return@mapNotNull null
            if (lon.isFinite() && lat.isFinite()) LonLat(lon, lat) else null
        }
    }

    /**
     * Strictly READ-ONLY pre-flight probe (`run/getHomeRunInfo`): validates token, SM2 key,
     * connectivity, and retrieves actual campus task rules/fence/checkpoints without creating any record.
     */
    fun probeHomeRunInfo(cfg: TargetConfig): PreflightReport {
        val t0 = System.currentTimeMillis()
        val reply = call(cfg, "run/getHomeRunInfo", "{}")
        val elapsed = System.currentTimeMillis() - t0
        val root = reply.json
        val code = root?.optInt("code")
        if (reply.httpCode != 200 || reply.error != null || root == null || code != 200) {
            val msg = reply.error
                ?: root?.optString("msg")?.takeIf { it.isNotBlank() }
                ?: "HTTP ${reply.httpCode ?: "-"} / code ${code ?: "-"}"
            return PreflightReport(
                ok = false,
                httpCode = reply.httpCode,
                elapsedMs = elapsed,
                message = "预检失败：$msg",
                rawSnippet = reply.rawText.take(200),
            )
        }
        val data = root.optObject("data")
        val cralist = data?.optArray("cralist")
        val tasks = ArrayList<SchoolTaskRule>()
        if (cralist != null) {
            for (i in 0 until cralist.size()) {
                val t = cralist.get(i).takeIf { it.isJsonObject }?.asJsonObject ?: continue
                val id = t.optString("id")
                val minKm = t.optDouble("raSingleMileageMin") ?: 2.0
                val maxKm = t.optDouble("raSingleMileageMax")
                val cardRange = t.optDouble("cardRange") ?: 20.0
                tasks.add(
                    SchoolTaskRule(
                        id = id,
                        raName = t.optString("raName").ifBlank { t.optString("name", "任务 $id") },
                        raType = t.optString("raType", "T3"),
                        raRunArea = t.optString("raRunArea"),
                        minDistanceKm = if (minKm >= 50.0) minKm / 1000.0 else minKm,
                        maxDistanceKm = maxKm?.let { if (it >= 50.0) it / 1000.0 else it },
                        cardRangeM = cardRange,
                        checkpointsRequired = t.optInt("raDislikes"),
                        faceStatus = t.optString("runFaceStatus"),
                        timeWindow = t.optString("runTimeWindow").ifBlank {
                            t.optString("timeWindow", "06:00-22:00（服务端校验）")
                        },
                        fence = parseLonLatPipe(t.optString("fence")),
                        points = parseLonLatPipe(t.optString("points")),
                    ),
                )
            }
        }
        val schoolId = data?.optString("schoolId").orEmpty()
        val userName = data?.optString("userName").orEmpty().ifBlank { data?.optString("realName").orEmpty() }
        return PreflightReport(
            ok = true,
            httpCode = reply.httpCode,
            elapsedMs = elapsed,
            message = if (tasks.isNotEmpty()) {
                "凭据有效 · 读取到 ${tasks.size} 个任务规则（${elapsed}ms）"
            } else {
                "凭据有效 · 接口响应正常（未返回任务列表，${elapsed}ms）"
            },
            tasks = tasks,
            schoolId = schoolId,
            userName = userName,
        )
    }

    private suspend fun waitUntilLocalEpoch(targetLocalEpochS: Long, isCancelled: () -> Boolean): Boolean {
        while (!isCancelled()) {
            val remainMs = targetLocalEpochS * 1000L - System.currentTimeMillis()
            if (remainMs <= 0L) return true
            delay(minOf(remainMs, 1000L))
        }
        return false
    }

    suspend fun pushSessionBundle(
        rawBundle: JsonObject,
        cfg: TargetConfig,
        onProgress: (UploadProgressMeta) -> Unit,
        isCancelled: () -> Boolean,
        activeCallRef: AtomicReference<Call?>? = null,
    ): PushResult {
        enforceUploadPacing(cfg.baseUrl, cfg.paceMode)
        val bundle = rawBundle.deepCopy()
        val steps = ArrayList<UploadStepLog>()

        val preBatches = bundle.optArray("batches")
        if (preBatches == null || preBatches.size() == 0) {
            return PushResult(false, null, "", "", "", "会话包没有批次数据", steps)
        }
        for (i in 0 until preBatches.size()) {
            val cards = preBatches.get(i).takeIf { it.isJsonObject }?.asJsonObject?.optArray("cardPointList")
            if (cards == null || cards.size() == 0) {
                return PushResult(false, null, "", "", "", "批次 ${i + 1} 点位为空", steps)
            }
        }

        // Sync header/body device fields to avoid Tier 1 mismatch
        val cleanSys = SessionBundleBuilder.normalizeSysVersion(cfg.sysVersion)
        bundle.optObject("headers")?.apply {
            addProperty("deviceName", cfg.deviceName)
            addProperty("version", cfg.appVersion)
            addProperty("sysVersion", cleanSys)
        }
        for (key in listOf("is_standard_payload", "finish_payload")) {
            bundle.optObject(key)?.apply {
                addProperty("deviceName", cfg.deviceName)
                addProperty("sysEdition", "Android_$cleanSys")
                addProperty("appEdition", cfg.appVersion)
            }
        }

        // Guard school 06:00-22:00 UTC+8 window BEFORE creating an irreversible record
        if (!isLoopback(cfg.baseUrl)) {
            val finPre = bundle.optObject("finish_payload")
            val durPre = finPre?.optLong("duration") ?: 0L
            val nowPre = System.currentTimeMillis() / 1000L
            val estWallSpan = runCatching {
                val s = SessionBundleBuilder.parseEpochCn(finPre?.optString("recordStartTime").orEmpty())
                val e = SessionBundleBuilder.parseEpochCn(finPre?.optString("recordEndTime").orEmpty())
                max(durPre, e - s)
            }.getOrDefault(durPre)
            if (!SessionBundleBuilder.isWithinSchoolWindow(nowPre, nowPre + estWallSpan)) {
                val msg = "当前或预计结束时间超出校园有效时段 06:00-22:00（北京时间），已拦截防止产生无效记录"
                val step = UploadStepLog("preflight", null, "WINDOW", detail = msg, isError = true)
                steps.add(step)
                onProgress(UploadProgressMeta(0, preBatches.size(), step))
                return PushResult(false, null, "", "", "", msg, steps)
            }
        }

        // 1) run/start
        val startJson = SessionBundleBuilder.gson.toJson(bundle.optObject("start_payload") ?: JsonObject())
        val rStart = call(cfg, "run/start", startJson, activeCallRef = activeCallRef)
        val startCode = rStart.json?.optInt("code")
        if (rStart.httpCode != 200 || rStart.error != null || startCode != 200) {
            val errDetail = rStart.error
                ?: rStart.json?.optString("msg")?.takeIf { it.isNotBlank() }
                ?: rStart.rawText.take(200)
            val msg = "run/start 失败: $errDetail"
            val step = UploadStepLog("run/start", rStart.httpCode, startCode?.toString() ?: "-", detail = msg, isError = true)
            steps.add(step)
            onProgress(UploadProgressMeta(0, preBatches.size(), step))
            return PushResult(false, null, "", "", "", msg, steps)
        }

        val stData = rStart.json.optObject("data")
        val recordId = stData?.optString("id")?.takeIf { it.isNotBlank() }
            ?: "ANDROID_${System.currentTimeMillis()}"
        val warnContent = stData?.optString("warnContent").orEmpty()
        val firstBatchObj = preBatches.get(0).takeIf { it.isJsonObject }?.asJsonObject
        val userName = firstBatchObj?.optString("userName").orEmpty()
        val schoolId = firstBatchObj?.optString("schoolId", SessionBundleBuilder.DEFAULT_SCHOOL_ID)
            ?: SessionBundleBuilder.DEFAULT_SCHOOL_ID

        SessionBundleBuilder.syncRecordId(bundle, recordId)
        val passPointNum = stData?.optInt("passPointNum")
        val curBatchSize = firstBatchObj?.optArray("cardPointList")?.size() ?: 60
        if (passPointNum != null && passPointNum >= 2 && passPointNum != curBatchSize) {
            SessionBundleBuilder.resliceBatches(bundle, passPointNum, recordId, userName, schoolId)
        }

        val srvStartStr = stData?.optString("recordStartTime").orEmpty()
        val localNowAfterStart = System.currentTimeMillis() / 1000L
        var clockOffsetS = 0L
        if (srvStartStr.isNotBlank()) {
            val srvEpoch = runCatching { SessionBundleBuilder.parseEpochCn(srvStartStr) }.getOrNull()
            if (srvEpoch != null) {
                SessionBundleBuilder.reanchor(bundle, srvEpoch, srvStartStr)
                clockOffsetS = srvEpoch - localNowAfterStart
            }
        } else {
            SessionBundleBuilder.reanchor(bundle, localNowAfterStart)
        }

        val batches = bundle.optArray("batches") ?: preBatches
        val totalBatches = batches.size()
        val finObj = bundle.optObject("finish_payload")
        val recStart = finObj?.optString("recordStartTime").orEmpty()
        val recEnd = finObj?.optString("recordEndTime").orEmpty()
        val startEpochS = runCatching { SessionBundleBuilder.parseEpochCn(recStart) }.getOrDefault(localNowAfterStart)
        val endEpochS = runCatching { SessionBundleBuilder.parseEpochCn(recEnd) }.getOrDefault(startEpochS + 1L)
        val firstEmit = batches.get(0).asJsonObject.optArray("cardPointList")
            ?.let { it.get(it.size() - 1).asJsonObject.optLong("ts") } ?: startEpochS

        val startStep = UploadStepLog(
            stage = "run/start",
            httpCode = rStart.httpCode,
            bizCode = "200",
            detail = "id=$recordId | T0=$recStart" + (if (warnContent.isNotBlank()) " | warn=$warnContent" else ""),
        )
        steps.add(startStep)
        onProgress(
            UploadProgressMeta(
                completedBatches = 0,
                totalBatches = totalBatches,
                step = startStep,
                recordId = recordId,
                startEpochS = startEpochS,
                endEpochS = endEpochS,
                nextBatchEpochS = firstEmit,
                warnContent = warnContent,
            ),
        )

        // 2) run/splitPointCheating batches
        for (i in 0 until totalBatches) {
            if (isCancelled()) {
                return PushResult(false, null, recordId, recStart, recEnd, "已手动取消上传", steps)
            }
            val bObj = batches.get(i).asJsonObject
            val cards = bObj.optArray("cardPointList") ?: continue
            val emitEpoch = cards.get(cards.size() - 1).asJsonObject.optLong("ts") ?: startEpochS
            val utcOverride: Long?
            if (cfg.paceMode == PaceMode.REALTIME) {
                val targetLocal = emitEpoch - clockOffsetS
                if (!waitUntilLocalEpoch(targetLocal, isCancelled)) {
                    return PushResult(false, null, recordId, recStart, recEnd, "已手动取消上传", steps)
                }
                utcOverride = max(emitEpoch, (System.currentTimeMillis() / 1000L) + clockOffsetS)
            } else {
                utcOverride = null
            }

            if (isCancelled()) {
                return PushResult(false, null, recordId, recStart, recEnd, "已手动取消上传", steps)
            }
            val bJson = SessionBundleBuilder.gson.toJson(bObj)
            val rBatch = call(
                cfg,
                "run/splitPointCheating",
                bJson,
                gzipReq = true,
                utcOverride = utcOverride,
                activeCallRef = activeCallRef,
            )
            val outerCode = rBatch.json?.optString("code").orEmpty()
            val dObj = rBatch.json?.optObject("data")
            val innerCode = dObj?.optString("code").orEmpty()
            val bizCode = innerCode.ifBlank { outerCode }.ifBlank { "-" }
            val msg = dObj?.optString("msg")?.takeIf { it.isNotBlank() }
                ?: rBatch.json?.optString("msg")?.takeIf { it.isNotBlank() }
                ?: rBatch.error.orEmpty()
            val outerBad = outerCode.isNotBlank() && outerCode != "200"
            val bizBad = bizCode !in setOf("1", "200")
            val bad = rBatch.httpCode != 200 || rBatch.error != null || rBatch.json == null || outerBad || bizBad

            val step = UploadStepLog("batch_${i + 1}", rBatch.httpCode, bizCode, cards.size(), msg, isError = bad)
            steps.add(step)
            val nextEmit = if (i + 1 < totalBatches) {
                batches.get(i + 1).asJsonObject.optArray("cardPointList")
                    ?.let { it.get(it.size() - 1).asJsonObject.optLong("ts") } ?: endEpochS
            } else {
                endEpochS
            }
            onProgress(
                UploadProgressMeta(
                    completedBatches = i + 1,
                    totalBatches = totalBatches,
                    step = step,
                    recordId = recordId,
                    startEpochS = startEpochS,
                    endEpochS = endEpochS,
                    nextBatchEpochS = nextEmit,
                    warnContent = warnContent,
                ),
            )
            if (bad) {
                val reason = if (msg.isNotBlank()) msg else "HTTP ${rBatch.httpCode ?: "-"} / code $bizCode"
                return PushResult(false, null, recordId, recStart, recEnd, "批次 ${i + 1} 失败: $reason", steps)
            }
        }

        // 3) Wait to endEpoch (with clock skew compensation) then run/isStandard + run/finish
        if (cfg.paceMode == PaceMode.REALTIME) {
            val targetLocalEnd = endEpochS - clockOffsetS
            if (!waitUntilLocalEpoch(targetLocalEnd, isCancelled)) {
                return PushResult(false, null, recordId, recStart, recEnd, "已手动取消上传", steps)
            }
        }
        if (isCancelled()) {
            return PushResult(false, null, recordId, recStart, recEnd, "已手动取消上传", steps)
        }
        val stdUtc = if (cfg.paceMode == PaceMode.REALTIME) {
            max(endEpochS, (System.currentTimeMillis() / 1000L) + clockOffsetS)
        } else {
            null
        }
        val rStd = call(
            cfg,
            "run/isStandard",
            SessionBundleBuilder.gson.toJson(bundle.optObject("is_standard_payload") ?: JsonObject()),
            utcOverride = stdUtc,
            activeCallRef = activeCallRef,
        )
        val stdCode = rStd.json?.optInt("code")
        val stdFlag = rStd.json?.optObject("data")?.optString("isStandard").orEmpty()
        val stdErr = rStd.httpCode != 200 || rStd.error != null || (stdCode != null && stdCode != 200)
        val stdDetail = buildString {
            if (stdFlag.isNotBlank()) append("isStandard=$stdFlag")
            if (!rStd.error.isNullOrBlank()) {
                if (isNotEmpty()) append(" | ")
                append(rStd.error)
            }
        }
        val stdStep = UploadStepLog("run/isStandard", rStd.httpCode, stdCode?.toString() ?: "-", detail = stdDetail, isError = stdErr)
        steps.add(stdStep)
        onProgress(UploadProgressMeta(totalBatches, totalBatches, stdStep, recordId, startEpochS, endEpochS, endEpochS, warnContent))

        // Critical: never commit run/finish if user cancelled during run/isStandard!
        if (isCancelled()) {
            return PushResult(false, null, recordId, recStart, recEnd, "已手动取消上传", steps)
        }
        val finUtc = if (cfg.paceMode == PaceMode.REALTIME) {
            max(endEpochS, (System.currentTimeMillis() / 1000L) + clockOffsetS)
        } else {
            null
        }
        val rFin = call(
            cfg,
            "run/finish",
            SessionBundleBuilder.gson.toJson(bundle.optObject("finish_payload") ?: JsonObject()),
            utcOverride = finUtc,
            activeCallRef = activeCallRef,
        )
        val finCode = rFin.json?.optInt("code")
        val finData = rFin.json?.optObject("data")
        val rawQualified = finData?.optString("qualified").orEmpty()
        val rawIsQual = finData?.optString("isQualified").orEmpty()
        val qualified: String? = when {
            rawQualified.isNotBlank() -> rawQualified
            rawIsQual == "1" -> "Y"
            rawIsQual == "0" || rawIsQual == "2" -> "N"
            else -> null
        }
        val finMsg = rFin.json?.optString("msg")?.takeIf { it.isNotBlank() } ?: rFin.error.orEmpty()
        val finOk = rFin.httpCode == 200 && rFin.error == null && finCode == 200
        val finStep = UploadStepLog("run/finish", rFin.httpCode, finCode?.toString() ?: "-", detail = finMsg, isError = !finOk)
        steps.add(finStep)
        onProgress(UploadProgressMeta(totalBatches, totalBatches, finStep, recordId, startEpochS, endEpochS, 0L, warnContent))

        return PushResult(
            ok = finOk,
            qualified = qualified,
            recordId = recordId,
            recordStartTime = recStart,
            recordEndTime = recEnd,
            message = finMsg.ifBlank { if (finOk) "结算完成" else "HTTP ${rFin.httpCode ?: "-"}" },
            steps = steps,
        )
    }
}
