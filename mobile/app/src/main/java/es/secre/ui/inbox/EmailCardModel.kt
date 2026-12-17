package es.secre.ui.inbox

import es.secre.core.api.EmailItem
import es.secre.core.time.ClockTimes
import es.secre.domain.Initials
import es.secre.domain.ReasonChips
import es.secre.domain.SenderColor
import es.secre.domain.Tone

/** What one mail card shows, already phrased; [description] is the single TalkBack unit. */
data class EmailCardModel(
    val sender: String,
    val time: String,
    val subject: String,
    val chips: List<String>,
    val initials: String,
    val tone: Tone,
    val description: String,
)

object EmailCards {
    fun of(email: EmailItem, times: ClockTimes, noSubject: String): EmailCardModel {
        val sender = email.fromName?.takeIf { it.isNotBlank() } ?: email.fromAddr
        val time = email.receivedAt?.let(times::cardTime).orEmpty()
        val subject = email.subject.ifBlank { noSubject }
        val allChips = ReasonChips.chips(email)
        val description = listOf(sender, time, subject, allChips.joinToString(", ")).filter { it.isNotBlank() }.joinToString(", ")
        return EmailCardModel(
            sender = sender,
            time = time,
            subject = subject,
            chips = ReasonChips.visible(email),
            initials = Initials.of(email.fromName, email.fromAddr),
            tone = if (email.level == "noise") Tone.CHIP else SenderColor.of(email.fromAddr),
            description = description,
        )
    }
}
