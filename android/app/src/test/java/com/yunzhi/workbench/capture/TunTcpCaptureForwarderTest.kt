package com.yunzhi.workbench.capture

import com.yunzhi.workbench.protocol.ParsedCapture
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.io.PipedInputStream
import java.io.PipedOutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.charset.StandardCharsets
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicReference

class TunTcpCaptureForwarderTest {
    private val clientIp = byteArrayOf(10, 250.toByte(), 0, 2)
    private val serverIp = byteArrayOf(127, 0, 0, 1)

    @Test
    fun rfc1071ChecksumsValidateToZeroForOddEvenAndMssPackets() {
        val payloads = listOf(
            ByteArray(0),
            byteArrayOf(0x41),
            byteArrayOf(0x41, 0x42, 0x43, 0x44),
            "GET /m-api/test HTTP/1.1\r\n\r\n".toByteArray(StandardCharsets.US_ASCII),
        )
        for (payload in payloads) {
            val pkt = TunTcpCaptureForwarder.buildIpv4TcpPacket(
                srcIp = serverIp,
                dstIp = clientIp,
                srcPort = 8088,
                dstPort = 45678,
                seq = 0x12345678L,
                ack = 0x87654321L,
                flags = TunTcpCaptureForwarder.FLAG_PSH or TunTcpCaptureForwarder.FLAG_ACK,
                window = 65_535,
                payload = payload,
                mssOption = if (payload.isEmpty()) TunTcpCaptureForwarder.TCP_MSS else null,
                ipId = 42,
            )
            assertEquals(0, TunTcpCaptureForwarder.rfc1071Checksum(pkt, 0, 20))
            val tcpLen = pkt.size - 20
            var pseudo = 0L
            pseudo += u16(pkt, 12) + u16(pkt, 14) + u16(pkt, 16) + u16(pkt, 18) + 6L + tcpLen.toLong()
            assertEquals(0, TunTcpCaptureForwarder.rfc1071Checksum(pkt, 20, tcpLen, pseudo))

            val parsed = TunTcpCaptureForwarder.parseIpv4TcpPacket(pkt, pkt.size)
            assertNotNull(parsed)
            assertArrayEquals(payload, parsed!!.payload)
        }
    }

