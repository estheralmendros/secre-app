package es.secre.nav

import androidx.compose.ui.unit.dp
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class NavDecisionsTest {
    @Test
    fun startsAtPairingWhenNotPaired() {
        assertEquals(Pairing, startDestinationFor(paired = false))
    }

    @Test
    fun startsAtTodayWhenPaired() {
        assertEquals(Today, startDestinationFor(paired = true))
    }

    @Test
    fun reselectingTheActiveTabScrollsToTop() {
        assertEquals(TabAction.SCROLL_TO_TOP, tabSelectAction(current = TabKey.RULES, target = TabKey.RULES))
    }

    @Test
    fun selectingAnotherTabSwitches() {
        assertEquals(TabAction.SWITCH, tabSelectAction(current = TabKey.TODAY, target = TabKey.INBOX))
    }

    @Test
    fun selectingATabFromANonTabScreenSwitches() {
        assertEquals(TabAction.SWITCH, tabSelectAction(current = null, target = TabKey.TODAY))
    }

    @Test
    fun backFromANonTodayTabGoesToToday() {
        listOf(TabKey.INBOX, TabKey.SEARCH, TabKey.RULES).forEach {
            assertEquals(BackAction.GO_TO_TODAY, backAction(it))
        }
    }

    @Test
    fun backFromTodayOrOtherScreensIsTheSystemDefault() {
        assertEquals(BackAction.DEFAULT, backAction(TabKey.TODAY))
        assertEquals(BackAction.DEFAULT, backAction(null))
    }

    @Test
    fun tabRoutesMapToTheTabs() {
        assertEquals(Today, TabKey.TODAY.route)
        assertEquals(Inbox("vip"), TabKey.INBOX.route)
        assertEquals(Search, TabKey.SEARCH.route)
        assertEquals(Rules, TabKey.RULES.route)
    }

    @Test
    fun chromeShowsOverTabsAndSheetsOnly() {
        assertTrue(showsNavChrome(onTab = true, onSheet = false))
        assertTrue(showsNavChrome(onTab = false, onSheet = true))
        assertEquals(false, showsNavChrome(onTab = false, onSheet = false))
    }

    @Test
    fun bottomPaddingNeverBelow180() {
        assertEquals(180.dp, tabContentBottomPadding(gestureInset = 0.dp))
    }

    @Test
    fun bottomPaddingGrowsWithLargeInsets() {
        // 104 (fab bottom) + 60 (fab) + 16 (gap) + inset
        assertEquals(220.dp, tabContentBottomPadding(gestureInset = 40.dp))
        assertTrue(tabContentBottomPadding(gestureInset = 80.dp) > 180.dp)
    }
}
