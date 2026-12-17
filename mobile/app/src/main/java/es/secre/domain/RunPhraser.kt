package es.secre.domain

import es.secre.core.api.RunItem
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.intOrNull

/**
 * First-person, past-tense phrase for a rule run ("Por qué pasó esto", prd3 §5.2). Pure: [ruleTitles] maps rule id
 * to title (fallback the id), [modes] maps a mode id or alias to its display name (see [ModeNames.map]).
 */
object RunPhraser {
    private val DRY_PREFIX = "En prueba: "

    fun phrase(run: RunItem, ruleTitles: Map<String, String>, modes: Map<String, String>): String {
        fun title(id: String) = ruleTitles[id] ?: id
        val ctx = Ctx(run, ruleTitles, modes)
        val text = when {
            run.rule.startsWith("voice:") -> voice(run, ctx)
            run.status == "skipped" -> {
                val by = run.skippedBy?.let { "«${title(it)}»" } ?: "otra regla"
                "No ejecuté «${title(run.rule)}» porque $by tenía prioridad"
            }
            run.status == "no_match" -> "«${title(run.rule)}» no se aplicó"
            else -> actionPhrase(ctx) ?: when (run.status) {
                "error" -> "Intenté «${title(run.rule)}», pero algo falló"
                "running" -> "Estoy ejecutando «${title(run.rule)}»"
                else -> "Ejecuté «${title(run.rule)}»"
            }
        }
        return if (run.dryRun) DRY_PREFIX + text else text
    }

    private class Ctx(val run: RunItem, val titles: Map<String, String>, val modes: Map<String, String>) {
        val dry get() = run.dryRun
        val data: JsonObject? = ((run.event["data"]) as? JsonObject)
        fun ruleTitle(id: String) = titles[id] ?: id
        fun modeName(id: String) = modes[id] ?: modes[id.lowercase()] ?: id
    }

    private fun voice(run: RunItem, ctx: Ctx): String {
        val text = ctx.data.str("text")
        val head = if (text.isNullOrBlank()) "Respondí a un comando de voz" else "Respondí a «$text»"
        val action = actionPhrase(ctx)
        return if (action == null) head else "$head: $action"
    }

    private class Entry(val action: String, val params: JsonElement?, val detail: JsonObject?, val suppressed: Boolean, val suppressedMode: String?)

    private fun firstGoodEntry(run: RunItem): Entry? {
        val actions = ((run.result as? JsonObject)?.get("actions") as? JsonArray) ?: return null
        for (el in actions) {
            val o = el as? JsonObject ?: continue
            val status = o.str("status")
            if (status != "ok" && status != "would_run") continue
            val action = o.str("action") ?: continue
            return Entry(
                action, o["params"], o["detail"] as? JsonObject,
                (o["suppressed"] as? JsonPrimitive)?.booleanOrNull == true, o.str("suppressed_mode"),
            )
        }
        return null
    }

