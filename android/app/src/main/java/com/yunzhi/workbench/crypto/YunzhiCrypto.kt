package com.yunzhi.workbench.crypto

import org.bouncycastle.asn1.gm.GMNamedCurves
import org.bouncycastle.crypto.digests.MD5Digest
import org.bouncycastle.crypto.engines.SM2Engine
import org.bouncycastle.crypto.engines.SM4Engine
import org.bouncycastle.crypto.paddings.PKCS7Padding
import org.bouncycastle.crypto.paddings.PaddedBufferedBlockCipher
import org.bouncycastle.crypto.params.ECDomainParameters
import org.bouncycastle.crypto.params.ECPrivateKeyParameters
import org.bouncycastle.crypto.params.ECPublicKeyParameters
import org.bouncycastle.crypto.params.KeyParameter
import org.bouncycastle.crypto.params.ParametersWithRandom
import java.io.ByteArrayOutputStream
import java.math.BigInteger
import java.nio.charset.StandardCharsets
import java.security.SecureRandom
import java.util.Base64
import java.util.Locale
import java.util.zip.GZIPInputStream
import java.util.zip.GZIPOutputStream

data class EncryptedEnvelope(
    val content: String,
    val cipherKey: String,
    val keyBase64: String,
)

/**
 * Pure BouncyCastle lightweight SM2/SM4 crypto engine matching Hutool 5.8.16 and core/crypto.py:
 * - SM2: `0x04 || C1(64B) || C3(32B) || C2(len)` Base64
 * - SM4: SM4-ECB-PKCS7Padding Base64 (optional gzip before encrypting)
 * - No `Security.addProvider("BC")`, avoiding conflicts with Android's built-in provider.
 */
object YunzhiCrypto {
    const val PUBLIC_KEY_OFFICIAL =
        "BDdKFsuBf51UObke1pEgfER17biBg/5r8slqE4s8oOa8lVesWgIUxsRc+AmZ72GcuJ56f7avnyJe3CJY4n00LU4="
    const val PUBLIC_KEY_SANDBOX =
        "BL7JvEAV7Wci0h5YAysN0BPNVdcUhuyJszJLRwnurav0CGftcrVcvrWeCPBIjIIBF371teRbrCS9V1Wyq7i3Arc="
    const val PRIVATE_KEY_DEFAULT = "P3s0+rMuY4Nt5cUWuOCjMhDzVNdom+W0RvdV6ngM+/E="
    const val AUTH_KEY_DEFAULT = "pie0hDSfMRINRXc7s1UIXfkE"
    const val MAX_DECOMP_BYTES = 16 * 1024 * 1024

    private val secureRandom = SecureRandom()
    private val sm2Spec = GMNamedCurves.getByName("sm2p256v1")
    private val domainParams = ECDomainParameters(sm2Spec.curve, sm2Spec.g, sm2Spec.n, sm2Spec.h)
    private val whitespaceRegex = Regex("\\s+")

    /**
     * Normalizes Base64 payloads returned by Java/Spring servers:
     * trims whitespace, strips matching enclosing quotes, unescapes `\/`, and removes CR/LF/spaces.
     */
    fun sanitizeBase64(raw: String): String {
        var s = raw.trim()
        while (s.length >= 2 && ((s.startsWith('"') && s.endsWith('"')) || (s.startsWith('\'') && s.endsWith('\'')))) {
            s = s.substring(1, s.length - 1).trim()
        }
        return s.replace("\\/", "/").replace(whitespaceRegex, "")
    }

    fun isGzipMagic(bytes: ByteArray): Boolean =
        bytes.size >= 2 && bytes[0] == 0x1F.toByte() && bytes[1] == 0x8B.toByte()

