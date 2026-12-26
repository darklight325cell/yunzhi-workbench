package com.yunzhi.workbench.ui

import android.content.ClipData
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.automirrored.rounded.Launch
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.ContentPaste
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Radar
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.VerifiedUser
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.ClipEntry
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.yunzhi.workbench.capture.CaptureUiState
import com.yunzhi.workbench.engine.RunParams
import com.yunzhi.workbench.engine.StadiumRouteEngine
import com.yunzhi.workbench.protocol.SchoolTaskRule
import com.yunzhi.workbench.protocol.SessionBundleBuilder
import com.yunzhi.workbench.protocol.YunzhiClient
import com.yunzhi.workbench.service.UploadUiState
import com.yunzhi.workbench.ui.theme.YunzhiTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.Locale
import kotlin.math.roundToInt

private data class AuditGateItem(val label: String, val detail: String, val passed: Boolean)

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun QuickUploadScreen(
    uiState: WorkbenchUiState,
    captureState: CaptureUiState,
    uploadState: UploadUiState,
    onCaptureTextChange: (String) -> Unit,
    onSelectModel: (String) -> Unit,
    onStartCapture: () -> Unit,
    onStopCapture: () -> Unit,
    onLaunchYunzhi: () -> Unit,
    onRunPreflight: () -> Unit,
    onApplyTaskRule: (SchoolTaskRule) -> Unit,
    onQuickUpdateParams: ((RunParams) -> RunParams) -> Unit,
    onRerollSeed: () -> Unit,
    onAutoFixQualification: () -> Unit,
    onOpenStudio: () -> Unit,
    onConfirmCheckedChange: (Boolean) -> Unit,
    onStartUpload: () -> Unit,
    onStopUpload: () -> Unit,
    onCopyText: (String) -> Unit,
) {
    val colors = YunzhiTheme.colors
    val clipboard = LocalClipboard.current
    val scope = rememberCoroutineScope()

    var showConfirmDialog by rememberSaveable { mutableStateOf(false) }
    var showCancelDialog by rememberSaveable { mutableStateOf(false) }
    var expandCaptureEditor by rememberSaveable { mutableStateOf(false) }
    var expandModelPicker by rememberSaveable { mutableStateOf(false) }
    var expandLogIdx by rememberSaveable { mutableStateOf(-1) }

    var nowEpochS by remember { mutableLongStateOf(System.currentTimeMillis() / 1000L) }
    LaunchedEffect(uploadState.running) {
        while (true) {
            nowEpochS = System.currentTimeMillis() / 1000L
            delay(1000L)
        }
    }

    val route = uiState.lockedRoute
    val isLoopback = uiState.isLoopbackTarget
    val hasToken = uiState.parsedCapture?.hasToken == true
    val preflightOk = uiState.preflightReport?.ok == true
    val rule = uiState.activeTaskRule
    val minDistKm = rule?.minDistanceKm ?: uiState.runParams.minDistanceKm

    val actualDistKm = (route?.distanceM ?: uiState.runParams.distanceM) / 1000.0
    val netDurS = route?.durationS ?: ((uiState.runParams.distanceM / 1000.0) * uiState.runParams.paceMinKm * 60.0).roundToInt()
    val pauseS = route?.pauseSeconds ?: 0
    val wallSpanS = route?.diagnostics?.wallSpanS ?: (netDurS + pauseS + 4).toLong()
    val estStartS = nowEpochS
    val estEndS = nowEpochS + wallSpanS
    val windowOk = isLoopback || SessionBundleBuilder.isWithinSchoolWindow(estStartS, estEndS)

    val actualPace = route?.pace ?: uiState.runParams.paceMinKm
    val actualCad = route?.cadence ?: uiState.runParams.cadenceSpm
    val distOk = actualDistKm + 1e-3 >= minDistKm
    val paceOk = actualPace in 3.5..9.5
    val cadOk = actualCad in 125.0..195.0 &&
        (route == null || route.diagnostics.minStrideM == 0.0 || (route.diagnostics.minStrideM >= 0.45 && route.diagnostics.maxStrideM <= 1.75))
    val cpOk = route?.let { it.diagnostics.checkpointsHitAll && it.diagnostics.orderOk } ?: false
    val physicsOk = route?.let { it.diagnostics.tier1Passed && it.diagnostics.tier2Passed } ?: false
    val allGatesOk = distOk && paceOk && cadOk && cpOk && windowOk && physicsOk

    val gates = listOf(
        AuditGateItem("里程达标", "${fmt2(actualDistKm)} / ≥${fmt2(minDistKm)} km", distOk),
        AuditGateItem("配速区间", "${fmtPaceMinSec(actualPace)} (${fmt2(actualPace)})", paceOk),
        AuditGateItem(
            "步频步幅",
            "${actualCad.roundToInt()} spm · ${route?.let { "${fmt2(it.diagnostics.minStrideM)}~${fmt2(it.diagnostics.maxStrideM)}m" } ?: "-"}",
            cadOk,
        ),
        AuditGateItem(
            "打卡规则",
            when (uiState.runParams.raType) {
                "T1" -> "T1 自由跑（0 点）"
                "T4" -> "T4 顺序 ${route?.manageOrder?.size ?: 6} 点"
                else -> "T3 随机 ${route?.manageOrder?.size ?: 5} 点"
            },
            cpOk,
        ),
        AuditGateItem(
            "有效时段",
            if (isLoopback) "沙箱无限制" else "06:00–22:00 · 预计 ${SessionBundleBuilder.formatClockCn(estEndS)}",
            windowOk,
        ),
        AuditGateItem(
            "物理体检",
            if (route != null) "T1=${if (route.diagnostics.tier1Passed) "PASS" else "FAIL"} · T2=${if (route.diagnostics.tier2Passed) "PASS" else "FAIL"}" else "计算中",
            physicsOk,
        ),
    )

    val targetLabel = when {
        uiState.targetBase == YunzhiClient.HFUT_BASE -> "HFUT 生产"
        uiState.targetBase == YunzhiClient.APP_LAYER_BASE -> "应用层"
        isLoopback -> "本机沙箱"
        else -> "自定义目标"
    }

    if (showConfirmDialog && route != null) {
        AlertDialog(
            onDismissRequest = { showConfirmDialog = false },
            title = { Text("确认启动实时伴随上传？") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Text("目标：$targetLabel", fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                    Text("锁定种子：#${route.seed}", fontFamily = FontFamily.Monospace, fontSize = 12.sp)
                    Text("里程 / 规则：${fmt2(actualDistKm)} km · ${uiState.runParams.raType}（${route.manageOrder.size} 点）", fontSize = 12.sp)
                    Text(
                        if (isLoopback) {
                            "上传模式：沙箱快传（约 2 秒完成）"
                        } else {
                            "净用时 ${fmtMmSs(netDurS)} + 暂停 ${pauseS}s → 墙钟约 ${fmtMmSs(wallSpanS.toInt())}\n预计 ${SessionBundleBuilder.formatClockCn(estStartS)} → ${SessionBundleBuilder.formatClockCn(estEndS)}"
                        },
                        fontSize = 12.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                    Text("机型：${uiState.effectiveModel}", fontSize = 12.sp)
                    if (!isLoopback) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            "非沙箱记录创建后不可删除；系统将严格复用当前锁定轨迹（#seed=${route.seed}）上传。",
                            fontSize = 12.sp,
                            color = colors.amber,
                        )
                    }
                }
            },
            confirmButton = {
                Button(
                    onClick = {
                        showConfirmDialog = false
                        onStartUpload()
                    },
                ) { Text("确认开始") }
            },
            dismissButton = {
                TextButton(onClick = { showConfirmDialog = false }) { Text("取消") }
            },
        )
    }

    if (showCancelDialog) {
        AlertDialog(
            onDismissRequest = { showCancelDialog = false },
            title = { Text("中止当前上传？") },
            text = { Text("中止后会立即断开当前请求；若服务端已建表（id=${uploadState.recordId.ifBlank { "-" }}），将保留一条未完成的记录。") },
            confirmButton = {
                Button(
                    onClick = {
                        showCancelDialog = false
                        onStopUpload()
                    },
                    colors = ButtonDefaults.buttonColors(containerColor = colors.danger),
                ) { Text("确认中止") }
            },
            dismissButton = {
                TextButton(onClick = { showCancelDialog = false }) { Text("继续上传") }
            },
        )
    }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // 4-Step Pipeline Stepper
        item {
            PipelineStepper(
                step1Done = hasToken,
                step2Done = preflightOk,
                step3Done = route != null && allGatesOk,
                step4Done = uploadState.result?.ok == true && uploadState.result?.qualified == "Y",
                step4Active = uploadState.running,
            )
        }

        // Step 01: Smart Collapsible Credential & VPN Radar Card
        item {
            SectionCard(step = "01", title = "获取与校验凭据") {
                RadarCaptureBox(
                    captureState = captureState,
                    onStartCapture = onStartCapture,
                    onStopCapture = onStopCapture,
                    onLaunchYunzhi = onLaunchYunzhi,
                )

                Spacer(Modifier.height(10.dp))

                if (hasToken && !expandCaptureEditor) {
                    val cap = uiState.parsedCapture!!
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        color = colors.emeraldBg,
                        border = BorderStroke(1.dp, colors.emerald.copy(alpha = 0.4f)),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 12.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween,
                        ) {
                            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text(
                                    text = "已锁定凭据 · ${cap.tokenMasked}",
                                    fontWeight = FontWeight.SemiBold,
                                    color = colors.emerald,
                                    fontSize = 13.sp,
                                )
                                Text(
                                    text = "${cap.deviceName.ifBlank { uiState.effectiveModel }} · v${cap.appVersion.ifBlank { "3.6.8" }} / Android ${cap.sysVersion.ifBlank { "17" }}",
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 11.sp,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                                Text(
                                    text = "deviceId: ${if (cap.deviceId.isNotBlank()) "抓包原始 (${cap.deviceId.take(6)}…)" else "本机稳定随机 ID"}",
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 11.sp,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            TextButton(onClick = { expandCaptureEditor = true }) {
                                Icon(Icons.Rounded.Edit, contentDescription = null, modifier = Modifier.size(15.dp))
                                Spacer(Modifier.width(3.dp))
                                Text("更换")
                            }
                        }
                    }
                } else {
                    OutlinedTextField(
                        value = uiState.captureText,
                        onValueChange = onCaptureTextChange,
                        label = { Text("粘贴抓包（JSON / cURL / 请求头）或单 ACCESS_TOKEN") },
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(112.dp),
                        textStyle = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                    )
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(top = 6.dp),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedButton(
                            onClick = {
                                scope.launch {
                                    val clip = clipboard.getClipEntry()?.clipData
                                        ?.takeIf { it.itemCount > 0 }
                                        ?.getItemAt(0)?.text?.toString().orEmpty()
                                    if (clip.isNotBlank()) {
                                        onCaptureTextChange(clip)
                                        expandCaptureEditor = false
                                    }
                                }
                            },
                        ) {
                            Icon(Icons.Rounded.ContentPaste, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("粘贴剪贴板")
                        }
                        if (hasToken) {
                            TextButton(onClick = { expandCaptureEditor = false }) { Text("收起") }
                        }
                        if (uiState.captureText.isNotBlank()) {
                            TextButton(onClick = { onCaptureTextChange("") }) {
                                Icon(Icons.Rounded.Close, contentDescription = null, modifier = Modifier.size(16.dp))
                                Spacer(Modifier.width(2.dp))
                                Text("清空")
                            }
                        }
                    }
                    if (uiState.parseError != null) {
                        Spacer(Modifier.height(6.dp))
                        BannerText(uiState.parseError, colors.danger, colors.dangerBg)
                    }
                }

                // Compact Model Picker
                Spacer(Modifier.height(8.dp))
                val capOverridesModel = !uiState.parsedCapture?.deviceName.isNullOrBlank()
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = MaterialTheme.colorScheme.surfaceVariant,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable(enabled = !capOverridesModel) { expandModelPicker = !expandModelPicker },
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = if (capOverridesModel) "机型：${uiState.effectiveModel}（抓包优先）" else "机型：${uiState.effectiveModel}",
                            fontSize = 12.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                        if (!capOverridesModel) {
                            Icon(
                                if (expandModelPicker) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                                contentDescription = null,
                                modifier = Modifier.size(18.dp),
                            )
                        }
                    }
                }
                AnimatedVisibility(visible = expandModelPicker && !capOverridesModel) {
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                        modifier = Modifier.padding(top = 6.dp),
                    ) {
                        FilterChip(
                            selected = uiState.selectedModel.isBlank(),
                            onClick = { onSelectModel(""); expandModelPicker = false },
                            label = { Text("自动默认") },
                        )
                        StadiumRouteEngine.DEVICE_MODELS.forEach { preset ->
                            FilterChip(
                                selected = uiState.selectedModel == preset.id,
                                onClick = { onSelectModel(preset.id); expandModelPicker = false },
                                label = { Text("${preset.brand} · ${preset.id.substringAfter('(').trimEnd(')')}") },
                            )
                        }
                    }
                }
            }
        }

        // Step 02: Read-Only Pre-Flight Check
        item {
            SectionCard(step = "02", title = "只读预检凭据与校园规则") {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(targetLabel, fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                        Text(
                            uiState.targetBase,
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.sp,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    StatusPill(
                        text = if (isLoopback) "沙箱快传" else "实时节奏",
                        color = if (isLoopback) colors.blue else colors.amber,
                        bg = if (isLoopback) colors.blueBg else colors.amberBg,
                    )
                }

                Spacer(Modifier.height(8.dp))
                OutlinedButton(
                    enabled = hasToken && !uiState.preflightChecking,
                    onClick = onRunPreflight,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    if (uiState.preflightChecking) {
                        CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(6.dp))
                        Text("正在只读查询 run/getHomeRunInfo…")
                    } else {
                        Icon(Icons.Rounded.VerifiedUser, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("预检凭据与任务规则（只读 · 不写库）")
                    }
                }

                uiState.preflightReport?.let { rep ->
                    Spacer(Modifier.height(8.dp))
                    BannerText(
                        rep.message,
                        if (rep.ok) colors.emerald else colors.danger,
                        if (rep.ok) colors.emeraldBg else colors.dangerBg,
                    )
                    rep.tasks.forEach { task ->
                        Spacer(Modifier.height(6.dp))
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = MaterialTheme.colorScheme.surfaceVariant,
                            border = if (uiState.activeTaskRule?.id == task.id) {
                                BorderStroke(1.dp, colors.emerald)
                            } else {
                                null
                            },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.SpaceBetween,
                            ) {
                                Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                    Text(
                                        "${task.raName} (${task.raType})",
                                        fontWeight = FontWeight.SemiBold,
                                        fontSize = 12.sp,
                                    )
                                    Text(
                                        "最低 ${fmt2(task.minDistanceKm)} km · 打卡 ${task.checkpointsRequired ?: 0} 点 / ${task.cardRangeM.roundToInt()}m · 人脸:${task.faceStatus.ifBlank { "-" }}",
                                        fontFamily = FontFamily.Monospace,
                                        fontSize = 11.sp,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                                TextButton(onClick = { onApplyTaskRule(task) }) {
                                    Text(if (uiState.activeTaskRule?.id == task.id) "已同步" else "同步规则")
                                }
                            }
                        }
                    }
                }
            }
        }

        // Step 03: Locked WYSIWYG Route Hero + Exact Time & Qualification Audit
        item {
            SectionCard(step = "03", title = "锁定轨迹 · 用时与评分核对") {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(168.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(colors.canvasBg),
                ) {
                    StadiumTrackCanvas(route = route, compact = true, modifier = Modifier.fillMaxSize())
                    if (uiState.isGenerating) {
                        Box(
                            modifier = Modifier
                                .align(Alignment.Center)
                                .clip(RoundedCornerShape(999.dp))
                                .background(Color.Black.copy(alpha = 0.65f))
                                .padding(horizontal = 12.dp, vertical = 6.dp),
                        ) {
                            Text("正在合成锁定轨迹…", color = Color.White, fontSize = 11.sp)
                        }
                    }
                    route?.let { r ->
                        Row(
                            modifier = Modifier
                                .align(Alignment.TopStart)
                                .padding(8.dp),
                            horizontalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            MiniBadge("#${r.seed}", Color.Black.copy(alpha = 0.6f), Color.White)
                            val pjPct = (uiState.runParams.paceJitter * 100.0).roundToInt()
                            val cjPct = (uiState.runParams.cadenceJitter * 100.0).roundToInt()
                            if (pjPct > 0 || cjPct > 0) {
                                MiniBadge("波动 ±$pjPct%/±$cjPct%", Color.Black.copy(alpha = 0.6f), Color.White)
                            }
                            MiniBadge(
                                if (r.diagnostics.tier1Passed && r.diagnostics.tier2Passed) "T1/T2 PASS" else "T1/T2 WARN",
                                if (r.diagnostics.tier1Passed && r.diagnostics.tier2Passed) colors.emeraldBg else colors.amberBg,
                                if (r.diagnostics.tier1Passed && r.diagnostics.tier2Passed) colors.emerald else colors.amber,
                            )
                        }
                    }
                }

                if (uiState.generationError != null) {
                    Spacer(Modifier.height(6.dp))
                    BannerText("轨迹合成失败：${uiState.generationError}", colors.danger, colors.dangerBg)
                }

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 6.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    OutlinedButton(onClick = onRerollSeed) {
                        Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(15.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("重摇轨迹")
                    }
                    TextButton(onClick = onOpenStudio) {
                        Text("前往精调参数")
                        Spacer(Modifier.width(2.dp))
                        Icon(Icons.AutoMirrored.Rounded.ArrowForward, contentDescription = null, modifier = Modifier.size(16.dp))
                    }
                }

                // Inline Quick-Adjust Chips
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                    modifier = Modifier.padding(top = 4.dp),
                ) {
                    listOf(2.0, 2.5, 3.0, 5.0).forEach { km ->
                        FilterChip(
                            selected = kotlin.math.abs(uiState.runParams.distanceM - km * 1000.0) < 10.0,
                            onClick = { onQuickUpdateParams { it.copy(distanceM = km * 1000.0) } },
                            label = { Text("${fmt1(km)} km") },
                        )
                    }
                    listOf(5.67 to "5'40\"", 6.2 to "6'12\"", 6.83 to "6'50\"").forEach { (pVal, label) ->
                        FilterChip(
                            selected = kotlin.math.abs(uiState.runParams.paceMinKm - pVal) < 0.08,
                            onClick = { onQuickUpdateParams { it.copy(paceMinKm = pVal) } },
                            label = { Text(label) },
                        )
                    }
                }

                Spacer(Modifier.height(10.dp))

                // 6 Exact Tabular KPIs from lockedRoute
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    MetricTile("实际里程 (f32)", "${fmt2(actualDistKm)} km", Modifier.weight(1f))
                    MetricTile("净用时 (duration)", fmtMmSs(netDurS), Modifier.weight(1f))
                    MetricTile("暂停 / 总墙钟", "+${pauseS}s · ${fmtMmSs(wallSpanS.toInt())}", Modifier.weight(1f))
                }
                Spacer(Modifier.height(6.dp))
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    MetricTile("实际配速", fmtPaceMinSec(actualPace), Modifier.weight(1f))
                    MetricTile("步频 / 步数", "${actualCad.roundToInt()} · ${route?.totalSteps ?: "-"}", Modifier.weight(1f))
                    MetricTile(
                        if (isLoopback) "上传耗时" else "预计完成 (UTC+8)",
                        if (isLoopback) "快传 ~2s" else SessionBundleBuilder.formatClockCn(estEndS),
                        Modifier.weight(1f),
                    )
                }

                if (uiState.runParams.paceJitter > 0.0 || uiState.runParams.cadenceJitter > 0.0) {
                    Spacer(Modifier.height(6.dp))
                    val pjPct = (uiState.runParams.paceJitter * 100.0).roundToInt()
                    val cjPct = (uiState.runParams.cadenceJitter * 100.0).roundToInt()
                    Text(
                        text = "基准 ${fmtPaceMinSec(uiState.runParams.paceMinKm)} / ${uiState.runParams.cadenceSpm.roundToInt()} spm → 本次锁定 ${fmtPaceMinSec(actualPace)} / ${actualCad.roundToInt()} spm（波动 ±${pjPct}% / ±${cjPct}%，预览即上传）",
                        fontSize = 11.sp,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }

                Spacer(Modifier.height(10.dp))
                // 6-Point Qualification & Scoring Gate
                Surface(
                    shape = RoundedCornerShape(10.dp),
                    color = MaterialTheme.colorScheme.surfaceVariant,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(modifier = Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(
                            text = if (allGatesOk) "评分与门禁预检 · 6/6 项通过" else "评分与门禁预检 · 存在风险项",
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold,
                            color = if (allGatesOk) colors.emerald else colors.amber,
                        )
                        gates.forEach { g ->
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically,
                            ) {
                                Text(g.label, fontSize = 11.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                                Text(
                                    text = "${if (g.passed) "✓" else "✗"} ${g.detail}",
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 11.sp,
                                    color = if (g.passed) colors.emerald else colors.danger,
                                )
                            }
                        }
                        if (!allGatesOk) {
                            Spacer(Modifier.height(4.dp))
                            OutlinedButton(onClick = onAutoFixQualification, modifier = Modifier.fillMaxWidth()) {
                                Icon(Icons.Rounded.Build, contentDescription = null, modifier = Modifier.size(15.dp))
                                Spacer(Modifier.width(4.dp))
                                Text("一键修正为达标配置")
                            }
                        }
                    }
                }

                Spacer(Modifier.height(8.dp))
                if (!isLoopback) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(colors.amberBg)
                            .padding(horizontal = 10.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Icon(Icons.Rounded.WarningAmber, contentDescription = null, tint = colors.amber, modifier = Modifier.size(18.dp))
                        Text(
                            text = "生产记录创建后不可删除；上传将严格复用当前锁定轨迹（#${route?.seed ?: "-"}）。",
                            fontSize = 12.sp,
                            color = MaterialTheme.colorScheme.onSurface,
                        )
                    }
                }

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .clickable { onConfirmCheckedChange(!uiState.confirmedIrreversible) }
                        .padding(vertical = 4.dp),
                ) {
                    Checkbox(
                        checked = uiState.confirmedIrreversible,
                        onCheckedChange = onConfirmCheckedChange,
                    )
                    Text(
                        text = "我已核对上方用时、里程、规则与机型（${uiState.effectiveModel}）",
                        fontSize = 12.sp,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }

                val canStart = hasToken && route != null && physicsOk && windowOk &&
                    !uiState.isGenerating && uiState.confirmedIrreversible && !uploadState.running
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 4.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Button(
                        enabled = canStart,
                        onClick = { showConfirmDialog = true },
                        modifier = Modifier.weight(1f),
                    ) {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = null, modifier = Modifier.size(18.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("锁定并开始上传")
                    }
                    if (uploadState.running) {
                        OutlinedButton(
                            onClick = { showCancelDialog = true },
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.danger),
                        ) {
                            Icon(Icons.Rounded.Stop, contentDescription = null, modifier = Modifier.size(16.dp))
                            Spacer(Modifier.width(4.dp))
                            Text("中止")
                        }
                    }
                }
            }
        }

        // Step 04: Live Companion Telemetry HUD
        if (uploadState.running || uploadState.logs.isNotEmpty() || uploadState.result != null) {
            item {
                SectionCard(step = "04", title = "实时伴随遥测") {
                    val elapsedS = if (uploadState.startEpochS > 0L) {
                        (nowEpochS - uploadState.startEpochS).coerceAtLeast(0L)
                    } else 0L
                    val totalSpanS = if (uploadState.endEpochS > uploadState.startEpochS) {
                        (uploadState.endEpochS - uploadState.startEpochS).coerceAtLeast(1L)
                    } else 0L
                    val timeFrac = if (totalSpanS > 0L && uploadState.running && !isLoopback) {
                        (elapsedS.toFloat() / totalSpanS.toFloat()).coerceIn(0f, 0.99f)
                    } else if (uploadState.totalBatches > 0) {
                        uploadState.completedBatches.toFloat() / uploadState.totalBatches.toFloat()
                    } else 0f
                    val nextBatchRemainS = if (uploadState.nextBatchEpochS > 0L && uploadState.running && !isLoopback) {
                        (uploadState.nextBatchEpochS - nowEpochS).coerceAtLeast(0L)
                    } else 0L

                    if (uploadState.running && route != null) {
                        Box(
                            modifier = Modifier
                                .fillMaxWidth()
                                .height(132.dp)
                                .clip(RoundedCornerShape(10.dp))
                                .background(colors.canvasBg),
                        ) {
                            StadiumTrackCanvas(
                                route = route,
                                compact = true,
                                progressFraction = timeFrac,
                                modifier = Modifier.fillMaxSize(),
                            )
                        }
                        Spacer(Modifier.height(8.dp))
                        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            MetricTile("已耗时", fmtMmSs(elapsedS.toInt()), Modifier.weight(1f))
                            MetricTile("下批倒计时", if (isLoopback) "快传" else fmtMmSs(nextBatchRemainS.toInt()), Modifier.weight(1f))
                            MetricTile(
                                "模拟里程",
                                "${fmt2((uploadState.plannedDistanceM / 1000.0) * timeFrac)} km",
                                Modifier.weight(1f),
                            )
                        }
                        Spacer(Modifier.height(8.dp))
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(uploadState.statusText, fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text(
                            text = "${uploadState.completedBatches}/${uploadState.totalBatches}",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 12.sp,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Spacer(Modifier.height(6.dp))
                    LinearProgressIndicator(
                        progress = { timeFrac.coerceIn(0f, 1f) },
                        modifier = Modifier
                            .fillMaxWidth()
                            .height(7.dp)
                            .clip(RoundedCornerShape(4.dp)),
                    )
                    if (uploadState.recordId.isNotBlank()) {
                        Spacer(Modifier.height(4.dp))
                        Text(
                            text = "记录 ID: ${uploadState.recordId}" +
                                (if (uploadState.endEpochS > 0L && !isLoopback) "  ·  预计结束 ${SessionBundleBuilder.formatClockCn(uploadState.endEpochS)}" else ""),
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.sp,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    val finalRes = uploadState.result
                    if (finalRes != null) {
                        Spacer(Modifier.height(10.dp))
                        val ok = finalRes.ok && finalRes.qualified != "N"
                        val col = if (ok) colors.emerald else colors.danger
                        val bg = if (ok) colors.emeraldBg else colors.dangerBg
                        Surface(
                            shape = RoundedCornerShape(10.dp),
                            color = bg,
                            border = BorderStroke(1.dp, col.copy(alpha = 0.45f)),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier.padding(10.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Icon(
                                    imageVector = if (ok) Icons.Rounded.CheckCircle else Icons.Rounded.ErrorOutline,
                                    contentDescription = null,
                                    tint = col,
                                )
                                Column {
                                    Text(
                                        text = when {
                                            finalRes.ok && finalRes.qualified == "Y" -> "上传完成 · 服务端判定合格"
                                            finalRes.ok && finalRes.qualified == "N" -> "结算返回 · 服务端判定不合格"
                                            finalRes.ok -> "结算完成（未返回 qualified）"
                                            else -> "上传未成功"
                                        },
                                        fontWeight = FontWeight.SemiBold,
                                        color = col,
                                        fontSize = 13.sp,
                                    )
                                    Text(
                                        text = "ID: ${finalRes.recordId.ifBlank { "-" }}  ·  ${finalRes.message}",
                                        fontFamily = FontFamily.Monospace,
                                        fontSize = 11.sp,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                    }

                    if (uploadState.logs.isNotEmpty()) {
                        Spacer(Modifier.height(10.dp))
                        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                        Spacer(Modifier.height(6.dp))
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text("请求时间线（点击条目展开详情）", fontSize = 11.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            TextButton(
                                onClick = {
                                    val txt = uploadState.logs.joinToString("\n") { l ->
                                        "${l.stage} | HTTP=${l.httpCode ?: "-"} | biz=${l.bizCode} | pts=${l.points} | ${l.detail}"
                                    }
                                    scope.launch {
                                        clipboard.setClipEntry(ClipEntry(ClipData.newPlainText("yz-logs", txt)))
                                        onCopyText("已复制诊断日志")
                                    }
                                },
                            ) {
                                Icon(Icons.Rounded.ContentCopy, contentDescription = null, modifier = Modifier.size(14.dp))
                                Spacer(Modifier.width(3.dp))
                                Text("复制日志", fontSize = 11.sp)
                            }
                        }
                        uploadState.logs.forEachIndexed { idx, log ->
                            val isExp = expandLogIdx == idx || log.isError
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = if (log.isError) colors.dangerBg else MaterialTheme.colorScheme.surfaceVariant,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(vertical = 2.dp)
                                    .clickable { expandLogIdx = if (expandLogIdx == idx) -1 else idx },
                            ) {
                                Column(modifier = Modifier.padding(horizontal = 8.dp, vertical = 6.dp)) {
                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.SpaceBetween,
                                    ) {
                                        Text(
                                            text = "${log.stage} · HTTP ${log.httpCode ?: "-"} · biz ${log.bizCode}",
                                            fontFamily = FontFamily.Monospace,
                                            fontSize = 11.sp,
                                            fontWeight = if (log.isError) FontWeight.SemiBold else FontWeight.Normal,
                                            color = if (log.isError) colors.danger else MaterialTheme.colorScheme.onSurface,
                                        )
                                        Text(
                                            text = if (log.points > 0) "${log.points} pts" else SessionBundleBuilder.formatClockCn(log.tsEpochS),
                                            fontFamily = FontFamily.Monospace,
                                            fontSize = 10.sp,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                    if (isExp && log.detail.isNotBlank()) {
                                        Text(
                                            text = log.detail,
                                            fontFamily = FontFamily.Monospace,
                                            fontSize = 11.sp,
                                            color = if (log.isError) colors.danger else MaterialTheme.colorScheme.onSurfaceVariant,
                                            modifier = Modifier.padding(top = 2.dp),
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PipelineStepper(
    step1Done: Boolean,
    step2Done: Boolean,
    step3Done: Boolean,
    step4Done: Boolean,
    step4Active: Boolean,
) {
    val colors = YunzhiTheme.colors
    val steps = listOf(
        Triple("1", "凭据", step1Done to false),
        Triple("2", "预检", step2Done to false),
        Triple("3", "核对", step3Done to false),
        Triple("4", "伴随", step4Done to step4Active),
    )
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(12.dp))
            .background(MaterialTheme.colorScheme.surface)
            .padding(horizontal = 10.dp, vertical = 8.dp),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        steps.forEachIndexed { idx, (num, label, state) ->
            val (done, active) = state
            val dotBg = when {
                done -> colors.emerald
                active -> colors.blue
                else -> MaterialTheme.colorScheme.surfaceVariant
            }
            val dotFg = if (done || active) Color.White else MaterialTheme.colorScheme.onSurfaceVariant
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp),
            ) {
                Box(
                    contentAlignment = Alignment.Center,
                    modifier = Modifier
                        .size(20.dp)
                        .clip(CircleShape)
                        .background(dotBg),
                ) {
                    Text(if (done) "✓" else num, fontSize = 10.sp, fontWeight = FontWeight.Bold, color = dotFg)
                }
                Text(
                    label,
                    fontSize = 11.sp,
                    fontWeight = if (done || active) FontWeight.SemiBold else FontWeight.Normal,
                    color = if (done || active) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            if (idx < steps.lastIndex) {
                Box(
                    modifier = Modifier
                        .width(16.dp)
                        .height(1.dp)
                        .background(if (done) colors.emerald else MaterialTheme.colorScheme.outlineVariant),
                )
            }
        }
    }
}

@Composable
private fun RadarCaptureBox(
    captureState: CaptureUiState,
    onStartCapture: () -> Unit,
    onStopCapture: () -> Unit,
    onLaunchYunzhi: () -> Unit,
) {
    val colors = YunzhiTheme.colors
    val pulseScale = if (captureState.active) {
        val transition = rememberInfiniteTransition(label = "radar")
        transition.animateFloat(
            initialValue = 1.0f,
            targetValue = 1.75f,
            animationSpec = infiniteRepeatable(tween(1200, easing = LinearEasing), RepeatMode.Restart),
            label = "scale",
        ).value
    } else 1.0f

    Surface(
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceVariant,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
                modifier = Modifier.fillMaxWidth(),
            ) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Box(contentAlignment = Alignment.Center, modifier = Modifier.size(26.dp)) {
                        if (captureState.active) {
                            Box(
                                modifier = Modifier
                                    .size(22.dp)
                                    .scale(pulseScale)
                                    .clip(CircleShape)
                                    .background(colors.emerald.copy(alpha = 0.25f)),
                            )
                        }
                        Icon(
                            imageVector = Icons.Rounded.Radar,
                            contentDescription = null,
                            tint = if (captureState.active) colors.emerald else colors.blue,
                            modifier = Modifier.size(20.dp),
                        )
                    }
                    Text("免 Root 自动抓包（VPN 透明分流）", fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                }
                StatusPill(
                    text = if (captureState.active) "监听中" else "未开启",
                    color = if (captureState.active) colors.emerald else MaterialTheme.colorScheme.onSurfaceVariant,
                    bg = if (captureState.active) colors.emeraldBg else MaterialTheme.colorScheme.surface,
                )
            }

            Text(
                text = "透明分流 HFUT 目标（210.45.246.53），不改系统代理、不装 CA 证书，其他网页与 HTTPS 直连不受影响；抓到凭据或 3 分钟超时自动关闭。",
                fontSize = 11.sp,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            if (captureState.active) {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(
                        text = "倒计时 ${fmtMmSs(captureState.remainingS)}",
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        color = colors.emerald,
                    )
                    Text(
                        text = "已观察请求 ${captureState.requestsSeen} 条",
                        fontFamily = FontFamily.Monospace,
                        fontSize = 12.sp,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (captureState.active) {
                    OutlinedButton(onClick = onStopCapture) {
                        Icon(Icons.Rounded.Stop, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("停止抓包")
                    }
                } else {
                    Button(onClick = onStartCapture) {
                        Icon(Icons.Rounded.Radar, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("开启自动抓包")
                    }
                }
                OutlinedButton(onClick = onLaunchYunzhi) {
                    Icon(Icons.AutoMirrored.Rounded.Launch, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("打开云运动")
                }
            }

            if (!captureState.error.isNullOrBlank()) {
                BannerText(captureState.error, colors.danger, colors.dangerBg)
            } else if (captureState.message.isNotBlank()) {
                BannerText(
                    captureState.message,
                    if (captureState.captured != null) colors.emerald else colors.blue,
                    if (captureState.captured != null) colors.emeraldBg else colors.blueBg,
                )
            }
        }
    }
}

@Composable
internal fun SectionCard(
    step: String,
    title: String,
    content: @Composable () -> Unit,
) {
    Card(
        shape = RoundedCornerShape(16.dp),
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(modifier = Modifier.padding(14.dp)) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                modifier = Modifier.padding(bottom = 10.dp),
            ) {
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(6.dp))
                        .background(MaterialTheme.colorScheme.primaryContainer)
                        .padding(horizontal = 7.dp, vertical = 2.dp),
                ) {
                    Text(
                        text = step,
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        fontSize = 10.sp,
                        color = MaterialTheme.colorScheme.onPrimaryContainer,
                    )
                }
                Text(title, fontWeight = FontWeight.SemiBold, fontSize = 15.sp)
            }
            content()
        }
    }
}

@Composable
internal fun StatusPill(text: String, color: Color, bg: Color = color.copy(alpha = 0.14f)) {
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(999.dp))
            .background(bg)
            .padding(horizontal = 9.dp, vertical = 3.dp),
    ) {
        Text(
            text = text,
            fontSize = 11.sp,
            fontWeight = FontWeight.SemiBold,
            color = color,
        )
    }
}

@Composable
private fun MiniBadge(text: String, bg: Color, fg: Color) {
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(6.dp))
            .background(bg)
            .padding(horizontal = 7.dp, vertical = 3.dp),
    ) {
        Text(text, fontSize = 10.sp, fontWeight = FontWeight.SemiBold, fontFamily = FontFamily.Monospace, color = fg)
    }
}

@Composable
internal fun BannerText(text: String, color: Color, bg: Color = color.copy(alpha = 0.10f)) {
    Text(
        text = text,
        fontSize = 12.sp,
        color = color,
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(8.dp))
            .background(bg)
            .padding(horizontal = 10.dp, vertical = 6.dp),
    )
}

@Composable
internal fun MetricTile(
    label: String,
    value: String,
    modifier: Modifier = Modifier,
) {
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(10.dp))
            .background(MaterialTheme.colorScheme.surfaceVariant)
            .padding(horizontal = 8.dp, vertical = 7.dp),
    ) {
        Text(label, fontSize = 10.sp, color = MaterialTheme.colorScheme.onSurfaceVariant, maxLines = 1)
        Spacer(Modifier.height(2.dp))
        Text(
            value,
            fontWeight = FontWeight.Bold,
            fontSize = 12.sp,
            fontFamily = FontFamily.Monospace,
            maxLines = 1,
        )
    }
}

internal fun fmt1(v: Double): String = String.format(Locale.US, "%.1f", v)
internal fun fmt2(v: Double): String = String.format(Locale.US, "%.2f", v)

internal fun fmtMmSs(totalS: Int): String {
    val s = totalS.coerceAtLeast(0)
    return String.format(Locale.US, "%02d:%02d", s / 60, s % 60)
}

internal fun fmtPaceMinSec(paceMinKm: Double): String {
    val totalSec = (paceMinKm * 60.0).roundToInt().coerceAtLeast(1)
    return String.format(Locale.US, "%d'%02d\"", totalSec / 60, totalSec % 60)
}
