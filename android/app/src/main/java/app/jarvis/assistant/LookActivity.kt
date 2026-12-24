package app.jarvis.assistant

import android.Manifest
import android.annotation.SuppressLint
import android.app.Activity
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.Settings
import android.view.Gravity
import android.view.OrientationEventListener
import android.view.ScaleGestureDetector
import android.view.TextureView
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView

/**
 * LOOK: the camera with Jarvis looking along. You point it and talk, or press a button; the answer stands over the picture.
 *
 * The camera runs only while this page is on the screen, and says so. It goes off when you leave, when the screen goes off and
 * after three minutes in which nobody said or touched anything. Pictures are taken only when you speak or ask ([Looking]).
 */
class LookActivity : Activity(), Hub.Listener, LiveAudio.Listener, Looking.Eye {
    private lateinit var root: FrameLayout
    private lateinit var state: GoText
    private lateinit var promise: GoText
    private lateinit var view: TextureView
    private lateinit var curtain: View                  // the camera's last picture stays in the view: not to be seen once it is off
    private lateinit var answer: TextView
    private lateinit var answerBox: ScrollView
    private lateinit var trouble: GoPad
    private lateinit var buttons: LinearLayout
    private var talk: GoPad? = null
    private var lamp: GoPad? = null
    private var keep: GoPad? = null
    private var yes: GoPad? = null

