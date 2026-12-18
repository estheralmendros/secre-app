package es.secre.ui.editor

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextRange
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.nav.LocalSnackbarHost
import es.secre.ui.common.text
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.PillButton
import es.secre.ui.components.RoundIconButton
import es.secre.ui.components.ScreenHeader
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.components.TextAction
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType
import java.util.Locale
import kotlinx.coroutines.launch

private val CODE_FONT_SIZE = 13.sp
private val CODE_LINE_HEIGHT = 19.sp

/** Rule editor (prd4 section 4). [id] = existing rule, [invalidFile] = a broken file, both null = new rule. */
@Composable
fun RuleEditorScreen(
    graph: AppGraph,
    id: String?,
    invalidFile: String?,
    onBack: () -> Unit,
    onHistory: (String) -> Unit,
) {
    val vm: RuleEditorViewModel = viewModel(
        factory = viewModelFactory {
            initializer { RuleEditorViewModel(ApiRuleEditorData(graph.api), id, invalidFile) { graph.refresh.register("editor", it) } }
        },
    )
    LifecycleResumeEffect(vm) {
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    val state by vm.state.collectAsStateWithLifecycle()

    val snackbar = LocalSnackbarHost.current
    val saved = stringResource(R.string.editor_saved)
    val created = stringResource(R.string.editor_created)
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            when (event) {
                is EditorEvent.Saved -> {
                    // The snackbar must outlive this screen: it is shown after going back to Reglas.
                    graph.scope.launch { snackbar.showSnackbar(if (event.created) created else saved, duration = SnackbarDuration.Short) }
                    onBack()
                }
                EditorEvent.Close -> onBack()
            }
        }
    }
    BackHandler { vm.requestBack() }

    RuleEditorContent(state, vm, onHistory)
    if (state.confirmDiscard) {
        AlertDialog(
            onDismissRequest = vm::keepEditing,
            title = { Text(stringResource(R.string.editor_discard_title)) },
            confirmButton = { TextAction(stringResource(R.string.editor_discard), vm::discard) },
            dismissButton = { TextAction(stringResource(R.string.editor_keep_editing), vm::keepEditing) },
        )
    }
    if (state.confirmPi) {
        AlertDialog(
            onDismissRequest = vm::cancelPiVersion,
            title = { Text(stringResource(R.string.editor_pi_confirm_title)) },
            text = { Text(stringResource(R.string.editor_pi_confirm_text)) },
            confirmButton = { TextAction(stringResource(R.string.editor_pi_replace), vm::confirmPiVersion) },
            dismissButton = { TextAction(stringResource(R.string.editor_pi_cancel), vm::cancelPiVersion) },
        )
    }
}

@Composable
private fun RuleEditorContent(state: RuleEditorUiState, vm: RuleEditorViewModel, onHistory: (String) -> Unit) {
    val colors = LocalSecreColors.current
    Column(Modifier.fillMaxSize().statusBarsPadding().imePadding()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            RoundIconButton(R.drawable.ic_back, stringResource(R.string.back), vm::requestBack, Modifier.padding(start = 8.dp))
            Box(Modifier.weight(1f)) {
                ScreenHeader(
                    if (state.isNew) stringResource(R.string.editor_title_new) else stringResource(R.string.editor_title, state.ruleId),
                    action = { PillButton(stringResource(R.string.editor_save), vm::save, enabled = state.canSave) },
                )
            }
        }
        Column(
            Modifier.weight(1f).padding(horizontal = SecreDimens.screenX),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap),
        ) {
            BannerSlot()
            when {
                state.loading -> StateBox(StateKind.Loading, stringResource(R.string.editor_loading))
                state.loadError != null -> StateBox(
                    StateKind.Error, state.loadError.text(), actionLabel = stringResource(R.string.load_retry), onAction = vm::retry,
                )
                state.missing -> StateBox(StateKind.Empty, stringResource(R.string.editor_missing))
                else -> Body(state, vm, Modifier.weight(1f), onHistory)
            }
        }
        Text(
            stringResource(R.string.editor_footer),
            style = SecreType.meta,
            color = colors.onSurfaceVariant,
            textAlign = TextAlign.Center,
            modifier = Modifier.fillMaxWidth().padding(horizontal = SecreDimens.screenX, vertical = 8.dp).navigationBarsPadding(),
        )
    }
}

