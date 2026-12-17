package es.secre.ui.components

import androidx.compose.animation.core.animateDpAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens

/**
 * 52x32 track (D14: 2 dp outline when off) inside a 52x48 touch target. Announced as
 * "Activar <title>" / "Desactivar <title>" with `Role.Switch` and its on/off state.
 */
@Composable
fun RuleSwitch(
    checked: Boolean,
    onToggle: (Boolean) -> Unit,
    title: String,
    modifier: Modifier = Modifier,
    /** Replaces the "Activar <title>" announcement (used by plain switches such as the history filter). */
    description: String? = null,
) {
    val colors = LocalSecreColors.current
    val ruleLabel = stringResource(if (checked) R.string.rule_switch_disable else R.string.rule_switch_enable, title)
    val label = description ?: ruleLabel
    val thumb = if (checked) SecreDimens.switchThumbOn else SecreDimens.switchThumbOff
    val thumbX by animateDpAsState(
        if (checked) SecreDimens.switchWidth - SecreDimens.switchThumbOn - 4.dp else 8.dp,
        label = "thumbX",
    )
    val trackShape = RoundedCornerShape(16.dp)
    Box(
        modifier
            .size(SecreDimens.switchWidth, 48.dp)
            .toggleable(value = checked, role = Role.Switch, onValueChange = onToggle)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier
                .size(SecreDimens.switchWidth, SecreDimens.switchHeight)
                .clip(trackShape)
                .background(if (checked) colors.accent else colors.switchTrackOff)
                .then(if (checked) Modifier else Modifier.border(2.dp, colors.switchThumbOff, trackShape)),
            contentAlignment = Alignment.CenterStart,
        ) {
            Box(
                Modifier
                    .offset(x = thumbX)
                    .size(thumb)
                    .clip(CircleShape)
                    .background(if (checked) colors.onAccent else colors.switchThumbOff),
            )
        }
    }
}
