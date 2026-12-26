package com.yunzhi.workbench.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.padding
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.yunzhi.workbench.engine.GeneratedRoute
import com.yunzhi.workbench.engine.LonLat
import com.yunzhi.workbench.engine.StadiumRouteEngine
import com.yunzhi.workbench.ui.theme.YunzhiTheme
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

private data class StaticTrackGeometry(
    val fence: List<LonLat>,
    val checkpoints: List<LonLat>,
    val trackOuterOval: List<LonLat>,
    val trackLanes: List<List<LonLat>>,
    val infieldOval: List<LonLat>,
    val deepInfieldOval: List<LonLat>,
    val centerLine: Pair<LonLat, LonLat>,
    val centerCircle: List<LonLat>,
    val minLon: Double,
    val maxLon: Double,
    val minLat: Double,
    val maxLat: Double,
    val cosLat: Double,
)

private fun buildOvalLonLat(radiusM: Double, samples: Int = 80): List<LonLat> {
    val m = StadiumRouteEngine.defaultManifold
    val halfS = m.halfS
    val out = ArrayList<LonLat>(samples + 1)
    for (i in 0..samples) {
        val deg = (i.toDouble() / samples) * 4.0
        val u: Double
        val w: Double
        when {
            deg < 1.0 -> {
                u = radiusM
                w = -halfS + deg * m.straightM
            }
            deg < 2.0 -> {
                val ang = (deg - 1.0) * PI
                u = radiusM * cos(ang)
                w = halfS + radiusM * sin(ang)
            }
            deg < 3.0 -> {
                u = -radiusM
                w = halfS - (deg - 2.0) * m.straightM
            }
            else -> {
                val ang = PI + (deg - 3.0) * PI
                u = radiusM * cos(ang)
                w = -halfS + radiusM * sin(ang)
            }
        }
        out.add(m.uvToLonLat(u, w))
    }
    return out
}

/**
 * High-performance cached Compose Canvas rendering the 400m stadium, football pitch markings,
 * dashed deep-infield forbidden zone, checkpoints with order badges, and 4 pace-bucketed Paths.
 * Zero StadiumManifold allocations occur during draw passes.
 */
