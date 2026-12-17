package es.secre.domain

import es.secre.core.api.EmailItem

object ReasonChips {
    const val MAX_VISIBLE = 3

    fun chips(email: EmailItem): List<String> = buildList {
        when (email.reason) {
            "vip" -> add("Lista VIP")
            "muted" -> add("Silenciado")
            "pattern" -> add("Patrón")
            "newsletter" -> add("Boletín")
        }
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
