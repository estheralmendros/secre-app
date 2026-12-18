package es.secre.ui.today

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.nav.LocalSnackbarHost
import es.secre.nav.LocalTabBottomPadding
import es.secre.nav.LocalTabReselect
import es.secre.nav.TabKey
import es.secre.ui.common.openExternal
import es.secre.ui.common.text
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.HeroCard
import es.secre.ui.components.MiniCard
import es.secre.ui.components.MiniKind
import es.secre.ui.components.RoundIconButton
import es.secre.ui.components.ScreenHeader
import es.secre.ui.components.SecreBubble
import es.secre.ui.components.SenderTile
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.components.TextAction
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType
import kotlinx.coroutines.launch

/** Navigation callbacks of Hoy; wired in `SecreNavHost`. */
class TodayActions(
    val onSettings: () -> Unit,
    val onMode: () -> Unit,
    val onAllVip: () -> Unit,
    val onEmail: (Long) -> Unit,
    val onRelated: () -> Unit,
)

@Composable
fun TodayScreen(graph: AppGraph, actions: TodayActions) {
    val vm: TodayViewModel = viewModel(
        factory = viewModelFactory {
            initializer {
                TodayViewModel(ApiTodayData(graph.api), graph.clock, graph.relatedMemory) { graph.refresh.register("today", it) }
            }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()
    TodayContent(state, actions, vm::retry)
}

@Composable
fun TodayContent(state: TodayUiState, actions: TodayActions, onRetry: () -> Unit) {
    val listState = rememberLazyListState()
    val reselects = LocalTabReselect.current
    LaunchedEffect(reselects) { reselects.collect { if (it == TabKey.TODAY) listState.animateScrollToItem(0) } }
    val context = LocalContext.current
    val snackbar = LocalSnackbarHost.current
    val scope = rememberCoroutineScope()
    val noApp = stringResource(R.string.open_link_failed)
    val openLink: (String) -> Unit = { url ->
        if (!openExternal(context, url)) scope.launch { snackbar.showSnackbar(noApp, duration = SnackbarDuration.Short) }
    }

    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        ScreenHeader(
            stringResource(R.string.screen_today),
            action = { RoundIconButton(R.drawable.ic_settings, stringResource(R.string.settings_action), actions.onSettings) },
        )
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, bottom = LocalTabBottomPadding.current),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.heroGap),
        ) {
            item { BannerSlot() }
            when {
                state.loading -> items(3) { StateBox(StateKind.Loading, stringResource(R.string.today_loading)) }
                state.error != null -> item {
                    StateBox(
                        StateKind.Error,
                        state.error.text(),
                        actionLabel = stringResource(R.string.load_retry),
                        onAction = onRetry,
                    )
                }
                else -> content(state, actions, openLink)
            }
        }
    }
}

private fun androidx.compose.foundation.lazy.LazyListScope.content(
    state: TodayUiState,
    actions: TodayActions,
    openLink: (String) -> Unit,
) {
    state.modeChip?.let { chip -> item { ModeChip(chip, actions.onMode) } }
    item { SecreBubble(state.summary.toAnnotated()) }
    state.hero?.let { hero ->
        item {
            HeroCard(
                label = stringResource(R.string.today_hero_label, hero.time),
                title = hero.title,
                detail = hero.detail,
                buttonText = hero.relatedCount.takeIf { it > 0 }
                    ?.let { pluralStringResource(R.plurals.today_related_button, it, it) },
                onButton = actions.onRelated,
                onClick = hero.htmlLink?.let { link -> { openLink(link) } },
                onClickLabel = stringResource(R.string.today_hero_open),
            )
        }
    }
    if (state.calendarEnabled) {
        item {
            Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(SecreDimens.heroGap)) {
                val slot = state.freeSlot
                MiniCard(
                    MiniKind.FreeSlot,
                    stringResource(R.string.today_free_label),
                    slot?.duration ?: stringResource(R.string.today_free_none),
                    Modifier.weight(1f).fillMaxHeight(),
                    detail = slot?.interval,
                )
                val event = state.nextEvent
                MiniCard(
                    MiniKind.Event,
                    event?.time ?: stringResource(R.string.today_event_label),
                    event?.title ?: stringResource(R.string.today_event_none),
                    Modifier.weight(1f).fillMaxHeight(),
                    detail = event?.location,
                )
            }
        }
    }
    item { VipCard(state.vip, actions) }
}

@Composable
private fun ModeChip(chip: ModeChipUi, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    val text = when (chip.kind) {
        ModeChipKind.AUTO -> stringResource(R.string.today_mode_auto, chip.name)
        ModeChipKind.MANUAL_UNTIL -> stringResource(R.string.today_mode_manual_until, chip.name, chip.until.orEmpty())
        ModeChipKind.MANUAL -> stringResource(R.string.today_mode_manual, chip.name)
        ModeChipKind.NONE -> stringResource(R.string.today_mode_none)
    }
    Box(
        Modifier
            .heightIn(min = SecreDimens.chip)
            .clip(SecreShapes.chip)
            .background(colors.surface)
            .clickable(onClickLabel = stringResource(R.string.today_mode_change), role = Role.Button, onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 6.dp),
        contentAlignment = Alignment.CenterStart,
    ) {
        Text(text, style = SecreType.caption, color = colors.onSurface)
    }
}

@Composable
private fun VipCard(rows: List<VipRowUi>, actions: TodayActions) {
    val colors = LocalSecreColors.current
    Column(
        Modifier.fillMaxWidth().clip(SecreShapes.heroCard).background(colors.surface).padding(vertical = 8.dp),
    ) {
        Row(
            Modifier.fillMaxWidth().padding(start = SecreDimens.cardPadding, end = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                stringResource(R.string.today_vip_title),
                style = SecreType.cardTitle,
                color = colors.onSurface,
                modifier = Modifier.weight(1f, fill = false),
            )
            TextAction(stringResource(R.string.today_vip_all), actions.onAllVip)
        }
        if (rows.isEmpty()) {
            Text(
                stringResource(R.string.today_vip_empty),
                style = SecreType.body,
                color = colors.onSurfaceVariant,
                modifier = Modifier.padding(SecreDimens.cardPadding).semantics(mergeDescendants = true) {},
            )
        } else {
            rows.forEach { VipRow(it) { actions.onEmail(it.id) } }
        }
    }
}

@Composable
private fun VipRow(row: VipRowUi, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(role = Role.Button, onClick = onClick)
            .semantics(mergeDescendants = true) {}
            .padding(horizontal = SecreDimens.cardPadding, vertical = 8.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        SenderTile(row.initials, row.tone)
        Column(Modifier.weight(1f)) {
            Text(row.sender, style = SecreType.itemTitle, color = colors.onSurface, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(row.subject.ifBlank { stringResource(R.string.inbox_no_subject) }, style = SecreType.bodySmall, color = colors.onSurfaceVariant, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Text(row.time, style = SecreType.meta, color = colors.onSurfaceVariant, maxLines = 1)
    }
}
