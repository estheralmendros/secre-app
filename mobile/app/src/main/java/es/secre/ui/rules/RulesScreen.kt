package es.secre.ui.rules

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentHeight
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.domain.TriggerIcon
import es.secre.nav.LocalSnackbarHost
import es.secre.nav.LocalTabBottomPadding
import es.secre.nav.LocalTabReselect
import es.secre.nav.TabKey
import es.secre.ui.common.LoadError
import es.secre.ui.common.text
import es.secre.ui.components.AvatarTile
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.Badge
import es.secre.ui.components.CardLine
import es.secre.ui.components.ListCard
import es.secre.ui.components.PillButton
import es.secre.ui.components.RuleSwitch
import es.secre.ui.components.ScreenHeader
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.components.colors
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Navigation callbacks of Reglas; wired in `SecreNavHost`. */
class RulesActions(
    val onNew: () -> Unit,
    val onEdit: (String) -> Unit,
    val onInvalid: (String) -> Unit,
    val onHistory: () -> Unit,
)

@Composable
fun RulesScreen(graph: AppGraph, actions: RulesActions) {
    val vm: RulesViewModel = viewModel(
        factory = viewModelFactory {
            initializer { RulesViewModel(ApiRulesData(graph.api), graph.clock) { graph.refresh.register("rules", it) } }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()

    val snackbar = LocalSnackbarHost.current
    val noNetwork = stringResource(R.string.load_error_no_network)
    val unreachable = stringResource(R.string.load_error_unreachable)
    val unexpected = stringResource(R.string.load_error_unexpected)
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            when (event) {
                is RulesEvent.ToggleFailed -> snackbar.showSnackbar(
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
    RulesContent(state, actions, vm::toggle, vm::retry)
}

@Composable
fun RulesContent(state: RulesUiState, actions: RulesActions, onToggle: (String) -> Unit, onRetry: () -> Unit) {
    val listState = rememberLazyListState()
    val reselects = LocalTabReselect.current
    LaunchedEffect(reselects) { reselects.collect { if (it == TabKey.RULES) listState.animateScrollToItem(0) } }
    val colors = LocalSecreColors.current

    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        ScreenHeader(
            stringResource(R.string.screen_rules),
            subtitle = state.subtitle.takeIf { !state.loading && state.error == null },
            action = { PillButton(stringResource(R.string.rules_new), actions.onNew, icon = R.drawable.ic_plus) },
        )
        LazyColumn(
            state = listState,
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, bottom = LocalTabBottomPadding.current),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.rulesGap),
        ) {
            item { BannerSlot() }
            when {
                state.loading -> items(3) { StateBox(StateKind.Loading, stringResource(R.string.rules_loading)) }
                state.error != null -> item {
                    StateBox(StateKind.Error, state.error.text(), actionLabel = stringResource(R.string.load_retry), onAction = onRetry)
                }
                else -> {
                    if (state.cards.isEmpty() && state.invalid.isEmpty()) {
                        item { StateBox(StateKind.Empty, stringResource(R.string.rules_empty)) }
                    }
                    items(state.cards, key = { "rule:${it.id}" }) { RuleCard(it, actions.onEdit, onToggle) }
                    if (state.invalid.isNotEmpty()) {
                        item(key = "invalid-caption") {
                            Text(
                                stringResource(R.string.rules_invalid_caption),
                                style = SecreType.caption,
                                color = colors.onSurfaceVariant,
                                modifier = Modifier.padding(start = 4.dp, top = 12.dp, bottom = 2.dp),
                            )
                        }
                        items(state.invalid, key = { "invalid:${it.file}" }) { InvalidCard(it, actions.onInvalid) }
                    }
                    item(key = "why") { WhyBox(state.why, actions.onHistory, Modifier.padding(top = 12.dp)) }
                }
            }
        }
    }
}

private fun TriggerIcon.drawable(): Int = when (this) {
    TriggerIcon.MAIL -> R.drawable.ic_mail
    TriggerIcon.CLOCK -> R.drawable.ic_clock
    TriggerIcon.CALENDAR -> R.drawable.ic_calendar
    TriggerIcon.WIFI -> R.drawable.ic_wifi
    TriggerIcon.MIC -> R.drawable.ic_mic
    TriggerIcon.RULES -> R.drawable.ic_rules
}

@Composable
private fun RuleCard(card: RuleCardUi, onEdit: (String) -> Unit, onToggle: (String) -> Unit) {
    val tone = card.tile.tone.colors()
    ListCard(
        tile = { AvatarTile(tone.container, tone.content, icon = card.tile.icon.drawable()) },
        title = card.title,
        // D15: the disabled line keeps full text colour, so it is not "secondary".
        lines = listOf(CardLine(card.statusLine, secondary = card.enabled, maxLines = 2)),
        onClick = { onEdit(card.id) },
        description = card.description,
        endInset = 52.dp,
        extra = if (card.dryRun) ({ Badge(stringResource(R.string.rules_badge_dry_run)) }) else null,
        menu = {
            Box(Modifier.fillMaxWidth().padding(top = 10.dp, end = 8.dp), contentAlignment = Alignment.TopEnd) {
                RuleSwitch(card.enabled, { onToggle(card.id) }, card.title)
            }
        },
    )
}

@Composable
private fun InvalidCard(card: InvalidCardUi, onOpen: (String) -> Unit) {
    val colors = LocalSecreColors.current
    ListCard(
        tile = { AvatarTile(colors.peach, colors.onPeach, icon = R.drawable.ic_alert) },
        title = card.file,
        lines = listOf(CardLine(card.text, maxLines = 2)),
        onClick = { onOpen(card.file) },
        description = "${card.file}. ${card.text}",
    )
}

@Composable
private fun WhyBox(rows: List<WhyRowUi>, onHistory: () -> Unit, modifier: Modifier = Modifier) {
    val colors = LocalSecreColors.current
    Column(
        modifier.fillMaxWidth().clip(SecreShapes.heroCard).background(colors.lilac).padding(SecreDimens.cardPadding),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
            Text(
                stringResource(R.string.rules_why_title),
                style = SecreType.itemTitle,
                color = colors.onLilac,
                modifier = Modifier.weight(1f).padding(end = 8.dp),
            )
            Text(
                stringResource(R.string.rules_why_history),
                style = SecreType.caption.copy(textDecoration = TextDecoration.Underline),
                color = colors.onLilac,
                modifier = Modifier
                    .heightIn(min = 48.dp)
                    .wrapContentHeight(Alignment.CenterVertically)
                    .clickable(role = Role.Button, onClick = onHistory)
                    .padding(horizontal = 4.dp),
            )
        }
        if (rows.isEmpty()) {
            Text(stringResource(R.string.rules_why_empty), style = SecreType.bodySmall, color = colors.onLilac)
        } else {
            rows.forEach { row ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(row.time, style = SecreType.caption, color = colors.onLilac, modifier = Modifier.widthIn(min = 36.dp))
                    Text(row.phrase, style = SecreType.bodySmall, color = colors.onLilac, modifier = Modifier.weight(1f))
                }
            }
        }
    }
}