    fun sm2EncryptC1C3C2Base64(plain: ByteArray, pubKeyBase64: String): String {
        require(plain.isNotEmpty()) { "SM2 plaintext must not be empty" }
        val rawPub = Base64.getDecoder().decode(sanitizeBase64(pubKeyBase64))
        val uncompressed = when {
            rawPub.size == 65 && rawPub[0] == 4.toByte() -> rawPub
            rawPub.size == 64 -> byteArrayOf(4) + rawPub
            else -> throw IllegalArgumentException("Invalid SM2 public key length: ${rawPub.size}")
        }
        val point = sm2Spec.curve.decodePoint(uncompressed)
        val pubParams = ECPublicKeyParameters(point, domainParams)
        val engine = SM2Engine(SM2Engine.Mode.C1C3C2)
        engine.init(true, ParametersWithRandom(pubParams, secureRandom))
        val out = engine.processBlock(plain, 0, plain.size)
        val withPrefix = if (out.isNotEmpty() && out[0] == 4.toByte()) out else byteArrayOf(4) + out
        return Base64.getEncoder().encodeToString(withPrefix)
    }

    fun sm2DecryptC1C3C2(cipherBase64: String, privKeyBase64: String): ByteArray {
        val rawCipher = Base64.getDecoder().decode(sanitizeBase64(cipherBase64))
        require(rawCipher.size >= 97) { "Invalid SM2 ciphertext length: ${rawCipher.size}" }
        val withPrefix = if (rawCipher[0] == 4.toByte() && rawCipher.size >= 98) {
            rawCipher
        } else if (rawCipher.size >= 97 && rawCipher[0] != 4.toByte()) {
            byteArrayOf(4) + rawCipher
        } else {
            rawCipher
        }
        require(withPrefix.size >= 98) { "Invalid SM2 ciphertext length after prefix: ${withPrefix.size}" }
        val d = BigInteger(1, Base64.getDecoder().decode(sanitizeBase64(privKeyBase64)))
        require(d > BigInteger.ZERO && d < domainParams.n) { "SM2 private key out of valid range" }
        val privParams = ECPrivateKeyParameters(d, domainParams)
        val engine = SM2Engine(SM2Engine.Mode.C1C3C2)
        engine.init(false, privParams)
        return engine.processBlock(withPrefix, 0, withPrefix.size)
    }

    fun sm4EncryptEcbBase64(plain: ByteArray, key: ByteArray): String {
        require(key.size == 16) { "SM4 requires a 128-bit (16-byte) key, got ${key.size}" }
        val cipher = PaddedBufferedBlockCipher(SM4Engine(), PKCS7Padding())
        cipher.init(true, KeyParameter(key))
        val out = ByteArray(cipher.getOutputSize(plain.size))
        var len = cipher.processBytes(plain, 0, plain.size, out, 0)
        len += cipher.doFinal(out, len)
        return Base64.getEncoder().encodeToString(out.copyOf(len))
    }

    fun sm4DecryptEcbBase64(keyBase64: String, cipherBase64: String): ByteArray {
        val key = Base64.getDecoder().decode(sanitizeBase64(keyBase64))
        require(key.size == 16) { "SM4 requires a 128-bit (16-byte) key, got ${key.size}" }
        val input = Base64.getDecoder().decode(sanitizeBase64(cipherBase64))
        require(input.isNotEmpty() && input.size % 16 == 0) {
            "SM4 ciphertext length must be non-empty multiple of 16, got ${input.size}"
        }
        val cipher = PaddedBufferedBlockCipher(SM4Engine(), PKCS7Padding())
        cipher.init(false, KeyParameter(key))
        val out = ByteArray(cipher.getOutputSize(input.size))
        var len = cipher.processBytes(input, 0, input.size, out, 0)
        len += cipher.doFinal(out, len)
        return out.copyOf(len)
    }

