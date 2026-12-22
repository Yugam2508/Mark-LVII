package app.jarvis.assistant

import android.annotation.SuppressLint
import android.app.Dialog
import android.content.Context
import android.view.ViewGroup
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import org.json.JSONObject

/**
 * The home dashboard (dashboard/static/home.html), shown inside the app and already signed in: AC, remotes,
 * routines, lights, and how Jarvis is doing. It is the PC's own page, so it always matches what the laptop
 * and a wall tablet show. Only that page may load here; any other link closes it.
 */
object HomePage {
    /** The token travels after the #, which browsers never send to the server or write in its log. */
    fun url(baseUrl: String, token: String): String = "${baseUrl.trimEnd('/')}/home#app=1&t=$token"

    /** Is [url] the page this window is for? */
    fun belongs(url: String, baseUrl: String): Boolean =
        url.substringBefore('#').substringBefore('?') == "${baseUrl.trimEnd('/')}/home"

    /** What the PC reads when this phone switched the AC without it (core/phone_events.py). */
    fun acSent(command: String, atMs: Long): String =
        JSONObject().put("type", "phone_event").put("event", "ac_sent").put("command", command).put("at", atMs / 1000).toString()

    /** What the PC reads when an IR code was saved on this phone. */
    fun irSaved(device: String, button: String, code: String): String =
        JSONObject().put("type", "phone_event").put("event", "ir_saved").put("device", device).put("button", button).put("code", code).toString()

    /** [context] must be a screen of the app. [failed] gets what to tell the user. */
    fun open(context: Context, failed: (String) -> Unit) {
        val base = Prefs(context).baseUrl
        if (!Prefs(context).paired) { failed("Pair with the PC first"); return }
        val main = android.os.Handler(android.os.Looper.getMainLooper())
        Hub.freshToken(context) { token ->
            main.post {
                if (token == null) failed("Can't reach the PC")
                else try { show(context, base, token) } catch (e: Exception) { failed("Couldn't open the page") }
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun show(context: Context, base: String, token: String) {
        val dialog = Dialog(context, android.R.style.Theme_Black_NoTitleBar)
        val web = WebView(context)
        web.setBackgroundColor(Hud.BG)
        web.fitsSystemWindows = true
        web.settings.javaScriptEnabled = true
        web.settings.domStorageEnabled = true            // the page keeps its login for as long as it is open
        web.settings.allowFileAccess = false
        web.settings.allowContentAccess = false
        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                if (belongs(request.url.toString(), base)) return false
                dialog.dismiss()
                return true
            }
        }
        dialog.setContentView(web, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))
        dialog.setOnDismissListener { web.destroy() }
        dialog.show()
        web.loadUrl(url(base, token))
    }
}
