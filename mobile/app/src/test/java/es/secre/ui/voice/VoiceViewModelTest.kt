package es.secre.ui.voice

import es.secre.core.api.ApiError
import es.secre.core.api.ApiException
import es.secre.core.api.VoiceAnswer
import es.secre.core.api.VoiceText
import es.secre.core.speech.Dictation
import es.secre.core.speech.DictationError
import es.secre.ui.common.LoadError
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class VoiceViewModelTest {
    @Before fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After fun tearDown() = Dispatchers.resetMain()

    private class FakeDictation : Dictation {
        var listener: Dictation.Listener? = null
        var starts = 0
        var stops = 0
        var downloads = 0
        var downloadResult: (Boolean) -> Unit = {}
        override fun start(listener: Dictation.Listener) { starts++; this.listener = listener }
        override fun stop() { stops++ }
        override fun downloadModel(onResult: (Boolean) -> Unit) { downloads++; downloadResult = onResult }
    }

    private class FakeData : VoiceData {
        var answer: suspend (String) -> VoiceAnswer = { VoiceAnswer(true, "x", "ok", VoiceText("T", "B")) }
        val sent = mutableListOf<String>()
        override suspend fun voice(text: String): VoiceAnswer { sent += text; return answer(text) }
    }

    private val dictation = FakeDictation()
    private val data = FakeData()
    private fun vm() = VoiceViewModel(data, dictation)

    @Test fun startsInIdle() = runTest {
        assertEquals(VoiceSheetState.Idle, vm().state.value)
    }

    @Test fun micWithPermissionListensAndFinalSends() = runTest {
        val vm = vm()
        vm.onMic(granted = true)
        assertEquals(VoiceSheetState.Listening(""), vm.state.value)
        assertEquals(1, dictation.starts)
        dictation.listener!!.onPartial("qué tengo")
        assertEquals(VoiceSheetState.Listening("qué tengo"), vm.state.value)
        dictation.listener!!.onFinal("qué tengo mañana")
        assertEquals(VoiceSheetState.Sending("qué tengo mañana"), vm.state.value)
        advanceUntilIdle()
        assertEquals(listOf("qué tengo mañana"), data.sent)
        assertTrue(vm.state.value is VoiceSheetState.Answered)
    }

    @Test fun micWithoutPermissionRequestsIt() = runTest {
        val vm = vm()
        vm.onMic(granted = false)
        assertEquals(VoiceSheetState.NeedsPermission(false), vm.state.value)
        assertEquals(VoiceEffect.RequestPermission, vm.effects.first())
        assertEquals(0, dictation.starts)
    }

    @Test fun permissionResult() = runTest {
        val vm = vm()
        vm.onMic(granted = false)
        vm.onPermissionResult(granted = false, permanentlyDenied = true)
        assertEquals(VoiceSheetState.NeedsPermission(true), vm.state.value)
        vm.onPermissionResult(granted = true, permanentlyDenied = false)
        assertEquals(VoiceSheetState.Listening(""), vm.state.value)
        assertEquals(1, dictation.starts)
    }

    @Test fun autostartRunsOnceOnly() = runTest {
        val vm = vm()
        vm.autostart(granted = true)
        vm.autostart(granted = true)
        assertEquals(1, dictation.starts)
    }

    @Test fun autostartWithoutPermissionAsksOnceThenListensWhenGranted() = runTest {
        val vm = vm()
        vm.autostart(granted = false)
        assertEquals(VoiceEffect.RequestPermission, vm.effects.first())
        vm.onPermissionResult(granted = true, permanentlyDenied = false)
        assertEquals(1, dictation.starts)
    }

    @Test fun noSpeechAndUnavailable() = runTest {
        val vm = vm()
        vm.onMic(true)
        dictation.listener!!.onError(DictationError.NO_SPEECH)
        assertEquals(VoiceSheetState.NoSpeech, vm.state.value)
        vm.onMic(true)
        dictation.listener!!.onError(DictationError.UNAVAILABLE)
        assertEquals(VoiceSheetState.ModelMissing, vm.state.value)
    }

    @Test fun modelDownload() = runTest {
        val vm = vm()
        vm.onMic(true)
        dictation.listener!!.onError(DictationError.UNAVAILABLE)
        vm.downloadModel()
        assertEquals(VoiceSheetState.ModelDownloading, vm.state.value)
        assertEquals(1, dictation.downloads)
        dictation.downloadResult(true)
        assertEquals(VoiceSheetState.Idle, vm.state.value)
    }

    @Test fun suggestionChipSendsDirectlyAndStopsListening() = runTest {
        val vm = vm()
        vm.onMic(true)
        vm.submit("huecos libres mañana")
        assertEquals(1, dictation.stops)
        advanceUntilIdle()
        assertEquals(listOf("huecos libres mañana"), data.sent)
    }

    @Test fun failureThenRetryResendsSameText() = runTest {
        var fail = true
        data.answer = { if (fail) throw ApiException(ApiError.Unreachable) else VoiceAnswer(true, "c", "ok", VoiceText("T", "B")) }
        val vm = vm()
        vm.submit("próxima reunión")
        advanceUntilIdle()
        assertEquals(VoiceSheetState.Failed("próxima reunión", LoadError.Unreachable), vm.state.value)
        fail = false
        vm.retry()
        advanceUntilIdle()
        assertEquals(listOf("próxima reunión", "próxima reunión"), data.sent)
        assertTrue(vm.state.value is VoiceSheetState.Answered)
    }

    @Test fun validation422() = runTest {
        data.answer = { throw ApiException(ApiError.Validation("El texto debe tener entre 1 y 500 caracteres.", emptyMap())) }
        val vm = vm()
        vm.submit("x")
        advanceUntilIdle()
        assertEquals(VoiceSheetState.Invalid("x", "El texto debe tener entre 1 y 500 caracteres."), vm.state.value)
    }

    @Test fun lateAnswerAfterListeningAgainIsDropped() = runTest {
        val gate = CompletableDeferred<Unit>()
        data.answer = { gate.await(); VoiceAnswer(true, "c", "ok", VoiceText("T", "B")) }
        val vm = vm()
        vm.submit("a")
        advanceUntilIdle()
        vm.onMic(true)
        gate.complete(Unit)
        advanceUntilIdle()
        assertEquals(VoiceSheetState.Listening(""), vm.state.value)
    }

    @Test fun typingFlowSubmits() = runTest {
        val vm = vm()
        vm.onType()
        assertEquals(VoiceSheetState.Typing, vm.state.value)
        vm.submit("  qué tengo hoy ")
        advanceUntilIdle()
        assertEquals(listOf("qué tengo hoy"), data.sent)
    }

    @Test fun releaseStopsDictation() = runTest {
        val vm = vm()
        vm.release()
        assertEquals(1, dictation.stops)
    }
}
