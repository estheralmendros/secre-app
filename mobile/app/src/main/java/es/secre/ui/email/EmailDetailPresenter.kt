package es.secre.ui.email

import es.secre.core.api.EmailFull
import es.secre.core.time.ClockTimes
import es.secre.domain.Initials
import es.secre.domain.ReasonChips
import es.secre.domain.SenderColor
import es.secre.domain.Tone

/** Label/value rows of the detail, in display order; the UI maps each kind to its label string. */
enum class FieldKind { RECEIVED, ACCOUNT, CLASS, LABELS, STATE, DIGEST, DUPLICATE }

data class DetailField(val kind: FieldKind, val value: String, val chips: List<String> = emptyList())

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
            email.receivedAt?.let { add(DetailField(FieldKind.RECEIVED, times.longLabel(it))) }
            add(DetailField(FieldKind.ACCOUNT, email.account))
            add(DetailField(FieldKind.CLASS, levelName(email.level), listOfNotNull(ReasonChips.reasonChip(email.reason))))
            if (email.labels.isNotEmpty()) add(DetailField(FieldKind.LABELS, "", email.labels))
            add(DetailField(FieldKind.STATE, state(email, times)))
            digest(email, times)?.let { add(DetailField(FieldKind.DIGEST, it)) }
            if (email.duplicateOf != null) add(DetailField(FieldKind.DUPLICATE, "Duplicado de otro correo"))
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

    private fun levelName(level: String) = when (level) {
        "vip" -> "VIP"
        "noise" -> "Ruido"
        else -> "Normal"
    }

    private fun state(email: EmailFull, times: ClockTimes): String {
        val at = email.archivedAt ?: return "En la bandeja de entrada"
        val date = times.dateLabel(times.dateOf(at))
        return email.folder?.let { "Movido a $it el $date" } ?: "Archivado el $date"
    }

    private fun digest(email: EmailFull, times: ClockTimes): String? {
        if (email.digestAt == null) return null
        val done = email.digestedAt ?: return "Pendiente del próximo resumen"
        return "Incluido en el resumen del ${times.dateLabel(times.dateOf(done))}"
    }
}
