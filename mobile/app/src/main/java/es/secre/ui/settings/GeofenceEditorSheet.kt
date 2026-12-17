package es.secre.ui.settings

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Slider
import androidx.compose.material3.SliderDefaults
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.components.PillButton
import es.secre.ui.components.SecreSheet
import es.secre.ui.components.TextAction
import es.secre.ui.pairing.LabeledField
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreType

/** Geofence editor (prd4 section 1.2): a place of the Pi, a centre (GPS or typed) and a radius. */
@Composable
fun GeofenceEditorSheet(editor: GeofenceEditorUi, vm: SettingsViewModel, onUseLocation: () -> Unit) {
    val colors = LocalSecreColors.current
    SecreSheet(onDismiss = vm::closeEditor) {
        Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(
                stringResource(if (editor.editing == null) R.string.geofence_title_new else R.string.geofence_title_edit),
                style = SecreType.cardTitle,
                color = colors.onSurface,
                modifier = Modifier.semantics { heading() },
            )

            SectionLabel(stringResource(R.string.geofence_place))
            if (editor.available.isEmpty()) {
                Text(stringResource(R.string.geofence_no_places), style = SecreType.bodySmall, color = colors.onSurfaceVariant)
            } else {
                Column(Modifier.selectableGroup()) {
                    editor.available.forEach { place ->
                        PlaceChoice(place, selected = place == editor.place) { vm.selectPlace(place) }
                    }
                }
            }

            SectionLabel(stringResource(R.string.geofence_center))
            PillButton(
                text = stringResource(if (editor.locating) R.string.geofence_locating else R.string.geofence_use_location),
                onClick = onUseLocation,
                icon = R.drawable.ic_pin,
                container = colors.surfaceChip,
                content = colors.onSurface,
                enabled = !editor.locating,
            )
            editor.accuracyM?.let {
                Text(stringResource(R.string.geofence_accuracy, it), style = SecreType.caption, color = colors.onSurfaceVariant)
            }
            if (editor.locationFailed) {
                Text(stringResource(R.string.geofence_location_failed), style = SecreType.caption, color = colors.onSurface)
            }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    LabeledField(editor.lat, vm::setLat, stringResource(R.string.geofence_lat), KeyboardType.Decimal)
                    if (editor.latInvalid) ErrorText(stringResource(R.string.geofence_lat_error))
                }
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                    LabeledField(editor.lng, vm::setLng, stringResource(R.string.geofence_lng), KeyboardType.Decimal)
                    if (editor.lngInvalid) ErrorText(stringResource(R.string.geofence_lng_error))
                }
            }

            val radiusText = stringResource(R.string.geofence_radius_value, editor.radius)
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                SectionLabel(stringResource(R.string.geofence_radius), Modifier.weight(1f))
                Text(radiusText, style = SecreType.itemTitle, color = colors.onSurface)
            }
            Slider(
                value = editor.radius.toFloat(),
                onValueChange = { vm.setRadius(it.toInt()) },
                valueRange = GeofenceRules.MIN_RADIUS.toFloat()..GeofenceRules.MAX_RADIUS.toFloat(),
                steps = (GeofenceRules.MAX_RADIUS - GeofenceRules.MIN_RADIUS) / GeofenceRules.RADIUS_STEP - 1,
                colors = SliderDefaults.colors(
                    thumbColor = colors.accent,
                    activeTrackColor = colors.accent,
                    inactiveTrackColor = colors.surfaceChip,
                    activeTickColor = colors.onAccent,
                    inactiveTickColor = colors.outlineVariant,
                ),
                modifier = Modifier.heightIn(min = 48.dp).semantics { stateDescription = radiusText },
            )
            Text(stringResource(R.string.geofence_radius_note), style = SecreType.caption, color = colors.onSurfaceVariant)

            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                PillButton(stringResource(R.string.geofence_save), vm::saveGeofence, enabled = editor.canSave)
                if (editor.editing != null) TextAction(stringResource(R.string.geofence_delete), vm::askDeleteGeofence)
                TextAction(stringResource(R.string.geofence_cancel), vm::closeEditor)
            }
        }
    }
    if (editor.confirmDelete) {
        ConfirmDialog(
            text = stringResource(R.string.geofence_delete_confirm, editor.editing.orEmpty()),
            confirm = stringResource(R.string.geofence_delete),
            onConfirm = vm::confirmDeleteGeofence,
            onCancel = vm::cancelDeleteGeofence,
        )
    }
}

@Composable
private fun SectionLabel(text: String, modifier: Modifier = Modifier) {
    Text(text, style = SecreType.caption, color = LocalSecreColors.current.onSurfaceVariant, modifier = modifier)
}

@Composable
private fun ErrorText(text: String) {
    Text(text, style = SecreType.meta, color = LocalSecreColors.current.onSurface, modifier = Modifier.padding(start = 4.dp))
}

@Composable
private fun PlaceChoice(place: String, selected: Boolean, onSelect: () -> Unit) {
    val colors = LocalSecreColors.current
    Row(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 48.dp)
            .selectable(selected = selected, role = Role.RadioButton, onClick = onSelect),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Box(
            Modifier
                .size(22.dp)
                .clip(CircleShape)
                .border(2.dp, if (selected) colors.accent else colors.switchThumbOff, CircleShape)
                .padding(5.dp)
                .background(if (selected) colors.accent else Color.Transparent, CircleShape),
        )
        Text(place, style = SecreType.body, color = colors.onSurface)
    }
}
