package es.secre.ui.today

import es.secre.core.api.CalendarNext
import es.secre.core.api.CalendarToday
import es.secre.core.api.ContextDto
import es.secre.core.api.EmailItem
import es.secre.core.time.ClockTimes
import es.secre.core.time.RelativeTime
import es.secre.domain.Initials
import es.secre.domain.ModeNames
import es.secre.domain.SenderColor
import es.secre.domain.Tone
import java.time.Clock
import java.time.Duration

data class HeroUi(
    val eventId: String,
    val time: String,
    val title: String,
    val detail: String?,
    val htmlLink: String?,
    val relatedCount: Int,
)

data class FreeSlotUi(val duration: String, val interval: String)

data class EventMiniUi(val time: String, val title: String, val location: String?)

data class VipRowUi(
    val id: Long,
    val sender: String,
    val initials: String,
    val tone: Tone,
    val subject: String,
    val time: String,
)

/** [recent] = VIP items of the last 24 h, [capped] = the whole 20-item page qualifies (so the true count may be higher). */
data class VipUi(val recent: Int, val capped: Boolean, val rows: List<VipRowUi>)

enum class ModeChipKind { AUTO, MANUAL_UNTIL, MANUAL, NONE }

data class ModeChipUi(val kind: ModeChipKind, val name: String = "", val until: String? = null)

/** Pure mapping of API data to what Hoy shows (prd3 section 2); [clock] is the app's injected clock. */
class TodayPresenter(private val clock: Clock) {
    private val times = ClockTimes(clock)
    private val relative = RelativeTime(clock)

    fun hero(next: CalendarNext?): HeroUi? {
        val e = next?.event ?: return null
        val names = e.attendees.map { it.substringBefore('@') }.filter { it.isNotBlank() }
        val shown = names.take(MAX_ATTENDEES).joinToString(", ")
        val attendees = when {
            names.isEmpty() -> null
            names.size > MAX_ATTENDEES -> "$shown y ${names.size - MAX_ATTENDEES} más"
            else -> shown
        }
        val detail = listOfNotNull(e.location?.trim()?.ifEmpty { null }, attendees).joinToString(" · ").ifEmpty { null }
        return HeroUi(e.eventId, times.hm(e.start), e.title, detail, e.htmlLink, next.related.size)
    }

    fun freeSlot(today: CalendarToday?): FreeSlotUi? {
        val s = today?.freeSlots?.firstOrNull() ?: return null
        return FreeSlotUi(relative.duration(s.minutes), "${times.hm(s.start)} – ${times.hm(s.end)}")
    }

    /** First timed event after now that is not the hero (transparent ones included). */
    fun nextEvent(today: CalendarToday?, heroEventId: String?): EventMiniUi? {
        val now = clock.instant()
        val e = today?.events.orEmpty()
            .filter { it.start.isAfter(now) && it.eventId != heroEventId }
            .minByOrNull { it.start } ?: return null
        return EventMiniUi(times.hm(e.start), e.title, e.location?.trim()?.ifEmpty { null })
    }

    fun vip(items: List<EmailItem>): VipUi {
        val since = clock.instant().minus(Duration.ofHours(24))
        val recent = items.mapNotNull { mail -> mail.receivedAt?.takeIf { !it.isBefore(since) }?.let { mail to it } }
        val rows = recent.sortedByDescending { it.second }.take(VIP_ROWS).map { (it, receivedAt) ->
            VipRowUi(
                id = it.id,
                sender = it.fromName?.takeIf { n -> n.isNotBlank() } ?: it.fromAddr,
                initials = Initials.of(it.fromName, it.fromAddr),
                tone = SenderColor.of(it.fromAddr),
                subject = it.subject,
                time = times.cardTime(receivedAt),
            )
        }
        return VipUi(recent.size, capped = items.size >= VIP_LIMIT && recent.size == items.size, rows = rows)
    }

    /** Null (chip hidden) when `context.yml` defines no modes. */
    fun modeChip(ctx: ContextDto?): ModeChipUi? {
        if (ctx == null || ctx.modes.isEmpty()) return null
        val value = ctx.mode.value ?: return ModeChipUi(ModeChipKind.NONE)
        val name = ModeNames.display(ctx.modes, value)
        if (ctx.mode.source != "manual") return ModeChipUi(ModeChipKind.AUTO, name)
        val until = ctx.mode.override?.until
        return if (until != null) ModeChipUi(ModeChipKind.MANUAL_UNTIL, name, times.hm(until)) else ModeChipUi(ModeChipKind.MANUAL, name)
    }

    companion object {
        const val VIP_LIMIT = 20
        private const val VIP_ROWS = 2
        private const val MAX_ATTENDEES = 3
    }
}
