package es.secre

import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import es.secre.nav.SecreShell
import es.secre.ui.theme.SecreTheme

class MainActivity : ComponentActivity() {
    // singleTop: the widget, tile and shortcut deep links arrive here when Secre is already running.
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val graph = (application as SecreApp).graph
        // Only a user start registers the background signals: a receiver cold start must not re-learn the alarm memory.
        if (savedInstanceState == null) graph.registerSignals()
        setContent {
            SecreTheme {
                SecreShell(graph)
            }
        }
    }
}
