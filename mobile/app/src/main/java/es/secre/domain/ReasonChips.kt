package es.secre.domain

import es.secre.core.api.EmailItem

object ReasonChips {
    const val MAX_VISIBLE = 3

    /** The chip of the classification reason alone; null for default or unknown reasons. */
    fun reasonChip(reason: String): String? = when (reason) {
        "vip" -> "Lista VIP"
        "muted" -> "Silenciado"
        "pattern" -> "Patrón"
        "newsletter" -> "Boletín"
        else -> null
    }

    fun chips(email: EmailItem): List<String> = buildList {
        reasonChip(email.reason)?.let(::add)
        if (email.archivedAt != null) add(email.folder?.let { "Movido a $it" } ?: "Archivado")
        if (email.digestAt != null && email.digestedAt == null) add("En el resumen")
        addAll(email.labels)
    }

    /** At most [MAX_VISIBLE] chips, then `+N` for the rest. */
    fun visible(email: EmailItem): List<String> {
        val all = chips(email)
        return if (all.size <= MAX_VISIBLE) all else all.take(MAX_VISIBLE) + "+${all.size - MAX_VISIBLE}"
    }
}
