package es.secre

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import es.secre.nav.SecreShell
import es.secre.ui.theme.SecreTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val graph = (application as SecreApp).graph
        setContent {
            SecreTheme {
                SecreShell(graph)
            }
        }
    }
}
