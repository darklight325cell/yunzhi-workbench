package com.yunzhi.workbench.ui

import android.content.Intent
import android.net.Uri
import android.provider.Settings
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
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
import androidx.compose.material.icons.rounded.BatteryChargingFull
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.DeleteSweep
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.yunzhi.workbench.protocol.YunzhiClient
import com.yunzhi.workbench.storage.RunHistoryItem
import com.yunzhi.workbench.ui.theme.YunzhiTheme

@Composable
fun SettingsScreen(
    targetBase: String,
    darkTheme: Boolean,
    history: List<RunHistoryItem>,
    onSelectTarget: (String) -> Unit,
    onToggleTheme: () -> Unit,
    onClearHistory: () -> Unit,
    onClearCredentials: () -> Unit,
) {
    val colors = YunzhiTheme.colors
    val context = LocalContext.current
    var showClearCredDialog by rememberSaveable { mutableStateOf(false) }
    var showClearHistDialog by rememberSaveable { mutableStateOf(false) }
    var customUrlInput by rememberSaveable(targetBase) { mutableStateOf(targetBase) }
    var customUrlError by rememberSaveable { mutableStateOf<String?>(null) }

    if (showClearCredDialog) {
        AlertDialog(
            onDismissRequest = { showClearCredDialog = false },
            title = { Text("清除本地加密凭据？") },
            text = { Text("将移除 Android Keystore 加密存储中的抓包内容与 Token，历史记录不受影响。") },
            confirmButton = {
                TextButton(
                    onClick = {
                        showClearCredDialog = false
                        onClearCredentials()
                    },
                ) { Text("确认清除", color = colors.danger) }
            },
            dismissButton = {
                TextButton(onClick = { showClearCredDialog = false }) { Text("取消") }
            },
        )
    }

    if (showClearHistDialog) {
        AlertDialog(
            onDismissRequest = { showClearHistDialog = false },
            title = { Text("清空本地上传历史？") },
            text = { Text("仅清除本机显示的记录列表，不影响服务端已入库记录。") },
            confirmButton = {
                TextButton(
                    onClick = {
                        showClearHistDialog = false
                        onClearHistory()
                    },
                ) { Text("确认清空", color = colors.danger) }
            },
            dismissButton = {
                TextButton(onClick = { showClearHistDialog = false }) { Text("取消") }
            },
        )
    }

    val targets = listOf(
        Triple("HFUT 生产（/m-api/ · 支持免 Root 透明抓包）", YunzhiClient.HFUT_BASE, "实时节奏"),
        Triple("本机回环沙箱（127.0.0.1:8766/m-api/）", YunzhiClient.SANDBOX_BASE, "快传演练"),
        Triple("应用层网关（/api/ · 非跑步上传端点）", YunzhiClient.APP_LAYER_BASE, "仅调试"),
    )

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        item {
            SectionCard(step = "TGT", title = "目标接口预设") {
                targets.forEach { (label, url, badge) ->
                    val isLoop = YunzhiClient.isLoopback(url)
                    Surface(
                        shape = RoundedCornerShape(10.dp),
                        border = BorderStroke(
                            1.dp,
                            if (targetBase == url) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outlineVariant,
                        ),
                        onClick = { onSelectTarget(url) },
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 3.dp),
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 8.dp, vertical = 7.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(selected = targetBase == url, onClick = { onSelectTarget(url) })
                            Column(modifier = Modifier.weight(1f)) {
                                Text(label, fontSize = 12.sp, fontWeight = FontWeight.Medium)
                                Text(
                                    url,
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 10.sp,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            StatusPill(
                                text = badge,
                                color = if (isLoop) colors.blue else colors.amber,
                                bg = if (isLoop) colors.blueBg else colors.amberBg,
                            )
                        }
                    }
                }

                Spacer(Modifier.height(8.dp))
                OutlinedTextField(
                    value = customUrlInput,
                    onValueChange = { customUrlInput = it; customUrlError = null },
                    label = { Text("自定义目标基址（http/https）") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                    textStyle = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                )
                if (customUrlError != null) {
                    Spacer(Modifier.height(4.dp))
                    BannerText(customUrlError!!, colors.danger, colors.dangerBg)
                }
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    TextButton(
                        onClick = {
                            val norm = YunzhiClient.normalizeBase(customUrlInput)
                            if (YunzhiClient.isValidHttpUrl(norm)) {
                                customUrlError = null
                                onSelectTarget(norm)
                            } else {
                                customUrlError = "请输入合法的 http:// 或 https:// 地址"
                            }
                        },
                    ) { Text("应用自定义地址") }
                }
            }
        }

        item {
            SectionCard(step = "UI", title = "外观与后台保活") {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .clickable { onToggleTheme() }
                        .padding(vertical = 4.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column {
                        Text("深色遥测主题", fontSize = 13.sp, fontWeight = FontWeight.Medium)
                        Text(
                            if (darkTheme) "Dark Telemetry" else "Light Lab",
                            fontSize = 11.sp,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Switch(checked = darkTheme, onCheckedChange = { onToggleTheme() })
                }

                Spacer(Modifier.height(8.dp))
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                Spacer(Modifier.height(8.dp))

                Text(
                    text = "实时上传通常需 12–40 分钟。建议设为「无限制后台运行 / 忽略电池优化」，并在多任务界面给应用加锁，防止国产 ROM 杀进程。",
                    fontSize = 12.sp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(8.dp))
                OutlinedButton(
                    onClick = {
                        val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                            data = Uri.parse("package:${context.packageName}")
                        }
                        runCatching { context.startActivity(intent) }.onFailure {
                            runCatching { context.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
                        }
                    },
                ) {
                    Icon(Icons.Rounded.BatteryChargingFull, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("打开电池优化设置")
                }
            }
        }

        item {
            SectionCard(step = "LOG", title = "最近上传记录（本地保留 20 条）") {
                if (history.isEmpty()) {
                    Text("暂无上传记录。", fontSize = 12.sp, color = MaterialTheme.colorScheme.onSurfaceVariant)
                } else {
                    history.forEachIndexed { idx, item ->
                        if (idx > 0) {
                            HorizontalDivider(
                                color = MaterialTheme.colorScheme.outlineVariant,
                                modifier = Modifier.padding(vertical = 8.dp),
                            )
                        }
                        val (label, col, bg) = when (item.qualified) {
                            "Y" -> Triple("合格", colors.emerald, colors.emeraldBg)
                            "N" -> Triple("不合格", colors.danger, colors.dangerBg)
                            else -> Triple("待定", colors.amber, colors.amberBg)
                        }
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                                Text(
                                    text = "${item.distanceKm} km · ${item.raType.ifBlank { "-" }} · ID ${item.recordId}",
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 12.sp,
                                    fontWeight = FontWeight.SemiBold,
                                )
                                Text(
                                    text = item.timeRange + (if (item.pace.isNotBlank()) " · ${item.pace}'/km" else "") +
                                        (if (item.durationS > 0) " · ${fmtMmSs(item.durationS)}" else ""),
                                    fontFamily = FontFamily.Monospace,
                                    fontSize = 10.sp,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                                if (item.message.isNotBlank()) {
                                    Text(
                                        text = item.message,
                                        fontSize = 11.sp,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                            StatusPill(text = label, color = col, bg = bg)
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                    TextButton(onClick = { showClearHistDialog = true }) {
                        Icon(Icons.Rounded.DeleteSweep, contentDescription = null, modifier = Modifier.size(16.dp), tint = colors.danger)
                        Spacer(Modifier.width(4.dp))
                        Text("清空历史记录", color = colors.danger, fontSize = 12.sp)
                    }
                }
            }
        }

        item {
            SectionCard(step = "SEC", title = "凭据与隐私") {
                Text(
                    text = "抓包内容通过 Android Keystore AES-256-GCM 加密保存在本机私有存储中，不会上传到任何第三方服务器；明文 HTTP 仅限 210.45.246.53 与本机回环。",
                    fontSize = 12.sp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(8.dp))
                OutlinedButton(
                    onClick = { showClearCredDialog = true },
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = colors.danger),
                ) {
                    Icon(Icons.Rounded.DeleteOutline, contentDescription = null, modifier = Modifier.size(16.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("清除本地加密凭据")
                }
            }
        }
    }
}
