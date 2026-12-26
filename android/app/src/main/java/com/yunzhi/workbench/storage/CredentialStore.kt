package com.yunzhi.workbench.storage

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import com.google.gson.Gson
import com.google.gson.reflect.TypeToken
import com.yunzhi.workbench.crypto.YunzhiCrypto
import com.yunzhi.workbench.engine.LaneMode
import com.yunzhi.workbench.engine.RunParams
import com.yunzhi.workbench.protocol.YunzhiClient
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class RunHistoryItem(
    val recordId: String = "-",
    val timeRange: String = "-",
    val distanceKm: String = "0.00",
    val qualified: String = "N",
    val message: String = "",
    val pace: String = "",
    val durationS: Int = 0,
    val raType: String = "",
    val deviceName: String = "",
)

data class SavedRunPrefs(
    val distanceM: Double = 2000.0,
    val paceMinKm: Double = 6.2,
    val cadenceSpm: Double = 150.0,
    val paceJitter: Double = 0.08,
    val cadenceJitter: Double = 0.06,
    val raType: String = "T3",
    val selectCheckpoints: Int = 5,
    val laneModeId: String = LaneMode.BALANCED.id,
    val strictNoGrass: Boolean = false,
    val pauseProb: Double = 0.42,
    val wander: Double = 0.65,
    val sampleSeconds: Int = 2,
    val seed: Int = 20261126,
)

/**
 * Thread-safe local credential & settings store using Android Keystore AES-256-GCM
 * with automatic key-corruption self-healing and stable fallback deviceId persistence.
 */
