package es.secre.domain

import es.secre.core.api.RunItem
import es.secre.core.api.SecreJson
import org.junit.Assert.assertEquals
import org.junit.Test

class RunPhraserTest {
    private val titles = mapOf("vip-alert" to "Aviso VIP", "other" to "Otra regla", "r1" to "Resumen diario")
    private val modes = mapOf("work" to "trabajo", "trabajo" to "trabajo", "dnd" to "no molestar")

    private val emailEvent = """{"type":"email.received","ts":"2026-12-17T07:12:00Z","device_id":null,
        "data":{"from_name":"Ana Ruiz","from_addr":"ana@x.com","subject":"Urgente"}}"""
    private val addrOnlyEvent = """{"type":"email.received","ts":"2026-12-17T07:12:00Z","device_id":null,
        "data":{"from_name":"","from_addr":"ana@x.com"}}"""
    private val scheduleEvent = """{"type":"schedule.tick","ts":"2026-12-17T07:12:00Z","device_id":null,"data":{}}"""

    private fun run(
        actions: String? = null, rule: String = "vip-alert", status: String = "ok", dry: Boolean = false,
        event: String = emailEvent, skippedBy: String? = null, error: String? = null, rawResult: String? = null,
    ): RunItem {
        val result = rawResult ?: if (actions == null) "null" else """{"actions":[$actions],"would_stop":false}"""
        val sk = if (skippedBy == null) "null" else "\"$skippedBy\""
        val er = if (error == null) "null" else "\"$error\""
        return SecreJson.decodeFromString(
            """{"id":1,"rule":"$rule","ts":"2026-12-17T07:12:01Z","status":"$status","dry_run":$dry,"late":false,
               "skipped_by":$sk,"error":$er,"event":$event,"result":$result}""",
        )
    }

    private fun ok(action: String, params: String = "{}", detail: String = "{}", extra: String = "") =
        """{"action":"$action","params":$params,"status":"ok","detail":$detail$extra}"""

    private fun would(action: String, params: String = "{}") = """{"action":"$action","params":$params,"status":"would_run"}"""

    private fun phrase(r: RunItem) = RunPhraser.phrase(r, titles, modes)

    @Test fun notifyLive() {
        val r = run(ok("notify", """{"title":"Correo VIP: Ana Ruiz","body":"x"}""", """{"ntfy_id":null}"""))
        assertEquals("Te avisé: «Correo VIP: Ana Ruiz»", phrase(r))
    }

