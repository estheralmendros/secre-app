package es.secre.signals

import java.time.Instant

/** One system registration that must be redone at app start, boot, app update and permission grants. */
fun interface Registration {
    fun register()
}

/** `AlarmManager.getNextAlarmClock()?.triggerTime`. */
fun interface NextAlarmSource {
    fun next(): Instant?
}

/** What the Application, [es.secre.signals.SignalBootReceiver] and permission grants call (prd5 sections 2, 3, 6). */
class SignalLifecycle(
    private val registrations: List<Registration>,
    private val geofences: GeofenceManager,
    private val alarm: NextAlarmSource,
    private val intake: SignalIntake,
    private val store: SignalStore,
    private val kicker: SendKicker,
    private val vpn: VpnCheck,
) {
    /** Re-registers everything; a failing piece (missing permission, Play services) never blocks the rest. */
    suspend fun registerAll() {
        for (r in registrations) runCatching { r.register() }
        runCatching { geofences.sync() }
        runCatching { intake.onAlarmRefresh(alarm.next()) }
        runCatching { if (store.snapshot().queue.isNotEmpty()) kicker.kick() }
    }

    /** `VpnReceiver`: Tailscale came up (or changed); replay a pending queue. */
    suspend fun onVpnChanged() {
        if (vpn.isUp() && store.snapshot().queue.isNotEmpty()) kicker.kick()
    }
}
