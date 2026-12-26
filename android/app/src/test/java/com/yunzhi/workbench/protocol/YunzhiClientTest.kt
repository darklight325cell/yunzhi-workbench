package com.yunzhi.workbench.protocol

import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.yunzhi.workbench.crypto.YunzhiCrypto
import com.yunzhi.workbench.engine.RunParams
import com.yunzhi.workbench.engine.StadiumRouteEngine
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.nio.charset.StandardCharsets
import java.util.Base64
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicBoolean

class YunzhiClientTest {
    @Test
    fun isLoopbackIsSyntacticAndZeroDns() {
        assertTrue(YunzhiClient.isLoopback("http://127.0.0.1:8766/m-api/"))
        assertTrue(YunzhiClient.isLoopback("http://127.0.0.5:8080/"))
        assertTrue(YunzhiClient.isLoopback("http://localhost:8766/m-api/"))
        assertTrue(YunzhiClient.isLoopback("http://[::1]:8766/m-api/"))
        assertTrue(YunzhiClient.isLoopback("http://[::ffff:127.0.0.1]:8766/m-api/"))

        assertFalse(YunzhiClient.isLoopback("http://127.example.com/m-api/"))
        assertFalse(YunzhiClient.isLoopback("http://210.45.246.53:8088/m-api/"))
        assertFalse(YunzhiClient.isLoopback("https://sports.aiyyd.com:9011/api/"))
        assertFalse(YunzhiClient.isLoopback(""))
    }

    @Test
    fun parseResponseBodyHandlesQuotedSm4Base64AndRejectsArraysAndEmpty() {
        val key = ByteArray(16) { (it + 7).toByte() }
        val keyB64 = Base64.getEncoder().encodeToString(key)
        val plain = """{"code":200,"msg":null,"data":{"id":"R1"}}"""
        val ct = YunzhiCrypto.sm4EncryptEcbBase64(plain.toByteArray(StandardCharsets.UTF_8), key)
        // Regression for HFUT 0x22 (`"`) quoted Base64 response
        val quoted = "\"${ct.replace("/", "\\/")}\""
        val reply = YunzhiClient.parseResponseBody(200, quoted, keyB64, gzipResp = false)
        assertNull(reply.error)
        assertEquals(200, reply.json?.optInt("code"))
        assertEquals("R1", reply.json?.optObject("data")?.optString("id"))
        assertEquals("", reply.json?.optString("msg"))

        // Auto-detect gzipped SM4 response even when gzipResp=false
        val gzCt = YunzhiCrypto.sm4EncryptEcbBase64(YunzhiCrypto.gzipBytes(plain.toByteArray(StandardCharsets.UTF_8)), key)
        val gzReply = YunzhiClient.parseResponseBody(200, "\"$gzCt\"", keyB64, gzipResp = false)
        assertNull(gzReply.error)
        assertEquals("R1", gzReply.json?.optObject("data")?.optString("id"))

        // Reject JSON array cleanly preserving HTTP code
        val arrReply = YunzhiClient.parseResponseBody(200, "[1,2,3]", keyB64, gzipResp = false)
        assertEquals(200, arrReply.httpCode)
        assertNotNull(arrReply.error)

        // Reject empty decrypted payload
        val emptyCt = YunzhiCrypto.sm4EncryptEcbBase64(ByteArray(0), key)
        val emptyReply = YunzhiClient.parseResponseBody(200, emptyCt, keyB64, gzipResp = false)
        assertNotNull(emptyReply.error)
    }

