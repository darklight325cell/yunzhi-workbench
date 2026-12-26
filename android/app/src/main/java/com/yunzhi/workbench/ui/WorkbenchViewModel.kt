package com.yunzhi.workbench.ui

import android.app.Application
import android.content.Intent
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.google.gson.Gson
import com.yunzhi.workbench.capture.CaptureStateHolder
import com.yunzhi.workbench.crypto.YunzhiCrypto
import com.yunzhi.workbench.engine.DeviceProfile
import com.yunzhi.workbench.engine.GeneratedRoute
import com.yunzhi.workbench.engine.LaneMode
import com.yunzhi.workbench.engine.RunParams
import com.yunzhi.workbench.engine.StadiumRouteEngine
import com.yunzhi.workbench.protocol.CaptureParser
import com.yunzhi.workbench.protocol.ParsedCapture
import com.yunzhi.workbench.protocol.PreflightReport
import com.yunzhi.workbench.protocol.SchoolTaskRule
import com.yunzhi.workbench.protocol.SessionBundleBuilder
import com.yunzhi.workbench.protocol.TargetConfig
import com.yunzhi.workbench.protocol.YunzhiClient
import com.yunzhi.workbench.service.RunUploadService
import com.yunzhi.workbench.service.UploadStateHolder
import com.yunzhi.workbench.storage.CredentialStore
import com.yunzhi.workbench.storage.RunHistoryItem
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class WorkbenchUiState(
    val hydrated: Boolean = false,
    val selectedTab: Int = 0,
    val darkTheme: Boolean = true,
    val captureText: String = "",
    val parsedCapture: ParsedCapture? = null,
    val parseError: String? = null,
    val selectedModel: String = "",
    val targetBase: String = YunzhiClient.HFUT_BASE,
    val runParams: RunParams = RunParams(),
    val lockedRoute: GeneratedRoute? = null,
    val isGenerating: Boolean = false,
    val generationError: String? = null,
    val preflightChecking: Boolean = false,
    val preflightReport: PreflightReport? = null,
    val activeTaskRule: SchoolTaskRule? = null,
    val schoolId: String = SessionBundleBuilder.DEFAULT_SCHOOL_ID,
    val userName: String = "",
    val confirmedIrreversible: Boolean = false,
    val history: List<RunHistoryItem> = emptyList(),
    val snackbarMessage: String? = null,
) {
    val effectiveModel: String
        get() = when {
            !parsedCapture?.deviceName.isNullOrBlank() -> parsedCapture!!.deviceName
            selectedModel.isNotBlank() -> selectedModel
            else -> StadiumRouteEngine.DEFAULT_MODEL
        }

    val isLoopbackTarget: Boolean
        get() = YunzhiClient.isLoopback(targetBase)
}

/**
 * Single-source-of-truth ViewModel surviving Activity rotation/recreation.
 * Keeps all Keystore I/O, capture parsing, route synthesis, and read-only pre-flight checks
 * strictly off the UI thread and guarantees preview == upload WYSIWYG parity.
 */
class WorkbenchViewModel(app: Application) : AndroidViewModel(app) {
    private val store = CredentialStore(app.applicationContext)
    private val gson = Gson()
    private val _uiState = MutableStateFlow(WorkbenchUiState())
    val uiState: StateFlow<WorkbenchUiState> = _uiState.asStateFlow()

    private var generateJob: Job? = null
    private var preflightJob: Job? = null
    private var parseJob: Job? = null
    private var lastConsumedCaptureSeq: Long = 0L
    private var lastRerolledRecordId: String = ""

    init {
        hydrateFromStore()
        observeAutoCaptures()
    }

