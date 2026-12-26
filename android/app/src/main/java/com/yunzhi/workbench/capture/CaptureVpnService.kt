package com.yunzhi.workbench.capture

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkRequest
import android.net.VpnService
import android.os.Build
import android.os.ParcelFileDescriptor
import android.system.OsConstants
import android.util.Log
import com.yunzhi.workbench.ui.MainActivity
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.io.FileInputStream
import java.io.FileOutputStream
import java.net.Inet4Address
import java.util.concurrent.atomic.AtomicInteger

/**
 * Rootless, certificate-free, zero-proxy local VpnService capture engine targeting plain-HTTP HFUT `/m-api/`.
 * Hardened against race conditions, Main-Thread ANR teardown order, Wi-Fi/5G handovers, and stale UI state.
 */
class CaptureVpnService : VpnService() {
    companion object {
        private const val TAG = "CaptureVpnService"
        const val ACTION_START = "com.yunzhi.workbench.capture.START"
        const val ACTION_STOP = "com.yunzhi.workbench.capture.STOP"
        const val TARGET_PACKAGE = "com.yunzhi.tiyu"
        const val HFUT_HOST_IP = "210.45.246.53"
        const val CHANNEL_ID = "yz_capture_channel"
        const val ALERT_CHANNEL_ID = "yz_capture_alert"
        const val NOTIF_ID = 2001
        const val TIMEOUT_S = 180
        private val FALLBACK_DNS = listOf("223.5.5.5", "119.29.29.29")
    }

