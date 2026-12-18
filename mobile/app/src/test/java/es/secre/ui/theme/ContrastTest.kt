package es.secre.ui.theme

import androidx.compose.ui.graphics.Color
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.pow

/** WCAG 2.x contrast guards (D14, D15): fails if a token is edited into non-compliance. */
class ContrastTest {

    private val palettes = mapOf("light" to LightSecreColors, "dark" to DarkSecreColors)

    private fun channel(c: Float): Double {
        val v = c.toDouble()
        return if (v <= 0.03928) v / 12.92 else ((v + 0.055) / 1.055).pow(2.4)
    }

    private fun luminance(c: Color): Double =
        0.2126 * channel(c.red) + 0.7152 * channel(c.green) + 0.0722 * channel(c.blue)

    private fun ratio(a: Color, b: Color): Double {
        val la = luminance(a)
        val lb = luminance(b)
        return (maxOf(la, lb) + 0.05) / (minOf(la, lb) + 0.05)
    }

    private fun check(min: Double, vararg pairs: Triple<String, Color, Color>) {
        pairs.forEach { (label, fg, bg) ->
            val r = ratio(fg, bg)
            assertTrue("$label: contrast %.2f < $min".format(r), r >= min)
        }
    }

    private fun forEachPalette(block: (String, SecreColors) -> Unit) = palettes.forEach { (n, c) -> block(n, c) }

    @Test
    fun ratioSanity() {
        assertEquals(21.0, ratio(Color.Black, Color.White), 0.01)
        assertEquals(1.0, ratio(Color.White, Color.White), 0.001)
    }

    @Test
    fun filledPairsMeetAa() = forEachPalette { n, c ->
        check(
            4.5,
            Triple("$n onAccent/accent", c.onAccent, c.accent),
            Triple("$n onLilac/lilac", c.onLilac, c.lilac),
            Triple("$n onMint/mint", c.onMint, c.mint),
            Triple("$n onPeach/peach", c.onPeach, c.peach),
            Triple("$n onSky/sky", c.onSky, c.sky),
            Triple("$n onNavSelected/navSelected", c.onNavSelected, c.navSelected),
            Triple("$n navIcon/navBar", c.navIcon, c.navBar),
        )
    }

    @Test
    fun textOnSurfacesMeetsAa() = forEachPalette { n, c ->
        check(
            4.5,
            Triple("$n onSurface/surface", c.onSurface, c.surface),
            Triple("$n onSurface/background", c.onSurface, c.background),
            Triple("$n onSurfaceVariant/surface", c.onSurfaceVariant, c.surface),
            Triple("$n onSurfaceVariant/background", c.onSurfaceVariant, c.background),
            Triple("$n onSurface/surfaceChip", c.onSurface, c.surfaceChip),
            Triple("$n accentText/background", c.accentText, c.background),
            Triple("$n accentText/surface", c.accentText, c.surface),
        )
    }

    @Test
    fun disabledButtonsKeepReadableText() = forEachPalette { n, c ->
        // D15: a disabled PillButton is a chip with secondary text; a disabled TextAction is secondary text on its surface.
        check(4.5, Triple("$n onSurfaceVariant/surfaceChip", c.onSurfaceVariant, c.surfaceChip))
    }

    @Test
    fun switchThumbOnTrackMeetsNonTextContrast() = forEachPalette { n, c ->
        check(3.0, Triple("$n switchThumbOff/switchTrackOff", c.switchThumbOff, c.switchTrackOff))
    }

    @Test
    fun lightSwitchThumbOffIsD14Value() {
        assertEquals(Color(0xFF736D89), LightSecreColors.switchThumbOff)
    }
}
