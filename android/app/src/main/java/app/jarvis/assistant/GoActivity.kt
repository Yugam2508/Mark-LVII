package app.jarvis.assistant

import android.Manifest
import android.app.Activity
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.drawable.ColorDrawable
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.Layout
import android.text.StaticLayout
import android.text.TextPaint
import android.text.TextUtils
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import java.time.LocalTime

/** What the page for on the move shows, and what it says. No Android types: unit-tested. */
object GoScreen {
    enum class Page { CHOOSE, MAIN, ASK }

    /** A question goes before everything, also before choosing how you move: it lapses, the rest can wait. */
    fun page(on: Boolean, choosing: Boolean, asked: Boolean): Page = when { asked -> Page.ASK; choosing || !on -> Page.CHOOSE; else -> Page.MAIN }

    /** What there is room and time for. [wide] puts the words left and the buttons right; [music] is the height of its buttons in dp, 0 for none. */
    data class Look(val wide: Boolean, val clock: Boolean, val said: Boolean, val song: Boolean, val music: Int, val hints: Boolean)

    /**
     * [w] and [h] in dp. Whoever drives gets nothing to read but the clock and where to be next. In a small window things
     * are left out rather than made too small to hit: the state, END and TALK always stay.
     */
    fun look(how: GoHow, w: Int, h: Int): Look {
        val drive = how == GoHow.DRIVE
        val wide = w > h && w >= 480
        val music = when { wide && h < 270 || !wide && h < 440 -> 0; drive -> if (wide && h < 380) 88 else 108; else -> 84 }
        return Look(wide, clock = h >= if (wide) 200 else 340, said = !drive && (wide && h >= 300 || !wide && h >= 580), song = !drive && music > 0 && (wide || h >= 520), music, hints = !drive)
    }

    enum class Act { ALLOW, START, CUT, WAKE }
    /** The big button: what is on it, the line under that, and what a tap does. [warn]: something is in the way. */
    data class Talk(val label: String, val line: String, val act: Act, val warn: Boolean = false)

    fun talk(mayHear: Boolean, running: Boolean, muted: Boolean, state: LiveAudio.State, waiting: Boolean, wakeWord: Boolean, hints: Boolean = true): Talk = when {
        !mayHear -> Talk("TALK", "I can't hear you: tap to allow the microphone", Act.ALLOW, warn = true)
        !running -> Talk("TALK", if (hints) "Tap to talk" else "", Act.START)
        state == LiveAudio.State.SPEAKING -> Talk("STOP", if (hints) "Jarvis is talking" else "", Act.CUT)
        state == LiveAudio.State.CONNECTING -> Talk("TALK", "Connecting", Act.WAKE)
        muted -> Talk("TALK", "Muted: tap to talk", Act.WAKE, warn = true)
        waiting -> Talk("TALK", if (!hints) "" else if (wakeWord) "Or say “Hey Jarvis”" else "Tap to talk", Act.WAKE)
        else -> Talk("LISTENING", if (hints) "Just talk" else "", Act.WAKE)
    }

    /** Something that waits for a yes, on screen since [at] (epoch ms). */
    data class Question(val title: String, val detail: String, val at: Long)

    /** The question on screen after a card came in. The PC takes its questions away without a name, the phone's own say which one. */
    fun asked(now: Question?, kind: String, title: String, detail: String, at: Long): Question? = when (kind) {
        "confirm" -> if (now != null && now.title == title && now.detail == detail) now else Question(title, detail, at)
        "confirm_done" -> now?.takeIf { title.isNotEmpty() && it.title != title }
        else -> now
    }

    /** Nobody takes an answer to it any more (the PC and the phone both wait this long). */
    fun lapsed(q: Question, now: Long): Boolean = now - q.at !in 0..Approvals.TIMEOUT_MS + 1000

    /** A finger already on its way to another button when the question came up must not answer it. */
    fun tooSoon(shownAt: Long, now: Long): Boolean = now - shownAt < 700

    /** Enough of an answer to glance at; the whole of it was read out. */
    fun brief(text: String, max: Int = 160): String {
        val t = text.replace(Regex("\\s+"), " ").trim()
        if (t.length <= max) return t
        return t.take(max).let { if (t[max] == ' ' || ' ' !in it) it else it.substringBeforeLast(' ') }.trimEnd(' ', ',', ';', ':', '.') + "…"
    }

    /** The mode's own "leave by" goes before the calendar's next. */
    fun next(leave: String, calendar: List<String>): String = leave.trim().ifEmpty { calendar.firstOrNull().orEmpty().replace("  ", " ").trim() }
    /** As a screen reader should say it. */
    fun aloud(next: String): String = next.replace(Regex("^TMR\\b"), "Tomorrow").replace(Regex("^NOW\\b"), "Now").replace(" · ", ", ")
}

