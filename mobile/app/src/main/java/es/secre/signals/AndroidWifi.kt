package es.secre.signals

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.net.wifi.WifiInfo
import android.net.wifi.WifiManager
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.coroutines.resume

private fun systemCallbackIntent(context: Context, receiver: Class<*>, code: Int): PendingIntent =
    // Filled in by the system (network extras): FLAG_MUTABLE needs an explicit component.
    PendingIntent.getBroadcast(
        context, code, Intent(context, receiver).setPackage(context.packageName),
        PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
    )

/** prd5 section 2: a PendingIntent network callback for Wi-Fi; registering again replaces the previous one. */
class WifiMonitor(private val context: Context) : Registration {
    override fun register() {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        val request = NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build()
        cm.registerNetworkCallback(request, systemCallbackIntent(context, WifiReceiver::class.java, 1))
    }
}

/** prd5 section 5: turning Tailscale on replays the queue even with the app swiped away. */
class VpnMonitor(private val context: Context) : Registration {
    override fun register() {
        val cm = context.getSystemService(ConnectivityManager::class.java)
        // NOT_VPN is part of the default request: without removing it a VPN network never matches.
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_VPN)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
            .build()
        cm.registerNetworkCallback(request, systemCallbackIntent(context, VpnReceiver::class.java, 2))
    }
}

class AndroidVpnCheck(context: Context) : VpnCheck {
    private val cm = context.getSystemService(ConnectivityManager::class.java)

    override fun isUp(): Boolean =
        cm.allNetworks.any { cm.getNetworkCapabilities(it)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true }
}

/**
 * One-shot `NetworkCallback` with `FLAG_INCLUDE_LOCATION_INFO` (the SSID is redacted without it), unregistered after
 * the first matching capabilities callback or [CALLBACK_TIMEOUT_MS]; then `WifiManager.connectionInfo` as a fallback.
 */
class AndroidSsidReader(private val context: Context) : SsidReader {
    private val cm = context.getSystemService(ConnectivityManager::class.java)

    override suspend fun read(network: Network?): WifiReading? {
        val target = network ?: cm.allNetworks.firstOrNull { isWifi(cm.getNetworkCapabilities(it)) } ?: return null
        val caps = cm.getNetworkCapabilities(target)
        if (!isWifi(caps)) return null // lost or not Wi-Fi: nothing to report
        val handle = target.networkHandle
        val viaCallback = withTimeoutOrNull(CALLBACK_TIMEOUT_MS) { oneShot(handle) }
        return WifiReading(viaCallback ?: fallbackSsid(), handle)
    }

    private fun isWifi(caps: NetworkCapabilities?) = caps?.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) == true

    private suspend fun oneShot(handle: Long): String? = suspendCancellableCoroutine { cont ->
        val callback = object : ConnectivityManager.NetworkCallback(FLAG_INCLUDE_LOCATION_INFO) {
            override fun onCapabilitiesChanged(network: Network, capabilities: NetworkCapabilities) {
                if (network.networkHandle != handle) return
                val info = capabilities.transportInfo as? WifiInfo ?: return
                cm.unregisterNetworkCallback(this)
                if (cont.isActive) cont.resume(info.ssid)
            }
        }
        val request = NetworkRequest.Builder().addTransportType(NetworkCapabilities.TRANSPORT_WIFI).build()
        cm.registerNetworkCallback(request, callback)
        cont.invokeOnCancellation { runCatching { cm.unregisterNetworkCallback(callback) } }
    }

    @Suppress("DEPRECATION")
    @SuppressLint("MissingPermission")
    private fun fallbackSsid(): String? =
        runCatching { context.getSystemService(WifiManager::class.java).connectionInfo?.ssid }.getOrNull()

    private companion object {
        const val CALLBACK_TIMEOUT_MS = 3_000L
    }
}

private fun Intent.network(): Network? =
    @Suppress("DEPRECATION")
    getParcelableExtra(ConnectivityManager.EXTRA_NETWORK)

/** Wi-Fi connected (also the replay after a re-registration, filtered by the network handle in the store). */
class WifiReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val network = intent.network()
        runAsync(context) { p ->
            val reading = p.ssid.read(network) ?: return@runAsync
            p.intake.onWifi(reading.rawSsid, reading.networkHandle)
        }
    }
}

class VpnReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) = runAsync(context) { p -> p.lifecycle.onVpnChanged() }
}
