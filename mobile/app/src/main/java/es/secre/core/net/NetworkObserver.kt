package es.secre.core.net

import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.distinctUntilChanged

/** Seam over `ConnectivityManager` so the driver is testable on the JVM. */
interface NetworkObserver {
    /** Emits whenever "a validated internet network exists" or "a VPN network exists" changes. */
    val state: Flow<ConnInput.Network>
}

/**
 * Two callbacks: validated internet networks (the default request already requires `NOT_VPN`, so a VPN network
 * does not count as the underlying connection) and VPN networks (`NOT_VPN` removed, `TRANSPORT_VPN`).
 * Another VPN app cannot be told apart from Tailscale (documented limitation).
 */
class AndroidNetworkObserver(private val cm: ConnectivityManager) : NetworkObserver {
    override val state: Flow<ConnInput.Network> = callbackFlow {
        val internet = HashSet<Network>()
        val vpn = HashSet<Network>()
        fun publish() {
            trySend(ConnInput.Network(hasInternetNetwork = internet.isNotEmpty(), hasVpn = vpn.isNotEmpty()))
        }

        fun callback(set: HashSet<Network>) = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = synchronized(set) { set += network; publish() }
            override fun onLost(network: Network) = synchronized(set) { set -= network; publish() }
        }

        val internetCb = callback(internet)
        val vpnCb = callback(vpn)
        val internetRequest = NetworkRequest.Builder()
            .addCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)
            .addCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
            .build()
        val vpnRequest = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_VPN)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
            .build()
        // Seed from what already exists so the first emission is not a false "no network" before the callbacks fire.
        @Suppress("DEPRECATION")
        for (n in cm.allNetworks) {
            val caps = cm.getNetworkCapabilities(n) ?: continue
            val isVpn = caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
            synchronized(vpn) { if (isVpn) vpn += n }
            if (!isVpn && caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
                caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
            ) synchronized(internet) { internet += n }
        }
        cm.registerNetworkCallback(internetRequest, internetCb)
        cm.registerNetworkCallback(vpnRequest, vpnCb)
        publish()
        awaitClose {
            cm.unregisterNetworkCallback(internetCb)
            cm.unregisterNetworkCallback(vpnCb)
        }
    }.distinctUntilChanged()
}
