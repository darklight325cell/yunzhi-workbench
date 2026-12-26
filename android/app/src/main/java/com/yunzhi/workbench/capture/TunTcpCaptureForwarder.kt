package com.yunzhi.workbench.capture

import com.google.gson.JsonObject
import com.yunzhi.workbench.protocol.CaptureParser
import com.yunzhi.workbench.protocol.ParsedCapture
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.net.InetAddress
import java.net.InetSocketAddress
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.SynchronousQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlin.random.Random

/**
 * Pure-Kotlin Layer 3/4 IPv4/TCP transparent split-tunnel forwarder with passive plain-HTTP
 * header sniffing. Hardened against FD leaks, lock inversions, thread explosion, IPv4 fragments,
 * TLS false positives, and chunked/overflow HTTP parsing issues.
 */
class TunTcpCaptureForwarder(
    private val tunInput: InputStream,
    private val tunOutput: OutputStream,
    private val protectSocket: (Socket) -> Boolean = { true },
    private val onRequestSeen: (Int) -> Unit = {},
    private val onCaptured: (ParsedCapture) -> Unit = {},
    private val onStopped: () -> Unit = {},
    private val targetHostFilter: String = CaptureVpnService.HFUT_HOST_IP,
    private val onLog: (String) -> Unit = {},
) {
    private val running = AtomicBoolean(false)
    private val capturedOnce = AtomicBoolean(false)
    private val requestsSeen = AtomicInteger(0)
    private val ipIdCounter = AtomicInteger(Random.nextInt(1, 65535))
    private val writeLock = Any()
    private val sessions = ConcurrentHashMap<ConnKey, TcpSession>()
    private val executor = ThreadPoolExecutor(
        4,
        MAX_WORKER_THREADS,
        30L,
        TimeUnit.SECONDS,
        SynchronousQueue(),
    ) { r -> Thread(r, "yz-tun-tcp").apply { isDaemon = true } }
    private val reaper: ScheduledExecutorService = Executors.newSingleThreadScheduledExecutor { r ->
        Thread(r, "yz-tun-reaper").apply { isDaemon = true }
    }
    @Volatile private var readerThread: Thread? = null

    val isRunning: Boolean get() = running.get()

    fun start() {
        if (running.getAndSet(true)) return
        capturedOnce.set(false)
        requestsSeen.set(0)
        reaper.scheduleWithFixedDelay({ reapIdleSessions() }, 15L, 15L, TimeUnit.SECONDS)
        readerThread = Thread({ readLoop() }, "yz-tun-reader").apply {
            isDaemon = true
            start()
        }
    }

    fun stop() {
        if (!running.getAndSet(false)) return
        val active = ArrayList(sessions.values)
        sessions.clear()
        for (s in active) {
            s.close(sendReset = false)
        }
        reaper.shutdownNow()
        executor.shutdownNow()
        readerThread?.interrupt()
        readerThread = null
    }

    private fun reapIdleSessions() {
        val nowMs = System.currentTimeMillis()
        for (s in sessions.values) {
            if (nowMs - s.lastActivityMs.get() > IDLE_TIMEOUT_MS) {
                s.close(sendReset = false)
            }
        }
    }

    private fun readLoop() {
        val buf = ByteArray(65_535)
        try {
            while (running.get()) {
                val n = try {
                    tunInput.read(buf)
                } catch (_: Exception) {
                    break
                }
                if (n < 0) break
                if (n == 0) continue
                try {
                    val pkt = parseIpv4TcpPacket(buf, n) ?: continue
                    handleClientPacket(pkt)
                } catch (_: Exception) {
                    // Never allow a single malformed packet or parser issue to kill the TUN reader.
                }
            }
        } finally {
            running.set(false)
            val active = ArrayList(sessions.values)
            sessions.clear()
            for (s in active) {
                s.close(sendReset = false)
            }
            reaper.shutdownNow()
            executor.shutdownNow()
            runCatching { onStopped() }
        }
    }

    private fun handleClientPacket(pkt: TcpPacket) {
        val key = ConnKey(
            srcIpInt = ipv4ToInt(pkt.srcIp),
            srcPort = pkt.srcPort,
            dstIpInt = ipv4ToInt(pkt.dstIp),
            dstPort = pkt.dstPort,
        )
        val hasSyn = (pkt.flags and FLAG_SYN) != 0
        val hasAck = (pkt.flags and FLAG_ACK) != 0
        val hasRst = (pkt.flags and FLAG_RST) != 0
        val hasFin = (pkt.flags and FLAG_FIN) != 0

        if (hasRst) {
            sessions.remove(key)?.close(sendReset = false)
            return
        }

        if (hasSyn && !hasAck) {
            val existing = sessions[key]
            if (existing != null) {
                if (existing.onDuplicateSyn(pkt.seq)) {
                    return
                }
                sessions.remove(key, existing)
                existing.close(sendReset = false)
            }
            if (sessions.size >= MAX_SESSIONS) {
                reapIdleSessions()
                if (sessions.size >= MAX_SESSIONS) {
                    val rst = buildPacket(pkt.dstIp, pkt.srcIp, pkt.dstPort, pkt.srcPort, 0L, (pkt.seq + 1L) and 0xFFFFFFFFL, FLAG_RST or FLAG_ACK, 0)
                    writeRawPacket(rst)
                    return
                }
            }
            val session = TcpSession(key, pkt.srcIp, pkt.dstIp, pkt.seq, pkt.window)
            sessions[key] = session
            try {
                executor.execute { session.connectUpstream() }
            } catch (exc: Exception) {
                onLog("Rejected connectUpstream for ${pkt.dstPort}: ${exc.message}")
                sessions.remove(key, session)
                val rst = buildPacket(pkt.dstIp, pkt.srcIp, pkt.dstPort, pkt.srcPort, 0L, (pkt.seq + 1L) and 0xFFFFFFFFL, FLAG_RST or FLAG_ACK, 0)
                writeRawPacket(rst)
            }
            return
        }

        val session = sessions[key]
        if (session == null) {
            // Silently ignore stray trailing pure ACKs (avoids spurious RST|ACK after FIN close).
            if (hasAck && !hasFin && pkt.payload.isEmpty()) return
            val rstPkt = if (hasAck) {
                buildPacket(pkt.dstIp, pkt.srcIp, pkt.dstPort, pkt.srcPort, pkt.ack, 0L, FLAG_RST, 0)
            } else {
                val nextAck = (pkt.seq + pkt.payload.size.toLong() + if (hasFin) 1L else 0L) and 0xFFFFFFFFL
                buildPacket(pkt.dstIp, pkt.srcIp, pkt.dstPort, pkt.srcPort, 0L, nextAck, FLAG_RST or FLAG_ACK, 0)
            }
            writeRawPacket(rstPkt)
            return
        }
        session.handlePacket(pkt)
    }

    private fun buildPacket(
        srcIp: ByteArray,
        dstIp: ByteArray,
        srcPort: Int,
        dstPort: Int,
        seq: Long,
        ack: Long,
        flags: Int,
        window: Int,
        payload: ByteArray = EMPTY_BYTES,
        mssOption: Int? = null,
    ): ByteArray = buildIpv4TcpPacket(
        srcIp = srcIp,
        dstIp = dstIp,
        srcPort = srcPort,
        dstPort = dstPort,
        seq = seq,
        ack = ack,
        flags = flags,
        window = window,
        payload = payload,
        mssOption = mssOption,
        ipId = ipIdCounter.getAndIncrement() and 0xFFFF,
    )

    private fun writeRawPacket(raw: ByteArray): Boolean {
        synchronized(writeLock) {
            return try {
                tunOutput.write(raw)
                tunOutput.flush()
                true
            } catch (_: Exception) {
                false
            }
        }
    }

    private enum class SessionState { CONNECTING, SYN_ACK_SENT, ESTABLISHED, CLOSED }

    private data class ConnKey(
        val srcIpInt: Int,
        val srcPort: Int,
        val dstIpInt: Int,
        val dstPort: Int,
    )

    private inner class TcpSession(
        private val key: ConnKey,
        private val clientIp: ByteArray,
        private val serverIp: ByteArray,
        private val clientInitialSeq: Long,
        initialWindow: Int,
    ) {
        private val stateLock = Object()
        private var state = SessionState.CONNECTING
        private var clientNextSeq = (clientInitialSeq + 1L) and 0xFFFFFFFFL
        private val serverInitialSeq = Random.nextInt().toLong() and 0xFFFFFFFFL
        private var serverSeq = serverInitialSeq
        private var lastClientAck = serverInitialSeq
        private var clientWindow = initialWindow.coerceIn(0, 65_535)
        private var finReceivedFromClient = false
        private var finSentFromServer = false
        private var upstreamReaderStarted = false
        @Volatile private var socket: Socket? = null
        val lastActivityMs = AtomicLong(System.currentTimeMillis())
        private val toUpstream = LinkedBlockingQueue<ByteArray>(UPSTREAM_QUEUE_CAPACITY)
        private val dstIpStr = InetAddress.getByAddress(serverIp).hostAddress.orEmpty()
        private val sniffer = HttpStreamSniffer(
            dstIpStr = dstIpStr,
            dstPort = key.dstPort,
            targetHostFilter = targetHostFilter,
            onRequestSeen = {
                val c = requestsSeen.incrementAndGet()
                runCatching { this@TunTcpCaptureForwarder.onRequestSeen(c) }
            },
            onCaptured = { cap ->
                if (capturedOnce.compareAndSet(false, true)) {
                    runCatching { this@TunTcpCaptureForwarder.onCaptured(cap) }
                }
            },
        )

        fun onDuplicateSyn(seq: Long): Boolean {
            if (seq != clientInitialSeq) return false
            val synAckRaw: ByteArray? = synchronized(stateLock) {
                lastActivityMs.set(System.currentTimeMillis())
                when (state) {
                    SessionState.CLOSED -> return false
                    SessionState.SYN_ACK_SENT, SessionState.ESTABLISHED -> buildPacket(
                        serverIp, clientIp, key.dstPort, key.srcPort,
                        serverInitialSeq, (clientInitialSeq + 1L) and 0xFFFFFFFFL,
                        FLAG_SYN or FLAG_ACK, RECV_WINDOW, mssOption = TCP_MSS,
                    )
                    SessionState.CONNECTING -> null
                }
            }
            if (synAckRaw != null) writeRawPacket(synAckRaw)
            return true
        }

        fun connectUpstream() {
            val sock = Socket()
            synchronized(stateLock) {
                if (state == SessionState.CLOSED || !running.get()) {
                    runCatching { sock.close() }
                    return
                }
                // Assign before connect so stop()/close() can interrupt a hanging connect immediately.
                socket = sock
            }
            try {
                // Allocate the real OS socket FD before calling VpnService.protect(sock).
                // On Android, an unbound Socket() has fd == -1 so protect() always returns false.
                sock.bind(InetSocketAddress(InetAddress.getByAddress(byteArrayOf(0, 0, 0, 0)), 0))
                val protectedOk = runCatching { protectSocket(sock) }.getOrDefault(false)
                if (!protectedOk) {
                    onLog("VpnService.protect() returned false after bind ($dstIpStr:${key.dstPort}); continuing via app-excluded split tunnel")
                }
                sock.tcpNoDelay = true
                sock.soTimeout = SOCKET_READ_TIMEOUT_MS
                sock.connect(InetSocketAddress(InetAddress.getByAddress(serverIp), key.dstPort), CONNECT_TIMEOUT_MS)

                val synAckRaw: ByteArray = synchronized(stateLock) {
                    if (state == SessionState.CLOSED || !running.get()) {
                        runCatching { sock.close() }
                        return
                    }
                    state = SessionState.SYN_ACK_SENT
                    serverSeq = (serverInitialSeq + 1L) and 0xFFFFFFFFL
                    lastActivityMs.set(System.currentTimeMillis())
                    buildPacket(
                        serverIp, clientIp, key.dstPort, key.srcPort,
                        serverInitialSeq, clientNextSeq, FLAG_SYN or FLAG_ACK, RECV_WINDOW, mssOption = TCP_MSS,
                    )
                }
                writeRawPacket(synAckRaw)
            } catch (exc: Exception) {
                onLog("connectUpstream failed ($dstIpStr:${key.dstPort}): ${exc.message}")
                val rstRaw: ByteArray? = synchronized(stateLock) {
                    if (state == SessionState.CLOSED) null
                    else buildPacket(serverIp, clientIp, key.dstPort, key.srcPort, serverSeq, clientNextSeq, FLAG_RST or FLAG_ACK, 0)
                }
                if (rstRaw != null) writeRawPacket(rstRaw)
                close(sendReset = false)
            }
        }

        private fun ensureIoLoopsStarted(sock: Socket) {
            val shouldStart = synchronized(stateLock) {
                if (upstreamReaderStarted || state != SessionState.ESTABLISHED) false
                else {
                    upstreamReaderStarted = true
                    true
                }
            }
            if (!shouldStart) return
            try {
                executor.execute { writeUpstreamLoop(sock) }
                executor.execute { readUpstreamLoop(sock) }
            } catch (exc: Exception) {
                onLog("Rejected I/O loops ($dstIpStr:${key.dstPort}): ${exc.message}")
                close(sendReset = true)
            }
        }

        fun handlePacket(pkt: TcpPacket) {
            val hasAck = (pkt.flags and FLAG_ACK) != 0
            val hasFin = (pkt.flags and FLAG_FIN) != 0
            var toForward: ByteArray? = null
            var ackRaw: ByteArray? = null
            var sendFinSentinel = false
            var sockToStart: Socket? = null
            var closeNow = false

            synchronized(stateLock) {
                if (state == SessionState.CLOSED || state == SessionState.CONNECTING) return
                lastActivityMs.set(System.currentTimeMillis())

                if (state == SessionState.SYN_ACK_SENT && hasAck && pkt.ack == serverSeq) {
                    state = SessionState.ESTABLISHED
                    lastClientAck = pkt.ack
                    clientWindow = pkt.window.coerceIn(0, 65_535)
                    sockToStart = socket
                    stateLock.notifyAll()
                }
                if (state != SessionState.ESTABLISHED) return

                if (hasAck) {
                    val ackAdv = (pkt.ack - lastClientAck).toInt()
                    val maxAdv = (serverSeq - lastClientAck).toInt()
                    if (ackAdv in 0..maxAdv) {
                        clientWindow = pkt.window.coerceIn(0, 65_535)
                        if (ackAdv > 0) {
                            lastClientAck = pkt.ack
                            stateLock.notifyAll()
                        }
                    }
                }

                if (pkt.payload.isNotEmpty()) {
                    val diff = (pkt.seq - clientNextSeq).toInt()
                    if (diff == 0) {
                        toForward = pkt.payload
                        clientNextSeq = (clientNextSeq + pkt.payload.size.toLong()) and 0xFFFFFFFFL
                    } else if (diff < 0 && diff + pkt.payload.size > 0) {
                        val suffix = pkt.payload.copyOfRange(-diff, pkt.payload.size)
                        toForward = suffix
                        clientNextSeq = (clientNextSeq + suffix.size.toLong()) and 0xFFFFFFFFL
                    }
                    ackRaw = buildPacket(serverIp, clientIp, key.dstPort, key.srcPort, serverSeq, clientNextSeq, FLAG_ACK, RECV_WINDOW)
                }

                if (hasFin && !finReceivedFromClient) {
                    val finSeq = (pkt.seq + pkt.payload.size.toLong()) and 0xFFFFFFFFL
                    if (finSeq == clientNextSeq) {
                        clientNextSeq = (clientNextSeq + 1L) and 0xFFFFFFFFL
                        finReceivedFromClient = true
                        sendFinSentinel = true
                        closeNow = finSentFromServer
                    }
                    ackRaw = buildPacket(serverIp, clientIp, key.dstPort, key.srcPort, serverSeq, clientNextSeq, FLAG_ACK, RECV_WINDOW)
                }
            }

            if (sockToStart != null) ensureIoLoopsStarted(sockToStart!!)
            if (toForward != null) {
                val bytes = toForward!!
                if (!toUpstream.offer(bytes)) {
                    close(sendReset = true)
                    return
                }
                sniffer.feed(bytes)
            }
            if (ackRaw != null) writeRawPacket(ackRaw!!)
            if (sendFinSentinel) {
                if (!toUpstream.offer(EOF_SENTINEL)) {
                    // Queue full during FIN: close output side directly so session cannot leak.
                    runCatching { socket?.shutdownOutput() }
                }
            }
            if (closeNow) {
                close(sendReset = false)
            }
        }

        private fun writeUpstreamLoop(sock: Socket) {
            try {
                val out = sock.getOutputStream()
                while (running.get()) {
                    val chunk = toUpstream.poll(500, TimeUnit.MILLISECONDS)
                    if (chunk == null) {
                        synchronized(stateLock) {
                            if (state == SessionState.CLOSED) return
                        }
                        continue
                    }
                    if (chunk.isEmpty()) {
                        runCatching { sock.shutdownOutput() }
                        val bothDone = synchronized(stateLock) { finSentFromServer && finReceivedFromClient }
                        if (bothDone) close(sendReset = false)
                        return
                    }
                    out.write(chunk)
                    out.flush()
                    lastActivityMs.set(System.currentTimeMillis())
                }
            } catch (exc: Exception) {
                onLog("writeUpstreamLoop failed ($dstIpStr:${key.dstPort}): ${exc.message}")
                close(sendReset = true)
            }
        }

        private fun readUpstreamLoop(sock: Socket) {
            val buf = ByteArray(MAX_CHUNK)
            try {
                val inp = sock.getInputStream()
                while (running.get()) {
                    val n = inp.read(buf)
                    if (n < 0) {
                        val finRaw: ByteArray?
                        val shouldClose: Boolean
                        synchronized(stateLock) {
                            if (state == SessionState.CLOSED || finSentFromServer) return
                            finSentFromServer = true
                            val seq = serverSeq
                            val ack = clientNextSeq
                            serverSeq = (serverSeq + 1L) and 0xFFFFFFFFL
                            finRaw = buildPacket(serverIp, clientIp, key.dstPort, key.srcPort, seq, ack, FLAG_FIN or FLAG_ACK, RECV_WINDOW)
                            shouldClose = finReceivedFromClient
                        }
                        writeRawPacket(finRaw!!)
                        if (shouldClose) close(sendReset = false)
                        return
                    }
                    if (n == 0) continue
                    lastActivityMs.set(System.currentTimeMillis())
                    val chunk = buf.copyOf(n)

                    val dataRaw: ByteArray = synchronized(stateLock) {
                        var waitedMs = 0L
                        while (state == SessionState.ESTABLISHED && running.get()) {
                            val unacked = (serverSeq - lastClientAck).toInt().coerceAtLeast(0)
                            if (unacked + chunk.size <= clientWindow || (clientWindow > 0 && unacked == 0) || waitedMs >= 3_000L) {
                                break
                            }
                            try {
                                stateLock.wait(100L)
                                waitedMs += 100L
                            } catch (_: InterruptedException) {
                                return
                            }
                        }
                        if (state != SessionState.ESTABLISHED || !running.get()) return
                        val seq = serverSeq
                        val ack = clientNextSeq
                        serverSeq = (serverSeq + chunk.size.toLong()) and 0xFFFFFFFFL
                        buildPacket(serverIp, clientIp, key.dstPort, key.srcPort, seq, ack, FLAG_PSH or FLAG_ACK, RECV_WINDOW, chunk)
                    }
                    if (!writeRawPacket(dataRaw)) {
                        close(sendReset = false)
                        return
                    }
                }
            } catch (_: Exception) {
                val stillOpen = synchronized(stateLock) { state == SessionState.ESTABLISHED }
                if (stillOpen) close(sendReset = true)
            }
        }

        fun close(sendReset: Boolean) {
            val sockToClose: Socket?
            val rstRaw: ByteArray?
            synchronized(stateLock) {
                if (state == SessionState.CLOSED) return
                val doReset = sendReset && (state == SessionState.ESTABLISHED || state == SessionState.SYN_ACK_SENT)
                rstRaw = if (doReset) {
                    buildPacket(serverIp, clientIp, key.dstPort, key.srcPort, serverSeq, clientNextSeq, FLAG_RST or FLAG_ACK, 0)
                } else {
                    null
                }
                state = SessionState.CLOSED
                sockToClose = socket
                socket = null
                stateLock.notifyAll()
            }
            sessions.remove(key, this)
            if (rstRaw != null) writeRawPacket(rstRaw)
            runCatching { sockToClose?.close() }
        }
    }

    internal class HttpStreamSniffer(
        private val dstIpStr: String,
        private val dstPort: Int,
        private val onRequestSeen: () -> Unit,
        private val onCaptured: (ParsedCapture) -> Unit,
        private val targetHostFilter: String = CaptureVpnService.HFUT_HOST_IP,
    ) {
        private val buffer = ByteArrayOutputStream()
        private var skipBodyRemaining = 0L
        private var waitingChunkedEnd = false
        private var disabledTls = dstPort == 443

        fun feed(chunk: ByteArray) {
            if (disabledTls || chunk.isEmpty()) return
            // Detect TLS record header (0x16 0x03 ...) and disable sniffing on this session.
            if (buffer.size() == 0 && !waitingChunkedEnd && skipBodyRemaining == 0L && chunk[0] == 0x16.toByte()) {
                disabledTls = true
                return
            }

            var offset = 0
            while (offset < chunk.size) {
                if (skipBodyRemaining > 0L) {
                    val toSkip = minOf(skipBodyRemaining, (chunk.size - offset).toLong()).toInt()
                    skipBodyRemaining -= toSkip.toLong()
                    offset += toSkip
                    continue
                }
                val remaining = chunk.size - offset
                if (buffer.size() + remaining > MAX_SNIFF_BUFFER) {
                    // Preserve the live incoming chunk instead of dropping a valid request inside it.
                    buffer.reset()
                    if (remaining > MAX_SNIFF_BUFFER) {
                        buffer.write(chunk, chunk.size - MAX_SNIFF_BUFFER, MAX_SNIFF_BUFFER)
                        offset = chunk.size
                    } else {
                        buffer.write(chunk, offset, remaining)
                        offset = chunk.size
                    }
                    waitingChunkedEnd = false
                } else {
                    buffer.write(chunk, offset, remaining)
                    offset += remaining
                }

                if (waitingChunkedEnd) {
                    val all = buffer.toByteArray()
                    val endIdx = findBytes(all, CHUNKED_END)
                    if (endIdx < 0) {
                        if (all.size > 16) {
                            buffer.reset()
                            buffer.write(all, all.size - 16, 16)
                        }
                        return
                    }
                    waitingChunkedEnd = false
                    buffer.reset()
                    val after = endIdx + CHUNKED_END.size
                    if (after < all.size) buffer.write(all, after, all.size - after)
                }

                if (!drainRequests()) return
            }
        }

        private fun drainRequests(): Boolean {
            while (true) {
                val all = buffer.toByteArray()
                if (all.isEmpty()) return true
                val startIdx = findHttpMethodPrefix(all)
                if (startIdx < 0) {
                    if (all.size > 16) {
                        buffer.reset()
                        buffer.write(all, all.size - 16, 16)
                    }
                    return true
                }
                val data = if (startIdx > 0) all.copyOfRange(startIdx, all.size) else all
                val headEnd = findBytes(data, HEADER_END)
                if (headEnd < 0) {
                    if (startIdx > 0) {
                        buffer.reset()
                        buffer.write(data)
                    }
                    return true
                }

                val headText = String(data, 0, headEnd, StandardCharsets.ISO_8859_1)
                val bodyStart = headEnd + 4
                val (contentLength, isChunked) = inspectRequestHead(headText)
                val availableBody = data.size - bodyStart
                buffer.reset()
                if (isChunked) {
                    if (availableBody > 0) {
                        val rest = data.copyOfRange(bodyStart, data.size)
                        val endIdx = findBytes(rest, CHUNKED_END)
                        if (endIdx >= 0) {
                            val after = endIdx + CHUNKED_END.size
                            if (after < rest.size) buffer.write(rest, after, rest.size - after)
                            continue
                        }
                        buffer.write(rest, (rest.size - 16).coerceAtLeast(0), rest.size.coerceAtMost(16))
                    }
                    waitingChunkedEnd = true
                    return true
                }
                if (contentLength <= availableBody.toLong()) {
                    val nextStart = bodyStart + contentLength.toInt()
                    if (nextStart < data.size) {
                        buffer.write(data, nextStart, data.size - nextStart)
                    }
                } else {
                    skipBodyRemaining = contentLength - availableBody.toLong()
                    return true
                }
            }
        }

        private fun inspectRequestHead(headText: String): Pair<Long, Boolean> {
            val lines = headText.split("\r\n")
            if (lines.isEmpty()) return 0L to false
            val reqParts = lines[0].trim().split(Regex("\\s+"))
            if (reqParts.size < 3 || !reqParts[2].startsWith("HTTP/", ignoreCase = true)) {
                return 0L to false
            }
            val path = reqParts[1]

            val headers = ArrayList<Pair<String, String>>()
            val hLow = HashMap<String, String>()
            for (i in 1 until lines.size) {
                val colon = lines[i].indexOf(':')
                if (colon <= 0) continue
                val k = lines[i].substring(0, colon).trim()
                val v = lines[i].substring(colon + 1).trim()
                val lk = k.lowercase(Locale.US)
                headers.add(k to v)
                if (lk !in hLow) hLow[lk] = v
            }

            onRequestSeen()

            val token = hLow["token"].orEmpty().trim()
            val isYunzhi = (targetHostFilter.isNotBlank() && dstIpStr == targetHostFilter) ||
                path.contains("/m-api/", ignoreCase = true) ||
                hLow["isapp"]?.equals("app", ignoreCase = true) == true ||
                hLow["platform"]?.equals("android", ignoreCase = true) == true

            if (token.isNotEmpty() && isYunzhi) {
                val hostHeader = hLow["host"].orEmpty().ifBlank {
                    if (dstPort == 80) dstIpStr else "$dstIpStr:$dstPort"
                }
                val fullUrl = if (path.startsWith("http://", ignoreCase = true) || path.startsWith("https://", ignoreCase = true)) {
                    path
                } else {
                    "http://$hostHeader${if (path.startsWith("/")) path else "/$path"}"
                }
                val hdrJson = JsonObject()
                val hdrMap = JsonObject()
                val seenKeys = HashSet<String>()
                for ((k, v) in headers) {
                    val lk = k.lowercase(Locale.US)
                    if (lk == "proxy-connection" || lk == "proxy-authorization") continue
                    if (seenKeys.add(lk)) hdrMap.addProperty(k, v)
                }
                hdrJson.add("headers", hdrMap)
                hdrJson.addProperty("url", fullUrl)
                CaptureParser.parse(hdrJson.toString()).getOrNull()?.let(onCaptured)
            }

            val isChunked = hLow["transfer-encoding"]?.contains("chunked", ignoreCase = true) == true
            val contentLen = if (isChunked) 0L else (hLow["content-length"]?.toLongOrNull()?.coerceAtLeast(0L) ?: 0L)
            return contentLen to isChunked
        }

        private fun findHttpMethodPrefix(data: ByteArray): Int {
            for (i in data.indices) {
                if (matchesMethodAt(data, i)) return i
            }
            return -1
        }

        private fun matchesMethodAt(data: ByteArray, idx: Int): Boolean {
            for (prefix in HTTP_METHOD_PREFIXES) {
                if (idx + prefix.size > data.size) continue
                var ok = true
                for (j in prefix.indices) {
                    if (data[idx + j] != prefix[j]) {
                        ok = false
                        break
                    }
                }
                if (ok) return true
            }
            return false
        }

        private fun findBytes(haystack: ByteArray, needle: ByteArray): Int {
            val maxIdx = haystack.size - needle.size
            for (i in 0..maxIdx) {
                var ok = true
                for (j in needle.indices) {
                    if (haystack[i + j] != needle[j]) {
                        ok = false
                        break
                    }
                }
                if (ok) return i
            }
            return -1
        }
    }

    internal data class TcpPacket(
        val srcIp: ByteArray,
        val dstIp: ByteArray,
        val srcPort: Int,
        val dstPort: Int,
        val seq: Long,
        val ack: Long,
        val flags: Int,
        val window: Int,
        val payload: ByteArray,
    )

    companion object {
        const val FLAG_FIN = 0x01
        const val FLAG_SYN = 0x02
        const val FLAG_RST = 0x04
        const val FLAG_PSH = 0x08
        const val FLAG_ACK = 0x10

        const val TCP_MSS = 1400
        private const val MAX_CHUNK = 1360
        private const val RECV_WINDOW = 65_535
        private const val MAX_SESSIONS = 64
        private const val MAX_WORKER_THREADS = 128
        private const val UPSTREAM_QUEUE_CAPACITY = 128
        private const val CONNECT_TIMEOUT_MS = 10_000
        private const val SOCKET_READ_TIMEOUT_MS = 30_000
        private const val IDLE_TIMEOUT_MS = 45_000L
        private const val MAX_SNIFF_BUFFER = 64 * 1024
        private val EMPTY_BYTES = ByteArray(0)
        private val EOF_SENTINEL = ByteArray(0)
        private val HEADER_END = "\r\n\r\n".toByteArray(StandardCharsets.US_ASCII)
        private val CHUNKED_END = "\r\n0\r\n\r\n".toByteArray(StandardCharsets.US_ASCII)
        private val HTTP_METHOD_PREFIXES = listOf(
            "GET ", "POST ", "PUT ", "DELETE ", "HEAD ", "OPTIONS ", "PATCH ",
        ).map { it.toByteArray(StandardCharsets.US_ASCII) }

        internal fun parseIpv4TcpPacket(buf: ByteArray, length: Int): TcpPacket? {
            if (length < 40) return null
            val version = (buf[0].toInt() ushr 4) and 0x0F
            if (version != 4) return null
            val ihl = (buf[0].toInt() and 0x0F) * 4
            if (ihl < 20 || ihl + 20 > length) return null
            // Reject fragmented IPv4 packets (MF flag 0x2000 or non-zero fragment offset 0x1FFF).
            val flagsFrag = readU16(buf, 6)
            if ((flagsFrag and 0x3FFF) != 0) return null
            val totalLen = readU16(buf, 2)
            if (totalLen < ihl + 20 || totalLen > length) return null
            val proto = buf[9].toInt() and 0xFF
            if (proto != 6) return null

            val dataOffset = ((buf[ihl + 12].toInt() ushr 4) and 0x0F) * 4
            if (dataOffset < 20 || ihl + dataOffset > totalLen) return null

            val srcIp = buf.copyOfRange(12, 16)
            val dstIp = buf.copyOfRange(16, 20)
            val srcPort = readU16(buf, ihl)
            val dstPort = readU16(buf, ihl + 2)
            val seq = readU32(buf, ihl + 4)
            val ack = readU32(buf, ihl + 8)
            val flags = buf[ihl + 13].toInt() and 0xFF
            val window = readU16(buf, ihl + 14)
            val payloadStart = ihl + dataOffset
            val payload = if (payloadStart < totalLen) buf.copyOfRange(payloadStart, totalLen) else EMPTY_BYTES
            return TcpPacket(srcIp, dstIp, srcPort, dstPort, seq, ack, flags, window, payload)
        }

        internal fun buildIpv4TcpPacket(
            srcIp: ByteArray,
            dstIp: ByteArray,
            srcPort: Int,
            dstPort: Int,
            seq: Long,
            ack: Long,
            flags: Int,
            window: Int,
            payload: ByteArray = EMPTY_BYTES,
            mssOption: Int? = null,
            ipId: Int = 0,
        ): ByteArray {
            val ipHeaderLen = 20
            val tcpOptsLen = if (mssOption != null) 4 else 0
            val tcpHeaderLen = 20 + tcpOptsLen
            val tcpTotalLen = tcpHeaderLen + payload.size
            val totalLen = ipHeaderLen + tcpTotalLen
            val pkt = ByteArray(totalLen)

            pkt[0] = 0x45.toByte()
            pkt[1] = 0
            writeU16(pkt, 2, totalLen)
            writeU16(pkt, 4, ipId)
            writeU16(pkt, 6, 0x4000)
            pkt[8] = 64.toByte()
            pkt[9] = 6.toByte()
            writeU16(pkt, 10, 0)
            System.arraycopy(srcIp, 0, pkt, 12, 4)
            System.arraycopy(dstIp, 0, pkt, 16, 4)
            writeU16(pkt, 10, rfc1071Checksum(pkt, 0, ipHeaderLen))

            val t = ipHeaderLen
            writeU16(pkt, t, srcPort)
            writeU16(pkt, t + 2, dstPort)
            writeU32(pkt, t + 4, seq)
            writeU32(pkt, t + 8, ack)
            pkt[t + 12] = (((tcpHeaderLen / 4) shl 4) and 0xF0).toByte()
            pkt[t + 13] = (flags and 0xFF).toByte()
            writeU16(pkt, t + 14, window.coerceIn(0, 65_535))
            writeU16(pkt, t + 16, 0)
            writeU16(pkt, t + 18, 0)
            if (mssOption != null) {
                pkt[t + 20] = 2.toByte()
                pkt[t + 21] = 4.toByte()
                writeU16(pkt, t + 22, mssOption)
            }
            if (payload.isNotEmpty()) {
                System.arraycopy(payload, 0, pkt, t + tcpHeaderLen, payload.size)
            }

            var pseudoSum = 0L
            pseudoSum += readU16(srcIp, 0)
            pseudoSum += readU16(srcIp, 2)
            pseudoSum += readU16(dstIp, 0)
            pseudoSum += readU16(dstIp, 2)
            pseudoSum += 6L
            pseudoSum += tcpTotalLen.toLong()
            writeU16(pkt, t + 16, rfc1071Checksum(pkt, t, tcpTotalLen, pseudoSum))
            return pkt
        }

        internal fun rfc1071Checksum(data: ByteArray, offset: Int, length: Int, initialSum: Long = 0L): Int {
            var sum = initialSum
            var i = offset
            val end = offset + length
            while (i + 1 < end) {
                sum += ((data[i].toInt() and 0xFF) shl 8) or (data[i + 1].toInt() and 0xFF)
                i += 2
            }
            if (i < end) {
                sum += (data[i].toInt() and 0xFF) shl 8
            }
            while ((sum ushr 16) != 0L) {
                sum = (sum and 0xFFFFL) + (sum ushr 16)
            }
            return (sum.inv() and 0xFFFFL).toInt()
        }

        private fun readU16(buf: ByteArray, off: Int): Int =
            ((buf[off].toInt() and 0xFF) shl 8) or (buf[off + 1].toInt() and 0xFF)

        private fun readU32(buf: ByteArray, off: Int): Long =
            ((buf[off].toLong() and 0xFFL) shl 24) or
                ((buf[off + 1].toLong() and 0xFFL) shl 16) or
                ((buf[off + 2].toLong() and 0xFFL) shl 8) or
                (buf[off + 3].toLong() and 0xFFL)

        private fun writeU16(buf: ByteArray, off: Int, value: Int) {
            buf[off] = ((value ushr 8) and 0xFF).toByte()
            buf[off + 1] = (value and 0xFF).toByte()
        }

        private fun writeU32(buf: ByteArray, off: Int, value: Long) {
            buf[off] = ((value ushr 24) and 0xFFL).toByte()
            buf[off + 1] = ((value ushr 16) and 0xFFL).toByte()
            buf[off + 2] = ((value ushr 8) and 0xFFL).toByte()
            buf[off + 3] = (value and 0xFFL).toByte()
        }

        private fun ipv4ToInt(ip: ByteArray): Int =
            ((ip[0].toInt() and 0xFF) shl 24) or
                ((ip[1].toInt() and 0xFF) shl 16) or
                ((ip[2].toInt() and 0xFF) shl 8) or
                (ip[3].toInt() and 0xFF)
    }
}
