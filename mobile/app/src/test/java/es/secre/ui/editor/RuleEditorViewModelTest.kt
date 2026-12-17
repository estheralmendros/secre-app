package es.secre.ui.editor

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.InvalidRule
import es.secre.core.api.RuleItem
import es.secre.core.api.RulePut
import es.secre.core.api.RulesPage
import es.secre.core.live.RefreshRegistration
import es.secre.core.live.Topic
import es.secre.ui.common.LoadError
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class RuleEditorViewModelTest {
    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private class FakeData : RuleEditorData {
        var rules: suspend () -> RulesPage = { RulesPage() }
        var put: suspend (String, String) -> RulePut = { id, y -> RulePut(RuleItem(id, source = y), created = false) }
        val puts = mutableListOf<Pair<String, String>>()
        override suspend fun rules() = rules.invoke()
        override suspend fun put(id: String, yaml: String): RulePut {
            puts += id to yaml
            return put.invoke(id, yaml)
        }
    }

    private class FakeRegistration : RefreshRegistration {
        var visible: Boolean? = null
        var closed = false
        override fun setVisible(visible: Boolean) { this.visible = visible }
        override suspend fun reloadNow(topics: Set<Topic>) {}
        override fun isStale(topic: Topic) = false
        override fun close() { closed = true }
    }

    private val registration = FakeRegistration()
    private var registered: Map<Topic, suspend () -> Unit> = emptyMap()

    private fun vm(data: FakeData, id: String? = null, invalidFile: String? = null) =
        RuleEditorViewModel(data, id, invalidFile) { loaders ->
            registered = loaders
            registration
        }

    private fun page(vararg sources: Pair<String, String>, invalid: List<InvalidRule> = emptyList()) =
        RulesPage(sources.map { (id, src) -> RuleItem(id, source = src) }, invalid)

    private fun validation(code: String, message: String, line: Int?, error: String) = ApiException(
        ApiError.Validation(
            message, emptyMap(), code,
            JsonObject(mapOf("line" to (line?.let { JsonPrimitive(it) } ?: JsonPrimitive(null as String?)), "error" to JsonPrimitive(error))),
        ),
    )

    private val v1 = "id: a\nwhen: email.received\n"

    private fun existing(data: FakeData = FakeData().apply { rules = { page("a" to v1, "b" to "id: b\n") } }) = data

    // --- opening -------------------------------------------------------------------------------

    @Test fun registersTheRulesTopic() = runTest {
        vm(FakeData())
        assertEquals(setOf(Topic.RULES), registered.keys)
    }

    @Test fun existingRuleOpensWithItsSourceAndHeaderId() = runTest {
        val vm = vm(existing(), id = "a")
        assertTrue(vm.state.value.loading)
        advanceUntilIdle()
        val s = vm.state.value
        assertFalse(s.loading)
        assertFalse(s.isNew)
        assertEquals("a", s.ruleId)
        assertEquals(v1, s.text)
        assertFalse(s.dirty)
        assertNull(s.error)
        assertTrue(s.canSave.not())
    }

    @Test fun invalidFileOpensItsSourceWithTheParserError() = runTest {
        val data = FakeData().apply {
            rules = { page(invalid = listOf(InvalidRule("broken.yml", "unknown action 'notfy'", 9, "id: broken\nbad\n"))) }
        }
        val vm = vm(data, invalidFile = "broken.yml")
        advanceUntilIdle()
        val s = vm.state.value
        assertEquals("broken", s.ruleId)
        assertEquals("id: broken\nbad\n", s.text)
        assertEquals(EditorError.Invalid(9, "unknown action 'notfy'"), s.error)
        assertEquals(9, s.highlightLine)
    }

    @Test fun unknownRuleIsMissing() = runTest {
        val vm = vm(existing(), id = "zzz")
        advanceUntilIdle()
        assertTrue(vm.state.value.missing)
    }

    @Test fun loadFailureCanBeRetried() = runTest {
        val data = FakeData().apply { rules = { throw ApiException(ApiError.NoNetwork) } }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        assertEquals(LoadError.NoNetwork, vm.state.value.loadError)
        data.rules = { page("a" to v1) }
        vm.retry()
        advanceUntilIdle()
        assertNull(vm.state.value.loadError)
        assertEquals(v1, vm.state.value.text)
    }

    // --- new rule ------------------------------------------------------------------------------

    @Test fun newRuleStartsFromTheTemplate() = runTest {
        val vm = vm(existing())
        advanceUntilIdle()
        val s = vm.state.value
        assertTrue(s.isNew)
        assertEquals(RuleTemplate.text(), s.text)
        assertEquals("", s.idText)
        assertFalse(s.dirty)
        assertFalse(s.canSave)
    }

    @Test fun idFieldIsValidatedLive() = runTest {
        val vm = vm(existing())
        advanceUntilIdle()
        vm.onIdChange("Mala")
        assertEquals(IdProblem.FORMAT, vm.state.value.idProblem)
        assertEquals("Solo minúsculas, números y guiones; hasta 64 caracteres", vm.state.value.idMessage)
        vm.onIdChange("a")
        assertEquals("Ya existe una regla con ese id", vm.state.value.idMessage)
        vm.onIdChange("context")
        assertEquals(IdProblem.RESERVED, vm.state.value.idProblem)
        vm.onIdChange("nueva")
        assertNull(vm.state.value.idProblem)
        assertTrue(vm.state.value.canSave)
    }

    @Test fun invalidFilesCountAsExistingIds() = runTest {
        val data = FakeData().apply { rules = { page(invalid = listOf(InvalidRule("rota.yml"))) } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onIdChange("rota")
        assertEquals(IdProblem.EXISTS, vm.state.value.idProblem)
    }

    @Test fun templateIdLineFollowsTheFieldUntilTheTextIsEdited() = runTest {
        val vm = vm(existing())
        advanceUntilIdle()
        vm.onIdChange("mi-aviso")
        assertTrue(vm.state.value.text.startsWith("id: mi-aviso\n"))
        vm.onIdChange("mi-aviso2")
        assertTrue(vm.state.value.text.startsWith("id: mi-aviso2\n"))
        vm.onTextChange(vm.state.value.text + "# nota\n")
        vm.onIdChange("otro")
        assertTrue(vm.state.value.text.startsWith("id: mi-aviso2\n"))
        assertEquals("otro", vm.state.value.idText)
    }

    @Test fun invalidIdsDoNotLeakIntoTheTemplateAndBlankRestoresThePlaceholder() = runTest {
        val vm = vm(existing())
        advanceUntilIdle()
        vm.onIdChange("ok")
        vm.onIdChange("Mal id: x")
        assertTrue(vm.state.value.text.startsWith("id: ok\n"))
        vm.onIdChange("")
        assertTrue(vm.state.value.text.startsWith("id: mi-regla\n"))
    }

    @Test fun newRuleIsDirtyAfterTypingAnIdOrEditingTheText() = runTest {
        val vm = vm(existing())
        advanceUntilIdle()
        vm.onIdChange("x")
        assertTrue(vm.state.value.dirty)
        val vm2 = vm(existing())
        advanceUntilIdle()
        vm2.onTextChange(vm2.state.value.text + " ")
        assertTrue(vm2.state.value.dirty)
    }

    // --- save ----------------------------------------------------------------------------------

    @Test fun saveExistingSendsTextAndReportsSaved() = runTest {
        val data = existing()
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "priority: 1\n")
        assertTrue(vm.state.value.dirty)
        assertTrue(vm.state.value.canSave)
        vm.save()
        assertTrue(vm.state.value.saving)
        advanceUntilIdle()
        assertEquals(listOf("a" to v1 + "priority: 1\n"), data.puts)
        assertEquals(EditorEvent.Saved(created = false), vm.events.first())
        assertFalse(vm.state.value.saving)
        assertFalse(vm.state.value.dirty)
    }

    @Test fun saveNewReportsCreatedAndUsesTheTypedId() = runTest {
        val data = existing().apply { put = { id, y -> RulePut(RuleItem(id, source = y), created = true) } }
        val vm = vm(data)
        advanceUntilIdle()
        vm.onIdChange("nueva")
        vm.save()
        advanceUntilIdle()
        assertEquals("nueva", data.puts.single().first)
        assertTrue(data.puts.single().second.startsWith("id: nueva\n"))
        assertEquals(EditorEvent.Saved(created = true), vm.events.first())
    }

    @Test fun saveIsIgnoredWhileSavingOrWhenNotAllowed() = runTest {
        val gate = CompletableDeferred<Unit>()
        val data = existing().apply { put = { id, y -> gate.await(); RulePut(RuleItem(id, source = y), false) } }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.save() // not dirty
        runCurrent()
        assertTrue(data.puts.isEmpty())
        vm.onTextChange(v1 + "x: 1\n")
        vm.save()
        vm.save()
        runCurrent()
        assertEquals(1, data.puts.size)
        gate.complete(Unit)
        advanceUntilIdle()
    }

    @Test fun invalidRuleShowsLineAndDetailAndHighlightsTheLine() = runTest {
        val data = existing().apply {
            put = { _, _ -> throw validation("RULE_INVALID", "La regla no es válida.", 4, "unknown action 'notfy'") }
        }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "then: x\n")
        vm.save()
        advanceUntilIdle()
        val s = vm.state.value
        assertEquals(EditorError.Invalid(4, "unknown action 'notfy'"), s.error)
        assertEquals(4, s.highlightLine)
        assertFalse(s.saving)
        assertTrue(s.dirty)
        assertTrue(s.canSave)
    }

    @Test fun invalidRuleWithoutALineHighlightsNothing() = runTest {
        val data = existing().apply { put = { _, _ -> throw validation("RULE_INVALID", "x", null, "not valid UTF-8") } }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "z\n")
        vm.save()
        advanceUntilIdle()
        assertEquals(EditorError.Invalid(null, "not valid UTF-8"), vm.state.value.error)
        assertNull(vm.state.value.highlightLine)
    }

    @Test fun editingTheTextDropsTheHighlightButKeepsThePanel() = runTest {
        val data = existing().apply { put = { _, _ -> throw validation("RULE_INVALID", "x", 2, "bad") } }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "z\n")
        vm.save()
        advanceUntilIdle()
        vm.onTextChange(v1 + "zz\n")
        assertNull(vm.state.value.highlightLine)
        assertTrue(vm.state.value.error is EditorError.Invalid)
    }

    @Test fun idMismatchShowsTheServerMessageAndHighlightsTheIdLine() = runTest {
        val data = existing().apply {
            put = { _, _ -> throw validation("RULE_ID_MISMATCH", "El id de la regla no coincide con el de la URL.", null, "id 'x' must equal 'a'") }
        }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange("description: d\nid: x\n")
        vm.save()
        advanceUntilIdle()
        assertEquals(EditorError.Mismatch("El id de la regla no coincide con el de la URL."), vm.state.value.error)
        assertEquals(2, vm.state.value.highlightLine)
    }

    @Test fun tooLargeFromTheServerShowsItsMessage() = runTest {
        val data = existing().apply {
            put = { _, _ -> throw ApiException(ApiError.ClientError(413, "BODY_TOO_LARGE", "La petición supera el tamaño máximo permitido")) }
        }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "q\n")
        vm.save()
        advanceUntilIdle()
        assertEquals(
            EditorError.Failed(LoadError.Message("La petición supera el tamaño máximo permitido")),
            vm.state.value.error,
        )
    }

    @Test fun otherValidationAndTransportFailuresAreFailed() = runTest {
        val data = existing().apply {
            put = { _, _ -> throw ApiException(ApiError.Validation("Datos no válidos", mapOf("_" to "Content-Type no válido"))) }
        }
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "q\n")
        vm.save()
        advanceUntilIdle()
        assertEquals(EditorError.Failed(LoadError.Message("Datos no válidos")), vm.state.value.error)
        data.put = { _, _ -> throw ApiException(ApiError.NoNetwork) }
        vm.save()
        advanceUntilIdle()
        assertEquals(EditorError.Failed(LoadError.NoNetwork), vm.state.value.error)
    }

    @Test fun textOverTheLimitCannotBeSavedAndShowsItsSize() = runTest {
        val data = existing()
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange("x".repeat(RuleSize.MAX_BYTES + 1))
        val s = vm.state.value
        assertTrue(s.tooLarge)
        assertTrue(s.showSize)
        assertFalse(s.canSave)
        vm.save()
        advanceUntilIdle()
        assertTrue(data.puts.isEmpty())
    }

    @Test fun sizeIsHiddenForSmallTexts() = runTest {
        val vm = vm(existing(), id = "a")
        advanceUntilIdle()
        assertFalse(vm.state.value.showSize)
        vm.onTextChange("x".repeat(RuleSize.MAX_BYTES - 100))
        assertTrue(vm.state.value.showSize)
        assertFalse(vm.state.value.tooLarge)
    }

    // --- unsaved changes guard -----------------------------------------------------------------

    @Test fun backWithoutEditsClosesAtOnce() = runTest {
        val vm = vm(existing(), id = "a")
        advanceUntilIdle()
        vm.requestBack()
        assertEquals(EditorEvent.Close, vm.events.first())
        assertFalse(vm.state.value.confirmDiscard)
    }

    @Test fun backWithEditsAsksBeforeDiscarding() = runTest {
        val vm = vm(existing(), id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "x\n")
        vm.requestBack()
        assertTrue(vm.state.value.confirmDiscard)
        vm.keepEditing()
        assertFalse(vm.state.value.confirmDiscard)
        assertEquals(v1 + "x\n", vm.state.value.text)
        vm.requestBack()
        vm.discard()
        assertEquals(EditorEvent.Close, vm.events.first())
        assertFalse(vm.state.value.confirmDiscard)
    }

    @Test fun backOnAnEditedNewRuleAlsoAsks() = runTest {
        val vm = vm(existing())
        advanceUntilIdle()
        vm.onIdChange("x")
        vm.requestBack()
        assertTrue(vm.state.value.confirmDiscard)
    }

    @Test fun revertingTheTextMakesItCleanAgain() = runTest {
        val vm = vm(existing(), id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "x\n")
        vm.onTextChange(v1)
        assertFalse(vm.state.value.dirty)
    }

    // --- changed on the Pi ---------------------------------------------------------------------

    @Test fun piChangeShowsTheBannerAndReplacingNeedsConfirmation() = runTest {
        val data = existing()
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "mine\n")
        val v2 = "id: a\nwhen: schedule\n"
        data.rules = { page("a" to v2) }
        registered.getValue(Topic.RULES)()
        assertTrue(vm.state.value.piBanner)
        assertEquals(v1 + "mine\n", vm.state.value.text)
        vm.askPiVersion()
        assertTrue(vm.state.value.confirmPi)
        vm.cancelPiVersion()
        assertFalse(vm.state.value.confirmPi)
        assertEquals(v1 + "mine\n", vm.state.value.text)
        vm.askPiVersion()
        vm.confirmPiVersion()
        val s = vm.state.value
        assertEquals(v2, s.text)
        assertFalse(s.piBanner)
        assertFalse(s.confirmPi)
        assertFalse(s.dirty)
        assertNull(s.error)
    }

    @Test fun noBannerWhenThePiSourceEqualsTheStartingText() = runTest {
        val data = existing()
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        vm.onTextChange(v1 + "mine\n")
        registered.getValue(Topic.RULES)()
        assertFalse(vm.state.value.piBanner)
    }

    @Test fun bannerGoesAwayWhenThePiGoesBackToTheStartingText() = runTest {
        val data = existing()
        val vm = vm(data, id = "a")
        advanceUntilIdle()
        data.rules = { page("a" to "other\n") }
        registered.getValue(Topic.RULES)()
        assertTrue(vm.state.value.piBanner)
        data.rules = { page("a" to v1) }
        registered.getValue(Topic.RULES)()
        assertFalse(vm.state.value.piBanner)
    }

    @Test fun invalidFilePiChangeAlsoBanners() = runTest {
        val data = FakeData().apply { rules = { page(invalid = listOf(InvalidRule("r.yml", "e", 1, "old"))) } }
        val vm = vm(data, invalidFile = "r.yml")
        advanceUntilIdle()
        data.rules = { page(invalid = listOf(InvalidRule("r.yml", "e2", 2, "new"))) }
        registered.getValue(Topic.RULES)()
        assertTrue(vm.state.value.piBanner)
        vm.askPiVersion()
        vm.confirmPiVersion()
        assertEquals("new", vm.state.value.text)
        assertEquals(EditorError.Invalid(2, "e2"), vm.state.value.error)
    }

    @Test fun topicReloadRefreshesTheKnownIdsOfANewRule() = runTest {
        val data = FakeData()
        val vm = vm(data)
        advanceUntilIdle()
        vm.onIdChange("late")
        assertNull(vm.state.value.idProblem)
        data.rules = { page("late" to "id: late\n") }
        registered.getValue(Topic.RULES)()
        assertEquals(IdProblem.EXISTS, vm.state.value.idProblem)
        assertFalse(vm.state.value.piBanner)
    }

    @Test fun forwardsVisibility() = runTest {
        val vm = vm(FakeData())
        vm.setVisible(true)
        assertEquals(true, registration.visible)
    }
}