class CredentialStore(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("yz_workbench_store", Context.MODE_PRIVATE)
    private val gson = Gson()

    companion object {
        private val STORE_LOCK = Any()
        private const val KEY_ALIAS = "yz_cred_master_key"
        private const val K_CAPTURE = "enc_capture"
        private const val K_MODEL = "selected_model"
        private const val K_TARGET = "target_base"
        private const val K_DARK_THEME = "dark_theme"
        private const val K_HISTORY = "run_history"
        private const val K_RUN_PREFS = "run_params_prefs"
        private const val K_STABLE_DEVICE_ID = "stable_device_id"
        private const val K_LAST_REROLLED_ID = "last_rerolled_record_id"
        private const val MIN_GCM_BYTES = 12 + 16
    }

    private fun getOrCreateKeyLocked(forceRegenerate: Boolean = false): SecretKey? {
        return try {
            val ks = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            if (forceRegenerate && ks.containsAlias(KEY_ALIAS)) {
                runCatching { ks.deleteEntry(KEY_ALIAS) }
            }
            if (!forceRegenerate) {
                val existing = runCatching { ks.getKey(KEY_ALIAS, null) as? SecretKey }.getOrNull()
                if (existing != null) return existing
            }
            val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
            gen.init(
                KeyGenParameterSpec.Builder(
                    KEY_ALIAS,
                    KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
                )
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                    .setKeySize(256)
                    .build(),
            )
            gen.generateKey()
        } catch (_: Exception) {
            null
        }
    }

    private fun encryptLocked(plain: String): String {
        for (attempt in 0..1) {
            val key = getOrCreateKeyLocked(forceRegenerate = attempt == 1) ?: continue
            try {
                val cipher = Cipher.getInstance("AES/GCM/NoPadding")
                cipher.init(Cipher.ENCRYPT_MODE, key)
                val iv = cipher.iv ?: continue
                if (iv.size != 12) continue
                val ct = cipher.doFinal(plain.toByteArray(StandardCharsets.UTF_8))
                return Base64.getEncoder().encodeToString(iv + ct)
            } catch (_: Exception) {
                // Retry once after regenerating invalidated keystore key.
            }
        }
        return ""
    }

    private fun decryptLocked(encoded: String): String {
        if (encoded.isBlank()) return ""
        val key = getOrCreateKeyLocked() ?: return ""
        return try {
            val all = Base64.getDecoder().decode(encoded)
            if (all.size < MIN_GCM_BYTES) return ""
            val iv = all.copyOfRange(0, 12)
            val ct = all.copyOfRange(12, all.size)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, iv))
            String(cipher.doFinal(ct), StandardCharsets.UTF_8)
        } catch (_: Exception) {
            ""
        }
    }

    fun saveCaptureText(text: String) {
        synchronized(STORE_LOCK) {
            if (text.isBlank()) {
                prefs.edit().remove(K_CAPTURE).commit()
                return
            }
            val enc = encryptLocked(text)
            if (enc.isNotEmpty()) {
                prefs.edit().putString(K_CAPTURE, enc).apply()
            } else {
                // Never leave stale encrypted credentials behind when saving a new value fails.
                prefs.edit().remove(K_CAPTURE).commit()
            }
        }
    }

    fun loadCaptureText(): String = synchronized(STORE_LOCK) {
        decryptLocked(prefs.getString(K_CAPTURE, "").orEmpty())
    }

    fun getOrCreateStableDeviceId(): String = synchronized(STORE_LOCK) {
        val existing = prefs.getString(K_STABLE_DEVICE_ID, "").orEmpty()
        if (existing.length == 64 && existing.all { it in '0'..'9' || it in 'a'..'f' }) {
            return existing
        }
        val generated = YunzhiCrypto.randomDeviceIdHex(64)
        prefs.edit().putString(K_STABLE_DEVICE_ID, generated).apply()
        generated
    }

    fun saveModel(modelId: String) {
        synchronized(STORE_LOCK) { prefs.edit().putString(K_MODEL, modelId).apply() }
    }

    fun loadModel(): String = synchronized(STORE_LOCK) { prefs.getString(K_MODEL, "").orEmpty() }

    fun saveTargetBase(baseUrl: String) {
        synchronized(STORE_LOCK) { prefs.edit().putString(K_TARGET, baseUrl).apply() }
    }

    fun loadTargetBase(): String = synchronized(STORE_LOCK) {
        prefs.getString(K_TARGET, YunzhiClient.HFUT_BASE).orEmpty().ifBlank { YunzhiClient.HFUT_BASE }
    }

    fun saveDarkTheme(dark: Boolean) {
        synchronized(STORE_LOCK) { prefs.edit().putBoolean(K_DARK_THEME, dark).apply() }
    }

    fun loadDarkTheme(): Boolean = synchronized(STORE_LOCK) { prefs.getBoolean(K_DARK_THEME, true) }

    fun saveRunParams(params: RunParams) {
        val dto = SavedRunPrefs(
            distanceM = params.distanceM,
            paceMinKm = params.paceMinKm,
            cadenceSpm = params.cadenceSpm,
            paceJitter = params.paceJitter,
            cadenceJitter = params.cadenceJitter,
            raType = params.raType,
            selectCheckpoints = params.selectCheckpoints,
            laneModeId = params.laneMode.id,
            strictNoGrass = params.strictNoGrass,
            pauseProb = params.pauseProb,
            wander = params.wander,
            sampleSeconds = params.sampleSeconds,
            seed = params.seed,
        )
        synchronized(STORE_LOCK) { prefs.edit().putString(K_RUN_PREFS, gson.toJson(dto)).apply() }
    }

    fun loadRunParams(): RunParams = synchronized(STORE_LOCK) {
        val raw = prefs.getString(K_RUN_PREFS, "").orEmpty()
        val freshSeed = ((System.nanoTime() xor System.currentTimeMillis()) and 0x7FFFFFFFL).toInt().coerceAtLeast(1)
        if (raw.isBlank()) return@synchronized RunParams(seed = freshSeed)
        val dto = runCatching { gson.fromJson(raw, SavedRunPrefs::class.java) }.getOrNull() ?: return@synchronized RunParams(seed = freshSeed)
        fun safe(v: Double, fallback: Double, lo: Double, hi: Double): Double =
            (if (v.isFinite()) v else fallback).coerceIn(lo, hi)
        RunParams(
            distanceM = safe(dto.distanceM, 2000.0, 1000.0, 10000.0),
            paceMinKm = safe(dto.paceMinKm, 6.2, 4.5, 8.5),
            cadenceSpm = safe(dto.cadenceSpm, 150.0, 130.0, 185.0),
            paceJitter = safe(dto.paceJitter, 0.08, 0.0, 0.15),
            cadenceJitter = safe(dto.cadenceJitter, 0.06, 0.0, 0.15),
            sampleSeconds = dto.sampleSeconds.coerceIn(1, 3),
            pauseProb = safe(dto.pauseProb, 0.42, 0.0, 1.0),
            raType = dto.raType.ifBlank { "T3" },
            selectCheckpoints = dto.selectCheckpoints.coerceIn(0, 20),
            laneMode = LaneMode.entries.firstOrNull { it.id == dto.laneModeId } ?: LaneMode.BALANCED,
            strictNoGrass = dto.strictNoGrass,
            wander = safe(dto.wander, 0.65, 0.0, 1.2),
            seed = dto.seed.coerceAtLeast(1),
        )
    }

    fun loadHistory(): List<RunHistoryItem> = synchronized(STORE_LOCK) {
        val raw = prefs.getString(K_HISTORY, "[]").orEmpty()
        runCatching {
            val type = object : TypeToken<List<RunHistoryItem>>() {}.type
            gson.fromJson<List<RunHistoryItem>>(raw, type) ?: emptyList()
        }.getOrDefault(emptyList())
    }

    fun appendHistory(item: RunHistoryItem) {
        synchronized(STORE_LOCK) {
            val list = listOf(item) + loadHistory()
            prefs.edit().putString(K_HISTORY, gson.toJson(list.take(20))).commit()
        }
    }

    fun clearHistory() {
        synchronized(STORE_LOCK) {
            prefs.edit().remove(K_HISTORY).commit()
        }
    }

    fun loadLastRerolledRecordId(): String = synchronized(STORE_LOCK) {
        prefs.getString(K_LAST_REROLLED_ID, "").orEmpty()
    }

    fun saveLastRerolledRecordId(recordId: String) {
        synchronized(STORE_LOCK) {
            prefs.edit().putString(K_LAST_REROLLED_ID, recordId).apply()
        }
    }

    fun clearAllCredentials() {
        synchronized(STORE_LOCK) {
            prefs.edit().remove(K_CAPTURE).commit()
        }
    }
}
