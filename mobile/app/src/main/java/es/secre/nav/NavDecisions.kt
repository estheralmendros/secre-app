package es.secre.nav

import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.max
import es.secre.ui.theme.SecreDimens

/** The four bottom-bar tabs, in display order. */
enum class TabKey(val route: Any) {
    TODAY(Today),
    INBOX(Inbox("vip")),
    SEARCH(Search),
    RULES(Rules),
}

enum class TabAction { SCROLL_TO_TOP, SWITCH }

enum class BackAction { GO_TO_TODAY, DEFAULT }

/** `Pairing` while the device has no token, else `Today`. */
fun startDestinationFor(paired: Boolean): Any = if (paired) Today else Pairing

/** Re-selecting the active tab scrolls it to top; anything else switches tab. */
fun tabSelectAction(current: TabKey?, target: TabKey): TabAction =
    if (current == target) TabAction.SCROLL_TO_TOP else TabAction.SWITCH

/** Back from a tab other than Hoy goes to Hoy; from Hoy (or any other screen) the system default applies. */
fun backAction(current: TabKey?): BackAction =
    if (current != null && current != TabKey.TODAY) BackAction.GO_TO_TODAY else BackAction.DEFAULT

/** The nav bar and FAB are drawn over the tabs, and stay visible under the Voice/Mode sheets. */
fun showsNavChrome(onTab: Boolean, onSheet: Boolean): Boolean = onTab || onSheet

/** `max(180 dp, fab bottom + fab + gap + gesture inset)`: the last list item is never hidden by the bar or FAB. */
fun tabContentBottomPadding(gestureInset: Dp): Dp =
    max(180.dp, SecreDimens.fabBottom + SecreDimens.fab + 16.dp + gestureInset)
