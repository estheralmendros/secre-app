package es.secre.ui.settings

import android.Manifest
import android.content.Context
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.annotation.DrawableRes
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.unit.dp
import androidx.core.app.ActivityCompat
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import es.secre.AppGraph
import es.secre.BuildConfig
import es.secre.R
import es.secre.core.speech.AndroidDictation
import es.secre.nav.LocalSnackbarHost
import es.secre.signals.SignalErrors
import es.secre.signals.SignalPause
import es.secre.ui.common.LoadError
import es.secre.ui.common.text
import es.secre.ui.components.AvatarTile
import es.secre.ui.components.Badge
import es.secre.ui.components.BannerSlot
import es.secre.ui.components.PillButton
import es.secre.ui.components.RuleSwitch
import es.secre.ui.components.SecondaryHeader
import es.secre.ui.components.SecreIcon
import es.secre.ui.components.StateBox
import es.secre.ui.components.StateKind
import es.secre.ui.components.TextAction
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** Ajustes (prd4 section 1). [onRePair] opens the pairing screen with the old device id and a free name. */
@Composable
fun SettingsScreen(graph: AppGraph, onBack: () -> Unit, onRePair: (oldDeviceId: Long, suggestedName: String) -> Unit) {
    val context = LocalContext.current
    val appContext = context.applicationContext
    val vm: SettingsViewModel = viewModel(
        factory = viewModelFactory {
            initializer {
                SettingsViewModel(
                    data = ApiSettingsData(graph.api),
                    paired = graph.tokenStore.paired,
                    geofenceStore = graph.geofenceStore,
                    geofenceManager = graph.geofenceManager,
                    queue = graph.signalQueue,
                    signalSettings = graph.signalSettings,
                    location = AndroidCurrentLocation(appContext),
                    clock = graph.clock,
                    appVersion = BuildConfig.VERSION_NAME,
                    unpair = graph.session::unpair,
                    onUnpairedOffline = graph::announceUnpairedOffline,
                ) { graph.refresh.register("settings", it) }
            }
        },
    )
    // Permission state is read again on every resume: the user may change it in the system settings.
    var tick by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(vm) {
        tick++
        graph.registerSignals() // "Permitir siempre" is granted in the system settings: no callback
        vm.setVisible(true)
        onPauseOrDispose { vm.setVisible(false) }
    }
    var micDenied by rememberSaveable { mutableStateOf(false) }
    val inputs = remember(tick, micDenied) { readPermissionInputs(context, micDenied) }

    val fineLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        tick++
        if (granted) graph.registerSignals()
    }
    val backgroundLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        tick++
        if (granted) graph.registerSignals()
    }
    val micLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        tick++
        val activity = context.findActivity()
        if (!ok && activity != null && !ActivityCompat.shouldShowRequestPermissionRationale(activity, Manifest.permission.RECORD_AUDIO)) {
            micDenied = true
        }
    }
    // "Usar mi ubicación actual" needs FINE only for the editor, so it has its own launcher.
    val editorFineLauncher = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        tick++
        if (ok) vm.useCurrentLocation()
    }

    val snackbar = LocalSnackbarHost.current
    val perform: (PermissionAction, PermissionKind) -> Unit = { action, kind ->
        val pkg = if (kind == PermissionKind.TAILSCALE) TAILSCALE_PACKAGE else NTFY_PACKAGE
        when (action) {
            PermissionAction.REQUEST_FINE_LOCATION -> fineLauncher.launch(Manifest.permission.ACCESS_FINE_LOCATION)
            PermissionAction.REQUEST_BACKGROUND_LOCATION -> backgroundLauncher.launch(Manifest.permission.ACCESS_BACKGROUND_LOCATION)
            PermissionAction.REQUEST_MICROPHONE -> micLauncher.launch(Manifest.permission.RECORD_AUDIO)
            PermissionAction.OPEN_APP_SETTINGS -> context.openAppSettings()
            PermissionAction.REQUEST_BATTERY_EXEMPTION -> context.requestBatteryExemption()
            PermissionAction.DOWNLOAD_SPEECH_MODEL -> AndroidDictation(context).downloadModel { tick++ }
            PermissionAction.OPEN_APP -> context.openInstalledApp(pkg)
            PermissionAction.OPEN_STORE -> context.openStorePage(pkg)
        }
    }

    val state by vm.state.collectAsStateWithLifecycle()
    val saved = stringResource(R.string.geofence_saved)
    val deleted = stringResource(R.string.geofence_deleted)
    LaunchedEffect(vm) {
        vm.events.collect { event ->
            when (event) {
                is SettingsEvent.Revoked ->
                    snackbar.showSnackbar(context.getString(R.string.settings_revoked_done, event.name), duration = SnackbarDuration.Short)
                is SettingsEvent.RevokeFailed -> snackbar.showSnackbar(event.error.message(context), duration = SnackbarDuration.Short)
                is SettingsEvent.UnpairFailed -> snackbar.showSnackbar(event.error.message(context), duration = SnackbarDuration.Short)
                is SettingsEvent.RePair -> onRePair(event.oldDeviceId, event.suggestedName)
                SettingsEvent.GeofenceSaved -> snackbar.showSnackbar(saved, duration = SnackbarDuration.Short)
                SettingsEvent.GeofenceDeleted -> snackbar.showSnackbar(deleted, duration = SnackbarDuration.Short)
            }
        }
    }

    SettingsContent(state, vm, PermissionChecklist.rows(inputs), perform, onBack)

    state.editor?.let { editor ->
        GeofenceEditorSheet(
            editor = editor,
            vm = vm,
            onUseLocation = {
                if (inputs.fineLocation) vm.useCurrentLocation() else editorFineLauncher.launch(Manifest.permission.ACCESS_FINE_LOCATION)
            },
        )
    }
    state.confirmRevoke?.let { target ->
        ConfirmDialog(
            text = stringResource(R.string.settings_revoke_confirm, target.name),
            confirm = stringResource(R.string.settings_revoke),
            onConfirm = vm::confirmRevoke,
            onCancel = vm::cancelRevoke,
        )
    }
    if (state.confirmUnpair) {
        ConfirmDialog(
            text = stringResource(R.string.settings_unpair_confirm),
            confirm = stringResource(R.string.settings_unpair_ok),
            onConfirm = vm::confirmUnpair,
            onCancel = vm::cancelUnpair,
        )
    }
}

