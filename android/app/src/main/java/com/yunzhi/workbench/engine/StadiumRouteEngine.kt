package com.yunzhi.workbench.engine

import com.yunzhi.workbench.protocol.SessionBundleBuilder
import java.math.BigDecimal
import java.math.RoundingMode
import java.util.Locale
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.floor
import kotlin.math.hypot
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.roundToInt
import kotlin.math.roundToLong
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.random.Random

enum class DeviceProfile(
    val id: String,
    val gpsSigmaM: Double,
    val gpsTauM: Double,
    val whiteSigmaM: Double,
    val alphaKf: Double,
    val betaKf: Double,
    val uiRateLo: Double,
    val uiRateHi: Double,
) {
    HONOR_KIRIN("honor_kirin", 0.72, 17.0, 0.065, 0.50, 0.19, 0.985, 0.995),
    XIAOMI_SNAPDRAGON("xiaomi_snapdragon", 0.58, 15.0, 0.055, 0.54, 0.21, 0.988, 0.997),
    HUAWEI_HARMONY("huawei_harmony", 0.66, 20.0, 0.058, 0.46, 0.17, 0.986, 0.995),
    BBK_DIMENSITY("bbk_dimensity", 0.80, 18.5, 0.075, 0.52, 0.20, 0.983, 0.994),
    ;

    companion object {
        fun forModel(deviceName: String): DeviceProfile {
            return when {
                deviceName.contains("Xiaomi", ignoreCase = true) ||
                    deviceName.contains("Redmi", ignoreCase = true) -> XIAOMI_SNAPDRAGON
                deviceName.contains("HUAWEI", ignoreCase = true) -> HUAWEI_HARMONY
                deviceName.contains("vivo", ignoreCase = true) ||
                    deviceName.contains("OPPO", ignoreCase = true) -> BBK_DIMENSITY
                else -> HONOR_KIRIN
            }
        }
    }
}

data class DeviceModelPreset(
    val id: String,
    val brand: String,
    val sysVersion: String,
    val profile: DeviceProfile,
)

enum class LaneMode(val id: String, val label: String) {
    BALANCED("balanced", "均衡漫游"),
    INNER("inner", "内道紧凑"),
    OUTER("outer", "外圈宽幅"),
    WIDE("wide", "全场大环"),
}

data class LonLat(val lon: Double, val lat: Double)

data class TrackPoint(
    val lat: Double,
    val lng: Double,
    val distF32: Float,
    val runTimeS: Int,
    val epochS: Long,
    val step: Int,
    val pace: Double,
    val speedStr: String,
    val cadence: Double,
    val isFence: String,
)

data class RunParams(
    val distanceM: Double = 2000.0,
    val paceMinKm: Double = 6.2,
    val cadenceSpm: Double = 150.0,
    val paceJitter: Double = 0.08,
    val cadenceJitter: Double = 0.06,
    val sampleSeconds: Int = 2,
    val pauseProb: Double = 0.42,
    val raType: String = "T3",
    val selectCheckpoints: Int = 5,
    val cardRangeM: Double = 20.0,
    val laneMode: LaneMode = LaneMode.BALANCED,
    val strictNoGrass: Boolean = false,
    val wander: Double = 0.65,
    val deviceProfile: DeviceProfile = DeviceProfile.HONOR_KIRIN,
    val seed: Int = 20261126,
    val minDistanceKm: Double = 2.0,
    val fence: List<LonLat> = emptyList(),
    val checkpoints: List<LonLat> = emptyList(),
)

data class RouteDiagnostics(
    val tier1Passed: Boolean,
    val f32ExactRatio: Double,
    val speedLatticeRatio: Double,
    val speedStd: Double,
    val wallSpanS: Long,
    val wallCausalityOk: Boolean,
    val inSchoolWindow: Boolean,
    val tier2Passed: Boolean,
    val deepInfieldHits: Int,
    val infieldHits: Int,
    val maxSpeedMps: Double,
    val p99LatAccel: Double,
    val minStrideM: Double,
    val maxStrideM: Double,
    val ccwOk: Boolean,
    val walkFraction: Double,
    val insideFenceRatio: Double,
    val checkpointsHitAll: Boolean,
    val orderOk: Boolean,
)

data class GeneratedRoute(
    val points: List<TrackPoint>,
    val fence: List<LonLat>,
    val checkpoints: List<LonLat>,
    val cardRangeM: Double,
    val manageOrder: List<Int>,
    val distanceM: Double,
    val pace: Double,
    val cadence: Double,
    val durationS: Int,
    val totalSteps: Int,
    val startEpochS: Long,
    val endEpochS: Long,
    val pauseSeconds: Int,
    val seed: Int,
    val diagnostics: RouteDiagnostics,
)

/**
 * Full Kotlin port of the HFUT 400m standard stadium v4 trajectory synthesis engine
 * (`src/yunzhi_workbench/core/route.py`) with dual-clock realism, outer-lane curvature scaling,
 * pause collision halving, segment-distance checkpoint detection, and real Tier 1/2 diagnostics.
 */
object StadiumRouteEngine {
    const val EARTH_R_EQUATOR_M = 6378137.0
    const val M_PER_DEG = PI * EARTH_R_EQUATOR_M / 180.0
    const val AMAP_EARTH_R = 6376800.0
    const val HFUT_STADIUM_LON0 = 117.206314
    const val HFUT_STADIUM_LAT0 = 31.773920
    const val STRAIGHT_M = 84.39
    const val R_INNER_M = 36.50
    const val THETA_RAD = 0.000387
    const val DEFAULT_MODEL = "HONOR(XXX-AN10)"

    val DEVICE_MODELS = listOf(
        DeviceModelPreset("HONOR(XXX-AN10)", "HONOR", "17", DeviceProfile.HONOR_KIRIN),
        DeviceModelPreset("Xiaomi(2211133C)", "Xiaomi 13", "14", DeviceProfile.XIAOMI_SNAPDRAGON),
        DeviceModelPreset("HUAWEI(ALN-AL00)", "HUAWEI", "12", DeviceProfile.HUAWEI_HARMONY),
        DeviceModelPreset("OPPO(PGEM10)", "OPPO", "14", DeviceProfile.BBK_DIMENSITY),
        DeviceModelPreset("vivo(V2324A)", "vivo", "14", DeviceProfile.BBK_DIMENSITY),
        DeviceModelPreset("Redmi(23117RK66C)", "Redmi", "14", DeviceProfile.XIAOMI_SNAPDRAGON),
    )

    val HFUT_FENCE = listOf(
        LonLat(117.206886, 31.7745), LonLat(117.206886, 31.774373), LonLat(117.206887, 31.774274),
        LonLat(117.206887, 31.774155), LonLat(117.206882, 31.774023), LonLat(117.206898, 31.773946),
        LonLat(117.206898, 31.773836), LonLat(117.206895, 31.773638), LonLat(117.2069, 31.773369),
        LonLat(117.206858, 31.773256), LonLat(117.206795, 31.773102), LonLat(117.206677, 31.773054),
        LonLat(117.206516, 31.773026), LonLat(117.206403, 31.773026), LonLat(117.20621, 31.773054),
        LonLat(117.206033, 31.773113), LonLat(117.205876, 31.773196), LonLat(117.205823, 31.773501),
        LonLat(117.205822, 31.773709), LonLat(117.20582, 31.773938), LonLat(117.205825, 31.77412),
        LonLat(117.205825, 31.774334), LonLat(117.205858, 31.77454), LonLat(117.205986, 31.77465),
        LonLat(117.206129, 31.774724), LonLat(117.206234, 31.774747), LonLat(117.206331, 31.774744),
        LonLat(117.206452, 31.774755), LonLat(117.206539, 31.774737), LonLat(117.206636, 31.77471),
        LonLat(117.206711, 31.774678), LonLat(117.206812, 31.774654),
    )

    val HFUT_CHECKPOINTS = listOf(
        LonLat(117.205977, 31.774414), LonLat(117.205982, 31.773944), LonLat(117.205992, 31.773411),
        LonLat(117.206644, 31.773429), LonLat(117.206636, 31.773926), LonLat(117.206652, 31.774397),
    )

