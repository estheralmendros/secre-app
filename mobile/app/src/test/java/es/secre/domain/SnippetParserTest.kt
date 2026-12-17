package es.secre.domain

import org.junit.Assert.assertEquals
import org.junit.Test

class SnippetParserTest {
    private fun s(t: String, h: Boolean) = Segment(t, h)

    @Test fun plainText() {
        assertEquals(listOf(s("hola", false)), SnippetParser.parse("hola"))
    }

    @Test fun emptyInput() {
        assertEquals(emptyList<Segment>(), SnippetParser.parse(""))
    }

    @Test fun highlightMiddle() {
        assertEquals(
            listOf(s("el presente ", false), s("contrato", true), s(" tendrá", false)),
            SnippetParser.parse("el presente <mark>contrato</mark> tendrá"),
        )
    }

    @Test fun unescapesOnlyHtmlEscapeEntities() {
        assertEquals(
            listOf(s("a & b < c > d \" e ' f &nbsp; &copy;", false)),
            SnippetParser.parse("a &amp; b &lt; c &gt; d &quot; e &#x27; f &nbsp; &copy;"),
        )
    }

    @Test fun singlePassUnescape() {
        assertEquals(listOf(s("&lt;", false)), SnippetParser.parse("&amp;lt;"))
        assertEquals(listOf(s("&#x27;", false)), SnippetParser.parse("&amp;#x27;"))
    }

    @Test fun escapedMarkTokenIsLiteralText() {
        assertEquals(listOf(s("<mark>x</mark>", false)), SnippetParser.parse("&lt;mark&gt;x&lt;/mark&gt;"))
    }

    @Test fun unmatchedOpenHighlightsToTheEnd() {
        assertEquals(
            listOf(s("a ", false), s("b c", true)),
            SnippetParser.parse("a <mark>b c"),
        )
    }

    @Test fun strayCloseIsDropped() {
        assertEquals(listOf(s("a b", false)), SnippetParser.parse("a </mark>b"))
    }

    @Test fun nestedOpenDoesNotNest() {
        assertEquals(listOf(s("a ", false), s("b c", true), s(" d", false)), SnippetParser.parse("a <mark>b <mark>c</mark> d"))
    }

    @Test fun emptySegmentsRemovedAndSameFlagMerged() {
        assertEquals(listOf(s("ab", true)), SnippetParser.parse("<mark>a</mark><mark>b</mark>"))
        assertEquals(listOf(s("x", false)), SnippetParser.parse("<mark></mark>x"))
    }

    @Test fun otherHtmlStaysLiteral() {
        assertEquals(listOf(s("<b>x</b>", false)), SnippetParser.parse("<b>x</b>"))
    }
}
