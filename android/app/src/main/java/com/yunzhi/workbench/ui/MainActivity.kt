package com.yunzhi.workbench.ui

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.VpnService
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Route
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material3.Badge
import androidx.compose.material3.BadgedBox
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.yunzhi.workbench.BuildConfig
import com.yunzhi.workbench.capture.CaptureStateHolder
import com.yunzhi.workbench.capture.CaptureVpnService
import com.yunzhi.workbench.service.RunUploadService
import com.yunzhi.workbench.service.UploadStateHolder
import com.yunzhi.workbench.ui.theme.YunzhiTheme

class MainActivity : ComponentActivity() {
    private val viewModel: WorkbenchViewModel by viewModels()

    private val notifPermissionLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { /* Best-effort notification permission on Android 13+. */ }

    private val vpnPrepareLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK) {
            startCaptureService()
        } else {
            CaptureStateHolder.update {
                it.copy(active = false, error = "未授予 VPN 权限，无法开启免 Root 自动抓包")
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        requestNotificationPermissionIfNeeded()

        setContent {
            val uiState by viewModel.uiState.collectAsStateWithLifecycle()

            DisposableEffect(uiState.darkTheme) {
                val style = if (uiState.darkTheme) {
                    SystemBarStyle.dark(Color.TRANSPARENT)
                } else {
                    SystemBarStyle.light(Color.TRANSPARENT, Color.TRANSPARENT)
                }
                enableEdgeToEdge(statusBarStyle = style, navigationBarStyle = style)
                onDispose {}
            }

            YunzhiTheme(darkTheme = uiState.darkTheme) {
                WorkbenchApp(
                    viewModel = viewModel,
                    uiState = uiState,
                    onStartCapture = { requestStartCapture() },
                    onStopCapture = { stopCaptureService() },
                    onLaunchYunzhi = { launchYunzhiApp() },
                    onStartUpload = { intent -> ContextCompat.startForegroundService(this, intent) },
                    onStopUpload = { stopUploadService() },
                )
            }
        }
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                this,
                Manifest.permission.POST_NOTIFICATIONS,
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) {
                notifPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
            }
        }
    }

    private fun requestStartCapture() {
        val prepareIntent = VpnService.prepare(this)
        if (prepareIntent != null) {
            vpnPrepareLauncher.launch(prepareIntent)
        } else {
            startCaptureService()
        }
    }

    private fun startCaptureService() {
        val intent = Intent(this, CaptureVpnService::class.java).apply {
            action = CaptureVpnService.ACTION_START
        }
        ContextCompat.startForegroundService(this, intent)
    }

    private fun stopCaptureService() {
        if (!CaptureStateHolder.state.value.active) return
        val intent = Intent(this, CaptureVpnService::class.java).apply {
            action = CaptureVpnService.ACTION_STOP
        }
        runCatching { startService(intent) }
    }

    private fun stopUploadService() {
        if (!UploadStateHolder.state.value.running) return
        val intent = Intent(this, RunUploadService::class.java).apply {
            action = RunUploadService.ACTION_STOP
        }
        runCatching { startService(intent) }
    }

    private fun launchYunzhiApp(): Boolean {
        val launchIntent = packageManager.getLaunchIntentForPackage(CaptureVpnService.TARGET_PACKAGE)
            ?: return false
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        startActivity(launchIntent)
        return true
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun WorkbenchApp(
    viewModel: WorkbenchViewModel,
    uiState: WorkbenchUiState,
    onStartCapture: () -> Unit,
    onStopCapture: () -> Unit,
    onLaunchYunzhi: () -> Boolean,
    onStartUpload: (Intent) -> Unit,
    onStopUpload: () -> Unit,
) {
    val snackbarHostState = remember { SnackbarHostState() }
    val captureState by CaptureStateHolder.state.collectAsStateWithLifecycle()
    val uploadState by UploadStateHolder.state.collectAsStateWithLifecycle()

    LaunchedEffect(uiState.snackbarMessage) {
        val msg = uiState.snackbarMessage ?: return@LaunchedEffect
        snackbarHostState.showSnackbar(msg)
        viewModel.consumeSnackbar()
    }

    var prevRunning by remember { mutableStateOf(false) }
    LaunchedEffect(uploadState.running) {
        if (prevRunning && !uploadState.running) {
            viewModel.refreshHistory()
        }
        prevRunning = uploadState.running
    }

    val serviceActive = captureState.active || uploadState.running
    val extColors = YunzhiTheme.colors

    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        snackbarHost = { SnackbarHost(snackbarHostState) },
        topBar = {
            TopAppBar(
                colors = TopAppBarDefaults.topAppBarColors(
                    containerColor = MaterialTheme.colorScheme.surface,
                    titleContentColor = MaterialTheme.colorScheme.onSurface,
                ),
                title = {
                    Column {
                        Text(
                            text = "云运动工作台",
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 18.sp,
                        )
                        Text(
                            text = "v${BuildConfig.VERSION_NAME} · 透明分流 / 原生国密 / 实时伴随",
                            fontSize = 11.sp,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
                actions = {
                    IconButton(onClick = viewModel::toggleTheme) {
                        Icon(
                            imageVector = if (uiState.darkTheme) Icons.Rounded.LightMode else Icons.Rounded.DarkMode,
                            contentDescription = "切换深浅主题",
                        )
                    }
                },
            )
        },
        bottomBar = {
            NavigationBar(containerColor = MaterialTheme.colorScheme.surface) {
                NavigationBarItem(
                    selected = uiState.selectedTab == 0,
                    onClick = { viewModel.selectTab(0) },
                    icon = {
                        BadgedBox(
                            badge = {
                                if (serviceActive) {
                                    Badge(containerColor = extColors.emerald)
                                }
                            },
                        ) {
                            Icon(Icons.Rounded.Bolt, contentDescription = null)
                        }
                    },
                    label = { Text("一键上传") },
                )
                NavigationBarItem(
                    selected = uiState.selectedTab == 1,
                    onClick = { viewModel.selectTab(1) },
                    icon = { Icon(Icons.Rounded.Route, contentDescription = null) },
                    label = { Text("轨迹工作台") },
                )
                NavigationBarItem(
                    selected = uiState.selectedTab == 2,
                    onClick = { viewModel.selectTab(2) },
                    icon = { Icon(Icons.Rounded.Settings, contentDescription = null) },
                    label = { Text("记录设置") },
                )
            }
        },
    ) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            when (uiState.selectedTab) {
                0 -> QuickUploadScreen(
                    uiState = uiState,
                    captureState = captureState,
                    uploadState = uploadState,
                    onCaptureTextChange = { viewModel.setCaptureText(it) },
                    onSelectModel = viewModel::selectModel,
                    onStartCapture = onStartCapture,
                    onStopCapture = onStopCapture,
                    onLaunchYunzhi = {
                        if (!onLaunchYunzhi()) {
                            viewModel.showMessage("未检测到云运动 App（com.yunzhi.tiyu）")
                        }
                    },
                    onRunPreflight = viewModel::runPreflightCheck,
                    onApplyTaskRule = viewModel::applyTaskRule,
                    onQuickUpdateParams = viewModel::updateRunParams,
                    onRerollSeed = viewModel::rerollSeed,
                    onAutoFixQualification = viewModel::autoFixForQualification,
                    onOpenStudio = { viewModel.selectTab(1) },
                    onConfirmCheckedChange = viewModel::setConfirmedIrreversible,
                    onStartUpload = {
                        val intent = viewModel.buildUploadIntent()
                        if (intent != null) {
                            onStartUpload(intent)
                        } else {
                            viewModel.showMessage("请先获取有效凭据并等待轨迹锁定")
                        }
                    },
                    onStopUpload = onStopUpload,
                    onCopyText = { msg -> viewModel.showMessage(msg) },
                )

                1 -> TrackStudioScreen(
                    params = uiState.runParams,
                    route = uiState.lockedRoute,
                    isGenerating = uiState.isGenerating,
                    generationError = uiState.generationError,
                    onParamsChange = { next -> viewModel.updateRunParams { next } },
                    onRerollSeed = viewModel::rerollSeed,
                    onLockAndGoUpload = { viewModel.selectTab(0) },
                )

                2 -> SettingsScreen(
                    targetBase = uiState.targetBase,
                    darkTheme = uiState.darkTheme,
                    history = uiState.history,
                    onSelectTarget = viewModel::setTargetBase,
                    onToggleTheme = viewModel::toggleTheme,
                    onClearHistory = viewModel::clearHistory,
                    onClearCredentials = viewModel::clearCredentials,
                )
            }
        }
    }
}
