package com.yunzhi.workbench.protocol

import com.google.gson.Gson
import com.google.gson.GsonBuilder
import com.google.gson.JsonArray
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.yunzhi.workbench.engine.GeneratedRoute
import com.yunzhi.workbench.engine.StadiumRouteEngine
import com.yunzhi.workbench.engine.TrackPoint
import java.math.BigDecimal
import java.math.RoundingMode
import java.time.Instant
import java.time.LocalDateTime
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.max
import kotlin.math.roundToInt

/** Null-safe Gson accessors to avoid `JsonNull` / `ClassCastException` on Java/Spring backends. */
internal fun JsonObject.optObject(key: String): JsonObject? {
    val el = get(key) ?: return null
    return if (el.isJsonObject) el.asJsonObject else null
}

internal fun JsonObject.optArray(key: String): JsonArray? {
    val el = get(key) ?: return null
    return if (el.isJsonArray) el.asJsonArray else null
}

internal fun JsonObject.optString(key: String, default: String = ""): String {
    val el = get(key) ?: return default
    return if (!el.isJsonNull && el.isJsonPrimitive) el.asString else default
}

internal fun JsonObject.optInt(key: String): Int? {
    val el = get(key) ?: return null
    if (el.isJsonNull || !el.isJsonPrimitive) return null
    return runCatching { el.asString.trim().toInt() }.getOrNull()
        ?: runCatching { el.asDouble.toInt() }.getOrNull()
}

internal fun JsonObject.optLong(key: String): Long? {
    val el = get(key) ?: return null
    if (el.isJsonNull || !el.isJsonPrimitive) return null
    return runCatching { el.asString.trim().toLong() }.getOrNull()
        ?: runCatching { el.asDouble.toLong() }.getOrNull()
}

internal fun JsonObject.optDouble(key: String): Double? {
    val el = get(key) ?: return null
    if (el.isJsonNull || !el.isJsonPrimitive) return null
    return runCatching { el.asString.trim().toDouble() }.getOrNull()
        ?.takeIf { it.isFinite() }
}

/**
 * Assembles Yunzhi App session bundles with fixed Beijing time (UTC+8), exact Gson field ordering,
 * explicit nulls (`b: null, c: null`), native Double coordinates, and original checkpoint slot indices.
 */
object SessionBundleBuilder {
    const val DEFAULT_RA_ID = "36"
    const val DEFAULT_RA_RUN_AREA = "school:run:task:100:2:R0:1:1:36"
    const val DEFAULT_SCHOOL_ID = "100"
    const val DEFAULT_APP_VERSION = "3.6.8"
    const val DEFAULT_SYS_VERSION = "17"

    val CN_OFFSET: ZoneOffset = ZoneOffset.ofHours(8)
    private val CN_FMT: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss", Locale.US)
    private val EPOCH_DIGITS = Regex("^\\d{9,14}$")
    private val TZ_SUFFIX = Regex("(?:Z|[+-]\\d{2}:?\\d{2})$", RegexOption.IGNORE_CASE)
    val gson: Gson = GsonBuilder().serializeNulls().disableHtmlEscaping().create()

    fun normalizeSysVersion(raw: String): String =
        raw.trim().removePrefix("Android_").trim().ifBlank { DEFAULT_SYS_VERSION }

    fun formatEpochCn(epochS: Long): String =
        Instant.ofEpochSecond(epochS).atOffset(CN_OFFSET).format(CN_FMT)

    fun formatClockCn(epochS: Long): String =
        formatEpochCn(epochS).substring(11)

    fun parseEpochCn(text: String): Long {
        var clean = text.trim()
        require(clean.isNotEmpty()) { "Empty timestamp" }
        if (EPOCH_DIGITS.matches(clean)) {
            val v = clean.toLong()
            return if (clean.length >= 12) v / 1000L else v
        }
        clean = clean.replace('/', '-').replace('T', ' ')
        clean = clean.replace(TZ_SUFFIX, "").trim()
        val dotIdx = clean.indexOf('.')
        if (dotIdx > 0) {
            clean = clean.substring(0, dotIdx).trim()
        }
        if (clean.length == 16) {
            clean = "$clean:00"
        }
        val ldt = LocalDateTime.parse(clean, CN_FMT)
        return ldt.toEpochSecond(CN_OFFSET)
    }