private fun LoadError.message(context: Context): String = when (this) {
    is LoadError.Message -> text
    LoadError.NoNetwork -> context.getString(R.string.load_error_no_network)
    LoadError.Unreachable -> context.getString(R.string.load_error_unreachable)
    LoadError.Unexpected -> context.getString(R.string.load_error_unexpected)
}

@Composable
internal fun ConfirmDialog(text: String, confirm: String, onConfirm: () -> Unit, onCancel: () -> Unit) {
    AlertDialog(
        onDismissRequest = onCancel,
        text = { Text(text) },
        confirmButton = { TextAction(confirm, onConfirm) },
        dismissButton = { TextAction(stringResource(R.string.settings_confirm_cancel), onCancel) },
    )
}

@Composable
private fun SettingsContent(
    state: SettingsUiState,
    vm: SettingsViewModel,
    permissions: List<PermissionRow>,
    perform: (PermissionAction, PermissionKind) -> Unit,
    onBack: () -> Unit,
) {
    Column(Modifier.fillMaxSize().statusBarsPadding()) {
        SecondaryHeader(stringResource(R.string.screen_settings), onBack)
        LazyColumn(
            contentPadding = PaddingValues(start = SecreDimens.screenX, end = SecreDimens.screenX, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(SecreDimens.heroGap),
        ) {
            item(key = "banner") { BannerSlot() }
            when {
                state.loading -> item(key = "loading") { StateBox(StateKind.Loading, stringResource(R.string.settings_loading)) }
                state.error != null -> item(key = "error") {
                    StateBox(StateKind.Error, state.error.text(), actionLabel = stringResource(R.string.load_retry), onAction = vm::retry)
                }
                else -> {
                    item(key = "pairing") { PairingSection(state, vm) }
                    item(key = "devices") { DevicesSection(state, vm) }
                    item(key = "places") { PlacesSection(state, vm) }
                    item(key = "networks") { NetworksSection(state) }
                    item(key = "permissions") { PermissionsSection(permissions, perform) }
                    item(key = "signals") { SignalsSection(state, vm) }
                    item(key = "about") { AboutSection(state) }
                }
            }
        }
    }
}

// --- building blocks

@Composable
private fun SectionCard(title: String, content: @Composable ColumnScope.() -> Unit) {
    val colors = LocalSecreColors.current
    Column(
        Modifier.fillMaxWidth().clip(SecreShapes.listCard).background(colors.surface).padding(SecreDimens.cardPadding),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(title, style = SecreType.itemTitle, color = colors.onSurface, modifier = Modifier.semantics { heading() }.padding(bottom = 4.dp))
        content()
    }
}

@Composable
private fun MutedText(text: String, modifier: Modifier = Modifier) {
    Text(text, style = SecreType.bodySmall, color = LocalSecreColors.current.onSurfaceVariant, modifier = modifier)
}

/** Tile + title/subtitle (+ optional badge, extra line and trailing content); at least 48 dp tall. */
@Composable
private fun TileRow(
    @DrawableRes icon: Int,
    container: Color,
    content: Color,
    title: String,
    modifier: Modifier = Modifier,
    subtitle: String? = null,
    titleBadge: String? = null,
    below: (@Composable () -> Unit)? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    val colors = LocalSecreColors.current
    Row(
        modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        AvatarTile(container, content, icon = icon)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Text(title, style = SecreType.itemTitle, color = colors.onSurface, modifier = Modifier.weight(1f, fill = false))
                if (titleBadge != null) Badge(titleBadge)
            }
            if (subtitle != null) MutedText(subtitle)
            below?.invoke()
        }
        trailing?.invoke()
    }
}