    @Test
    fun forwardsPostCapturesCredentialHandlesLargeResponseRetransmitAndFin() {
        val largeBody = "R".repeat(5_000)
        val httpResp = "HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: ${largeBody.length}\r\nConnection: close\r\n\r\n$largeBody"
            .toByteArray(StandardCharsets.ISO_8859_1)

        val server = ServerSocket(0, 4, InetAddress.getByName("127.0.0.1"))
        val serverPort = server.localPort
        val receivedByServer = AtomicReference("")
        val srvThread = Thread {
            server.use { srv ->
                srv.accept().use { sock ->
                    val reqBytes = readUntilBodyEnd(sock.getInputStream())
                    receivedByServer.set(reqBytes.toString(StandardCharsets.ISO_8859_1))
                    sock.getOutputStream().write(httpResp)
                    sock.getOutputStream().flush()
                }
            }
        }.apply { isDaemon = true; start() }

        val clientToTunOut = PipedOutputStream()
        val clientToTunIn = PipedInputStream(clientToTunOut, 128 * 1024)
        val tunToClientOut = PipedOutputStream()
        val tunToClientIn = PipedInputStream(tunToClientOut, 128 * 1024)

        val seenCount = AtomicInteger(0)
        val capturedRef = AtomicReference<ParsedCapture?>(null)
        val capLatch = CountDownLatch(1)
        val socketBoundBeforeProtect = java.util.concurrent.atomic.AtomicBoolean(false)
        val forwarder = TunTcpCaptureForwarder(
            tunInput = clientToTunIn,
            tunOutput = tunToClientOut,
            protectSocket = { sock ->
                socketBoundBeforeProtect.set(sock.isBound)
                // Simulate Android returning false while split-tunnel app exclusion keeps routing safe.
                false
            },
            onRequestSeen = { seenCount.set(it) },
            onCaptured = {
                capturedRef.set(it)
                capLatch.countDown()
            },
            targetHostFilter = "127.0.0.1",
        )
        forwarder.start()

        try {
            val clientPort = 51234
            var clientSeq = 1000L

            sendPkt(clientToTunOut, clientPort, serverPort, clientSeq, 0L, TunTcpCaptureForwarder.FLAG_SYN)
            val synAck = readNextPacket(tunToClientIn)
            assertTrue("Socket must be bound (FD allocated) before protect() is called", socketBoundBeforeProtect.get())
            assertEquals(TunTcpCaptureForwarder.FLAG_SYN or TunTcpCaptureForwarder.FLAG_ACK, synAck.flags)
            assertEquals(clientSeq + 1L, synAck.ack)
            assertEquals(TunTcpCaptureForwarder.TCP_MSS, u16(synAck.raw, 42))

            clientSeq += 1L
            var serverNextSeq = synAck.seq + 1L
            sendPkt(clientToTunOut, clientPort, serverPort, clientSeq, serverNextSeq, TunTcpCaptureForwarder.FLAG_ACK)

            val reqBody = """{"raType":"T3"}"""
            val reqBytes = buildString {
                append("POST /m-api/run/start HTTP/1.1\r\n")
                append("Host: 127.0.0.1:$serverPort\r\n")
                append("token: tun_test_token_12345\r\n")
                append("deviceName: HONOR(XXX-AN10)\r\n")
                append("version: 3.6.8\r\n")
                append("sysVersion: 17\r\n")
                append("isApp: app\r\n")
                append("Content-Length: ${reqBody.length}\r\n\r\n")
                append(reqBody)
            }.toByteArray(StandardCharsets.ISO_8859_1)
            sendPkt(clientToTunOut, clientPort, serverPort, clientSeq, serverNextSeq, TunTcpCaptureForwarder.FLAG_PSH or TunTcpCaptureForwarder.FLAG_ACK, reqBytes)
            sendPkt(clientToTunOut, clientPort, serverPort, clientSeq, serverNextSeq, TunTcpCaptureForwarder.FLAG_PSH or TunTcpCaptureForwarder.FLAG_ACK, reqBytes)
            clientSeq += reqBytes.size.toLong()

            assertTrue(capLatch.await(5, TimeUnit.SECONDS))
            val cap = capturedRef.get()!!
            assertEquals("tun_test_token_12345", cap.token)
            assertEquals("HONOR(XXX-AN10)", cap.deviceName)
            assertEquals(1, seenCount.get())

            val respBuf = ByteArrayOutputStream()
            var sawServerFin = false
            val deadline = System.currentTimeMillis() + 5_000L
            while (System.currentTimeMillis() < deadline && !sawServerFin) {
                val pkt = readNextPacket(tunToClientIn)
                if (pkt.payload.isNotEmpty() && pkt.seq == serverNextSeq) {
                    respBuf.write(pkt.payload)
                    serverNextSeq += pkt.payload.size.toLong()
                    sendPkt(clientToTunOut, clientPort, serverPort, clientSeq, serverNextSeq, TunTcpCaptureForwarder.FLAG_ACK)
                }
                if ((pkt.flags and TunTcpCaptureForwarder.FLAG_FIN) != 0) {
                    sawServerFin = true
                    serverNextSeq += 1L
                    sendPkt(clientToTunOut, clientPort, serverPort, clientSeq, serverNextSeq, TunTcpCaptureForwarder.FLAG_FIN or TunTcpCaptureForwarder.FLAG_ACK)
                }
            }
            assertTrue(sawServerFin)
            assertArrayEquals(httpResp, respBuf.toByteArray())
            assertEquals(reqBytes.size, receivedByServer.get().length)
            srvThread.join(2_000L)
        } finally {
            forwarder.stop()
            runCatching { server.close() }
        }
    }

