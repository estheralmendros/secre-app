package es.secre.signals

import java.time.Clock
import java.util.UUID

/** What the receivers call (slice 2 wires them): gate, normalize, store, then kick the send worker. */
class SignalIntake(
    private val store: SignalStore,
    private val gate: SignalGate,
    private val clock: Clock,
    private val kicker: SendKicker,
    private val heuristic: AlarmDismissHeuristic = AlarmDismissHeuristic(),
    private val newId: () -> String = { UUID.randomUUID().toString() },
) {
    /** [rawSsid] as read from the system; [networkHandle] is `Network.getNetworkHandle()`. */
    suspend fun onWifi(rawSsid: String?, networkHandle: Long) {
        if (!gate.isOpen()) return
        val ssid = normalizeSsid(rawSsid)
        if (ssid == null) {
            store.setLastError(SignalErrors.WIFI_SSID_UNREADABLE)
            return
        }
        if (store.enqueueWifi(ssid, networkHandle, newId(), clock.instant())) kicker.kick()
    }

    suspend fun onGeofence(place: String, enter: Boolean) {
        if (!gate.isOpen()) return
        if (store.enqueueGeofence(place, enter, newId(), clock.instant())) kicker.kick()
    }

    /** `AlarmManager.getNextAlarmClock()?.triggerTime` after `ACTION_NEXT_ALARM_CLOCK_CHANGED`. */
    suspend fun onAlarmChanged(next: java.time.Instant?) {
        val now = clock.instant()
        if (!gate.isOpen()) {
            store.alarmRefresh(next, now, heuristic) // keep tracking, never send stale
            return
        }
        if (store.alarmChanged(next, now, heuristic, newId())) kicker.kick()
    }

    /** Boot / app start. */
    suspend fun onAlarmRefresh(next: java.time.Instant?) = store.alarmRefresh(next, clock.instant(), heuristic)
}