    val VALID_SPEED_LATTICE: Set<String> by lazy {
        val set = HashSet<String>(900)
        for (k in 25..950) {
            val vq = k / 100.0
            val p = floor((1000.0 / (60.0 * vq)) * 100.0 + 1e-9) / 100.0
            set.add(String.format(Locale.US, "%.2f", p))
        }
        set
    }

    val defaultManifold: StadiumManifold by lazy {
        StadiumManifold(
            lon0 = HFUT_STADIUM_LON0,
            lat0 = HFUT_STADIUM_LAT0,
            thetaRad = THETA_RAD,
            straightM = STRAIGHT_M,
            rInnerM = R_INNER_M,
        )
    }

    private val defaultBoundsXy: List<Pair<Double, Double>> by lazy {
        HFUT_FENCE.map { defaultManifold.proj(it) }
    }

    fun amapDistF32(a: LonLat, b: LonLat): Float {
        val lon1 = Math.toRadians(a.lon)
        val lat1 = Math.toRadians(a.lat)
        val lon2 = Math.toRadians(b.lon)
        val lat2 = Math.toRadians(b.lat)
        val dlon = lon2 - lon1
        val dlat = lat2 - lat1
        val h = sin(dlat * 0.5).pow(2) + cos(lat1) * cos(lat2) * sin(dlon * 0.5).pow(2)
        val d = 2.0 * AMAP_EARTH_R * asin(min(1.0, sqrt(max(0.0, h))))
        return d.toFloat()
    }

    fun distM(a: LonLat, b: LonLat): Double {
        val dlat = (b.lat - a.lat) * M_PER_DEG
        val dlon = (b.lon - a.lon) * M_PER_DEG * cos(Math.toRadians((a.lat + b.lat) * 0.5))
        return hypot(dlon, dlat)
    }

    fun segDistXy(px: Double, py: Double, ax: Double, ay: Double, bx: Double, by: Double): Triple<Double, Double, Double> {
        val vx = bx - ax
        val vy = by - ay
        val denom = vx * vx + vy * vy
        val t = if (denom <= 1e-18) 0.0 else max(0.0, min(1.0, ((px - ax) * vx + (py - ay) * vy) / denom))
        val qx = ax + vx * t
        val qy = ay + vy * t
        return Triple(hypot(px - qx, py - qy), qx, qy)
    }

    fun segDistM(cp: LonLat, a: LonLat, b: LonLat): Double {
        val cosLat = cos(Math.toRadians((a.lat + b.lat + cp.lat) / 3.0))
        val ax = (a.lon - cp.lon) * M_PER_DEG * cosLat
        val ay = (a.lat - cp.lat) * M_PER_DEG
        val bx = (b.lon - cp.lon) * M_PER_DEG * cosLat
        val by = (b.lat - cp.lat) * M_PER_DEG
        return segDistXy(0.0, 0.0, ax, ay, bx, by).first
    }

    fun speedMpsToPaceStr(vMps: Double): Pair<String, Double> {
        val vHund = max(35, min(850, (vMps * 100.0).roundToInt()))
        val vq = vHund / 100.0
        val paceTrunc = floor((1000.0 / (60.0 * vq)) * 100.0 + 1e-9) / 100.0
        return String.format(Locale.US, "%.2f", paceTrunc) to paceTrunc
    }

    fun pointInPolygon(p: LonLat, poly: List<LonLat>): Boolean {
        if (poly.size < 3) return true
        var inside = false
        var j = poly.lastIndex
        for (i in poly.indices) {
            val pi = poly[i]
            val pj = poly[j]
            val intersects = ((pi.lat > p.lat) != (pj.lat > p.lat)) &&
                (p.lon < (pj.lon - pi.lon) * (p.lat - pi.lat) / ((pj.lat - pi.lat) + 1e-18) + pi.lon)
            if (intersects) inside = !inside
            j = i
        }
        return inside
    }

    private fun pointInPolygonXy(px: Double, py: Double, ring: List<Pair<Double, Double>>): Boolean {
        var inside = false
        var j = ring.lastIndex
        for (i in ring.indices) {
            val pi = ring[i]
            val pj = ring[j]
            val intersects = ((pi.second > py) != (pj.second > py)) &&
                (px < (pj.first - pi.first) * (py - pi.second) / ((pj.second - pi.second) + 1e-18) + pi.first)
            if (intersects) inside = !inside
            j = i
        }
        return inside
    }

    /** Matches Python `route.project_inside_polygon_xy`. */
    fun projectInsidePolygonXy(px: Double, py: Double, ringXy: List<Pair<Double, Double>>, marginM: Double = 0.8): Pair<Double, Double> {
        if (ringXy.size < 3) return px to py
        val inside = pointInPolygonXy(px, py, ringXy)
        val n = ringXy.size
        var bestD = Double.MAX_VALUE
        var bestQ = px to py
        for (i in 0 until n) {
            val a = ringXy[i]
            val b = ringXy[(i + 1) % n]
            val (d, qx, qy) = segDistXy(px, py, a.first, a.second, b.first, b.second)
            if (d < bestD) {
                bestD = d
                bestQ = qx to qy
            }
        }
        if (inside && bestD >= marginM) return px to py
        val (qx, qy) = bestQ
        var vx = px - qx
        var vy = py - qy
        var vn = hypot(vx, vy)
        if (vn < 1e-9) {
            val cx = ringXy.sumOf { it.first } / n
            val cy = ringXy.sumOf { it.second } / n
            vx = cx - qx
            vy = cy - qy
            vn = max(1.0, hypot(vx, vy))
        }
        if (!inside) {
            var stepM = max(marginM, 0.5)
            repeat(4) {
                val tx = qx - vx / vn * stepM
                val ty = qy - vy / vn * stepM
                if (pointInPolygonXy(tx, ty, ringXy)) return tx to ty
                stepM *= 0.5
            }
            val cx = ringXy.sumOf { it.first } / n
            val cy = ringXy.sumOf { it.second } / n
            val dx = cx - qx
            val dy = cy - qy
            val dn = max(1.0, hypot(dx, dy))
            for (scale in doubleArrayOf(marginM, marginM * 0.5, 0.2)) {
                val tx = qx + dx / dn * scale
                val ty = qy + dy / dn * scale
                if (pointInPolygonXy(tx, ty, ringXy)) return tx to ty
            }
            return qx to qy
        }
        var stepM = marginM
        repeat(4) {
            val tx = qx + vx / vn * stepM
            val ty = qy + vy / vn * stepM
            if (pointInPolygonXy(tx, ty, ringXy)) return tx to ty
            stepM *= 0.5
        }
        return px to py
    }

