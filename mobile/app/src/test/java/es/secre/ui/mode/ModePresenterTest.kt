package es.secre.ui.mode

import es.secre.core.api.ContextDto
import es.secre.core.api.ContextMode
import es.secre.core.api.ContextRow
import es.secre.core.api.ModeDef
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class ModePresenterTest {
    private val p = ModePresenter(Clock.fixed(Instant.parse("2026-12-17T09:00:00Z"), ZoneOffset.UTC))
    private val modes = listOf(
        ModeDef("casa", "min"),
        ModeDef("trabajo", "default"),
        ModeDef("no-molestar", "high", listOf("no molestar")),
    )

    private fun ctx(mode: ContextMode) = ContextDto(mode = mode, modes = modes)

    @Test fun autoHeader() {
        val h = p.header(ctx(ContextMode(value = "trabajo", source = "auto")))
        assertEquals(ModeHeaderUi(ModeHeaderKind.AUTO, "trabajo"), h)
    }

    @Test fun manualHeaderWithUntilAndAutoName() {
        val h = p.header(
            ctx(
                ContextMode(
                    value = "no-molestar",
                    source = "manual",
                    override = ContextRow("no-molestar", until = Instant.parse("2026-12-18T07:00:00Z")),
                    auto = ContextRow("casa"),
                ),
            ),
        )
        assertEquals(ModeHeaderUi(ModeHeaderKind.MANUAL, "no molestar", until = "8:00", autoName = "casa"), h)
    }

    @Test fun manualWithoutUntil() {
        val h = p.header(ctx(ContextMode(value = "casa", source = "manual", override = ContextRow("casa"))))
        assertEquals(ModeHeaderUi(ModeHeaderKind.MANUAL, "casa"), h)
        assertNull(h.until)
    }

    @Test fun noMode() {
        assertEquals(ModeHeaderUi(ModeHeaderKind.NONE), p.header(ctx(ContextMode())))
    }

    @Test fun rowsUseDisplayNamesAndPriorityKinds() {
        val rows = p.rows(ContextDto(modes = modes + ModeDef("x", "max") + ModeDef("y", "low") + ModeDef("z", "weird")))
        assertEquals(
            listOf("casa", "trabajo", "no molestar", "x", "y", "z"),
            rows.map { it.name },
        )
        assertEquals(
            listOf(
                ModePriority.ALL, ModePriority.NORMAL_UP, ModePriority.IMPORTANT_ONLY, ModePriority.URGENT_ONLY,
                ModePriority.ALMOST_ALL, ModePriority.UNKNOWN,
            ),
            rows.map { it.priority },
        )
    }
}
