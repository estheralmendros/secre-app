package es.secre.ui.voice

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.core.app.ActivityCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.R
import es.secre.core.api.VoiceAnswer
import es.secre.core.speech.AndroidDictation
import es.secre.ui.common.text
import es.secre.ui.components.PillButton
import es.secre.ui.components.RoundIconButton
import es.secre.ui.components.SecreBubble
import es.secre.ui.components.SecreSheet
import es.secre.ui.components.TextAction
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Sheet "Dictar" (prd4 section 6). [autoStart] comes from `secre://voice?autostart=true`. */
@Composable
fun VoiceSheet(graph: AppGraph, autoStart: Boolean, onDismiss: () -> Unit, onHistory: () -> Unit) {
    val context = LocalContext.current
    val appContext = context.applicationContext
    val vm: VoiceViewModel = viewModel(
        factory = viewModelFactory {
            initializer { VoiceViewModel(ApiVoiceData(graph.api), AndroidDictation(appContext)) }
        },
    )
    val state by vm.state.collectAsStateWithLifecycle()

    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        val activity = context as? Activity
        val permanent = !granted && activity != null &&
            !ActivityCompat.shouldShowRequestPermissionRationale(activity, Manifest.permission.RECORD_AUDIO)
        vm.onPermissionResult(granted, permanent)
    }
    fun hasPermission() = ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    LaunchedEffect(vm) {
        vm.effects.collect { if (it == VoiceEffect.RequestPermission) permission.launch(Manifest.permission.RECORD_AUDIO) }
    }
    LaunchedEffect(autoStart) { if (autoStart) vm.autostart(hasPermission()) }

    SecreSheet(onDismiss) {
        VoiceSheetContent(
            state = state,
            onMic = { vm.onMic(hasPermission()) },
            onType = vm::onType,
            onSubmit = vm::submit,
            onRetry = vm::retry,
            onDownload = vm::downloadModel,
            onAllowMic = { vm.onMic(hasPermission()) },
            onOpenSettings = {
                context.startActivity(
                    Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", context.packageName, null))
                        .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
                )
            },
            onHistory = onHistory,
            onClose = onDismiss,
        )
    }
}

@Composable
fun VoiceSheetContent(
    state: VoiceSheetState,
    onMic: () -> Unit,
    onType: () -> Unit,
    onSubmit: (String) -> Unit,
    onRetry: () -> Unit,
    onDownload: () -> Unit,
    onAllowMic: () -> Unit,
    onOpenSettings: () -> Unit,
    onHistory: () -> Unit,
    onClose: () -> Unit,
) {
    val colors = LocalSecreColors.current
    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Column(
            Modifier.fillMaxWidth().semantics { liveRegion = LiveRegionMode.Polite },
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            when (state) {
                VoiceSheetState.Idle -> Bubble(stringResource(R.string.voice_idle))
                is VoiceSheetState.Listening -> Listening(state.partial)
                is VoiceSheetState.Sending -> {
                    UserBubble(state.text)
                    Bubble(stringResource(R.string.voice_thinking))
                }
                is VoiceSheetState.Answered -> Answered(state, onSubmit, onHistory)
                VoiceSheetState.NoSpeech -> Bubble(stringResource(R.string.voice_no_speech))
                VoiceSheetState.RecognizerFailed -> Bubble(stringResource(R.string.voice_recognizer_failed))
                is VoiceSheetState.NeedsPermission -> {
                    Bubble(stringResource(R.string.voice_permission_rationale))
                    if (state.permanentlyDenied) {
                        PillButton(stringResource(R.string.voice_open_settings), onOpenSettings)
                    } else {
                        PillButton(stringResource(R.string.voice_allow_mic), onAllowMic)
                    }
                }
                VoiceSheetState.ModelMissing -> {
                    Bubble(stringResource(R.string.voice_model_missing))
                    PillButton(stringResource(R.string.voice_download_model), onDownload)
                }
                VoiceSheetState.ModelDownloading -> Bubble(stringResource(R.string.voice_model_downloading))
                is VoiceSheetState.Failed -> {
                    UserBubble(state.text)
                    Bubble(state.error.text())
                    PillButton(stringResource(R.string.load_retry), onRetry)
                }
                is VoiceSheetState.Invalid -> {
                    UserBubble(state.text)
                    Bubble(state.message)
                }
                VoiceSheetState.Typing -> Unit
            }
        }
        if (state is VoiceSheetState.Typing) TypeField(onSubmit)
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            RoundIconButton(
                R.drawable.ic_mic,
                stringResource(if (state is VoiceSheetState.Listening) R.string.voice_listening_again else R.string.voice_mic),
                onMic,
                container = colors.accent,
                tint = colors.onAccent,
            )
            TextAction(stringResource(R.string.voice_type), onType)
            Box(Modifier.weight(1f))
            RoundIconButton(R.drawable.ic_close, stringResource(R.string.voice_close), onClose, container = colors.surfaceChip)
        }
    }
}

