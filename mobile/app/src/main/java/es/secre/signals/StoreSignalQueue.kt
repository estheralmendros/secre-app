package es.secre.signals

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.combine

/** [SignalQueue] over the persisted [SignalStore]; "Enviar ahora" kicks the send worker. */
class StoreSignalQueue(
    private val store: SignalStore,
    private val paired: Flow<Boolean>,
    private val kicker: SendKicker,
) : SignalQueue {
    override val status: Flow<SignalQueueStatus> = combine(store.state, paired) { st, isPaired ->
        SignalQueueStatus(
            pending = st.queue.size,
            oldest = st.queue.minOfOrNull { it.ts },
            lastSent = st.lastSent,
            pause = when {
                !isPaired || st.lastError == SignalErrors.UNAUTHORIZED -> SignalPause.NOT_PAIRED
                st.lastError == SignalErrors.NO_VPN || st.lastError == SignalErrors.RETRY -> SignalPause.WAITING_FOR_PI
                else -> null
            },
            error = st.lastError,
        )
    }

    override fun sendNow() = kicker.kick()

    /** After a successful (re-)pairing or when signals are re-enabled: a 401 pause no longer applies, replay the queue. */
    override suspend fun onSessionRestored() {
        store.mutate { st ->
            Mutation(if (st.lastError == SignalErrors.UNAUTHORIZED) st.copy(lastError = null) else st, Unit)
        }
        kicker.kick()
    }
}