    private fun actionPhrase(ctx: Ctx): String? {
        val e = firstGoodEntry(ctx.run) ?: return null
        val d = e.detail
        val p = e.params
        val dry = ctx.dry
        val from = sender(ctx)?.let { " de $it" } ?: ""
        val pString = (p as? JsonPrimitive)?.contentOrNull
        val pObj = p as? JsonObject
        return when (e.action) {
            "notify" -> notify(e, pObj.str("title"), ctx)
            "email.label" -> {
                val label = pString?.let { " como «$it»" } ?: ""
                (if (dry) "Habría etiquetado el correo$from" else "Etiqueté el correo$from") + label
            }
            "email.move" -> {
                if (!dry && d.str("skipped") != null) return "El correo${from} ya estaba archivado"
                val folder = (if (dry) pString else d.str("folder") ?: pString)?.let { " a $it" } ?: ""
                (if (dry) "Habría movido el correo$from" else "Moví el correo$from") + folder
            }
            "email.archive" -> {
                if (!dry && d.str("skipped") != null) return "El correo${from} ya estaba archivado"
                (if (dry) "Habría archivado el correo$from" else "Archivé el correo$from")
            }
            "digest.add" -> if (dry) "Habría guardado el correo$from para el resumen" else "Guardé el correo$from para el resumen"
            "digest.send" -> when {
                dry -> "Te habría enviado el resumen"
                d.bool("sent") -> "Te envié el resumen con ${count(d.int("count") ?: 0, "correo", "correos")}"
                else -> "No había correos para el resumen"
            }
            "email.archived_summary" -> {
                val n = d.int("count") ?: 0
                when {
                    dry -> "Te habría contado los correos que archivé"
                    n == 0 -> "No había correos archivados que contarte"
                    n == 1 -> "Te conté el correo que archivé"
                    else -> "Te conté los $n correos que archivé"
                }
            }
            "email.from" -> {
                val who = pObj.str("quien")?.let { " de «$it»" } ?: ""
                if (dry) "Habría buscado correos$who"
                else "Busqué correos$who y encontré ${count(d.int("matches") ?: 0, "correo", "correos")}"
            }
            "calendar.summary" -> {
                val day = pObj.str("day")?.let { " de $it" } ?: ""
                (if (dry) "Te habría enviado la agenda" else "Te envié la agenda") + day
            }
            "calendar.free_slots" -> {
                val n = d.int("free_slots")
                when {
                    dry || n == null -> if (dry) "Te habría buscado huecos libres" else "Te busqué huecos libres"
                    n == 0 -> "Te busqué huecos libres, pero no había ninguno"
                    else -> "Te busqué huecos libres ($n)"
                }
            }
            "calendar.next" -> when {
                dry -> "Te habría avisado de tu próxima reunión"
                d != null && d["event_id"] is JsonNull -> "Te dije que no te quedaban reuniones"
                else -> {
                    val related = d.int("related") ?: 0
                    "Te avisé de tu próxima reunión" +
                        if (related > 0) " con ${count(related, "correo relacionado", "correos relacionados")}" else ""
                }
            }
            "search.run" -> {
                val q = pObj.str("q")?.let { " «$it»" } ?: ""
                if (dry) "Habría buscado$q" else "Busqué$q y encontré ${count(d.int("count") ?: 0, "resultado", "resultados")}"
            }
            "context.set_mode" -> {
                val raw = d.str("mode") ?: pObj.str("mode")
                val name = raw?.let { ctx.modeName(it) }
                when {
                    dry -> "Habría cambiado al modo ${name ?: ""}".trim()
                    name == null -> "Cambié de modo"
                    d.boolOrNull("changed") == false -> "El modo ya era $name"
                    else -> "Cambié al modo $name"
                }
            }
            "context.clear_override" -> if (dry) "Habría vuelto al modo automático" else "Volví al modo automático"
            "rule.enable", "rule.disable" -> {
                val on = e.action == "rule.enable"
                val target = pString?.let { " «${ctx.ruleTitle(it)}»" }
                when {
                    target == null -> if (on) "Activé una regla" else "Desactivé una regla"
                    dry -> (if (on) "Habría activado la regla" else "Habría desactivado la regla") + target
                    else -> (if (on) "Activé la regla" else "Desactivé la regla") + target
                }
            }
            "webhook" -> {
                if (dry) "Habría llamado a un webhook"
                else "Llamé a un webhook" + (d.int("status")?.let { " (respuesta $it)" } ?: "")
            }
            else -> if (dry) "Habría ejecutado la acción ${e.action}" else "Ejecuté la acción ${e.action}"
        }
    }

    private fun notify(e: Entry, title: String?, ctx: Ctx): String {
        val quoted = title?.let { "«$it»" }
        return when {
            ctx.dry -> "Te habría avisado" + (quoted?.let { ": $it" } ?: "")
            e.suppressed -> {
                val mode = e.suppressedMode?.let { " por el modo ${ctx.modeName(it)}" } ?: ""
                "Preparé el aviso" + (quoted?.let { " $it" } ?: "") + ", pero no sonó$mode"
            }
            else -> "Te avisé" + (quoted?.let { ": $it" } ?: "")
        }
    }

    private fun sender(ctx: Ctx): String? =
        ctx.data.str("from_name")?.takeIf { it.isNotBlank() } ?: ctx.data.str("from_addr")?.takeIf { it.isNotBlank() }

    private fun count(n: Int, one: String, many: String) = if (n == 1) "1 $one" else "$n $many"

    private fun JsonObject?.str(key: String): String? = (this?.get(key) as? JsonPrimitive)?.takeIf { it.isString }?.content
    private fun JsonObject?.int(key: String): Int? = (this?.get(key) as? JsonPrimitive)?.intOrNull
    private fun JsonObject?.bool(key: String): Boolean = boolOrNull(key) == true
    private fun JsonObject?.boolOrNull(key: String): Boolean? = (this?.get(key) as? JsonPrimitive)?.booleanOrNull
}
