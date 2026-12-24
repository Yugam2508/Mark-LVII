package app.jarvis.assistant

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.Shader
import android.text.TextUtils
import android.view.Gravity
import android.view.View
import android.view.inputmethod.EditorInfo
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import java.text.SimpleDateFormat
import java.util.Calendar
import java.util.Date
import java.util.Locale
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.min
import kotlin.math.sin

/** The quick-protocol chips on CORE: label to the command sent to the PC as if typed. */
val QUICK_PROTOCOLS = listOf(
    "Focus 60" to "Start a 60 minute focus session",
    "My day" to "Show me my day",
    "Training" to "How's my training going this week?",
    "Trips" to "What trips are coming up?",
    "Night review" to "Night review",
    "Distractions" to "What distracted me this week?",
)

/**
 * CORE: the home screen, and also the assistant overlay that opens on long-press power.
 *
 * The particle hologram sits in the middle with four live readouts wired to it (PC load, PC power, voice,
 * link). Under it: what Jarvis is doing, the last exchange decoding in as it arrives, any authorisation
 * waiting on you (press and hold to confirm), the live voice wave, and a box to type in beside the mic.
 *
 * The microphone is open (see LiveAudio): just talk. Tap the hologram to talk without the wake word, tap it
 * while Jarvis speaks to cut it off, long-press it to send it back to waiting.
 */
