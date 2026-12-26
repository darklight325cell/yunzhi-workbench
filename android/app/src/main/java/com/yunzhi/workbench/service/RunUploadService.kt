package com.yunzhi.workbench.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import com.yunzhi.workbench.crypto.YunzhiCrypto
import com.yunzhi.workbench.engine.DeviceProfile
import com.yunzhi.workbench.engine.LaneMode
import com.yunzhi.workbench.engine.LonLat
import com.yunzhi.workbench.engine.RunParams
import com.yunzhi.workbench.engine.StadiumRouteEngine
import com.yunzhi.workbench.protocol.PaceMode
import com.yunzhi.workbench.protocol.PushResult
import com.yunzhi.workbench.protocol.SessionBundleBuilder
import com.yunzhi.workbench.protocol.TargetConfig
import com.yunzhi.workbench.protocol.UploadStepLog
import com.yunzhi.workbench.protocol.YunzhiClient
import com.yunzhi.workbench.storage.CredentialStore
import com.yunzhi.workbench.storage.RunHistoryItem
import com.yunzhi.workbench.ui.MainActivity
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Call
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicReference
import kotlin.math.ceil

data class UploadUiState(
    val running: Boolean = false,
    val completedBatches: Int = 0,
    val totalBatches: Int = 0,
    val statusText: String = "等待开始",
    val recordId: String = "",
    val startEpochS: Long = 0L,
    val endEpochS: Long = 0L,
    val nextBatchEpochS: Long = 0L,
    val plannedDistanceM: Double = 0.0,
    val plannedDurationS: Int = 0,
    val plannedPauseS: Int = 0,
    val warnContent: String = "",
    val logs: List<UploadStepLog> = emptyList(),
    val result: PushResult? = null,
)

object UploadStateHolder {
    private val _state = MutableStateFlow(UploadUiState())
    val state: StateFlow<UploadUiState> = _state.asStateFlow()

    fun update(transform: (UploadUiState) -> UploadUiState) {
        _state.update(transform)
    }

    fun reset() {
        _state.value = UploadUiState()
    }
}

/**
 * Foreground Service keeping real-time uploads alive across screen-off / Doze.
 * Enforces WYSIWYG locked-seed parity, Tier 1/2 pre-flight gate, Android 15 `onTimeout()`,
 * immediate OkHttp call cancellation, and accurate history persistence.
 */
class RunUploadService : Service() {
    companion object {
        const val ACTION_START = "com.yunzhi.workbench.upload.START"
        const val ACTION_STOP = "com.yunzhi.workbench.upload.STOP"
        const val EXTRA_BASE_URL = "base_url"
        const val EXTRA_TOKEN = "token"
        const val EXTRA_DEVICE_ID = "device_id"
        const val EXTRA_DEVICE_NAME = "device_name"
        const val EXTRA_APP_VERSION = "app_version"
        const val EXTRA_SYS_VERSION = "sys_version"
        const val EXTRA_USER_AGENT = "user_agent"
        const val EXTRA_DISTANCE_M = "distance_m"
        const val EXTRA_PACE = "pace"
        const val EXTRA_CADENCE = "cadence"
        const val EXTRA_PACE_JITTER = "pace_jitter"
        const val EXTRA_CADENCE_JITTER = "cadence_jitter"
        const val EXTRA_RA_TYPE = "ra_type"
        const val EXTRA_SELECT_CHECKPOINTS = "select_checkpoints"
        const val EXTRA_CARD_RANGE_M = "card_range_m"
        const val EXTRA_SAMPLE_SECONDS = "sample_seconds"
        const val EXTRA_PAUSE_PROB = "pause_prob"
        const val EXTRA_WANDER = "wander"
        const val EXTRA_LANE_MODE = "lane_mode"
        const val EXTRA_STRICT_NO_GRASS = "strict_no_grass"
        const val EXTRA_SEED = "seed"
        const val EXTRA_MIN_DISTANCE_KM = "min_distance_km"
        const val EXTRA_RA_ID = "ra_id"
        const val EXTRA_RA_RUN_AREA = "ra_run_area"
        const val EXTRA_SCHOOL_ID = "school_id"
        const val EXTRA_USER_NAME = "user_name"
        const val EXTRA_FENCE_JSON = "fence_json"
        const val EXTRA_CHECKPOINTS_JSON = "checkpoints_json"
        const val CHANNEL_ID = "yz_upload_channel"
        const val NOTIF_ID = 3001
    }