    private val lock = Any()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val sessionGen = AtomicInteger(0)
    private var forwarder: TunTcpCaptureForwarder? = null
    private var vpnInterface: ParcelFileDescriptor? = null
    private var timerJob: Job? = null
    private var autoStopJob: Job? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> startCapture()
            ACTION_STOP -> stopCapture("已停止自动抓包", startId)
            else -> stopSelf(startId)
        }
        return START_NOT_STICKY
    }

    private fun startCapture() {
        createChannels()
        val notif = buildNotification("正在监听云运动凭据… 请打开云运动 App 刷新首页")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE)
        } else {
            startForeground(NOTIF_ID, notif)
        }

        val myGen: Int
        synchronized(lock) {
            if (forwarder?.isRunning == true) return
            autoStopJob?.cancel()
            autoStopJob = null
            timerJob?.cancel()
            timerJob = null
            myGen = sessionGen.incrementAndGet()
        }

        val pfd = try {
            val builder = Builder()
                .setSession("Yunzhi AutoCapture")
                .setMtu(1500)
                .addAddress("10.250.0.2", 32)
                .addRoute(HFUT_HOST_IP, 32)
                .allowFamily(OsConstants.AF_INET6)
                .allowBypass()

            val dnsServers = configureDnsServers(builder)
            if (isPackageInstalled(TARGET_PACKAGE)) {
                builder.addAllowedApplication(TARGET_PACKAGE)
            } else {
                builder.addDisallowedApplication(packageName)
            }
            Log.i(TAG, "Establishing split-tunnel VPN for $HFUT_HOST_IP/32 (dns=$dnsServers)")
            builder.establish()
        } catch (exc: Exception) {
            Log.w(TAG, "Failed to establish VPN: ${exc.message}")
            CaptureStateHolder.update { it.copy(active = false, error = "建立 VPN 抓包通道失败: ${exc.message}") }
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return
        }

        if (pfd == null) {
            Log.w(TAG, "VpnService.Builder.establish() returned null")
            CaptureStateHolder.update { it.copy(active = false, error = "建立 VPN 抓包通道失败：系统未返回隧道句柄") }
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return
        }

        registerNetworkWatcher()
        val fd = pfd.fileDescriptor
        val fwd = TunTcpCaptureForwarder(
            tunInput = FileInputStream(fd),
            tunOutput = FileOutputStream(fd),
            protectSocket = { socket -> protect(socket) },
            onRequestSeen = { seen ->
                if (sessionGen.get() == myGen) {
                    CaptureStateHolder.update { it.copy(requestsSeen = seen) }
                }
            },
            onCaptured = { cap ->
                if (sessionGen.get() != myGen) return@TunTcpCaptureForwarder
                Log.i(TAG, "Captured Yunzhi credential (${cap.tokenMasked}); scheduling auto-stop")
                synchronized(lock) {
                    timerJob?.cancel()
                    timerJob = null
                }
                CaptureStateHolder.update {
                    it.copy(
                        active = false,
                        captured = cap,
                        captureSeq = it.captureSeq + 1L,
                        message = "已捕获凭据（${cap.tokenMasked}），正在收尾并自动关闭抓包",
                        error = null,
                    )
                }
                notifyCaptured(cap.tokenMasked)
                val job = scope.launch {
                    delay(800L)
                    if (sessionGen.get() == myGen) {
                        stopCapture(null, null)
                    }
                }
                synchronized(lock) { autoStopJob = job }
            },
            onStopped = {
                if (sessionGen.get() == myGen) {
                    CaptureStateHolder.update { it.copy(active = false, remainingS = 0) }
                }
            },
            targetHostFilter = HFUT_HOST_IP,
        )

        synchronized(lock) {
            vpnInterface = pfd
            forwarder = fwd
        }
        fwd.start()

        CaptureStateHolder.update {
            it.copy(
                active = true,
                remainingS = TIMEOUT_S,
                requestsSeen = 0,
                message = "透明分流已开启：请打开云运动 App 刷新首页",
                error = null,
            )
        }

        val tJob = scope.launch {
            for (rem in TIMEOUT_S downTo 1) {
                if (sessionGen.get() != myGen) return@launch
                CaptureStateHolder.update { cur ->
                    if (cur.active) cur.copy(remainingS = rem) else cur
                }
                delay(1000L)
            }
            if (sessionGen.get() == myGen) {
                stopCapture("抓包超时（3 分钟），已自动关闭", null)
            }
        }
        synchronized(lock) { timerJob = tJob }
    }

    private fun configureDnsServers(builder: Builder): List<String> {
        val added = ArrayList<String>()
        var hasIpv4 = false
        val cm = getSystemService(ConnectivityManager::class.java)
        val lp = cm?.getLinkProperties(cm.activeNetwork)
        for (addr in lp?.dnsServers.orEmpty()) {
            try {
                builder.addDnsServer(addr)
                added.add(addr.hostAddress ?: addr.toString())
                if (addr is Inet4Address) hasIpv4 = true
            } catch (exc: Exception) {
                Log.w(TAG, "Skipping DNS ${addr.hostAddress}: ${exc.message}")
            }
        }
        if (!hasIpv4) {
            for (fb in FALLBACK_DNS) {
                runCatching {
                    builder.addDnsServer(fb)
                    added.add(fb)
                }
            }
        }
        return added
    }

    private fun registerNetworkWatcher() {
        unregisterNetworkWatcher()
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                runCatching { setUnderlyingNetworks(arrayOf(network)) }
            }

            override fun onLost(network: Network) {
                runCatching { setUnderlyingNetworks(null) }
            }
        }
        runCatching {
            cm.registerNetworkCallback(NetworkRequest.Builder().build(), cb)
            networkCallback = cb
        }
    }

    private fun unregisterNetworkWatcher() {
        val cb = networkCallback ?: return
        networkCallback = null
        runCatching {
            getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(cb)
        }
    }

    private fun stopCapture(statusMsg: String?, startId: Int?) {
        val fwdToStop: TunTcpCaptureForwarder?
        val pfdToClose: ParcelFileDescriptor?
        synchronized(lock) {
            sessionGen.incrementAndGet()
            timerJob?.cancel()
            timerJob = null
            autoStopJob?.cancel()
            autoStopJob = null
            fwdToStop = forwarder
            forwarder = null
            pfdToClose = vpnInterface
            vpnInterface = null
        }
        unregisterNetworkWatcher()
        // Close TUN descriptor FIRST so blocking read() exits promptly without Main-Thread ANR.
        runCatching { pfdToClose?.close() }
        fwdToStop?.stop()
        CaptureStateHolder.update {
            it.copy(
                active = false,
                remainingS = 0,
                message = statusMsg ?: it.message,
            )
        }
        stopForeground(STOP_FOREGROUND_REMOVE)
        if (startId != null) stopSelf(startId) else stopSelf()
    }

    override fun onDestroy() {
        val fwdToStop: TunTcpCaptureForwarder?
        val pfdToClose: ParcelFileDescriptor?
        synchronized(lock) {
            sessionGen.incrementAndGet()
            timerJob?.cancel()
            autoStopJob?.cancel()
            fwdToStop = forwarder
            forwarder = null
            pfdToClose = vpnInterface
            vpnInterface = null
        }
        unregisterNetworkWatcher()
        runCatching { pfdToClose?.close() }
        fwdToStop?.stop()
        CaptureStateHolder.update { it.copy(active = false, remainingS = 0) }
        scope.cancel()
        super.onDestroy()
    }

    override fun onRevoke() {
        stopCapture("系统已回收 VPN 权限", null)
        super.onRevoke()
    }

    private fun isPackageInstalled(pkg: String): Boolean {
        return try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                packageManager.getPackageInfo(pkg, PackageManager.PackageInfoFlags.of(0L))
            } else {
                @Suppress("DEPRECATION")
                packageManager.getPackageInfo(pkg, 0)
            }
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun createChannels() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "免 Root 自动抓包", NotificationManager.IMPORTANCE_LOW),
            )
            nm.createNotificationChannel(
                NotificationChannel(ALERT_CHANNEL_ID, "抓包完成提醒", NotificationManager.IMPORTANCE_HIGH),
            )
        }
    }

    private fun buildNotification(text: String): Notification {
        val pi = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setContentTitle("云运动工作台 · 自动抓包")
            .setContentText(text)
            .setSmallIcon(android.R.drawable.stat_sys_download)
            .setContentIntent(pi)
            .setOngoing(true)
            .build()
    }

    private fun notifyCaptured(maskedToken: String) {
        val nm = getSystemService(NotificationManager::class.java)
        val pi = PendingIntent.getActivity(
            this,
            1,
            Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP),
            PendingIntent.FLAG_IMMUTABLE,
        )
        val n = Notification.Builder(this, ALERT_CHANNEL_ID)
            .setContentTitle("已自动捕获云运动凭据")
            .setContentText("Token $maskedToken 已回填，点击返回核对并上传")
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentIntent(pi)
            .setAutoCancel(true)
            .build()
        nm.notify(NOTIF_ID + 1, n)
    }
}