/**
 * ON THE MOVE: the page to glance at while walking, running, cycling or driving. A large clock, where to be next, the last
 * answer, the music, and one button to talk that is too big to miss. A question waiting for your yes takes over the page.
 *
 * It stands still: black, nothing animated, redrawn when something changes and once a minute for the clock. It keeps the
 * screen on only while the phone is plugged in. Not shown over the lock screen: whoever holds a locked phone could answer.
 */
class GoActivity : Activity(), Hub.Listener, LiveAudio.Listener {
    private lateinit var root: FrameLayout
    private val main = Handler(Looper.getMainLooper())
    private var choosing = false
    private var wasOn = false
    private var question: GoScreen.Question? = null
    private var detail = false                          // the detail of the question was asked for while driving
    private var said = ""
    private var saidInMode = ""
    private var note = ""                               // why an answer didn't go through
    private var askedMic = false

    // What is on the page now, for [update]; null when this page or this size has no place for it.
    private var built = ""
    private var clock: GoText? = null
    private var next: GoText? = null
    private var last: GoText? = null
    private var song: GoText? = null
    private var play: GoPad? = null
    private var skips: List<GoPad> = emptyList()
    private var talk: GoPad? = null
    private var yes: GoPad? = null
    private var hints = true

    private val modeChanged: () -> Unit = {
        if (GoMode.lastSaid != saidInMode) { saidInMode = GoMode.lastSaid; if (saidInMode.isNotBlank()) said = saidInMode }
        if (wasOn && !GoMode.on) finish() else render()        // ended by voice or from the notification: nothing left to show
        wasOn = GoMode.on
    }
    private val musicChanged: () -> Unit = { update() }
    private val news = object : BroadcastReceiver() {
        override fun onReceive(c: Context, i: Intent) {
            when (i.action) {
                Intent.ACTION_POWER_CONNECTED -> stayOn(true)
                Intent.ACTION_POWER_DISCONNECTED -> stayOn(false)
                else -> update()
            }
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        if (!Prefs(this).usable) { startActivity(Intent(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); finish(); return }
        edgeToEdge()
        root = FrameLayout(this).apply { setBackgroundColor(Color.BLACK); setOnApplyWindowInsetsListener { v, i -> pad(v, i); i } }
        setContentView(root)
        // Opened again from the recent apps after END, the old intent must not start the mode a second time.
        if (savedInstanceState == null && (intent?.flags ?: 0) and Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY == 0) begin(intent)
        wasOn = GoMode.on
        saidInMode = GoMode.lastSaid
        said = saidInMode.ifBlank { if (System.currentTimeMillis() - Hub.lastSaidAt < 10 * 60_000L) Hub.history.lastOrNull { it.speaker == "jarvis" }?.text.orEmpty() else "" }
        question = waiting()
        // Until the page is gone, not only while it can be seen: a question that comes while the map is in front must be here on return.
        GoMode.listeners += modeChanged
        Hub.add(this)
        lapseLater()
        render()
    }

    override fun onNewIntent(intent: Intent) { super.onNewIntent(intent); setIntent(intent); begin(intent); wasOn = GoMode.on; render() }

    private fun begin(i: Intent?) {
        val how = i?.getStringExtra(EXTRA_HOW)?.let { n -> GoHow.entries.firstOrNull { it.name == n } } ?: return
        i.removeExtra(EXTRA_HOW)
        if (!GoMode.on) GoMode.start(this, how)
    }

    override fun onStart() {
        super.onStart()
        if (isFinishing) return
        // Android's own broadcasts only, so nothing has to be said about other apps.
        registerReceiver(news, IntentFilter(Intent.ACTION_TIME_TICK).apply {
            addAction(Intent.ACTION_TIME_CHANGED); addAction(Intent.ACTION_TIMEZONE_CHANGED); addAction(Intent.ACTION_POWER_CONNECTED); addAction(Intent.ACTION_POWER_DISCONNECTED) })
        stayOn((registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0) != 0)
        NowPlaying.listeners += musicChanged; NowPlaying.watch(this, "go", true)
        LiveAudio.add(this)
        question?.let { if (GoScreen.lapsed(it, System.currentTimeMillis())) question = null }
        render(); update()
    }

    override fun onResume() {
        super.onResume()
        if (isFinishing) return
        MainActivity.visible = true                     // Jarvis is on the screen: answers need no notification, and it may open a map
        // The same as opening the app: it listens, unless you told it to stop listening.
        LinkService.start(this, listen = Prefs(this).openMic)
        Hub.nudge(this)
        update()
    }

    override fun onPause() { MainActivity.visible = false; super.onPause() }

    override fun onStop() {
        try { unregisterReceiver(news) } catch (e: IllegalArgumentException) { }
        NowPlaying.listeners -= musicChanged; NowPlaying.watch(this, "go", false)
        LiveAudio.remove(this)
        super.onStop()
    }

    override fun onDestroy() {
        GoMode.listeners -= modeChanged; Hub.remove(this); main.removeCallbacksAndMessages(null)
        super.onDestroy()
    }

    /** Turned, resized or with another text size: the same page again, laid out for it. */
    override fun onConfigurationChanged(newConfig: Configuration) { super.onConfigurationChanged(newConfig); render() }

    /** Back leaves the page and keeps the mode, like the home button. Only END ends it. */
    @Deprecated("Deprecated in Java")
    override fun onBackPressed() { if (choosing && GoMode.on) { choosing = false; render() } else @Suppress("DEPRECATION") super.onBackPressed() }

    // ── the window ───────────────────────────────────────────────────────────

    private fun edgeToEdge() {
        window.setBackgroundDrawable(ColorDrawable(Color.BLACK))
        window.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN)
        window.statusBarColor = Color.TRANSPARENT; window.navigationBarColor = Color.TRANSPARENT
        window.isNavigationBarContrastEnforced = false
        if (Build.VERSION.SDK_INT >= 30) window.setDecorFitsSystemWindows(false)
        else @Suppress("DEPRECATION") { window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION }
    }

    /** Black runs to the edges; nothing to read or press lies under the bars, the camera or the gesture strip. */
    private fun pad(v: View, i: WindowInsets) {
        val m = Hud.dpi(this, 10)
        if (Build.VERSION.SDK_INT >= 30) i.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()).let { v.setPadding(it.left + m, it.top + m, it.right + m, it.bottom + m) }
        else @Suppress("DEPRECATION") { val c = i.displayCutout
            v.setPadding(maxOf(i.systemWindowInsetLeft, c?.safeInsetLeft ?: 0) + m, maxOf(i.systemWindowInsetTop, c?.safeInsetTop ?: 0) + m,
                maxOf(i.systemWindowInsetRight, c?.safeInsetRight ?: 0) + m, maxOf(i.systemWindowInsetBottom, c?.safeInsetBottom ?: 0) + m) }
    }

