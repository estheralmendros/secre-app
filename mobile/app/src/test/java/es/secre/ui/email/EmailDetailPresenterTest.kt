package es.secre.ui.email

import es.secre.R
import es.secre.core.api.EmailFull
import es.secre.core.time.ClockTimes
import es.secre.ui.common.UiText
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class EmailDetailPresenterTest {
    private val times = ClockTimes(Clock.fixed(Instant.parse("2026-12-17T10:00:00Z"), ZoneOffset.UTC))
    private val received = Instant.parse("2026-12-16T07:12:04Z")

    private fun mail(
        name: String? = "Ana Ruiz", subject: String = "Urgente: cifras", level: String = "vip", reason: String = "vip",
        labels: List<String> = emptyList(), folder: String? = null, archivedAt: Instant? = null,
        digestAt: Instant? = null, digestedAt: Instant? = null, duplicateOf: Long? = null,
    ) = EmailFull(
        id = 1, account = "personal", fromAddr = "ana@ruiz.es", fromName = name, subject = subject, level = level,
        reason = reason, receivedAt = received, labels = labels, folder = folder, archivedAt = archivedAt,
        digestAt = digestAt, digestedAt = digestedAt, duplicateOf = duplicateOf,
    )

    private fun model(m: EmailFull) = EmailDetailPresenter.of(m, times, "(sin asunto)")
    private fun field(m: EmailFull, kind: FieldKind) = model(m).fields.firstOrNull { it.kind == kind }

    @Test fun headerFields() {
        val m = model(mail())
        assertEquals("Ana Ruiz", m.sender)
        assertEquals("ana@ruiz.es", m.address)
        assertEquals("AR", m.initials)
        assertEquals("Urgente: cifras", m.subject)
        assertEquals(es.secre.domain.SenderColor.of("ana@ruiz.es"), m.tone)
    }

    @Test fun senderFallsBackToTheAddressAndBlankSubjectIsPhrased() {
        val m = model(mail(name = null, subject = " "))
        assertEquals("ana@ruiz.es", m.sender)
        assertEquals("(sin asunto)", m.subject)
    }

    @Test fun receivedIsMadridLongDate() {
        assertEquals(UiText.Raw("miércoles 16 dic 2026, 8:12"), field(mail(), FieldKind.RECEIVED)?.value)
    }

    @Test fun accountRow() {
        assertEquals(UiText.Raw("personal"), field(mail(), FieldKind.ACCOUNT)?.value)
    }

    @Test fun classificationWithReasonChip() {
        val vip = field(mail(), FieldKind.CLASS)!!
        assertEquals(UiText.Res(R.string.email_level_vip), vip.value)
        assertEquals(listOf("Lista VIP"), vip.chips)
        val noise = field(mail(level = "noise", reason = "muted"), FieldKind.CLASS)!!
        assertEquals(UiText.Res(R.string.email_level_noise), noise.value)
        assertEquals(listOf("Silenciado"), noise.chips)
        val normal = field(mail(level = "normal", reason = "default"), FieldKind.CLASS)!!
        assertEquals(UiText.Res(R.string.email_level_normal), normal.value)
        assertEquals(emptyList<String>(), normal.chips)
    }

    @Test fun labelsAreHiddenWhenNone() {
        assertNull(field(mail(), FieldKind.LABELS))
        assertEquals(listOf("Facturas", "Banco"), field(mail(labels = listOf("Facturas", "Banco")), FieldKind.LABELS)?.chips)
    }

    @Test fun stateVariants() {
        assertEquals(UiText.Res(R.string.email_state_inbox), field(mail(), FieldKind.STATE)?.value)
        val at = Instant.parse("2026-12-16T09:00:00Z")
        assertEquals(UiText.Res(R.string.email_state_archived, "16 dic"), field(mail(archivedAt = at), FieldKind.STATE)?.value)
        assertEquals(UiText.Res(R.string.email_state_moved, "Facturas", "16 dic"), field(mail(archivedAt = at, folder = "Facturas"), FieldKind.STATE)?.value)
    }

    @Test fun stateDateCarriesTheYearWhenNotCurrent() {
        val old = Instant.parse("2025-03-02T09:00:00Z")
        assertEquals(UiText.Res(R.string.email_state_archived, "2 mar 2025"), field(mail(archivedAt = old), FieldKind.STATE)?.value)
    }

    @Test fun digestVariants() {
        assertNull(field(mail(), FieldKind.DIGEST))
        val at = Instant.parse("2026-12-16T09:00:00Z")
        assertEquals(UiText.Res(R.string.email_digest_pending), field(mail(digestAt = at), FieldKind.DIGEST)?.value)
        assertEquals(
            UiText.Res(R.string.email_digest_included, "17 dic"),
            field(mail(digestAt = at, digestedAt = Instant.parse("2026-12-17T07:00:00Z")), FieldKind.DIGEST)?.value,
        )
    }

    @Test fun duplicateRow() {
        assertNull(field(mail(), FieldKind.DUPLICATE))
        assertEquals(UiText.Res(R.string.email_duplicate), field(mail(duplicateOf = 7), FieldKind.DUPLICATE)?.value)
    }

    @Test fun fieldOrder() {
        val at = Instant.parse("2026-12-16T09:00:00Z")
        val kinds = model(mail(labels = listOf("x"), archivedAt = at, digestAt = at, duplicateOf = 3)).fields.map { it.kind }
        assertEquals(
            listOf(FieldKind.RECEIVED, FieldKind.ACCOUNT, FieldKind.CLASS, FieldKind.LABELS, FieldKind.STATE, FieldKind.DIGEST, FieldKind.DUPLICATE),
            kinds,
        )
    }
}
