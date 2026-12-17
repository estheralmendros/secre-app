package es.secre.ui.lists

import org.junit.Assert.assertEquals
import org.junit.Test

class ListValueValidatorTest {
    private fun ok(kind: ListKind, raw: String) = (ListValueValidator.check(kind, raw) as ValueCheck.Ok).value
    private fun bad(kind: ListKind, raw: String) = (ListValueValidator.check(kind, raw) as ValueCheck.Bad).problem

    @Test fun vipAcceptsFullAddressTrimmedAndLowercased() {
        assertEquals("ana@ejemplo.es", ok(ListKind.VIP, "  Ana@Ejemplo.ES "))
        assertEquals("a.b+c@sub.ejemplo.es", ok(ListKind.VIP, "a.b+c@sub.ejemplo.es"))
    }

    @Test fun vipRejectsAnythingButLocalAtDomainTld() {
        assertEquals(ValueProblem.NEEDS_ADDRESS, bad(ListKind.VIP, "ejemplo.es"))
        assertEquals(ValueProblem.NEEDS_ADDRESS, bad(ListKind.VIP, "@ejemplo.es"))
        assertEquals(ValueProblem.NEEDS_ADDRESS, bad(ListKind.VIP, "ana@"))
        assertEquals(ValueProblem.NEEDS_ADDRESS, bad(ListKind.VIP, "ana@ejemplo"))
        assertEquals(ValueProblem.NEEDS_ADDRESS, bad(ListKind.VIP, "ana@ejemplo."))
        assertEquals(ValueProblem.NEEDS_ADDRESS, bad(ListKind.VIP, "ana@@ejemplo.es"))
        assertEquals(ValueProblem.NEEDS_ADDRESS, bad(ListKind.VIP, "an a@ejemplo.es"))
    }

    @Test fun blankIsEmptyForEveryList() {
        ListKind.entries.forEach { assertEquals(ValueProblem.EMPTY, bad(it, "   ")) }
    }

    @Test fun mutedAcceptsAddressOrDomain() {
        assertEquals("ofertas@super.es", ok(ListKind.MUTED, " Ofertas@Super.es"))
        assertEquals("newsletter.com", ok(ListKind.MUTED, "Newsletter.COM"))
    }

    @Test fun mutedStripsTheAtPrefix() {
        assertEquals("promos.es", ok(ListKind.MUTED, "@Promos.es"))
        assertEquals("promos.es", ok(ListKind.MUTED, "  @promos.es "))
    }

    @Test fun mutedNeedsADotAndNoSpaces() {
        assertEquals(ValueProblem.NEEDS_DOMAIN, bad(ListKind.MUTED, "promos"))
        assertEquals(ValueProblem.NEEDS_DOMAIN, bad(ListKind.MUTED, "@promos"))
        assertEquals(ValueProblem.NEEDS_DOMAIN, bad(ListKind.MUTED, "pro mos.es"))
        assertEquals(ValueProblem.NEEDS_DOMAIN, bad(ListKind.MUTED, "promos."))
        assertEquals(ValueProblem.NEEDS_DOMAIN, bad(ListKind.MUTED, ".es"))
        assertEquals(ValueProblem.NEEDS_DOMAIN, bad(ListKind.MUTED, "ana@promos"))
    }

    @Test fun patternsAreSentAsTyped() {
        assertEquals("""(?i)Oferta\s+\d+%""", ok(ListKind.PATTERNS, """(?i)Oferta\s+\d+%"""))
        assertEquals(" Hola ", ok(ListKind.PATTERNS, " Hola "))
    }

    @Test fun rowHint() {
        assertEquals(RowHint.ADDRESS, ListValueValidator.hint("ana@super.es"))
        assertEquals(RowHint.DOMAIN, ListValueValidator.hint("super.es"))
    }
}
