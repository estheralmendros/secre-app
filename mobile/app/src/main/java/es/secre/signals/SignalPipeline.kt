package es.secre.signals

import android.content.Context
import android.net.Network
import android.util.Log
import es.secre.SecreApp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import android.content.BroadcastReceiver

/** Reads the SSID of a Wi-Fi connection (prd5 section 2); the Android implementation is [AndroidSsidReader]. */
interface SsidReader {
    /** Null: no Wi-Fi network to report (disconnect, lost). A reading with a null [WifiReading.rawSsid] is unreadable. */
    suspend fun read(network: Network?): WifiReading?
}

data class WifiReading(val rawSsid: String?, val networkHandle: Long)

/** The wired background pipeline that receivers and workers reach through [es.secre.AppGraph.signals]. */
class SignalPipeline(
    val intake: SignalIntake,
    val store: SignalStore,
    val sendLoop: SendLoop,
    val lifecycle: SignalLifecycle,
    val geofences: GeofenceManager,
    val ssid: SsidReader,
    val nextAlarm: NextAlarmSource,
)

/** The pipeline of the running process, or null when the app graph has none (tests). */
val Context.signalPipeline: SignalPipeline?
    get() = (applicationContext as? SecreApp)?.graph?.signals

/** `goAsync()` for at most [RECEIVER_BUDGET_MS] (the system allows ~10 s) running [block] on the app scope. */
fun BroadcastReceiver.runAsync(context: Context, block: suspend CoroutineScope.(SignalPipeline) -> Unit) {
    val pipeline = context.signalPipeline ?: return
    val pending = goAsync()
    val scope = (context.applicationContext as SecreApp).graph.scope
    scope.launch {
        try {
            withTimeoutOrNull(RECEIVER_BUDGET_MS) { block(pipeline) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            // DataStore I/O, WorkManager and system registration failures must not kill the process in the background.
            Log.w("SignalPipeline", "receiver work failed: ${e.javaClass.simpleName}", e)
        } finally {
            pending.finish()
        }
    }
}

const val RECEIVER_BUDGET_MS = 8_000L
