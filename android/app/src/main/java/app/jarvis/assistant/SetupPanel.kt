package app.jarvis.assistant

import android.Manifest
import android.app.Activity
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Canvas
import android.graphics.Paint
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.Toast

/**
 * PROTOCOLS: every permission Jarvis can be given on this phone (a "clearance", green when granted, amber
 * with AUTHORISE when not, one tap to fix), the voice switches, over-the-air updates, and — behind a
 * press-and-hold — forgetting the PC. Rows refresh when you come back from a settings page.
 */
class SetupPanel(private val activity: Activity, private val shell: HudShell? = null, private val onLook: () -> Unit = {}, private val onForget: () -> Unit) :
    ScrollView(activity), Updater.Listener {
    private val col = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private val clearances = HudPanel(activity)
    private val voice = HudPanel(activity)
    private val brain = BrainPanel(activity) { onForgetOrRefresh() }
    private val display = HudPanel(activity)
    private val home = HomeKit(activity)
    private val update = HudPanel(activity)
    private var allClearances = false
    private val automation = HudPanel(activity, Hud.AMBER)
    private val routines = RoutinesPanel(activity)
    private val ruleList = LinearLayout(activity).apply { orientation = LinearLayout.VERTICAL }
    private val autoHead = Hud.label(activity, "", Hud.AMBER_DIM, 8f)
    private val whenField = HudField(activity, "When · 07:30 · weekdays 7am · arrive home")
    private val doField = HudField(activity, "Do · “Show me my day” · digest · dnd on")
    private val autoStatus = Hud.label(activity, "", Hud.AMBER_SOFT, 8f).apply { accessibilityLiveRegion = ACCESSIBILITY_LIVE_REGION_POLITE; setLineSpacing(0f, 1.4f) }
    private val updateLine = Hud.text(activity, "", 13f, Hud.SOFT)
    private val updateBtn = HudButton(activity, "Check now")
    private var booted = false

    init {
        isVerticalScrollBarEnabled = false
        val side = Hud.dpi(activity, 16)
        col.setPadding(side, Hud.dpi(activity, 4), side, Hud.dpi(activity, 16))
        addView(col)
        val lp = { top: Int -> LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(activity, top) } }
        col.addView(brain, lp(4))
        col.addView(clearances, lp(10))
        col.addView(voice, lp(10))
        col.addView(home, lp(10))
        col.addView(display, lp(10))
        buildAutomation(lp)
        col.addView(automation, lp(10))
        col.addView(routines, lp(10))

        update.addView(hrow(activity, Hud.label(activity, "System update"), spacer(activity), Hud.label(activity, "${Mark.short} · build ${Mark.build}", Hud.FAINT, 8f)))
        update.addView(updateLine, lp(6))
        update.addView(updateBtn, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(activity, 10) })
        col.addView(update, lp(10))
        val check = HudPanel(activity)
        check.addView(Hud.label(activity, "Self-check"))
        check.addView(Hud.text(activity, "Tries what works on this phone, asks you a few short questions, and gives you a list.", 13f, Hud.SOFT), lp(6))
        check.addView(HudButton(activity, "Check yourself", filled = true).apply { setOnClickListener { SelfCheck.open(activity) } }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(activity, 10) })
        col.addView(check, lp(10))

        // forgetting the PC is press-and-hold, on hazard stripes
        val sever = Hazard(activity)
        val hold = HoldButton(activity, Hud.RED, 1400L) { Hub.disconnect(); Prefs(activity).forget(); onForget() }.apply { contentDescription = "Press and hold to forget this PC" }
        sever.addView(hold, LinearLayout.LayoutParams(Hud.dpi(activity, 52), Hud.dpi(activity, 52)).apply { marginEnd = Hud.dpi(activity, 12) })
        sever.addView(LinearLayout(activity).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            addView(Hud.label(activity, "⚠ Hold to sever link with PC", Hud.RED, 9f))
            addView(Hud.label(activity, "Forgets this PC · you'll need its key again", Hud.RED, 7f).apply { setPadding(0, Hud.dpi(activity, 4), 0, 0) })
        })
        col.addView(sever, lp(14))
        refresh()
        listOf(brain, clearances, voice, home, display, automation, update, check, sever).forEachIndexed { i, v -> Hud.bootIn(v, 1 + i, dy = Hud.dp(activity, 12f)) }
        booted = true
    }

    /** A key was added or removed: without a PC or a key the app goes back to its first screen. */
    private fun onForgetOrRefresh() {
        shell?.setLink(Hub.connected)
        if (!Prefs(activity).usable) onForget() else { refresh(); if (Prefs(activity).openMic) LinkService.start(activity, listen = true) }
    }

    override fun onAttachedToWindow() { super.onAttachedToWindow(); Updater.add(this); Updater.check(activity) }
    override fun onDetachedFromWindow() { Updater.remove(this); super.onDetachedFromWindow() }

    private class Row(val title: String, val detail: String, val ok: Boolean, val action: () -> Unit)

    private fun granted(p: String) = activity.checkSelfPermission(p) == PackageManager.PERMISSION_GRANTED

    private fun askOrSettings(vararg perms: String) {
        val missing = perms.filter { !granted(it) }
        if (missing.isEmpty()) return
        // Asked once and refused twice, Android stops showing the prompt: the app's page is the way then.
        if (missing.any { !activity.shouldShowRequestPermissionRationale(it) } && asked.containsAll(missing)) {
            openAppSettings()
        } else {
            asked.addAll(missing)
            activity.requestPermissions(missing.toTypedArray(), 2)
        }
    }

    private fun openAppSettings() = open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${activity.packageName}")))

    private fun open(i: Intent) {
        try { activity.startActivity(i) } catch (e: Exception) {
            Toast.makeText(activity, "This phone doesn't have that settings page; opening the app's page instead", Toast.LENGTH_LONG).show()
            try { activity.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${activity.packageName}"))) } catch (_: Exception) { }
        }
    }

    private fun rows(): List<Row> {
        val pm = activity.getSystemService(PowerManager::class.java)
        val list = mutableListOf(
            Row("Microphone", "Talk to Jarvis", granted(Manifest.permission.RECORD_AUDIO)) { askOrSettings(Manifest.permission.RECORD_AUDIO) },
            Row("Contacts", "Call or text people by name", granted(Manifest.permission.READ_CONTACTS)) { askOrSettings(Manifest.permission.READ_CONTACTS) },
            Row("Phone calls", "Place calls you ask for", granted(Manifest.permission.CALL_PHONE)) { askOrSettings(Manifest.permission.CALL_PHONE) },
            Row("Send texts", "Texts you confirm", granted(Manifest.permission.SEND_SMS)) { askOrSettings(Manifest.permission.SEND_SMS) },
            Row("Read texts", "\"What did Mum text me?\"", granted(Manifest.permission.READ_SMS)) { askOrSettings(Manifest.permission.READ_SMS) },
            Row("Call history", "\"Did anyone call?\"", granted(Manifest.permission.READ_CALL_LOG)) { askOrSettings(Manifest.permission.READ_CALL_LOG) },
            Row("Location", "\"Where's my phone?\"", granted(Manifest.permission.ACCESS_FINE_LOCATION)) { askOrSettings(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION) },
        )
        list += Row("Calendar", "\"What's on tomorrow?\" · add events", Agenda.allowed(activity)) { askOrSettings(Manifest.permission.READ_CALENDAR, Manifest.permission.WRITE_CALENDAR) }
        if (Build.VERSION.SDK_INT >= 33) list += Row("Notifications", "Alerts and confirmations from Jarvis", granted(Manifest.permission.POST_NOTIFICATIONS)) { askOrSettings(Manifest.permission.POST_NOTIFICATIONS) }
        list += listOf(
            Row("Open apps and sites", "Display over other apps", Settings.canDrawOverlays(activity)) {
                open(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:${activity.packageName}"))) },
            Row("Notification access", "Read and reply to WhatsApp and others", NotifyService.enabled(activity)) {
                open(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) },
            Row("Accessibility (optional)", "Operate apps: read, tap, type, Send, fares, lock", sendTapEnabled(activity)) {
                Toast.makeText(activity, "Find Jarvis under Installed apps / Downloaded apps and switch it on", Toast.LENGTH_LONG).show()
                open(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) },
            Row("Default assistant", "Long-press power opens Jarvis", isAssistant(activity)) { open(Intent(Settings.ACTION_VOICE_INPUT_SETTINGS)) },
            Row("Battery unrestricted", "Keeps the link alive", pm?.isIgnoringBatteryOptimizations(activity.packageName) == true) {
                try {
                    activity.startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${activity.packageName}")))
                } catch (e: Exception) { open(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) } },
            Row("Install updates", "Lets Jarvis update itself", activity.packageManager.canRequestPackageInstalls()) {
                open(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${activity.packageName}"))) },
            Row("Location all the time", "Place triggers: arrive / leave home", TriggerEngine.backgroundLocation(activity)) {
                if (!granted(Manifest.permission.ACCESS_FINE_LOCATION)) askOrSettings(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION)
                else askOrSettings(Manifest.permission.ACCESS_BACKGROUND_LOCATION) },
        )
        list += Row("Screen time", "\"How long was I on Instagram today?\"", PhoneVitals.usageAllowed(activity)) {
            open(Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS)) }
        if (Build.VERSION.SDK_INT >= 29) list += Row("Step counter", "\"How many steps today?\"", PhoneVitals.stepsAllowed(activity)) {
            askOrSettings(Manifest.permission.ACTIVITY_RECOGNITION) }
        list += Row("Photos", "\"Send me the last photo I took\"", PhoneVitals.photosAllowed(activity)) {
            askOrSettings(*PhoneVitals.photoPermissions()) }
        if (Build.VERSION.SDK_INT >= 31) list += Row("Alarms on the minute", "Time triggers fire exactly on time", TriggerEngine.exactAlarms(activity)) {
            open(Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Uri.parse("package:${activity.packageName}"))) }
        return list
    }

    fun refresh() {
        val rows = rows()
        val granted = rows.count { it.ok }
        clearances.removeAllViews()
        clearances.addView(hrow(activity, Hud.label(activity, "Clearances"), spacer(activity),
            Hud.label(activity, "$granted/${rows.size} granted", if (granted == rows.size) Hud.GREEN else Hud.DIM)))
        clearances.addView(Access.mute(Integrity(activity, granted / rows.size.toFloat())),
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, Hud.dpi(activity, 10)).apply { topMargin = Hud.dpi(activity, 8); bottomMargin = Hud.dpi(activity, 4) })
        // What still needs you comes first; the rest is a tap away, so the page isn't twenty green rows long.
        val pending = rows.filter { !it.ok }
        (if (allClearances) pending + rows.filter { it.ok } else pending).forEachIndexed { i, r ->
            val led = View(activity).apply {
                rotation = 45f
                background = android.graphics.drawable.GradientDrawable().apply { setColor(if (r.ok) Hud.GREEN else Hud.AMBER) }
            }
            val text = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                addView(Hud.text(activity, r.title, 14f, Hud.TEXT))
                addView(Hud.label(activity, r.detail, Hud.FAINT, 7f).apply { setPadding(0, Hud.dpi(activity, 3), 0, 0) })
            }
            val status: View = if (r.ok) Hud.label(activity, "Granted", Hud.GREEN, 8f)
                else HudButton(activity, "Authorise", Hud.AMBER, filled = true).apply { contentDescription = "Authorise ${r.title}"; textSize = 8.5f; setPadding(Hud.dpi(activity, 10), Hud.dpi(activity, 7), Hud.dpi(activity, 10), Hud.dpi(activity, 7)); setOnClickListener { r.action(); postDelayed({ refresh() }, 400) } }
            val row = hrow(activity, led, text, status)
            led.layoutParams = LinearLayout.LayoutParams(Hud.dpi(activity, 7), Hud.dpi(activity, 7)).apply { marginEnd = Hud.dpi(activity, 12) }
            text.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { marginEnd = Hud.dpi(activity, 8) }
            row.setPadding(0, Hud.dpi(activity, 8), 0, Hud.dpi(activity, 8))
            if (!r.ok) row.setOnClickListener { r.action(); postDelayed({ refresh() }, 400) }
            clearances.addView(row, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
            if (!booted) Hud.bootIn(row, 2 + i, dx = -Hud.dp(activity, 10f))
        }

        if (granted > 0) clearances.addView(HudButton(activity, if (allClearances) "Hide the $granted granted" else "Show the $granted granted").apply {
            textSize = 8.5f; setOnClickListener { allClearances = !allClearances; refresh() }
        }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { topMargin = Hud.dpi(activity, 8) })

        val prefs = Prefs(activity)
        voice.removeAllViews()
        voice.addView(Hud.label(activity, "Voice protocols"))
        fun toggle(title: String, detail: String, on: Boolean, panel: HudPanel = voice, change: (Boolean) -> Unit) {
            val text = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                addView(Hud.text(activity, title, 14f, Hud.TEXT))
                addView(Hud.label(activity, detail, Hud.FAINT, 7f).apply { setPadding(0, Hud.dpi(activity, 3), 0, 0) })
            }
            val sw = HudToggle(activity, on, change)
            val row = hrow(activity, text, sw)
            text.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            row.setPadding(0, Hud.dpi(activity, 8), 0, Hud.dpi(activity, 8))
            Access.switchRow(row, sw)
            panel.addView(row, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        }
        fun restart() { LiveAudio.stop(); if (prefs.openMic) LinkService.start(activity, listen = true) }
        if (prefs.hasKey && Build.VERSION.SDK_INT >= 33) toggle("Quick spoken commands", if (prefs.quickVoice) "“Torch on”, “AC off” run at once on this phone, without Gemini" else "Everything you say goes to Gemini", prefs.quickVoice) {
            prefs.quickVoice = it; refresh() }
        if (prefs.hasKey && prefs.paired) toggle("Always answer on this phone", if (prefs.phoneOnly) "The PC is left alone even when it is on" else "The PC answers when it is on", prefs.phoneOnly) {
            prefs.phoneOnly = it; LiveAudio.routeCheck(); LinkService.refresh(activity, force = true); shell?.setLink(Hub.connected); refresh() }
        if (prefs.hasKey) toggle("Notice what I ask for regularly", if (prefs.noticing) "Offers once to do it by itself · the notes stay on this phone" else "Nothing is noted", prefs.noticing) {
            Solo.background { Noticed.tool(activity.applicationContext, org.json.JSONObject().put("action", if (it) "on" else "off")); post { refresh() } } }
        toggle("Always listening", "Open mic, also in the background", prefs.openMic) {
            prefs.openMic = it
            if (it) LinkService.start(activity, listen = true) else LiveAudio.stop()
        }
        toggle("Wake phrase · “Hey Jarvis”", if (prefs.wakeWord) "Say it first · tap the core to skip" else "Everything heard goes to Jarvis", prefs.wakeWord) { prefs.wakeWord = it; restart(); refresh() }
        toggle("Talk over Jarvis", "Interrupt by speaking · off if it hears itself", prefs.duplex) { prefs.duplex = it; restart() }
        toggle("Desk mic · PC speakers", if (prefs.pcSpeakers) "Phone listens, the PC answers out loud" else "Jarvis answers on this phone", prefs.pcSpeakers) { prefs.pcSpeakers = it; restart(); refresh() }
        toggle("Fit the moment", "Quiet when you whisper or it's late · brief in a hurry · louder in noise", prefs.fitMoment) { Moment.wish(activity, if (it) "fit" else "normal", "") }
        toggle("Chime on wake", "A chime and a buzz when Jarvis wakes", prefs.chime) { prefs.chime = it }
        toggle("Save mobile data", "Send the mic only while you talk", prefs.saveData) { prefs.saveData = it; restart() }
        toggle("Replies to lock screen & watch", "Every answer as a notification when the app is closed", prefs.replyNotes) { prefs.replyNotes = it }
        display.removeAllViews()
        display.addView(Hud.label(activity, "Display & lock screen"))
        display.addView(Hud.text(activity, "Text size", 14f, Hud.TEXT).apply { setPadding(0, Hud.dpi(activity, 10), 0, Hud.dpi(activity, 6)) })
        display.addView(hrow(activity).apply {
            listOf("Compact", "Standard", "Large").forEachIndexed { i, name ->
                addView(HudButton(activity, name, filled = prefs.textSize == i).apply {
                    textSize = 9f; isSelected = prefs.textSize == i
                    setPadding(Hud.dpi(activity, 4), Hud.dpi(activity, 8), Hud.dpi(activity, 4), Hud.dpi(activity, 8))
                    setOnClickListener { if (prefs.textSize != i) { prefs.textSize = i; Hud.load(activity); onLook() } }
                }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { if (i > 0) marginStart = Hud.dpi(activity, 6) })
            }
        })
        toggle("Ask for an unlock", if (prefs.privateLock) "Locked: only timers, sound, torch, lights and AC work" else "Locked: anyone holding the phone can use Jarvis", prefs.privateLock, display) {
            prefs.privateLock = it; LinkService.refresh(activity, force = true); refresh() }
        if (prefs.privateLock) lockedVoice()
        refreshRules()
        routines.refresh()

        onUpdate(Updater.state)
        shell?.setSubtitle("System integrity ${granted * 100 / rows.size}% · ${rows.size - granted} clearance${if (rows.size - granted == 1) "" else "s"} pending")
    }

    /** Who may ask for personal things aloud while the phone is locked ([VoiceLock]), and the owner's voice for it. */
    private fun lockedVoice() {
        val prefs = Prefs(activity); val now = VoiceLock.mode(activity); val known = VoiceLock.known(activity)
        display.addView(Hud.text(activity, "Personal requests by voice while locked", 14f, Hud.TEXT).apply { setPadding(0, Hud.dpi(activity, 10), 0, Hud.dpi(activity, 6)) })
        display.addView(hrow(activity).apply {
            listOf("Unlock first" to VoiceLock.Mode.UNLOCK, "My voice" to VoiceLock.Mode.VOICE, "Anyone" to VoiceLock.Mode.ANYONE).forEachIndexed { i, (name, mode) ->
                addView(HudButton(activity, name, filled = now == mode).apply {
                    textSize = 9f; isSelected = now == mode
                    setPadding(Hud.dpi(activity, 4), Hud.dpi(activity, 8), Hud.dpi(activity, 4), Hud.dpi(activity, 8))
                    setOnClickListener { if (mode == VoiceLock.Mode.VOICE && !known) teach() else { prefs.lockedVoice = mode.name.lowercase(); refresh() } }
                }, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply { if (i > 0) marginStart = Hud.dpi(activity, 6) })
            }
        })
        display.addView(Hud.label(activity, when (now) {
            VoiceLock.Mode.UNLOCK -> "Messages, calendar, calls and the PC wait for an unlock"
            VoiceLock.Mode.VOICE -> "Keeps out people nearby, not a recording of you. When unsure, Jarvis asks for an unlock"
            VoiceLock.Mode.ANYONE -> "Anyone near the phone can ask for your messages and calendar"
        }, Hud.FAINT, 7f).apply { setPadding(0, Hud.dpi(activity, 6), 0, 0) })
        if (known) display.addView(hrow(activity).apply {
            addView(HudButton(activity, "Learn my voice again").apply { textSize = 8.5f; setOnClickListener { teach() } })
            addView(HudButton(activity, "Forget my voice").apply { textSize = 8.5f; setOnClickListener { VoiceLock.forget(activity); refresh() } },
                LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { marginStart = Hud.dpi(activity, 6) })
            setPadding(0, Hud.dpi(activity, 8), 0, 0)
        })
    }

    private fun teach() {
        val c = activity.applicationContext
        val box = android.app.AlertDialog.Builder(activity, android.R.style.Theme_DeviceDefault_Dialog_Alert).setTitle("Learn my voice").setMessage("One moment…").setCancelable(false).create()
        box.window?.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        box.show()
        fun show(t: String) = activity.runOnUiThread { if (box.isShowing) box.setMessage(t + "\n\n" + VoiceLock.PHRASES.joinToString("\n\n")) }
        VoiceLock.learn(c, ::show) { trouble ->
            if (trouble == null) Prefs(c).lockedVoice = "voice"
            activity.runOnUiThread {
                if (box.isShowing) try { box.dismiss() } catch (e: Exception) { }
                if (!activity.isDestroyed) { android.widget.Toast.makeText(activity, trouble ?: "Learnt. The profile stays on this phone.", android.widget.Toast.LENGTH_LONG).show(); refresh() }
            }
        }
    }

    /** The automation panel: armed triggers, presets, and a When / Do form. Built once; [refreshRules] redraws the list. */
    private fun buildAutomation(lp: (Int) -> LinearLayout.LayoutParams) {
        automation.addView(hrow(activity, Hud.label(activity, "Automation triggers", Hud.AMBER), spacer(activity), autoHead))
        automation.addView(Hud.label(activity, "At a time, or when you arrive at / leave a place, Jarvis runs a command. Place triggers pin the spot where the phone is when you arm them.",
            Hud.FAINT, 7.5f).apply { setLineSpacing(0f, 1.4f) }, lp(4))
        automation.addView(ruleList, lp(6))
        val presets = LinearLayout(activity).apply { orientation = LinearLayout.HORIZONTAL }
        Triggers.PRESETS.forEachIndexed { i, (label, w, d) ->
            presets.addView(HudButton(activity, label, Hud.AMBER).apply {
                textSize = 8.5f; letterSpacing = 0.15f
                setPadding(Hud.dpi(activity, 10), Hud.dpi(activity, 8), Hud.dpi(activity, 10), Hud.dpi(activity, 8))
                setOnClickListener { whenField.setText(w); doField.setText(Triggers.LOCAL[d] ?: d); autoStatus.text = "PRESET LOADED · CHECK IT, THEN ARM" }
            }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply { if (i > 0) marginStart = Hud.dpi(activity, 8) })
        }
        automation.addView(android.widget.HorizontalScrollView(activity).apply { isHorizontalScrollBarEnabled = false; addView(presets) }, lp(10))
        automation.addView(whenField, lp(10))
        automation.addView(doField, lp(8))
        val arm = HudButton(activity, "Arm trigger", Hud.AMBER, filled = true).apply {
            setOnClickListener {
                val d = doField.text.toString().let { t -> Triggers.LOCAL.entries.firstOrNull { it.value.equals(t.trim(), true) }?.key ?: t }
                val (rule, said) = TriggerEngine.add(activity, whenField.text.toString(), d)
                Hud.decode(autoStatus, said.uppercase())
                autoStatus.setTextColor(if (rule != null) Hud.GREEN else Hud.AMBER)
                if (rule != null) { whenField.setText(""); doField.setText(""); refreshRules() }
            }
        }
        automation.addView(hrow(activity, arm, spacer(activity)), lp(10))
        automation.addView(autoStatus, lp(8))
    }

    private fun refreshRules() {
        val rules = TriggerEngine.all(activity)
        autoHead.text = "${rules.count { it.enabled }} ARMED"
        ruleList.removeAllViews()
        if (rules.isEmpty()) {
            ruleList.addView(Hud.label(activity, "NO TRIGGERS · PICK A PRESET OR WRITE ONE", Hud.AMBER_DIM, 8f))
            return
        }
        rules.forEach { r ->
            val text = LinearLayout(activity).apply {
                orientation = LinearLayout.VERTICAL
                addView(Hud.label(activity, Triggers.describe(r), if (r.enabled) Hud.AMBER else Hud.AMBER_DIM, 9f))
                addView(Hud.text(activity, Triggers.describeAction(r.action), 13f, if (r.enabled) Hud.TEXT else Hud.FAINT).apply { setPadding(0, Hud.dpi(activity, 3), 0, 0) })
            }
            val del = HudButton(activity, "✕", Hud.RED).apply {
                textSize = 9f; setPadding(Hud.dpi(activity, 10), Hud.dpi(activity, 6), Hud.dpi(activity, 10), Hud.dpi(activity, 6))
                contentDescription = "Delete the trigger ${Triggers.describe(r)}"
                setOnClickListener { TriggerEngine.remove(activity, r.id); refreshRules() }
            }
            val sw = HudToggle(activity, r.enabled) { on -> TriggerEngine.setEnabled(activity, r.id, on); post { refreshRules() } }
                .apply { contentDescription = "Trigger ${Triggers.describe(r)}" }
            val row = hrow(activity, text, sw, del)
            text.layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            (del.layoutParams as? LinearLayout.LayoutParams)?.marginStart = Hud.dpi(activity, 10)
            row.setPadding(0, Hud.dpi(activity, 7), 0, Hud.dpi(activity, 7))
            ruleList.addView(row, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT))
        }
    }

    override fun onUpdate(state: Updater.State) {
        updateBtn.isEnabled = true
        when (state) {
            is Updater.State.Idle, is Updater.State.UpToDate -> {
                updateLine.text = "You're on the latest build." + if (state is Updater.State.UpToDate && state.checkedAt > 0)
                    " Checked ${android.text.format.DateUtils.getRelativeTimeSpanString(state.checkedAt)}." else ""
                updateLine.setTextColor(Hud.SOFT)
                updateBtn.text = "CHECK NOW"; updateBtn.setOnClickListener { Updater.check(activity, force = true) }
            }
            is Updater.State.Checking -> { updateLine.text = "Checking GitHub for a newer build…"; updateBtn.isEnabled = false }
            is Updater.State.Available -> {
                updateLine.text = "Build ${state.release.code} is ready" + (if (state.release.size > 0) " · ${state.release.size / 1_000_000} MB" else "") +
                    (if (state.release.notes.isNotBlank()) "\n${state.release.notes.take(240)}" else "")
                updateLine.setTextColor(Hud.AMBER_SOFT)
                updateBtn.text = "INSTALL BUILD ${state.release.code}"; updateBtn.setOnClickListener { Updater.install(activity, state.release) }
            }
            is Updater.State.Downloading -> { updateLine.text = "Downloading build ${state.release.code}… ${state.percent}%"; updateBtn.isEnabled = false }
            is Updater.State.Installing -> { updateLine.text = "Installing. Jarvis restarts by itself when it's done."; updateBtn.isEnabled = false }
            is Updater.State.Failed -> {
                updateLine.text = state.message; updateLine.setTextColor(Hud.AMBER)
                val r = state.release
                updateBtn.text = if (r != null) "INSTALL AGAIN" else "TRY AGAIN"
                updateBtn.setOnClickListener { if (r != null) Updater.install(activity, r) else Updater.check(activity, force = true) }
            }
        }
        updateBtn.invalidate()
    }

    /** The integrity bar: one segment per percent of clearances granted. */
    private class Integrity(context: Context, private val k: Float) : View(context) {
        private val p = Paint()
        override fun onDraw(c: Canvas) {
            val step = Hud.dp(context, 6f); val n = (width / step).toInt()
            for (i in 0 until n) { p.color = if (i / n.toFloat() < k) Hud.alpha(Hud.GREEN, 0.85f) else Hud.alpha(Hud.CYAN, 0.12f); c.drawRect(i * step, 0f, i * step + step * 0.66f, height.toFloat(), p) }
        }
    }

    /** A red, hazard-striped strip. */
    private class Hazard(context: Context) : LinearLayout(context) {
        private val p = Paint(Paint.ANTI_ALIAS_FLAG)
        private val path = android.graphics.Path()
        private val r = android.graphics.RectF()
        init { orientation = HORIZONTAL; gravity = Gravity.CENTER_VERTICAL; setWillNotDraw(false); val d = Hud.dpi(context, 12); setPadding(d, d, d, d) }
        override fun onDraw(c: Canvas) {
            val d = Hud.dp(context, 1f)
            r.set(d / 2, d / 2, width - d / 2, height - d / 2); Hud.chamfer(path, r, Hud.dp(context, 10f))
            c.save(); c.clipPath(path)
            p.color = Hud.alpha(Hud.RED, 0.12f); p.strokeWidth = 8 * d; p.style = Paint.Style.STROKE
            var x = -height.toFloat(); while (x < width) { c.drawLine(x, height.toFloat(), x + height, 0f, p); x += 16 * d }
            c.restore()
            p.strokeWidth = d; p.color = Hud.alpha(Hud.RED, 0.5f); c.drawPath(path, p)
        }
    }

    companion object {
        private val asked = mutableSetOf<String>()

        fun sendTapEnabled(context: Context): Boolean {
            val on = Settings.Secure.getString(context.contentResolver, Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES) ?: return false
            val me = ComponentName(context, SendTapService::class.java)
            return on.split(':').any { ComponentName.unflattenFromString(it) == me }
        }

        fun isAssistant(context: Context): Boolean {
            val r = context.contentResolver
            val a = Settings.Secure.getString(r, "assistant") ?: ""
            val v = Settings.Secure.getString(r, "voice_interaction_service") ?: ""
            return a.contains(context.packageName) || v.contains(context.packageName)
        }
    }
}