    private fun hydrateFromStore() {
        viewModelScope.launch {
            val loaded = withContext(Dispatchers.IO) {
                val cap = store.loadCaptureText()
                val model = store.loadModel()
                val target = store.loadTargetBase()
                val dark = store.loadDarkTheme()
                val params = store.loadRunParams()
                val hist = store.loadHistory()
                val lastRerollId = store.loadLastRerolledRecordId()
                arrayOf(cap, model, target, dark, params, hist, lastRerollId)
            }
            val cap = loaded[0] as String
            val model = loaded[1] as String
            val target = loaded[2] as String
            val dark = loaded[3] as Boolean
            val params = loaded[4] as RunParams
            @Suppress("UNCHECKED_CAST")
            val hist = loaded[5] as List<RunHistoryItem>
            lastRerolledRecordId = loaded[6] as String

            val parseRes = if (cap.isBlank()) null else withContext(Dispatchers.Default) { CaptureParser.parse(cap) }
            lastConsumedCaptureSeq = CaptureStateHolder.state.value.captureSeq
            _uiState.update {
                it.copy(
                    hydrated = true,
                    captureText = cap,
                    parsedCapture = parseRes?.getOrNull(),
                    parseError = parseRes?.exceptionOrNull()?.message,
                    selectedModel = model,
                    targetBase = target,
                    darkTheme = dark,
                    runParams = params,
                    history = hist,
                )
            }
            scheduleRouteGeneration(immediate = true)
            observeUploadCompletion()
        }
    }

    private fun observeAutoCaptures() {
        viewModelScope.launch {
            CaptureStateHolder.state.collect { capState ->
                val cap = capState.captured ?: return@collect
                if (capState.captureSeq <= lastConsumedCaptureSeq) return@collect
                lastConsumedCaptureSeq = capState.captureSeq
                if (cap.rawJson.isNotBlank()) {
                    setCaptureText(cap.rawJson, showToast = "已自动回填抓包凭据（${cap.tokenMasked}）")
                }
            }
        }
    }

    private fun observeUploadCompletion() {
        viewModelScope.launch {
            UploadStateHolder.state.collect { up ->
                val res = up.result
                val recId = res?.recordId.orEmpty()
                if (!up.running && res?.ok == true && res.qualified == "Y" && recId.isNotBlank() && recId != lastRerolledRecordId) {
                    lastRerolledRecordId = recId
                    viewModelScope.launch(Dispatchers.IO) { store.saveLastRerolledRecordId(recId) }
                    val nextSeed = rerollSeed()
                    _uiState.update {
                        it.copy(
                            confirmedIrreversible = false,
                            snackbarMessage = "本次上传已完成，已自动切换新种子 #$nextSeed，请重新核对后再上传",
                        )
                    }
                }
            }
        }
    }

    fun selectTab(tab: Int) {
        _uiState.update { it.copy(selectedTab = tab.coerceIn(0, 2)) }
    }

    fun toggleTheme() {
        val next = !_uiState.value.darkTheme
        _uiState.update { it.copy(darkTheme = next) }
        viewModelScope.launch(Dispatchers.IO) { store.saveDarkTheme(next) }
    }

    fun setCaptureText(text: String, showToast: String? = null) {
        _uiState.update {
            it.copy(
                captureText = text,
                preflightReport = null,
                confirmedIrreversible = false,
                snackbarMessage = showToast ?: it.snackbarMessage,
            )
        }
        viewModelScope.launch(Dispatchers.IO) { store.saveCaptureText(text) }
        if (text.isBlank()) {
            CaptureStateHolder.clearCaptured()
            parseJob?.cancel()
            _uiState.update { it.copy(parsedCapture = null, parseError = null) }
            return
        }
        parseJob?.cancel()
        parseJob = viewModelScope.launch {
            val res = withContext(Dispatchers.Default) { CaptureParser.parse(text) }
            _uiState.update {
                it.copy(
                    parsedCapture = res.getOrNull(),
                    parseError = res.exceptionOrNull()?.message,
                )
            }
            scheduleRouteGeneration(immediate = false)
        }
    }

    fun selectModel(modelId: String) {
        _uiState.update { it.copy(selectedModel = modelId) }
        viewModelScope.launch(Dispatchers.IO) { store.saveModel(modelId) }
        scheduleRouteGeneration(immediate = false)
    }