    private val main = Handler(Looper.getMainLooper())
    private var camera: PhoneCamera? = null
    private var question: GoScreen.Question? = null
    private var usedAt = 0L
    private var askedCamera = false
    private var askedMic = false
    private var turned: OrientationEventListener? = null
    private var held = 0

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Hud.load(this)
        askedCamera = savedInstanceState?.getBoolean("asked") == true
        window.setBackgroundDrawable(ColorDrawable(Color.BLACK))
        window.statusBarColor = Color.TRANSPARENT; window.navigationBarColor = Color.TRANSPARENT
        if (Build.VERSION.SDK_INT >= 30) window.setDecorFitsSystemWindows(false)
        else @Suppress("DEPRECATION") { window.decorView.systemUiVisibility = View.SYSTEM_UI_FLAG_LAYOUT_STABLE or View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN or View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION }
        if (Build.VERSION.SDK_INT >= 33) setRecentsScreenshotEnabled(false)        // Android would keep the last picture for its list of apps
        setContentView(build())
        turned = object : OrientationEventListener(this) {
            override fun onOrientationChanged(degrees: Int) { held = LookRules.turn(degrees, held); camera?.held = held }
        }
    }

    override fun onSaveInstanceState(out: Bundle) { super.onSaveInstanceState(out); out.putBoolean("asked", askedCamera) }

    override fun onStart() {
        super.onStart()
        usedAt = SystemClock.uptimeMillis()
        Hub.add(this); LiveAudio.add(this)
        turned?.let { if (it.canDetectOrientation()) it.enable() }
        put(waiting())
        begin()
        main.postDelayed(idle, 15_000)
    }

    override fun onResume() {
        super.onResume()
        MainActivity.visible = true                     // Jarvis is on the screen: answers need no notification, and it may open the contacts
        if (Prefs(this).usable) LinkService.start(this, listen = Prefs(this).openMic)
        update()
    }

    override fun onPause() { MainActivity.visible = false; super.onPause() }

    override fun onStop() {
        off()
        turned?.disable()
        Hub.remove(this); LiveAudio.remove(this)
        main.removeCallbacksAndMessages(null)
        super.onStop()
    }

    override fun onUserInteraction() { usedAt = SystemClock.uptimeMillis() }

    private val idle = object : Runnable {
        override fun run() {
            if (camera != null && question == null && LiveAudio.state != LiveAudio.State.SPEAKING && SystemClock.uptimeMillis() - usedAt > LookRules.IDLE_MS) {
                off(); stuck("The camera went off, nobody was using it. Tap to go on") { begin() }
            }
            main.postDelayed(this, 15_000)
        }
    }

    // ── the camera ───────────────────────────────────────────────────────────

    private fun begin() {
        if (camera != null || isFinishing) return
        usedAt = SystemClock.uptimeMillis()
        when {
            !Prefs(this).hasKey -> stuck(LookRules.NO_KEY) { startActivity(Intent(this, MainActivity::class.java)); finish() }
            checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED -> {
                stuck("Tap to allow the camera") { allow(Manifest.permission.CAMERA, askedCamera); askedCamera = true }
                if (!askedCamera) { askedCamera = true; requestPermissions(arrayOf(Manifest.permission.CAMERA), CAMERA) }
            }
            else -> {
                trouble.visibility = View.GONE
                camera = PhoneCamera(applicationContext, view, onLive = { seen() }, onTrouble = { why -> off(); stuck("$why. Tap to try again") { begin() } }).also { it.held = held }
                Looking.opened(this)
                window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                update()
            }
        }
    }

    private fun off() {
        val c = camera ?: return
        camera = null; c.shut()
        Looking.closed(this)
        window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        update()
    }

    /** The first picture is there: you opened this to talk, so no "Hey Jarvis" is needed, unless you had told it not to listen. */
    private fun seen() {
        update()
        root.announceForAccessibility("The camera is on")
        if (!Prefs(this).openMic || LiveAudio.muted || SoloVoice.talking) return
        // Coming from the PC the microphone takes a moment to move over here.
        if (LiveAudio.running && LiveAudio.solo) LiveAudio.wakeNow() else LiveAudio.wakeSoon(WAKE_WITHIN_MS)
    }

    private fun stuck(why: String, act: () -> Unit) {
        trouble.label = why; trouble.contentDescription = why; trouble.visibility = View.VISIBLE
        trouble.setOnClickListener { act() }
        update()
    }

    override fun onRequestPermissionsResult(code: Int, permissions: Array<out String>, results: IntArray) {
        super.onRequestPermissionsResult(code, permissions, results)
        if (code == CAMERA && results.firstOrNull() == PackageManager.PERMISSION_GRANTED) begin()
    }

    /** Android's own question, or the app's page once Android has stopped asking. */
    private fun allow(what: String, before: Boolean) {
        if (!before || shouldShowRequestPermissionRationale(what)) requestPermissions(arrayOf(what), if (what == Manifest.permission.CAMERA) CAMERA else MIC)
        else try { startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName"))) } catch (e: Exception) { }
    }

    override fun picture(side: Int, got: (ByteArray?) -> Unit) { camera?.picture(side, got) ?: got(null) }
    override fun light(on: Boolean): Boolean = (camera?.light(on) == true).also { runOnUiThread { update() } }
    override fun close() { runOnUiThread { off(); finish() } }

    // ── the page ─────────────────────────────────────────────────────────────

    @SuppressLint("ClickableViewAccessibility")             // two fingers zoom; everything that can be pressed is a button
    private fun build(): View {
        state = GoText(this, 28f, 16f, 1, Hud.AMBER)
        promise = GoText(this, 14f, 11f, 2, Hud.SOFT)
        val sign = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; addView(state, LinearLayout.LayoutParams(-1, 0, 1.2f)); addView(promise, LinearLayout.LayoutParams(-1, 0, 1f)) }
        view = TextureView(this).apply { contentDescription = "What the camera sees" }
        val pinch = ScaleGestureDetector(this, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
            override fun onScale(d: ScaleGestureDetector): Boolean { camera?.zoomBy(d.scaleFactor); return true }
        })
        view.setOnTouchListener { _, e -> pinch.onTouchEvent(e); true }
        answer = Hud.text(this, "", 19f, Hud.TEXT).apply { setPadding(gap(), gap(), gap(), gap()); accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE }
        answerBox = ScrollView(this).apply { setBackgroundColor(Color.argb(190, 0, 0, 0)); addView(answer); visibility = View.GONE }
        curtain = View(this).apply { setBackgroundColor(Color.BLACK); importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO }
        trouble = GoPad(this, Hud.AMBER).apply { labelMax = 26f; visibility = View.GONE }
        buttons = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        val page = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(row(sign to 1f, pad("CLOSE", Hud.SOFT, "Close the camera") { off(); finish() }.apply { labelMax = 22f } to 0f), line(60))
            addView(LookFrame(this@LookActivity, view, curtain, answerBox, trouble), LinearLayout.LayoutParams(-1, 0, 1f).apply { bottomMargin = gap() })
            addView(buttons, LinearLayout.LayoutParams(-1, -2))
        }
        root = FrameLayout(this).apply {
            setBackgroundColor(Color.BLACK); addView(page, FrameLayout.LayoutParams(-1, -1))
            setOnApplyWindowInsetsListener { v, i -> inset(v, i); i }
        }
        fill()
        return root
    }

    private fun inset(v: View, i: WindowInsets) {
        val m = Hud.dpi(this, 8)
        if (Build.VERSION.SDK_INT >= 30) i.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout()).let { v.setPadding(it.left + m, it.top + m, it.right + m, it.bottom + m) }
        else @Suppress("DEPRECATION") v.setPadding(i.systemWindowInsetLeft + m, i.systemWindowInsetTop + m, i.systemWindowInsetRight + m, i.systemWindowInsetBottom + m)
    }

    /** The buttons, or in their place the question that waits for your yes, with the picture still above it. */
    private fun fill() {
        buttons.removeAllViews(); talk = null; lamp = null; keep = null; yes = null
        val q = question
        if (q != null) {
            val shown = SystemClock.uptimeMillis()
            fun soon() = GoScreen.tooSoon(shown, SystemClock.uptimeMillis())
            buttons.addView(GoText(this, 28f, 16f, 3, Hud.AMBER_SOFT).apply { set(q.title); isAccessibilityHeading = true }, line(68))
            if (q.detail.isNotBlank()) buttons.addView(ScrollView(this).apply { addView(Hud.text(this@LookActivity, q.detail, 17f, Hud.TEXT)) }, line(72))
            yes = GoPad(this, Hud.AMBER).apply {
                label = "HOLD FOR YES"; labelMax = 30f; contentDescription = "Yes: ${q.title}. Press and hold"
                ready = { !soon() }; onHeld = { reply(q, true) }
            }
            buttons.addView(row(pad("NO", Hud.SOFT, "No, don't: ${q.title}") { if (!soon()) reply(q, false) }.apply { labelMax = 34f } to 1f, yes!! to 2f), line(84, last = true))
            root.announceForAccessibility("Jarvis asks: ${q.title}. ${q.detail}")
        } else {
            buttons.addView(row(pad("WHAT'S THIS?", Hud.CYAN) { ask(WHAT) }.apply { labelMax = 24f } to 1f, pad("READ IT", Hud.CYAN) { ask(READ) }.apply { labelMax = 24f } to 1f), line(72))
            talk = GoPad(this, Hud.CYAN).apply { labelMax = 30f; setOnClickListener { press() } }
            lamp = pad("LIGHT", Hud.SOFT) { camera?.let { it.light(!it.lit) }; update() }.apply { labelMax = 20f }
            keep = pad("KEEP", Hud.SOFT, "Keep this picture in the gallery") { save() }.apply { labelMax = 20f }
            buttons.addView(row(talk!! to 2f, lamp!! to 1f, keep!! to 1f), line(84, last = true))
        }
        update()
    }

    private fun update() {
        if (isFinishing || !::root.isInitialized) return
        val c = camera
        curtain.visibility = if (c?.live == true) View.GONE else View.VISIBLE
        state.set(if (c == null) "CAMERA OFF" else "● CAMERA ON")
        promise.set(if (c == null) "" else "Pictures go to Gemini only while you talk or ask")
        state.setTextColor(if (c == null) Hud.SOFT else Hud.AMBER)
        for (i in 0 until buttons.childCount) if (question == null) (buttons.getChildAt(i) as? LinearLayout)?.let { r -> for (n in 0 until r.childCount) r.getChildAt(n).isEnabled = c?.live == true }
        talk?.let { b ->
            val s = speech()
            b.isEnabled = true
            b.label = s.label; b.sub = s.line; b.lit = s.label == "LISTENING"
            b.accent = if (s.warn || s.act == GoScreen.Act.CUT) Hud.AMBER else Hud.CYAN
            b.contentDescription = listOf(s.label.lowercase().replaceFirstChar { it.uppercase() }, s.line).filter { it.isNotEmpty() }.joinToString(". ")
        }
        lamp?.let { b -> b.isEnabled = c?.live == true && c.hasLight; b.lit = c?.lit == true; b.contentDescription = if (b.lit) "Light off" else "Light on" }
        yes?.sub = if (LiveAudio.running && !LiveAudio.muted) "or say “confirm”" else ""
    }

    private fun tell(text: String) {
        if (answer.text.toString() != text) { answer.text = text; answerBox.scrollTo(0, 0) }
        answerBox.visibility = if (text.isBlank()) View.GONE else View.VISIBLE
    }

    // ── talking and asking ───────────────────────────────────────────────────

    private fun mayHear() = checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun speech(): GoScreen.Talk = GoScreen.talk(mayHear(), LiveAudio.running, LiveAudio.muted, LiveAudio.state,
        LiveAudio.wakeMode && (LiveAudio.wakeAvailable || LiveAudio.solo) && !LiveAudio.awake, LiveAudio.wakeAvailable)

    private fun press() {
        when (speech().act) {
            GoScreen.Act.ALLOW -> { Prefs(this).openMic = true; allow(Manifest.permission.RECORD_AUDIO, askedMic); askedMic = true }
            GoScreen.Act.START -> { Prefs(this).openMic = true; LiveAudio.muted = false; LiveAudio.wakeSoon(WAKE_WITHIN_MS); LinkService.start(this, listen = true) }
            GoScreen.Act.CUT -> LiveAudio.interruptNow()
            GoScreen.Act.WAKE -> LiveAudio.wakeNow()
        }
        update()
    }

    /** Without a word said. While Jarvis is listening the answer is spoken, otherwise only written. */
    private fun ask(words: String) {
        tell("Looking…")
        if (LiveAudio.running && LiveAudio.solo && !LiveAudio.muted && !SoloVoice.talking) LiveAudio.wakeNow()
        Solo.send(this, words)
    }

    private fun save() {
        val c = applicationContext
        Solo.background { val r = Looking.run(c, org.json.JSONObject().put("action", "keep")); runOnUiThread { tell(r.optString("text")) } }
    }

    // ── questions ────────────────────────────────────────────────────────────

    private fun waiting() = GoScreen.asked(question, Hub.questions(), Solo.approvals.waiting()?.at ?: System.currentTimeMillis())

    private fun reply(q: GoScreen.Question, accepted: Boolean) {
        if (question != q) return
        if (!q.card.own && !Hub.connected) { yes?.reset(); yes?.sub = "Your PC is away: try again"; return }
        put(null)
        Hub.confirm(q.card, accepted)
    }

    private fun put(q: GoScreen.Question?) {
        if (q == question) return
        question = q
        q?.let { main.postDelayed({ if (question == it) put(null) }, (it.at + Approvals.TIMEOUT_MS + 1000 - System.currentTimeMillis()).coerceAtLeast(0)) }
        fill()
    }

    override fun onEvent(event: Protocol.Event) {
        when (event) {
            is Protocol.Event.Said -> { usedAt = SystemClock.uptimeMillis(); if (event.speaker == "jarvis") tell(event.text) }
            is Protocol.Event.Card -> if (event.asks) put(waiting()) else { put(waiting()); listOf(event.title, event.text).filter { it.isNotBlank() }.takeIf { event.kind == "notice" }?.let { tell(it.joinToString(": ")) } }
            is Protocol.Event.Wake -> update()
            else -> Unit
        }
    }

    override fun onConnection(connected: Boolean, detail: String) = update()

    private var heard: GoScreen.Talk? = null
    /** Comes up to 25 times a second with the loudness, which isn't shown here. */
    override fun onState(state: LiveAudio.State, level: Float) { val s = speech(); if (s != heard) { heard = s; update() } }

    // ── small pieces ─────────────────────────────────────────────────────────

    private fun gap() = Hud.dpi(this, 8)
    private fun pad(label: String, accent: Int, about: String = label.lowercase(), act: () -> Unit) = GoPad(this, accent).apply { this.label = label; contentDescription = about; setOnClickListener { act() } }
    private fun line(dp: Int, last: Boolean = false) = LinearLayout.LayoutParams(-1, Hud.dpi(this, dp)).apply { bottomMargin = if (last) 0 else gap() }
    private fun row(vararg of: Pair<View, Float>) = LinearLayout(this).apply {
        of.forEachIndexed { i, (v, w) -> addView(v, LinearLayout.LayoutParams(if (w > 0) 0 else Hud.dpi(context, 100), -1, w).apply { if (i > 0) marginStart = gap() }) }
    }

    companion object {
        private const val CAMERA = 1
        private const val MIC = 2
        private const val WAKE_WITHIN_MS = 6_000L
        const val WHAT = "What am I looking at? Tell me from the camera."
        const val READ = "Read out the words the camera sees."

        fun intent(c: Context): Intent = Intent(c, LookActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        fun pending(c: Context): PendingIntent = PendingIntent.getActivity(c, 5400, intent(c), PendingIntent.FLAG_IMMUTABLE)
    }
}