    private val lock = Any()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var uploadJob: Job? = null
    private val cancelled = AtomicBoolean(false)
    private val isUploading = AtomicBoolean(false)
    private val activeCallRef = AtomicReference<Call?>()
    private var wakeLock: PowerManager.WakeLock? = null
    private val gson = Gson()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                cancelActiveUpload("已手动取消上传", startId)
                return START_NOT_STICKY
            }
            ACTION_START -> startUpload(intent, startId)
            else -> stopSelf(startId)
        }
        return START_NOT_STICKY
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        cancelActiveUpload("系统达到前台服务时间上限，已安全中止", startId)
        super.onTimeout(startId, fgsType)
    }

    private fun cancelActiveUpload(reason: String, startId: Int?) {
        cancelled.set(true)
        runCatching { activeCallRef.getAndSet(null)?.cancel() }
        uploadJob?.cancel()
        isUploading.set(false)
        UploadStateHolder.update { cur ->
            if (cur.running) {
                cur.copy(running = false, statusText = reason)
            } else {
                cur
            }
        }
        releaseWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        if (startId != null) stopSelf(startId) else stopSelf()
    }

    private fun startUpload(intent: Intent, startId: Int) {
        createChannel()
        val alreadyRunning = isUploading.get()
        val initialNotif = buildNotification(
            if (alreadyRunning) "正在继续当前跑步上传任务…" else "正在初始化跑步任务…",
            0,
            0,
        )
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, initialNotif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIF_ID, initialNotif)
        }
        if (!isUploading.compareAndSet(false, true)) {
            return
        }
        cancelled.set(false)

        val token = intent.getStringExtra(EXTRA_TOKEN).orEmpty().trim()
        if (token.isEmpty()) {
            finishAndStop(
                UploadUiState(
                    running = false,
                    statusText = "上传中止：缺少有效 Token",
                    result = PushResult(false, null, "", "", "", "缺少有效 Token", emptyList()),
                ),
                startId,
            )
            return
        }

        val baseUrl = intent.getStringExtra(EXTRA_BASE_URL) ?: YunzhiClient.HFUT_BASE
        val store = CredentialStore(applicationContext)
        val deviceName = intent.getStringExtra(EXTRA_DEVICE_NAME).orEmpty().ifBlank { StadiumRouteEngine.DEFAULT_MODEL }
        val deviceId = intent.getStringExtra(EXTRA_DEVICE_ID).orEmpty().ifBlank { store.getOrCreateStableDeviceId() }
        val appVersion = intent.getStringExtra(EXTRA_APP_VERSION).orEmpty().ifBlank { SessionBundleBuilder.DEFAULT_APP_VERSION }
        val sysVersion = SessionBundleBuilder.normalizeSysVersion(
            intent.getStringExtra(EXTRA_SYS_VERSION).orEmpty().ifBlank { SessionBundleBuilder.DEFAULT_SYS_VERSION },
        )
        val userAgent = intent.getStringExtra(EXTRA_USER_AGENT).orEmpty().ifBlank { "okhttp/4.9.1" }
        val distM = intent.getDoubleExtra(EXTRA_DISTANCE_M, 2000.0)
        val pace = intent.getDoubleExtra(EXTRA_PACE, 6.2).let { if (it.isFinite()) it.coerceIn(4.3, 8.9) else 6.2 }
        val cadence = intent.getDoubleExtra(EXTRA_CADENCE, 150.0).let { if (it.isFinite()) it.coerceIn(115.0, 195.0) else 150.0 }
        val paceJitter = intent.getDoubleExtra(EXTRA_PACE_JITTER, 0.08).let { if (it.isFinite()) it.coerceIn(0.0, 0.25) else 0.08 }
        val cadenceJitter = intent.getDoubleExtra(EXTRA_CADENCE_JITTER, 0.06).let { if (it.isFinite()) it.coerceIn(0.0, 0.25) else 0.06 }
        val raType = intent.getStringExtra(EXTRA_RA_TYPE) ?: "T3"
        val selectCheckpoints = intent.getIntExtra(
            EXTRA_SELECT_CHECKPOINTS,
            when (raType) {
                "T1" -> 0
                "T4" -> 6
                else -> 5
            },
        )
        val cardRangeM = intent.getDoubleExtra(EXTRA_CARD_RANGE_M, 20.0)
        val sampleSeconds = intent.getIntExtra(EXTRA_SAMPLE_SECONDS, 2)
        val pauseProb = intent.getDoubleExtra(EXTRA_PAUSE_PROB, 0.42)
        val wander = intent.getDoubleExtra(EXTRA_WANDER, 0.65)
        val laneModeId = intent.getStringExtra(EXTRA_LANE_MODE) ?: LaneMode.BALANCED.id
        val laneMode = LaneMode.entries.firstOrNull { it.id == laneModeId } ?: LaneMode.BALANCED
        val strictNoGrass = intent.getBooleanExtra(EXTRA_STRICT_NO_GRASS, false)
        val seed = intent.getIntExtra(EXTRA_SEED, 20261126)
        val minDistanceKm = intent.getDoubleExtra(EXTRA_MIN_DISTANCE_KM, 2.0)
        val raId = intent.getStringExtra(EXTRA_RA_ID).orEmpty().ifBlank { SessionBundleBuilder.DEFAULT_RA_ID }
        val raRunArea = intent.getStringExtra(EXTRA_RA_RUN_AREA).orEmpty().ifBlank { SessionBundleBuilder.DEFAULT_RA_RUN_AREA }
        val schoolId = intent.getStringExtra(EXTRA_SCHOOL_ID).orEmpty().ifBlank { SessionBundleBuilder.DEFAULT_SCHOOL_ID }
        val userName = intent.getStringExtra(EXTRA_USER_NAME).orEmpty()
        val fence = parseLonLatJson(intent.getStringExtra(EXTRA_FENCE_JSON))
        val checkpoints = parseLonLatJson(intent.getStringExtra(EXTRA_CHECKPOINTS_JSON))

        val estMinutes = ceil((distM / 1000.0) * pace * (1.0 + paceJitter)).toInt().coerceAtLeast(1) + 2
        acquireWakeLock(timeoutMinutes = maxOf(30, estMinutes + 15))

        val isLoopback = YunzhiClient.isLoopback(baseUrl)
        val targetCfg = TargetConfig(
            baseUrl = baseUrl,
            token = token,
            deviceId = deviceId,
            deviceName = deviceName,
            appVersion = appVersion,
            sysVersion = sysVersion,
            userAgent = userAgent,
            pubKeyBase64 = if (isLoopback) YunzhiCrypto.PUBLIC_KEY_SANDBOX else YunzhiCrypto.PUBLIC_KEY_OFFICIAL,
            paceMode = if (isLoopback) PaceMode.BURST else PaceMode.REALTIME,
        )

        val params = RunParams(
            distanceM = distM,
            paceMinKm = pace,
            cadenceSpm = cadence,
            paceJitter = paceJitter,
            cadenceJitter = cadenceJitter,
            sampleSeconds = sampleSeconds,
            pauseProb = pauseProb,
            raType = raType,
            selectCheckpoints = selectCheckpoints,
            cardRangeM = cardRangeM,
            laneMode = laneMode,
            strictNoGrass = strictNoGrass,
            wander = wander,
            deviceProfile = DeviceProfile.forModel(deviceName),
            seed = seed,
            minDistanceKm = minDistanceKm,
            fence = fence,
            checkpoints = checkpoints,
        )

        UploadStateHolder.update {
            UploadUiState(
                running = true,
                statusText = "正在复现锁定轨迹并执行起跑前体检…",
                plannedDistanceM = distM,
            )
        }

        uploadJob = scope.launch {
            try {
                val route = withContext(Dispatchers.Default) {
                    StadiumRouteEngine.generate(params, isCancelled = { cancelled.get() })
                }
                if (cancelled.get()) throw CancellationException("已手动取消上传")
                if (!route.diagnostics.tier1Passed || !route.diagnostics.tier2Passed) {
                    throw IllegalStateException("锁定轨迹未通过 Tier 1/2 门禁校验，已拦截上传")
                }

                val bundle = SessionBundleBuilder.assemble(
                    route = route,
                    raType = raType,
                    raId = raId,
                    raRunArea = raRunArea,
                    schoolId = schoolId,
                    userName = userName,
                    deviceName = deviceName,
                    sysVersion = sysVersion,
                    appVersion = appVersion,
                    recordId = "ANDROID_$seed",
                )
                val totalBatches = bundle.getAsJsonArray("batches").size()
                UploadStateHolder.update {
                    it.copy(
                        totalBatches = totalBatches,
                        statusText = "正在连接服务端建表（批次 0/$totalBatches）…",
                        startEpochS = route.startEpochS,
                        endEpochS = route.endEpochS,
                        plannedDistanceM = route.distanceM,
                        plannedDurationS = route.durationS,
                        plannedPauseS = route.pauseSeconds,
                    )
                }

                val res = YunzhiClient.pushSessionBundle(
                    rawBundle = bundle,
                    cfg = targetCfg,
                    onProgress = { meta ->
                        if (cancelled.get()) return@pushSessionBundle
                        val step = meta.step
                        val msg = when {
                            step.isError -> "${step.stage} 异常：${step.detail}"
                            step.stage == "run/start" -> "已建表，等待第 1 批上报"
                            step.stage == "run/isStandard" -> "已提交达标检查（${step.detail.ifBlank { "OK" }}）"
                            step.stage == "run/finish" -> "结算请求已返回"
                            else -> "已上报 · 批次 ${meta.completedBatches}/${meta.totalBatches}"
                        }
                        UploadStateHolder.update { cur ->
                            cur.copy(
                                completedBatches = meta.completedBatches,
                                totalBatches = meta.totalBatches,
                                statusText = msg,
                                recordId = meta.recordId.ifBlank { cur.recordId },
                                startEpochS = if (meta.startEpochS > 0L) meta.startEpochS else cur.startEpochS,
                                endEpochS = if (meta.endEpochS > 0L) meta.endEpochS else cur.endEpochS,
                                nextBatchEpochS = meta.nextBatchEpochS,
                                warnContent = meta.warnContent.ifBlank { cur.warnContent },
                                logs = cur.logs + step,
                            )
                        }
                        val etaText = if (meta.endEpochS > 0L && !isLoopback) {
                            "$msg · 预计 ${SessionBundleBuilder.formatClockCn(meta.endEpochS)}"
                        } else {
                            msg
                        }
                        updateNotification(etaText, meta.completedBatches, meta.totalBatches.coerceAtLeast(1))
                    },
                    isCancelled = { cancelled.get() },
                    activeCallRef = activeCallRef,
                )

                if (cancelled.get()) throw CancellationException("已手动取消上传")

                val qualifiedLabel = res.qualified ?: if (res.ok) "?" else "N"
                val timeText = if (res.recordStartTime.isNotBlank() && res.recordEndTime.isNotBlank()) {
                    "${res.recordStartTime} → ${res.recordEndTime}"
                } else {
                    SessionBundleBuilder.formatEpochCn(System.currentTimeMillis() / 1000L)
                }
                store.appendHistory(
                    RunHistoryItem(
                        recordId = res.recordId.ifBlank { "-" },
                        timeRange = timeText,
                        distanceKm = String.format(Locale.US, "%.2f", route.distanceM / 1000.0),
                        qualified = qualifiedLabel,
                        message = res.message,
                        pace = String.format(Locale.US, "%.2f", route.pace),
                        durationS = route.durationS,
                        raType = raType,
                        deviceName = deviceName,
                    ),
                )

                val finalText = when {
                    res.ok && res.qualified == "Y" -> "上传成功，已合格入库"
                    res.ok && res.qualified == "N" -> "已结算，但服务端判定不合格：${res.message}"
                    res.ok -> "结算已返回（未明确 qualified 字段）：${res.message}"
                    else -> "上传未成功：${res.message}"
                }
                UploadStateHolder.update {
                    it.copy(
                        running = false,
                        result = res,
                        statusText = finalText,
                    )
                }
            } catch (_: CancellationException) {
                UploadStateHolder.update { cur ->
                    cur.copy(running = false, statusText = "已手动取消上传")
                }
            } catch (_: InterruptedException) {
                UploadStateHolder.update { cur ->
                    cur.copy(running = false, statusText = "已手动取消上传")
                }
            } catch (exc: Exception) {
                val errMsg = exc.message ?: exc.javaClass.simpleName
                UploadStateHolder.update { cur ->
                    cur.copy(
                        running = false,
                        statusText = "上传失败：$errMsg",
                        result = PushResult(false, null, cur.recordId, "", "", errMsg, cur.logs),
                    )
                }
            } finally {
                isUploading.set(false)
                activeCallRef.set(null)
                releaseWakeLock()
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf(startId)
            }
        }
    }

    private fun finishAndStop(state: UploadUiState, startId: Int) {
        UploadStateHolder.update { state }
        isUploading.set(false)
        releaseWakeLock()
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf(startId)
    }

    private fun parseLonLatJson(raw: String?): List<LonLat> {
        if (raw.isNullOrBlank()) return emptyList()
        return runCatching {
            val type = object : TypeToken<List<LonLat>>() {}.type
            gson.fromJson<List<LonLat>>(raw, type) ?: emptyList()
        }.getOrDefault(emptyList())
    }

    private fun acquireWakeLock(timeoutMinutes: Int) {
        synchronized(lock) {
            releaseWakeLockLocked()
            val pm = getSystemService(PowerManager::class.java) ?: return
            wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "com.yunzhi.workbench:upload").apply {
                setReferenceCounted(false)
                acquire(timeoutMinutes.toLong() * 60L * 1000L)
            }
        }
    }

    private fun releaseWakeLock() {
        synchronized(lock) { releaseWakeLockLocked() }
    }

    private fun releaseWakeLockLocked() {
        runCatching {
            if (wakeLock?.isHeld == true) wakeLock?.release()
        }
        wakeLock = null
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "实时跑步上传", NotificationManager.IMPORTANCE_LOW),
            )
        }
    }

    private fun buildNotification(text: String, progress: Int, max: Int): Notification {
        val openPi = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        val stopPi = PendingIntent.getService(
            this,
            1,
            Intent(this, RunUploadService::class.java).apply { action = ACTION_STOP },
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("云运动工作台 · 实时上传")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.stat_sys_upload)
            .setProgress(max, progress, max <= 0)
            .setContentIntent(openPi)
            .addAction(Notification.Action.Builder(null, "取消", stopPi).build())
            .setOngoing(true)
            .build()
    }

    private fun updateNotification(text: String, progress: Int, max: Int) {
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTIF_ID, buildNotification(text, progress, max))
    }

    override fun onDestroy() {
        cancelled.set(true)
        runCatching { activeCallRef.getAndSet(null)?.cancel() }
        uploadJob?.cancel()
        isUploading.set(false)
        releaseWakeLock()
        scope.cancel()
        super.onDestroy()
    }
}