    class StadiumManifold(
        val lon0: Double,
        val lat0: Double,
        val thetaRad: Double,
        val straightM: Double = 84.39,
        val rInnerM: Double = 36.50,
    ) {
        val halfS = straightM * 0.5
        val rInfield = rInnerM - 1.7
        private val cosLat = cos(Math.toRadians(lat0))
        private val cosTh = cos(thetaRad)
        private val sinTh = sin(thetaRad)
        val refUv: List<Pair<Double, Double>>
        val refS: DoubleArray
        val lapLen: Double
        val outNormals: List<Pair<Double, Double>>
        val curvatures: DoubleArray

        init {
            val rRef = rInnerM + 0.30
            val nPts = 400
            val perim0 = 2.0 * straightM + 2.0 * PI * rRef
            var pts = List(nPts) { rawOvalUv(perim0 * it / nPts, rRef) }
            repeat(4) {
                pts = List(nPts) { i ->
                    val prev = pts[(i - 1 + nPts) % nPts]
                    val cur = pts[i]
                    val next = pts[(i + 1) % nPts]
                    ((prev.first + 2.0 * cur.first + next.first) * 0.25) to
                        ((prev.second + 2.0 * cur.second + next.second) * 0.25)
                }
            }
            val closed = pts + pts.first()
            refUv = closed
            refS = DoubleArray(closed.size)
            for (i in 1 until closed.size) {
                refS[i] = refS[i - 1] + hypot(
                    closed[i].first - closed[i - 1].first,
                    closed[i].second - closed[i - 1].second,
                )
            }
            lapLen = refS.last()
            val normals = ArrayList<Pair<Double, Double>>(nPts)
            curvatures = DoubleArray(nPts)
            for (i in 0 until nPts) {
                val pPrev = pts[(i - 1 + nPts) % nPts]
                val pCur = pts[i]
                val pNext = pts[(i + 1) % nPts]
                val du = pNext.first - pPrev.first
                val dw = pNext.second - pPrev.second
                val dn = max(1e-9, hypot(du, dw))
                val tu = du / dn
                val tw = dw / dn
                normals.add(tw to -tu)
                val h1 = atan2(pCur.second - pPrev.second, pCur.first - pPrev.first)
                val h2 = atan2(pNext.second - pCur.second, pNext.first - pCur.first)
                val dh = ((h2 - h1 + PI) % (2.0 * PI) + 2.0 * PI) % (2.0 * PI) - PI
                val ds = 0.5 * (
                    hypot(pCur.first - pPrev.first, pCur.second - pPrev.second) +
                        hypot(pNext.first - pCur.first, pNext.second - pCur.second)
                    )
                curvatures[i] = abs(dh) / max(ds, 1e-4)
            }
            outNormals = normals
        }

        private fun rawOvalUv(sIn: Double, r: Double): Pair<Double, Double> {
            val arc = PI * r
            val perim = 2.0 * straightM + 2.0 * arc
            var s = ((sIn % perim) + perim) % perim
            if (s < straightM) return r to (-halfS + s)
            s -= straightM
            if (s < arc) {
                val ang = s / r
                return (r * cos(ang)) to (halfS + r * sin(ang))
            }
            s -= arc
            if (s < straightM) return (-r) to (halfS - s)
            s -= straightM
            val ang = s / r
            return (-r * cos(ang)) to (-halfS - r * sin(ang))
        }

        fun proj(p: LonLat): Pair<Double, Double> =
            ((p.lon - lon0) * M_PER_DEG * cosLat) to ((p.lat - lat0) * M_PER_DEG)

        fun inv(x: Double, y: Double): LonLat =
            LonLat(lon0 + x / (M_PER_DEG * cosLat), lat0 + y / M_PER_DEG)

        fun uvToXy(u: Double, w: Double): Pair<Double, Double> =
            (u * cosTh + w * sinTh) to (-u * sinTh + w * cosTh)

        fun xyToUv(x: Double, y: Double): Pair<Double, Double> =
            (x * cosTh - y * sinTh) to (x * sinTh + y * cosTh)

        fun lonLatToUv(p: LonLat): Pair<Double, Double> {
            val (x, y) = proj(p)
            return xyToUv(x, y)
        }

        fun uvToLonLat(u: Double, w: Double): LonLat {
            val (x, y) = uvToXy(u, w)
            return inv(x, y)
        }

        fun isInInfield(p: LonLat): Boolean {
            val (u, w) = lonLatToUv(p)
            return if (abs(w) <= halfS) abs(u) < rInfield else hypot(u, abs(w) - halfS) < rInfield
        }

        fun isInDeepInfield(p: LonLat, marginM: Double = 12.0): Boolean {
            val rCore = max(8.0, rInnerM - marginM)
            val (u, w) = lonLatToUv(p)
            return if (abs(w) <= halfS) abs(u) < rCore else hypot(u, abs(w) - halfS) < rCore
        }

        fun segmentHitsInfield(a: LonLat, b: LonLat, steps: Int = 8): Boolean {
            for (k in 0..steps) {
                val f = k.toDouble() / steps
                if (isInInfield(LonLat(a.lon + (b.lon - a.lon) * f, a.lat + (b.lat - a.lat) * f))) {
                    return true
                }
            }
            return false
        }

        fun segmentHitsDeepInfield(a: LonLat, b: LonLat, marginM: Double = 12.0, steps: Int = 8): Boolean {
            for (k in 0..steps) {
                val f = k.toDouble() / steps
                if (isInDeepInfield(LonLat(a.lon + (b.lon - a.lon) * f, a.lat + (b.lat - a.lat) * f), marginM)) {
                    return true
                }
            }
            return false
        }

        fun query(phaseS: Double, outwardOffsetM: Double): DoubleArray {
            val nPts = outNormals.size
            val sMod = ((phaseS % lapLen) + lapLen) % lapLen
            var lo = 1
            var hi = refS.size - 1
            while (lo < hi) {
                val mid = (lo + hi) ushr 1
                if (refS[mid] < sMod) lo = mid + 1 else hi = mid
            }
            val j = lo
            val den = refS[j] - refS[j - 1]
            val f = if (den <= 1e-12) 0.0 else (sMod - refS[j - 1]) / den
            val i0 = (j - 1) % nPts
            val i1 = j % nPts
            val u0 = refUv[i0].first * (1.0 - f) + refUv[i1].first * f
            val w0 = refUv[i0].second * (1.0 - f) + refUv[i1].second * f
            var nu = outNormals[i0].first * (1.0 - f) + outNormals[i1].first * f
            var nw = outNormals[i0].second * (1.0 - f) + outNormals[i1].second * f
            val nn = max(1e-9, hypot(nu, nw))
            nu /= nn
            nw /= nn
            val kap = curvatures[i0] * (1.0 - f) + curvatures[i1] * f
            val kapEff = kap / max(0.7, 1.0 + kap * outwardOffsetM)
            return doubleArrayOf(u0 + nu * outwardOffsetM, w0 + nw * outwardOffsetM, kapEff)
        }
    }

    private class GaussRandom(seed: Long) {
        val rng = Random(seed)
        private var spare: Double? = null

        fun uniform(lo: Double = 0.0, hi: Double = 1.0): Double = lo + rng.nextDouble() * (hi - lo)

        fun gauss(mean: Double = 0.0, std: Double = 1.0): Double {
            spare?.let {
                spare = null
                return mean + std * it
            }
            var u: Double
            var v: Double
            var s: Double
            do {
                u = rng.nextDouble() * 2.0 - 1.0
                v = rng.nextDouble() * 2.0 - 1.0
                s = u * u + v * v
            } while (s >= 1.0 || s == 0.0)
            val mul = sqrt(-2.0 * ln(s) / s)
            spare = v * mul
            return mean + std * (u * mul)
        }

        fun triangular(loIn: Double, hiIn: Double, modeIn: Double): Double {
            if (hiIn <= loIn) return loIn
            val mode = modeIn.coerceIn(loIn, hiIn)
            val u = rng.nextDouble()
            val c = (mode - loIn) / (hiIn - loIn)
            return if (u < c) loIn + sqrt(u * (hiIn - loIn) * (mode - loIn))
            else hiIn - sqrt((1.0 - u) * (hiIn - loIn) * (hiIn - mode))
        }
    }

    private fun sampleMsClockSteps(rng: GaussRandom, count: Int, baseDt: Int): DoubleArray {
        if (baseDt != 2) return DoubleArray(count) { baseDt * 1000.0 }
        val out = DoubleArray(count)
        var carry = 0.0
        val glitchProb = if (rng.uniform() < 0.25) 0.006 else 0.0
        val glitchChoices = doubleArrayOf(1000.0, 3000.0, 4000.0)
        for (i in 0 until count) {
            val u = rng.uniform()
            val step = if (glitchProb > 0.0 && u < glitchProb) {
                glitchChoices[rng.rng.nextInt(glitchChoices.size)] + rng.gauss(0.0, 12.0)
            } else {
                val s = 2000.0 - 0.65 * carry + rng.gauss(0.0, 5.5)
                carry += s - 2000.0
                s
            }
            out[i] = max(900.0, step)
        }
        return out
    }

    private data class GaitPlan(
        val vRun: Double,
        val vWalk: Double,
        val cadRunBase: Double,
        val cadWalkBase: Double,
        val walkWindows: List<Pair<Double, Double>>,
    )