@Composable
private fun WarningLine(text: String) {
    val colors = LocalSecreColors.current
    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
        SecreIcon(R.drawable.ic_alert, null, colors.onSurface, size = 16.dp)
        Text(text, style = SecreType.caption, color = colors.onSurface)
    }
}

// --- sections

@Composable
private fun PairingSection(state: SettingsUiState, vm: SettingsViewModel) {
    val colors = LocalSecreColors.current
    SectionCard(stringResource(R.string.settings_section_pairing)) {
        state.pairing?.let { p ->
            Text(
                stringResource(R.string.settings_pairing_line, p.deviceName, p.serverUrl.removePrefix("https://")),
                style = SecreType.body,
                color = colors.onSurface,
            )
            MutedText(p.pairedOn)
        }
        Row(
            Modifier.fillMaxWidth().padding(top = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            PillButton(stringResource(R.string.settings_repair), vm::rePair, enabled = !state.busy)
            TextAction(stringResource(R.string.settings_unpair), vm::askUnpair, enabled = !state.busy)
        }
    }
}

@Composable
private fun DevicesSection(state: SettingsUiState, vm: SettingsViewModel) {
    val colors = LocalSecreColors.current
    SectionCard(stringResource(R.string.settings_section_devices)) {
        val devices = state.devices
        if (devices == null) {
            MutedText(stringResource(R.string.settings_devices_unavailable))
            return@SectionCard
        }
        devices.active.forEach { d ->
            TileRow(
                icon = R.drawable.ic_phone,
                container = colors.sky,
                content = colors.onSky,
                title = d.name,
                subtitle = d.seen,
                titleBadge = if (d.current) stringResource(R.string.settings_this_phone) else null,
                trailing = if (d.current) {
                    null
                } else {
                    { TextAction(stringResource(R.string.settings_revoke), { vm.askRevoke(d.id) }, enabled = !state.busy) }
                },
            )
        }
        if (devices.revoked.isNotEmpty()) {
            val expanded = state.revokedExpanded
            Row(
                Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp)
                    .clickable(role = Role.Button, onClick = vm::toggleRevoked)
                    .semantics { stateDescription = if (expanded) "Expandido" else "Contraído" },
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    stringResource(R.string.settings_revoked_header, devices.revoked.size),
                    style = SecreType.caption,
                    color = colors.onSurfaceVariant,
                    modifier = Modifier.weight(1f),
                )
            }
            if (expanded) {
                devices.revoked.forEach { d ->
                    TileRow(R.drawable.ic_phone, colors.surfaceChip, colors.onSurfaceVariant, d.name, subtitle = d.revoked)
                }
            }
        }
    }
}

