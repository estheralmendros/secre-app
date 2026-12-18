package es.secre.ui.settings

import es.secre.signals.Geofence
import java.util.Locale
import kotlin.math.abs
import kotlin.math.roundToInt

enum class GeofenceError { PLACE_MISSING, PLACE_UNAVAILABLE, LAT_INVALID, LNG_INVALID, RADIUS_INVALID }

sealed interface GeofenceCheck {
    data class Valid(val geofence: Geofence) : GeofenceCheck
    data class Invalid(val errors: Set<GeofenceError>) : GeofenceCheck
}

/** Pure rules of the geofence editor (prd4 section 1.2). */
object GeofenceRules {
    const val MIN_RADIUS = 100
    const val MAX_RADIUS = 1000
    const val RADIUS_STEP = 50
    const val DEFAULT_RADIUS = 200

    /** Below this radius the system's detection is unreliable (a note under the slider). */
    const val RELIABLE_RADIUS = 150

    private val NUMBER = Regex("""[+-]?(\d+([.,]\d*)?|[.,]\d+)""")
    private const val MINUS = '−'

    /** Decimal comma or point (and the typographic minus); null when it is not a plain number inside [min]..[max]. */
    fun parseCoordinate(text: String, min: Double, max: Double): Double? {
        val t = text.trim().replace(MINUS, '-')
        if (!NUMBER.matches(t)) return null
        val v = t.replace(',', '.').toDoubleOrNull() ?: return null
        return v.takeIf { it.isFinite() && it in min..max }
    }

    fun parseLat(text: String): Double? = parseCoordinate(text, -90.0, 90.0)

    fun parseLng(text: String): Double? = parseCoordinate(text, -180.0, 180.0)

    fun isValidRadius(radius: Int): Boolean =
        radius in MIN_RADIUS..MAX_RADIUS && (radius - MIN_RADIUS) % RADIUS_STEP == 0

    /** Nearest valid radius (slider value to stored value). */
    fun snapRadius(radius: Int): Int {
        val steps = ((radius - MIN_RADIUS).toDouble() / RADIUS_STEP).roundToInt()
        return (MIN_RADIUS + steps * RADIUS_STEP).coerceIn(MIN_RADIUS, MAX_RADIUS)
    }

    /** `40,41680` / `−3,70380`: decimal comma, typographic minus, no minus for a rounded zero. */
    fun formatCoordinate(value: Double, decimals: Int): String {
        val body = String.format(Locale.ROOT, "%.${decimals}f", abs(value)).replace('.', ',')
        val negative = value < 0 && body.any { it in '1'..'9' }
        return if (negative) "$MINUS$body" else body
    }

    /** The list row: `40,4168, −3,7038`. */
    fun formatCoords(lat: Double, lng: Double): String = "${formatCoordinate(lat, 4)}, ${formatCoordinate(lng, 4)}"

    /** Pi places that have no geofence yet; editing keeps its own place even if the Pi no longer lists it. */
    fun availablePlaces(piPlaces: List<String>, used: Set<String>, editing: String?): List<String> {
        val free = piPlaces.filter { it !in used || it == editing }
        return if (editing != null && editing !in free) listOf(editing) + free else free
    }

    fun validate(place: String?, latText: String, lngText: String, radius: Int, available: List<String>): GeofenceCheck {
        val errors = mutableSetOf<GeofenceError>()
        if (place == null) errors += GeofenceError.PLACE_MISSING else if (place !in available) errors += GeofenceError.PLACE_UNAVAILABLE
        val lat = parseLat(latText)
        val lng = parseLng(lngText)
        if (lat == null) errors += GeofenceError.LAT_INVALID
        if (lng == null) errors += GeofenceError.LNG_INVALID
        if (!isValidRadius(radius)) errors += GeofenceError.RADIUS_INVALID
        if (errors.isNotEmpty() || place == null || lat == null || lng == null) return GeofenceCheck.Invalid(errors)
        return GeofenceCheck.Valid(Geofence(place, lat, lng, radius))
    }
}
