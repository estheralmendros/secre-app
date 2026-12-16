package es.secre.ui.components

import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.nav.TabKey
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

@get:StringRes
val TabKey.labelRes: Int
    get() = when (this) {
        TabKey.TODAY -> R.string.tab_today
        TabKey.INBOX -> R.string.tab_inbox
        TabKey.SEARCH -> R.string.tab_search
        TabKey.RULES -> R.string.tab_rules
    }

@get:DrawableRes
val TabKey.iconRes: Int
    get() = when (this) {
        TabKey.TODAY -> R.drawable.ic_home
        TabKey.INBOX -> R.drawable.ic_inbox
        TabKey.SEARCH -> R.drawable.ic_search
        TabKey.RULES -> R.drawable.ic_rules
    }

/** 68 dp pill bar; the active item is a labelled pill, inactive ones are 48 dp icon targets. */
@Composable
fun FloatingNavBar(selected: TabKey, onSelect: (TabKey) -> Unit, modifier: Modifier = Modifier) {
    val colors = LocalSecreColors.current
    Row(
        modifier
            .fillMaxWidth()
            .height(SecreDimens.navBarHeight)
            .clip(SecreShapes.navBar)
            .background(colors.navBar)
            .selectableGroup(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceAround,
    ) {
        TabKey.entries.forEach { tab ->
            val label = stringResource(tab.labelRes)
            if (tab == selected) {
                Row(
                    Modifier
                        .height(48.dp)
                        .clip(SecreShapes.navSelected)
                        .background(colors.navSelected)
                        .selectable(selected = true, role = Role.Tab, onClick = { onSelect(tab) })
                        .padding(horizontal = 16.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    SecreIcon(tab.iconRes, null, colors.onNavSelected, size = SecreDimens.iconSmall)
                    Text(label, style = SecreType.button, color = colors.onNavSelected, maxLines = 1)
                }
            } else {
                Box(
                    Modifier
                        .size(SecreDimens.navIconTarget)
                        .selectable(selected = false, role = Role.Tab, onClick = { onSelect(tab) }),
                    contentAlignment = Alignment.Center,
                ) {
                    SecreIcon(tab.iconRes, label, colors.navIcon)
                }
            }
        }
    }
}