    @Test
    fun capturesSecondRequestOnKeepAliveAndHandlesChunkedBody() {
        val seen = AtomicInteger(0)
        val capRef = AtomicReference<ParsedCapture?>(null)
        val sniffer = TunTcpCaptureForwarder.HttpStreamSniffer(
            dstIpStr = "210.45.246.53",
            dstPort = 8088,
            onRequestSeen = { seen.incrementAndGet() },
            onCaptured = { capRef.set(it) },
        )
        val req1 = "POST /upload HTTP/1.1\r\nHost: 210.45.246.53:8088\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nGET \r\n0\r\n\r\n"
        val req2 = "POST /m-api/user/info HTTP/1.1\r\nHost: 210.45.246.53:8088\r\ntoken: keepalive_tok_888\r\ndeviceName: HONOR(XXX-AN10)\r\nContent-Length: 2\r\n\r\n{}"
        sniffer.feed((req1 + req2).toByteArray(StandardCharsets.ISO_8859_1))

        assertEquals(2, seen.get())
        assertEquals("keepalive_tok_888", capRef.get()?.token)
        assertEquals("http://210.45.246.53:8088/m-api/user/info", capRef.get()?.captureUrl)
    }

    @Test
    fun ignoresTlsPort443AndPreservesIncomingRequestAfterBufferOverflow() {
        val tlsSeen = AtomicInteger(0)
        val tlsSniffer = TunTcpCaptureForwarder.HttpStreamSniffer("210.45.246.53", 443, { tlsSeen.incrementAndGet() }, {})
        tlsSniffer.feed("GET /m-api/fake HTTP/1.1\r\ntoken: abc\r\n\r\n".toByteArray(StandardCharsets.ISO_8859_1))
        assertEquals(0, tlsSeen.get())

        val capRef = AtomicReference<ParsedCapture?>(null)
        val ovfSniffer = TunTcpCaptureForwarder.HttpStreamSniffer("210.45.246.53", 8088, {}, { capRef.set(it) })
        // Feed 60KB garbage followed by a valid 5KB+ boundary request
        ovfSniffer.feed(ByteArray(60 * 1024) { 'X'.code.toByte() })
        val realReq = "POST /m-api/run/start HTTP/1.1\r\nHost: 210.45.246.53:8088\r\ntoken: after_overflow_999\r\nisApp: app\r\nContent-Length: 0\r\n\r\n"
        ovfSniffer.feed((("Y".repeat(6000)) + realReq).toByteArray(StandardCharsets.ISO_8859_1))
        assertEquals("after_overflow_999", capRef.get()?.token)
    }

    @Test
    fun returnsRstAckImmediatelyWhenUpstreamRefused() {
        val closedPort = ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { it.localPort }
        val clientToTunOut = PipedOutputStream()
        val clientToTunIn = PipedInputStream(clientToTunOut, 64 * 1024)
        val tunToClientOut = PipedOutputStream()
        val tunToClientIn = PipedInputStream(tunToClientOut, 64 * 1024)

        val forwarder = TunTcpCaptureForwarder(
            tunInput = clientToTunIn,
            tunOutput = tunToClientOut,
            targetHostFilter = "127.0.0.1",
        )
        forwarder.start()
        try {
            sendPkt(clientToTunOut, 54321, closedPort, 700L, 0L, TunTcpCaptureForwarder.FLAG_SYN)
            val reply = readNextPacket(tunToClientIn)
            assertEquals(TunTcpCaptureForwarder.FLAG_RST or TunTcpCaptureForwarder.FLAG_ACK, reply.flags)
            assertEquals(701L, reply.ack)
        } finally {
            forwarder.stop()
        }
    }