    /** Campus validity window: same UTC+8 calendar day, 06:00 <= start < 22:00 and end <= 22:00:00. */
    fun isWithinSchoolWindow(startEpochS: Long, endEpochS: Long): Boolean {
        val dtS = Instant.ofEpochSecond(startEpochS).atOffset(CN_OFFSET)
        val dtE = Instant.ofEpochSecond(endEpochS).atOffset(CN_OFFSET)
        val sameDay = dtS.year == dtE.year && dtS.dayOfYear == dtE.dayOfYear
        val startOk = dtS.hour in 6..21
        val endOk = dtE.hour in 6..21 || (dtE.hour == 22 && dtE.minute == 0 && dtE.second == 0)
        return sameDay && startOk && endOk
    }

    private fun roundHalfUp(v: Double, scale: Int): Double {
        if (!v.isFinite()) return 0.0
        return BigDecimal.valueOf(v).setScale(scale, RoundingMode.HALF_UP).toDouble()
    }

    private fun fmtNativeCoord(lng: Double, lat: Double): String {
        require(lng.isFinite() && lat.isFinite()) { "Non-finite coordinate: $lng,$lat" }
        return "$lng,$lat"
    }

    private fun buildBatchFromCards(
        recordId: String,
        cardArr: JsonArray,
        userName: String,
        schoolId: String,
    ): JsonObject {
        val first = cardArr.get(0).asJsonObject
        val last = cardArr.get(cardArr.size() - 1).asJsonObject
        val runTime = (last.optInt("runTime") ?: 0) - (first.optInt("runTime") ?: 0)
        val mileage = (last.optDouble("runMileage") ?: 0.0) - (first.optDouble("runMileage") ?: 0.0)
        val stepNum = (last.optInt("runStep") ?: 0) - (first.optInt("runStep") ?: 0)

        val batch = JsonObject()
        batch.addProperty("StepNumber", stepNum)
        batch.addProperty("a", 0)
        batch.add("b", JsonNull.INSTANCE)
        batch.add("c", JsonNull.INSTANCE)
        batch.add("cardPointList", cardArr)
        batch.addProperty("crsRunRecordId", recordId)
        batch.addProperty("mileage", roundHalfUp(mileage, 2))
        batch.addProperty("orientationNum", 0)
        batch.addProperty("runSteps", if (runTime > 0) roundHalfUp(stepNum / (runTime / 60.0), 2) else 0.0)
        batch.addProperty("schoolId", schoolId)
        batch.addProperty("simulateNum", 0)
        batch.addProperty(
            "speeds",
            if (runTime > 0 && mileage > 0) roundHalfUp((runTime / 60.0) / (mileage / 1000.0), 2) else 0.0,
        )
        batch.addProperty("strides", if (stepNum > 0) roundHalfUp(mileage / stepNum, 3) else 0.0)
        batch.addProperty("times", runTime)
        batch.addProperty("userName", userName)
        return batch
    }

    private fun buildBatchObject(
        recordId: String,
        chunk: List<TrackPoint>,
        userName: String,
        schoolId: String,
    ): JsonObject {
        val cardArr = JsonArray()
        for (p in chunk) {
            val pt = JsonObject()
            // Exact UpPointModel field order & native Double.toString() coordinate precision
            pt.addProperty("isFence", p.isFence)
            pt.addProperty("isRunMock", "0")
            pt.addProperty("point", fmtNativeCoord(p.lng, p.lat))
            pt.addProperty("runMileage", p.distF32.toDouble())
            pt.addProperty("runStatus", "1")
            pt.addProperty("runStep", p.step)
            pt.addProperty("runTime", p.runTimeS)
            pt.addProperty("speed", p.speedStr)
            pt.addProperty("ts", p.epochS.toString())
            cardArr.add(pt)
        }
        return buildBatchFromCards(recordId, cardArr, userName, schoolId)
    }

