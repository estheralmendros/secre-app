package es.secre.ui.settings

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VersionCheckTest {
    @Test fun equalVersionsMatch() = assertFalse(VersionCheck.mismatch("0.6.0", "0.6.0"))

    @Test fun differentVersionsMismatch() {
        assertTrue(VersionCheck.mismatch("0.6.0", "0.5.0"))
        assertTrue(VersionCheck.mismatch("0.6.0", "0.6.1"))
    }

    @Test fun unknownPiVersionIsNotAMismatch() {
        assertFalse(VersionCheck.mismatch("0.6.0", null))
        assertFalse(VersionCheck.mismatch("0.6.0", ""))
    }
}