    @Test fun notifySuppressedNamesTheMode() {
        val r = run(ok("notify", """{"title":"Hola"}""", extra = ""","suppressed":true,"suppressed_mode":"work""""))
        assertEquals("Preparé el aviso «Hola», pero no sonó por el modo trabajo", phrase(r))
    }

    @Test fun notifySuppressedUnknownModeKeepsRawId() {
        val r = run(ok("notify", """{"title":"Hola"}""", extra = ""","suppressed":true,"suppressed_mode":"zen""""))
        assertEquals("Preparé el aviso «Hola», pero no sonó por el modo zen", phrase(r))
    }

    @Test fun emailLabel() {
        assertEquals(
            "Etiqueté el correo de Ana Ruiz como «Facturas»",
            phrase(run(ok("email.label", "\"Facturas\"", """{"email_id":3,"label":"Facturas"}"""))),
        )
    }

    @Test fun senderFallsBackToAddressThenOmitted() {
        assertEquals(
            "Archivé el correo de ana@x.com",
            phrase(run(ok("email.archive", "{}", """{"email_id":3,"folder":"Archivo"}"""), event = addrOnlyEvent)),
        )
        assertEquals(
            "Archivé el correo",
            phrase(run(ok("email.archive", "{}", """{"email_id":3,"folder":"Archivo"}"""), event = scheduleEvent)),
        )
    }

    @Test fun emailMoveAndSkipped() {
        assertEquals(
            "Moví el correo de Ana Ruiz a Facturas",
            phrase(run(ok("email.move", "\"Facturas\"", """{"email_id":3,"folder":"Facturas"}"""))),
        )
        assertEquals(
            "El correo de Ana Ruiz ya estaba archivado",
            phrase(run(ok("email.move", "\"Facturas\"", """{"email_id":3,"folder":"Facturas","skipped":"already archived"}"""))),
        )
    }

    @Test fun emailArchiveAndSkipped() {
        assertEquals("Archivé el correo de Ana Ruiz", phrase(run(ok("email.archive", "{}", """{"email_id":3,"folder":"A"}"""))))
        assertEquals(
            "El correo de Ana Ruiz ya estaba archivado",
            phrase(run(ok("email.archive", "{}", """{"email_id":3,"folder":"A","skipped":"already archived"}"""))),
        )
    }

    @Test fun digestAdd() {
        assertEquals("Guardé el correo de Ana Ruiz para el resumen", phrase(run(ok("digest.add", "{}", """{"email_id":3,"queued":true}"""))))
    }

    @Test fun digestSend() {
        assertEquals("Te envié el resumen con 3 correos", phrase(run(ok("digest.send", "{}", """{"count":3,"sent":true}"""), event = scheduleEvent)))
        assertEquals("Te envié el resumen con 1 correo", phrase(run(ok("digest.send", "{}", """{"count":1,"sent":true}"""), event = scheduleEvent)))
        assertEquals("No había correos para el resumen", phrase(run(ok("digest.send", "{}", """{"count":0,"sent":false}"""), event = scheduleEvent)))
    }

    @Test fun archivedSummary() {
        assertEquals("Te conté los 4 correos que archivé", phrase(run(ok("email.archived_summary", "{}", """{"count":4,"sent":true}"""))))
        assertEquals("Te conté el correo que archivé", phrase(run(ok("email.archived_summary", "{}", """{"count":1,"sent":true}"""))))
        assertEquals("No había correos archivados que contarte", phrase(run(ok("email.archived_summary", "{}", """{"count":0,"sent":false}"""))))
    }

    @Test fun emailFrom() {
        assertEquals(
            "Busqué correos de «Ana» y encontré 3 correos",
            phrase(run(ok("email.from", """{"quien":"Ana"}""", """{"matches":3,"shown":3}"""))),
        )
        assertEquals(
            "Busqué correos de «Ana» y encontré 1 correo",
            phrase(run(ok("email.from", """{"quien":"Ana"}""", """{"matches":1,"shown":1}"""))),
        )
    }

    @Test fun calendarSummary() {
        val d = """{"day":"2026-12-18","meetings":2,"all_day":0,"free_slots":1,"vip_pending":null}"""
        assertEquals("Te envié la agenda", phrase(run(ok("calendar.summary", "{}", d))))
        assertEquals("Te envié la agenda de mañana", phrase(run(ok("calendar.summary", """{"day":"mañana"}""", d))))
    }

    @Test fun calendarFreeSlots() {
        assertEquals("Te busqué huecos libres (3)", phrase(run(ok("calendar.free_slots", "{}", """{"day":"d","part":null,"free_slots":3}"""))))
        assertEquals(
            "Te busqué huecos libres, pero no había ninguno",
            phrase(run(ok("calendar.free_slots", "{}", """{"day":"d","part":null,"free_slots":0}"""))),
        )
        assertEquals("Te busqué huecos libres", phrase(run(ok("calendar.free_slots", "{}", """{"free_slots":null}"""))))
    }

    @Test fun calendarNext() {
        assertEquals("Te avisé de tu próxima reunión", phrase(run(ok("calendar.next", "{}", """{"event_id":"e","start":"x","related":0}"""))))
        assertEquals(
            "Te avisé de tu próxima reunión con 2 correos relacionados",
            phrase(run(ok("calendar.next", "{}", """{"event_id":"e","start":"x","related":2}"""))),
        )
        assertEquals(
            "Te avisé de tu próxima reunión con 1 correo relacionado",
            phrase(run(ok("calendar.next", "{}", """{"event_id":"e","start":"x","related":1}"""))),
        )
        assertEquals(
            "Te dije que no te quedaban reuniones",
            phrase(run(ok("calendar.next", "{}", """{"event_id":null,"start":null,"related":0}"""))),
        )
    }

    @Test fun searchRun() {
        assertEquals("Busqué «contrato» y encontré 3 resultados", phrase(run(ok("search.run", """{"q":"contrato"}""", """{"count":3,"hits":[]}"""))))
        assertEquals("Busqué «contrato» y encontré 1 resultado", phrase(run(ok("search.run", """{"q":"contrato"}""", """{"count":1,"hits":[]}"""))))
    }

    @Test fun contextSetMode() {
        val p = """{"mode":"work","manual":false}"""
        assertEquals("Cambié al modo trabajo", phrase(run(ok("context.set_mode", p, """{"mode":"work","manual":false,"changed":true}"""))))
        assertEquals("El modo ya era trabajo", phrase(run(ok("context.set_mode", p, """{"mode":"work","manual":false,"changed":false}"""))))
        assertEquals("Cambié al modo zen", phrase(run(ok("context.set_mode", """{"mode":"zen"}""", """{"mode":"zen","changed":true}"""))))
    }

    @Test fun contextClearOverride() {
        assertEquals("Volví al modo automático", phrase(run(ok("context.clear_override", "{}", """{"cleared":true,"mode":"work"}"""))))
    }

    @Test fun ruleEnableDisableUseTitles() {
        assertEquals("Activé la regla «Otra regla»", phrase(run(ok("rule.enable", "\"other\"", """{"rule":"other","enabled":true}"""))))
        assertEquals("Desactivé la regla «Otra regla»", phrase(run(ok("rule.disable", "\"other\"", """{"rule":"other","enabled":false}"""))))
        assertEquals("Desactivé la regla «ghost»", phrase(run(ok("rule.disable", "\"ghost\"", """{"rule":"ghost","enabled":false}"""))))
    }

    @Test fun webhook() {
        assertEquals("Llamé a un webhook (respuesta 200)", phrase(run(ok("webhook", "{}", """{"status":200,"body":""}"""))))
        assertEquals("Llamé a un webhook", phrase(run(ok("webhook", "{}", "{}"))))
    }

    @Test fun unknownAction() {
        assertEquals("Ejecuté la acción foo.bar", phrase(run(ok("foo.bar"))))
    }

    @Test fun firstOkEntryWinsEvenAfterAnError() {
        val bad = """{"action":"notify","params":{},"status":"error","error":"boom"}"""
        val r = run(bad + "," + ok("email.archive", "{}", """{"folder":"A"}"""), status = "error")
        assertEquals("Archivé el correo de Ana Ruiz", phrase(r))
    }

    // --- dry runs ---

    @Test fun dryRunUsesConditionalAndPrefix() {
        assertEquals(
            "En prueba: Te habría avisado: «Hola»",
            phrase(run(would("notify", """{"title":"Hola"}"""), status = "dry_run", dry = true)),
        )
        assertEquals(
            "En prueba: Habría etiquetado el correo de Ana Ruiz como «Facturas»",
            phrase(run(would("email.label", "\"Facturas\""), status = "dry_run", dry = true)),
        )
        assertEquals(
            "En prueba: Habría movido el correo de Ana Ruiz a Facturas",
            phrase(run(would("email.move", "\"Facturas\""), status = "dry_run", dry = true)),
        )
        assertEquals("En prueba: Habría archivado el correo de Ana Ruiz", phrase(run(would("email.archive"), status = "dry_run", dry = true)))
    }

    @Test fun dryRunEveryOtherAction() {
        fun d(action: String, params: String = "{}") = phrase(run(would(action, params), status = "dry_run", dry = true, event = scheduleEvent))
        assertEquals("En prueba: Habría guardado el correo para el resumen", d("digest.add"))
        assertEquals("En prueba: Te habría enviado el resumen", d("digest.send"))
        assertEquals("En prueba: Te habría contado los correos que archivé", d("email.archived_summary"))
        assertEquals("En prueba: Habría buscado correos de «Ana»", d("email.from", """{"quien":"Ana"}"""))
        assertEquals("En prueba: Te habría enviado la agenda", d("calendar.summary"))
        assertEquals("En prueba: Te habría enviado la agenda de mañana", d("calendar.summary", """{"day":"mañana"}"""))
        assertEquals("En prueba: Te habría buscado huecos libres", d("calendar.free_slots"))
        assertEquals("En prueba: Te habría avisado de tu próxima reunión", d("calendar.next"))
        assertEquals("En prueba: Habría buscado «x»", d("search.run", """{"q":"x"}"""))
        assertEquals("En prueba: Habría cambiado al modo trabajo", d("context.set_mode", """{"mode":"work"}"""))
        assertEquals("En prueba: Habría vuelto al modo automático", d("context.clear_override"))
        assertEquals("En prueba: Habría activado la regla «Otra regla»", d("rule.enable", "\"other\""))
        assertEquals("En prueba: Habría desactivado la regla «Otra regla»", d("rule.disable", "\"other\""))
        assertEquals("En prueba: Habría llamado a un webhook", d("webhook"))
        assertEquals("En prueba: Habría ejecutado la acción foo.bar", d("foo.bar"))
    }

    @Test fun dryRunWithOnlyErrorEntries() {
        val bad = """{"action":"notify","params":{},"status":"error","error":"bad template"}"""
        assertEquals(
            "En prueba: Intenté «Aviso VIP», pero algo falló",
            phrase(run(bad, status = "error", dry = true, error = "notify: bad template")),
        )
    }

    // --- run-level overrides ---

    @Test fun errorWithNoSuccessfulEntry() {
        val bad = """{"action":"notify","params":{},"status":"error","error":"boom"}"""
        assertEquals("Intenté «Aviso VIP», pero algo falló", phrase(run(bad, status = "error", error = "notify: boom")))
        assertEquals("Intenté «Aviso VIP», pero algo falló", phrase(run(status = "error", error = "x")))
    }

    @Test fun skipped() {
        assertEquals(
            "No ejecuté «Aviso VIP» porque «Otra regla» tenía prioridad",
            phrase(run(status = "skipped", skippedBy = "other")),
        )
        assertEquals(
            "No ejecuté «Aviso VIP» porque «desconocida» tenía prioridad",
            phrase(run(status = "skipped", skippedBy = "desconocida")),
        )
        assertEquals("No ejecuté «Aviso VIP» porque otra regla tenía prioridad", phrase(run(status = "skipped")))
    }

    @Test fun noMatch() {
        assertEquals("«Aviso VIP» no se aplicó", phrase(run(status = "no_match")))
    }

    @Test fun ruleTitleFallsBackToId() {
        assertEquals("«mystery» no se aplicó", phrase(run(rule = "mystery", status = "no_match")))
    }

    // --- voice ---

    @Test fun voiceRunWithAction() {
        val ev = """{"type":"voice.command","ts":"2026-12-17T07:12:00Z","device_id":2,"data":{"text":"¿qué tengo hoy?"}}"""
        val r = run(ok("calendar.summary", "{}", """{"day":"d"}"""), rule = "voice:agenda", event = ev)
        assertEquals("Respondí a «¿qué tengo hoy?»: Te envié la agenda", phrase(r))
    }

    @Test fun voiceRunWithoutAction() {
        val ev = """{"type":"voice.command","ts":"x","device_id":2,"data":{"text":"hola"}}"""
        assertEquals("Respondí a «hola»", phrase(run(rule = "voice:saludo", event = ev, actions = "")))
        assertEquals("Respondí a «hola»", phrase(run(rule = "voice:saludo", event = ev)))
    }

    @Test fun voiceRunMissingText() {
        assertEquals("Respondí a un comando de voz", phrase(run(rule = "voice:x", event = scheduleEvent)))
    }

    // --- missing fields ---

    @Test fun missingResultAndEventFallbacks() {
        assertEquals("Ejecuté «Aviso VIP»", phrase(run()))
        assertEquals("Ejecuté «Aviso VIP»", phrase(run(rawResult = """{"would_stop":false}""")))
        assertEquals("Ejecuté «Aviso VIP»", phrase(run(actions = "", event = "{}")))
    }

    @Test fun missingDetailAndParamsDoNotCrash() {
        fun p(a: String) = phrase(run("""{"action":"$a","status":"ok"}"""))
        assertEquals("Te avisé", p("notify"))
        assertEquals("Etiqueté el correo de Ana Ruiz", p("email.label"))
        assertEquals("Moví el correo de Ana Ruiz", p("email.move"))
        assertEquals("No había correos para el resumen", p("digest.send"))
        assertEquals("Busqué correos y encontré 0 correos", p("email.from"))
        assertEquals("Busqué y encontré 0 resultados", p("search.run"))
        assertEquals("Cambié de modo", p("context.set_mode"))
        assertEquals("Activé una regla", p("rule.enable"))
    }

    @Test fun modeNamesFromContext() {
        val defs = listOf(
            es.secre.core.api.ModeDef("work", "min", listOf("Trabajo", "oficina")),
            es.secre.core.api.ModeDef("home", "min", emptyList()),
        )
        val names = ModeNames.map(defs)
        assertEquals("Trabajo", names["work"])
        assertEquals("Trabajo", names["oficina"])
        assertEquals("home", names["home"])
        assertEquals("Trabajo", ModeNames.display(defs, "work"))
        assertEquals("zen", ModeNames.display(defs, "zen"))
    }
}
