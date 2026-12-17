package es.secre.domain

enum class TriggerIcon { MAIL, CLOCK, CALENDAR, WIFI, MIC, RULES }

/** Tile colors + icon for a rule by its `when` (prd3 §5.1). */
object TriggerStyle {
    data class Style(val tone: Tone, val icon: TriggerIcon)

    private val OTHER = Style(Tone.CHIP, TriggerIcon.RULES)

    fun of(trigger: String): Style = when {
        trigger.startsWith("email.") -> Style(Tone.PEACH, TriggerIcon.MAIL)
        trigger == "schedule" -> Style(Tone.SKY, TriggerIcon.CLOCK)
        trigger.startsWith("calendar.") -> Style(Tone.MINT, TriggerIcon.CALENDAR)
        trigger.startsWith("context.") -> Style(Tone.LILAC, TriggerIcon.WIFI)
        trigger.startsWith("voice.") -> Style(Tone.LILAC, TriggerIcon.MIC)
        else -> OTHER
    }
}
