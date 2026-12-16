package es.secre.core.live

/** Reconnect delays 1, 2, 5, 10, 30 s with +-20 % jitter; [random] returns [0, 1) and is injectable. */
class Backoff(private val random: () -> Double = Math::random) {
    fun delayMs(attempt: Int): Long {
        val base = STEPS_MS[attempt.coerceIn(0, STEPS_MS.lastIndex)]
        val jitter = 1.0 + (random() * 2.0 - 1.0) * JITTER
        return Math.round(base * jitter)
    }

    companion object {
        val STEPS_MS = longArrayOf(1_000, 2_000, 5_000, 10_000, 30_000)
        const val JITTER = 0.2

        /** Close 1013 (server socket cap). */
        const val TOO_MANY_SOCKETS_MS = 30_000L

        /** Identity refused (handshake 403 / close 1008): retry slowly, or sooner on the next Foreground. */
        const val FORBIDDEN_RETRY_MS = 300_000L

        /** A connection that stayed up this long resets the attempt counter. */
        const val RESET_AFTER_MS = 60_000L
    }
}