    fun setTargetBase(baseUrl: String) {
        val norm = YunzhiClient.normalizeBase(baseUrl)
        _uiState.update {
            it.copy(
                targetBase = norm,
                preflightReport = null,
                confirmedIrreversible = false,
            )
        }
        viewModelScope.launch(Dispatchers.IO) { store.saveTargetBase(norm) }
    }

    fun setConfirmedIrreversible(confirmed: Boolean) {
        _uiState.update { it.copy(confirmedIrreversible = confirmed) }
    }

    fun updateRunParams(transform: (RunParams) -> RunParams) {
        val next = transform(_uiState.value.runParams)
        val normalized = next.copy(
            selectCheckpoints = when (next.raType) {
                "T1" -> 0
                "T4" -> next.checkpoints.size.takeIf { it > 0 } ?: StadiumRouteEngine.HFUT_CHECKPOINTS.size
                else -> next.selectCheckpoints.coerceIn(1, (next.checkpoints.size.takeIf { it > 0 } ?: StadiumRouteEngine.HFUT_CHECKPOINTS.size))
            },
        )
        _uiState.update { it.copy(runParams = normalized, confirmedIrreversible = false) }
        viewModelScope.launch(Dispatchers.IO) { store.saveRunParams(normalized) }
        scheduleRouteGeneration(immediate = false)
    }

    fun rerollSeed(): Int {
        val nextSeed = ((System.nanoTime() xor System.currentTimeMillis()) and 0x7FFFFFFFL).toInt().coerceAtLeast(1)
        updateRunParams { it.copy(seed = nextSeed) }
        return nextSeed
    }

    fun autoFixForQualification() {
        val rule = _uiState.value.activeTaskRule
        val minKm = rule?.minDistanceKm ?: _uiState.value.runParams.minDistanceKm.coerceAtLeast(2.0)
        val nextSeed = ((System.nanoTime() xor System.currentTimeMillis()) and 0x7FFFFFFFL).toInt().coerceAtLeast(1)
        updateRunParams { cur ->
            val pj = if (cur.paceJitter.isFinite()) cur.paceJitter.coerceIn(0.0, 0.15) else 0.08
            val paceLo = maxOf(5.0, 4.6 / (1.0 - pj))
            val paceHi = minOf(7.2, 8.2 / (1.0 + pj))
            cur.copy(
                distanceM = maxOf(cur.distanceM, minKm * 1000.0),
                paceMinKm = cur.paceMinKm.coerceIn(minOf(paceLo, paceHi), maxOf(paceLo, paceHi)),
                cadenceSpm = cur.cadenceSpm.coerceIn(145.0, 175.0),
                laneMode = if (cur.laneMode == LaneMode.WIDE && cur.strictNoGrass) LaneMode.BALANCED else cur.laneMode,
                seed = nextSeed,
            )
        }
        _uiState.update { it.copy(snackbarMessage = "已调整为达标参数并重新锁定轨迹") }
    }

    fun applyTaskRule(rule: SchoolTaskRule) {
        _uiState.update { cur ->
            val cpList = if (rule.points.isNotEmpty()) rule.points else StadiumRouteEngine.HFUT_CHECKPOINTS
            val fenceList = if (rule.fence.size >= 3) rule.fence else StadiumRouteEngine.HFUT_FENCE
            val selCp = when (rule.raType) {
                "T1" -> 0
                "T4" -> cpList.size
                else -> (rule.checkpointsRequired ?: 5).coerceIn(0, cpList.size)
            }
            cur.copy(
                activeTaskRule = rule,
                runParams = cur.runParams.copy(
                    raType = rule.raType.ifBlank { cur.runParams.raType },
                    distanceM = maxOf(cur.runParams.distanceM, rule.minDistanceKm * 1000.0),
                    minDistanceKm = rule.minDistanceKm,
                    cardRangeM = rule.cardRangeM.coerceAtLeast(5.0),
                    selectCheckpoints = selCp,
                    fence = fenceList,
                    checkpoints = cpList,
                ),
                snackbarMessage = "已同步任务规则：${rule.raName}（${rule.raType} · 最低 ${rule.minDistanceKm} km）",
            )
        }
        viewModelScope.launch(Dispatchers.IO) { store.saveRunParams(_uiState.value.runParams) }
        scheduleRouteGeneration(immediate = true)
    }