    private fun buildGaitPlan(
        rng: GaussRandom,
        targetM: Double,
        p0: Double,
        cadenceHint: Double,
        cadScale: Double = 1.0,
    ): GaitPlan {
        val vTarget = 1000.0 / (p0 * 60.0)
        val pureRun = (p0 <= 5.0) || (p0 <= 5.95 && rng.uniform() < 0.14) || (p0 <= 6.25 && rng.uniform() < 0.10)
        val vRun: Double
        val vWalk: Double
        val walkWindows = ArrayList<Pair<Double, Double>>()
        if (pureRun) {
            val cap = max(3.78, vTarget * 1.12)
            vRun = max(2.55, min(cap, vTarget * rng.uniform(0.99, 1.02)))
            vWalk = rng.uniform(1.42, 1.64)
        } else {
            val vRunCap = if (p0 <= 5.3) max(3.75, vTarget * 1.10) else 3.62
            vRun = when {
                p0 < 6.0 -> max(min(vRunCap, vTarget * rng.uniform(1.07, 1.18)), min(3.35, vTarget + 0.20))
                p0 < 6.5 -> max(min(vRunCap, vTarget * rng.uniform(1.11, 1.24)), min(3.38, vTarget + 0.26))
                else -> max(min(3.60, vTarget * rng.uniform(1.20, 1.36)), min(3.36, vTarget + 0.32))
            }
            vWalk = rng.uniform(1.40, 1.62)
            val denom = (1.0 / vWalk) - (1.0 / vRun)
            val frac = max(0.03, min(0.58, ((1.0 / vTarget) - (1.0 / vRun)) / max(denom, 1e-6)))
            val walkM = targetM * frac
            val nBouts = when {
                walkM < 85.0 -> 1
                walkM < 230.0 || p0 >= 6.7 -> if (rng.uniform() < 0.70) 2 else 3
                else -> if (rng.uniform() < 0.58) 3 else 2
            }
            if (nBouts == 1) {
                val s0 = targetM * rng.uniform(0.28, max(0.32, 0.90 - frac))
                walkWindows.add(s0 to min(targetM - 16.0, s0 + walkM))
            } else if (nBouts == 2) {
                val r1 = rng.uniform(0.38, 0.62)
                val w1 = walkM * r1
                val w2 = walkM * (1.0 - r1)
                val s1 = targetM * rng.uniform(0.20, 0.42)
                val s2 = max(s1 + w1 + 160.0, targetM * rng.uniform(0.60, max(0.64, 0.93 - w2 / targetM)))
                walkWindows.add(s1 to min(targetM * 0.62, s1 + w1))
                walkWindows.add(s2 to min(targetM - 14.0, s2 + w2))
            } else {
                val r1 = rng.uniform(0.26, 0.38)
                val r2 = rng.uniform(0.28, 0.38)
                val w1 = walkM * r1
                val w2 = walkM * r2
                val w3 = walkM * (1.0 - r1 - r2)
                val s1 = targetM * rng.uniform(0.16, 0.28)
                val s2 = max(s1 + w1 + 120.0, targetM * rng.uniform(0.45, 0.56))
                val s3 = max(s2 + w2 + 120.0, targetM * rng.uniform(0.74, max(0.78, 0.94 - w3 / targetM)))
                walkWindows.add(s1 to min(targetM * 0.42, s1 + w1))
                walkWindows.add(s2 to min(targetM * 0.72, s2 + w2))
                walkWindows.add(s3 to min(targetM - 12.0, s3 + w3))
            }
        }
        val cadDelta = max(-22.0, min(25.0, cadenceHint - 150.0))
        val cadRunBase = max(142.0, min(195.0, 169.6 + cadDelta + 4.5 * (vRun - 3.25) + rng.gauss(0.0, 4.8 * cadScale)))
        val cadWalkBase = max(96.0, min(132.0, 112.5 + 0.35 * cadDelta + 11.0 * (vWalk - 1.50) + rng.gauss(0.0, 4.5 * cadScale)))
        return GaitPlan(vRun, vWalk, cadRunBase, cadWalkBase, walkWindows)
    }

    private fun gaitBlendAtDist(sM: Double, windows: List<Pair<Double, Double>>, rampM: Double = 18.0): Double {
        var blend = 1.0
        for ((a, b) in windows) {
            if (b <= a) continue
            val hr = min(0.5 * rampM, 0.49 * (b - a))
            if (hr <= 1e-6) {
                if (sM in a..b) return 0.0
                continue
            }
            if (sM <= a - hr || sM >= b + hr) continue
            if (sM in (a + hr)..(b - hr)) return 0.0
            val w = if (sM < a + hr) {
                val u = (sM - (a - hr)) / (2.0 * hr)
                0.5 * (1.0 + cos(PI * u))
            } else {
                val u = (sM - (b - hr)) / (2.0 * hr)
                0.5 * (1.0 - cos(PI * u))
            }
            blend = min(blend, w)
        }
        return max(0.0, min(1.0, blend))
    }

    private fun minSegDistToPoint(pts: List<TrackPoint>, cp: LonLat): Double {
        var best = Double.MAX_VALUE
        for (i in pts.indices) {
            val cur = LonLat(pts[i].lng, pts[i].lat)
            best = min(best, distM(cur, cp))
            if (i > 0) {
                val prev = LonLat(pts[i - 1].lng, pts[i - 1].lat)
                best = min(best, segDistM(cp, prev, cur))
            }
        }
        return best
    }

    private fun computeCheckpointHitOrder(pts: List<TrackPoint>, cps: List<LonLat>, rangeM: Double): List<Int> {
        if (cps.isEmpty()) return emptyList()
        val firstHit = IntArray(cps.size) { Int.MAX_VALUE }
        for (i in pts.indices) {
            val cur = LonLat(pts[i].lng, pts[i].lat)
            val prev = if (i > 0) LonLat(pts[i - 1].lng, pts[i - 1].lat) else null
            for (c in cps.indices) {
                if (firstHit[c] != Int.MAX_VALUE) continue
                val d = distM(cur, cps[c])
                val segHit = prev != null && segDistM(cps[c], prev, cur) <= rangeM + 0.05
                if (d <= rangeM + 0.05 || segHit) {
                    firstHit[c] = i
                }
            }
        }
        return cps.indices.sortedWith(compareBy({ firstHit[it] }, { it }))
    }

    private fun fitManifoldOrDefault(fence: List<LonLat>, cps: List<LonLat>): Pair<StadiumManifold, List<Pair<Double, Double>>> {
        if (fence === HFUT_FENCE || fence.isEmpty()) {
            return defaultManifold to defaultBoundsXy
        }
        // Derive centroid & approximate orientation for custom task polygons
        val lon0 = fence.sumOf { it.lon } / fence.size
        val lat0 = fence.sumOf { it.lat } / fence.size
        val cosLat = cos(Math.toRadians(lat0))
        val xs = fence.map { (it.lon - lon0) * M_PER_DEG * cosLat }
        val ys = fence.map { (it.lat - lat0) * M_PER_DEG }
        val spanX = (xs.maxOrNull() ?: 90.0) - (xs.minOrNull() ?: -90.0)
        val spanY = (ys.maxOrNull() ?: 160.0) - (ys.minOrNull() ?: -160.0)
        val theta = if (cps === HFUT_CHECKPOINTS || abs(lon0 - HFUT_STADIUM_LON0) < 0.001 && abs(lat0 - HFUT_STADIUM_LAT0) < 0.001) {
            THETA_RAD
        } else if (spanX > spanY) {
            PI * 0.5
        } else {
            0.0
        }
        val m = if (abs(lon0 - HFUT_STADIUM_LON0) < 0.001 && abs(lat0 - HFUT_STADIUM_LAT0) < 0.001) {
            defaultManifold
        } else {
            StadiumManifold(lon0, lat0, theta, STRAIGHT_M, R_INNER_M)
        }
        return m to fence.map { m.proj(it) }
    }

    private fun computePercentile(sorted: List<Double>, q: Double): Double {
        if (sorted.isEmpty()) return 0.0
        val idx = ((sorted.size - 1) * q).roundToInt().coerceIn(0, sorted.lastIndex)
        return sorted[idx]
    }

    private fun isCounterClockwise(pts: List<TrackPoint>, manifold: StadiumManifold): Boolean {
        if (pts.size < 10) return true
        var signedArea = 0.0
        val uws = pts.map { manifold.lonLatToUv(LonLat(it.lng, it.lat)) }
        for (i in 1 until uws.size) {
            signedArea += uws[i - 1].first * uws[i].second - uws[i].first * uws[i - 1].second
        }
        return signedArea > 0.0
    }

