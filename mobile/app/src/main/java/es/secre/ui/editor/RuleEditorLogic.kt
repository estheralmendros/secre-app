package es.secre.ui.editor

import androidx.annotation.StringRes
import es.secre.R

/** Why an id typed for a new rule is refused. */
enum class IdProblem { EMPTY, FORMAT, EXISTS, RESERVED }

/** Mirrors `RULE_ID_RE` of `backend/app/rules/model.py` plus the reserved side-file names. */
object RuleIds {
    private val PATTERN = Regex("^[a-z0-9][a-z0-9-]{0,63}$")
    private val RESERVED = setOf("context", "commands")

    fun check(id: String, existing: Set<String>): IdProblem? = when {
        id.isEmpty() -> IdProblem.EMPTY
        !PATTERN.matches(id) -> IdProblem.FORMAT
        id in RESERVED -> IdProblem.RESERVED
        id in existing -> IdProblem.EXISTS
        else -> null
    }

    fun isValidFormat(id: String): Boolean = PATTERN.matches(id)
}

/** String resource of the message under the id field; null for none and for [IdProblem.EMPTY] (nothing typed yet is no error). */
@StringRes
fun IdProblem?.messageRes(): Int? = when (this) {
    IdProblem.FORMAT -> R.string.editor_id_error_format
    IdProblem.EXISTS -> R.string.editor_id_error_exists
    IdProblem.RESERVED -> R.string.editor_id_error_reserved
    IdProblem.EMPTY, null -> null
}

object RuleTemplate {
    const val PLACEHOLDER_ID = "mi-regla"

    private val ID_LINE = Regex("^id:.*$", RegexOption.MULTILINE)

    fun text(id: String = PLACEHOLDER_ID): String = """
        |id: $id
        |description: Qué hace esta regla
        |enabled: true
        |dry_run: true
        |priority: 0
        |when: email.received
        |then:
        |  - notify:
        |      title: "Correo de {{ from_name or from_addr }}"
        |""".trimMargin()

    /** Replaces the value of the first top-level `id:` line. */
    fun syncId(text: String, id: String): String = ID_LINE.replaceFirst(text, "id: ${id.replace("$", "\\$")}")

    /** 1-based line of the first top-level `id:` line, or null. */
    fun idLine(text: String): Int? {
        val match = ID_LINE.find(text) ?: return null
        return text.substring(0, match.range.first).count { it == '\n' } + 1
    }
}

object RuleSize {
    const val MAX_BYTES = 64 * 1024

    /** Size is only shown from 90 % of the limit. */
    const val NEAR_BYTES = MAX_BYTES / 10 * 9

    fun bytes(text: String): Int = text.toByteArray(Charsets.UTF_8).size

    /** A UTF-16 unit is at most 3 UTF-8 bytes, so shorter texts cannot be near the limit: skip encoding them. */
    fun bytesIfNearLimit(text: String): Int = if (text.length * 3 >= NEAR_BYTES) bytes(text) else 0
    fun nearLimit(bytes: Int): Boolean = bytes >= NEAR_BYTES
    fun tooLarge(bytes: Int): Boolean = bytes > MAX_BYTES
}

/** Result of inserting a snippet at the selection: the new text and where the cursor goes. */
data class Insertion(val text: String, val cursor: Int)

object TextInsert {
    fun apply(text: String, selStart: Int, selEnd: Int, snippet: String, cursorInSnippet: Int = snippet.length): Insertion {
        val a = minOf(selStart, selEnd).coerceIn(0, text.length)
        val b = maxOf(selStart, selEnd).coerceIn(0, text.length)
        return Insertion(text.substring(0, a) + snippet + text.substring(b), a + cursorInSnippet)
    }
}
