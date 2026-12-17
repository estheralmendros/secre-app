package es.secre.domain

import es.secre.core.api.ModeDef

/** Mode display name = first alias, else the raw id (same as `mode_display` in `app/context/plugin.py`). */
object ModeNames {
    /** id and every alias -> display name, for resolving ids or the raw text of a rule. */
    fun map(modes: List<ModeDef>): Map<String, String> = buildMap {
        for (m in modes) {
            val name = m.aliases.firstOrNull() ?: m.id
            put(m.id, name)
            for (a in m.aliases) putIfAbsent(a, name)
        }
    }

    fun display(modes: List<ModeDef>, id: String): String =
        modes.firstOrNull { it.id == id }?.aliases?.firstOrNull() ?: id
}
