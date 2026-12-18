package es.secre.ui.history

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.nav.LocalSnackbarHost
import es.secre.ui.common.text
import es.secre.ui.components.Badge
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.RuleSwitch
import es.secre.ui.components.SecondaryHeader
import es.secre.ui.components.SecreIcon
import es.secre.ui.components.SecreSheet
import es.secre.ui.components.TextAction
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.components.colors
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Historial (prd4 section 5). [rule] is the route argument (filter by that rule). */
@Composable
fun RunHistoryScreen(graph: AppGraph, rule: String?, onBack: () -> Unit) {
    val vm: RunHistoryViewModel = viewModel(
        factory = viewModelFactory {
            initializer {
                RunHistoryViewModel(ApiRunHistoryData(graph.api), rule, graph.clock) { graph.refresh.register("history", it) }
            }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()

    val snackbar = LocalSnackbarHost.current
    val failed = stringResource(R.string.history_load_more_failed)
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            when (event) {
                is HistoryEvent.LoadMoreFailed -> snackbar.showSnackbar(failed, duration = SnackbarDuration.Short)
            }
        }
    }

    HistoryContent(state, vm, onBack)
    if (state.pickerOpen) RulePicker(state, vm)
}

@Composable
private fun HistoryContent(state: RunHistoryUiState, vm: RunHistoryViewModel, onBack: () -> Unit) {
    val colors = LocalSecreColors.current
    val listState = rememberLazyListState()
    LaunchedEffect(listState) {
        snapshotFlow {
            val info = listState.layoutInfo
            info.visibleItemsInfo.lastOrNull()?.index?.let { it >= info.totalItemsCount - LOAD_AHEAD } ?: false
        }.collect { nearEnd -> if (nearEnd) vm.loadMore() }
    }
    // A new filter starts from the top.
    val filterKey = rememberUpdatedState(state.rule to state.includeAll)
    LaunchedEffect(filterKey.value) { listState.scrollToItem(0) }

    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        SecondaryHeader(stringResource(R.string.screen_run_history), onBack)
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap),
        ) {
            item(key = "banner") { BannerSlot() }
            item(key = "filters") { FilterRow(state, vm) }
            when {
                state.loading -> item(key = "loading") { StateBox(StateKind.Loading, stringResource(R.string.history_loading)) }
                state.error != null -> item(key = "error") {
                    StateBox(StateKind.Error, state.error.text(), actionLabel = stringResource(R.string.load_retry), onAction = vm::retry)
                }
                state.empty -> item(key = "empty") { StateBox(StateKind.Empty, stringResource(R.string.history_empty)) }
                else -> {
                    state.groups.forEach { group ->
                        item(key = "day:${group.label}") {
                            Text(
                                group.label,
                                style = SecreType.caption,
                                color = colors.onSurfaceVariant,
                                modifier = Modifier.padding(start = 4.dp, top = 10.dp),
                            )
                        }
                        items(group.rows, key = { it.id }) { row -> RunRow(row, row.id in state.expanded) { vm.toggleExpanded(row.id) } }
                    }
                    item(key = "foot") {
                        if (state.endReached) {
                            Text(
                                stringResource(R.string.history_end),
                                style = SecreType.bodySmall,
                                color = colors.onSurfaceVariant,
                                textAlign = TextAlign.Center,
                                modifier = Modifier.fillMaxWidth().padding(vertical = 12.dp),
                            )
                        } else if (state.loadingMore) {
                            StateBox(StateKind.Loading, stringResource(R.string.history_loading))
                        } else if (state.loadMoreFailed) {
                            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                                TextAction(stringResource(R.string.load_retry), vm::loadMore)
                            }
                        }
                    }
                }
            }
        }
    }
}

private const val LOAD_AHEAD = 5

@Composable
private fun FilterRow(state: RunHistoryUiState, vm: RunHistoryViewModel) {
    val colors = LocalSecreColors.current
    Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Row(
                Modifier.heightIn(min = 48.dp).clip(SecreShapes.chip),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Row(
                    Modifier
                        .heightIn(min = 36.dp)
                        .clip(SecreShapes.chip)
                        .background(colors.surface)
                        .clickable(role = Role.Button, onClick = vm::openPicker)
                        .padding(start = 14.dp, end = if (state.rule == null) 14.dp else 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        state.ruleTitle ?: stringResource(R.string.history_all_rules),
                        style = SecreType.caption,
                        color = colors.onSurface,
                        maxLines = 1,
                        modifier = Modifier.widthIn(max = 220.dp),
                    )
                    if (state.rule != null) {
                        val clear = stringResource(R.string.history_clear_filter)
                        Box(
                            Modifier.size48().clickable(role = Role.Button, onClickLabel = clear) { vm.selectRule(null) },
                            contentAlignment = Alignment.Center,
                        ) { SecreIcon(R.drawable.ic_close, clear, colors.onSurface, size = 16.dp) }
                    }
                }
            }
        }
        val includeLabel = stringResource(R.string.history_include_all)
        Row(
            Modifier.fillMaxWidth().heightIn(min = 48.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(includeLabel, style = SecreType.bodySmall, color = colors.onSurface, modifier = Modifier.weight(1f).padding(start = 4.dp))
            RuleSwitch(state.includeAll, vm::setIncludeAll, includeLabel, description = includeLabel)
        }
    }
}

