package es.secre.nav

import androidx.navigation.NavController

/**
 * Opens the Bandeja tab on a segment (`vip` | `normal` | `noise`): the tab switch of the nav bar, but without
 * `restoreState` so the requested [level] always wins over the saved one.
 */
fun NavController.openInbox(level: String) = navigate(Inbox(level)) {
    popUpTo<Today> { saveState = true }
    launchSingleTop = true
}