    fun assemble(
        route: GeneratedRoute,
        raType: String = "T3",
        raId: String = DEFAULT_RA_ID,
        raRunArea: String = DEFAULT_RA_RUN_AREA,
        schoolId: String = DEFAULT_SCHOOL_ID,
        userName: String = "",
        deviceName: String = StadiumRouteEngine.DEFAULT_MODEL,
        sysVersion: String = DEFAULT_SYS_VERSION,
        appVersion: String = DEFAULT_APP_VERSION,
        recordId: String = "ANDROID_SESSION_001",
        batchSize: Int = 60,
    ): JsonObject {
        val pts = route.points
        require(pts.size >= 2) { "Route requires at least 2 points" }
        require(batchSize >= 2) { "batchSize must be >= 2, got $batchSize" }

        val cleanSys = normalizeSysVersion(sysVersion)
        val startStr = formatEpochCn(route.startEpochS)
        val endEpoch = maxOf(route.endEpochS, route.startEpochS + 1L, pts.last().epochS + 1L)
        val endStr = formatEpochCn(endEpoch)

        val batches = JsonArray()
        var idx = 0
        while (idx < pts.size) {
            val end = minOf(pts.size, idx + batchSize)
            val chunk = pts.subList(idx, end)
            if (chunk.size < 2 && batches.size() > 0) {
                val mergedStart = max(0, idx - batchSize)
                val merged = pts.subList(mergedStart, end)
                batches.set(batches.size() - 1, buildBatchObject(recordId, merged, userName, schoolId))
                break
            }
            batches.add(buildBatchObject(recordId, chunk, userName, schoolId))
            idx += batchSize
        }

        val manageArr = JsonArray()
        for (origIdx in route.manageOrder) {
            if (origIdx !in route.checkpoints.indices) continue
            val cp = route.checkpoints[origIdx]
            val item = JsonObject()
            item.addProperty("point", String.format(Locale.US, "%.6f,%.6f", cp.lon, cp.lat))
            item.addProperty("marked", "Y")
            item.addProperty("index", origIdx)
            manageArr.add(item)
        }

        val totalT = route.durationS
        val distKm = route.distanceM / 1000.0
        val pace = if (distKm > 0) roundHalfUp((totalT / 60.0) / distKm, 2) else 0.0
        val cadence = pts.last().step * 60.0 / max(1, totalT)
        val extra = """{"shkScore":"0","shkName":"{}","devEnable":"0","rootEnable":"0","emulatorName":""}"""

        val isStd = JsonObject()
        isStd.add("manageList", manageArr)
        isStd.addProperty("recordMileage", String.format(Locale.US, "%.2f", roundHalfUp(distKm, 2)))
        isStd.addProperty("recodeCadence", cadence.roundToInt().toString())
        isStd.addProperty("recodePace", String.format(Locale.US, "%.2f", pace))
        isStd.addProperty("deviceName", deviceName)
        isStd.addProperty("sysEdition", "Android_$cleanSys")
        isStd.addProperty("appEdition", appVersion)
        isStd.addProperty("raIsStartPoint", "Y")
        isStd.addProperty("raIsEndPoint", "Y")
        isStd.addProperty("raRunArea", raRunArea)
        isStd.addProperty("recodeDislikes", manageArr.size().toString())
        isStd.addProperty("raId", raId)
        isStd.addProperty("raType", raType)
        isStd.addProperty("id", recordId)
        isStd.addProperty("duration", totalT.toString())
        isStd.addProperty("recordStartTime", startStr)
        isStd.addProperty("remake", "0|{}")
        isStd.addProperty("extra", extra)

        val finish = isStd.deepCopy()
        finish.addProperty("recordEndTime", endStr)

        val startPay = JsonObject()
        startPay.addProperty("raId", raId)
        startPay.addProperty("raRunArea", raRunArea)
        startPay.addProperty("raType", raType)

        val headers = JsonObject()
        headers.addProperty("deviceName", deviceName)
        headers.addProperty("version", appVersion)
        headers.addProperty("sysVersion", cleanSys)
        headers.addProperty("platform", "android")
        headers.addProperty("utc", endEpoch.toString())

        val bundle = JsonObject()
        bundle.add("headers", headers)
        bundle.add("start_payload", startPay)
        bundle.add("batches", batches)
        bundle.add("is_standard_payload", isStd)
        bundle.add("finish_payload", finish)
        return bundle
    }

