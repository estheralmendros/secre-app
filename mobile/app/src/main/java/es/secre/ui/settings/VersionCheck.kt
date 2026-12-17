package es.secre.ui.settings

object VersionCheck {
    /** True when the Pi's version is known and differs from the app's. */
    fun mismatch(app: String, pi: String?): Boolean = !pi.isNullOrBlank() && pi != app
}
