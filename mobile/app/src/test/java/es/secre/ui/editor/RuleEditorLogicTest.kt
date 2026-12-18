package es.secre.ui.editor

import es.secre.R
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RuleEditorLogicTest {
    private val none = emptySet<String>()

    @Test fun validIdsPass() {
        listOf("a", "0", "correo-vip", "a1-b2", "x".repeat(64)).forEach { assertNull(it, RuleIds.check(it, none)) }
    }

    @Test fun formatMatchesRuleIdRe() {
        listOf("A", "Correo", "-a", "a_b", "a b", "ñ", "a.b", "x".repeat(65), "a\n").forEach {
            assertEquals(it, IdProblem.FORMAT, RuleIds.check(it, none))
        }
    }

    @Test fun emptyIsEmptyNotFormat() {
        assertEquals(IdProblem.EMPTY, RuleIds.check("", none))
            }

    @Test fun existingAndReservedAreRefused() {
        assertEquals(IdProblem.EXISTS, RuleIds.check("a", setOf("a", "b")))
        assertEquals(IdProblem.RESERVED, RuleIds.check("context", none))
        assertEquals(IdProblem.RESERVED, RuleIds.check("commands", none))
        assertNull(RuleIds.check("contexto", none))
    }

    @Test fun problemsMapToMessageResources() {
        assertEquals(R.string.editor_id_error_format, IdProblem.FORMAT.messageRes())
        assertEquals(R.string.editor_id_error_exists, IdProblem.EXISTS.messageRes())
        assertEquals(R.string.editor_id_error_reserved, IdProblem.RESERVED.messageRes())
        assertNull(IdProblem.EMPTY.messageRes())
        assertNull((null as IdProblem?).messageRes())
    }

    @Test fun bytesAreOnlyEncodedNearTheLimit() {
        assertEquals(0, RuleSize.bytesIfNearLimit("añ".repeat(100)))
        val near = "a".repeat(RuleSize.MAX_BYTES - 1000)
        assertEquals(near.length, RuleSize.bytesIfNearLimit(near))
    }

    @Test fun templateStartsWithTheGivenId() {
        val t = RuleTemplate.text("mi-aviso")
        assertTrue(t.startsWith("id: mi-aviso\n"))
        assertTrue(t.contains("when: email.received"))
        assertTrue(t.contains("dry_run: true"))
        assertTrue(t.contains("title: \"Correo de {{ from_name or from_addr }}\""))
        assertEquals(RuleTemplate.text("mi-regla"), RuleTemplate.text())
        assertFalse(t.contains("\r"))
    }

    @Test fun syncIdReplacesOnlyTheIdLine() {
        val t = RuleTemplate.text()
        val s = RuleTemplate.syncId(t, "otra")
        assertEquals(t.replaceFirst("id: mi-regla", "id: otra"), s)
        assertEquals(1, RuleTemplate.idLine(s))
    }

    @Test fun syncIdDoesNotTouchNestedOrLaterIdKeys() {
        val text = "description: x\nid: a\nthen:\n  - webhook:\n      id: keep\n"
        assertEquals("description: x\nid: b\nthen:\n  - webhook:\n      id: keep\n", RuleTemplate.syncId(text, "b"))
        assertEquals(2, RuleTemplate.idLine(text))
    }

    @Test fun syncIdWithoutIdLineIsANoOp() {
        assertEquals("when: x\n", RuleTemplate.syncId("when: x\n", "b"))
        assertNull(RuleTemplate.idLine("when: x\n"))
    }

    @Test fun sizeCountsUtf8Bytes() {
        assertEquals(3, RuleSize.bytes("añ"))
        assertEquals(0, RuleSize.bytes(""))
    }

    @Test fun sizeLimitsAround64KbWithWarningNearIt() {
        assertFalse(RuleSize.nearLimit(10_000))
        assertTrue(RuleSize.nearLimit(RuleSize.MAX_BYTES - 1000))
        assertFalse(RuleSize.tooLarge(RuleSize.MAX_BYTES))
        assertTrue(RuleSize.tooLarge(RuleSize.MAX_BYTES + 1))
    }

    @Test fun insertsAtCursorAndMovesIt() {
        assertEquals(Insertion("ab  cd", 4), TextInsert.apply("abcd", 2, 2, "  "))
        assertEquals(Insertion("a: ", 2), TextInsert.apply("a", 1, 1, ":", 1).let { Insertion(it.text + " ", it.cursor) })
    }

    @Test fun insertReplacesTheSelectionAndHonoursReversedSelection() {
        assertEquals(Insertion("a-d", 2), TextInsert.apply("abcd", 1, 3, "-"))
        assertEquals(Insertion("a-d", 2), TextInsert.apply("abcd", 3, 1, "-"))
    }

    @Test fun templateSnippetPutsTheCursorInsideTheBraces() {
        assertEquals(Insertion("x{{  }}", 4), TextInsert.apply("x", 1, 1, "{{  }}", 3))
    }
}
