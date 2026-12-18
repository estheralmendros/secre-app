package es.secre

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.content.Intent
import android.net.ConnectivityManager
import android.util.Log
import androidx.datastore.core.handlers.ReplaceFileCorruptionHandler
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.PreferenceDataStoreFactory
import androidx.datastore.preferences.preferencesDataStoreFile
import es.secre.core.api.ApiClient
import es.secre.core.api.SecreHttp
import es.secre.core.api.SecreJson
import es.secre.core.auth.DataStoreTokenStore
import es.secre.core.auth.KeystoreTokenCipher
import es.secre.core.auth.PairingRepository
import es.secre.core.auth.ServerUrlMemory
import es.secre.core.auth.SessionGate
import es.secre.core.auth.TokenStore
import es.secre.core.live.LiveUpdates
import es.secre.core.live.RefreshCoordinator
import es.secre.core.net.AndroidNetworkObserver
import es.secre.core.net.ConnectionDriver
import es.secre.core.net.ConnectionMonitor
import es.secre.core.net.HealthProbe
import es.secre.core.net.NetworkObserver
import es.secre.core.net.bannerFor
import es.secre.core.net.isRequestFailure
import es.secre.signals.DataStoreGeofenceStore
import es.secre.signals.DataStoreSignalSettings
import es.secre.signals.ClearingGeofenceStore
import es.secre.signals.DataStoreSignalStore
import es.secre.signals.EmptySignalQueue
import es.secre.signals.StoreSignalQueue
import es.secre.signals.GeofenceManager
import es.secre.signals.GeofenceStore
import es.secre.signals.InMemoryGeofenceStore
import es.secre.signals.InMemorySignalSettings
import es.secre.signals.NoopGeofenceManager
import es.secre.signals.AndroidNextAlarm
import es.secre.signals.AndroidSsidReader
import es.secre.signals.AndroidVpnCheck
import es.secre.signals.ApiSignalPoster
import es.secre.signals.GeofenceRefreshScheduler
import es.secre.signals.PlayGeofenceRegistrar
import es.secre.signals.RegisteringGeofenceManager
import es.secre.signals.SendLoop
import es.secre.signals.SendScheduler
import es.secre.signals.SettingsSignalGate
import es.secre.signals.SignalIntake
import es.secre.signals.SignalLifecycle
import es.secre.signals.SignalPipeline
import es.secre.signals.VpnMonitor
import es.secre.signals.WifiMonitor
import es.secre.signals.WorkManagerBackend
import es.secre.signals.SignalQueue
import es.secre.signals.SignalSettings
import es.secre.ui.components.BannerUi
import java.time.Clock
import kotlinx.coroutines.CoroutineExceptionHandler
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.filter
import kotlinx.coroutines.flow.emptyFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.OkHttpClient

/**
 * Manual dependency graph, created once in [SecreApp].
 * - [isPaired] derives from the real [TokenStore].
 * - [session] is the one place that ends a pairing (see [SessionGate]); slice 4's WebSocket calls it.
 * - [banner]: fed by [connection] (`ConnectionMonitor` + health probe) and the 403 FORBIDDEN_IDENTITY state
 *   (null = connected, no banner).
 * - [refresh]: screens register the topics they show here (see `RefreshCoordinator`); `LiveUpdates` feeds it.
 * - [start] wires the connection driver and the WebSocket to the process foreground state (call once).
 */
