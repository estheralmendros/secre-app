package es.secre.ui.components

import androidx.annotation.DrawableRes
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.CustomAccessibilityAction
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.customActions
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** "Proxima reunion" card: lilac, grows with its content; one semantic unit, opens [onClick] when given (the button stays its own target). */
@Composable
fun HeroCard(
    label: String,
    title: String,
    modifier: Modifier = Modifier,
    detail: String? = null,
    buttonText: String? = null,
    onButton: () -> Unit = {},
    onClick: (() -> Unit)? = null,
    onClickLabel: String? = null,
) {
    val colors = LocalSecreColors.current
    Column(
        modifier
            .fillMaxWidth()
            .clip(SecreShapes.heroCard)
            .background(colors.lilac)
            .then(
                if (onClick != null) Modifier.clickable(onClickLabel = onClickLabel, role = Role.Button, onClick = onClick)
                else Modifier.semantics(mergeDescendants = true) {},
            )
            .padding(SecreDimens.heroPadding),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(label, style = SecreType.caption, color = colors.onLilac)
        Text(title, style = SecreType.heroTitle, color = colors.onLilac)
        if (detail != null) Text(detail, style = SecreType.bodySmall, color = colors.onLilac)
        if (buttonText != null) {
            PillButton(
                buttonText,
                onButton,
                Modifier.padding(top = 12.dp),
                container = colors.onLilac,
                content = colors.lilac,
            )
        }
    }
}

enum class MiniKind { FreeSlot, Event }

/**
 * Free slot (mint: label, big duration, interval) or event (peach: time, title up to 2 lines, place).
 * Read as one node by TalkBack.
 */
@Composable
fun MiniCard(
    kind: MiniKind,
    label: String,
    headline: String,
    modifier: Modifier = Modifier,
    detail: String? = null,
) {
    val colors = LocalSecreColors.current
    val container = if (kind == MiniKind.FreeSlot) colors.mint else colors.peach
    val content = if (kind == MiniKind.FreeSlot) colors.onMint else colors.onPeach
    Column(
        modifier
            .clip(SecreShapes.heroCard)
            .background(container)
            .padding(SecreDimens.cardPadding)
            .semantics(mergeDescendants = true) {},
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        Text(label, style = SecreType.caption, color = content)
        Text(
            headline,
            style = if (kind == MiniKind.FreeSlot) SecreType.heroNumber else SecreType.cardTitle,
            color = content,
            maxLines = if (kind == MiniKind.Event) 2 else Int.MAX_VALUE,
            overflow = TextOverflow.Ellipsis,
        )
        if (detail != null) Text(detail, style = SecreType.caption.copy(fontWeight = FontWeight.Normal), color = content)
    }
}

/** 40x40 radius-14 tile with initials (mail) or an icon (search results). */
@Composable
fun AvatarTile(
    container: Color,
    content: Color,
    modifier: Modifier = Modifier,
    initials: String? = null,
    @DrawableRes icon: Int? = null,
) {
    Box(
        modifier.size(SecreDimens.avatarTile).clip(SecreShapes.avatarTile).background(container),
        contentAlignment = Alignment.Center,
    ) {
        when {
            initials != null -> Text(initials, style = SecreType.itemTitle, color = content, maxLines = 1)
            icon != null -> SecreIcon(icon, null, content, size = SecreDimens.iconSmall)
        }
    }
}

/** One extra line of a [ListCard]; [secondary] uses the muted colour. */
data class CardLine(
    val text: String,
    val secondary: Boolean = false,
    val weight: FontWeight = FontWeight.Normal,
    val maxLines: Int = 1,
)

/**
 * Mail / search-result / rule card. One merged semantics node; [menu] (e.g. a DropdownMenu or a trailing
 * button) is composed inside the card's box, outside the merged node, so it anchors to it. [description]
 * replaces the merged text for TalkBack, [customActions] are its custom accessibility actions and
 * [endInset] reserves room at the end for a [menu] button; [extra] sits under the lines (e.g. a Badge).
 */
@OptIn(ExperimentalFoundationApi::class, ExperimentalLayoutApi::class)
@Composable
fun ListCard(
    tile: @Composable () -> Unit,
    title: String,
    modifier: Modifier = Modifier,
    trailing: String? = null,
    titleWeight: FontWeight = FontWeight.Bold,
    lines: List<CardLine> = emptyList(),
    chips: List<String> = emptyList(),
    onClick: (() -> Unit)? = null,
    onLongClick: (() -> Unit)? = null,
    menu: (@Composable () -> Unit)? = null,
    description: String? = null,
    customActions: List<CustomAccessibilityAction> = emptyList(),
    endInset: Dp = 0.dp,
    extra: (@Composable () -> Unit)? = null,
) {
    val colors = LocalSecreColors.current
    val click = if (onClick != null || onLongClick != null) {
        Modifier.combinedClickable(role = Role.Button, onClick = onClick ?: {}, onLongClick = onLongClick)
    } else {
        Modifier
    }
    Box(modifier.fillMaxWidth().clip(SecreShapes.listCard).background(colors.surface)) {
        Row(
            Modifier
                .fillMaxWidth()
                .then(click)
                .then(
                    if (description != null || customActions.isNotEmpty()) {
                        Modifier.clearAndSetSemantics {
                            if (description != null) contentDescription = description
                            if (customActions.isNotEmpty()) this.customActions = customActions
                        }
                    } else {
                        Modifier.semantics(mergeDescendants = true) {}
                    },
                )
                .padding(start = SecreDimens.listCardPadding, top = SecreDimens.listCardPadding, bottom = SecreDimens.listCardPadding)
                .padding(end = SecreDimens.listCardPadding + endInset),
            horizontalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            tile()
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        title,
                        style = SecreType.itemTitle.copy(fontWeight = titleWeight),
                        color = colors.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f),
                    )
                    if (trailing != null) Text(trailing, style = SecreType.meta, color = colors.onSurfaceVariant, maxLines = 1)
                }
                lines.forEach {
                    Text(
                        it.text,
                        style = (if (it.secondary) SecreType.meta.copy(fontSize = SecreType.caption.fontSize) else SecreType.bodySmall)
                            .copy(fontWeight = it.weight),
                        color = if (it.secondary) colors.onSurfaceVariant else colors.onSurface,
                        maxLines = it.maxLines,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
                extra?.let { Box(Modifier.padding(top = 4.dp)) { it() } }
                if (chips.isNotEmpty()) {
                    FlowRow(Modifier.padding(top = 4.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        chips.forEach { Chip(it) }
                    }
                }
            }
        }
        menu?.invoke()
    }
}
