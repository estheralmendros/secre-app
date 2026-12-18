package es.secre.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Secre's avatar (smiley on accent) plus a speech bubble, read by TalkBack as one node. */
@Composable
fun SecreBubble(
    text: AnnotatedString,
    modifier: Modifier = Modifier,
    small: Boolean = false,
    /** `surface` on screens; inside sheets (also `surface`) pass `background` or `surfaceChip` so the bubble keeps its shape. */
    container: Color = LocalSecreColors.current.surface,
) {
    val colors = LocalSecreColors.current
    Row(
        modifier.semantics(mergeDescendants = true) {},
        verticalAlignment = Alignment.Bottom,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            Modifier
                .size(if (small) 36.dp else 44.dp)
                .clip(SecreShapes.avatarBubble)
                .background(colors.accent),
            contentAlignment = Alignment.Center,
        ) {
            SecreIcon(
                R.drawable.ic_secre_smiley,
                stringResource(R.string.secre_avatar),
                colors.onAccent,
                size = if (small) 22.dp else 28.dp,
            )
        }
        Text(
            text,
            style = if (small) SecreType.bodySmall else SecreType.body,
            color = colors.onSurface,
            modifier = Modifier
                .weight(1f, fill = false)
                .clip(SecreShapes.bubble)
                .background(container)
                .padding(horizontal = 16.dp, vertical = 12.dp),
        )
    }
}
