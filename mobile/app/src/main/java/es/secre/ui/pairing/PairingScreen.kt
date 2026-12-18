package es.secre.ui.pairing

import android.content.Context
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import es.secre.R
import es.secre.ui.components.PillButton
import es.secre.ui.components.SecondaryHeader
import es.secre.ui.components.SecreBubble
import es.secre.ui.components.SecreIcon
import es.secre.ui.components.TextAction
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Opens the Google code scanner (QR only, no CAMERA permission needed). */
private fun startScan(context: Context, onResult: (String?) -> Unit, onFailure: () -> Unit) {
    val options = GmsBarcodeScannerOptions.Builder().setBarcodeFormats(Barcode.FORMAT_QR_CODE).build()
    GmsBarcodeScanning.getClient(context, options).startScan()
        .addOnSuccessListener { onResult(it.rawValue) }
        .addOnCanceledListener { onResult(null) }
        .addOnFailureListener { onFailure() }
}

@Composable
fun PairingScreen(viewModel: PairingViewModel, onPaired: (deviceName: String) -> Unit, onBack: (() -> Unit)? = null) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val currentOnPaired by rememberUpdatedState(onPaired)
    LaunchedEffect(viewModel) {
        viewModel.events.collect { event ->
            when (event) {
                is PairingEvent.Paired -> currentOnPaired(event.deviceName)
            }
        }
    }
    PairingContent(
        state = state,
        onScan = { startScan(context, viewModel::onScanned, viewModel::onScanFailed) },
        onShowManual = viewModel::showManual,
        onServer = viewModel::onServerChange,
        onCode = viewModel::onCodeChange,
        onName = viewModel::onNameChange,
        onSubmit = viewModel::submitManual,
        onBack = onBack,
    )
}

@Composable
fun PairingContent(
    state: PairingUiState,
    onScan: () -> Unit,
    onShowManual: () -> Unit,
    onServer: (String) -> Unit,
    onCode: (String) -> Unit,
    onName: (String) -> Unit,
    onSubmit: () -> Unit,
    onBack: (() -> Unit)? = null,
) {
    val colors = LocalSecreColors.current
    Column(
        Modifier
            .fillMaxSize()
            .background(colors.background)
            .statusBarsPadding()
            .navigationBarsPadding()
            .imePadding()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = SecreDimens.screenX, vertical = 24.dp),
        verticalArrangement = Arrangement.spacedBy(20.dp),
    ) {
        if (onBack != null) SecondaryHeader(stringResource(R.string.unpaired_repair), onBack, Modifier)
        SecreBubble(AnnotatedString(stringResource(R.string.pairing_welcome)), Modifier.fillMaxWidth())

        Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
            Step(1) {
                Text(stringResource(R.string.pairing_step1), style = SecreType.body, color = colors.onSurface)
                Text(
                    if (state.rePair) {
                        stringResource(R.string.pairing_repair_command, state.deviceName.ifBlank { stringResource(R.string.pairing_name_placeholder) })
                    } else {
                        stringResource(R.string.pairing_command)
                    },
                    style = SecreType.bodySmall,
                    fontFamily = FontFamily.Monospace,
                    color = colors.onSurface,
                    modifier = Modifier
                        .padding(top = 6.dp)
                        .clip(SecreShapes.chip)
                        .background(colors.surfaceChip)
                        .padding(horizontal = 12.dp, vertical = 8.dp),
                )
            }
            Step(2) {
                Text(stringResource(R.string.pairing_step2), style = SecreType.body, color = colors.onSurface)
            }
        }

        if (state.rePair) {
            Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                LabeledField(
                    value = state.deviceName,
                    onChange = onName,
                    label = stringResource(R.string.pairing_field_name),
                    keyboardType = KeyboardType.Text,
                    enabled = !state.busy,
                )
                Text(stringResource(R.string.pairing_repair_note), style = SecreType.caption, color = colors.onSurfaceVariant)
            }
        }

        PillButton(
            text = stringResource(R.string.pairing_scan),
            onClick = onScan,
            modifier = Modifier.fillMaxWidth(),
            enabled = state.canScan,
        )

        if (!state.manualVisible) {
            TextAction(stringResource(R.string.pairing_manual), onShowManual, Modifier.align(Alignment.CenterHorizontally), enabled = !state.locked)
        } else {
            ManualForm(state, onServer, onCode, onName, onSubmit)
        }

        state.error?.let { ErrorLine(it) }
        if (state.locked) {
            Text(
                stringResource(R.string.pairing_retry_in, state.lockedMinutes),
                style = SecreType.caption,
                color = colors.onSurfaceVariant,
            )
        }
    }
}