    @Test
    fun snifferCapturesTargetHostWithoutMApiPathAndIgnoresUnrelatedHosts() {
        val captured = ArrayList<ParsedCapture>()
        val targetSniffer = TunTcpCaptureForwarder.HttpStreamSniffer(
            dstIpStr = "210.45.246.53",
            dstPort = 8088,
            targetHostFilter = "210.45.246.53",
            onRequestSeen = {},
            onCaptured = { captured.add(it) },
        )
        val reqTarget = (
            "GET /api/custom/home HTTP/1.1\r\n" +
                "Host: 210.45.246.53:8088\r\n" +
                "token: target_host_tok_9876\r\n\r\n"
            ).toByteArray(StandardCharsets.ISO_8859_1)
        targetSniffer.feed(reqTarget)
        assertEquals(1, captured.size)
        assertEquals("target_host_tok_9876", captured[0].token)

        val unrelatedCaptured = ArrayList<ParsedCapture>()
        val otherSniffer = TunTcpCaptureForwarder.HttpStreamSniffer(
            dstIpStr = "198.51.100.10",
            dstPort = 80,
            targetHostFilter = "210.45.246.53",
            onRequestSeen = {},
            onCaptured = { unrelatedCaptured.add(it) },
        )
        val reqOther = (
            "GET /other/page HTTP/1.1\r\n" +
                "Host: example.com\r\n" +
                "token: unrelated_tok_1234\r\n\r\n"
            ).toByteArray(StandardCharsets.ISO_8859_1)
        otherSniffer.feed(reqOther)
        assertTrue("Unrelated host without Yunzhi headers must be ignored", unrelatedCaptured.isEmpty())
    }

    private data class ReadPkt(val raw: ByteArray, val seq: Long, val ack: Long, val flags: Int, val payload: ByteArray)

    private fun sendPkt(
        out: PipedOutputStream,
        srcPort: Int,
        dstPort: Int,
        seq: Long,
        ack: Long,
        flags: Int,
        payload: ByteArray = ByteArray(0),
    ) {
        val pkt = TunTcpCaptureForwarder.buildIpv4TcpPacket(
            srcIp = clientIp,
            dstIp = serverIp,
            srcPort = srcPort,
            dstPort = dstPort,
            seq = seq,
            ack = ack,
            flags = flags,
            window = 65_535,
            payload = payload,
        )
        out.write(pkt)
        out.flush()
    }

    private fun readNextPacket(inp: InputStream): ReadPkt {
        val hdr = ByteArray(20)
        readFully(inp, hdr, 0, 20)
        val totalLen = u16(hdr, 2)
        val all = ByteArray(totalLen)
        System.arraycopy(hdr, 0, all, 0, 20)
        readFully(inp, all, 20, totalLen - 20)
        val parsed = TunTcpCaptureForwarder.parseIpv4TcpPacket(all, totalLen)!!
        return ReadPkt(all, parsed.seq, parsed.ack, parsed.flags, parsed.payload)
    }

    private fun readFully(inp: InputStream, buf: ByteArray, offset: Int, length: Int) {
        var read = 0
        while (read < length) {
            val n = inp.read(buf, offset + read, length - read)
            if (n < 0) throw IllegalStateException("Unexpected EOF after $read/$length bytes")
            read += n
        }
    }

    private fun readUntilBodyEnd(inp: InputStream): ByteArray {
        val bos = ByteArrayOutputStream()
        val buf = ByteArray(4096)
        var targetTotal = -1
        while (true) {
            val n = inp.read(buf)
            if (n <= 0) break
            bos.write(buf, 0, n)
            val data = bos.toByteArray()
            if (targetTotal < 0) {
                val txt = data.toString(StandardCharsets.ISO_8859_1)
                val idx = txt.indexOf("\r\n\r\n")
                if (idx >= 0) {
                    val m = Regex("""(?i)content-length:\s*(\d+)""").find(txt.substring(0, idx))
                    val cl = m?.groupValues?.get(1)?.toIntOrNull() ?: 0
                    targetTotal = idx + 4 + cl
                }
            }
            if (targetTotal in 0..data.size) return data
        }
        return bos.toByteArray()
    }

    private fun u16(buf: ByteArray, off: Int): Int =
        ((buf[off].toInt() and 0xFF) shl 8) or (buf[off + 1].toInt() and 0xFF)
}