@Composable
fun StadiumTrackCanvas(
    route: GeneratedRoute?,
    modifier: Modifier = Modifier,
    compact: Boolean = false,
    progressFraction: Float? = null,
) {
    val colors = YunzhiTheme.colors
    val textMeasurer = rememberTextMeasurer()

    val fence = route?.fence?.takeIf { it.size >= 3 } ?: StadiumRouteEngine.HFUT_FENCE
    val checkpoints = route?.checkpoints?.takeIf { it.isNotEmpty() } ?: StadiumRouteEngine.HFUT_CHECKPOINTS
    val activeOrder = remember(route?.manageOrder) { route?.manageOrder.orEmpty() }
    val activeIndexMap = remember(activeOrder) {
        activeOrder.withIndex().associate { (ord, origIdx) -> origIdx to (ord + 1) }
    }

    val geom = remember(fence, checkpoints) {
        val minLon = fence.minOf { it.lon }
        val maxLon = fence.maxOf { it.lon }
        val minLat = fence.minOf { it.lat }
        val maxLat = fence.maxOf { it.lat }
        val cosLat = cos(Math.toRadians((minLat + maxLat) * 0.5))
        val m = StadiumRouteEngine.defaultManifold
        val cCircle = (0..36).map { i ->
            val a = 2.0 * PI * i / 36.0
            m.uvToLonLat(9.15 * cos(a), 9.15 * sin(a))
        }
        StaticTrackGeometry(
            fence = fence,
            checkpoints = checkpoints,
            trackOuterOval = buildOvalLonLat(StadiumRouteEngine.R_INNER_M + 9.76),
            trackLanes = listOf(2.44, 4.88, 7.32).map { buildOvalLonLat(StadiumRouteEngine.R_INNER_M + it, 64) },
            infieldOval = buildOvalLonLat(StadiumRouteEngine.R_INNER_M - 1.7),
            deepInfieldOval = buildOvalLonLat((StadiumRouteEngine.R_INNER_M - 12.0).coerceAtLeast(8.0), 64),
            centerLine = m.uvToLonLat(-(StadiumRouteEngine.R_INNER_M - 2.0), 0.0) to m.uvToLonLat(StadiumRouteEngine.R_INNER_M - 2.0, 0.0),
            centerCircle = cCircle,
            minLon = minLon,
            maxLon = maxLon,
            minLat = minLat,
            maxLat = maxLat,
            cosLat = cosLat,
        )
    }

    val dashEffect = remember { PathEffect.dashPathEffect(floatArrayOf(8f, 8f), 0f) }
    val subtleDash = remember { PathEffect.dashPathEffect(floatArrayOf(5f, 6f), 0f) }
    val labelStyle = remember {
        TextStyle(color = Color.White, fontSize = 9.sp, fontWeight = FontWeight.Bold, fontFamily = FontFamily.Monospace)
    }

    Canvas(modifier = modifier.padding(if (compact) 8.dp else 14.dp)) {
        val worldW = ((geom.maxLon - geom.minLon) * geom.cosLat).coerceAtLeast(1e-6)
        val worldH = (geom.maxLat - geom.minLat).coerceAtLeast(1e-6)
        val scale = min(size.width / worldW.toFloat(), size.height / worldH.toFloat()) * 0.94f
        val offsetX = (size.width - worldW.toFloat() * scale) * 0.5f
        val offsetY = (size.height - worldH.toFloat() * scale) * 0.5f

        fun toOffset(lon: Double, lat: Double): Offset = Offset(
            x = offsetX + ((lon - geom.minLon) * geom.cosLat).toFloat() * scale,
            y = offsetY + (geom.maxLat - lat).toFloat() * scale,
        )

        fun buildPath(pts: List<LonLat>, close: Boolean = true): Path {
            val path = Path()
            pts.forEachIndexed { idx, pt ->
                val o = toOffset(pt.lon, pt.lat)
                if (idx == 0) path.moveTo(o.x, o.y) else path.lineTo(o.x, o.y)
            }
            if (close) path.close()
            return path
        }

        // 1) Fence boundary
        val fencePath = buildPath(geom.fence)
        drawPath(fencePath, color = colors.fenceStroke, style = Stroke(width = if (compact) 1.5f else 2.2f))

        // 2) Stadium oval, lanes & football pitch markings
        val outerPath = buildPath(geom.trackOuterOval)
        drawPath(outerPath, color = colors.trackFill)
        drawPath(outerPath, color = colors.trackStroke, style = Stroke(width = if (compact) 1.2f else 1.8f))
        if (!compact) {
            geom.trackLanes.forEach { lane ->
                drawPath(buildPath(lane), color = colors.trackStroke.copy(alpha = 0.22f), style = Stroke(width = 1f))
            }
        }
        val infieldPath = buildPath(geom.infieldOval)
        drawPath(infieldPath, color = colors.grassFill)
        drawPath(infieldPath, color = colors.grassStroke, style = Stroke(width = if (compact) 1.2f else 1.6f))
        drawLine(
            color = colors.pitchLine,
            start = toOffset(geom.centerLine.first.lon, geom.centerLine.first.lat),
            end = toOffset(geom.centerLine.second.lon, geom.centerLine.second.lat),
            strokeWidth = 1.2f,
        )
        drawPath(buildPath(geom.centerCircle), color = colors.pitchLine, style = Stroke(width = 1.2f))
        if (!compact) {
            drawPath(
                buildPath(geom.deepInfieldOval),
                color = colors.danger.copy(alpha = 0.35f),
                style = Stroke(width = 1.2f, pathEffect = dashEffect),
            )
        }

        // 3) Checkpoints & trigger radius rings
        val meterPerPx = StadiumRouteEngine.M_PER_DEG / scale
        val cpRadiusPx = ((route?.cardRangeM ?: 20.0) / meterPerPx).toFloat().coerceAtLeast(6f)
        geom.checkpoints.forEachIndexed { idx, cp ->
            val o = toOffset(cp.lon, cp.lat)
            val orderNum = activeIndexMap[idx]
            val active = orderNum != null
            val col = if (active) colors.blue else Color.Gray.copy(alpha = 0.45f)
            drawCircle(color = col.copy(alpha = if (active) 0.14f else 0.06f), radius = cpRadiusPx, center = o)
            drawCircle(color = col, radius = cpRadiusPx, center = o, style = Stroke(width = if (compact) 1f else 1.4f))
            drawCircle(color = col, radius = if (compact) 5.5f else 9f, center = o)
            if (!compact && orderNum != null) {
                val measured = textMeasurer.measure(orderNum.toString(), style = labelStyle)
                drawText(
                    measured,
                    topLeft = Offset(o.x - measured.size.width * 0.5f, o.y - measured.size.height * 0.5f),
                )
            }
        }

        // 4) Trajectory grouped into 4 pace-colored Paths (fast / sweet / steady / slow)
        val pts = route?.points.orEmpty()
        if (pts.size >= 2) {
            val splitIdx = if (progressFraction != null) {
                ((pts.size - 1) * progressFraction.coerceIn(0f, 1f)).toInt()
            } else {
                pts.lastIndex
            }

            if (progressFraction != null && splitIdx < pts.lastIndex) {
                val remPath = Path()
                for (i in splitIdx until pts.size) {
                    val o = toOffset(pts[i].lng, pts[i].lat)
                    if (i == splitIdx) remPath.moveTo(o.x, o.y) else remPath.lineTo(o.x, o.y)
                }
                drawPath(
                    remPath,
                    color = colors.blue.copy(alpha = 0.25f),
                    style = Stroke(width = 2.4f, cap = StrokeCap.Round, pathEffect = subtleDash),
                )
            }

            val fastPath = Path()
            val sweetPath = Path()
            val steadyPath = Path()
            val slowPath = Path()
            for (i in 1..splitIdx) {
                val a = toOffset(pts[i - 1].lng, pts[i - 1].lat)
                val b = toOffset(pts[i].lng, pts[i].lat)
                val bucket = when {
                    pts[i].pace < 5.5 -> fastPath
                    pts[i].pace < 6.4 -> sweetPath
                    pts[i].pace < 7.5 -> steadyPath
                    else -> slowPath
                }
                bucket.moveTo(a.x, a.y)
                bucket.lineTo(b.x, b.y)
            }
            val w = if (compact) 2.6f else 3.4f
            val stroke = Stroke(width = w, cap = StrokeCap.Round, join = StrokeJoin.Round)
            drawPath(slowPath, color = colors.amber, style = stroke)
            drawPath(steadyPath, color = colors.blue, style = stroke)
            drawPath(sweetPath, color = colors.emerald, style = stroke)
            drawPath(fastPath, color = colors.danger, style = stroke)

            // Start & End (or live pulsing cursor) markers
            val start = toOffset(pts.first().lng, pts.first().lat)
            val end = toOffset(pts.last().lng, pts.last().lat)
            drawCircle(Color.White, radius = if (compact) 6.5f else 8.5f, center = start)
            drawCircle(colors.emerald, radius = if (compact) 4.5f else 6.2f, center = start)
            drawCircle(Color.White, radius = if (compact) 6.5f else 8.5f, center = end)
            drawCircle(colors.danger, radius = if (compact) 4.5f else 6.2f, center = end)

            if (progressFraction != null) {
                val live = toOffset(pts[splitIdx].lng, pts[splitIdx].lat)
                drawCircle(colors.blue.copy(alpha = 0.28f), radius = 14f, center = live)
                drawCircle(Color.White, radius = 6.5f, center = live)
                drawCircle(colors.blue, radius = 4.5f, center = live)
            }
        }
    }
}