private fun Modifier.size48(): Modifier = this.heightIn(min = 48.dp).widthIn(min = 48.dp)

@Composable
private fun RunRow(row: RunRowUi, expanded: Boolean, onToggle: () -> Unit) {
    val colors = LocalSecreColors.current
    val badge = row.badge.tone.colors()
    val expandedText = stringResource(R.string.history_expanded)
    val collapsedText = stringResource(R.string.history_collapsed)
    Column(
        Modifier
            .fillMaxWidth()
            .clip(SecreShapes.listCard)
            .background(colors.surface)
            .clickable(role = Role.Button, onClick = onToggle)
            .semantics { stateDescription = if (expanded) expandedText else collapsedText }
            .padding(SecreDimens.listCardPadding),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(row.time, style = SecreType.caption, color = colors.onSurfaceVariant, modifier = Modifier.widthIn(min = 40.dp))
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text(row.phrase, style = SecreType.itemTitle, color = colors.onSurface)
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        row.ruleTitle,
                        style = SecreType.bodySmall,
                        color = colors.onSurfaceVariant,
                        maxLines = 1,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    Badge(row.badge.label.text(), container = badge.container, content = badge.content)
                    if (row.late) Badge(stringResource(R.string.history_late), container = colors.surfaceChip, content = colors.onSurfaceVariant)
                }
                row.suppressedLine?.let { Text(it.text(), style = SecreType.bodySmall, color = colors.onSurfaceVariant) }
                if (expanded) Expanded(row.expanded)
            }
        }
    }
}

@Composable
private fun Expanded(details: RunExpandedUi) {
    val colors = LocalSecreColors.current
    val mono = SecreType.bodySmall.copy(fontFamily = FontFamily.Monospace)
    Column(Modifier.fillMaxWidth().padding(top = 4.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            "${stringResource(R.string.history_event_label)}: ${details.eventLine.text()}",
            style = SecreType.bodySmall,
            color = colors.onSurface,
        )
        if (details.actions.isEmpty()) {
            Text(stringResource(R.string.history_no_actions), style = SecreType.bodySmall, color = colors.onSurfaceVariant)
        }
        details.actions.forEach { action ->
            Column {
                Text(stringResource(R.string.history_action_line, action.action, action.status.text()), style = SecreType.bodySmall, color = colors.onSurface)
                action.error?.let { Text(it, style = mono, color = colors.onSurface) }
            }
        }
        details.error?.let { Text(it, style = mono, color = colors.onSurface) }
        details.skippedBy?.let { Text(it.text(), style = SecreType.bodySmall, color = colors.onSurface) }
    }
}

@Composable
private fun RulePicker(state: RunHistoryUiState, vm: RunHistoryViewModel) {
    val colors = LocalSecreColors.current
    SecreSheet(onDismiss = vm::closePicker) {
        Text(stringResource(R.string.history_picker_title), style = SecreType.cardTitle, color = colors.onSurface, modifier = Modifier.padding(vertical = 8.dp))
        PickerOption(stringResource(R.string.history_all_rules), state.rule == null) { vm.selectRule(null) }
        if (state.pickerRules.isEmpty()) {
            Text(stringResource(R.string.history_picker_empty), style = SecreType.bodySmall, color = colors.onSurfaceVariant, modifier = Modifier.padding(vertical = 12.dp))
        }
        state.pickerRules.forEach { rule -> PickerOption(rule.title, state.rule == rule.id) { vm.selectRule(rule.id) } }
    }
}

@Composable
private fun PickerOption(label: String, selected: Boolean, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    Row(
        Modifier.fillMaxWidth().heightIn(min = 52.dp).clickable(role = Role.RadioButton, onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            label,
            style = if (selected) SecreType.itemTitle else SecreType.body,
            color = colors.onSurface,
            modifier = Modifier.weight(1f),
        )
        if (selected) SecreIcon(R.drawable.ic_check, null, colors.onSurface)
    }
}
