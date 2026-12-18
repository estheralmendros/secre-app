package es.secre.ui.email

import es.secre.R
import es.secre.core.api.EmailFull
import es.secre.core.time.ClockTimes
import es.secre.domain.Initials
import es.secre.domain.ReasonChips
import es.secre.domain.SenderColor
import es.secre.domain.Tone
import es.secre.ui.common.UiText

/** Label/value rows of the detail, in display order; the UI maps each kind to its label string. */
enum class FieldKind { RECEIVED, ACCOUNT, CLASS, LABELS, STATE, DIGEST, DUPLICATE }

data class DetailField(val kind: FieldKind, val value: UiText, val chips: List<String> = emptyList())

data class EmailDetailModel(
    val sender: String,
    val address: String,
    val initials: String,
    val tone: Tone,
    val subject: String,
    val fields: List<DetailField>,
)

/** Pure phrasing of `GET /inbox/{id}` (prd4 section 3); header fields only, never the body. */
object EmailDetailPresenter {
    fun of(email: EmailFull, times: ClockTimes, noSubject: String): EmailDetailModel {
        val fields = buildList {
            email.receivedAt?.let { add(DetailField(FieldKind.RECEIVED, UiText.Raw(times.longLabel(it)))) }
            add(DetailField(FieldKind.ACCOUNT, UiText.Raw(email.account)))
            add(DetailField(FieldKind.CLASS, levelName(email.level), listOfNotNull(ReasonChips.reasonChip(email.reason))))
            if (email.labels.isNotEmpty()) add(DetailField(FieldKind.LABELS, UiText.Raw(""), email.labels))
            add(DetailField(FieldKind.STATE, state(email, times)))
            digest(email, times)?.let { add(DetailField(FieldKind.DIGEST, it)) }
            if (email.duplicateOf != null) add(DetailField(FieldKind.DUPLICATE, UiText.Res(R.string.email_duplicate)))
        }
        return EmailDetailModel(
            sender = email.fromName?.takeIf { it.isNotBlank() } ?: email.fromAddr,
            address = email.fromAddr,
            initials = Initials.of(email.fromName, email.fromAddr),
            tone = if (email.level == "noise") Tone.CHIP else SenderColor.of(email.fromAddr),
            subject = email.subject.ifBlank { noSubject },
            fields = fields,
        )
    }

    private fun levelName(level: String): UiText = when (level) {
        "vip" -> UiText.Res(R.string.email_level_vip)
        "noise" -> UiText.Res(R.string.email_level_noise)
        else -> UiText.Res(R.string.email_level_normal)
    }

    private fun state(email: EmailFull, times: ClockTimes): UiText {
        val at = email.archivedAt ?: return UiText.Res(R.string.email_state_inbox)
        val date = times.dateLabel(times.dateOf(at))
        return email.folder?.let { UiText.Res(R.string.email_state_moved, it, date) } ?: UiText.Res(R.string.email_state_archived, date)
    }

    private fun digest(email: EmailFull, times: ClockTimes): UiText? {
        if (email.digestAt == null) return null
        val done = email.digestedAt ?: return UiText.Res(R.string.email_digest_pending)
        return UiText.Res(R.string.email_digest_included, times.dateLabel(times.dateOf(done)))
    }
}