class ConversationPanel(
    context: Context,
    private val listenOnShow: Boolean = false,
    /** Called when the PC no longer knows this phone, so the app can go back to the connect screen. */
    private val onUnpaired: (() -> Unit)? = null,
    /** Opens the full conversation (the Comms screen); null in the overlay. */
    private val onOpenComms: (() -> Unit)? = null,
    /** Lets the shell show the link and the subtitle. */
    private val shell: HudShell? = null,
) : LinearLayout(context), Hub.Listener, LiveAudio.Listener {

    private val prefs = Prefs(context)
    private val holo = HoloView(context)
    private val greet = Hud.label(context, "")
    private val clock = Hud.text(context, "", 30f, Hud.TEXT, Hud.thin)
    private val meta = Hud.label(context, "", Hud.FAINT, 8f).apply { gravity = Gravity.END; setLineSpacing(0f, 1.6f) }
    private val satLoad = Satellite(context, "PC · LOAD")
    private val satPower = Satellite(context, "PC · POWER")
    private val satVoice = Satellite(context, "VOICE", Hud.AMBER)
    private val satLink = Satellite(context, "LINK")
    private val stateLine = Hud.label(context, "", Hud.ICE, 10f).apply { gravity = Gravity.CENTER; letterSpacing = 0.5f }
    private val heard = Hud.text(context, "", 13f, Hud.SOFT).apply { maxLines = if (Access.scale(context) > 1.2f) 6 else 2; ellipsize = TextUtils.TruncateAt.END }
    private val reply = Hud.text(context, "", 15.5f, Hud.TEXT).apply { maxLines = if (Access.scale(context) > 1.2f) 12 else 3; ellipsize = TextUtils.TruncateAt.END }
    private val seq = Hud.label(context, "SEQ 0x0000", Hud.FAINT, 8f)
    private val confirm = HudPanel(context, Hud.AMBER)
    private val confirmText = Hud.text(context, "", 14f, Hud.AMBER_SOFT)
    private val confirmState = Hud.label(context, "HOLD TO CONFIRM", Hud.AMBER, 10f)
    private val hold = HoldButton(context, Hud.AMBER) { answerConfirm(true) }
    private val wave = VoiceWave(context)
    private val scroll = android.widget.ScrollView(context)
    private val input = HudField(context, "Type, or just talk")
    private val mic = ReactorButton(context)
    private val questions = ArrayList<Protocol.Event.Card>()      // the phone's own first, then the PC's
    private val DONE = "CONFIRMED ✓"
    private val hideConfirm = Runnable { if (questions.isEmpty()) confirm.visibility = GONE else showConfirm() }
    private var seqNo = 0x3F20

    init {
        orientation = VERTICAL
        val side = Hud.dpi(context, 16)
        setPadding(side, Hud.dpi(context, 4), side, Hud.dpi(context, 6))

        // Everything above the wave and the box to type in fills the screen, and scrolls once it no longer fits.
        val page = LinearLayout(context).apply { orientation = VERTICAL; clipChildren = false }
        scroll.isFillViewport = true; scroll.isVerticalScrollBarEnabled = false
        scroll.addView(page, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))
        addView(scroll, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f))

        // greeting and time
        val left = LinearLayout(context).apply { orientation = VERTICAL; addView(greet); addView(clock) }
        page.addView(hrow(context, left, spacer(context), meta), LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))

        // the hologram with its four readouts
        val stage = Stage(context).apply { clipChildren = false }
        stage.addView(holo, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        val room = resources.displayMetrics.widthPixels - 2 * side
        val sw = min((Hud.dpi(context, if (Hud.size == 2) 140 else 128) * Access.scale(context).coerceAtLeast(1f)).toInt(), room / 2 - Hud.dpi(context, 4))
        val sh = FrameLayout.LayoutParams.WRAP_CONTENT
        listOf(satLoad, satPower, satVoice, satLink).forEach { it.minimumHeight = Hud.dpi(context, if (Hud.size == 2) 78 else 70) }
        stage.addView(satLoad, FrameLayout.LayoutParams(sw, sh, Gravity.TOP or Gravity.START))
        stage.addView(satPower, FrameLayout.LayoutParams(sw, sh, Gravity.TOP or Gravity.END))
        stage.addView(satVoice, FrameLayout.LayoutParams(sw, sh, Gravity.BOTTOM or Gravity.START))
        stage.addView(satLink, FrameLayout.LayoutParams(sw, sh, Gravity.BOTTOM or Gravity.END))
        stage.addOnLayoutChangeListener { _, _, _, _, _, _, _, _, _ ->
            holo.targets = listOf(satLoad, satPower, satVoice, satLink).map { s ->
                val top = s.top < stage.height / 2
                floatArrayOf((s.left + s.right) / 2f, if (top) s.bottom.toFloat() else s.top.toFloat())
            }
        }
        page.addView(stage, LayoutParams(LayoutParams.MATCH_PARENT, 0, 1f).apply { topMargin = Hud.dpi(context, 6) })
        holo.setOnClickListener {
            when {
                !LiveAudio.running -> toggleMic()
                LiveAudio.state == LiveAudio.State.SPEAKING -> LiveAudio.interruptNow()   // tap to cut Jarvis off
                else -> LiveAudio.wakeNow()
            }
        }
        holo.setOnLongClickListener { LiveAudio.sleepNow(); true }
        holo.contentDescription = "Jarvis. Tap to talk, long-press to stop listening"
        satLink.setOnClickListener { if (!Hub.connected && prefs.paired && !vpnUp()) openTailscale() }

        page.addView(stateLine, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply {
            topMargin = Hud.dpi(context, 8); bottomMargin = Hud.dpi(context, 8) })

        // quick protocols: one tap sends a ready-made command to the PC
        val chips = LinearLayout(context).apply { orientation = HORIZONTAL }
        QUICK_PROTOCOLS.forEachIndexed { i, (label, command) ->
            chips.addView(HudButton(context, label).apply {
                textSize = 9f; letterSpacing = 0.2f
                setPadding(Hud.dpi(context, 10), Hud.dpi(context, 8), Hud.dpi(context, 10), Hud.dpi(context, 8))
                contentDescription = command
                setOnClickListener { quick(label, command) }
            }, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { if (i > 0) marginStart = Hud.dpi(context, 8) })
        }
        fun page(label: String, about: String, open: () -> Unit) = chips.addView(HudButton(context, label).apply {
            textSize = 9f; letterSpacing = 0.2f
            setPadding(Hud.dpi(context, 10), Hud.dpi(context, 8), Hud.dpi(context, 10), Hud.dpi(context, 8))
            contentDescription = about
            setOnClickListener { open() }
        }, LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { marginStart = Hud.dpi(context, 8) })
        page("Look", "Look at something through the camera") { context.startActivity(LookActivity.intent(context)) }
        page("Interpret", "Interpret between two languages") { InterpreterActivity.open(context) }
        val chipScroll = android.widget.HorizontalScrollView(context).apply { isHorizontalScrollBarEnabled = false; addView(chips) }
        page.addView(chipScroll, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { bottomMargin = Hud.dpi(context, 8) })

        // the last exchange
        val transcript = HudPanel(context)
        transcript.addView(hrow(context, Hud.label(context, "Transcript"), spacer(context), Access.mute(seq)).apply { extra = seq })
        transcript.addView(heard, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 6) })
        transcript.addView(Hud.label(context, "Jarvis", Hud.AMBER), LayoutParams(LayoutParams.WRAP_CONTENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 9) })
        transcript.addView(reply, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 4) })
        transcript.minimumHeight = Hud.dpi(context, 118)
        if (onOpenComms != null) { transcript.setOnClickListener { onOpenComms.invoke() }; Access.verb(transcript, "open the whole conversation") }
        transcript.setOnLongClickListener { copyConversation(); true }
        page.addView(transcript, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT))

        // an authorisation waiting on you
        confirm.addView(Hud.label(context, "Authorisation required", Hud.AMBER))
        confirm.addView(confirmText, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 6) })
        val holdCol = LinearLayout(context).apply {
            orientation = VERTICAL; addView(confirmState)
            addView(Hud.label(context, "Or cancel", Hud.AMBER_DIM, 8f).apply { setPadding(0, Hud.dpi(context, 4), 0, 0) })
        }
        val cancel = HudButton(context, "Cancel", Hud.AMBER).apply { setOnClickListener { answerConfirm(false) } }
        val holdRow = hrow(context, hold, holdCol, cancel)
        holdCol.layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        hold.layoutParams = LayoutParams(Hud.dpi(context, 60), Hud.dpi(context, 60)).apply { marginEnd = Hud.dpi(context, 12) }
        confirm.addView(holdRow, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 8) })
        confirm.accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_ASSERTIVE            // it waits on an answer: say so at once
        confirm.visibility = GONE
        page.addView(confirm, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 8) })

        addView(Access.mute(wave), LayoutParams(LayoutParams.MATCH_PARENT, Hud.dpi(context, 30)).apply { topMargin = Hud.dpi(context, 4) })

        // type, or the mic
        input.imeOptions = EditorInfo.IME_ACTION_SEND
        input.inputType = android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
        input.maxLines = 3
        input.setOnEditorActionListener { _, _, _ -> sendTyped(); true }
        mic.setOnClickListener { if (input.text.isNotBlank()) sendTyped() else toggleMic() }
        input.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) = Unit
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) = Unit
            override fun afterTextChanged(s: android.text.Editable?) { mic.send = !s.isNullOrBlank() }
        })
        val composer = hrow(context, input, mic)
        input.layoutParams = LayoutParams(0, LayoutParams.WRAP_CONTENT, 1f)
        mic.layoutParams = LayoutParams(Hud.dpi(context, 52), Hud.dpi(context, 52)).apply { marginStart = Hud.dpi(context, 10) }
        addView(composer, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(context, 4) })

        Hub.history.lastOrNull { it.speaker == "user" }?.let { heard.text = "“${it.text}”" }
        Hub.history.lastOrNull { it.speaker != "user" }?.let { reply.text = it.text }
        Telemetry.pc?.let { showPc(it) } ?: run { satLoad.set("--", "AWAITING PC"); satPower.set("--", "AWAITING PC") }
        refreshClock()
        refreshMic()
        listOf(satLoad, satPower, satVoice, satLink).forEachIndexed { i, s -> Hud.bootIn(s, 2 + i, dy = Hud.dp(context, 10f)) }
        Hud.bootIn(transcript, 6, dy = Hud.dp(context, 14f))
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        Hub.add(this)
        questions.clear(); confirm.visibility = GONE; Hub.questions().forEach { asked(it) }      // asked or answered while this wasn't there
        Hub.connect(context)
        LiveAudio.add(this)
        // Listening is the default: the app and the assistant overlay both open the microphone.
        if (listenOnShow) prefs.openMic = true               // asked for just now, also after "Stop listening"
        if (prefs.openMic) LinkService.start(context, listen = true)
        onState(LiveAudio.state, 0f)
    }

    override fun onDetachedFromWindow() {
        Hub.remove(this)
        LiveAudio.remove(this)
        super.onDetachedFromWindow()
    }

    private fun refreshClock() {
        val h = Calendar.getInstance().get(Calendar.HOUR_OF_DAY)
        greet.text = when (h) { in 5..11 -> "GOOD MORNING"; in 12..16 -> "GOOD AFTERNOON"; in 17..21 -> "GOOD EVENING"; else -> "LATE SHIFT" }
        clock.text = SimpleDateFormat("HH:mm", Locale.getDefault()).format(Date())
        val pc = Telemetry.pc
        val day = SimpleDateFormat("EEE dd MMM", Locale.getDefault()).format(Date()).uppercase()
        // With very large text only the date stays: the PC and the link have readouts of their own just below.
        meta.text = if (Access.scale(context) > 1.5f) day else day + "\n" +
            "PC · ${(pc?.mark?.ifBlank { null } ?: "JARVIS").uppercase()}\n" + if (Solo.active(context)) "PHONE BRAIN" else if (Hub.connected) "SYS NOMINAL" else "LINK DOWN"
        meta.setTextColor(if (Hub.connected || Solo.active(context)) Hud.FAINT else Hud.AMBER_DIM)
        removeCallbacks(clockTick); if (isShown) postDelayed(clockTick, 15_000)
    }
    private val clockTick: Runnable = Runnable { refreshClock() }

    override fun onVisibilityAggregated(isVisible: Boolean) {
        super.onVisibilityAggregated(isVisible)
        removeCallbacks(clockTick); if (isVisible) post(clockTick)
    }

    // ── Hub ──────────────────────────────────────────────────────────────────

    override fun onConnection(connected: Boolean, detail: String) {
        if (!connected && !prefs.usable) onUnpaired?.let { post(it) }
        val solo = Solo.active(context)
        val vpnOff = !connected && prefs.paired && !vpnUp()
        satLink.accent = if (connected || solo) Hud.CYAN else Hud.AMBER
        satLink.set(if (solo) "SOLO" else if (connected) "ON" else "OFF", when {
            solo -> if (connected) "PHONE BRAIN · PC UP" else "PHONE BRAIN"
            connected -> "TAILSCALE · PC"
            vpnOff -> "TAILSCALE IS OFF"
            else -> detail.uppercase().take(22)
        })
        shell?.setLink(connected)
        refreshClock()
    }

    private fun vpnUp(): Boolean = try {
        val cm = context.getSystemService(android.net.ConnectivityManager::class.java)
        cm?.allNetworks?.any { cm.getNetworkCapabilities(it)?.hasTransport(android.net.NetworkCapabilities.TRANSPORT_VPN) == true } == true
    } catch (e: Exception) { true }

    private fun openTailscale() {
        val i = context.packageManager.getLaunchIntentForPackage("com.tailscale.ipn")
            ?: android.content.Intent(android.content.Intent.ACTION_VIEW, android.net.Uri.parse("market://details?id=com.tailscale.ipn"))
        try { context.startActivity(i.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) } catch (e: Exception) { }
    }

    override fun onEvent(event: Protocol.Event) {
        when (event) {
            is Protocol.Event.Said -> {
                seqNo++; seq.text = "SEQ 0x%04X".format(seqNo)
                if (event.speaker == "user") Hud.decode(heard, "“${event.text}”") else Hud.decode(reply, event.text)
            }
            is Protocol.Event.Card -> {
                if (event.asks) { asked(event); return }
                seqNo++; seq.text = "SEQ 0x%04X".format(seqNo)
                Hud.decode(reply, if (event.text.isNotEmpty()) "${event.title}: ${event.text}" else event.title)
            }
            is Protocol.Event.Wake -> onState(LiveAudio.state, 0f)
            is Protocol.Event.PcStatus -> showPc(event)
            is Protocol.Event.System, is Protocol.Event.Status, is Protocol.Event.PhoneAction -> Unit
        }
    }

    private fun showPc(e: Protocol.Event.PcStatus) {
        satLoad.set("${e.cpu}%", "MEM ${e.mem}%")
        if (e.battery >= 0) {
            satPower.set("${e.battery}%", if (e.charging) "CHARGING" else "ON BATTERY")
            satPower.accent = if (e.battery in 0..15 && !e.charging) Hud.RED else Hud.CYAN
        } else satPower.set("AC", "MAINS POWER")
    }

    /** The PC and this phone can both be waiting for a yes: one is on screen at a time, and a press answers that one. */
    private fun asked(e: Protocol.Event.Card) {
        val before = questions.firstOrNull()
        questions.removeAll { it.own == e.own }
        if (e.kind == "confirm") questions.add(if (e.own) 0 else questions.size, e)
        if (questions.firstOrNull() == before) return
        removeCallbacks(hideConfirm)
        if (questions.isNotEmpty()) showConfirm() else if (confirmState.text == DONE) postDelayed(hideConfirm, 700) else confirm.visibility = GONE
    }

    private fun showConfirm() {
        val (title, text) = questions.first()
        confirmText.text = if (text.isNotEmpty()) "$title\n$text" else title
        confirmState.text = "HOLD TO CONFIRM"; confirmState.setTextColor(Hud.AMBER)
        hold.reset()
        confirm.visibility = VISIBLE
        Hud.bootIn(confirm, 0, dy = Hud.dp(context, 16f))
        toEnd()
    }

    /** Brings the last exchange, and anything waiting on an answer, into view when the page is longer than the screen. */
    private fun toEnd() = scroll.post { scroll.scrollTo(0, scroll.getChildAt(0).height) }

    /** The keyboard came up: keep the exchange above it, not the greeting. */
    override fun onSizeChanged(w: Int, h: Int, ow: Int, oh: Int) { super.onSizeChanged(w, h, ow, oh); if (oh - h > Hud.dp(context, 120f)) toEnd() }

    private fun answerConfirm(accepted: Boolean) {
        val card = questions.firstOrNull() ?: return
        if (accepted) { confirmState.text = DONE; confirmState.setTextColor(Hud.GREEN) }
        Hub.confirm(card, accepted)                                // answers with the end of this question, and the next one
    }

    // ── the voice ────────────────────────────────────────────────────────────

    override fun onState(state: LiveAudio.State, level: Float) {
        val waiting = LiveAudio.wakeMode && (LiveAudio.wakeAvailable || LiveAudio.solo) && !LiveAudio.awake
        val word = when {
            !LiveAudio.running -> "OFFLINE"
            LiveAudio.muted -> "MUTED"
            state == LiveAudio.State.CONNECTING -> "LINKING"
            state == LiveAudio.State.SPEAKING -> "SPEAKING"
            waiting -> "STANDBY"
            else -> "LISTENING"
        }
        val line = "◂ $word ▸"
        if (stateLine.text.toString() != line) {
            stateLine.text = line
            stateLine.setTextColor(if (word == "SPEAKING") Hud.AMBER else if (word == "OFFLINE" || word == "MUTED") Hud.FAINT else Hud.ICE)
            satVoice.set(when (word) { "STANDBY" -> "WAKE"; "LISTENING" -> "LIVE"; "SPEAKING" -> "TALK"; "OFFLINE" -> "OFF"; else -> word.take(5) },
                when {
                    !LiveAudio.running -> "TAP THE CORE"
                    LiveAudio.muted -> "TAP MIC TO UNMUTE"
                    state == LiveAudio.State.SPEAKING -> if (prefs.duplex) "TALK TO INTERRUPT" else "SPEAKING"
                    waiting && !LiveAudio.wakeAvailable -> "TAP CORE TO TALK"
                    waiting -> "SAY “HEY JARVIS”"
                    LiveAudio.wakeMode && !LiveAudio.wakeAvailable -> "NO WAKE WORD ON PC"
                    else -> "JUST TALK"
                })
            shell?.setSubtitle(when (word) {
                "STANDBY" -> if (LiveAudio.wakeAvailable) "Voice channel open · wake phrase armed" else "Tap the core to talk"
                "LISTENING" -> "Voice channel open · listening"
                "SPEAKING" -> "Voice channel open · Jarvis speaking"
                "LINKING" -> "Opening voice channel"
                "MUTED" -> "Voice channel muted"
                else -> "Voice channel closed · tap the core"
            })
        }
        holo.state = when (state) {
            LiveAudio.State.LISTENING -> if (LiveAudio.muted || waiting) HoloView.State.IDLE else HoloView.State.LISTENING
            LiveAudio.State.SPEAKING -> HoloView.State.SPEAKING
            LiveAudio.State.CONNECTING -> HoloView.State.THINKING
            LiveAudio.State.OFF -> HoloView.State.IDLE
        }
        holo.level = maxOf(holo.level, level)
        wave.level = maxOf(wave.level, level)
        refreshMic()
    }

    private fun refreshMic() {
        mic.mode = when {
            !LiveAudio.running -> ReactorButton.OFF
            LiveAudio.muted -> ReactorButton.MUTED
            else -> ReactorButton.LIVE
        }
        // Jarvis says its answers aloud while the microphone is open; a screen reader only takes over when it isn't.
        reply.accessibilityLiveRegion = if (LiveAudio.running) ACCESSIBILITY_LIVE_REGION_NONE else ACCESSIBILITY_LIVE_REGION_POLITE
        mic.contentDescription = when (mic.mode) { ReactorButton.OFF -> "Start listening"; ReactorButton.MUTED -> "Unmute"; else -> "Mute" }
    }

    /** The mic starts the open microphone; then it mutes and unmutes without hanging up. */
    private fun toggleMic() {
        when {
            !LiveAudio.running && !mayHear() -> askForMic()
            !LiveAudio.running -> { prefs.openMic = true; LinkService.start(context, listen = true) }
            else -> { LiveAudio.muted = !LiveAudio.muted; refreshMic(); onState(LiveAudio.state, 0f) }
        }
    }

    private fun mayHear() = context.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == android.content.pm.PackageManager.PERMISSION_GRANTED
    private var askedMic = false

    /** Without the microphone permission a tap would do nothing: ask, or open the app's page once Android stops asking. */
    private fun askForMic() {
        Hud.decode(reply, "I can't hear you yet. Allow the microphone for Jarvis, then tap again.")
        val a = context as? android.app.Activity
        if (a != null && (!askedMic || a.shouldShowRequestPermissionRationale(android.Manifest.permission.RECORD_AUDIO))) {
            askedMic = true; prefs.openMic = true
            a.requestPermissions(arrayOf(android.Manifest.permission.RECORD_AUDIO), 1)
        } else try {
            context.startActivity(android.content.Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS, android.net.Uri.parse("package:${context.packageName}"))
                .addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK))
        } catch (e: Exception) { }
    }

    fun startListening() { if (!LiveAudio.running) LinkService.start(context, listen = true) }

    /** The assistant overlay was dismissed: the microphone stays open in the background service until you stop it. */
    fun stopAll() = Unit

    // ── typing ───────────────────────────────────────────────────────────────

    private fun sendTyped() {
        val t = input.text.toString().trim()
        if (t.isEmpty()) return
        input.setText("")
        if (Hub.send(t)) holo.state = HoloView.State.THINKING else Hud.decode(reply, "Not connected to your PC. Add a Gemini key in PROTOCOLS and I can answer from this phone.")
    }

    private fun quick(label: String, command: String) {
        if (Hub.press(command)) {
            holo.state = HoloView.State.THINKING
            Hud.decode(heard, "“$command”")
            Telemetry.note("QUICK", label.lowercase())
        } else Hud.decode(reply, "Not connected to your PC. Add a Gemini key in PROTOCOLS and I can answer from this phone.")
    }

    private fun copyConversation() {
        val text = Hub.history.joinToString("\n\n") { (if (it.speaker == "user") "YOU   " else "JARVIS   ") + it.text }
        val cm = context.getSystemService(android.content.ClipboardManager::class.java)
        cm?.setPrimaryClip(android.content.ClipData.newPlainText("Jarvis conversation", text))
        android.widget.Toast.makeText(context, "Conversation copied", android.widget.Toast.LENGTH_SHORT).show()
    }

    /** The hologram and its readouts. On a page that scrolls it asks for room for both rows of readouts and the sphere between. */
    private class Stage(context: Context) : FrameLayout(context) {
        override fun onMeasure(w: Int, h: Int) {
            super.onMeasure(w, h)
            if (MeasureSpec.getMode(h) == MeasureSpec.EXACTLY) return
            fun row(v: Int) = (1 until childCount).map { getChildAt(it) }
                .filter { (it.layoutParams as LayoutParams).gravity and Gravity.VERTICAL_GRAVITY_MASK == v }.maxOfOrNull { it.measuredHeight } ?: 0
            val tall = row(Gravity.TOP) + row(Gravity.BOTTOM) + Hud.dpi(context, if (Access.scale(context) > 1.2f) 90 else 40)
            super.onMeasure(w, MeasureSpec.makeMeasureSpec(tall, MeasureSpec.EXACTLY))
        }
    }

    /** A readout wired to the hologram: caption, a big value, a small detail line. */
    class Satellite(context: Context, caption: String, accent: Int = Hud.CYAN) : HudPanel(context, accent) {
        private val cap = Hud.label(context, caption, if (accent == Hud.AMBER) Hud.AMBER else Hud.DIM, 8f)
        private val value = Hud.text(context, "--", 22f, if (accent == Hud.AMBER) Hud.AMBER_SOFT else Hud.TEXT, Hud.thin)
        private val detail = Hud.label(context, "", if (accent == Hud.AMBER) Hud.AMBER_DIM else Hud.FAINT, 7f)

        init {
            setPadding(Hud.dpi(context, 10), Hud.dpi(context, 7), Hud.dpi(context, 8), Hud.dpi(context, 6))
            addView(cap); addView(value); addView(detail)
            detail.letterSpacing = 0f; detail.maxLines = if (Access.scale(context) > 1.2f) 3 else 1; detail.ellipsize = TextUtils.TruncateAt.END
        }

        fun set(v: String, d: String) {
            if (value.text.toString() != v) Hud.decode(value, v, 260)
            detail.text = d.uppercase()
            contentDescription = "${cap.text}: $v, $d".lowercase()
        }
    }
}

