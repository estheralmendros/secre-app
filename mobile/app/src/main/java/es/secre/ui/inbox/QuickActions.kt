package es.secre.ui.inbox

import es.secre.core.api.ListChangeResult
import es.secre.core.api.ListMatch
import es.secre.domain.PublicDomains
import java.util.Locale

enum class QuickKind { VIP_ADD, VIP_REMOVE, MUTE_ADDRESS, MUTE_DOMAIN, UNMUTE }

/** One actionable row of the sheet. [confirmPublicDomain] = ask first (muting a whole public provider). */
data class QuickRow(val kind: QuickKind, val subtitle: String? = null, val confirmPublicDomain: Boolean = false)

/**
 * What the quick-actions sheet shows for one mail. [mutedGone]: the mail was muted at ingestion but the list no
 * longer matches (text instead of a row). [patternInfo]: classified by a pattern (info row, opens Listas).
 */
data class QuickModel(
    val address: String,
    val domain: String?,
    val match: ListMatch,
    val rows: List<QuickRow>,
    val mutedGone: Boolean,
    val patternInfo: Boolean,
)

/** Pure decisions of prd3 section 3.1: which rows, which request (S3) and its inverse (undo). */
object QuickActions {
    /** Body of `POST /lists/{list}/values`. */
    data class ListChange(val list: String, val add: List<String>, val remove: List<String>)

    fun model(fromAddr: String, reason: String, match: ListMatch): QuickModel {
        val address = fromAddr.trim().lowercase(Locale.ROOT)
        val domain = PublicDomains.domainOf(address)?.takeIf { it.isNotEmpty() }
        val rows = buildList {
            if (match.vip.isNotEmpty()) add(QuickRow(QuickKind.VIP_REMOVE)) else if (address.isNotEmpty()) add(QuickRow(QuickKind.VIP_ADD))
            if (match.muted.isNotEmpty()) {
                add(QuickRow(QuickKind.UNMUTE, subtitle = match.muted.joinToString(", ")))
            } else {
                if (address.isNotEmpty()) add(QuickRow(QuickKind.MUTE_ADDRESS, subtitle = address))
                if (domain != null) add(QuickRow(QuickKind.MUTE_DOMAIN, confirmPublicDomain = PublicDomains.contains(domain)))
            }
        }
        return QuickModel(
            address = address,
            domain = domain,
            match = match,
            rows = rows,
            mutedGone = reason == "muted" && match.muted.isEmpty(),
            patternInfo = reason == "pattern",
        )
    }

    fun request(kind: QuickKind, model: QuickModel): ListChange = when (kind) {
        QuickKind.VIP_ADD -> ListChange("vip", listOf(model.address), emptyList())
        QuickKind.VIP_REMOVE -> ListChange("vip", emptyList(), model.match.vip)
        QuickKind.MUTE_ADDRESS -> ListChange("muted", listOf(model.address), emptyList())
        QuickKind.MUTE_DOMAIN -> ListChange("muted", listOfNotNull(model.domain), emptyList())
        QuickKind.UNMUTE -> ListChange("muted", emptyList(), model.match.muted)
    }

    /** Undo of an applied change from what the server really added/removed; null when nothing changed. */
    fun inverse(result: ListChangeResult): ListChange? =
        if (result.added.isEmpty() && result.removed.isEmpty()) null else ListChange(result.name, result.removed, result.added)
}
