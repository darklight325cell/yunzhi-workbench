package com.yunzhi.workbench.protocol

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CaptureParserTest {
    @Test
    fun parsesRequestJsonWithBom() {
        val raw = "\uFEFF" + """
            {
              "url": "http://210.45.246.53:8088/m-api/run/start",
              "headers": {
                "token": "abc123456789xyz",
                "deviceId": "0000000000000000000000000000000000000000000000000000000000000000",
                "deviceName": "HONOR(XXX-AN10)",
                "version": "3.6.8",
                "sysVersion": "Android_17",
                "User-Agent": "okhttp/4.9.1"
              }
            }
        """.trimIndent()
        val cap = CaptureParser.parse(raw).getOrThrow()
        assertTrue(cap.hasToken)
        assertEquals("abc123456789xyz", cap.token)
        assertEquals("abc1…9xyz", cap.tokenMasked)
        assertEquals("HONOR(XXX-AN10)", cap.deviceName)
        assertEquals("3.6.8", cap.appVersion)
        assertEquals("17", cap.sysVersion)
        assertEquals("http://210.45.246.53:8088/m-api/", cap.captureBase)
        assertEquals("run/start", cap.captureApi)
    }

    @Test
    fun parsesCurlAndAppLayerApiPath() {
        val curl = """
            curl -X POST 'https://sports.aiyyd.com:9011/api/user/info?a=1&b=2' \
              -H 'token: tok_curl_012345' \
              --header "deviceName: Xiaomi(2211133C)" \
              -H "version: 3.6.9"
        """.trimIndent()
        val cap = CaptureParser.parse(curl).getOrThrow()
        assertEquals("tok_curl_012345", cap.token)
        assertEquals("https://sports.aiyyd.com:9011/api/", cap.captureBase)
        assertTrue(cap.rawJson.contains("a=1&b=2"))
        assertFalse(cap.rawJson.contains("\\u0026"))
    }

    @Test
    fun parsesRawHeadersAndEscapesBareTokenSafely() {
        val rawHdr = """
            token: raw_hdr_987654
            deviceName: HUAWEI(ALN-AL00)
            sysVersion: 12
        """.trimIndent()
        val c1 = CaptureParser.parse(rawHdr).getOrThrow()
        assertEquals("raw_hdr_987654", c1.token)
        assertEquals("HUAWEI(ALN-AL00)", c1.deviceName)
        assertEquals("12", c1.sysVersion)

        val trickyToken = """tok"with\chars123"""
        val c2 = CaptureParser.parse(trickyToken).getOrThrow()
        assertEquals(trickyToken, c2.token)
        // Re-parsing rawJson must round-trip cleanly (no JSON injection!)
        assertEquals(trickyToken, CaptureParser.parse(c2.rawJson).getOrThrow().token)
    }

    @Test
    fun rejectsEmptyUrlsArraysAndQuoteOnlyInput() {
        assertTrue(CaptureParser.parse("   ").isFailure)
        assertTrue(CaptureParser.parse("hello world not a token").isFailure)
        assertTrue(CaptureParser.parse("{bad json").isFailure)
        assertTrue(CaptureParser.parse("[1,2,3,4]").isFailure)
        assertTrue(CaptureParser.parse("http://210.45.246.53:8088/m-api/run/start").isFailure)
        assertTrue(CaptureParser.parse("\"\"\"\"\"\"\"\"").isFailure)
        assertFalse(CaptureParser.parse("""{"headers":{}}""").getOrThrow().hasToken)
    }
}