    /** Strictly READ-ONLY `run/getHomeRunInfo` probe. Never triggers any write or upload. */
    fun runPreflightCheck() {
        val st = _uiState.value
        val cap = st.parsedCapture
        if (cap == null || !cap.hasToken) {
            _uiState.update { it.copy(snackbarMessage = "请先抓包或粘贴有效 Token 再执行只读预检") }
            return
        }
        preflightJob?.cancel()
        _uiState.update { it.copy(preflightChecking = true, preflightReport = null) }
        preflightJob = viewModelScope.launch {
            val report = withContext(Dispatchers.IO) {
                val devId = cap.deviceId.ifBlank { store.getOrCreateStableDeviceId() }
                val preset = StadiumRouteEngine.DEVICE_MODELS.firstOrNull { it.id == st.effectiveModel }
                val cfg = TargetConfig(
                    baseUrl = st.targetBase,
                    token = cap.token,
                    deviceId = devId,
                    deviceName = st.effectiveModel,
                    appVersion = cap.appVersion.ifBlank { SessionBundleBuilder.DEFAULT_APP_VERSION },
                    sysVersion = cap.sysVersion.ifBlank { preset?.sysVersion ?: SessionBundleBuilder.DEFAULT_SYS_VERSION },
                    userAgent = cap.userAgent.ifBlank { "okhttp/4.9.1" },
                    pubKeyBase64 = if (st.isLoopbackTarget) YunzhiCrypto.PUBLIC_KEY_SANDBOX else YunzhiCrypto.PUBLIC_KEY_OFFICIAL,
                )
                YunzhiClient.probeHomeRunInfo(cfg)
            }
            _uiState.update { cur ->
                cur.copy(
                    preflightChecking = false,
                    preflightReport = report,
                    schoolId = report.schoolId.ifBlank { cur.schoolId },
                    userName = report.userName.ifBlank { cur.userName },
                )
            }
        }
    }

    private fun scheduleRouteGeneration(immediate: Boolean) {
        generateJob?.cancel()
        generateJob = viewModelScope.launch {
            if (!immediate) delay(180L)
            val st = _uiState.value
            val effParams = st.runParams.copy(
                deviceProfile = DeviceProfile.forModel(st.effectiveModel),
            )
            _uiState.update { it.copy(isGenerating = true, generationError = null) }
            try {
                val route = withContext(Dispatchers.Default) {
                    StadiumRouteEngine.generate(effParams, isCancelled = { !generateJob!!.isActive })
                }
                _uiState.update { it.copy(lockedRoute = route, isGenerating = false, generationError = null) }
            } catch (_: CancellationException) {
                // Superseded by newer parameter edit.
            } catch (_: InterruptedException) {
                // Superseded by newer parameter edit.
            } catch (exc: Exception) {
                _uiState.update {
                    it.copy(
                        isGenerating = false,
                        generationError = exc.message ?: "轨迹合成失败",
                    )
                }
            }
        }
    }

