package app.jarvis.assistant

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.ClipData
import android.content.ClipDescription
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.os.PersistableBundle
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.Toast
import org.json.JSONObject
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * Carrying on on one device with what is open or copied on the other (the PC's half is plugins/pick_up.py). Only when
 * asked, and once: nothing is watched or kept. What was copied can be a password, so no note shows it, Android is told
 * to hide it, and it goes nowhere but the clipboard of the other device.
 *
 *   text   puts text on this clipboard          link   opens a page, or leaves a note that does
 *   page   the address in the browser in front  read   what was copied here; Android only shows that to an app on the
 *   say    a note with a message                       screen, so it can take one tap, and then it follows by itself
 */
object PickUp {
    const val ABILITY = "pick_up"
    private const val MAX = 200_000
    private const val TAP_MS = 120_000L

    fun run(c: Context, a: JSONObject): PhoneActions.Result = when (a.optString("op")) {
        "text" -> put(c, a.optString("text"))
        "link" -> link(c, a.optString("url"))
        "say" -> { note(c, "From your PC", a.optString("text").take(300)); PhoneActions.Result(true, "Shown") }
        "page" -> if (Locked.now(c)) locked else page()
        "read" -> if (Locked.now(c)) locked else read(c)
        else -> PhoneActions.Result(false, "This phone doesn't know how to do that yet")
    }

    private val locked = PhoneActions.Result(false, "The phone is locked. Unlock it and ask again")

    // ── from the PC ──────────────────────────────────────────────────────────

    private fun put(c: Context, text: String): PhoneActions.Result {
        if (text.isBlank()) return PhoneActions.Result(false, "Nothing to copy")
        val clip = ClipData.newPlainText("From your PC", text)
        // Android 13 and later: the little preview shows dots, and keyboards keep it out of their history.
        clip.description.extras = PersistableBundle().apply { putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true) }
        c.getSystemService(ClipboardManager::class.java)?.setPrimaryClip(clip) ?: return PhoneActions.Result(false, "This phone has no clipboard")
        note(c, "Copied from your PC", "Ready to paste (${text.length} characters)")
        return PhoneActions.Result(true, "Copied on the phone")
    }

    private fun link(c: Context, url: String): PhoneActions.Result {
        val site = PageRules.site(url) ?: return PhoneActions.Result(false, "That isn't a web page")
        val view = Intent(Intent.ACTION_VIEW, Uri.parse(url)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val opened = mayOpen(c) && try { c.startActivity(view); true } catch (e: Exception) { false }
        if (!opened) note(c, "The page from your PC", "Tap to open $site", PendingIntent.getActivity(c, NOTE, view, FLAGS))
        return if (opened || mayNote(c)) PhoneActions.Result(true, if (opened) "Opened" else "A note on the phone opens it", JSONObject().put("opened", opened))
        else PhoneActions.Result(false, "Jarvis may neither open pages nor show notes on the phone yet. Open the app, then PROTOCOLS")
    }

    // ── to the PC ────────────────────────────────────────────────────────────

    private fun page(): PhoneActions.Result {
        val service = SendTapService.instance ?: return PhoneActions.Result(false,
            "Jarvis can't see the phone's browser: switch it on in Accessibility (PROTOCOLS), or use Share, then Jarvis, in the browser")
        // Front first. With Jarvis or the keyboard on top the browser can still be on the screen behind it.
        val roots = try { service.windows.sortedByDescending { it.layer }.mapNotNull { it.root } } catch (e: Exception) { emptyList() }
        var browser = false
        for (root in roots.ifEmpty { listOfNotNull(service.rootInActiveWindow) }) {
            val app = root.packageName?.toString().orEmpty()
            val ids = PageRules.bars(app); if (ids.isEmpty()) continue
            browser = true
            if (root.findAccessibilityNodeInfosByViewId("$app:id/incognito_badge").isNotEmpty())
                return PhoneActions.Result(false, "That tab on the phone is a private one, and those are left alone")
            val url = ids.asSequence().flatMap { root.findAccessibilityNodeInfosByViewId("$app:id/$it").asSequence() }
                .filter { !it.isFocused }.map { said(it) }.firstNotNullOfOrNull { PageRules.address(it) }
            if (url != null) return PhoneActions.Result(true, "The page on the phone", JSONObject().put("url", url))
        }
        return PhoneActions.Result(false, if (browser) "The phone's browser doesn't show a web address right now"
            else "No browser I know is on the phone's screen. In any app: Share, then Jarvis")
    }

    private fun said(n: AccessibilityNodeInfo) = n.text?.toString().orEmpty()

    @Volatile private var waiting: CountDownLatch? = null
    @Volatile private var got: PhoneActions.Result? = null

    /** Answers within a few seconds, because the PC's other requests wait behind this one. A later tap sends it by itself. */
    private fun read(c: Context): PhoneActions.Result {
        val i = Intent(c, PickUpActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_ANIMATION)
        if (mayOpen(c)) {
            val latch = CountDownLatch(1)
            got = null; waiting = latch
            val shown = try { c.startActivity(i); latch.await(3, TimeUnit.SECONDS) } catch (e: Exception) { false }
            waiting = null
            val r = got; got = null
            if (shown && r != null) return r
        }
        if (!mayNote(c)) return PhoneActions.Result(false, "Android only lets Jarvis see what is copied while it is open on the phone. Open it and ask again")
        note(c, "Send what you copied to your PC", "Tap to send it. Nothing is sent without the tap", PendingIntent.getActivity(c, NOTE, i, FLAGS), TAP_MS)
        return PhoneActions.Result(true, "Waiting for a tap on the phone", JSONObject().put("waiting", true))
    }

    /** From [PickUpActivity], which may look at the clipboard. Returns a line for the user, or null when the PC is waiting for it. */
    internal fun onClip(c: Context): String? {
        val r = clip(c)
        waiting?.let { got = r; it.countDown(); return null }
        if (!r.ok) return r.text
        val sent = Hub.pc && Hub.sendRaw(JSONObject().put("type", "pick_up_text").put("text", r.data!!.optString("text")).toString())
        return if (sent) "Sent to your PC" else "Your PC isn't reachable right now"
    }

    private fun clip(c: Context): PhoneActions.Result {
        val item = try { c.getSystemService(ClipboardManager::class.java)?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0) } catch (e: Exception) { null }
            ?: return PhoneActions.Result(false, "Nothing is copied on the phone")
        val text = item.text?.toString().orEmpty()
        return when {
            text.isBlank() -> PhoneActions.Result(false, "What is copied on the phone isn't text")
            text.length > MAX -> PhoneActions.Result(false, "What is copied on the phone is too long")
            else -> PhoneActions.Result(true, "Copied text", JSONObject().put("text", text))
        }
    }

    // ── asked on this phone ──────────────────────────────────────────────────

    /** The PC does the work and what comes shows here by itself; a refusal comes back as a note ("say"). */
    fun ask(way: String, what: String): PhoneActions.Result {
        if (!Hub.pc || !Hub.sendRaw(JSONObject().put("type", ABILITY).put("way", way).put("what", what.ifBlank { "any" }).toString()))
            return PhoneActions.Result(false, "Your PC isn't reachable right now")
        return PhoneActions.Result(true, if (way == "to_pc") "I've asked your PC to pick it up." else "I've asked your PC. It shows up here in a moment, or a note says why not.")
    }

    // ── notes ────────────────────────────────────────────────────────────────

    private const val NOTE = 94
    private const val FLAGS = PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT

    private fun mayOpen(c: Context) = !Locked.now(c) && (MainActivity.visible || android.provider.Settings.canDrawOverlays(c))
    private fun mayNote(c: Context) = c.getSystemService(NotificationManager::class.java)?.areNotificationsEnabled() == true

    private fun note(c: Context, title: String, text: String, tap: PendingIntent? = null, forMs: Long = 0) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel("from_pc", "From your PC", NotificationManager.IMPORTANCE_HIGH))
        val open = tap ?: PendingIntent.getActivity(c, NOTE + 1, Intent(c, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), FLAGS)
        val b = Notification.Builder(c, "from_pc").setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN).setContentTitle(title).setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text)).setVisibility(Notification.VISIBILITY_PRIVATE).setContentIntent(open).setAutoCancel(true)
        if (forMs > 0) b.setTimeoutAfter(forMs)
        try { nm.notify(ABILITY, NOTE, b.build()) } catch (e: SecurityException) { }
    }
}