    @Test
    fun parseEpochCnAndSchoolWindowAndReanchorWorkAcrossFormats() {
        val base = SessionBundleBuilder.parseEpochCn("2026-12-26 10:00:00")
        assertEquals(base, SessionBundleBuilder.parseEpochCn("2026-12-26T10:00:00.123"))
        assertEquals(base, SessionBundleBuilder.parseEpochCn("2026-12-26T10:00:00+08:00"))
        assertEquals(base, SessionBundleBuilder.parseEpochCn("2026/12/26 10:00"))
        assertEquals(base, SessionBundleBuilder.parseEpochCn(base.toString()))
        assertEquals(base, SessionBundleBuilder.parseEpochCn("${base}000"))

        assertTrue(SessionBundleBuilder.isWithinSchoolWindow(
            SessionBundleBuilder.parseEpochCn("2026-12-26 06:00:00"),
            SessionBundleBuilder.parseEpochCn("2026-12-26 06:15:00"),
        ))
        assertTrue(SessionBundleBuilder.isWithinSchoolWindow(
            SessionBundleBuilder.parseEpochCn("2026-12-26 21:40:00"),
            SessionBundleBuilder.parseEpochCn("2026-12-26 22:00:00"),
        ))
        assertFalse(SessionBundleBuilder.isWithinSchoolWindow(
            SessionBundleBuilder.parseEpochCn("2026-12-26 21:55:00"),
            SessionBundleBuilder.parseEpochCn("2026-12-26 22:08:00"),
        ))
        assertFalse(SessionBundleBuilder.isWithinSchoolWindow(
            SessionBundleBuilder.parseEpochCn("2026-12-26 05:55:00"),
            SessionBundleBuilder.parseEpochCn("2026-12-26 06:10:00"),
        ))

        val route = StadiumRouteEngine.generate(RunParams(distanceM = 2000.0, seed = 777), base)
        val bundle = SessionBundleBuilder.assemble(route, sysVersion = "Android_17", recordId = "TEST")
        assertEquals("Android_17", bundle.optObject("finish_payload")?.optString("sysEdition"))
        assertEquals("17", bundle.optObject("headers")?.optString("sysVersion"))

        val shiftedStart = base + 3600L
        SessionBundleBuilder.reanchor(bundle, shiftedStart)
        val newEnd = SessionBundleBuilder.parseEpochCn(bundle.optObject("finish_payload")!!.optString("recordEndTime"))
        assertEquals(newEnd.toString(), bundle.optObject("headers")?.optString("utc"))
    }

