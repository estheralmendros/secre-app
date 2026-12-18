package es.secre.ui.email

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.core.time.ClockTimes
import es.secre.ui.common.text
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.Chip
import es.secre.ui.components.PillButton
import es.secre.ui.components.SecondaryHeader
import es.secre.ui.components.SecreBubble
import es.secre.ui.components.SenderTile
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.inbox.ApiInboxData
import es.secre.ui.inbox.CollectInboxEvents
import es.secre.ui.inbox.PublicDomainConfirm
import es.secre.ui.inbox.QuickKind
import es.secre.ui.inbox.QuickModel
import es.secre.ui.inbox.iconRes
import es.secre.ui.inbox.title
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreType

/** Email detail (prd4 section 3): header fields only, never the body. */
@Composable
fun EmailDetailScreen(graph: AppGraph, id: Long, onBack: () -> Unit, onPatterns: () -> Unit) {
    val times = remember(graph.clock) { ClockTimes(graph.clock) }
    val noSubject = stringResource(R.string.inbox_no_subject)
    val vm: EmailDetailViewModel = viewModel(
        key = "email-$id",
        factory = viewModelFactory {
            initializer {
                EmailDetailViewModel(id, ApiInboxData(graph.api), times, noSubject) { graph.refresh.register("email", it) }
            }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()
    CollectInboxEvents(vm.events, vm::undo)

    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        SecondaryHeader(stringResource(R.string.screen_email), onBack)
        Column(
            Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .navigationBarsPadding()
                .padding(horizontal = SecreDimens.screenX, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            BannerSlot()
            val model = state.model
            val error = state.error
            when {
                state.loading && model == null -> StateBox(StateKind.Loading, stringResource(R.string.email_loading))
                state.notFound -> StateBox(StateKind.Empty, stringResource(R.string.email_gone))
                error != null -> StateBox(
                    StateKind.Error,
                    error.text(),
                    actionLabel = stringResource(R.string.load_retry),
                    onAction = vm::retry,
                )
                model != null -> {
                    Header(model)
                    Fields(model)
                    SecreBubble(AnnotatedString(stringResource(R.string.email_bubble)), small = true)
                    state.quick?.let { Actions(it, vm::onAction, onPatterns) }
                }
            }
        }
    }
    state.confirmDomain?.let { PublicDomainConfirm(it, vm::confirmDomainMute, vm::cancelDomainMute) }
}

@Composable
private fun Header(model: EmailDetailModel) {
    val colors = LocalSecreColors.current
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        SenderTile(model.initials, model.tone)
        Column {
            Text(model.sender, style = SecreType.cardTitle, color = colors.onSurface)
            if (model.address != model.sender) {
                SelectionContainer { Text(model.address, style = SecreType.bodySmall, color = colors.onSurfaceVariant) }
            }
        }
    }
    Text(
        model.subject,
        style = SecreType.heroTitle,
        color = colors.onSurface,
        modifier = Modifier.semantics { heading() },
    )
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Fields(model: EmailDetailModel) {
    val colors = LocalSecreColors.current
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        model.fields.forEach { field ->
            val label = when (field.kind) {
                FieldKind.RECEIVED -> R.string.email_field_received
                FieldKind.ACCOUNT -> R.string.email_field_account
                FieldKind.CLASS -> R.string.email_field_class
                FieldKind.LABELS -> R.string.email_field_labels
                FieldKind.STATE -> R.string.email_field_state
                FieldKind.DIGEST -> R.string.email_field_digest
                FieldKind.DUPLICATE -> null
            }
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                if (label != null) {
                    Text(stringResource(label), style = SecreType.caption, color = colors.onSurfaceVariant, modifier = Modifier.width(96.dp))
                }
                FlowRow(
                    Modifier.weight(1f),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                    itemVerticalAlignment = Alignment.CenterVertically,
                ) {
                    field.value.text().takeIf { it.isNotEmpty() }?.let { value -> Text(value, style = SecreType.body, color = colors.onSurface) }
                    field.chips.forEach { Chip(it) }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Actions(quick: QuickModel, onAction: (QuickKind) -> Unit, onPatterns: () -> Unit) {
    val colors = LocalSecreColors.current
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        quick.rows.forEachIndexed { index, row ->
            PillButton(
                row.kind.title(quick.domain),
                { onAction(row.kind) },
                Modifier.heightIn(min = 48.dp),
                icon = row.kind.iconRes(),
                container = if (index == 0) colors.accent else colors.surface,
                content = if (index == 0) colors.onAccent else colors.onSurface,
            )
        }
        if (quick.patternInfo) {
            PillButton(
                stringResource(R.string.qa_pattern),
                onPatterns,
                Modifier.heightIn(min = 48.dp),
                icon = R.drawable.ic_lists,
                container = colors.surface,
                content = colors.onSurface,
            )
        }
    }
    if (quick.mutedGone) {
        Text(stringResource(R.string.qa_unmuted_gone), style = SecreType.bodySmall, color = colors.onSurfaceVariant)
    }
}
