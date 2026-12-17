package es.secre.ui.components

import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import es.secre.domain.Tone
import es.secre.ui.theme.LocalSecreColors

data class ToneColors(val container: Color, val content: Color)

/** Maps the pure [Tone] of the domain layer to theme colours (sender tiles, search/rule tiles). */
@Composable
fun Tone.colors(): ToneColors {
    val c = LocalSecreColors.current
    return when (this) {
        Tone.PEACH -> ToneColors(c.peach, c.onPeach)
        Tone.MINT -> ToneColors(c.mint, c.onMint)
        Tone.SKY -> ToneColors(c.sky, c.onSky)
        Tone.LILAC -> ToneColors(c.lilac, c.onLilac)
        Tone.CHIP -> ToneColors(c.surfaceChip, c.onSurfaceVariant)
    }
}

/** 40 dp initials tile coloured by [tone]. */
@Composable
fun SenderTile(initials: String, tone: Tone) {
    val colors = tone.colors()
    AvatarTile(colors.container, colors.content, initials = initials)
}
