package es.secre.ui.theme

import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color

/** Every colour token of `tokens.json > color` (handoff README section 3). */
data class SecreColors(
    val background: Color,
    val surface: Color,
    val onSurface: Color,
    val onSurfaceVariant: Color,
    val outlineVariant: Color,
    val surfaceChip: Color,
    val accent: Color,
    val onAccent: Color,
    val accentText: Color,
    val lilac: Color,
    val onLilac: Color,
    val mint: Color,
    val onMint: Color,
    val peach: Color,
    val onPeach: Color,
    val sky: Color,
    val onSky: Color,
    val navBar: Color,
    val navIcon: Color,
    val navSelected: Color,
    val onNavSelected: Color,
    val switchTrackOff: Color,
    val switchThumbOff: Color,
    val isDark: Boolean,
)

val LightSecreColors = SecreColors(
    background = Color(0xFFF3F0FA),
    surface = Color(0xFFFFFFFF),
    onSurface = Color(0xFF1E1A2E),
    onSurfaceVariant = Color(0xFF5B5670),
    outlineVariant = Color(0xFFE6E1F2),
    surfaceChip = Color(0xFFEEEAF8),
    accent = Color(0xFF6D4AE8),
    onAccent = Color(0xFFFFFFFF),
    accentText = Color(0xFF5A37D6),
    lilac = Color(0xFFE4DBFF),
    onLilac = Color(0xFF2A1E5C),
    mint = Color(0xFFD6F2E3),
    onMint = Color(0xFF0F3D2A),
    peach = Color(0xFFFFE1D2),
    onPeach = Color(0xFF4A2412),
    sky = Color(0xFFD8EAFF),
    onSky = Color(0xFF0E2F52),
    navBar = Color(0xFF1E1A2E),
    navIcon = Color(0xFFCFC8E6),
    navSelected = Color(0xFFFFFFFF),
    onNavSelected = Color(0xFF1E1A2E),
    switchTrackOff = Color(0xFFD9D4E6),
    // D14: the handoff's #8A84A0 gave 2.5:1 on the track; #736D89 gives 3.4:1.
    switchThumbOff = Color(0xFF736D89),
    isDark = false,
)

val DarkSecreColors = SecreColors(
    background = Color(0xFF15121F),
    surface = Color(0xFF221E30),
    onSurface = Color(0xFFEDEAF5),
    onSurfaceVariant = Color(0xFFADA7C2),
    outlineVariant = Color(0xFF2F2A40),
    surfaceChip = Color(0xFF2C2740),
    accent = Color(0xFFA48DFF),
    onAccent = Color(0xFF15121F),
    accentText = Color(0xFFB9A6FF),
    lilac = Color(0xFF3A2F6B),
    onLilac = Color(0xFFE4DBFF),
    mint = Color(0xFF1D4535),
    onMint = Color(0xFFD6F2E3),
    peach = Color(0xFF5A3122),
    onPeach = Color(0xFFFFE1D2),
    sky = Color(0xFF1E3A5C),
    onSky = Color(0xFFD8EAFF),
    navBar = Color(0xFF2C2740),
    navIcon = Color(0xFFCFC8E6),
    navSelected = Color(0xFFEDEAF5),
    onNavSelected = Color(0xFF1E1A2E),
    switchTrackOff = Color(0xFF3A3450),
    switchThumbOff = Color(0xFFADA7C2),
    isDark = true,
)

val LocalSecreColors = staticCompositionLocalOf { LightSecreColors }
