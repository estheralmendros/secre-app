package es.secre.domain

import java.util.Locale

object PublicDomains {
    val all: Set<String> = setOf(
        "gmail.com", "googlemail.com", "hotmail.com", "hotmail.es", "outlook.com", "outlook.es", "live.com",
        "msn.com", "yahoo.com", "yahoo.es", "icloud.com", "me.com", "aol.com", "gmx.com", "gmx.es",
        "proton.me", "protonmail.com",
    )

    fun contains(domain: String): Boolean = domain.trim().removePrefix("@").lowercase(Locale.ROOT) in all

    /** Part after the last `@` of a trimmed, lowercased address; null when there is no `@`. */
    fun domainOf(address: String): String? {
        val a = address.trim().lowercase(Locale.ROOT)
        val at = a.lastIndexOf('@')
        return if (at < 0) null else a.substring(at + 1)
    }
}
