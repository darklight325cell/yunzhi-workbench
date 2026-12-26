package com.yunzhi.workbench.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.sp

val TelemetryBgDark = Color(0xFF070B12)
val TelemetrySurfaceDark = Color(0xFF101826)
val TelemetrySurfaceAltDark = Color(0xFF172236)
val TelemetryOutlineDark = Color(0xFF253249)

val TelemetryBgLight = Color(0xFFF2F6FB)
val TelemetrySurfaceLight = Color(0xFFFFFFFF)
val TelemetrySurfaceAltLight = Color(0xFFE9EFF7)
val TelemetryOutlineLight = Color(0xFFCBD5E1)

@Immutable
data class YunzhiExtendedColors(
    val emerald: Color,
    val emeraldBg: Color,
    val blue: Color,
    val blueBg: Color,
    val amber: Color,
    val amberBg: Color,
    val danger: Color,
    val dangerBg: Color,
    val canvasBg: Color,
    val trackFill: Color,
    val trackStroke: Color,
    val grassFill: Color,
    val grassStroke: Color,
    val pitchLine: Color,
    val fenceStroke: Color,
)

private val DarkExtended = YunzhiExtendedColors(
    emerald = Color(0xFF34D399),
    emeraldBg = Color(0xFF0A3327),
    blue = Color(0xFF60A5FA),
    blueBg = Color(0xFF142747),
    amber = Color(0xFFFBBF24),
    amberBg = Color(0xFF3A2908),
    danger = Color(0xFFF87171),
    dangerBg = Color(0xFF421417),
    canvasBg = Color(0xFF0B1220),
    trackFill = Color(0xFF9A3412).copy(alpha = 0.28f),
    trackStroke = Color(0xFFEA580C).copy(alpha = 0.50f),
    grassFill = Color(0xFF065F46).copy(alpha = 0.32f),
    grassStroke = Color(0xFF10B981).copy(alpha = 0.60f),
    pitchLine = Color(0xFF6EE7B7).copy(alpha = 0.25f),
    fenceStroke = Color(0xFF64748B).copy(alpha = 0.70f),
)

private val LightExtended = YunzhiExtendedColors(
    emerald = Color(0xFF047857), // WCAG AA >= 5.3:1 on #FFFFFF
    emeraldBg = Color(0xFFD1FAE5),
    blue = Color(0xFF1D4ED8), // WCAG AA >= 6.7:1 on #FFFFFF
    blueBg = Color(0xFFDBEAFE),
    amber = Color(0xFFB45309), // WCAG AA >= 5.0:1 on #FFFFFF
    amberBg = Color(0xFFFEF3C7),
    danger = Color(0xFFB91C1C), // WCAG AA >= 6.4:1 on #FFFFFF
    dangerBg = Color(0xFFFEE2E2),
    canvasBg = Color(0xFFEAF1F8),
    trackFill = Color(0xFFD97706).copy(alpha = 0.18f),
    trackStroke = Color(0xFFB45309).copy(alpha = 0.45f),
    grassFill = Color(0xFF059669).copy(alpha = 0.18f),
    grassStroke = Color(0xFF047857).copy(alpha = 0.55f),
    pitchLine = Color(0xFF047857).copy(alpha = 0.28f),
    fenceStroke = Color(0xFF64748B).copy(alpha = 0.72f),
)

val LocalYunzhiColors = staticCompositionLocalOf { DarkExtended }

private val DarkColors = darkColorScheme(
    primary = Color(0xFF10B981),
    onPrimary = Color(0xFF022117),
    primaryContainer = Color(0xFF0A3A2C),
    onPrimaryContainer = Color(0xFFA7F3D0),
    secondary = Color(0xFF3B82F6),
    onSecondary = Color(0xFF061936),
    secondaryContainer = Color(0xFF172D52),
    onSecondaryContainer = Color(0xFFBFDBFE),
    error = Color(0xFFEF4444),
    onError = Color(0xFF3B0909),
    errorContainer = Color(0xFF451214),
    onErrorContainer = Color(0xFFFECACA),
    background = TelemetryBgDark,
    onBackground = Color(0xFFE8EEF7),
    surface = TelemetrySurfaceDark,
    onSurface = Color(0xFFE8EEF7),
    surfaceVariant = TelemetrySurfaceAltDark,
    onSurfaceVariant = Color(0xFF9FB0C7),
    outline = TelemetryOutlineDark,
    outlineVariant = Color(0xFF1C2739),
)

private val LightColors = lightColorScheme(
    primary = Color(0xFF059669),
    onPrimary = Color.White,
    primaryContainer = Color(0xFFD1FAE5),
    onPrimaryContainer = Color(0xFF064E3B),
    secondary = Color(0xFF2563EB),
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFDBEAFE),
    onSecondaryContainer = Color(0xFF1E3A8A),
    error = Color(0xFFDC2626),
    onError = Color.White,
    errorContainer = Color(0xFFFEE2E2),
    onErrorContainer = Color(0xFF7F1D1D),
    background = TelemetryBgLight,
    onBackground = Color(0xFF0F172A),
    surface = TelemetrySurfaceLight,
    onSurface = Color(0xFF0F172A),
    surfaceVariant = TelemetrySurfaceAltLight,
    onSurfaceVariant = Color(0xFF475569),
    outline = TelemetryOutlineLight,
    outlineVariant = Color(0xFFE2E8F0),
)

val YunzhiTypography = Typography(
    titleLarge = TextStyle(
        fontWeight = FontWeight.Bold,
        fontSize = 20.sp,
        lineHeight = 26.sp,
        letterSpacing = (-0.3).sp,
    ),
    titleMedium = TextStyle(
        fontWeight = FontWeight.SemiBold,
        fontSize = 15.sp,
        lineHeight = 21.sp,
    ),
    bodyMedium = TextStyle(
        fontSize = 13.sp,
        lineHeight = 19.sp,
    ),
    bodySmall = TextStyle(
        fontSize = 12.sp,
        lineHeight = 17.sp,
    ),
    labelMedium = TextStyle(
        fontWeight = FontWeight.SemiBold,
        fontSize = 11.sp,
        lineHeight = 14.sp,
        fontFeatureSettings = "tnum",
    ),
    headlineSmall = TextStyle(
        fontWeight = FontWeight.Bold,
        fontSize = 18.sp,
        lineHeight = 22.sp,
        fontFamily = FontFamily.Monospace,
        fontFeatureSettings = "tnum",
    ),
)

object YunzhiTheme {
    val colors: YunzhiExtendedColors
        @Composable
        @ReadOnlyComposable
        get() = LocalYunzhiColors.current
}

@Composable
fun YunzhiTheme(
    darkTheme: Boolean,
    content: @Composable () -> Unit,
) {
    CompositionLocalProvider(
        LocalYunzhiColors provides if (darkTheme) DarkExtended else LightExtended,
    ) {
        MaterialTheme(
            colorScheme = if (darkTheme) DarkColors else LightColors,
            typography = YunzhiTypography,
            content = content,
        )
    }
}