@Composable
private fun PlacesSection(state: SettingsUiState, vm: SettingsViewModel) {
    val colors = LocalSecreColors.current
    SectionCard(stringResource(R.string.settings_section_places)) {
        if (state.geofences.isEmpty() && state.hints.isEmpty()) MutedText(stringResource(R.string.settings_places_empty))
        state.geofences.forEach { g ->
            TileRow(
                icon = R.drawable.ic_pin,
                container = colors.mint,
                content = colors.onMint,
                title = g.place,
                subtitle = g.detail,
                modifier = Modifier.clickable(role = Role.Button) { vm.openEditor(g.place) },
                below = if (g.unknownToPi) {
                    { WarningLine(stringResource(R.string.settings_place_unknown)) }
                } else {
                    null
                },
            )
        }
        state.hints.forEach { MutedText(it, Modifier.heightIn(min = 32.dp).padding(vertical = 4.dp)) }
        TextAction(stringResource(R.string.settings_add_place), { vm.openEditor(null) })
        MutedText(stringResource(R.string.settings_places_note))
    }
}

@Composable
private fun NetworksSection(state: SettingsUiState) {
    val colors = LocalSecreColors.current
    SectionCard(stringResource(R.string.settings_section_networks)) {
        when {
            !state.networksLoaded -> MutedText(stringResource(R.string.settings_devices_unavailable))
            state.networks.isEmpty() -> MutedText(stringResource(R.string.settings_networks_empty))
            else -> state.networks.forEach {
                TileRow(R.drawable.ic_wifi, colors.lilac, colors.onLilac, it.ssid, subtitle = it.mapping)
            }
        }
        state.configError?.let { WarningLine(it) }
        MutedText(stringResource(R.string.settings_networks_footer))
    }
}

@Composable
private fun PermissionsSection(rows: List<PermissionRow>, perform: (PermissionAction, PermissionKind) -> Unit) {
    val colors = LocalSecreColors.current
    SectionCard(stringResource(R.string.settings_section_permissions)) {
        rows.forEach { row ->
            val title = stringResource(
                when (row.kind) {
                    PermissionKind.LOCATION -> R.string.perm_location
                    PermissionKind.MICROPHONE -> R.string.perm_microphone
                    PermissionKind.BATTERY -> R.string.perm_battery
                    PermissionKind.SPEECH -> R.string.perm_speech
                    PermissionKind.TAILSCALE -> R.string.perm_tailscale
                    PermissionKind.NTFY -> R.string.perm_ntfy
                },
            )
            val status = stringResource(if (row.ok) R.string.perm_ok else R.string.perm_missing)
            Row(
                Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(vertical = 4.dp),
                horizontalArrangement = Arrangement.spacedBy(12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                AvatarTile(
                    container = if (row.ok) colors.mint else colors.peach,
                    content = if (row.ok) colors.onMint else colors.onPeach,
                    icon = if (row.ok) R.drawable.ic_check else R.drawable.ic_alert,
                )
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    Text(
                        title,
                        style = SecreType.itemTitle,
                        color = colors.onSurface,
                        modifier = Modifier.semantics { stateDescription = status },
                    )
                    if (row.kind == PermissionKind.NTFY) MutedText(stringResource(R.string.perm_ntfy_note))
                    row.action?.let { action ->
                        val label = stringResource(action.label())
                        if (row.ok) {
                            TextAction(label, { perform(action, row.kind) })
                        } else {
                            PillButton(label, { perform(action, row.kind) }, Modifier.padding(top = 6.dp))
                        }
                    }
                }
            }
        }
    }
}

