package app.jarvis.assistant

import android.content.Context
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.Handler
import android.os.Looper
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * The big screen on the PC (core/bigscreen_remote.py), worked from here: what is on it, its buttons, and putting a
 * picture on it. The PC tells this phone what is up only while something here [watch]es. A picture is made small and
 * upright here, without the place it was taken at, goes straight to the screen and is kept nowhere; when the PC isn't
 * there it doesn't wait for later, because by then nobody is looking.
 */
object BigRemote {
    /** [view]: "core" (the full display), "show" (a part of a briefing or a picture) or "room" (the calm view). */
    data class State(val up: Boolean, val view: String, val index: Int, val count: Int, val title: String, val speaking: Boolean) {
        val canTurn: Boolean get() = up && view == "show" && count > 1
        val canStop: Boolean get() = speaking || (up && view == "show")
        fun words(): String = when {
            !up -> "The big screen is closed."
            view == "show" -> title.ifBlank { "Something is up" } + if (count > 1) "  ·  ${index + 1} of $count" else ""
            view == "room" -> "Room display"
            else -> "Open"
        }
    }

    const val MAX_SIDE = 2560
    private val main by lazy { Handler(Looper.getMainLooper()) }
    val listeners = CopyOnWriteArraySet<() -> Unit>()
    private val watchers = HashSet<String>()

    /** Null until the PC has said. One whose Jarvis is older never does. */
    @Volatile var state: State? = null
        private set

    fun parse(o: JSONObject) = State(o.optBoolean("up"), o.optString("view"), o.optInt("index").coerceAtLeast(0), o.optInt("count").coerceAtLeast(0),
        o.optString("title").take(120), o.optBoolean("speaking"))

    fun watch(tag: String, on: Boolean) = main.post {
        val was = watchers.isNotEmpty()
        if (on) watchers += tag else watchers -= tag
        if (was != watchers.isNotEmpty()) { ask(!was); if (was) state = null }
    }

    private fun ask(on: Boolean) { Hub.sendRaw(JSONObject().put("type", "big_watch").put("on", on).toString()) }

    fun linked() { main.post { state = null; if (watchers.isNotEmpty()) { ask(true); changed() } } }
    fun unlinked() { main.post { if (state != null) { state = null; changed() } } }
    fun fromPc(o: JSONObject) { val s = parse(o); main.post { if (watchers.isNotEmpty() && s != state) { state = s; changed() } } }
    private fun changed() = listeners.forEach { it() }

    /** "open", "close", "room", "next", "back" or "stop". False: there is no link. */
    fun press(key: String): Boolean = Hub.pc && Hub.sendRaw(JSONObject().put("type", "big_key").put("key", key).toString())

    // ── a picture ────────────────────────────────────────────────────────────

    /** Width and height that fit in [MAX_SIDE], never larger than it was. */
    fun fit(w: Int, h: Int): Pair<Int, Int> {
        val f = minOf(1.0, MAX_SIDE.toDouble() / maxOf(w, h, 1))
        return maxOf(1, (w * f).toInt()) to maxOf(1, (h * f).toInt())
    }

    private fun jpeg(c: Context, u: Uri): ByteArray {
        val bmp = ImageDecoder.decodeBitmap(ImageDecoder.createSource(c.contentResolver, u)) { d, info, _ ->
            val (w, h) = fit(info.size.width, info.size.height)
            d.setTargetSize(w, h); d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
        }
        return ByteArrayOutputStream().also { bmp.compress(Bitmap.CompressFormat.JPEG, 90, it) }.toByteArray()
    }

    /** Puts [u] up. What to tell the user. Not on the main thread. */
    fun put(context: Context, u: Uri): String {
        if (u.scheme != "content" || u.authority.orEmpty().startsWith(context.packageName)) return "That couldn't be read"
        val body = try { jpeg(context, u) } catch (e: Exception) { return "That isn't a picture this phone can open" }
        return send(context, body)
    }

    fun send(context: Context, body: ByteArray): String {
        if (!Hub.connected) return "Your PC can't be reached"
        val got = CountDownLatch(1); var token: String? = null
        Hub.freshToken(context) { token = it; got.countDown() }
        got.await(20, TimeUnit.SECONDS)
        return try {
            val http = Hub.client.newBuilder().readTimeout(30, TimeUnit.SECONDS).writeTimeout(30, TimeUnit.SECONDS).build()
            post(http, Prefs(context).baseUrl, token ?: return "Your PC can't be reached", body)
        } catch (e: IOException) { "Your PC can't be reached" }
    }

    internal fun post(http: OkHttpClient, base: String, token: String, body: ByteArray): String {
        val ask = Request.Builder().url("$base/api/big-screen").header("Authorization", "Bearer $token").post(body.toRequestBody("image/jpeg".toMediaType())).build()
        return http.newCall(ask).execute().use { r ->
            when {
                r.isSuccessful -> "On the big screen"
                r.code == 404 -> "Update Jarvis on your PC first"
                else -> (try { JSONObject(r.body?.string().orEmpty()).optString("error") } catch (e: org.json.JSONException) { "" }).ifBlank { "The PC answered ${r.code}" }.take(160)
            }
        }
    }
}