/** What stands in an address bar, and which sentences ask for something from the other device. No Android types: unit-tested. */
object PageRules {
    private val CHROMIUM = listOf("com.android.chrome", "com.chrome.", "com.microsoft.emmx", "com.brave.browser", "com.vivaldi.browser", "com.kiwibrowser.browser")

    /** The names of the address bar in this browser, or nothing when it isn't one we know. */
    fun bars(app: String): List<String> = when {
        CHROMIUM.any { app.startsWith(it) } -> listOf("url_bar")
        app.startsWith("org.mozilla.") -> listOf("mozac_browser_toolbar_url_view", "ADDRESSBAR_URL")
        app.startsWith("com.sec.android.app.sbrowser") -> listOf("location_bar_edit_text")
        app.startsWith("com.opera.") -> listOf("url_field")
        else -> emptyList()
    }

    private val HOST = Regex("(?:[\\w-]+\\.)+[a-z][\\w-]+(?::\\d+)?(?:[/?#]\\S*)?", RegexOption.IGNORE_CASE)

    /** Browsers leave out "https://". Null for a search being typed or a page of the browser's own. */
    fun address(raw: String): String? {
        val t = raw.trim()
        return when { Regex("https?://\\S+", RegexOption.IGNORE_CASE).matches(t) -> t; HOST.matches(t) -> "https://$t"; else -> null }
    }

