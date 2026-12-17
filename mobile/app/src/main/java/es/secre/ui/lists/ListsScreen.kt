package es.secre.ui.lists

import androidx.compose.foundation.background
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
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.nav.LocalSnackbarHost
import es.secre.ui.common.LoadError
import es.secre.ui.common.text
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.PillButton
import es.secre.ui.components.RoundIconButton
import es.secre.ui.components.SecondaryHeader
import es.secre.ui.components.SecreBubble
import es.secre.ui.components.SegmentedControl
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.inbox.PublicDomainConfirm
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Listas (prd4 section 2): VIP, Silenciados and Patrones; [tab] is the route argument. */
@Composable
fun ListsScreen(graph: AppGraph, tab: String?, onBack: () -> Unit) {
    val vm: ListsViewModel = viewModel(
        factory = viewModelFactory {
            initializer { ListsViewModel(ApiListsData(graph.api), tab) { graph.refresh.register("lists", it) } }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()

    val snackbar = LocalSnackbarHost.current
    val added = stringResource(R.string.lists_added)
    val removed = stringResource(R.string.lists_removed)
    val undoLabel = stringResource(R.string.inbox_undo)
    val undone = stringResource(R.string.inbox_undone)
    val noNetwork = stringResource(R.string.load_error_no_network)
    val unreachable = stringResource(R.string.load_error_unreachable)
    val unexpected = stringResource(R.string.load_error_unexpected)
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            when (event) {
                ListsEvent.Added -> snackbar.showSnackbar(added, duration = SnackbarDuration.Short)
                is ListsEvent.Removed -> {
                    val result = snackbar.showSnackbar(
                        removed,
                        actionLabel = if (event.undo != null) undoLabel else null,
                        duration = SnackbarDuration.Long,
                    )
                    if (result == SnackbarResult.ActionPerformed) event.undo?.let(vm::undo)
                }
                ListsEvent.Undone -> snackbar.showSnackbar(undone, duration = SnackbarDuration.Short)
                is ListsEvent.Failed -> snackbar.showSnackbar(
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

    ListsContent(state, vm, onBack)
    state.confirmDomain?.let { PublicDomainConfirm(it, vm::confirmDomain, vm::cancelDomain) }
}

@Composable
private fun ListsContent(state: ListsUiState, vm: ListsViewModel, onBack: () -> Unit) {
    val monospace = state.tab == ListKind.PATTERNS
    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        SecondaryHeader(stringResource(R.string.screen_lists), onBack)
        SegmentedControl(
            options = state.labels,
            selected = ListKind.entries.indexOf(state.tab),
            onSelect = { vm.selectTab(ListKind.entries[it]) },
            modifier = Modifier.padding(horizontal = SecreDimens.screenX, vertical = 4.dp),
        )
        LazyColumn(
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, top = 8.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap),
        ) {
            item { BannerSlot() }
            item {
                SecreBubble(
                    AnnotatedString(
                        stringResource(
                            when (state.tab) {
                                ListKind.VIP -> R.string.lists_bubble_vip
                                ListKind.MUTED -> R.string.lists_bubble_muted
                                ListKind.PATTERNS -> R.string.lists_bubble_patterns
                            },
                        ),
                    ),
                    small = true,
                )
            }
            when {
                state.loading -> item { StateBox(StateKind.Loading, stringResource(R.string.lists_loading)) }
                state.error != null -> item {
                    StateBox(StateKind.Error, state.error.text(), actionLabel = stringResource(R.string.load_retry), onAction = vm::retry)
                }
                else -> {
                    item { AddRow(state, vm, monospace) }
                    if (state.showFilter) item { FilterField(state.filter, vm::setFilter) }
                    if (state.total == 0) {
                        item { StateBox(StateKind.Empty, stringResource(R.string.lists_empty)) }
                    } else if (state.rows.isEmpty()) {
                        item { StateBox(StateKind.Empty, stringResource(R.string.lists_filter_none)) }
                    } else {
                        items(state.rows, key = { it.value }) { row -> ValueRow(row, monospace, onRemove = { vm.remove(row.value) }) }
                    }
                }
            }
        }
    }
}

@Composable
private fun AddRow(state: ListsUiState, vm: ListsViewModel, monospace: Boolean) {
    val colors = LocalSecreColors.current
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            val hint = stringResource(
                when (state.tab) {
                    ListKind.VIP -> R.string.lists_field_vip
                    ListKind.MUTED -> R.string.lists_field_muted
                    ListKind.PATTERNS -> R.string.lists_field_patterns
                },
            )
            Box(Modifier.weight(1f)) {
                TextBox(state.input, vm::setInput, hint, monospace, ImeAction.Done, vm::add)
            }
            PillButton(stringResource(R.string.lists_add), vm::add, Modifier.heightIn(min = 48.dp))
        }
        state.addError?.let { error ->
            Text(
                when (error) {
                    is AddError.Server -> error.message
                    is AddError.Invalid -> stringResource(
                        when (error.problem) {
                            ValueProblem.EMPTY -> R.string.lists_err_empty
                            ValueProblem.NEEDS_ADDRESS -> R.string.lists_err_address
                            ValueProblem.NEEDS_DOMAIN -> R.string.lists_err_domain
                        },
                    )
                },
                style = SecreType.bodySmall,
                color = colors.onSurface,
                modifier = Modifier.padding(horizontal = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
    }
}

@Composable
private fun FilterField(value: String, onChange: (String) -> Unit) {
    TextBox(value, onChange, stringResource(R.string.lists_filter), monospace = false, ime = ImeAction.Search, onDone = {})
}

@Composable
private fun TextBox(
    value: String,
    onChange: (String) -> Unit,
    hint: String,
    monospace: Boolean,
    ime: ImeAction,
    onDone: () -> Unit,
) {
    val colors = LocalSecreColors.current
    val style = SecreType.body.let { if (monospace) it.copy(fontFamily = FontFamily.Monospace) else it }
    Box(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .clip(SecreShapes.listCard)
            .background(colors.surface)
            .padding(horizontal = 16.dp),
        contentAlignment = Alignment.CenterStart,
    ) {
        if (value.isEmpty()) Text(hint, style = style, color = colors.onSurfaceVariant, maxLines = 1)
        BasicTextField(
            value = value,
            onValueChange = onChange,
            singleLine = true,
            textStyle = style.copy(color = colors.onSurface),
            cursorBrush = SolidColor(colors.accent),
            keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.None, imeAction = ime, autoCorrectEnabled = false),
            keyboardActions = KeyboardActions(onDone = { onDone() }, onSearch = { onDone() }),
            modifier = Modifier.fillMaxWidth(),
        )
    }
}

@Composable
private fun ValueRow(row: ListRow, monospace: Boolean, onRemove: () -> Unit) {
    val colors = LocalSecreColors.current
    Row(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 56.dp)
            .clip(SecreShapes.listCard)
            .background(colors.surface)
            .padding(start = 16.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Text(
            row.value,
            style = SecreType.itemTitle.let { if (monospace) it.copy(fontFamily = FontFamily.Monospace) else it },
            color = colors.onSurface,
            modifier = Modifier.weight(1f).padding(vertical = 8.dp),
        )
        row.hint?.let {
            Text(
                stringResource(if (it == RowHint.ADDRESS) R.string.lists_hint_address else R.string.lists_hint_domain),
                style = SecreType.caption,
                color = colors.onSurfaceVariant,
            )
        }
        RoundIconButton(
            R.drawable.ic_close,
            stringResource(R.string.lists_remove, row.value),
            onRemove,
            container = colors.surface,
        )
    }
}
