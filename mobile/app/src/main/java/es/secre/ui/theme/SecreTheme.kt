package es.secre.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.graphics.Color

private val ErrorLight = Color(0xFFB3261E)
private val ErrorDark = Color(0xFFF2B8B5)

/** Material 3 base roles so stock components (snackbars, dialogs, fields, sheets) match the palette. */
internal fun SecreColors.toMaterial(): ColorScheme {
    val base = if (isDark) darkColorScheme() else lightColorScheme()
    return base.copy(
        background = background,
        onBackground = onSurface,
        surface = surface,
        onSurface = onSurface,
        surfaceVariant = surfaceChip,
        onSurfaceVariant = onSurfaceVariant,
        outlineVariant = outlineVariant,
        primary = accent,
        onPrimary = onAccent,
        error = if (isDark) ErrorDark else ErrorLight,
    )
}

/** No dynamic colour: the palette is fixed by the design. */
@Composable
fun SecreTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    val colors = if (darkTheme) DarkSecreColors else LightSecreColors
    CompositionLocalProvider(LocalSecreColors provides colors) {
        MaterialTheme(colorScheme = colors.toMaterial(), content = content)
    }
}