@Composable
private fun Step(number: Int, content: @Composable () -> Unit) {
    val colors = LocalSecreColors.current
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        Box(Modifier.size(28.dp).clip(CircleShape).background(colors.lilac), contentAlignment = Alignment.Center) {
            Text(number.toString(), style = SecreType.caption, color = colors.onLilac)
        }
        Column(Modifier.weight(1f)) { content() }
    }
}

@Composable
private fun ManualForm(
    state: PairingUiState,
    onServer: (String) -> Unit,
    onCode: (String) -> Unit,
    onName: (String) -> Unit,
    onSubmit: () -> Unit,
) {
    val colors = LocalSecreColors.current
    Column(
        Modifier
            .fillMaxWidth()
            .clip(SecreShapes.listCard)
            .background(colors.surface)
            .padding(SecreDimens.cardPadding),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        LabeledField(
            value = state.server,
            onChange = onServer,
            label = stringResource(R.string.pairing_field_server),
            placeholder = stringResource(R.string.pairing_server_placeholder),
            keyboardType = KeyboardType.Uri,
            enabled = !state.busy,
        )
        LabeledField(
            value = state.code,
            onChange = onCode,
            label = stringResource(R.string.pairing_field_code),
            placeholder = stringResource(R.string.pairing_code_placeholder),
            keyboardType = KeyboardType.Ascii,
            capitalization = KeyboardCapitalization.Characters,
            enabled = !state.busy,
        )
        if (!state.rePair) {
            LabeledField(
                value = state.deviceName,
                onChange = onName,
                label = stringResource(R.string.pairing_field_name),
                keyboardType = KeyboardType.Text,
                enabled = !state.busy,
            )
        }
        PillButton(
            text = stringResource(if (state.busy) R.string.pairing_busy else R.string.pairing_submit),
            onClick = onSubmit,
            modifier = Modifier.align(Alignment.End),
            enabled = state.canSubmit,
        )
    }
}

@Composable
internal fun LabeledField(
    value: String,
    onChange: (String) -> Unit,
    label: String,
    keyboardType: KeyboardType,
    modifier: Modifier = Modifier,
    placeholder: String? = null,
    capitalization: KeyboardCapitalization = KeyboardCapitalization.None,
    enabled: Boolean = true,
) {
    val colors = LocalSecreColors.current
    OutlinedTextField(
        value = value,
        onValueChange = onChange,
        modifier = modifier.fillMaxWidth(),
        enabled = enabled,
        singleLine = true,
        label = { Text(label, style = SecreType.meta) },
        placeholder = placeholder?.let { { Text(it, style = SecreType.bodySmall, color = colors.onSurfaceVariant) } },
        textStyle = SecreType.body,
        keyboardOptions = KeyboardOptions(keyboardType = keyboardType, capitalization = capitalization, autoCorrectEnabled = false),
        shape = SecreShapes.chip,
        colors = OutlinedTextFieldDefaults.colors(
            focusedTextColor = colors.onSurface,
            unfocusedTextColor = colors.onSurface,
            focusedBorderColor = colors.accent,
            unfocusedBorderColor = colors.outlineVariant,
            focusedLabelColor = colors.accentText,
            unfocusedLabelColor = colors.onSurfaceVariant,
            cursorColor = colors.accent,
        ),
    )
}

@Composable
private fun ErrorLine(error: PairingError) {
    val colors = LocalSecreColors.current
    val text = when (error) {
        is PairingError.Message -> error.text
        PairingError.NoNetwork -> stringResource(R.string.pairing_error_no_network)
        PairingError.Unreachable -> stringResource(R.string.pairing_error_unreachable)
        PairingError.PiUnhealthy -> stringResource(R.string.pairing_error_unhealthy)
        PairingError.Busy -> stringResource(R.string.pairing_error_busy)
        PairingError.ScannerUnavailable -> stringResource(R.string.pairing_error_scanner)
        PairingError.StorageFailed -> stringResource(R.string.pairing_error_storage)
        PairingError.Unexpected -> stringResource(R.string.pairing_error_unexpected)
    }
    Row(
        Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.Top,
    ) {
        SecreIcon(R.drawable.ic_alert, null, colors.onSurface, size = SecreDimens.iconSmall)
        Text(text, style = SecreType.bodySmall, color = colors.onSurface)
    }
}
