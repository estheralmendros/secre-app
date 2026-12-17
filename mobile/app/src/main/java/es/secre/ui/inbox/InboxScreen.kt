package es.secre.ui.inbox

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarResult
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import androidx.lifecycle.createSavedStateHandle
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.core.api.Level
import es.secre.core.time.ClockTimes
import es.secre.nav.LocalSnackbarHost
import es.secre.nav.LocalTabBottomPadding
import es.secre.nav.LocalTabReselect
import es.secre.nav.TabKey
import es.secre.ui.common.LoadError
import es.secre.ui.common.text
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.RoundIconButton
import es.secre.ui.components.ScreenHeader
import es.secre.ui.components.SecreBubble
import es.secre.ui.components.SegmentedControl
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.theme.SecreDimens

/** Navigation callbacks of Bandeja; wired in `SecreNavHost`. */
class InboxActions(
    val onEmail: (Long) -> Unit,
    val onLists: () -> Unit,
    val onPatterns: () -> Unit,
)

@Composable
fun InboxScreen(graph: AppGraph, level: String, actions: InboxActions) {
    val vm: InboxViewModel = viewModel(
        factory = viewModelFactory {
            initializer {
                InboxViewModel(ApiInboxData(graph.api), createSavedStateHandle(), level) { graph.refresh.register("inbox", it) }
            }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()
    val times = remember(graph.clock) { ClockTimes(graph.clock) }

    val snackbar = LocalSnackbarHost.current
    val done = stringResource(R.string.inbox_done)
    val undoLabel = stringResource(R.string.inbox_undo)
    val undone = stringResource(R.string.inbox_undone)
    val noNetwork = stringResource(R.string.load_error_no_network)
    val unreachable = stringResource(R.string.load_error_unreachable)
    val unexpected = stringResource(R.string.load_error_unexpected)
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            when (event) {
                is InboxEvent.Done -> {
                    val result = snackbar.showSnackbar(
                        done,
                        actionLabel = if (event.undo != null) undoLabel else null,
                        duration = SnackbarDuration.Long,
                    )
                    if (result == SnackbarResult.ActionPerformed) event.undo?.let(vm::undo)
                }
                InboxEvent.Undone -> snackbar.showSnackbar(undone, duration = SnackbarDuration.Short)
                is InboxEvent.Failed -> snackbar.showSnackbar(
                    when (val e = event.error) {
                        is LoadError.Message -> e.text
                        LoadError.NoNetwork -> noNetwork
                        LoadError.Unreachable -> unreachable
                        LoadError.Unexpected -> unexpected
                    },
                    duration = SnackbarDuration.Short,
                )
            }
        }
    }

    InboxContent(state, times, vm, actions)
    state.sheet?.let { sheet ->
        QuickActionsSheet(
            sheet = sheet,
            confirmDomain = state.confirmDomain,
            onAction = vm::onAction,
            onPattern = { vm.closeActions(); actions.onPatterns() },
            onConfirmDomain = vm::confirmDomainMute,
            onCancelDomain = vm::cancelDomainMute,
            onDismiss = vm::closeActions,
        )
    }
}

@Composable
private fun InboxContent(state: InboxUiState, times: ClockTimes, vm: InboxViewModel, actions: InboxActions) {
    val listState = rememberLazyListState()
    val reselects = LocalTabReselect.current
    LaunchedEffect(reselects) { reselects.collect { if (it == TabKey.INBOX) listState.animateScrollToItem(0) } }
    LaunchedEffect(state.segment) { listState.scrollToItem(0) }
    val emails by rememberUpdatedState(state.emails)
    LaunchedEffect(listState) {
        snapshotFlow { listState.layoutInfo.visibleItemsInfo.lastOrNull { it.key is Long }?.key as? Long }.collect { key ->
            val index = emails.indexOfFirst { it.id == key }
            if (key != null && index >= 0) vm.onVisibleIndex(index)
        }
    }

    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        ScreenHeader(
            stringResource(R.string.screen_inbox),
            action = { RoundIconButton(R.drawable.ic_lists, stringResource(R.string.inbox_lists_action), actions.onLists) },
        )
        SegmentedControl(
            options = state.segmentLabels,
            selected = Level.entries.indexOf(state.segment),
            onSelect = { vm.selectSegment(Level.entries[it]) },
            modifier = Modifier.padding(horizontal = SecreDimens.screenX, vertical = 4.dp),
        )
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, top = 8.dp, bottom = LocalTabBottomPadding.current),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap),
        ) {
            item { BannerSlot() }
            if (state.segment == Level.NOISE) {
                item { SecreBubble(AnnotatedString(stringResource(R.string.inbox_noise_bubble)), small = true) }
            }
            when {
                state.loading -> items(3) { StateBox(StateKind.Loading, stringResource(R.string.inbox_loading)) }
                state.error != null -> item {
                    StateBox(
                        StateKind.Error,
                        state.error.text(),
                        actionLabel = stringResource(R.string.load_retry),
                        onAction = vm::retry,
                    )
                }
                state.emails.isEmpty() -> item {
                    StateBox(
                        StateKind.Empty,
                        stringResource(
                            when (state.segment) {
                                Level.VIP -> R.string.inbox_empty_vip
                                Level.NORMAL -> R.string.inbox_empty_normal
                                Level.NOISE -> R.string.inbox_empty_noise
                            },
                        ),
                    )
                }
                else -> {
                    items(state.emails, key = { it.id }) { mail ->
                        EmailCard(mail, times, onClick = { actions.onEmail(mail.id) }, onMore = { vm.openActions(mail) })
                    }
                    if (state.loadingMore) item { StateBox(StateKind.Loading, stringResource(R.string.inbox_loading_more)) }
                }
            }
        }
    }
}