/** Three layered waves across the screen that swell with the voice. */
class VoiceWave(context: Context) : View(context) {
    var level = 0f
    private var t = 0f
    private val p = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.STROKE }
    private val path = android.graphics.Path()
    private val ticker = Ticker(this, busy = { level > 0.05f }) { dt -> t += drift(dt); level *= Math.pow(0.94, dt / 0.016).toFloat() }
    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); ticker.visible(isVisible) }

    override fun onDraw(c: Canvas) {
        val w = width.toFloat(); val mid = height / 2f; val amp = height * 0.45f
        val lv = level.coerceIn(0.04f, 1f)
        for (l in 0..2) {
            p.color = Hud.alpha(if (l == 1) Hud.AMBER else Hud.CYAN, 0.6f - l * 0.15f); p.strokeWidth = Hud.dp(context, 1.2f)
            path.reset()
            var x = 0f
            while (x <= w) {
                val e = sin((x / w) * PI.toFloat())
                val y = mid + sin(x * 0.03f + t * (6 + l * 2) + l) * sin(x * 0.0065f - t * 2) * amp * lv * e * (1 - l * 0.25f)
                if (x == 0f) path.moveTo(x, y) else path.lineTo(x, y)
                x += Hud.dp(context, 2.5f)
            }
            c.drawPath(path, p)
        }
    }
}

