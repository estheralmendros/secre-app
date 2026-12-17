package es.secre.domain

data class Segment(val text: String, val highlighted: Boolean)

/** Parses `store.snippet_html`: escaped text with literal `<mark>`/`</mark>`. Never renders HTML. */
object SnippetParser {
    private const val OPEN = "<mark>"
    private const val CLOSE = "</mark>"
    private val ENTITIES = Regex("&(amp|lt|gt|quot|#x27);")

    fun parse(snippet: String): List<Segment> {
        val out = mutableListOf<Segment>()
        var highlighted = false
        var i = 0
        val buf = StringBuilder()
        fun flush() {
            val text = unescape(buf.toString())
            buf.setLength(0)
            if (text.isEmpty()) return
            val last = out.lastOrNull()
            if (last != null && last.highlighted == highlighted) out[out.size - 1] = Segment(last.text + text, highlighted)
            else out += Segment(text, highlighted)
        }
        while (i < snippet.length) {
            when {
                snippet.startsWith(OPEN, i) -> { flush(); highlighted = true; i += OPEN.length }
                snippet.startsWith(CLOSE, i) -> { flush(); highlighted = false; i += CLOSE.length }
                else -> { buf.append(snippet[i]); i++ }
            }
        }
        flush()
        return out
    }

    private fun unescape(text: String): String = ENTITIES.replace(text) {
        when (it.groupValues[1]) {
            "amp" -> "&"
            "lt" -> "<"
            "gt" -> ">"
            "quot" -> "\""
            else -> "'"
        }
    }
}
