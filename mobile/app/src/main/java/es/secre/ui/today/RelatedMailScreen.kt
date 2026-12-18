package es.secre.ui.today

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import es.secre.AppGraph
import es.secre.R
import es.secre.core.time.ClockTimes
import es.secre.domain.Initials
import es.secre.domain.SenderColor
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.CardLine
import es.secre.ui.components.ListCard
import es.secre.ui.components.SecondaryHeader
import es.secre.ui.components.SenderTile
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.theme.SecreDimens

/** "Correos relacionados": the `related` list of the last `calendar/next` response, held in [RelatedMemory]. */
@Composable
fun RelatedMailScreen(graph: AppGraph, onBack: () -> Unit, onEmail: (Long) -> Unit) {
    val snapshot by graph.relatedMemory.state.collectAsStateWithLifecycle()
    val times = remember(graph.clock) { ClockTimes(graph.clock) }
    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        SecondaryHeader(stringResource(R.string.screen_related_mail), onBack, subtitle = snapshot?.meetingTitle)
        LazyColumn(
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap),
            modifier = Modifier.navigationBarsPadding(),
        ) {
            item { BannerSlot() }
            val items = snapshot?.items.orEmpty()
            if (items.isEmpty()) {
                item { StateBox(StateKind.Empty, stringResource(R.string.related_empty)) }
            }
            items(items, key = { it.id }) { mail ->
                val noSubject = stringResource(R.string.inbox_no_subject)
                ListCard(
                    tile = { SenderTile(Initials.of(mail.fromName, mail.fromAddr), SenderColor.of(mail.fromAddr)) },
                    title = mail.fromName?.takeIf { it.isNotBlank() } ?: mail.fromAddr,
                    trailing = mail.receivedAt?.let(times::cardTime),
                    lines = listOf(CardLine(mail.subject.ifBlank { noSubject })),
                    onClick = { onEmail(mail.id) },
                )
            }
        }
    }
}