private fun PermissionAction.label(): Int = when (this) {
    PermissionAction.REQUEST_FINE_LOCATION, PermissionAction.REQUEST_BACKGROUND_LOCATION, PermissionAction.REQUEST_MICROPHONE ->
        R.string.perm_btn_allow
    PermissionAction.OPEN_APP_SETTINGS -> R.string.perm_btn_settings
    PermissionAction.REQUEST_BATTERY_EXEMPTION -> R.string.perm_btn_go
    PermissionAction.DOWNLOAD_SPEECH_MODEL -> R.string.perm_btn_download
    PermissionAction.OPEN_APP -> R.string.perm_btn_open
    PermissionAction.OPEN_STORE -> R.string.perm_btn_install
}

@Composable
private fun SignalsSection(state: SettingsUiState, vm: SettingsViewModel) {
    val colors = LocalSecreColors.current
    SectionCard(stringResource(R.string.settings_section_signals)) {
        Text(state.queue.pending, style = SecreType.body, color = colors.onSurface)
        state.queue.lastSent?.let { MutedText(stringResource(R.string.settings_signals_last, it)) }
        state.queue.pause?.let {
            MutedText(
                stringResource(if (it == SignalPause.NOT_PAIRED) R.string.settings_signals_paused_pair else R.string.settings_signals_paused_pi),
            )
        }
        when (state.queue.error) {
            SignalErrors.WIFI_SSID_UNREADABLE -> WarningLine(stringResource(R.string.settings_signals_error_ssid))
            SignalErrors.GEOFENCE_NOT_AVAILABLE -> WarningLine(stringResource(R.string.settings_signals_error_geofence))
        }
        val label = stringResource(R.string.settings_signals_switch)
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(label, style = SecreType.bodySmall, color = colors.onSurface, modifier = Modifier.weight(1f))
            RuleSwitch(state.signalsEnabled, vm::setSignalsEnabled, label, description = label)
        }
        PillButton(stringResource(R.string.settings_signals_send_now), vm::sendNow, enabled = state.signalsEnabled)
    }
}

@Composable
private fun AboutSection(state: SettingsUiState) {
    val colors = LocalSecreColors.current
    var licenses by remember { mutableStateOf(false) }
    SectionCard(stringResource(R.string.settings_section_about)) {
        Text(
            stringResource(R.string.settings_versions, state.appVersion, state.piVersion ?: stringResource(R.string.settings_version_unknown)),
            style = SecreType.body,
            color = colors.onSurface,
        )
        if (state.versionMismatch) WarningLine(stringResource(R.string.settings_version_mismatch))
        TextAction(stringResource(R.string.settings_licenses), { licenses = true })
    }
    if (licenses) LicensesDialog { licenses = false }
}

@Composable
private fun LicensesDialog(onClose: () -> Unit) {
    val context = LocalContext.current
    val text = remember { runCatching { context.assets.open("licenses/OFL.txt").bufferedReader().use { it.readText() } }.getOrDefault("") }
    AlertDialog(
        onDismissRequest = onClose,
        title = { Text("Plus Jakarta Sans · SIL Open Font License 1.1", style = SecreType.itemTitle) },
        text = { Text(text, style = SecreType.meta, fontFamily = FontFamily.Monospace, modifier = Modifier.verticalScroll(rememberScrollState())) },
        confirmButton = { TextAction(stringResource(R.string.settings_licenses_close), onClose) },
    )
}
