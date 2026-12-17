package es.secre.signals

/** A circle on this phone mapped to a Pi place id (`places` in context.yml). Coordinates never leave the phone. */
@kotlinx.serialization.Serializable
data class Geofence(val place: String, val lat: Double, val lng: Double, val radiusM: Int)
