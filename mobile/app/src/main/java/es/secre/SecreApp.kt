package es.secre

import android.app.Application
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ProcessLifecycleOwner
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch

/** Application entry point; owns the manual dependency graph. */
class SecreApp : Application() {
    lateinit var graph: AppGraph
        private set

    override fun onCreate() {
        super.onCreate()
        graph = AppGraph.create(this)
        // The lifecycle must be observed on the main thread; the graph only sees the resulting boolean flow.
        val foreground = ProcessLifecycleOwner.get().lifecycle.currentStateFlow
            .map { it.isAtLeast(Lifecycle.State.STARTED) }
            .distinctUntilChanged()
        graph.start()
        graph.registerSignals()
        graph.scope.launch(Dispatchers.Main.immediate) { foreground.collect { graph.foreground.value = it } }
    }
}
