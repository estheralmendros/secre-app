package es.secre.ui.inbox

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.CustomAccessibilityAction
import es.secre.R
import es.secre.core.api.EmailItem
import es.secre.core.time.ClockTimes
import es.secre.ui.components.CardLine
import es.secre.ui.components.ListCard
import es.secre.ui.components.RoundIconButton
import es.secre.ui.components.SenderTile
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.unit.dp

/**
 * Mail card of Bandeja (also reusable by Buscar for email hits): initials tile, sender + time, subject, reason
 * chips; one TalkBack unit. [onMore] (null = no quick actions) is the 48 dp "Más acciones" button, the
 * long-press and a custom accessibility action.
 */
@Composable
fun EmailCard(
    email: EmailItem,
    times: ClockTimes,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    onMore: (() -> Unit)? = null,
) {
    val noSubject = stringResource(R.string.inbox_no_subject)
    val model = remember(email, times, noSubject) { EmailCards.of(email, times, noSubject) }
    val moreLabel = stringResource(R.string.inbox_more_actions)
    val actions = remember(onMore, moreLabel) {
        if (onMore == null) emptyList() else listOf(CustomAccessibilityAction(moreLabel) { onMore(); true })
    }
    ListCard(
        tile = { SenderTile(model.initials, model.tone) },
        title = model.sender,
        modifier = modifier,
        trailing = model.time.ifEmpty { null },
        lines = listOf(CardLine(model.subject)),
        chips = model.chips,
        onClick = onClick,
        onLongClick = onMore,
        description = model.description,
        customActions = actions,
        endInset = if (onMore != null) MORE_INSET else 0.dp,
        menu = onMore?.let {
            {
                Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.TopEnd) {
                    RoundIconButton(R.drawable.ic_more, moreLabel, it, container = Color.Transparent)
                }
            }
        },
    )
}

/** The 48 dp button overlaps the card's end padding (14 dp) by this much less than its width. */
private val MORE_INSET = 34.dp
