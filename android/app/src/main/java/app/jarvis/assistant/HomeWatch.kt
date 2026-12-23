package app.jarvis.assistant

import android.content.Context
import android.net.ConnectivityManager
import android.net.LinkProperties
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.net.Inet4Address

/**
 * Tells the PC when this phone joins or leaves Wi-Fi, with its Wi-Fi address, so home routines can run
 * "I'm home" and "leaving" by themselves (core/home/presence.py decides whether that Wi-Fi is home).
 *
 * Watches the Wi-Fi network itself rather than the default network, because with Tailscale on the
 * default network is the VPN. Needs no location permission: no SSID is read, only the address.
 * Changes are sent after a short settle, so a reconnect storm is one message; the last state is sent
 * again every time the link to the PC comes back (Hub calls [resend]).
 */
object HomeWatch {
    @Volatile var last: String? = null
        private set
    private var started = false
    private val main by lazy { Handler(Looper.getMainLooper()) }   // lazy: unit tests run without a Looper
    private val wifiNets = java.util.concurrent.ConcurrentHashMap<Network, String>()
    private val sendNow = Runnable { report() }

    /** The phone_event the PC reads. Pure, so it is unit-tested. */
    fun body(wifi: Boolean, ip: String): String =
        JSONObject().put("type", "phone_event").put("event", "network").put("wifi", wifi).put("ip", ip).toString()

    /** First IPv4 address of a network, or "". */
    fun ipv4(lp: LinkProperties?): String =
        lp?.linkAddresses?.map { it.address }?.firstOrNull { it is Inet4Address && !it.isLoopbackAddress }
            ?.hostAddress ?: ""

    /** This phone's Wi-Fi address now, or "" off Wi-Fi. Asks Android, so it also works right after the app was started. */
    @Suppress("DEPRECATION")
    fun address(context: Context): String {
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return ""
        return cm.allNetworks.filter { cm.getNetworkCapabilities(it)?.let { n -> n.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) && !n.hasTransport(NetworkCapabilities.TRANSPORT_VPN) } == true }
            .map { ipv4(cm.getLinkProperties(it)) }.firstOrNull { it.isNotEmpty() }.orEmpty()
    }

    fun start(context: Context) {
        if (started) return
        val cm = context.getSystemService(ConnectivityManager::class.java) ?: return
        val request = NetworkRequest.Builder()
            .addTransportType(NetworkCapabilities.TRANSPORT_WIFI)
            .removeCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
            .build()
        try {
            cm.registerNetworkCallback(request, object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) { wifiNets[network] = ipv4(cm.getLinkProperties(network)); settle(context) }
                override fun onLinkPropertiesChanged(network: Network, lp: LinkProperties) { wifiNets[network] = ipv4(lp); settle(context) }
                override fun onLost(network: Network) { wifiNets.remove(network); settle(context) }
            })
            started = true
        } catch (e: Exception) { }
        settle(context)
    }

    private fun settle(c: Context) {
        PlaceWatch.look(c, changed = true)
        main.removeCallbacks(sendNow)
        main.postDelayed(sendNow, 3000)
    }

    private fun report() {
        val ip = wifiNets.values.firstOrNull { it.isNotEmpty() } ?: ""
        val b = body(wifiNets.isNotEmpty(), ip)
        if (b == last) return
        last = b
        Hub.sendRaw(b, queue = false)        // not queued: a stale "left home" must not arrive late; resend covers it
    }

    /** The link to the PC just came back: tell it where the phone is now. */
    fun resend(send: (String) -> Unit) { last?.let(send) }
}
