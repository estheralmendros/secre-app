package es.secre.ui.components

import androidx.annotation.DrawableRes
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType
import es.secre.ui.theme.fabShadow

/** 48 dp round icon button (header actions, search mic). */
@Composable
fun RoundIconButton(
    @DrawableRes icon: Int,
    contentDescription: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    container: Color = LocalSecreColors.current.surface,
    tint: Color = LocalSecreColors.current.onSurface,
) {
    Box(
        modifier
            .size(SecreDimens.iconButton)
            .clip(CircleShape)
            .background(container)
            .clickable(role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        SecreIcon(icon, contentDescription, tint)
    }
}

/** 44 dp pill button, 14/700 text, optional leading icon. Disabled: chip container and secondary text (D15: text alpha is never lowered). */
@Composable
fun PillButton(
    text: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    @DrawableRes icon: Int? = null,
    container: Color = LocalSecreColors.current.accent,
    content: Color = LocalSecreColors.current.onAccent,
    enabled: Boolean = true,
) {
    val colors = LocalSecreColors.current
    val fill = if (enabled) container else colors.surfaceChip
    val ink = if (enabled) content else colors.onSurfaceVariant
    Row(
        modifier
            .height(SecreDimens.button)
            .clip(SecreShapes.pill)
            .background(fill)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 18.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        if (icon != null) SecreIcon(icon, null, ink, size = SecreDimens.iconSmall)
        Text(text, style = SecreType.button, color = ink)
    }
}

/** The 60 dp voice button: the only shadow of the app. */
@Composable
fun VoiceFab(onClick: () -> Unit, modifier: Modifier = Modifier) {
    val colors = LocalSecreColors.current
    Box(
        modifier
            .size(SecreDimens.fab)
            .fabShadow()
            .clip(SecreShapes.fab)
            .background(colors.accent)
            .clickable(role = Role.Button, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        SecreIcon(R.drawable.ic_mic, stringResource(R.string.voice_fab), colors.onAccent, size = 26.dp)
    }
}

/** Borderless text action (accent text, 48 dp tall touch target); disabled it uses secondary text colour, not alpha. */
@Composable
fun TextAction(text: String, onClick: () -> Unit, modifier: Modifier = Modifier, enabled: Boolean = true) {
    Box(
        modifier
            .height(48.dp)
            .clip(SecreShapes.pill)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .padding(horizontal = 12.dp),
        contentAlignment = Alignment.Center,
    ) {
        val colors = LocalSecreColors.current
        Text(text, style = SecreType.button, color = if (enabled) colors.accentText else colors.onSurfaceVariant)
    }
}
