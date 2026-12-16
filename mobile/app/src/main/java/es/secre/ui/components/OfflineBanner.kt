package es.secre.ui.components

import androidx.annotation.StringRes
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import es.secre.R
import es.secre.ui.theme.LocalSecreColors
import es.secre.ui.theme.SecreShapes
import es.secre.ui.theme.SecreType

/** UI model of the connection banner (prd2 section 9 table); slice 4 maps its `Conn` state to it. */
enum class BannerKind(@StringRes val text: Int, @StringRes val action: Int?) {
    NoNetwork(R.string.banner_no_network, null),
    TailscaleOff(R.string.banner_tailscale_off, R.string.banner_open_tailscale),
    PiUnreachable(R.string.banner_pi_unreachable, R.string.banner_retry),
    PiError(R.string.banner_pi_error, R.string.banner_retry),

    /** 403 FORBIDDEN_IDENTITY (REST or WebSocket handshake): the Tailscale account has no access; token kept. */
    ForbiddenIdentity(R.string.banner_forbidden_identity, null),
}

/**
 * What the shell shows under every header; no banner (null) = connected. [onAction] runs the kind's action;
 * [detail] is an optional server message shown under the text.
 */
data class BannerUi(val kind: BannerKind, val onAction: (() -> Unit)? = null, val detail: String? = null)

/** Provided by the shell; screens place a [BannerSlot] under their header. */
val LocalBanner = compositionLocalOf<BannerUi?> { null }

@Composable
fun BannerSlot(modifier: Modifier = Modifier) {
    val banner = LocalBanner.current ?: return
    OfflineBanner(banner.kind, banner.onAction, modifier, banner.detail)
}

/** `surface` card with the alert icon, the message and an optional action (shown only with a callback). */
@Composable
fun OfflineBanner(kind: BannerKind, onAction: (() -> Unit)?, modifier: Modifier = Modifier, detail: String? = null) {
    val colors = LocalSecreColors.current
    Row(
        modifier
            .fillMaxWidth()
            .clip(SecreShapes.listCard)
            .background(colors.surface)
            .padding(14.dp)
            .semantics(mergeDescendants = true) { liveRegion = LiveRegionMode.Polite },
        horizontalArrangement = Arrangement.spacedBy(12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        SecreIcon(R.drawable.ic_alert, null, colors.onSurface)
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(stringResource(kind.text), style = SecreType.bodySmall, color = colors.onSurface)
            if (!detail.isNullOrBlank()) Text(detail, style = SecreType.bodySmall, color = colors.onSurface)
            val actionRes = kind.action
            if (actionRes != null && onAction != null) {
                PillButton(stringResource(actionRes), onAction, container = colors.lilac, content = colors.onLilac)
            }
        }
    }
}
