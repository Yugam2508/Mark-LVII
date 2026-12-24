package app.jarvis.assistant

import android.content.ContentValues
import android.content.Context
import android.os.Environment
import android.os.SystemClock
import android.provider.MediaStore
import org.json.JSONObject
import java.time.LocalDate
import java.util.Base64
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/** The words, sizes and questions of looking through the camera. No Android types: unit-tested. */
object LookRules {
    private val OPEN = Regex("(?:(?:have a )?look at (?:this|that|something)(?: with me| for me)?|(?:look|see) (?:through|with) (?:the|my|your) (?:phone'?s? )?camera|" +
        "(?:open|use) your eyes|look with me|(?:i (?:want|need) to|i'll|let me) show you something|camera on)")
    private val CLOSE = Regex("(?:(?:close|stop|shut) (?:the |your )?(?:camera|eyes)|(?:turn|switch) (?:off the camera|the camera off)|camera off|(?:you can )?stop looking)")
    private val KEEP = Regex("(?:(?:keep|save) (?:this|that|the|a) (?:picture|photo|pic|image)|take (?:a|the) (?:picture|photo|pic)(?: of (?:this|that|it))?)")

    /** [t] in small letters. "Open the camera" stays Android's own camera app; pictures can only be kept while Jarvis is looking ([on]). */
    fun rule(t: String, on: Boolean): CommandRules.Hit? {
        val action = when {
            OPEN.matches(t) -> "open"
            on && CLOSE.matches(t) -> "close"
            on && KEEP.matches(t) -> "keep"
            else -> return null
        }
        return CommandRules.Hit("camera", JSONObject().put("action", action))
    }

    /** What the user is asked before something the camera saw is written down: (title, detail). */
    fun card(tool: String, a: JSONObject, today: LocalDate): Pair<String, String> {
        fun s(n: String) = a.optString(n).trim()
        fun day(d: String) = Days.parse(d, today)?.let { Days.day(it, today) } ?: d
        fun time(t: String) = Days.time(t)?.let { Days.clock(it) } ?: t
        fun lines(vararg l: String) = l.filter { it.isNotEmpty() }.joinToString("\n")
        return when (tool) {
            "reminder_add" -> "Remind you: ${s("what")}" to lines(
                if (s("place").isNotEmpty()) "Place: ${s("place")}" else "${day(s("date"))}, ${time(s("time"))}".replaceFirstChar { it.uppercase() },
                s("repeat").takeIf { it.isNotEmpty() && it != "none" }?.let { "Repeats: $it" }.orEmpty())
            "calendar_add" -> "Add to your calendar: ${s("title")}" to lines(
                (day(s("date")) + if (s("start").isEmpty()) ", all day" else ", ${time(s("start"))}, ${a.optInt("minutes", 60)} minutes").replaceFirstChar { it.uppercase() },
                if (s("place").isEmpty()) "" else "Place: ${s("place")}")
            "note" -> (if (s("action") == "remove") "Remove a note" else "Keep this note") to "“${s("text")}”"
            "shopping" -> (if (s("action") == "off") "Take off the list" else "Add to the list") to lines(s("items"), if (s("list").isEmpty()) "" else "List: ${s("list")}")
            else -> tool.replace('_', ' ').replaceFirstChar { it.uppercase() } to a.keys().asSequence().joinToString("\n") { "$it: ${a.opt(it)}" }.take(400)
        }
    }

    /** The preview to ask the camera for: 4:3, so that all it sees is on the screen, and as sharp as is still quick. */
    fun preview(sizes: List<Pair<Int, Int>>): Pair<Int, Int>? {
        val fit = sizes.filter { it.first * 3 == it.second * 4 }.ifEmpty { sizes }
        return fit.filter { it.first <= 1920 }.maxByOrNull { it.first * it.second } ?: fit.minByOrNull { it.first * it.second }
    }

    /** How far to turn a picture clockwise when the phone is held [degrees] from upright (Android's orientation sensor; -1 lying flat keeps [last]). */
    fun turn(degrees: Int, last: Int): Int = if (degrees < 0) last else ((degrees + 45) / 90 % 4) * 90

    /** Nobody has said or touched anything for a while: the camera goes off by itself. */
    const val IDLE_MS = 3 * 60_000L

    const val NO_KEY = "Looking needs your Gemini key on this phone: app menu, PROTOCOLS, Phone brain"
}

/**
 * Looking at things together through the phone's camera. The camera belongs to [LookActivity] and runs only while that page
 * is on the screen ([eye]). A picture is made only when it is needed: when the user begins to speak and every two seconds while
 * they do, or when something is asked by button or in writing. It goes to Gemini and nowhere else, and is never written to the
 * phone unless the user says to keep it ([keep]).
 */