    fun syncRecordId(bundle: JsonObject, recordId: String) {
        val batches = bundle.optArray("batches")
        if (batches != null) {
            for (i in 0 until batches.size()) {
                batches.get(i).takeIf { it.isJsonObject }?.asJsonObject?.addProperty("crsRunRecordId", recordId)
            }
        }
        bundle.optObject("is_standard_payload")?.addProperty("id", recordId)
        bundle.optObject("finish_payload")?.addProperty("id", recordId)
    }

    fun resliceBatches(
        bundle: JsonObject,
        newBatchSize: Int,
        recordId: String,
        userName: String,
        schoolId: String,
    ) {
        if (newBatchSize < 2) return
        val oldBatches = bundle.optArray("batches") ?: return
        val flatCards = ArrayList<JsonObject>()
        for (i in 0 until oldBatches.size()) {
            val cards = oldBatches.get(i).takeIf { it.isJsonObject }?.asJsonObject?.optArray("cardPointList") ?: continue
            for (j in 0 until cards.size()) {
                cards.get(j).takeIf { it.isJsonObject }?.asJsonObject?.let { flatCards.add(it.deepCopy()) }
            }
        }
        if (flatCards.size < 2) return

        val rebuilt = JsonArray()
        var idx = 0
        while (idx < flatCards.size) {
            val end = minOf(flatCards.size, idx + newBatchSize)
            val slice = if (end - idx < 2 && rebuilt.size() > 0) {
                val mergedStart = max(0, idx - newBatchSize)
                val arr = JsonArray()
                for (k in mergedStart until end) arr.add(flatCards[k])
                rebuilt.set(rebuilt.size() - 1, buildBatchFromCards(recordId, arr, userName, schoolId))
                break
            } else {
                val arr = JsonArray()
                for (k in idx until end) arr.add(flatCards[k])
                arr
            }
            rebuilt.add(buildBatchFromCards(recordId, slice, userName, schoolId))
            idx += newBatchSize
        }
        bundle.add("batches", rebuilt)
    }

    fun reanchor(bundle: JsonObject, targetStartEpoch: Long, serverStartStr: String? = null): Long {
        val fin = bundle.optObject("finish_payload") ?: return 0L
        val std = bundle.optObject("is_standard_payload")
        val origStartStr = fin.optString("recordStartTime")
        if (origStartStr.isBlank()) return 0L
        val origStart = parseEpochCn(origStartStr)
        val dur = fin.optLong("duration") ?: 1L
        val origEndStr = fin.optString("recordEndTime")
        var origEnd = if (origEndStr.isNotBlank()) {
            runCatching { parseEpochCn(origEndStr) }.getOrDefault(origStart + max(1L, dur))
        } else {
            origStart + max(1L, dur)
        }
        if (origEnd <= origStart) {
            origEnd = origStart + max(1L, dur)
        }
        val delta = targetStartEpoch - origStart
        if (delta != 0L) {
            val batches = bundle.optArray("batches")
            if (batches != null) {
                for (bi in 0 until batches.size()) {
                    val cards = batches.get(bi).takeIf { it.isJsonObject }?.asJsonObject?.optArray("cardPointList") ?: continue
                    for (pi in 0 until cards.size()) {
                        val pt = cards.get(pi).takeIf { it.isJsonObject }?.asJsonObject ?: continue
                        val oldTs = pt.optLong("ts") ?: continue
                        pt.addProperty("ts", (oldTs + delta).toString())
                    }
                }
            }
        }
        val newEndEpoch = origEnd + delta
        val newStartStr = serverStartStr?.takeIf { it.isNotBlank() } ?: formatEpochCn(targetStartEpoch)
        val newEndStr = formatEpochCn(newEndEpoch)
        std?.addProperty("recordStartTime", newStartStr)
        fin.addProperty("recordStartTime", newStartStr)
        fin.addProperty("recordEndTime", newEndStr)
        bundle.optObject("headers")?.addProperty("utc", newEndEpoch.toString())
        return delta
    }
}
