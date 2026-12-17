package es.secre.ui.inbox

import androidx.annotation.DrawableRes
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.common.text
import es.secre.ui.components.SecreIcon
import es.secre.ui.components.TextAction
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreDimens
import es.secre.ui.theme.SecreType

/** Bottom sheet of "Más acciones"; rows come from [QuickActions.model]. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun QuickActionsSheet(
    sheet: SheetUi,
    confirmDomain: String?,
    onAction: (QuickKind) -> Unit,
    onPattern: () -> Unit,
    onConfirmDomain: () -> Unit,
    onCancelDomain: () -> Unit,
    onDismiss: () -> Unit,
) {
    val colors = LocalSecreColors.current
    ModalBottomSheet(onDismissRequest = onDismiss, containerColor = colors.surface) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(bottom = 16.dp)) {
            val title = (sheet as? SheetUi.Ready)?.model?.address?.ifEmpty { null } ?: sheet.email.fromAddr
            Text(
                title,
                style = SecreType.itemTitle,
                color = colors.onSurface,
                modifier = Modifier.padding(horizontal = SecreDimens.screenX, vertical = 8.dp).semantics { heading() },
            )
            when (sheet) {
                is SheetUi.Loading -> Note(stringResource(R.string.qa_loading))
                is SheetUi.Failed -> Note(sheet.error.text())
                is SheetUi.Ready -> ReadyRows(sheet.model, onAction, onPattern)
            }
        }
    }
    if (confirmDomain != null) PublicDomainConfirm(confirmDomain, onConfirmDomain, onCancelDomain)
}

@Composable
private fun ReadyRows(model: QuickModel, onAction: (QuickKind) -> Unit, onPattern: () -> Unit) {
    model.rows.forEach { row ->
        SheetRow(row.kind.iconRes(), row.kind.title(model.domain), row.subtitle) { onAction(row.kind) }
    }
    if (model.mutedGone) Note(stringResource(R.string.qa_unmuted_gone))
    if (model.patternInfo) SheetRow(R.drawable.ic_lists, stringResource(R.string.qa_pattern), null, onPattern)
    if (model.rows.isEmpty() && !model.mutedGone && !model.patternInfo) Note(stringResource(R.string.qa_nothing))
}

@Composable
private fun SheetRow(@DrawableRes icon: Int, title: String, subtitle: String?, onClick: () -> Unit) {
    val colors = LocalSecreColors.current
    Row(
        Modifier
            .fillMaxWidth()
            .heightIn(min = 56.dp)
            .clickable(role = Role.Button, onClick = onClick)
            .padding(horizontal = SecreDimens.screenX, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(16.dp),
    ) {
        SecreIcon(icon, null, colors.onSurface)
        Column(Modifier.weight(1f)) {
            Text(title, style = SecreType.itemTitle, color = colors.onSurface)
            if (subtitle != null) Text(subtitle, style = SecreType.bodySmall, color = colors.onSurfaceVariant)
        }
    }
}

@Composable
private fun Note(text: String) {
    Text(
        text,
        style = SecreType.bodySmall,
        color = LocalSecreColors.current.onSurfaceVariant,
        modifier = Modifier.padding(horizontal = SecreDimens.screenX, vertical = 12.dp),
    )
}

@DrawableRes
fun QuickKind.iconRes(): Int = when (this) {
    QuickKind.VIP_ADD, QuickKind.VIP_REMOVE -> R.drawable.ic_star
    QuickKind.MUTE_ADDRESS, QuickKind.MUTE_DOMAIN -> R.drawable.ic_close
    QuickKind.UNMUTE -> R.drawable.ic_check
}

@Composable
fun QuickKind.title(domain: String?): String = when (this) {
    QuickKind.VIP_ADD -> stringResource(R.string.qa_vip_add)
    QuickKind.VIP_REMOVE -> stringResource(R.string.qa_vip_remove)
    QuickKind.MUTE_ADDRESS -> stringResource(R.string.qa_mute_address)
    QuickKind.MUTE_DOMAIN -> stringResource(R.string.qa_mute_domain, domain.orEmpty())
    QuickKind.UNMUTE -> stringResource(R.string.qa_unmute)
}

/** The public-domain confirmation shared by the sheet, Listas and the email detail. */
@Composable
fun PublicDomainConfirm(domain: String, onConfirm: () -> Unit, onCancel: () -> Unit) {
    AlertDialog(
        onDismissRequest = onCancel,
        text = { Text(stringResource(R.string.qa_confirm_text, domain)) },
        confirmButton = { TextAction(stringResource(R.string.qa_confirm_ok), onConfirm) },
        dismissButton = { TextAction(stringResource(R.string.qa_confirm_cancel), onCancel) },
    )
}