    private fun roundHalfUp(v: Double, scale: Int): Double {
        if (!v.isFinite()) return 0.0
        return BigDecimal.valueOf(v).setScale(scale, RoundingMode.HALF_UP).toDouble()
    }

    fun generate(
        params: RunParams,
        startEpochS: Long = System.currentTimeMillis() / 1000L,
        isCancelled: () -> Boolean = { false },
    ): GeneratedRoute {
        val fence = if (params.fence.size >= 3) params.fence else HFUT_FENCE
        val allCheckpoints = if (params.checkpoints.isNotEmpty()) params.checkpoints else HFUT_CHECKPOINTS
        val targetF32 = max(400.0, params.distanceM).toFloat()
        val targetM = targetF32.toDouble()
        val jitterRng = Random(params.seed.toLong() xor 0x5A17C3E1L)
        val rawPace = if (params.paceMinKm.isFinite()) params.paceMinKm else 6.2
        val rawCad = if (params.cadenceSpm.isFinite()) params.cadenceSpm else 150.0
        val pj = if (params.paceJitter.isFinite()) params.paceJitter.coerceIn(0.0, 0.25) else 0.08
        val p0 = if (pj > 0.0) {
            val factor = 1.0 + (jitterRng.nextDouble() * 2.0 - 1.0) * pj
            (rawPace * factor).coerceIn(4.3, 8.9)
        } else {
            rawPace.coerceIn(4.3, 8.9)
        }
        val cj = if (params.cadenceJitter.isFinite()) params.cadenceJitter.coerceIn(0.0, 0.25) else 0.06
        val cadenceEff = rawCad.coerceIn(125.0, 190.0)
        // Single-source cadence jitter via buildGaitPlan Gaussian scale (matches Python route.py:975)
        val cadScale = if (cj > 0.0) (cj / 0.06).coerceIn(0.25, 2.0) else 0.0
        val dtBase = if (params.sampleSeconds in 1..3) params.sampleSeconds else 2
        val orderedCp = params.raType == "T4"
        val isFreeRun = params.raType == "T1" || (params.selectCheckpoints == 0 && !orderedCp)

        val baseRng = Random(params.seed.toLong())
        val activeIndices: List<Int> = when {
            isFreeRun -> emptyList()
            orderedCp -> allCheckpoints.indices.toList()
            params.selectCheckpoints in 1 until allCheckpoints.size ->
                allCheckpoints.indices.shuffled(baseRng).take(params.selectCheckpoints).sorted()
            else -> allCheckpoints.indices.toList()
        }
        val activeCps = activeIndices.map { allCheckpoints[it] }
        val dev = params.deviceProfile
        val (manifold, boundsXy) = fitManifoldOrDefault(fence, allCheckpoints)
        val lapLen = manifold.lapLen
        val wanderVal = max(0.0, min(1.2, params.wander))
        val maxTries = 20

        var lastDiagSummary = ""
        for (attempt in 0 until maxTries) {
            if (isCancelled()) throw InterruptedException("轨迹合成已取消")
            val arng = GaussRandom(((params.seed + attempt * 1_000_003) and 0x7FFFFFFF).toLong())
            val gait = buildGaitPlan(arng, targetM, p0, cadenceEff, cadScale)
            val tOffsetOptions = intArrayOf(4, 6, 6, 8, 8, 10)
            val tOffset = tOffsetOptions[arng.rng.nextInt(tOffsetOptions.size)]
            val vInit = arng.uniform(1.85, min(2.95, gait.vRun))
            val mile0 = (vInit * tOffset * arng.uniform(0.82, 1.04)).toFloat()
            val laneHiCap = max(3.0, params.cardRangeM - 3.2)

            var sPhase = if (orderedCp && activeCps.isNotEmpty()) {
                val (u0, w0) = manifold.lonLatToUv(activeCps[0])
                val ang0 = atan2(w0, u0)
                var bestS = 0.0
                var bestDa = 1e9
                for (kk in 0 until 200) {
                    val sk = lapLen * kk / 200.0
                    val q = manifold.query(sk, 1.0)
                    val da = abs(((atan2(q[1], q[0]) - ang0 + PI) % (2.0 * PI) + 2.0 * PI) % (2.0 * PI) - PI)
                    if (da < bestDa) {
                        bestDa = da
                        bestS = sk
                    }
                }
                ((bestS - arng.uniform(8.0, 22.0)) % lapLen + lapLen) % lapLen
            } else {
                val hot = doubleArrayOf(
                    arng.gauss(0.0, 14.0),
                    arng.gauss(lapLen * 0.28, 16.0),
                    arng.gauss(lapLen * 0.62, 18.0),
                    arng.gauss(lapLen * 0.88, 15.0),
                    arng.uniform(0.0, lapLen),
                )
                ((hot[arng.rng.nextInt(hot.size)] % lapLen) + lapLen) % lapLen
            }

            val baseLane: Double
            val lapSigma: Double
            val laneLo: Double
            val laneHi: Double
            when (params.laneMode) {
                LaneMode.INNER -> {
                    baseLane = arng.triangular(0.18, min(2.5, laneHiCap), 0.65)
                    lapSigma = 0.55 * max(0.30, wanderVal)
                    laneLo = 0.20
                    laneHi = min(5.8, laneHiCap)
                }
                LaneMode.OUTER -> {
                    baseLane = arng.triangular(3.6, min(8.6, max(4.5, laneHiCap)), 5.8)
                    lapSigma = 1.15 * max(0.35, wanderVal)
                    laneLo = 2.8
                    laneHi = min(9.8, max(5.0, laneHiCap))
                }
                LaneMode.WIDE -> {
                    baseLane = arng.uniform(0.35, min(9.2, max(4.0, laneHiCap)))
                    lapSigma = 1.75 * max(0.35, wanderVal)
                    laneLo = 0.25
                    laneHi = min(10.8, max(5.0, laneHiCap))
                }
                LaneMode.BALANCED -> {
                    baseLane = if (arng.uniform() < 0.76) {
                        arng.triangular(-0.15, min(1.85, laneHiCap), 0.32)
                    } else {
                        arng.triangular(0.45, min(3.6, laneHiCap), 1.20)
                    }
                    lapSigma = 0.62 * max(0.30, wanderVal)
                    laneLo = if (params.strictNoGrass) 0.15 else -0.35
                    laneHi = min(5.6, laneHiCap)
                }
            }

            val nLapBuf = max(24, (targetM / lapLen).toInt() + 10)
            val lapShifts = DoubleArray(nLapBuf) { max(laneLo, min(laneHi, baseLane + arng.gauss(0.0, lapSigma))) }
            val lapChangeFracs = DoubleArray(nLapBuf) { arng.uniform(0.15, 0.78) }
            val lapTransW = DoubleArray(nLapBuf) { arng.uniform(0.08, 0.16) }

            val effTailM = if (wanderVal > 0.1 && arng.uniform() < 0.42) arng.uniform(18.0, 32.0) else 0.0
            val autoExitOff = if (params.strictNoGrass || arng.uniform() < 0.68) {
                arng.uniform(1.0, 3.6)
            } else {
                arng.uniform(-1.6, -0.5)
            }
            val passingBumps = ArrayList<Triple<Double, Double, Double>>()
            if (wanderVal > 0.05) {
                val nBumps = max(1, ((targetM / 650.0) * (0.5 + 0.8 * wanderVal)).roundToInt())
                repeat(nBumps) {
                    val sign = if (arng.uniform() < 0.5) -1.0 else 1.0
                    passingBumps.add(
                        Triple(
                            arng.uniform(65.0, max(85.0, targetM - 65.0)),
                            arng.uniform(22.0, 36.0),
                            sign * arng.uniform(0.42, 1.05) * wanderVal,
                        ),
                    )
                }
            }
            val bendCutN = arng.uniform(0.25, 1.00) * max(0.5, wanderVal)

            val nStepBuf = max(1600, kotlin.math.ceil(targetM / max(0.5, 0.70 * dtBase)).toInt() + 250)
            val dtMsSeq = sampleMsClockSteps(arng, nStepBuf, dtBase)
            val hasPause = params.pauseProb > 0.0 && arng.uniform() < params.pauseProb
            val pauseAtMile = if (hasPause) targetM * arng.uniform(0.32, 0.78) else 1e12
            val pauseDurationS = if (hasPause) 14 + arng.rng.nextInt(82) else 0
            var pauseDone = false
            var cumPauseS = 0

            // Dual clock decoupling: GNSS wall clock vs lagging Android UI Handler stopwatch
            val boundaryMode = arng.uniform() < 0.24
            val wallSub = if (boundaryMode) {
                if (arng.uniform() < 0.5) arng.uniform(975.0, 999.0) else arng.uniform(0.0, 25.0)
            } else {
                arng.uniform(160.0, 840.0)
            }
            val tsNudgeSigma = if (boundaryMode) 32.0 else 10.0
            val leadChoices = intArrayOf(1, 2, 2, 3)
            var wallMs = (tOffset + leadChoices[arng.rng.nextInt(leadChoices.size)]) * 1000.0 + wallSub
            var uiMs = tOffset * 1000.0 + arng.uniform(180.0, 820.0)
            val uiRate = if (dtBase == 2) arng.uniform(dev.uiRateLo, dev.uiRateHi) else 1.0
            var curT = (uiMs / 1000.0).toInt()
            var tsPrev = startEpochS + (wallMs / 1000.0).toLong()

            var ouSpeed = 0.0
            var ouLat = 0.0
            var ouSway = 0.0
            var swayS = 0.0
            var ouMpX = 0.0
            var ouMpY = 0.0
            var ouMpSX = 0.0
            var ouMpSY = 0.0
            var ouCad = 0.0
            var ouDoppler = 0.0
            var sElapsed = 0.0

            fun trueXyAndKappa(phaseVal: Double, walkExtra: Double, elapsedS: Double, progM: Double): Triple<Double, Double, Double> {
                val lapIdx = max(0, (phaseVal / lapLen).toInt())
                val frac = (((phaseVal % lapLen) + lapLen) % lapLen) / lapLen
                val i0 = min(lapIdx, lapShifts.lastIndex)
                val i1 = min(lapIdx + 1, lapShifts.lastIndex)
                val l0 = lapShifts[i0]
                val l1 = lapShifts[i1]
                val cFrac = lapChangeFracs[i0]
                val trW = lapTransW[i0]
                val laneNow = when {
                    frac >= cFrac + trW -> l1
                    frac >= cFrac -> {
                        val wTr = 0.5 * (1.0 - cos(PI * (frac - cFrac) / trW))
                        l0 * (1.0 - wTr) + l1 * wTr
                    }
                    else -> l0
                }
                var bumpOff = 0.0
                for ((sb, hwb, ampb) in passingBumps) {
                    if (abs(elapsedS - sb) < hwb) {
                        bumpOff += ampb * 0.5 * (1.0 + cos(PI * (elapsedS - sb) / hwb))
                    }
                }
                val kapProbe = manifold.query(phaseVal, laneNow)[2]
                val bendW = max(0.0, min(1.0, kapProbe / 0.0274)).pow(2)
                val bendCut = -(0.52 + 0.22 * bendCutN) * bendW
                val straightW = 0.22 + 0.78 * (1.0 - bendW)
                val latMin = if (params.strictNoGrass) 0.15 else -0.95
                var latTotal = max(latMin, min(10.8, laneNow + walkExtra + bumpOff + bendCut + ouLat + swayS * straightW))

                if (effTailM > 1.0 && elapsedS > max(12.0, targetM - effTailM)) {
                    val tailU = min(1.0, (elapsedS - (targetM - effTailM)) / effTailM)
                    val tailBlend = 0.5 * (1.0 - cos(PI * tailU))
                    latTotal = latTotal * (1.0 - tailBlend) + autoExitOff * tailBlend
                }

                val q = manifold.query(phaseVal, latTotal)
                val u = q[0]
                val w = q[1]
                val mpStandU = if (u < -20.0) -0.42 * exp(-((u + 39.0) / 8.0).pow(2)) else 0.0
                var (x, y) = manifold.uvToXy(u + mpStandU, w)
                if (latTotal > 6.5) {
                    val proj = projectInsidePolygonXy(x, y, boundsXy, marginM = 0.8)
                    x = proj.first
                    y = proj.second
                }
                return Triple(x, y, q[2])
            }

            val (x0, y0, _) = trueXyAndKappa(sPhase, 0.0, 0.0, mile0.toDouble())
            var kfX = x0 + arng.gauss(0.0, 0.35)
            var kfY = y0 + arng.gauss(0.0, 0.35)
            var p0Ll = manifold.inv(kfX, kfY)
            if (if (params.strictNoGrass) manifold.isInInfield(p0Ll) else manifold.isInDeepInfield(p0Ll)) {
                kfX = x0
                kfY = y0
                p0Ll = manifold.inv(kfX, kfY)
            }
            var kfVx = 0.0
            var kfVy = 0.0
            var prevTrueX = x0
            var prevTrueY = y0
            var prevLl = p0Ll
            var cumM = mile0
            var curV = vInit
            var stepAcc = tOffset * (gait.cadRunBase * 0.86) / 60.0
            var stepPrev = max(4, stepAcc.roundToInt())
            val (spd0Str, spd0Val) = speedMpsToPaceStr(vInit * arng.uniform(0.88, 1.02))

            val pts = ArrayList<TrackPoint>(nStepBuf / 2)
            pts.add(
                TrackPoint(
                    lat = p0Ll.lat,
                    lng = p0Ll.lon,
                    distF32 = cumM,
                    runTimeS = curT,
                    epochS = tsPrev,
                    step = stepPrev,
                    pace = spd0Val,
                    speedStr = spd0Str,
                    cadence = roundHalfUp(gait.cadRunBase * 0.88, 1),
                    isFence = if (pointInPolygon(p0Ll, fence)) "Y" else "N",
                ),
            )

            var deepHits = if (manifold.isInDeepInfield(p0Ll)) 1 else 0
            var edgeHits = if (manifold.isInInfield(p0Ll)) 1 else 0
            var maxVMps = 0.0
            var walkCount = 0
            val latAccels = ArrayList<Double>(600)

            for (stepIdx in dtMsSeq.indices) {
                if (cumM >= targetF32 - 1e-5f) break
                if ((stepIdx and 63) == 0 && isCancelled()) throw InterruptedException("轨迹合成已取消")
                val dtMs = dtMsSeq[stepIdx]
                val prevT = curT
                val prevTs = tsPrev
                wallMs += dtMs
                uiMs += dtMs * uiRate + arng.gauss(0.0, 2.5)
                val gpsNudgeMs = arng.gauss(0.0, tsNudgeSigma)
                val tsNextEst = startEpochS + cumPauseS + ((wallMs + gpsNudgeMs) / 1000.0).toLong()
                curT = (uiMs / 1000.0).toInt()
                if (curT <= prevT) {
                    uiMs = (prevT + 1) * 1000.0 + 20.0
                    curT = prevT + 1
                }
                if (dtMs > 1500.0 && (curT - prevT) == 1 && (tsNextEst - prevTs) <= 1L) {
                    uiMs = (prevT + 2) * 1000.0 + 15.0
                    curT = prevT + 2
                }
                val dt = curT - prevT
                val dtPhys = dtMs * 0.001

                val blend = gaitBlendAtDist(cumM.toDouble(), gait.walkWindows)
                val vGait = blend * gait.vRun + (1.0 - blend) * gait.vWalk
                val warmF = 1.0 - 0.12 * exp(-cumM / 27.0)
                val fracDone = min(1.0, cumM / targetM)
                val spurtF = 1.0 + blend * 0.05 * max(0.0, (fracDone - 0.86) / 0.14).pow(2)
                val phiV = exp(-(curV * dtPhys) / 95.0)
                ouSpeed = phiV * ouSpeed + arng.gauss(0.0, 0.115 * sqrt(max(0.0, 1.0 - phiV * phiV)))
                val walkExtra = (1.0 - blend) * (0.65 + 0.55 * wanderVal)
                val kapNow = trueXyAndKappa(sPhase, walkExtra, sElapsed, cumM.toDouble()).third
                val curveSlow = 1.0 / sqrt(1.0 + 0.08 * vGait * vGait * kapNow)
                val vDes = max(1.05, min(5.20, vGait * warmF * spurtF * curveSlow * (1.0 + ouSpeed)))
                val maxDv = 1.35 * dtPhys
                curV += max(-maxDv, min(maxDv, vDes - curV))
                val dsTrue = curV * dtPhys

                // Outer-lane curvature correction so GPS distance & Doppler speed match requested pace
                val liEst = min((sPhase / lapLen).toInt().coerceAtLeast(0), lapShifts.lastIndex)
                val latEst = lapShifts[liEst] + walkExtra
                sPhase += if (latEst > 2.0) dsTrue / max(0.7, 1.0 + kapNow * latEst) else dsTrue
                sElapsed += dsTrue

                var resumedFromPause = false
                if (!pauseDone && cumM >= pauseAtMile && cumM < targetM - 35.0) {
                    val (_, wCur) = manifold.lonLatToUv(prevLl)
                    val onStraight = abs(wCur) <= manifold.halfS * 0.80
                    if (onStraight || cumM >= pauseAtMile + 55.0) {
                        cumPauseS += pauseDurationS
                        pauseDone = true
                        resumedFromPause = true
                        val maxPw = if (onStraight) {
                            min(48.0, pauseDurationS * arng.uniform(0.36, 0.74))
                        } else {
                            min(14.0, pauseDurationS * 0.28)
                        }
                        var pw = maxPw
                        while (pw > 0.5) {
                            val (txPw, tyPw, _) = trueXyAndKappa(
                                sPhase + pw,
                                (1.0 - blend) * 1.15,
                                sElapsed + pw,
                                cumM.toDouble(),
                            )
                            val candLl = manifold.inv(txPw, tyPw)
                            val inFence = pointInPolygon(candLl, fence)
                            val grassOk = if (params.strictNoGrass) {
                                !manifold.isInInfield(candLl) && !manifold.segmentHitsInfield(prevLl, candLl)
                            } else {
                                !manifold.isInDeepInfield(candLl) && !manifold.segmentHitsDeepInfield(prevLl, candLl)
                            }
                            if (inFence && grassOk) {
                                sPhase += pw
                                sElapsed += pw
                                kfX = txPw
                                kfY = tyPw
                                prevTrueX = txPw
                                prevTrueY = tyPw
                                break
                            }
                            pw *= 0.5
                        }
                    }
                }

                // Lateral low-frequency drift matching real Welch LF/HF spectrum
                val phiLat = exp(-dsTrue / 55.0)
                ouLat = max(-1.25, min(2.1, phiLat * ouLat + arng.gauss(0.0, 1.45 * sqrt(max(0.0, 1.0 - phiLat * phiLat)))))
                val phiSw = exp(-dsTrue / 8.5)
                ouSway = phiSw * ouSway + arng.gauss(0.0, 0.44 * sqrt(max(0.0, 1.0 - phiSw * phiSw)))
                swayS = 0.50 * swayS + 0.50 * ouSway

                val (tx, ty, kapCur) = trueXyAndKappa(sPhase, walkExtra, sElapsed, cumM.toDouble())
                val phiG = exp(-dsTrue / max(4.0, dev.gpsTauM))
                val gStd = dev.gpsSigmaM * sqrt(max(0.0, 1.0 - phiG * phiG))
                ouMpX = phiG * ouMpX + arng.gauss(0.0, gStd)
                ouMpY = phiG * ouMpY + arng.gauss(0.0, gStd)
                ouMpSX = 0.52 * ouMpSX + 0.48 * ouMpX
                ouMpSY = 0.52 * ouMpSY + 0.48 * ouMpY
                val warmNoise = 0.45 * exp(-curT / 8.0)
                var measX = tx + ouMpSX + arng.gauss(0.0, dev.whiteSigmaM + warmNoise)
                var measY = ty + ouMpSY + arng.gauss(0.0, dev.whiteSigmaM + warmNoise)
                if (arng.uniform() < 0.0008) {
                    val angSp = arng.uniform(0.0, 2.0 * PI)
                    val magSp = arng.uniform(0.45, 0.95)
                    measX += magSp * cos(angSp)
                    measY += magSp * sin(angSp)
                }

                if (stepIdx == 0 || resumedFromPause) {
                    kfVx = (tx - prevTrueX) / dtPhys
                    kfVy = (ty - prevTrueY) / dtPhys
                }
                val predX = kfX + kfVx * dtPhys
                val predY = kfY + kfVy * dtPhys
                val rx = measX - predX
                val ry = measY - predY
                kfX = predX + dev.alphaKf * rx
                kfY = predY + dev.alphaKf * ry
                kfVx += (dev.betaKf / dtPhys) * rx
                kfVy += (dev.betaKf / dtPhys) * ry
                prevTrueX = tx
                prevTrueY = ty

                var curLl = manifold.inv(kfX, kfY)
                val hitGuard = if (params.strictNoGrass) {
                    manifold.isInInfield(curLl) || manifold.segmentHitsInfield(prevLl, curLl)
                } else {
                    manifold.isInDeepInfield(curLl) || manifold.segmentHitsDeepInfield(prevLl, curLl)
                }
                if (hitGuard) {
                    val rGuard = if (params.strictNoGrass) manifold.rInnerM + 0.35 else manifold.rInnerM - 10.5
                    var (uFix, wFix) = manifold.lonLatToUv(curLl)
                    if (abs(wFix) <= manifold.halfS) {
                        val sign = if (uFix >= 0.0) 1.0 else -1.0
                        uFix = sign * max(abs(uFix), rGuard)
                    } else {
                        val dw = abs(wFix) - manifold.halfS
                        val rn = max(1e-6, hypot(uFix, dw))
                        val sc = rGuard / rn
                        uFix *= sc
                        wFix = (if (wFix >= 0.0) 1.0 else -1.0) * (manifold.halfS + dw * sc)
                    }
                    curLl = manifold.uvToLonLat(uFix, wFix)
                    val (fx, fy) = manifold.proj(curLl)
                    kfX = fx
                    kfY = fy
                    kfVx *= 0.5
                    kfVy *= 0.5
                }

                // Keep outer tracks inside polygon fence smoothly
                if (!pointInPolygon(curLl, fence) && latEst > 4.5) {
                    val (fx0, fy0) = manifold.proj(curLl)
                    val (fx1, fy1) = projectInsidePolygonXy(fx0, fy0, boundsXy, marginM = 0.8)
                    val cand = manifold.inv(fx1, fy1)
                    val safeGrass = if (params.strictNoGrass) {
                        !manifold.isInInfield(cand) && !manifold.segmentHitsInfield(prevLl, cand)
                    } else {
                        !manifold.isInDeepInfield(cand) && !manifold.segmentHitsDeepInfield(prevLl, cand)
                    }
                    if (safeGrass) {
                        curLl = cand
                        kfX = fx1
                        kfY = fy1
                    }
                }

                var tsCand = startEpochS + cumPauseS + ((wallMs + gpsNudgeMs) / 1000.0).toLong()
                if (tsCand < prevTs) tsCand = prevTs
                tsPrev = tsCand
                val dtTs = (tsPrev - prevTs).toDouble()
                val dtEff = max(dt.toDouble(), dtTs)

                if (manifold.segmentHitsDeepInfield(prevLl, curLl)) deepHits++
                if (manifold.segmentHitsInfield(prevLl, curLl)) edgeHits++
                val stepD = distM(prevLl, curLl)
                val vObs = stepD / max(1e-6, dtEff)
                maxVMps = max(maxVMps, vObs)
                if (!resumedFromPause) {
                    latAccels.add(vObs * vObs * kapCur)
                }

                val stepDF32 = if (resumedFromPause) (curV * dtPhys).toFloat() else amapDistF32(prevLl, curLl)
                var nextCum = cumM + stepDF32
                if (nextCum >= targetF32) nextCum = targetF32
                cumM = nextCum
                prevLl = curLl

                val phiC = exp(-dtPhys / 24.0)
                ouCad = phiC * ouCad + arng.gauss(0.0, 4.3 * sqrt(max(0.0, 1.0 - phiC * phiC)))
                val cadRunNow = gait.cadRunBase + 3.2 * (curV - gait.vRun)
                val cadWalkNow = gait.cadWalkBase + 12.0 * (curV - gait.vWalk)
                var cadInst = max(92.0, min(208.0, blend * cadRunNow + (1.0 - blend) * cadWalkNow + ouCad))
                // Guard physiological stride lower bound (>= ~0.50 m/step) during slow walking
                if (!resumedFromPause && curV > 0.5) {
                    cadInst = min(cadInst, max(98.0, curV * 60.0 / 0.52))
                }
                if (cadInst < 135.0) walkCount++
                val dsStepMin = if (!resumedFromPause && stepDF32 > 1.5f) stepDF32 / 1.42 else 0.0
                stepAcc += max(cadInst * dtPhys / 60.0, dsStepMin)
                val phaseJit = if (arng.uniform() < 0.018) -0.48 else arng.uniform(-0.18, 0.18)
                val stepInt = max(stepPrev, (stepAcc + phaseJit).roundToInt())
                stepPrev = stepInt

                val phiD = exp(-dt / 5.0)
                ouDoppler = phiD * ouDoppler + arng.gauss(0.0, 0.070 * sqrt(max(0.0, 1.0 - phiD * phiD)))
                val vDoppler = max(0.45, curV * (1.0 + ouDoppler) * 0.992)
                val (spdStr, spdVal) = speedMpsToPaceStr(vDoppler)

                pts.add(
                    TrackPoint(
                        lat = curLl.lat,
                        lng = curLl.lon,
                        distF32 = cumM,
                        runTimeS = curT,
                        epochS = tsPrev,
                        step = stepInt,
                        pace = spdVal,
                        speedStr = spdStr,
                        cadence = roundHalfUp(cadInst, 1),
                        isFence = if (pointInPolygon(curLl, fence)) "Y" else "N",
                    ),
                )
            }

            if (pts.size < 2) continue
            val insideRatio = pts.count { it.isFence == "Y" }.toDouble() / pts.size
            val allActiveHit = activeCps.all { cp -> minSegDistToPoint(pts, cp) <= params.cardRangeM + 0.05 }

            // Retry grazing checkpoint ambiguity on first lap (matches Python route.py:1770)
            val probePts = pts.take(40)
            val ambig = activeCps.any { cp ->
                val d = minSegDistToPoint(probePts, cp)
                d > params.cardRangeM - 0.12 && d <= params.cardRangeM + 0.12
            }
            if (ambig && attempt + 1 < maxTries) continue

            val localOrder = computeCheckpointHitOrder(pts, activeCps, params.cardRangeM)
            val manageOrder = localOrder.map { activeIndices[it] }
            val orderOk = !orderedCp || localOrder == activeCps.indices.toList()
            val durationS = pts.last().runTimeS + 2
            val endLagS = 2 + arng.rng.nextInt(7)
            val minWallEnd = startEpochS + durationS.toLong() + cumPauseS.toLong() + 1L
            val endEpochS = max(pts.last().epochS + endLagS.toLong(), minWallEnd)
            val wallSpanS = endEpochS - startEpochS
            val wallCausalityOk = pts.first().epochS > startEpochS &&
                wallSpanS >= durationS.toLong() + cumPauseS.toLong() &&
                (endEpochS - pts.last().epochS) in 1L..30L

            val distMVal = pts.last().distF32.toDouble()
            val avgPace = if (distMVal > 0) roundHalfUp((durationS / 60.0) / (distMVal / 1000.0), 2) else 0.0
            val avgCad = roundHalfUp(pts.last().step * 60.0 / max(1, durationS), 1)
            val latticeOkRatio = pts.count { it.speedStr in VALID_SPEED_LATTICE }.toDouble() / pts.size

            // Real non-tautological speed std & f32 distance step consistency check
            val spds = pts.mapNotNull { it.speedStr.toDoubleOrNull() }
            val spdMean = if (spds.isNotEmpty()) spds.average() else 0.0
            val speedStd = if (spds.size >= 2) sqrt(spds.sumOf { (it - spdMean).pow(2) } / spds.size) else 0.0
            val f32ExactRatio = pts.count { it.distF32.isFinite() && it.distF32.toDouble().toFloat() == it.distF32 }.toDouble() / pts.size

            // 4-step window stride bounds
            var minStride = Double.MAX_VALUE
            var maxStride = 0.0
            for (i in 4 until pts.size) {
                val ds = pts[i].step - pts[i - 4].step
                val dm = pts[i].distF32.toDouble() - pts[i - 4].distF32.toDouble()
                if (ds >= 4 && dm > 1.0) {
                    val stride = dm / ds
                    minStride = min(minStride, stride)
                    maxStride = max(maxStride, stride)
                }
            }
            if (minStride == Double.MAX_VALUE) minStride = 0.0

            val p99Lat = computePercentile(latAccels.sorted(), 0.99)
            val ccwOk = isCounterClockwise(pts, manifold)
            val inSchoolWindow = SessionBundleBuilder.isWithinSchoolWindow(startEpochS, endEpochS)

            val tier1Passed = latticeOkRatio >= 0.99 &&
                f32ExactRatio >= 0.99 &&
                speedStd >= 0.05 &&
                cumM >= targetF32 - 1e-3f &&
                wallCausalityOk &&
                allActiveHit &&
                orderOk

            val tier2Passed = deepHits == 0 &&
                (!params.strictNoGrass || edgeHits == 0) &&
                maxVMps <= 6.5 &&
                p99Lat <= 3.2 &&
                ccwOk &&
                insideRatio >= 0.94 &&
                allActiveHit &&
                (minStride == 0.0 || (minStride >= 0.45 && maxStride <= 1.75))

            val diag = RouteDiagnostics(
                tier1Passed = tier1Passed,
                f32ExactRatio = f32ExactRatio,
                speedLatticeRatio = latticeOkRatio,
                speedStd = roundHalfUp(speedStd, 3),
                wallSpanS = wallSpanS,
                wallCausalityOk = wallCausalityOk,
                inSchoolWindow = inSchoolWindow,
                tier2Passed = tier2Passed,
                deepInfieldHits = deepHits,
                infieldHits = edgeHits,
                maxSpeedMps = roundHalfUp(maxVMps, 2),
                p99LatAccel = roundHalfUp(p99Lat, 2),
                minStrideM = roundHalfUp(minStride, 2),
                maxStrideM = roundHalfUp(maxStride, 2),
                ccwOk = ccwOk,
                walkFraction = walkCount.toDouble() / pts.size,
                insideFenceRatio = insideRatio,
                checkpointsHitAll = allActiveHit,
                orderOk = orderOk,
            )

            lastDiagSummary = "cum=${"%.1f".format(Locale.US, cumM)}/${"%.1f".format(Locale.US, targetF32)}, " +
                "hit=$allActiveHit, order=$orderOk, fence=${"%.2f".format(Locale.US, insideRatio)}, " +
                "deep=$deepHits, edge=$edgeHits, maxV=${diag.maxSpeedMps}, stride=[${diag.minStrideM},${diag.maxStrideM}]"

            if (cumM >= targetF32 - 1e-3f && allActiveHit && insideRatio >= 0.94 && orderOk &&
                deepHits == 0 && (!params.strictNoGrass || edgeHits == 0) && maxVMps <= 6.5 &&
                wallCausalityOk && ccwOk && (minStride == 0.0 || (minStride >= 0.45 && maxStride <= 1.75))
            ) {
                return GeneratedRoute(
                    points = pts,
                    fence = fence,
                    checkpoints = allCheckpoints,
                    cardRangeM = params.cardRangeM,
                    manageOrder = manageOrder,
                    distanceM = distMVal,
                    pace = avgPace,
                    cadence = avgCad,
                    durationS = durationS,
                    totalSteps = pts.last().step,
                    startEpochS = startEpochS,
                    endEpochS = endEpochS,
                    pauseSeconds = cumPauseS,
                    seed = params.seed,
                    diagnostics = diag,
                )
            }
        }
        throw IllegalStateException("轨迹合成失败：连续 $maxTries 次未能同时满足里程、打卡顺序、草坪与物理约束 ($lastDiagSummary)")
    }
}