    @Test
    fun offlineMockServerVerifiesPreflightQuotedSm4ResliceStrictBatchAndCancel() = runTest {
        val pathsHit = CopyOnWriteArrayList<String>()
        val failBatchWith401 = AtomicBoolean(false)
        val cancelDuringStd = AtomicBoolean(false)
        val cancelFlag = AtomicBoolean(false)

        val server = ServerSocket(0, 16, InetAddress.getByName("127.0.0.1"))
        val port = server.localPort
        val running = AtomicBoolean(true)
        val srvThread = Thread {
            while (running.get()) {
                val sock = runCatching { server.accept() }.getOrNull() ?: break
                sock.use { s ->
                    val inp = s.getInputStream()
                    val headAndBody = readHttpPost(inp) ?: return@use
                    val path = headAndBody.first
                    val body = headAndBody.second
                    pathsHit.add(path)

                    val env = JsonParser.parseString(body).asJsonObject
                    val keyB64 = String(
                        YunzhiCrypto.sm2DecryptC1C3C2(env.optString("cipherKey"), YunzhiCrypto.PRIVATE_KEY_DEFAULT),
                        StandardCharsets.UTF_8,
                    )
                    val key = Base64.getDecoder().decode(keyB64)

                    val replyObj: JsonObject = when {
                        path.endsWith("run/getHomeRunInfo") -> JsonParser.parseString(
                            """{"code":200,"msg":null,"data":{"schoolId":"100","userName":null,"cralist":[{"id":"36","raName":"翡翠湖晨跑","raType":"T3","raRunArea":"school:run:task:100:2:R0:1:1:36","raSingleMileageMin":2.0,"cardRange":20,"raDislikes":5,"runFaceStatus":"N"}]}}""",
                        ).asJsonObject
                        path.endsWith("run/start") -> JsonParser.parseString(
                            """{"code":200,"msg":null,"data":{"id":"MOCK_REC_1","recordStartTime":"2026-12-26 10:00:00","passPointNum":40,"warnContent":null}}""",
                        ).asJsonObject
                        path.endsWith("run/splitPointCheating") -> {
                            if (failBatchWith401.get()) {
                                JsonParser.parseString("""{"code":401,"msg":"token expired","data":null}""").asJsonObject
                            } else {
                                JsonParser.parseString("""{"code":200,"data":{"code":"1","msg":"ok"}}""").asJsonObject
                            }
                        }
                        path.endsWith("run/isStandard") -> {
                            if (cancelDuringStd.get()) cancelFlag.set(true)
                            JsonParser.parseString("""{"code":200,"data":{"isStandard":"Y"}}""").asJsonObject
                        }
                        else -> JsonParser.parseString("""{"code":200,"msg":"done","data":{"isQualified":"2"}}""").asJsonObject
                    }
                    // Always return JSON-quoted SM4 Base64 to exercise the 0x22 fix!
                    val ct = YunzhiCrypto.sm4EncryptEcbBase64(replyObj.toString().toByteArray(StandardCharsets.UTF_8), key)
                    val respBody = "\"$ct\""
                    val resp = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: ${respBody.length}\r\nConnection: close\r\n\r\n$respBody"
                    s.getOutputStream().write(resp.toByteArray(StandardCharsets.ISO_8859_1))
                    s.getOutputStream().flush()
                }
            }
        }.apply { isDaemon = true; start() }

        try {
            val cfg = TargetConfig(
                baseUrl = "http://127.0.0.1:$port/m-api/",
                token = "offline_test_token_1234",
                deviceId = YunzhiCrypto.randomDeviceIdHex(64),
                deviceName = StadiumRouteEngine.DEFAULT_MODEL,
                pubKeyBase64 = YunzhiCrypto.PUBLIC_KEY_SANDBOX,
                paceMode = PaceMode.BURST,
            )

            // 1) Read-only preflight probe with JsonNull fields
            val rep = YunzhiClient.probeHomeRunInfo(cfg)
            assertTrue("Preflight should succeed: ${rep.message}", rep.ok)
            assertEquals(1, rep.tasks.size)
            assertEquals("翡翠湖晨跑", rep.tasks[0].raName)
            assertEquals(2.0, rep.tasks[0].minDistanceKm, 1e-9)

            val route = StadiumRouteEngine.generate(
                RunParams(distanceM = 2000.0, seed = 808),
                SessionBundleBuilder.parseEpochCn("2026-12-26 10:00:00"),
            )
            val bundle = SessionBundleBuilder.assemble(route, recordId = "INIT")

            // 2) Happy path with passPointNum=40 reslicing & isQualified="2" -> "N"
            val progressStages = ArrayList<String>()
            val res = YunzhiClient.pushSessionBundle(
                rawBundle = bundle,
                cfg = cfg,
                onProgress = { progressStages.add(it.step.stage) },
                isCancelled = { false },
            )
            assertTrue(res.ok)
            assertEquals("N", res.qualified) // isQualified="2" must NOT falsely become "Y"!
            assertTrue("run/isStandard must emit progress", "run/isStandard" in progressStages)
            assertTrue("passPointNum=40 should create >=8 batches", progressStages.count { it.startsWith("batch_") } >= 8)

            // 3) Outer 401 inside HTTP 200 encrypted body must abort batch immediately
            failBatchWith401.set(true)
            val badRes = YunzhiClient.pushSessionBundle(bundle, cfg, {}, { false })
            assertFalse("Outer 401 must fail batch", badRes.ok)
            assertTrue(badRes.message.contains("token expired"))

            // 4) Cancel during run/isStandard must NOT call run/finish
            pathsHit.clear()
            failBatchWith401.set(false)
            cancelDuringStd.set(true)
            cancelFlag.set(false)
            val cancelRes = YunzhiClient.pushSessionBundle(bundle, cfg, {}, { cancelFlag.get() })
            assertFalse(cancelRes.ok)
            assertTrue("run/isStandard was called", pathsHit.any { it.endsWith("run/isStandard") })
            assertFalse("run/finish MUST NOT be called after cancel", pathsHit.any { it.endsWith("run/finish") })
        } finally {
            running.set(false)
            runCatching { server.close() }
            srvThread.join(1000)
        }
    }

    private fun readHttpPost(inp: java.io.InputStream): Pair<String, String>? {
        val bos = ByteArrayOutputStream()
        val buf = ByteArray(4096)
        var headEnd = -1
        while (headEnd < 0) {
            val n = inp.read(buf)
            if (n <= 0) return null
            bos.write(buf, 0, n)
            val txt = bos.toString("ISO-8859-1")
            headEnd = txt.indexOf("\r\n\r\n")
        }
        val all = bos.toByteArray()
        val headText = String(all, 0, headEnd, StandardCharsets.ISO_8859_1)
        val path = headText.lineSequence().firstOrNull()?.split(' ')?.getOrNull(1).orEmpty()
        val cl = Regex("(?i)content-length:\\s*(\\d+)").find(headText)?.groupValues?.get(1)?.toIntOrNull() ?: 0
        val bodyBos = ByteArrayOutputStream()
        val initial = all.size - (headEnd + 4)
        if (initial > 0) bodyBos.write(all, headEnd + 4, initial)
        while (bodyBos.size() < cl) {
            val n = inp.read(buf)
            if (n <= 0) break
            bodyBos.write(buf, 0, n)
        }
        return path to bodyBos.toString("UTF-8")
    }
}