    /**
     * Decrypts SM4-ECB response bytes accepting quoted/escaped/wrapped Base64 and falling back
     * from strict PKCS7 unpadding to raw block decryption (stripping trailing 0x00 bytes) when
     * non-standard padding is returned by legacy backends.
     */
    fun sm4DecryptEcbTolerant(keyBase64: String, cipherBase64: String): ByteArray {
        val key = Base64.getDecoder().decode(sanitizeBase64(keyBase64))
        require(key.size == 16) { "SM4 requires a 128-bit (16-byte) key, got ${key.size}" }
        val clean = sanitizeBase64(cipherBase64)
        require(clean.isNotEmpty()) { "SM4 ciphertext is empty" }
        val input = Base64.getDecoder().decode(clean)
        require(input.isNotEmpty() && input.size % 16 == 0) {
            "SM4 ciphertext length must be non-empty multiple of 16, got ${input.size}"
        }
        return try {
            val cipher = PaddedBufferedBlockCipher(SM4Engine(), PKCS7Padding())
            cipher.init(false, KeyParameter(key))
            val out = ByteArray(cipher.getOutputSize(input.size))
            var len = cipher.processBytes(input, 0, input.size, out, 0)
            len += cipher.doFinal(out, len)
            out.copyOf(len)
        } catch (_: Exception) {
            val engine = SM4Engine()
            engine.init(false, KeyParameter(key))
            val out = ByteArray(input.size)
            var off = 0
            while (off < input.size) {
                engine.processBlock(input, off, out, off)
                off += 16
            }
            var end = out.size
            while (end > 0 && out[end - 1] == 0.toByte()) {
                end--
            }
            out.copyOf(end)
        }
    }

    fun gzipBytes(data: ByteArray): ByteArray {
        val bos = ByteArrayOutputStream()
        GZIPOutputStream(bos).use { it.write(data) }
        return bos.toByteArray()
    }

    fun gunzipBytes(data: ByteArray, maxBytes: Int = MAX_DECOMP_BYTES): ByteArray {
        GZIPInputStream(data.inputStream()).use { gis ->
            val bos = ByteArrayOutputStream()
            val buf = ByteArray(8192)
            var total = 0
            while (true) {
                val n = gis.read(buf)
                if (n < 0) break
                total += n
                if (total > maxBytes) {
                    throw IllegalArgumentException("Gzip output exceeds limit ($maxBytes bytes)")
                }
                bos.write(buf, 0, n)
            }
            return bos.toByteArray()
        }
    }

    fun encryptPayload(
        plainJson: String,
        gzip: Boolean = false,
        pubKeyBase64: String = PUBLIC_KEY_OFFICIAL,
    ): EncryptedEnvelope {
        val key = ByteArray(16).also { secureRandom.nextBytes(it) }
        val keyB64 = Base64.getEncoder().encodeToString(key)
        val raw = plainJson.toByteArray(StandardCharsets.UTF_8)
        val body = if (gzip) gzipBytes(raw) else raw
        val content = sm4EncryptEcbBase64(body, key)
        val cipherKey = sm2EncryptC1C3C2Base64(keyB64.toByteArray(StandardCharsets.UTF_8), pubKeyBase64)
        return EncryptedEnvelope(content = content, cipherKey = cipherKey, keyBase64 = keyB64)
    }

    fun md5Sign(
        platform: String = "android",
        utc: String,
        uuid: String,
        authKey: String = AUTH_KEY_DEFAULT,
    ): String {
        val normUuid = uuid.trim().uppercase(Locale.US)
        val raw = "platform=$platform&utc=$utc&uuid=$normUuid&appsecret=$authKey"
            .toByteArray(StandardCharsets.UTF_8)
        val md5 = MD5Digest()
        md5.update(raw, 0, raw.size)
        val out = ByteArray(md5.digestSize)
        md5.doFinal(out, 0)
        return buildString(out.size * 2) {
            for (b in out) {
                val v = b.toInt() and 0xFF
                append(HEX_CHARS[v ushr 4])
                append(HEX_CHARS[v and 0x0F])
            }
        }
    }

    fun randomDeviceIdHex(length: Int = 64): String {
        require(length >= 0) { "length must be non-negative: $length" }
        if (length == 0) return ""
        val bytes = ByteArray((length + 1) / 2).also { secureRandom.nextBytes(it) }
        return buildString(bytes.size * 2) {
            for (b in bytes) {
                val v = b.toInt() and 0xFF
                append(HEX_CHARS[v ushr 4])
                append(HEX_CHARS[v and 0x0F])
            }
        }.substring(0, length)
    }

    private const val HEX_CHARS = "0123456789abcdef"
}
