package es.secre.domain

import es.secre.core.api.EmailItem
import java.time.Instant
import org.junit.Assert.assertEquals
import org.junit.Test

class ReasonChipsTest {
    private val t = Instant.parse("2026-12-17T07:00:00Z")
    private fun mail(
        reason: String = "default", folder: String? = null, archived: Boolean = false,
        digestAt: Boolean = false, digested: Boolean = false, labels: List<String> = emptyList(),
    ) = EmailItem(
        id = 1, reason = reason, folder = folder, labels = labels,
        archivedAt = if (archived) t else null,
        digestAt = if (digestAt) t else null,
        digestedAt = if (digested) t else null,
    )

    @Test fun reasonRows() {
        assertEquals(listOf("Lista VIP"), ReasonChips.chips(mail("vip")))
        assertEquals(listOf("Silenciado"), ReasonChips.chips(mail("muted")))
        assertEquals(listOf("Patrón"), ReasonChips.chips(mail("pattern")))
        assertEquals(listOf("Boletín"), ReasonChips.chips(mail("newsletter")))
        assertEquals(emptyList<String>(), ReasonChips.chips(mail("default")))
        assertEquals(emptyList<String>(), ReasonChips.chips(mail("something-new")))
    }

    @Test fun archivedRows() {
        assertEquals(listOf("Archivado"), ReasonChips.chips(mail(archived = true)))
        assertEquals(listOf("Movido a Facturas"), ReasonChips.chips(mail(archived = true, folder = "Facturas")))
        assertEquals(emptyList<String>(), ReasonChips.chips(mail(folder = "Facturas")))
    }

    @Test fun digestRows() {
        assertEquals(listOf("En el resumen"), ReasonChips.chips(mail(digestAt = true)))
        assertEquals(emptyList<String>(), ReasonChips.chips(mail(digestAt = true, digested = true)))
    }

    @Test fun orderAndLabels() {
        val m = mail("newsletter", archived = true, digestAt = true, labels = listOf("a", "b"))
        assertEquals(listOf("Boletín", "Archivado", "En el resumen", "a", "b"), ReasonChips.chips(m))
    }

    @Test fun visibleCapsAtThreePlusCount() {
        val m = mail("newsletter", archived = true, digestAt = true, labels = listOf("a", "b"))
        assertEquals(listOf("Boletín", "Archivado", "En el resumen", "+2"), ReasonChips.visible(m))
        assertEquals(listOf("Boletín", "Archivado", "En el resumen"), ReasonChips.visible(mail("newsletter", archived = true, digestAt = true)))
        assertEquals(listOf("Lista VIP"), ReasonChips.visible(mail("vip")))
    }
}