    /** The site a web address belongs to, or null when it isn't one. */
    fun site(url: String): String? = try {
        java.net.URI(url.substringBefore('#').substringBefore('?')).takeIf { it.scheme?.lowercase() in setOf("http", "https") }?.host
    } catch (e: Exception) { null }

    private const val MY_PC = "my (?:pc|computer|laptop)"
    private val FROM_PC = Regex("(?:open|show me|bring up|pull up) (?:the (page|document) (?:i (?:had|have) )?(?:open )?|what i (?:had|have|was) (?:open |reading |looking at |working on )?)on $MY_PC(?: here| on my phone)?")
    private val COPIED_THERE = Regex("(?:get|copy|paste) what i(?: just)? copied on $MY_PC")
    private val TO_PC = Regex("(?:open|send|put|show) (?:this|the) (?:web ?)?(?:page|website|tab|article) (?:to|on|onto) $MY_PC")
    private val COPIED_HERE = Regex("(?:send|copy|put) (?:what i(?: just)? copied|my clipboard) (?:to|on|onto) $MY_PC")
    private val PHOTO = Regex("(?:open|show|put) (?:the|my) (?:last |latest |newest )?(?:photo|picture)(?: i just took)? on $MY_PC")

    /** (way, what) for a clear request in lower case, or null. */
    fun rule(t: String): Pair<String, String>? {
        FROM_PC.matchEntire(t)?.let { return "from_pc" to it.groupValues[1].ifEmpty { "any" } }
        return when {
            COPIED_THERE.matches(t) -> "from_pc" to "copied"
            TO_PC.matches(t) -> "to_pc" to "page"
            COPIED_HERE.matches(t) -> "to_pc" to "copied"
            PHOTO.matches(t) -> "to_pc" to "photo"
            else -> null
        }
    }
}

/** Shows nothing: it is on the screen for a moment because Android hides the clipboard from everything else. Not exported. */
class PickUpActivity : Activity() {
    private var done = false

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus || done) return
        done = true
        PickUp.onClip(this)?.let { Toast.makeText(this, it, Toast.LENGTH_SHORT).show() }
        finish()
    }

    override fun onCreate(savedInstanceState: Bundle?) { super.onCreate(savedInstanceState); setContentView(android.view.View(this)) }
}