/** The mic: a reactor of counter-rotating arcs around a lit core. Becomes a send arrow while you type. */
class ReactorButton(context: Context) : View(context) {
    var mode = OFF
        set(v) { field = v; invalidate() }
    var send = false
        set(v) { field = v; invalidate() }
    private var t = 0f
    private val p = Paint(Paint.ANTI_ALIAS_FLAG)
    private val ticker = Ticker(this, busy = { mode == LIVE || send }) { dt -> t += drift(dt) }

    init { isClickable = true; isFocusable = true }
    override fun onVisibilityAggregated(isVisible: Boolean) { super.onVisibilityAggregated(isVisible); ticker.visible(isVisible) }

    override fun onDraw(c: Canvas) {
        val cx = width / 2f; val cy = height / 2f; val r = min(cx, cy) - Hud.dp(context, 2f); val d = Hud.dp(context, 1f)
        val col = when { send -> Hud.AMBER; mode == LIVE -> Hud.CYAN; mode == MUTED -> Hud.AMBER; else -> Hud.FAINT }
        p.style = Paint.Style.FILL; p.shader = null; p.color = 0xFF020A10.toInt(); c.drawCircle(cx, cy, r, p)
        p.style = Paint.Style.STROKE
        for (k in 0..2) {
            val rr = r - k * r * 0.22f
            val dir = if (k % 2 == 0) 1 else -1
            val speed = if (mode == LIVE || send) (k + 1) * 60f else 10f
            p.color = Hud.alpha(col, 0.9f - k * 0.25f); p.strokeWidth = if (k == 0) d * 2 else d
            val s = dir * t * speed
            c.drawArc(cx - rr, cy - rr, cx + rr, cy + rr, s, 270f, false, p)
        }
        if (send) {
            p.color = Hud.AMBER; p.strokeWidth = d * 2.2f; p.strokeCap = Paint.Cap.ROUND
            val a = r * 0.32f
            c.drawLine(cx, cy + a, cx, cy - a, p); c.drawLine(cx - a * 0.7f, cy - a * 0.3f, cx, cy - a, p); c.drawLine(cx + a * 0.7f, cy - a * 0.3f, cx, cy - a, p)
            return
        }
        p.style = Paint.Style.FILL
        val core = r * 0.3f * (if (mode == LIVE) 1f + 0.08f * abs(sin(t * 4)) else 1f)
        p.shader = RadialGradient(cx, cy, core, intArrayOf(0xFFFFFFFF.toInt(), col, Hud.alpha(col, 0f)), floatArrayOf(0f, 0.45f, 1f), Shader.TileMode.CLAMP)
        c.drawCircle(cx, cy, core, p); p.shader = null
        if (mode == MUTED) { p.style = Paint.Style.STROKE; p.color = Hud.AMBER; p.strokeWidth = d * 2; c.drawLine(cx - r * 0.45f, cy + r * 0.45f, cx + r * 0.45f, cy - r * 0.45f, p) }
    }

    companion object { const val OFF = 0; const val LIVE = 1; const val MUTED = 2 }
}