    /** In a car holder with a charger the page stays; on battery the phone's own timeout decides. */
    private fun stayOn(plugged: Boolean) {
        if (plugged) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON) else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
    }

    // ── what is on it ────────────────────────────────────────────────────────

    /** Builds the page when it is another one than before; otherwise only [update]s it, so a button you are holding stays the same button. */
    private fun render() {
        if (isFinishing) return
        val cf = resources.configuration
        val page = GoScreen.page(GoMode.on, choosing, question != null)
        val look = GoScreen.look(GoMode.how, cf.screenWidthDp, cf.screenHeightDp)
        val key = "$page|$look|${GoMode.how}|${cf.fontScale}|${cf.densityDpi}|${cf.screenWidthDp}x${cf.screenHeightDp}|${if (page == GoScreen.Page.ASK) "$question|$detail" else ""}"
        if (key != built) {
            built = key; hints = look.hints
            clock = null; next = null; last = null; song = null; play = null; skips = emptyList(); talk = null; yes = null
            root.removeAllViews()
            root.addView(when (page) { GoScreen.Page.CHOOSE -> choose(look); GoScreen.Page.ASK -> ask(look, question!!); else -> home(look) }, FrameLayout.LayoutParams(-1, -1))
        }
        update()
    }

    private fun home(look: GoScreen.Look): View {
        val top = row(pad(GoMode.how.word.uppercase(), Hud.ICE, "You are ${GoMode.how.word}. Change") { choosing = true; render() }.apply { glyph = GoPad.MORE; labelMax = 34f } to 1f,
            end() to 0f)
        clock = GoText(this, 190f, 40f, 1, Hud.TEXT, Hud.light)
        next = GoText(this, 34f, 18f, 2, Hud.AMBER_SOFT)
        if (look.said) last = GoText(this, 32f, 20f, 6, Hud.TEXT).apply { gravity = Gravity.CENTER_VERTICAL }
        if (look.song) song = GoText(this, 22f, 16f, 1, Hud.SOFT)
        val b = GoPad(this, Hud.CYAN).also { talk = it }
        b.labelMax = 84f; b.setOnClickListener { press() }
        val music = if (look.music == 0) null else {
            val before = icon(GoPad.BEFORE) { skip("previous") }; val after = icon(GoPad.AFTER) { skip("next") }
            play = icon(GoPad.PLAY) { toggle() }
            skips = listOf(before, after)
            row(before to 1f, play!! to 1.3f, after to 1f)
        }
        val words = col().apply {
            addView(top, line(TOP))
            if (look.clock) addView(clock, share(if (look.wide) 1.5f else 1.6f)) else clock = null
            addView(next, share(0.75f))
            last?.let { addView(it, share(if (look.wide) 1.3f else 1.7f)) }
            song?.let { addView(it, share(0.4f)) }
        }
        val buttons = col().apply {
            music?.let { addView(it, line(look.music)) }
            addView(b, share(1f))
        }
        return halves(look, words, buttons, if (look.said) 1.35f else 1.05f, if (look.hints) 1f else 1.35f)
    }

    /** Four large choices rather than one that steps through them: on the way from walking to driving it would pass running. */
    private fun choose(look: GoScreen.Look): View {
        val on = GoMode.on
        val top = row(GoText(this, 34f, 18f, 2, Hud.ICE).apply { set("How are you moving?"); isAccessibilityHeading = true } to 1f,
            pad(if (on) "BACK" else "CLOSE", Hud.SOFT) { if (on) { choosing = false; render() } else finish() }.apply { labelMax = 22f } to 0f)
        val all = GoHow.entries.map { how ->
            pad(how.word.uppercase(), if (on && how == GoMode.how) Hud.GREEN else Hud.CYAN, if (on && how == GoMode.how) "${how.word}, now" else how.word) {
                choosing = false
                if (!GoMode.on) GoMode.start(this, how) else if (how != GoMode.how) GoMode.change(this, how)
                wasOn = GoMode.on
                render()
            }.apply { labelMax = 60f }
        }
        return col().apply {
            addView(top, line(TOP))
            if (look.wide) all.chunked(2).forEach { (a, b) -> addView(row(a to 1f, b to 1f), share(1f)) } else all.forEach { addView(it, share(1f)) }
        }
    }

    /**
     * YES has to be held, so that a bump or a pocket never sends anything, and it lies where TALK was: a second tap on that
     * does nothing. NO is one tap, as it does no harm. Your own voice can answer as well.
     */
    private fun ask(look: GoScreen.Look, q: GoScreen.Question): View {
        val shown = SystemClock.uptimeMillis()
        val driving = GoMode.on && GoMode.how == GoHow.DRIVE
        val title = GoText(this, 56f, 22f, 4, Hud.AMBER_SOFT).apply { set(q.title); isAccessibilityHeading = true }
        val hidden = driving && !detail && q.detail.isNotBlank()
        val words = col().apply {
            addView(GoText(this@GoActivity, 22f, 14f, 1, Hud.AMBER).apply { set("JARVIS ASKS") }, share(0.3f))
            addView(title, share(1.3f))
            if (hidden) addView(pad("SHOW DETAILS", Hud.AMBER) { detail = true; render() }.apply { labelMax = 24f }, line(TOP))
            else if (q.detail.isNotBlank()) addView(GoText(this@GoActivity, 34f, 18f, 9, Hud.TEXT).apply { set(q.detail) }, share(1.6f))
        }
        val no = pad("NO", Hud.SOFT, "No, don't: ${q.title}") { if (!GoScreen.tooSoon(shown, SystemClock.uptimeMillis())) answer(q, false) }.apply { labelMax = 64f }
        val ok = GoPad(this, Hud.AMBER).also { yes = it }.apply {
            label = "HOLD FOR YES"; labelMax = 60f; contentDescription = "Yes: ${q.title}. Press and hold"
            ready = { !GoScreen.tooSoon(shown, SystemClock.uptimeMillis()) }
            onHeld = { answer(q, true) }
        }
        val buttons = col().apply { addView(no, share(1f)); addView(ok, share(1.5f)) }
        val page = halves(look, words, buttons, 1f, 1f)
        page.accessibilityPaneTitle = "Jarvis asks"
        root.announceForAccessibility("Jarvis asks: ${q.title}. ${if (hidden) "" else q.detail}")
        return page
    }

    /** What changes without the page becoming another one. */
    private fun update() {
        if (isFinishing) return
        clock?.let { val t = LocalTime.now(); it.set("%02d:%02d".format(t.hour, t.minute)) }
        next?.let { v ->
            val words = GoScreen.next(GoMode.leaveLine, if (GoMode.leaveLine.isBlank()) NextUp.current(this) { runOnUiThread { update() } } else emptyList())
            v.set(words); v.contentDescription = GoScreen.aloud(words)
        }
        last?.set(GoScreen.brief(said))
        val t = NowPlaying.current
        song?.set(t?.words() ?: "Nothing playing")
        play?.let { it.glyph = if (t?.playing == true) GoPad.PAUSE else GoPad.PLAY; it.contentDescription = if (t == null) "Play" else (if (t.playing) "Pause " else "Play ") + t.words() }
        skips.forEachIndexed { i, b -> b.isEnabled = t != null; b.contentDescription = if (i == 0) "Previous" else "Next" }
        talk?.let { b ->
            val s = speech()
            b.label = s.label; b.sub = s.line; b.lit = s.label == "LISTENING"
            b.accent = if (s.warn || s.act == GoScreen.Act.CUT) Hud.AMBER else Hud.CYAN
            b.contentDescription = listOf(s.label.lowercase().replaceFirstChar { it.uppercase() }, s.line).filter { it.isNotEmpty() }.joinToString(". ")
        }
        yes?.sub = note.ifEmpty { if (LiveAudio.running && !LiveAudio.muted) "or say “confirm”" else "" }
    }

    private fun speech(): GoScreen.Talk = GoScreen.talk(mayHear(), LiveAudio.running, LiveAudio.muted, LiveAudio.state,
        LiveAudio.wakeMode && (LiveAudio.wakeAvailable || LiveAudio.solo) && !LiveAudio.awake, LiveAudio.wakeAvailable, hints)

    // ── the buttons ──────────────────────────────────────────────────────────

    private fun end() = pad("END", Hud.SOFT, "End on the move") { GoMode.stop(this); finish() }.apply { labelMax = 26f }

    private fun press() {
        when (speech().act) {
            GoScreen.Act.ALLOW -> allow()
            GoScreen.Act.START -> { Prefs(this).openMic = true; LiveAudio.muted = false; LinkService.start(this, listen = true) }   // asked for just now, also after "Stop listening"
            GoScreen.Act.CUT -> LiveAudio.interruptNow()
            GoScreen.Act.WAKE -> LiveAudio.wakeNow()
        }
        update()
    }

    private fun mayHear() = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    /** Android's own question, or the app's page once Android has stopped asking. [onResume] starts listening afterwards. */
    private fun allow() {
        Prefs(this).openMic = true
        if (!askedMic || shouldShowRequestPermissionRationale(Manifest.permission.RECORD_AUDIO)) { askedMic = true; requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), 1) }
        else try { startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.parse("package:$packageName"))) } catch (e: Exception) { }
    }

    private fun skip(key: String) { NowPlaying.current?.let { NowPlaying.press(this, it, key) } }
    /** With nothing known to be playing this still wakes the player used last. */
    private fun toggle() { Quick.run(this, "local:music", "on the move") }

    // ── questions ────────────────────────────────────────────────────────────

    /** One that was already waiting when the page opened: the phone's own, or the PC's, which only its notification still knows. */
    private fun waiting(): GoScreen.Question? {
        Solo.approvals.waiting()?.let { return GoScreen.Question(it.title, it.detail, it.at) }
        if (!Hub.connected) return null
        val n = try { getSystemService(NotificationManager::class.java)?.activeNotifications?.firstOrNull { it.notification.channelId == "confirm" } } catch (e: Exception) { null } ?: return null
        val x = n.notification.extras
        val title = x.getCharSequence("android.text")?.toString().orEmpty().ifEmpty { return null }
        return GoScreen.Question(title, x.getCharSequence("android.bigText")?.toString().orEmpty().removePrefix(title).trim(), n.postTime).takeUnless { GoScreen.lapsed(it, System.currentTimeMillis()) }
    }

    /** The same way as everywhere in the app. The next question, if there is one, comes in by itself as a new card. */
    private fun answer(q: GoScreen.Question, accepted: Boolean) {
        if (question != q) return
        if (Solo.approvals.waiting()?.title != q.title && !Hub.connected) {           // the PC's, and it can't hear: don't pretend
            note = "Your PC is away: try again"; yes?.reset(); update(); return
        }
        Hub.confirm(q.title, accepted)
        ConfirmNote.clear(this)
        put(null)
    }

    private fun put(q: GoScreen.Question?) {
        if (q == question) return
        question = q; detail = false; note = ""
        lapseLater()
        render()
    }

    /** A PC that went away never takes its question back. */
    private fun lapseLater() {
        val q = question ?: return
        main.postDelayed({ if (question == q) put(null) }, (q.at + Approvals.TIMEOUT_MS + 1000 - System.currentTimeMillis()).coerceAtLeast(0))
    }

    // ── news ─────────────────────────────────────────────────────────────────

    override fun onEvent(event: Protocol.Event) {
        when (event) {
            is Protocol.Event.Said -> if (event.speaker == "jarvis") { said = event.text; update() }
            is Protocol.Event.Card -> if (event.kind == "confirm" || event.kind == "confirm_done") put(GoScreen.asked(question, event.kind, event.title, event.text, System.currentTimeMillis()))
                else { said = listOf(event.title, event.text).filter { it.isNotBlank() }.joinToString(": "); update() }
            is Protocol.Event.Wake -> update()
            else -> Unit
        }
    }

    override fun onConnection(connected: Boolean, detail: String) { if (connected) note = ""; if (built.isNotEmpty()) update() }

    private var heard: GoScreen.Talk? = null
    /** Comes up to 25 times a second with the loudness, which isn't shown here. */
    override fun onState(state: LiveAudio.State, level: Float) { val s = speech(); if (s != heard) { heard = s; update() } }

    // ── small pieces ─────────────────────────────────────────────────────────

    private fun pad(label: String, accent: Int, about: String = label.lowercase(), act: () -> Unit) = GoPad(this, accent).apply { this.label = label; contentDescription = about; setOnClickListener { act() } }
    private fun icon(glyph: Int, act: () -> Unit) = GoPad(this, Hud.CYAN).apply { this.glyph = glyph; setOnClickListener { act() } }
    private fun col() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    private fun gap() = Hud.dpi(this, 10)
    private fun line(dp: Int) = LinearLayout.LayoutParams(-1, Hud.dpi(this, dp)).apply { bottomMargin = gap() }
    private fun share(weight: Float) = LinearLayout.LayoutParams(-1, 0, weight).apply { bottomMargin = gap() }

    /** Side by side; a weight of 0 is as wide as END. */
    private fun row(vararg of: Pair<View, Float>) = LinearLayout(this).apply {
        of.forEachIndexed { i, (v, w) -> addView(v, LinearLayout.LayoutParams(if (w > 0) 0 else Hud.dpi(context, 100), -1, w).apply { if (i > 0) marginStart = gap() }) }
    }

    /** Words over buttons, or words left and buttons right. The last thing in each half needs no gap under it. */
    private fun halves(look: GoScreen.Look, words: LinearLayout, buttons: LinearLayout, w: Float, b: Float) = LinearLayout(this).apply {
        orientation = if (look.wide) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        (buttons.getChildAt(buttons.childCount - 1).layoutParams as LinearLayout.LayoutParams).bottomMargin = 0
        if (look.wide) { addView(words, LinearLayout.LayoutParams(0, -1, 1f).apply { marginEnd = gap() }); addView(buttons, LinearLayout.LayoutParams(0, -1, 1f)) }
        else { addView(words, LinearLayout.LayoutParams(-1, 0, w)); addView(buttons, LinearLayout.LayoutParams(-1, 0, b)) }
    }

    companion object {
        private const val EXTRA_HOW = "how"
        private const val TOP = 76

        fun intent(c: Context): Intent = Intent(c, GoActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        /** [start]: begin the mode this way when it isn't on yet. One that is on stays as it is. */
        fun pending(c: Context, code: Int, start: GoHow? = null): PendingIntent = PendingIntent.getActivity(c, 5300 + code,
            intent(c).apply { start?.let { putExtra(EXTRA_HOW, it.name) } }, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }
}

/**
 * Words as large as their place allows. Android's own auto-size breaks a long word in two to win a size, and cuts a line in
 * half when even the smallest doesn't fit; this does neither. [max] and [min] in dp, both following the phone's text size.
 */
class GoText(context: Context, private val max: Float, private val min: Float, private val lines: Int, color: Int, face: android.graphics.Typeface = Hud.regular) : TextView(context) {
    init { setTextColor(color); typeface = face; includeFontPadding = false; gravity = Gravity.CENTER_VERTICAL; ellipsize = TextUtils.TruncateAt.END }

    fun set(s: String) { if (text.toString() != s) text = s }

    override fun onMeasure(widthSpec: Int, heightSpec: Int) {
        val w = MeasureSpec.getSize(widthSpec) - paddingLeft - paddingRight; val h = MeasureSpec.getSize(heightSpec) - paddingTop - paddingBottom
        if (w > 0 && h > 0 && text.isNotEmpty()) {
            val scale = Access.scale(context).coerceIn(1f, 2f)
            val (size, n) = GoFit.fit(text.toString(), TextPaint(paint), w, h, lines, Hud.dp(context, max * scale), Hud.dp(context, min))
            if (textSize != size) setTextSize(android.util.TypedValue.COMPLEX_UNIT_PX, size)
            if (maxLines != n) maxLines = n
        }
        super.onMeasure(widthSpec, heightSpec)
    }
}

internal object GoFit {
    fun layout(text: String, p: TextPaint, w: Int, centre: Boolean = false, lines: Int = Int.MAX_VALUE): StaticLayout = StaticLayout.Builder.obtain(text, 0, text.length, p, w).setIncludePad(false)
        .setAlignment(if (centre) Layout.Alignment.ALIGN_CENTER else Layout.Alignment.ALIGN_NORMAL).setMaxLines(lines).setEllipsize(TextUtils.TruncateAt.END).build()

    /** The largest size at which all of [text] fits without breaking a word, or [min]; and how many whole lines there is room for. */
    fun fit(text: String, p: TextPaint, w: Int, h: Int, lines: Int, max: Float, min: Float): Pair<Float, Int> {
        val words = text.split(' ', '\n')
        fun fits(s: Float): Boolean {
            p.textSize = s
            if (words.any { p.measureText(it) > w }) return false
            val l = layout(text, p, w)
            return l.lineCount <= lines && l.height <= h
        }
        var lo = min; var hi = max
        if (fits(hi)) lo = hi else while (hi - lo > 1f) { val mid = (lo + hi) / 2; if (fits(mid)) lo = mid else hi = mid }
        p.textSize = lo
        return lo to (h / layout("X", p, w).height).coerceIn(1, lines)
    }
}

/**
 * One large button in the HUD's angled outline: a word with a line under it, or a drawn sign. Hardly lit, because a bright
 * slab blinds at night and costs battery. With [onHeld] set a tap does nothing: it fills while you hold it and acts when full.
 */
class GoPad(context: Context, accent: Int) : View(context) {
    var accent = accent; set(v) { if (field != v) { field = v; invalidate() } }
    var label = ""; set(v) { if (field != v) { field = v; invalidate() } }
    var sub = ""; set(v) { if (field != v) { field = v; invalidate() } }
    var glyph = 0; set(v) { if (field != v) { field = v; invalidate() } }
    var lit = false; set(v) { if (field != v) { field = v; invalidate() } }
    /** The largest the word gets, in dp. */
    var labelMax = 48f
    var ready: () -> Boolean = { true }
    var onHeld: (() -> Unit)? = null
        set(v) { field = v; isLongClickable = v != null; setOnLongClickListener { fire(); true } }

    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val ink = TextPaint(Paint.ANTI_ALIAS_FLAG)
    private val path = Path()
    private val r = RectF()
    private var downAt = 0L
    private var fired = false

    init { isClickable = true; isFocusable = true; minimumHeight = Hud.dpi(context, 72); minimumWidth = Hud.dpi(context, 72) }

    /** It can be held again. */
    fun reset() { fired = false; downAt = 0L; removeCallbacks(full); invalidate() }

    private fun fire() { if (fired) return; fired = true; performHapticFeedback(HapticFeedbackConstants.LONG_PRESS); invalidate(); onHeld?.invoke() }
    // By the clock, not by an animator: with animations switched off in Android an animator is done at once, and a tap would do.
    private val full = Runnable { if (downAt > 0) fire() }

    override fun onTouchEvent(e: MotionEvent): Boolean {
        if (onHeld == null) return super.onTouchEvent(e)
        when (e.actionMasked) {
            MotionEvent.ACTION_DOWN -> if (!fired && ready()) { downAt = SystemClock.uptimeMillis(); isPressed = true; performHapticFeedback(HapticFeedbackConstants.CONTEXT_CLICK); postDelayed(full, HOLD_MS); invalidate() }
            MotionEvent.ACTION_MOVE -> if (downAt > 0 && !(e.x >= 0 && e.x <= width && e.y >= 0 && e.y <= height)) letGo()
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> letGo()
        }
        return true
    }

    private fun letGo() { downAt = 0L; isPressed = false; removeCallbacks(full); invalidate() }
    override fun onDetachedFromWindow() { removeCallbacks(full); downAt = 0L; super.onDetachedFromWindow() }
    override fun drawableStateChanged() { super.drawableStateChanged(); invalidate() }
    override fun getAccessibilityClassName(): CharSequence = "android.widget.Button"
    override fun onInitializeAccessibilityNodeInfo(info: AccessibilityNodeInfo) {
        super.onInitializeAccessibilityNodeInfo(info)
        if (onHeld != null) info.addAction(AccessibilityNodeInfo.AccessibilityAction(AccessibilityNodeInfo.ACTION_LONG_CLICK, "confirm"))
    }

    override fun onDraw(c: Canvas) {
        val d = Hud.dp(context, 1f)
        r.set(d, d, width - d, height - d)
        Hud.chamfer(path, r, d * 14)
        val col = if (isEnabled) accent else Hud.alpha(accent, 0.35f)
        p.style = Paint.Style.FILL; p.color = Hud.alpha(accent, if (isPressed && onHeld == null) 0.34f else if (lit) 0.2f else 0.09f); c.drawPath(path, p)
        if (downAt > 0 || fired) {
            val k = if (fired) 1f else ((SystemClock.uptimeMillis() - downAt) / HOLD_MS.toFloat()).coerceIn(0f, 1f)
            p.color = Hud.alpha(if (fired) Hud.GREEN else accent, 0.45f)
            c.save(); c.clipPath(path); c.drawRect(0f, 0f, width * k, height.toFloat(), p); c.restore()
            if (!fired) postInvalidateOnAnimation()                       // only while a finger is on it
        }
        p.style = Paint.Style.STROKE; p.strokeWidth = d * 2; p.color = Hud.alpha(accent, if (isEnabled) 0.85f else 0.25f); c.drawPath(path, p)
        if (label.isEmpty()) { sign(c, width / 2f, height / 2f, minOf(width, height) * 0.24f, col); return }

        val more = if (glyph == MORE) d * 34 else 0f                      // the arrow that says "there is more behind this"
        val w = (width - d * 24 - more).toInt(); val h = height - d * 16
        if (w <= 0 || h <= 0) return
        val scale = Access.scale(context).coerceIn(1f, 2f)
        val words = ink.apply { typeface = Hud.regular; letterSpacing = 0.04f; color = if (isEnabled) Hud.mix(accent, Hud.TEXT, 0.35f) else col }
        // The word comes first; the line under it gets what is left, and is dropped when that is nothing readable.
        val (size, _) = GoFit.fit(label, words, w, (if (sub.isEmpty()) h else h * 0.62f).toInt(), if (' ' in label) 2 else 1, d * labelMax * scale, d * 12)
        words.textSize = size
        val a = GoFit.layout(label, words, w, centre = true)
        val under = if (sub.isEmpty() || h - a.height < d * 26) null else TextPaint(words).let { q ->
            q.letterSpacing = 0f; q.color = Hud.mix(accent, Hud.TEXT, 0.55f)
            val (s, n) = GoFit.fit(sub, q, w, (h - a.height - d * 6).toInt(), 3, d * 22 * scale, d * 13)
            q.textSize = s; GoFit.layout(sub, q, w, centre = true, lines = n)
        }
        var y = (height - a.height - (under?.let { it.height + d * 6 } ?: 0f)) / 2
        c.save(); c.translate(d * 12, y); a.draw(c); c.restore()
        y += a.height + d * 6
        under?.let { c.save(); c.translate(d * 12, y); it.draw(c); c.restore() }
        if (more > 0) sign(c, width - d * 28, height / 2f, d * 8, col)
    }

    /** Drawn, not written: the signs for music look the same in every font and at every size. */
    private fun sign(c: Canvas, x: Float, y: Float, s: Float, color: Int) {
        p.style = Paint.Style.FILL; p.color = color
        fun tri(left: Float, right: Float) { path.reset(); path.moveTo(left, y - s); path.lineTo(left, y + s); path.lineTo(right, y); path.close(); c.drawPath(path, p) }
        when (glyph) {
            PLAY -> tri(x - s * 0.75f, x + s)
            PAUSE -> { c.drawRect(x - s * 0.8f, y - s, x - s * 0.2f, y + s, p); c.drawRect(x + s * 0.2f, y - s, x + s * 0.8f, y + s, p) }
            BEFORE -> { tri(x + s * 0.9f, x - s * 0.6f); c.drawRect(x - s * 0.95f, y - s, x - s * 0.65f, y + s, p) }
            AFTER -> { tri(x - s * 0.9f, x + s * 0.6f); c.drawRect(x + s * 0.65f, y - s, x + s * 0.95f, y + s, p) }
            MORE -> { path.reset(); path.moveTo(x - s, y - s * 0.5f); path.lineTo(x + s, y - s * 0.5f); path.lineTo(x, y + s * 0.6f); path.close(); c.drawPath(path, p) }
        }
    }

    companion object {
        /** As long as the ring elsewhere in the app ([HoldButton]). */
        const val HOLD_MS = 1100L
        const val PLAY = 1
        const val PAUSE = 2
        const val BEFORE = 3
        const val AFTER = 4
        const val MORE = 5
    }
}
