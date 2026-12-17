package es.secre.ui.settings

import es.secre.signals.Geofence
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class GeofenceRulesTest {
    @Test fun parsesPointAndComma() {
        assertEquals(40.4168, GeofenceRules.parseLat("40.4168")!!, 1e-9)
        assertEquals(40.4168, GeofenceRules.parseLat("40,4168")!!, 1e-9)
        assertEquals(-3.7038, GeofenceRules.parseLng(" -3,7038 ")!!, 1e-9)
        assertEquals(-3.7038, GeofenceRules.parseLng("−3.7038")!!, 1e-9)
        assertEquals(7.0, GeofenceRules.parseLat("7")!!, 1e-9)
    }

    @Test fun rejectsGarbage() {
        listOf("", " ", "abc", "1e3", "NaN", "Infinity", "1,2,3", "1.2.3", "--1", "0x10", "4 0").forEach {
            assertNull("'$it'", GeofenceRules.parseLat(it))
        }
    }

    @Test fun enforcesRanges() {
        assertEquals(90.0, GeofenceRules.parseLat("90")!!, 0.0)
        assertEquals(-90.0, GeofenceRules.parseLat("-90")!!, 0.0)
        assertNull(GeofenceRules.parseLat("90.0001"))
        assertNull(GeofenceRules.parseLat("-91"))
        assertEquals(180.0, GeofenceRules.parseLng("180")!!, 0.0)
        assertNull(GeofenceRules.parseLng("180,5"))
        assertNull(GeofenceRules.parseLng("-181"))
        assertEquals(100.5, GeofenceRules.parseLng("100.5")!!, 0.0) // would fail as latitude
        assertNull(GeofenceRules.parseLat("100.5"))
    }

    @Test fun radiusSteps() {
        assertTrue(GeofenceRules.isValidRadius(100))
        assertTrue(GeofenceRules.isValidRadius(200))
        assertTrue(GeofenceRules.isValidRadius(1000))
        assertFalse(GeofenceRules.isValidRadius(50))
        assertFalse(GeofenceRules.isValidRadius(1050))
        assertFalse(GeofenceRules.isValidRadius(225))
        assertEquals(200, GeofenceRules.snapRadius(210))
        assertEquals(250, GeofenceRules.snapRadius(225))
        assertEquals(100, GeofenceRules.snapRadius(10))
        assertEquals(1000, GeofenceRules.snapRadius(5000))
    }

    @Test fun formatsWithCommaAndTrueMinus() {
        assertEquals("40,41680", GeofenceRules.formatCoordinate(40.4168, 5))
        assertEquals("−3,70380", GeofenceRules.formatCoordinate(-3.7038, 5))
        assertEquals("40,4168, −3,7038", GeofenceRules.formatCoords(40.4168, -3.7038))
        assertEquals("0,0000", GeofenceRules.formatCoordinate(-0.00000001, 4))
    }

    @Test fun placesMinusUsedKeepingOwn() {
        val pi = listOf("casa", "oficina", "gym")
        assertEquals(listOf("oficina", "gym"), GeofenceRules.availablePlaces(pi, setOf("casa"), null))
        assertEquals(listOf("casa", "gym"), GeofenceRules.availablePlaces(pi, setOf("casa", "oficina"), "casa").filter { it != "oficina" })
        assertEquals(listOf("casa", "oficina", "gym"), GeofenceRules.availablePlaces(pi, setOf("casa"), "casa"))
        assertEquals(emptyList<String>(), GeofenceRules.availablePlaces(emptyList(), emptySet(), null))
    }

    @Test fun editingKeepsAPlaceThePiForgot() {
        assertEquals(listOf("vieja", "casa"), GeofenceRules.availablePlaces(listOf("casa"), setOf("vieja"), "vieja"))
    }

    @Test fun validGeofence() {
        val r = GeofenceRules.validate("casa", "40,4168", "-3.7038", 200, listOf("casa", "oficina"))
        assertEquals(GeofenceCheck.Valid(Geofence("casa", 40.4168, -3.7038, 200)), r)
    }

    @Test fun reportsEveryError() {
        val r = GeofenceRules.validate(null, "x", "200", 120, listOf("casa")) as GeofenceCheck.Invalid
        assertEquals(
            setOf(GeofenceError.PLACE_MISSING, GeofenceError.LAT_INVALID, GeofenceError.LNG_INVALID, GeofenceError.RADIUS_INVALID),
            r.errors,
        )
    }

    @Test fun placeMustBeAvailable() {
        val r = GeofenceRules.validate("oficina", "1", "1", 200, listOf("casa")) as GeofenceCheck.Invalid
        assertEquals(setOf(GeofenceError.PLACE_UNAVAILABLE), r.errors)
    }
}