class AppGraph(
    val tokenStore: TokenStore,
    val serverUrlMemory: ServerUrlMemory,
    val http: OkHttpClient,
    val clock: Clock,
    val scope: CoroutineScope,
    private val networkObserver: NetworkObserver? = null,
    /** Evaluated whenever the banner is rebuilt: the launcher for Tailscale if it is installed, else null. */
    private val openTailscale: () -> (() -> Unit)? = { null },
    now: () -> Long = { System.nanoTime() / 1_000_000 },
    /** Local geofences (DataStore, phone only) and the prd5 seams: replaced by the real signal pipeline there. */
    val geofenceStore: GeofenceStore = InMemoryGeofenceStore(),
    val geofenceManager: GeofenceManager = NoopGeofenceManager,
    val signalQueue: SignalQueue = EmptySignalQueue,
    val signalSettings: SignalSettings = InMemorySignalSettings(),
    /** Builds the background pipeline once [api] exists (receivers and workers reach it through the Application). */
    signalsFactory: ((AppGraph) -> SignalPipeline)? = null,
) {
    /** Resolved lazily from the stored pairing, so it works before and after pairing. */
    val api: ApiClient = ApiClient(
        baseUrl = { tokenStore.paired.value?.serverUrl?.toHttpUrlOrNull() },
        tokens = tokenStore,
        http = http,
        json = SecreJson,
    )
    /** prd5 background pipeline (receivers, workers, registrations); null in tests. */
    val signals: SignalPipeline? = signalsFactory?.invoke(this)
    val session = SessionGate(tokenStore, scope)
    val pairing = PairingRepository(api, tokenStore, serverUrlMemory, clock)

    val isPaired: StateFlow<Boolean> = tokenStore.paired
        .map { it != null }
        .stateIn(scope, SharingStarted.Eagerly, tokenStore.paired.value != null)

    private val pairedNames = Channel<String>(Channel.BUFFERED)

    /** One-shot: the device name to show in the "Emparejado como «x»" snackbar after a successful pairing. */
    val pairedAnnouncements: Flow<String> = pairedNames.receiveAsFlow()

    fun announcePaired(deviceName: String) {
        pairedNames.trySend(deviceName)
    }

    private val offlineUnpairs = Channel<String>(Channel.BUFFERED)

    /** One-shot: the device name of a phone unpaired without telling the Pi (the shell shows the `assistant-cli revoke` hint). */
    val unpairNotices: Flow<String> = offlineUnpairs.receiveAsFlow()

    fun announceUnpairedOffline(deviceName: String) {
        offlineUnpairs.trySend(deviceName)
    }

    val bannerFlag = MutableStateFlow<BannerUi?>(null)
    val banner: StateFlow<BannerUi?> get() = bannerFlag.asStateFlow()

    /** Process in the foreground (>= STARTED); drives probing and the WebSocket. */
    val foreground = MutableStateFlow(false)

    val refresh = RefreshCoordinator(scope, now)

    /** `related` of the last `calendar/next` (Hoy writes it, "Correos relacionados" reads it). */
    val relatedMemory = es.secre.ui.today.RelatedMemory()

    private val monitor = ConnectionMonitor()
    private val probe = HealthProbe(http) { tokenStore.paired.value?.serverUrl?.toHttpUrlOrNull() }
    val connection = ConnectionDriver(
        scope = scope,
        monitor = monitor,
        probe = probe::probe,
        network = networkObserver?.state ?: emptyFlow(),
        foreground = foreground,
        requestFailures = api.outcomes.filter(::isRequestFailure).map { },
    )

    val live = LiveUpdates(
        scope = scope,
        http = http,
        tokens = tokenStore,
        baseUrl = { tokenStore.paired.value?.serverUrl?.toHttpUrlOrNull() },
        session = session,
        refresh = refresh,
        confirmUnauthorized = { api.context() },
        onRequestFailed = { connection.reportRequestFailed() },
        clock = clock,
    )

    init {
        scope.launch {
            api.outcomes.collect {
                session.onOutcome(it)
                refresh.onOutcome(it)
            }
        }
    }

    private var started = false

    /**
     * Registers Wi-Fi/VPN callbacks, geofences, the daily refresh and the alarm memory. Called on a user app start
     * (`MainActivity.onCreate`) and on permission grants, boot and update (`SignalBootReceiver`); never from
     * `Application.onCreate`, which also runs when a receiver cold-starts the process and would overwrite the alarm memory.
     */
    fun registerSignals() {
        val lifecycle = signals?.lifecycle ?: return
        scope.launch { lifecycle.registerAll() }
    }

    /** Starts the connection driver, the banner mapping and the WebSocket; [foreground] is fed by `SecreApp`. */
    fun start() {
        if (started) return
        started = true
        connection.start()
        scope.launch {
            combine(connection.state, session.forbiddenIdentity) { conn, forbidden ->
                bannerFor(conn, forbidden, openTailscale(), connection::retryNow)
            }.collect { bannerFlag.value = it }
        }
        // Back to OK: reconnect the socket now instead of waiting out the backoff.
        scope.launch {
            var previous = connection.state.value
            connection.state.collect { now ->
                if (now == es.secre.core.net.Conn.OK && previous != now) live.kick()
                previous = now
            }
        }
        // Re-pairing or re-enabling signals lifts a 401 pause and replays the queue.
        scope.launch {
            var previous: Boolean? = null
            combine(isPaired, signalSettings.enabled) { paired, enabled -> paired && enabled }
                .distinctUntilChanged()
                .collect { active ->
                    if (active && previous == false) signalQueue.onSessionRestored()
                    previous = active
                }
        }
        live.start(combine(foreground, isPaired) { fg, paired -> fg && paired })
    }

    companion object {
        const val TAILSCALE_PACKAGE = "com.tailscale.ipn"

        /** Reads the persisted pairing once (blocking, a few ms) so the start destination is right at first frame. */
        fun create(context: Context): AppGraph {
            val handler = CoroutineExceptionHandler { _, e -> Log.e("AppGraph", "uncaught in app scope: ${e.javaClass.simpleName}", e) }
            val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default + handler)
            // DataStore does file I/O: its own IO scope, and a damaged file reads as empty instead of crashing.
            val ioScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
            val dataStore = PreferenceDataStoreFactory.create(
                corruptionHandler = ReplaceFileCorruptionHandler { emptyPreferences() },
                scope = ioScope,
            ) { context.preferencesDataStoreFile("secre_auth") }
            val store = runBlocking { DataStoreTokenStore.load(dataStore, KeystoreTokenCipher()) }
            val http = SecreHttp.create(store, BuildConfig.VERSION_NAME)
            val cm = context.getSystemService(ConnectivityManager::class.java)
            val pm = context.packageManager
            val openTailscale: () -> (() -> Unit)? = {
                pm.getLaunchIntentForPackage(TAILSCALE_PACKAGE)?.let { intent ->
                    { context.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
                }
            }
            val signals = PreferenceDataStoreFactory.create(
                corruptionHandler = ReplaceFileCorruptionHandler { emptyPreferences() },
                scope = ioScope,
            ) { context.preferencesDataStoreFile("secre_signals") }
            val signalStore = DataStoreSignalStore(signals)
            val clock = Clock.systemUTC()
            val settings = DataStoreSignalSettings(signals)
            val scheduler = SendScheduler(WorkManagerBackend(context))
            val geofenceStore = ClearingGeofenceStore(DataStoreGeofenceStore(signals), signalStore)
            val geofences = RegisteringGeofenceManager(
                geofenceStore, signalStore, PlayGeofenceRegistrar(context),
                hasPermission = {
                    context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED &&
                        context.checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED
                },
                clock = clock,
            )
            return AppGraph(
                store, store, http, clock, scope, AndroidNetworkObserver(cm), openTailscale,
                geofenceStore = geofenceStore,
                geofenceManager = geofences,
                signalQueue = StoreSignalQueue(signalStore, store.paired.map { it != null }, scheduler),
                signalSettings = settings,
                signalsFactory = { graph ->
                    val gate = SettingsSignalGate(settings) { store.paired.value != null }
                    val vpn = AndroidVpnCheck(context)
                    val intake = SignalIntake(signalStore, gate, clock, scheduler)
                    val nextAlarm = AndroidNextAlarm(context)
                    SignalPipeline(
                        intake = intake,
                        store = signalStore,
                        sendLoop = SendLoop(signalStore, ApiSignalPoster(graph.api), vpn, gate, clock),
                        lifecycle = SignalLifecycle(
                            registrations = listOf(WifiMonitor(context), VpnMonitor(context), GeofenceRefreshScheduler(context)),
                            geofences = geofences,
                            alarm = nextAlarm,
                            intake = intake,
                            store = signalStore,
                            kicker = scheduler,
                            vpn = vpn,
                        ),
                        geofences = geofences,
                        ssid = AndroidSsidReader(context),
                        nextAlarm = nextAlarm,
                    )
                },
            )
        }
    }
}
