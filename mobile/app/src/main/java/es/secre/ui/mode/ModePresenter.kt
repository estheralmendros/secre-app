package es.secre.ui.mode

import es.secre.core.api.ContextDto
import es.secre.core.time.ClockTimes
import es.secre.domain.ModeNames
import java.time.Clock

enum class ModeHeaderKind { AUTO, MANUAL, NONE }

/** Header of the sheet; the screen turns it into "Ahora: ..." with string resources. */
data class ModeHeaderUi(
    val kind: ModeHeaderKind,
    val name: String = "",
    /** `H:mm` of the override expiry (MANUAL only). */
    val until: String? = null,
    /** Display name of the automatic mode while a manual one overrides it. */
    val autoName: String? = null,
)

/** What a mode's `min_priority` lets through; the screen maps it to a subtitle. */
enum class ModePriority {
    ALL, ALMOST_ALL, NORMAL_UP, IMPORTANT_ONLY, URGENT_ONLY, UNKNOWN;

    companion object {
        fun fromWire(s: String): ModePriority = when (s) {
            "min" -> ALL
            "low" -> ALMOST_ALL
            "default" -> NORMAL_UP
            "high" -> IMPORTANT_ONLY
            "max" -> URGENT_ONLY
            else -> UNKNOWN
        }
    }
}

data class ModeRowUi(val id: String, val name: String, val priority: ModePriority)

/** Pure mapping of `GET /context` to the mode sheet. */
class ModePresenter(clock: Clock) {
    private val times = ClockTimes(clock)

    fun header(ctx: ContextDto): ModeHeaderUi {
        val value = ctx.mode.value ?: return ModeHeaderUi(ModeHeaderKind.NONE)
        val name = ModeNames.display(ctx.modes, value)
        if (ctx.mode.source != "manual") return ModeHeaderUi(ModeHeaderKind.AUTO, name)
        val autoName = ctx.mode.auto?.value?.let { ModeNames.display(ctx.modes, it) }
        return ModeHeaderUi(ModeHeaderKind.MANUAL, name, ctx.mode.override?.until?.let(times::hm), autoName)
    }

    fun rows(ctx: ContextDto): List<ModeRowUi> =
        ctx.modes.map { ModeRowUi(it.id, ModeNames.display(ctx.modes, it.id), ModePriority.fromWire(it.minPriority)) }
}
