package es.secre.core.time

import java.time.ZoneId

/** Every user-visible time in the app is Europe/Madrid (same as the Pi: `timeutil.MADRID`). */
val MADRID: ZoneId = ZoneId.of("Europe/Madrid")