@Composable
private fun Body(state: RuleEditorUiState, vm: RuleEditorViewModel, modifier: Modifier, onHistory: (String) -> Unit) {
    val colors = LocalSecreColors.current
    var field by remember { mutableStateOf(TextFieldValue(state.text)) }
    LaunchedEffect(state.text) { if (field.text != state.text) field = TextFieldValue(state.text) }
    val update: (TextFieldValue) -> Unit = {
        field = it
        vm.onTextChange(it.text)
    }

    Column(modifier, verticalArrangement = Arrangement.spacedBy(SecreDimens.listGap)) {
        if (state.piBanner) PiBanner(vm::askPiVersion)
        state.error?.let { ErrorPanel(it) }
        if (state.isNew) IdField(state, vm::onIdChange)
        CodeEditor(field, update, state.highlightLine, Modifier.weight(1f))
        if (state.showSize) {
            Text(
                if (state.tooLarge) stringResource(R.string.editor_too_large)
                else stringResource(R.string.editor_size, String.format(Locale.forLanguageTag("es"), "%.1f", state.bytes / 1024.0)),
                style = SecreType.meta,
                color = colors.onSurface,
                modifier = Modifier.padding(horizontal = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
        KeyRow(field, update)
        if (!state.isNew) {
            Box(
                Modifier.heightIn(min = 48.dp).clickable(role = Role.Button) { onHistory(state.ruleId) }.padding(horizontal = 4.dp),
                contentAlignment = Alignment.CenterStart,
            ) {
                Text(
                    stringResource(R.string.editor_history),
                    style = SecreType.caption.copy(textDecoration = TextDecoration.Underline),
                    color = colors.onSurface,
                )
            }
        }
    }
}

@Composable
private fun PiBanner(onView: () -> Unit) {
    val colors = LocalSecreColors.current
    Column(
        Modifier.fillMaxWidth().clip(SecreShapes.listCard).background(colors.lilac).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(stringResource(R.string.editor_pi_changed), style = SecreType.bodySmall, color = colors.onLilac)
        PillButton(stringResource(R.string.editor_pi_view), onView)
    }
}

@Composable
private fun ErrorPanel(error: EditorError) {
    val colors = LocalSecreColors.current
    Column(
        Modifier
            .fillMaxWidth()
            .clip(SecreShapes.listCard)
            .background(colors.peach)
            .padding(14.dp)
            .semantics { liveRegion = LiveRegionMode.Polite },
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        when (error) {
            is EditorError.Invalid -> {
                val title = stringResource(R.string.editor_error_title)
                Text(
                    error.line?.let { "$title · ${stringResource(R.string.editor_error_line, it)}" } ?: title,
                    style = SecreType.itemTitle,
                    color = colors.onPeach,
                )
                if (error.detail.isNotBlank()) {
                    Text(error.detail, style = SecreType.bodySmall.copy(fontFamily = FontFamily.Monospace), color = colors.onPeach)
                }
            }
            is EditorError.Mismatch -> {
                Text(stringResource(R.string.editor_error_mismatch_title), style = SecreType.itemTitle, color = colors.onPeach)
                Text(error.message, style = SecreType.bodySmall, color = colors.onPeach)
            }
            is EditorError.Failed -> {
                Text(stringResource(R.string.editor_error_failed_title), style = SecreType.itemTitle, color = colors.onPeach)
                Text(error.error.text(), style = SecreType.bodySmall, color = colors.onPeach)
            }
        }
    }
}

@Composable
private fun IdField(state: RuleEditorUiState, onChange: (String) -> Unit) {
    val colors = LocalSecreColors.current
    val idLabel = stringResource(R.string.editor_id_label)
    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(stringResource(R.string.editor_id_label), style = SecreType.caption, color = colors.onSurfaceVariant, modifier = Modifier.padding(start = 4.dp))
        Box(
            Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(SecreShapes.listCard).background(colors.surface).padding(horizontal = 16.dp),
            contentAlignment = Alignment.CenterStart,
        ) {
            val style = SecreType.body.copy(fontFamily = FontFamily.Monospace, color = colors.onSurface)
            if (state.idText.isEmpty()) {
                Text(stringResource(R.string.editor_id_hint), style = style, color = colors.onSurfaceVariant)
            }
            BasicTextField(
                value = state.idText,
                onValueChange = onChange,
                textStyle = style,
                singleLine = true,
                cursorBrush = SolidColor(colors.accent),
                keyboardOptions = NO_ASSIST.copy(imeAction = ImeAction.Next),
                modifier = Modifier.fillMaxWidth().semantics { contentDescription = idLabel },
            )
        }
        state.idProblem.messageRes()?.let {
            Text(
                stringResource(it),
                style = SecreType.bodySmall,
                color = colors.onSurface,
                modifier = Modifier.padding(horizontal = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
    }
}

private val NO_ASSIST = KeyboardOptions(
    capitalization = KeyboardCapitalization.None,
    autoCorrectEnabled = false,
)

/** Monospace 13/19 editor with a line-number gutter, horizontal scroll and the error line highlighted. */
@Composable
private fun CodeEditor(value: TextFieldValue, onChange: (TextFieldValue) -> Unit, highlightLine: Int?, modifier: Modifier) {
    val colors = LocalSecreColors.current
    val density = LocalDensity.current
    val textLabel = stringResource(R.string.editor_text_label)
    val lineDp = with(density) { CODE_LINE_HEIGHT.toDp() }
    val style = TextStyle(fontFamily = FontFamily.Monospace, fontSize = CODE_FONT_SIZE, lineHeight = CODE_LINE_HEIGHT, color = colors.onSurface)
    val lines = value.text.count { it == '\n' } + 1
    val gutter = remember(lines) { (1..lines).joinToString("\n") }
    val vScroll = rememberScrollState()
    val hScroll = rememberScrollState()

    LaunchedEffect(highlightLine) {
        if (highlightLine != null) {
            val target = with(density) { (lineDp * (highlightLine - 1) - 48.dp).toPx() }
            vScroll.animateScrollTo(target.toInt().coerceAtLeast(0))
        }
    }

    Box(modifier.fillMaxWidth().clip(SecreShapes.listCard).background(colors.surface)) {
        Box(Modifier.fillMaxSize().verticalScroll(vScroll)) {
            if (highlightLine != null && highlightLine in 1..lines) {
                Box(
                    Modifier
                        .offset(y = 12.dp + lineDp * (highlightLine - 1))
                        .fillMaxWidth()
                        .height(lineDp)
                        .background(colors.peach),
                )
            }
            Row(Modifier.padding(vertical = 12.dp)) {
                Column(Modifier.width(44.dp).padding(end = 8.dp), horizontalAlignment = Alignment.End) {
                    Text(gutter, style = style.copy(color = colors.onSurfaceVariant), textAlign = TextAlign.End)
                }
                Box(Modifier.weight(1f).horizontalScroll(hScroll)) {
                    BasicTextField(
                        value = value,
                        onValueChange = onChange,
                        textStyle = style,
                        cursorBrush = SolidColor(colors.accent),
                        keyboardOptions = NO_ASSIST,
                        modifier = Modifier.defaultMinSize(minWidth = 240.dp, minHeight = 160.dp).padding(end = 16.dp).semantics {
                            contentDescription = textLabel
                        },
                    )
                }
            }
        }
    }
}

@Composable
private fun KeyRow(field: TextFieldValue, onChange: (TextFieldValue) -> Unit) {
    val colors = LocalSecreColors.current
    val tabLabel = stringResource(R.string.editor_key_tab_description)
    val keys = listOf(
        Triple(stringResource(R.string.editor_key_tab), "  ", tabLabel),
        Triple(stringResource(R.string.editor_key_dash), "-", null),
        Triple(stringResource(R.string.editor_key_colon), ":", null),
        Triple(stringResource(R.string.editor_key_braces), "{{  }}", null),
    )
    Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        keys.forEach { (label, snippet, description) ->
            Box(
                Modifier
                    .size48()
                    .clip(SecreShapes.chip)
                    .background(colors.surface)
                    .clickable(role = Role.Button) {
                        val cursor = if (snippet == "{{  }}") 3 else snippet.length
                        val result = TextInsert.apply(field.text, field.selection.start, field.selection.end, snippet, cursor)
                        onChange(TextFieldValue(result.text, TextRange(result.cursor)))
                    }
                    .semantics { if (description != null) contentDescription = description },
                contentAlignment = Alignment.Center,
            ) {
                Text(label, style = SecreType.button.copy(fontFamily = FontFamily.Monospace), color = colors.onSurface, modifier = Modifier.padding(horizontal = 16.dp))
            }
        }
    }
}

private fun Modifier.size48(): Modifier = this.heightIn(min = 48.dp).defaultMinSize(minWidth = 48.dp)