    fun buildUploadIntent(): Intent? {
        val st = _uiState.value
        val cap = st.parsedCapture ?: return null
        val route = st.lockedRoute ?: return null
        if (!cap.hasToken) return null
        val preset = StadiumRouteEngine.DEVICE_MODELS.firstOrNull { it.id == st.effectiveModel }
        val p = st.runParams
        val rule = st.activeTaskRule

        return Intent(getApplication(), RunUploadService::class.java).apply {
            action = RunUploadService.ACTION_START
            putExtra(RunUploadService.EXTRA_BASE_URL, st.targetBase)
            putExtra(RunUploadService.EXTRA_TOKEN, cap.token)
            putExtra(RunUploadService.EXTRA_DEVICE_ID, cap.deviceId)
            putExtra(RunUploadService.EXTRA_DEVICE_NAME, st.effectiveModel)
            putExtra(RunUploadService.EXTRA_APP_VERSION, cap.appVersion.ifBlank { SessionBundleBuilder.DEFAULT_APP_VERSION })
            putExtra(
                RunUploadService.EXTRA_SYS_VERSION,
                cap.sysVersion.ifBlank { preset?.sysVersion ?: SessionBundleBuilder.DEFAULT_SYS_VERSION },
            )
            putExtra(RunUploadService.EXTRA_USER_AGENT, cap.userAgent)
            // Exact WYSIWYG locked route contract (NO seed re-roll!)
            putExtra(RunUploadService.EXTRA_SEED, route.seed)
            putExtra(RunUploadService.EXTRA_DISTANCE_M, p.distanceM)
            putExtra(RunUploadService.EXTRA_PACE, p.paceMinKm)
            putExtra(RunUploadService.EXTRA_CADENCE, p.cadenceSpm)
            putExtra(RunUploadService.EXTRA_PACE_JITTER, p.paceJitter)
            putExtra(RunUploadService.EXTRA_CADENCE_JITTER, p.cadenceJitter)
            putExtra(RunUploadService.EXTRA_RA_TYPE, p.raType)
            putExtra(RunUploadService.EXTRA_SELECT_CHECKPOINTS, p.selectCheckpoints)
            putExtra(RunUploadService.EXTRA_CARD_RANGE_M, p.cardRangeM)
            putExtra(RunUploadService.EXTRA_SAMPLE_SECONDS, p.sampleSeconds)
            putExtra(RunUploadService.EXTRA_PAUSE_PROB, p.pauseProb)
            putExtra(RunUploadService.EXTRA_WANDER, p.wander)
            putExtra(RunUploadService.EXTRA_LANE_MODE, p.laneMode.id)
            putExtra(RunUploadService.EXTRA_STRICT_NO_GRASS, p.strictNoGrass)
            putExtra(RunUploadService.EXTRA_MIN_DISTANCE_KM, p.minDistanceKm)
            putExtra(RunUploadService.EXTRA_RA_ID, rule?.id ?: SessionBundleBuilder.DEFAULT_RA_ID)
            putExtra(RunUploadService.EXTRA_RA_RUN_AREA, rule?.raRunArea ?: SessionBundleBuilder.DEFAULT_RA_RUN_AREA)
            putExtra(RunUploadService.EXTRA_SCHOOL_ID, st.schoolId)
            putExtra(RunUploadService.EXTRA_USER_NAME, st.userName)
            if (p.fence.size >= 3) putExtra(RunUploadService.EXTRA_FENCE_JSON, gson.toJson(p.fence))
            if (p.checkpoints.isNotEmpty()) putExtra(RunUploadService.EXTRA_CHECKPOINTS_JSON, gson.toJson(p.checkpoints))
        }
    }

    fun refreshHistory() {
        viewModelScope.launch {
            val hist = withContext(Dispatchers.IO) { store.loadHistory() }
            _uiState.update { it.copy(history = hist) }
        }
    }

    fun clearHistory() {
        viewModelScope.launch {
            withContext(Dispatchers.IO) { store.clearHistory() }
            _uiState.update { it.copy(history = emptyList(), snackbarMessage = "已清空本地上传历史") }
        }
    }

    fun clearCredentials() {
        parseJob?.cancel()
        CaptureStateHolder.clearCaptured()
        _uiState.update {
            it.copy(
                captureText = "",
                parsedCapture = null,
                parseError = null,
                preflightReport = null,
                confirmedIrreversible = false,
                snackbarMessage = "已清除本地加密凭据",
            )
        }
        viewModelScope.launch(Dispatchers.IO) { store.clearAllCredentials() }
    }

    fun showMessage(msg: String) {
        _uiState.update { it.copy(snackbarMessage = msg) }
    }

    fun consumeSnackbar() {
        _uiState.update { it.copy(snackbarMessage = null) }
    }
}