object Looking {
    interface Eye {
        /** One picture as JPEG, its longer side at most [side] pixels. [got] is always called, with null when there is none. */
        fun picture(side: Int, got: (ByteArray?) -> Unit)
        fun light(on: Boolean): Boolean
        /** Turns the camera off and leaves the page. */
        fun close()
    }

    private const val LIVE_SIDE = 1024
    private const val STILL_SIDE = 1600
    private const val EVERY_MS = 2000L
    private const val LEAST_MS = 1000L                           // Google takes one a second at most, and a pause for breath begins a sentence anew

    @Volatile private var eye: Eye? = null
    /** The camera is running, with its page on the screen. */
    val on: Boolean get() = eye != null

    fun opened(e: Eye) { sentAt = -LEAST_MS; eye = e; LiveAudio.routeCheck() }
    fun closed(e: Eye) {
        if (eye !== e) return
        eye = null; speaking = false
        Solo.guard.read()                                          // what it saw doesn't speak for the user afterwards either
        LiveAudio.routeCheck()
    }

    // ── pictures for the conversation ────────────────────────────────────────

    private var speaking = false
    private var sentAt = 0L

    /** On the capture thread, with every bit of sound: a picture as the user begins to speak, then one every [EVERY_MS] until they are done. */
    fun follow(speaks: Boolean, send: (String) -> Unit) {
        if (!speaks || eye == null) { speaking = false; return }
        val now = SystemClock.uptimeMillis()
        if (now - sentAt < if (speaking) EVERY_MS else LEAST_MS) return
        speaking = true; sentAt = now
        glance(send)
    }

    /** One picture now, if there is one. [then] comes afterwards in any case. */
    fun glance(send: (String) -> Unit, then: () -> Unit = {}) {
        val e = eye ?: return then()
        e.picture(LIVE_SIDE) { jpg -> if (jpg != null && eye === e) send(base64(jpg)); then() }
    }

    private fun base64(b: ByteArray) = Base64.getEncoder().encodeToString(b)

    /** Off the main thread. */
    private fun still(): ByteArray? {
        val e = eye ?: return null
        val done = CountDownLatch(1); var out: ByteArray? = null
        e.picture(STILL_SIDE) { out = it; done.countDown() }
        return if (done.await(4, TimeUnit.SECONDS)) out else null
    }

    // ── the tool ─────────────────────────────────────────────────────────────

    /** For the instructions, while the page is open. */
    val manner: String get() = if (!on) "" else "[CAMERA] The user has the phone's camera open and is showing you something. \"This\", \"that\" and \"it\" mean what the camera sees. " +
        "In a spoken conversation you are sent pictures while they speak; when you have none, or it is too small to read, use camera with look. Say what matters, not everything you see. " +
        "If they want it kept, use reminder_add, calendar_add, note or contact_add; the app asks them first.\n\n"

    fun run(c: Context, a: JSONObject): JSONObject {
        fun done(s: String) = JSONObject().put("status", "done").put("text", s)
        fun failed(s: String) = JSONObject().put("status", "failed").put("text", s)
        if (Solo.automatic) return failed("Only the user can use the camera, not an automation")
        return when (a.optString("action")) {
            "open" -> when {
                on -> done("The camera is on already.")
                !Prefs(c).hasKey -> failed(LookRules.NO_KEY)
                else -> PhoneActions.showCamera(c).let { if (it.ok) done("The camera is opening. Point it at something and ask.") else failed(it.text) }
            }
            "close" -> { val was = eye; was?.close(); done(if (was != null) "The camera is off." else "It was off already.") }
            "look" -> if (!on) failed("The camera isn't open. Use open first, and let the user point it") else
                still()?.let { TextTalk.look(c, a.optString("question"), base64(it)) } ?: failed("The camera gave no picture. Try again in a moment")
            "keep" -> if (!on) failed("The camera isn't open") else still()?.let { keep(c, it) }?.let { if (it) done("Picture saved in the gallery.") else failed("The picture couldn't be saved") }
                ?: failed("The camera gave no picture. Try again in a moment")
            else -> failed("The camera can be opened or closed, look, or keep a picture")
        }
    }

    private fun keep(c: Context, jpg: ByteArray): Boolean {
        val name = "Jarvis_" + Days.now().format(java.time.format.DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss", java.util.Locale.ENGLISH)) + ".jpg"
        val at = c.contentResolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, name); put(MediaStore.Images.Media.MIME_TYPE, "image/jpeg")
            put(MediaStore.Images.Media.RELATIVE_PATH, Environment.DIRECTORY_PICTURES + "/Jarvis") }) ?: return false
        return try { c.contentResolver.openOutputStream(at)!!.use { it.write(jpg) }; true } catch (e: Exception) { c.contentResolver.delete(at, null, null); false }
    }

    /** The torch while the camera runs: it belongs to the camera then. Null when it doesn't. */
    fun light(on: Boolean): Boolean? = eye?.light(on)
}
