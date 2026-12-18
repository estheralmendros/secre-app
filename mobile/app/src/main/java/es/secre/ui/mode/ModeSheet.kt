package es.secre.ui.mode

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.RadioButton
import androidx.compose.material3.RadioButtonDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalResources
import kotlinx.coroutines.launch
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontWeight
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
import es.secre.ui.components.PillButton
import es.secre.ui.components.SecreSheet
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.components.TextAction
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Sheet "Modo" (prd4 section 7), opened from the Hoy mode chip. */
@Composable
fun ModeSheet(graph: AppGraph, onDismiss: () -> Unit) {
    val vm: ModeViewModel = viewModel(
        factory = viewModelFactory {
            initializer { ModeViewModel(ApiModeData(graph.api), graph.clock) { graph.refresh.register("mode", it) } }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()
    val snackbar = LocalSnackbarHost.current
    val resources = LocalResources.current
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            // Close first: showSnackbar suspends until the snackbar goes away, and it must outlive the sheet.
            onDismiss()
            if (event is ModeEvent.Applied && event.capped) {
                val text = resources.getString(R.string.mode_capped, event.maxHours)
                graph.scope.launch { snackbar.showSnackbar(text) }
            }
        }
    }
    SecreSheet(onDismiss) {
        ModeSheetContent(state, vm::select, vm::selectDuration, vm::apply, vm::clear, vm::retry)
    }
}

@Composable
fun ModeSheetContent(
    state: ModeUiState,
    onSelect: (String) -> Unit,
    onDuration: (ModeDuration) -> Unit,
    onApply: () -> Unit,
    onClear: () -> Unit,
    onRetry: () -> Unit,
) {
    val colors = LocalSecreColors.current
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        when {
            state.loading -> StateBox(StateKind.Loading, stringResource(R.string.mode_loading))
            state.error != null -> StateBox(StateKind.Error, state.error.text(), actionLabel = stringResource(R.string.load_retry), onAction = onRetry)
            else -> {
                Text(headerText(state.header), style = SecreType.body.copy(fontWeight = FontWeight.Bold), color = colors.onSurface)
                state.header.autoName?.let {
                    Text(stringResource(R.string.mode_auto_would_be, it), style = SecreType.bodySmall, color = colors.onSurfaceVariant)
                }
                if (state.rows.isEmpty()) {
                    Text(stringResource(R.string.mode_none_configured), style = SecreType.body, color = colors.onSurfaceVariant)
                } else {
                    Column(Modifier.selectableGroup()) {
                        state.rows.forEach { row -> ModeRadioRow(row, row.id == state.selected) { onSelect(row.id) } }
                    }
                    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        ModeDuration.entries.forEach { d ->
                            DurationChip(durationLabel(d, state), d == state.duration) { onDuration(d) }
                        }
                    }
                    state.applyError?.let { Text(it.text(), style = SecreType.bodySmall, color = colors.onSurface) }
                    PillButton(
                        stringResource(R.string.mode_apply),
                        onApply,
                        modifier = Modifier.fillMaxWidth(),
                        enabled = state.canApply,
                    )
                }
                if (state.canClear) {
                    TextAction(stringResource(R.string.mode_back_to_auto), onClear, enabled = !state.applying)
                }
            }
        }
    }
}

@Composable
private fun headerText(h: ModeHeaderUi): String = when (h.kind) {
    ModeHeaderKind.AUTO -> stringResource(R.string.mode_now_auto, h.name)
    ModeHeaderKind.MANUAL ->
        if (h.until != null) stringResource(R.string.mode_now_manual_until, h.name, h.until)
        else stringResource(R.string.mode_now_manual, h.name)
    ModeHeaderKind.NONE -> stringResource(R.string.mode_now_none)
}

@Composable
private fun durationLabel(d: ModeDuration, state: ModeUiState): String = when (d) {
    ModeDuration.HOUR_1 -> stringResource(R.string.mode_duration_1h)
    ModeDuration.HOURS_2 -> stringResource(R.string.mode_duration_2h)
    ModeDuration.TOMORROW ->
        stringResource(if (state.tomorrowIsToday) R.string.mode_duration_until_eight else R.string.mode_duration_tomorrow)
    ModeDuration.MAX -> stringResource(R.string.mode_duration_max, state.maxHours)
}

@Composable
private fun ModeRadioRow(row: ModeRowUi, selected: Boolean, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    Row(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 56.dp)
            .selectable(selected = selected, role = Role.RadioButton, onClick = onClick),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        RadioButton(
            selected = selected,
            onClick = null,
            colors = RadioButtonDefaults.colors(selectedColor = colors.accent, unselectedColor = colors.onSurfaceVariant),
        )
        Column(Modifier.weight(1f)) {
            Text(row.name, style = SecreType.body.copy(fontWeight = FontWeight.SemiBold), color = colors.onSurface)
            priorityText(row.priority)?.let { Text(it, style = SecreType.bodySmall, color = colors.onSurfaceVariant) }
        }
    }
}

@Composable
private fun priorityText(p: ModePriority): String? = when (p) {
    ModePriority.ALL -> stringResource(R.string.mode_priority_all)
    ModePriority.ALMOST_ALL -> stringResource(R.string.mode_priority_almost_all)
    ModePriority.NORMAL_UP -> stringResource(R.string.mode_priority_normal)
    ModePriority.IMPORTANT_ONLY -> stringResource(R.string.mode_priority_important)
    ModePriority.URGENT_ONLY -> stringResource(R.string.mode_priority_urgent)
    ModePriority.UNKNOWN -> null
}

/** 48 dp touch target around a 36 dp pill. */
@Composable
private fun DurationChip(label: String, active: Boolean, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    Box(
        Modifier.heightIn(min = 48.dp).selectable(selected = active, role = Role.RadioButton, onClick = onClick),
        contentAlignment = Alignment.Center,
    ) {
        Box(
            Modifier
                .heightIn(min = 36.dp)
                .clip(SecreShapes.chip)
                .background(if (active) colors.onLilac else colors.surfaceChip)
                .padding(horizontal = 14.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                label,
                style = SecreType.caption.copy(fontWeight = FontWeight.Bold),
                color = if (active) colors.lilac else colors.onSurface,
                maxLines = 1,
            )
        }
    }
}