@Composable
private fun Bubble(text: String) = SecreBubble(AnnotatedString(text), container = LocalSecreColors.current.background)

@Composable
private fun UserBubble(text: String) {
    val colors = LocalSecreColors.current
    Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterEnd) {
        Text(
            text,
            style = SecreType.body,
            color = colors.onLilac,
            modifier = Modifier
                .clip(RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomStart = 20.dp, bottomEnd = 4.dp))
                .background(colors.lilac)
                .padding(horizontal = 16.dp, vertical = 12.dp),
        )
    }
}

@Composable
private fun Listening(partial: String) {
    val colors = LocalSecreColors.current
    val pulse = rememberInfiniteTransition(label = "voice-pulse")
    val scale by pulse.animateFloat(1f, 1.35f, infiniteRepeatable(tween(900), RepeatMode.Reverse), label = "scale")
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(16.dp)) {
        Box(Modifier.size(56.dp), contentAlignment = Alignment.Center) {
            Box(Modifier.size(44.dp).scale(scale).alpha(0.35f).border(3.dp, colors.accent, CircleShape))
            Box(Modifier.size(32.dp).clip(CircleShape).background(colors.accent))
        }
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.voice_listening), style = SecreType.body.copy(fontWeight = FontWeight.Bold), color = colors.onSurface)
            if (partial.isNotBlank()) Text(partial, style = SecreType.body, color = colors.onSurfaceVariant)
        }
    }
}

@Composable
private fun Answered(state: VoiceSheetState.Answered, onSubmit: (String) -> Unit, onHistory: () -> Unit) {
    val colors = LocalSecreColors.current
    val a: VoiceAnswer = state.answer
    UserBubble(state.text)
    SecreBubble(
        buildAnnotatedString {
            if (a.answer.title.isNotBlank()) {
                withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { append(a.answer.title) }
                if (a.answer.body.isNotBlank()) append("\n")
            }
            append(a.answer.body)
        },
        container = colors.background,
    )
    if (VoiceAnswerKind.of(a) == VoiceAnswerKind.ERROR) {
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(R.string.voice_answer_error), style = SecreType.bodySmall, color = colors.onSurfaceVariant)
            TextAction(stringResource(R.string.voice_see_history), onHistory)
        }
    }
    if (a.suggestions.isNotEmpty()) {
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            a.suggestions.forEach { SuggestionChip(it) { onSubmit(it) } }
        }
    }
}

/** 48 dp touch target around the 36 dp pill. */
@Composable
private fun SuggestionChip(label: String, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    Box(Modifier.heightIn(min = 48.dp).clickable(role = Role.Button, onClick = onClick), contentAlignment = Alignment.Center) {
        Text(
            label,
            style = SecreType.caption.copy(fontWeight = FontWeight.Bold),
            color = colors.onSurface,
            maxLines = 1,
            modifier = Modifier
                .heightIn(min = 36.dp)
                .clip(SecreShapes.chip)
                .background(colors.surfaceChip)
                .padding(horizontal = 14.dp, vertical = 8.dp),
        )
    }
}

@Composable
private fun TypeField(onSubmit: (String) -> Unit) {
    val colors = LocalSecreColors.current
    var text by rememberSaveable { mutableStateOf("") }
    val focus = remember { FocusRequester() }
    val typeHint = stringResource(R.string.voice_type_hint)
    LaunchedEffect(Unit) { focus.requestFocus() }
    Box(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 56.dp)
            .clip(SecreShapes.searchField)
            .background(colors.surfaceChip)
            .padding(horizontal = 20.dp),
        contentAlignment = Alignment.CenterStart,
    ) {
        if (text.isEmpty()) Text(typeHint, style = SecreType.body, color = colors.onSurfaceVariant)
        BasicTextField(
            value = text,
            onValueChange = { text = it },
            textStyle = SecreType.body.copy(color = colors.onSurface),
            cursorBrush = SolidColor(colors.accent),
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { onSubmit(text) }),
            modifier = Modifier.fillMaxWidth().focusRequester(focus).semantics { contentDescription = typeHint },
        )
    }
}
