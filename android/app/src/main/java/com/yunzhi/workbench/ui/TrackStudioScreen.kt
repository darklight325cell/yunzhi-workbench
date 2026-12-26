package com.yunzhi.workbench.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Remove
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.yunzhi.workbench.engine.GeneratedRoute
import com.yunzhi.workbench.engine.LaneMode
import com.yunzhi.workbench.engine.RunParams
import com.yunzhi.workbench.ui.theme.YunzhiTheme
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TrackStudioScreen(
    params: RunParams,
    route: GeneratedRoute?,
    isGenerating: Boolean,
    generationError: String?,
    onParamsChange: (RunParams) -> Unit,
    onRerollSeed: () -> Unit,
    onLockAndGoUpload: () -> Unit,
) {
    val colors = YunzhiTheme.colors
    var showAdvanced by rememberSaveable { mutableStateOf(false) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Track Canvas Card
        item {
            SectionCard(step = "MAP", title = "HFUT 400m 标准田径场实时遥测") {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .height(290.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(colors.canvasBg),
                ) {
                    StadiumTrackCanvas(route = route, modifier = Modifier.fillMaxSize())
                    route?.let { r ->
                        Box(
                            modifier = Modifier
                                .align(Alignment.TopStart)
                                .padding(10.dp)
                                .clip(RoundedCornerShape(8.dp))
                                .background(Color.Black.copy(alpha = 0.62f))
                                .padding(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            Text(
                                text = "${fmt2(r.distanceM / 1000.0)} km · ${fmtMmSs(r.durationS)} (+${r.pauseSeconds}s) · ${r.points.size} pts",
                                color = Color.White,
                                fontFamily = FontFamily.Monospace,
                                fontSize = 11.sp,
                            )
                        }
                    }
                    if (isGenerating) {
                        Box(
                            modifier = Modifier
                                .align(Alignment.BottomCenter)
                                .padding(bottom = 10.dp)
                                .clip(RoundedCornerShape(999.dp))
                                .background(Color.Black.copy(alpha = 0.68f))
                                .padding(horizontal = 12.dp, vertical = 5.dp),
                        ) {
                            Text("正在合成物理流形…", color = Color.White, fontSize = 11.sp)
                        }
                    }
                }

                // Pace legend
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 8.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        LegendDot("<5'30\"", colors.danger)
                        LegendDot("5'30\"–6'24\"", colors.emerald)
                        LegendDot("6'24\"–7'30\"", colors.blue)
                        LegendDot(">7'30\"", colors.amber)
                    }
                    Text(
                        text = "#${params.seed}",
                        fontFamily = FontFamily.Monospace,
                        fontSize = 11.sp,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }

                if (generationError != null) {
                    Spacer(Modifier.height(6.dp))
                    BannerText("轨迹合成失败：$generationError", colors.danger, colors.dangerBg)
                }

                Spacer(Modifier.height(8.dp))
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    OutlinedButton(onClick = onRerollSeed, modifier = Modifier.weight(1f)) {
                        Icon(Icons.Rounded.Refresh, contentDescription = null, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(4.dp))
                        Text("重摇种子")
                    }
                    Button(
                        enabled = route != null && !isGenerating && route.diagnostics.tier1Passed && route.diagnostics.tier2Passed,
                        onClick = onLockAndGoUpload,
                        modifier = Modifier.weight(1f),
                    ) {
                        Text("锁定并去上传")
                        Spacer(Modifier.width(4.dp))
                        Icon(Icons.AutoMirrored.Rounded.ArrowForward, contentDescription = null, modifier = Modifier.size(16.dp))
                    }
                }
            }
        }

        // Dual Sparkline Telemetry Card
        item {
            route?.takeIf { it.points.size >= 4 }?.let { r ->
                SectionCard(step = "WAV", title = "配速与步频双模波形") {
                    val paces = r.points.map { it.pace }
                    val cads = r.points.map { it.cadence }
                    SparklinePanel(
                        label = "瞬时配速 (min/km)",
                        values = paces,
                        color = colors.blue,
                        statText = "均 ${fmt2(r.pace)} · 范围 ${fmt2(paces.minOrNull() ?: 0.0)}–${fmt2(paces.maxOrNull() ?: 0.0)}",
                    )
                    Spacer(Modifier.height(10.dp))
                    SparklinePanel(
                        label = "双峰步频 (spm)",
                        values = cads,
                        color = colors.emerald,
                        statText = "均 ${fmt1(r.cadence)} · 步行占比 ${pct(r.diagnostics.walkFraction)}",
                    )
                }
            }
        }

        // Diagnostics Card (never removed during regeneration)
        item {
            SectionCard(step = "CHK", title = "本地 Tier 1 / Tier 2 真实体检") {
                val d = route?.diagnostics
                if (d == null) {
                    Text("等待首次轨迹合成完成…", fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                } else {
                    Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        DiagBox(
                            title = "Tier 1 协议指纹",
                            passed = d.tier1Passed,
                            lines = listOf(
                                "f32 里程精确: ${pct(d.f32ExactRatio)}",
                                "0.01 格点: ${pct(d.speedLatticeRatio)}",
                                "速度标准差: ${fmt2(d.speedStd)}",
                                "墙钟因果: ${d.wallSpanS}s (${if (d.wallCausalityOk) "OK" else "FAIL"})",
                                "06–22 窗口: ${if (d.inSchoolWindow) "内" else "外"}",
                            ),
                            modifier = Modifier.weight(1f),
                        )
                        DiagBox(
                            title = "Tier 2 物理与围栏",
                            passed = d.tier2Passed,
                            lines = listOf(
                                "深草/边缘: ${d.deepInfieldHits}/${d.infieldHits}",
                                "最大速度: ${fmt2(d.maxSpeedMps)} m/s",
                                "p99 侧向: ${fmt2(d.p99LatAccel)} m/s²",
                                "步幅: ${fmt2(d.minStrideM)}–${fmt2(d.maxStrideM)} m",
                                "围栏/逆时针: ${pct(d.insideFenceRatio)}/${if (d.ccwOk) "CCW" else "CW"}",
                                "打卡/顺序: ${if (d.checkpointsHitAll) "全" else "漏"}/${if (d.orderOk) "对" else "错"}",
                            ),
                            modifier = Modifier.weight(1f),
                        )
                    }
                }
            }
        }

        // Precision Controls Card
        item {
            SectionCard(step = "CFG", title = "轨迹与物理参数") {
                if (params.distanceM / 1000.0 + 1e-3 < params.minDistanceKm) {
                    BannerText(
                        "当前距离 ${fmt2(params.distanceM / 1000.0)} km 低于最低合格线 ${fmt2(params.minDistanceKm)} km，上传会被判定不合格。",
                        colors.amber,
                        colors.amberBg,
                    )
                    Spacer(Modifier.height(8.dp))
                }
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    modifier = Modifier.padding(bottom = 4.dp),
                ) {
                    listOf(2.0, 2.5, 3.0, 4.0, 5.0).forEach { km ->
                        FilterChip(
                            selected = abs(params.distanceM - km * 1000.0) < 10.0,
                            onClick = { onParamsChange(params.copy(distanceM = km * 1000.0)) },
                            label = { Text("${fmt1(km)} km") },
                        )
                    }
                }

                PrecisionSliderRow(
                    label = "目标距离",
                    valueText = "${fmt2(params.distanceM / 1000.0)} km",
                    value = (params.distanceM / 1000.0).toFloat(),
                    range = 1.0f..5.0f,
                    step = 0.1f,
                    onChange = { onParamsChange(params.copy(distanceM = ((it * 10.0).roundToInt() * 100.0).coerceIn(1000.0, 5000.0))) },
                )
                PrecisionSliderRow(
                    label = "平均配速",
                    valueText = "${fmtPaceMinSec(params.paceMinKm)} (${fmt2(params.paceMinKm)})",
                    value = params.paceMinKm.toFloat(),
                    range = 4.5f..8.5f,
                    step = 0.1f,
                    onChange = { onParamsChange(params.copy(paceMinKm = ((it * 10.0).roundToInt() / 10.0).coerceIn(4.5, 8.5))) },
                )
                PrecisionSliderRow(
                    label = "目标步频",
                    valueText = "${params.cadenceSpm.roundToInt()} spm",
                    value = params.cadenceSpm.toFloat(),
                    range = 130f..185f,
                    step = 1f,
                    onChange = { onParamsChange(params.copy(cadenceSpm = it.roundToInt().coerceIn(130, 185).toDouble())) },
                )
                PrecisionSliderRow(
                    label = "配速/用时波动",
                    valueText = "±${(params.paceJitter * 100.0).roundToInt()}%",
                    value = params.paceJitter.toFloat(),
                    range = 0f..0.15f,
                    step = 0.01f,
                    onChange = { onParamsChange(params.copy(paceJitter = ((it * 100.0).roundToInt() / 100.0).coerceIn(0.0, 0.15))) },
                )
                PrecisionSliderRow(
                    label = "步频随机偏移",
                    valueText = "±${(params.cadenceJitter * 100.0).roundToInt()}%",
                    value = params.cadenceJitter.toFloat(),
                    range = 0f..0.15f,
                    step = 0.01f,
                    onChange = { onParamsChange(params.copy(cadenceJitter = ((it * 100.0).roundToInt() / 100.0).coerceIn(0.0, 0.15))) },
                )

                Spacer(Modifier.height(6.dp))
                Text("打卡规则", fontSize = 12.sp, fontWeight = FontWeight.Medium)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 4.dp)) {
                    listOf("T3" to "T3 · 随机5点", "T4" to "T4 · 顺序6点", "T1" to "T1 · 自由跑(0点)").forEach { (code, label) ->
                        FilterChip(
                            selected = params.raType == code,
                            onClick = { onParamsChange(params.copy(raType = code)) },
                            label = { Text(label) },
                        )
                    }
                }

                Spacer(Modifier.height(6.dp))
                Text("跑道偏好", fontSize = 12.sp, fontWeight = FontWeight.Medium)
                FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.padding(top = 4.dp)) {
                    LaneMode.entries.forEach { mode ->
                        FilterChip(
                            selected = params.laneMode == mode,
                            onClick = { onParamsChange(params.copy(laneMode = mode)) },
                            label = { Text(mode.label) },
                        )
                    }
                }

                Spacer(Modifier.height(6.dp))
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .clickable { onParamsChange(params.copy(strictNoGrass = !params.strictNoGrass)) }
                        .padding(vertical = 4.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text("严格禁止踩草坪", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text(
                            "开启后将内场边缘也纳入强制保护边界",
                            fontSize = 11.sp,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Switch(
                        checked = params.strictNoGrass,
                        onCheckedChange = { onParamsChange(params.copy(strictNoGrass = it)) },
                    )
                }

                Spacer(Modifier.height(4.dp))
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .clickable { showAdvanced = !showAdvanced }
                        .padding(vertical = 6.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("高级物理参数（暂停概率 / 漂移 / 采样间隔）", fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    Icon(if (showAdvanced) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, contentDescription = null)
                }
                AnimatedVisibility(visible = showAdvanced) {
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        PrecisionSliderRow(
                            label = "中途暂停概率",
                            valueText = pct(params.pauseProb),
                            value = params.pauseProb.toFloat(),
                            range = 0f..1f,
                            step = 0.05f,
                            onChange = { onParamsChange(params.copy(pauseProb = ((it * 20.0).roundToInt() / 20.0).coerceIn(0.0, 1.0))) },
                        )
                        PrecisionSliderRow(
                            label = "横向漂移幅度 (wander)",
                            valueText = fmt2(params.wander),
                            value = params.wander.toFloat(),
                            range = 0.0f..1.2f,
                            step = 0.05f,
                            onChange = { onParamsChange(params.copy(wander = ((it * 20.0).roundToInt() / 20.0).coerceIn(0.0, 1.2))) },
                        )
                        Text("采样间隔 (秒)", fontSize = 12.sp, fontWeight = FontWeight.Medium)
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            listOf(1, 2, 3).forEach { s ->
                                FilterChip(
                                    selected = params.sampleSeconds == s,
                                    onClick = { onParamsChange(params.copy(sampleSeconds = s)) },
                                    label = { Text("${s}s") },
                                )
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun SparklinePanel(
    label: String,
    values: List<Double>,
    color: Color,
    statText: String,
) {
    val bg = MaterialTheme.colorScheme.surfaceVariant
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .clip(RoundedCornerShape(10.dp))
            .background(bg)
            .padding(10.dp),
    ) {
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(label, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
            Text(statText, fontSize = 10.sp, fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.height(6.dp))
        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .height(48.dp),
        ) {
            if (values.size < 2) return@Canvas
            val minV = values.minOrNull() ?: 0.0
            val maxV = values.maxOrNull() ?: 1.0
            val span = (maxV - minV).coerceAtLeast(1e-3)
            val path = Path()
            values.forEachIndexed { idx, v ->
                val x = (idx.toFloat() / (values.size - 1)) * size.width
                val y = size.height - (((v - minV) / span).toFloat() * (size.height - 6f) + 3f)
                if (idx == 0) path.moveTo(x, y) else path.lineTo(x, y)
            }
            drawPath(path, color = color, style = Stroke(width = 2.2f, cap = StrokeCap.Round, join = StrokeJoin.Round))
        }
    }
}

@Composable
private fun DiagBox(
    title: String,
    passed: Boolean,
    lines: List<String>,
    modifier: Modifier = Modifier,
) {
    val colors = YunzhiTheme.colors
    Column(
        modifier = modifier
            .clip(RoundedCornerShape(10.dp))
            .background(MaterialTheme.colorScheme.surfaceVariant)
            .padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(title, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
            StatusPill(
                text = if (passed) "PASS" else "WARN",
                color = if (passed) colors.emerald else colors.amber,
                bg = if (passed) colors.emeraldBg else colors.amberBg,
            )
        }
        lines.forEach {
            Text(it, fontSize = 10.sp, fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun PrecisionSliderRow(
    label: String,
    valueText: String,
    value: Float,
    range: ClosedFloatingPointRange<Float>,
    step: Float,
    onChange: (Float) -> Unit,
) {
    val colors = YunzhiTheme.colors
    Column(modifier = Modifier.fillMaxWidth()) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(label, fontSize = 12.sp, fontWeight = FontWeight.Medium)
            Row(verticalAlignment = Alignment.CenterVertically) {
                IconButton(
                    onClick = { onChange((value - step).coerceIn(range.start, range.endInclusive)) },
                    modifier = Modifier.size(28.dp),
                ) {
                    Icon(Icons.Rounded.Remove, contentDescription = "减小", modifier = Modifier.size(16.dp))
                }
                Text(valueText, fontSize = 12.sp, fontFamily = FontFamily.Monospace, color = colors.blue)
                IconButton(
                    onClick = { onChange((value + step).coerceIn(range.start, range.endInclusive)) },
                    modifier = Modifier.size(28.dp),
                ) {
                    Icon(Icons.Rounded.Add, contentDescription = "增大", modifier = Modifier.size(16.dp))
                }
            }
        }
        Slider(value = value.coerceIn(range.start, range.endInclusive), onValueChange = onChange, valueRange = range)
    }
}

@Composable
private fun LegendDot(label: String, color: Color) {
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp)) {
        Box(
            modifier = Modifier
                .size(7.dp)
                .clip(RoundedCornerShape(999.dp))
                .background(color),
        )
        Text(label, fontSize = 9.sp, fontFamily = FontFamily.Monospace, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

private fun pct(v: Double): String = String.format(Locale.US, "%.1f%%", v * 100.0)
