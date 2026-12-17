package es.secre.ui.lists

import java.util.Locale

/** The three lists of S3; [wire] is the `{name}` of `/lists/{name}`. */
enum class ListKind(val wire: String) {
    VIP("vip"), MUTED("muted"), PATTERNS("patterns");

    companion object {
        fun fromWire(wire: String?): ListKind? = entries.firstOrNull { it.wire == wire }
    }
}

enum class ValueProblem { EMPTY, NEEDS_ADDRESS, NEEDS_DOMAIN }

sealed interface ValueCheck {
    data class Ok(val value: String) : ValueCheck
    data class Bad(val problem: ValueProblem) : ValueCheck
}

/** Kind hint of a Silenciados row. */
enum class RowHint { ADDRESS, DOMAIN }

/** Client-side checks of prd4 section 2 (the server still decides); pure. */
object ListValueValidator {
    private val DOMAIN = Regex("^[a-z0-9_-]+(\\.[a-z0-9_-]+)+$")
    private val ADDRESS = Regex("^[^@\\s]+@[a-z0-9_-]+(\\.[a-z0-9_-]+)+$")

    fun check(kind: ListKind, raw: String): ValueCheck {
        if (raw.isBlank()) return ValueCheck.Bad(ValueProblem.EMPTY)
        return when (kind) {
            ListKind.PATTERNS -> ValueCheck.Ok(raw)
            ListKind.VIP -> {
                val v = normalise(raw)
                if (ADDRESS.matches(v)) ValueCheck.Ok(v) else ValueCheck.Bad(ValueProblem.NEEDS_ADDRESS)
            }
            ListKind.MUTED -> {
                val v = normalise(raw).removePrefix("@")
                if (ADDRESS.matches(v) || DOMAIN.matches(v)) ValueCheck.Ok(v) else ValueCheck.Bad(ValueProblem.NEEDS_DOMAIN)
            }
        }
    }

    fun hint(value: String): RowHint = if ('@' in value) RowHint.ADDRESS else RowHint.DOMAIN

    private fun normalise(raw: String) = raw.trim().lowercase(Locale.ROOT)
}
