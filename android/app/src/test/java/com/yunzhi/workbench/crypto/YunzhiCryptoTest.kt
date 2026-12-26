package com.yunzhi.workbench.crypto

import org.bouncycastle.crypto.engines.SM4Engine
import org.bouncycastle.crypto.params.KeyParameter
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.charset.StandardCharsets
import java.util.Base64

class YunzhiCryptoTest {
    @Test
    fun sm2AndSm4RoundTripAcrossSizesAndUnicode() {
        val samples = listOf(
            "ok",
            "0123456789abcdef",
            """{"msg":"合工大云运动🏃‍♂️测试","v":4}""",
            "x".repeat(40_000),
        )
        for (plain in samples) {
            for (gzip in listOf(false, true)) {
                val env = YunzhiCrypto.encryptPayload(
                    plainJson = plain,
                    gzip = gzip,
                    pubKeyBase64 = YunzhiCrypto.PUBLIC_KEY_SANDBOX,
                )
                val cipherKeyBytes = Base64.getDecoder().decode(env.cipherKey)
                assertEquals("SM2 C1C3C2 must start with 0x04", 0x04.toByte(), cipherKeyBytes[0])
                assertEquals("SM2 ciphertext length for 24B Base64 SM4 key", 121, cipherKeyBytes.size)

                val decKeyBytes = YunzhiCrypto.sm2DecryptC1C3C2(env.cipherKey, YunzhiCrypto.PRIVATE_KEY_DEFAULT)
                val decKeyB64 = String(decKeyBytes, StandardCharsets.UTF_8)
                assertEquals(env.keyBase64, decKeyB64)

                val decBody = YunzhiCrypto.sm4DecryptEcbBase64(decKeyB64, env.content)
                val outBytes = if (gzip) YunzhiCrypto.gunzipBytes(decBody) else decBody
                assertArrayEquals(plain.toByteArray(StandardCharsets.UTF_8), outBytes)
            }
        }
    }

    @Test
    fun tolerantDecryptHandlesQuotedEscapedWrappedAndZeroPaddedBase64() {
        val key = ByteArray(16) { (it + 1).toByte() }
        val keyB64 = Base64.getEncoder().encodeToString(key)
        val plain = """{"code":200,"msg":"ok/test"}"""
        val ctB64 = YunzhiCrypto.sm4EncryptEcbBase64(plain.toByteArray(StandardCharsets.UTF_8), key)
        val wrapped = "\"${ctB64.replace("/", "\\/").chunked(12).joinToString("\r\n")}\""
        val dec = YunzhiCrypto.sm4DecryptEcbTolerant(keyB64, wrapped)
        assertEquals(plain, String(dec, StandardCharsets.UTF_8))

        // Zero-padded fallback
        val zpPlain = """{"ok":1}""".toByteArray(StandardCharsets.UTF_8)
        val padded = zpPlain.copyOf(16)
        val engine = SM4Engine().apply { init(true, KeyParameter(key)) }
        val out = ByteArray(16)
        engine.processBlock(padded, 0, out, 0)
        val zpB64 = Base64.getEncoder().encodeToString(out)
        assertEquals("""{"ok":1}""", String(YunzhiCrypto.sm4DecryptEcbTolerant(keyB64, zpB64), StandardCharsets.UTF_8))
    }

    @Test
    fun md5SignNormalizesUuidAndMatchesPythonVector() {
        assertEquals(
            "bcad2f637950c3ac5d8d08ce6897964a",
            YunzhiCrypto.md5Sign("android", "1730000000", "test-uuid-0001", YunzhiCrypto.AUTH_KEY_DEFAULT),
        )
    }

    @Test
    fun validatesKeySizesAndBounds() {
        assertTrue(runCatching { YunzhiCrypto.sm4EncryptEcbBase64(byteArrayOf(1), ByteArray(24)) }.isFailure)
        assertTrue(runCatching { YunzhiCrypto.sm2EncryptC1C3C2Base64(ByteArray(0), YunzhiCrypto.PUBLIC_KEY_SANDBOX) }.isFailure)
        assertTrue(runCatching { YunzhiCrypto.randomDeviceIdHex(-1) }.isFailure)
        val id = YunzhiCrypto.randomDeviceIdHex(64)
        assertEquals(64, id.length)
        assertTrue(id.matches(Regex("[0-9a-f]{64}")))
    }
}