/** The picture as large as fits in its own shape, 3 wide to 4 high, so that nothing is cut off; [words] over its lower half and [cover] in its middle. */
@SuppressLint("ViewConstructor")
class LookFrame(context: Context, private val picture: View, private val curtain: View, private val words: View, private val cover: View) : FrameLayout(context) {
    init {
        addView(picture, LayoutParams(-1, -1, Gravity.CENTER)); addView(curtain, LayoutParams(-1, -1)); addView(words, LayoutParams(-1, -2, Gravity.BOTTOM)); addView(cover, LayoutParams(-1, -1, Gravity.CENTER))
    }

    override fun onMeasure(widthSpec: Int, heightSpec: Int) {
        val w = MeasureSpec.getSize(widthSpec); val h = MeasureSpec.getSize(heightSpec)
        val pw = minOf(w, h * 3 / 4)
        fun exactly(v: Int) = MeasureSpec.makeMeasureSpec(v, MeasureSpec.EXACTLY)
        picture.measure(exactly(pw), exactly(pw * 4 / 3))
        curtain.measure(exactly(w), exactly(h))
        words.measure(exactly(w), MeasureSpec.makeMeasureSpec(h / 2, MeasureSpec.AT_MOST))
        cover.measure(exactly(w), exactly(minOf(h, Hud.dpi(context, 160))))
        setMeasuredDimension(w, h)
    }
}
