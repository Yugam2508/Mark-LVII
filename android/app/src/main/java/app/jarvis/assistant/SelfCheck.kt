package app.jarvis.assistant

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.appwidget.AppWidgetManager
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.ToneGenerator
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import android.speech.SpeechRecognizer
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import kotlin.math.log10
import kotlin.math.sqrt

/** One line of the list. [share] is what the report may say: only words written in this file, and numbers. */
class CheckRow(val name: String, val status: String, val share: String = "", val fix: String = "") {
    companion object { const val WORKS = "works"; const val LOOK = "look"; const val BROKEN = "broken"; const val SKIPPED = "skipped" }
}

/** What to ask when only a person can tell. Buttons: yes, no, skip. */
class CheckQuestion(val key: String, val name: String, val text: String, val no: String = "", val fix: String = "", val permission: Boolean = false)

/** The list, the questions still to ask and the two texts. No Android types: unit-tested. */
class Checklist(rows: List<CheckRow>, questions: List<CheckQuestion>) {
    val rows = rows.toMutableList()
    private val todo = ArrayDeque(questions)
    val question: CheckQuestion? get() = todo.firstOrNull()
    val left: Int get() = todo.size

    /** What came of the current question; [next] is asked right after it. */
    fun settle(row: CheckRow?, next: CheckQuestion? = null) {
        if (row != null) { rows.removeAll { it.name == row.name }; rows += row }
        todo.removeFirstOrNull()
        if (next != null) todo.addFirst(next)
    }

    /** "yes", "no" or "skip" to a question that is only a question. */
    fun answer(a: String) {
        val q = question ?: return
        settle(when {
            a == "yes" -> CheckRow(q.name, CheckRow.WORKS)
            a == "no" && !q.permission -> CheckRow(q.name, CheckRow.BROKEN, q.no, q.fix)
            else -> CheckRow(q.name, CheckRow.SKIPPED, "not tried")
        })
    }

    fun count(status: String) = rows.count { it.status == status }

    fun headline(): String {
        val good = count(CheckRow.WORKS); val look = count(CheckRow.LOOK); val bad = count(CheckRow.BROKEN)
        if (look == 0 && bad == 0) return "All $good things I could try work."
        return listOfNotNull("$good work", if (look > 0) "$look need${if (look == 1) "s" else ""} a look" else null,
            if (bad > 0) "$bad do${if (bad == 1) "es" else ""}n't work" else null).joinToString(", ") + "."
    }

    fun report(version: String, android: String): String = buildString {
        append("JARVIS SELF-CHECK\nPhone: $version, Android $android\n${headline()}\n")
        for ((status, head) in HEADS) {
            val l = rows.filter { it.status == status }.map { it.name + if (it.share.isEmpty()) "" else " (${it.share})" }
            if (l.isEmpty()) continue
            append(if (status == CheckRow.WORKS) "\n$head: ${l.joinToString("; ")}\n" else "\n$head:\n" + l.joinToString("") { "- $it\n" })
        }
        if (left > 0) append("\nStill to ask: $left\n")
    }.trim()

    companion object {
        val HEADS = listOf(CheckRow.BROKEN to "Doesn't work", CheckRow.LOOK to "Needs a look", CheckRow.WORKS to "Works", CheckRow.SKIPPED to "Not tried")
    }
}

/**
 * "Check yourself": what works on this phone and what doesn't. [probe] tries everything that needs nobody. It reads, plays
 * a short beep and listens for a second; it sends nothing and changes nothing. The questions for the rest are in
 * [SelfCheckActivity]. The PC asks for the same list over the link (core/check_yourself.py) and puts it in its own.
 */
object SelfCheck {
    const val ABILITY = "self_check"
    private const val NOTE = 94

    val version: String get() = "${Mark.name} · build ${BuildConfig.VERSION_CODE}"

    fun open(c: Context): PhoneActions.Result {
        if (!MainActivity.visible && !Settings.canDrawOverlays(c)) return PhoneActions.Result(false, "Open Jarvis, go to PROTOCOLS and press Check yourself")
        c.startActivity(Intent(c, SelfCheckActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        return PhoneActions.Result(true, "Checking this phone")
    }

    /** From the PC: its list, or with "note" one test notification (the PC has asked first). */
    fun forPc(c: Context, a: JSONObject): PhoneActions.Result {
        if (a.optBoolean("note")) return if (note(c)) PhoneActions.Result(true, "Shown") else PhoneActions.Result(false, "Notifications are off for Jarvis on the phone")
        val rows = JSONArray()
        probe(c, onScreen = false).rows.forEach { rows.put(JSONObject().put("name", it.name).put("status", it.status).put("share", it.share).put("fix", it.fix)) }
        return PhoneActions.Result(true, "Checked", JSONObject().put("version", "$version, Android ${Build.VERSION.RELEASE}").put("rows", rows))
    }

    /** [heard]: the microphone heard the beep, so nobody has to be asked about the speaker. */
    class Found(val rows: List<CheckRow>, val heard: Boolean)

    /** Off the main thread; a few seconds. [onScreen] false: Android gives the background no microphone, so that is left out. */
    fun probe(c: Context, onScreen: Boolean): Found {
        val out = ArrayList<CheckRow>()
        val p = Prefs(c)
        fun row(name: String, body: () -> CheckRow?) {
            try { body()?.let { out += it } } catch (e: Exception) { out += CheckRow(name, CheckRow.BROKEN, "the check failed (${e.javaClass.simpleName})") }
        }
        fun row(name: String, ok: Boolean, bad: String, fix: String = "", good: String = "", status: String = CheckRow.LOOK) =
            row(name) { if (ok) CheckRow(name, CheckRow.WORKS, good) else CheckRow(name, status, bad, fix) }

        if (p.paired) row("Link to the PC", Hub.connected, "the PC is out of reach right now", "Is Jarvis running there, and Tailscale on both?")
        else row("Link to the PC", false, "no PC linked", status = CheckRow.SKIPPED)
        row("Gemini key") {
            if (!p.hasKey) CheckRow("Gemini key", CheckRow.SKIPPED, "none on this phone, so it needs the PC", "PROTOCOLS, Phone brain")
            else {
                val key = SecretStore(c).get(SecretStore.GEMINI)
                val said = if (key.isEmpty()) "gone" else TextTalk.check(key)
                when {
                    said == null -> CheckRow("Gemini key", CheckRow.WORKS, "the key answers")
                    key.isEmpty() -> CheckRow("Gemini key", CheckRow.BROKEN, "the phone lost it", "Type it in again: PROTOCOLS, Phone brain")
                    else -> CheckRow("Gemini key", CheckRow.BROKEN, "Google can't be reached or refuses the key", said)
                }
            }
        }
        row("Memory in step") {
            val days = (System.currentTimeMillis() - p.memorySyncedAt) / 86_400_000L
            if (p.memorySyncedAt == 0L) CheckRow("Memory in step", CheckRow.LOOK, "never yet", "Link the PC, or give the sync passphrase in PROTOCOLS, Phone brain")
            else CheckRow("Memory in step", if (days < 2) CheckRow.WORKS else CheckRow.LOOK, if (days < 1) "today" else "$days days old")
        }
        row("What Jarvis remembers") {
            val (facts, waiting) = PhoneMemory.use(c) { it.all().size to it.outbox.length() }
            when {
                facts == 0 -> CheckRow("What Jarvis remembers", CheckRow.LOOK, "nothing on this phone yet", "Link the PC once, or give the sync passphrase in PROTOCOLS, Phone brain")
                // A linked PC takes them within seconds.
                waiting > 0 && Hub.connected -> CheckRow("What Jarvis remembers", CheckRow.LOOK, "$facts facts, but $waiting changes are not reaching the PC", "Update Jarvis on the PC")
                else -> CheckRow("What Jarvis remembers", CheckRow.WORKS, "$facts facts" + if (waiting > 0) ", $waiting changes wait for the PC" else "")
            }
        }
        row("The locked phone") {
            when (VoiceLock.mode(c)) {
                VoiceLock.Mode.UNLOCK -> CheckRow("The locked phone", CheckRow.WORKS, "personal requests ask for an unlock")
                VoiceLock.Mode.VOICE -> CheckRow("The locked phone", CheckRow.WORKS, "personal requests need your voice or an unlock")
                VoiceLock.Mode.ANYONE -> CheckRow("The locked phone", CheckRow.LOOK, "anyone nearby can ask for personal things", "Change it in PROTOCOLS if that is not what you want")
            }
        }
        val heard = sound(c, onScreen, ::row, out)
        row("Quick spoken commands") {
            val on = Build.VERSION.SDK_INT >= 33 && SpeechRecognizer.isOnDeviceRecognitionAvailable(c)
            if (on) CheckRow("Quick spoken commands", CheckRow.WORKS) else CheckRow("Quick spoken commands", CheckRow.SKIPPED, "this phone can't, so Gemini hears them")
        }
        permissions(c).forEach { (name, ok, needed) -> if (!ok) out += if (needed) CheckRow(name, CheckRow.LOOK, "not allowed", "PROTOCOLS, Clearances") else CheckRow(name, CheckRow.SKIPPED, "optional, not allowed") }
        out += CheckRow("Permissions", CheckRow.WORKS, permissions(c).let { l -> "${l.count { it.second }} of ${l.size} given" })
        // Android sometimes keeps the permission after an update but stops handing the notifications over.
        if (NotifyService.enabled(c)) row("Reading notifications", NotifyService.instance != null, "allowed, but Android isn't handing them over", "Switch Notification access off and on again")
        if (NotifyService.enabled(c)) row("Focus time") { if (FocusQuiet.ready(c)) CheckRow("Focus time", CheckRow.WORKS, "can make the phone quiet") else CheckRow("Focus time", CheckRow.LOOK, "can't make the phone quiet", "In Android's Do Not Disturb settings, switch \"Jarvis focus time\" on; if it isn't there, switch Notification access off and on again") }
        if (Agenda.allowed(c)) row("Reading the calendar") { Agenda.read(c, LocalDate.now(), 1); CheckRow("Reading the calendar", CheckRow.WORKS) }
        if (granted(c, Manifest.permission.READ_CONTACTS)) row("Reading the contacts") {
            val r = PhoneActions.run(c, "contacts", JSONObject().put("query", "a"))
            CheckRow("Reading the contacts", if (r.ok) CheckRow.WORKS else CheckRow.LOOK, if (r.ok) "" else "none found")
        }
        row("Widgets") {
            val m = AppWidgetManager.getInstance(c)
            val n = listOf(HudWidget::class.java, JarvisWidget::class.java).sumOf { m?.getAppWidgetIds(ComponentName(c, it))?.size ?: 0 }
            if (n > 0) CheckRow("Widgets", CheckRow.WORKS, "$n on the home screen") else CheckRow("Widgets", CheckRow.SKIPPED, "none on the home screen", "PROTOCOLS, Home screen")
        }
        row("Infrared remote") {
            val codes = p.irCodes.let { ir -> ir.keys().asSequence().sumOf { ir.optJSONObject(it)?.length() ?: 0 } }
            if (!IrBlaster.info(c).ok) CheckRow("Infrared remote", CheckRow.SKIPPED, "this phone has no infrared sender")
            else if (codes == 0) CheckRow("Infrared remote", CheckRow.LOOK, "ready, but no codes saved yet", "Tell Jarvis the AC's make and model")
            else CheckRow("Infrared remote", CheckRow.WORKS, "$codes codes saved")
        }
        row("App up to date") {
            when (Updater.state) {
                is Updater.State.Available -> CheckRow("App up to date", CheckRow.LOOK, "a newer build is ready", "PROTOCOLS, System update")
                is Updater.State.Failed -> CheckRow("App up to date", CheckRow.LOOK, "the last update did not work", "PROTOCOLS, System update")
                is Updater.State.UpToDate -> CheckRow("App up to date", CheckRow.WORKS)
                else -> CheckRow("App up to date", CheckRow.SKIPPED, "not looked yet", "PROTOCOLS, System update")
            }
        }
        return Found(out, heard)
    }

    private fun granted(c: Context, vararg p: String) = p.all { c.checkSelfPermission(it) == PackageManager.PERMISSION_GRANTED }

    /** (name, given, needed for the main features). The same ones as PROTOCOLS lists. */
    private fun permissions(c: Context): List<Triple<String, Boolean, Boolean>> = listOf(
        Triple("Microphone permission", granted(c, Manifest.permission.RECORD_AUDIO), true),
        Triple("Notifications permission", mayNotify(c), true),
        Triple("Contacts permission", granted(c, Manifest.permission.READ_CONTACTS), true),
        Triple("Calendar permission", Agenda.allowed(c), true),
        Triple("Phone calls permission", granted(c, Manifest.permission.CALL_PHONE), true),
        Triple("Send texts permission", granted(c, Manifest.permission.SEND_SMS), true),
        Triple("Notification access", NotifyService.enabled(c), true),
        Triple("Opening apps", Settings.canDrawOverlays(c), true),
        Triple("Battery unrestricted", c.getSystemService(PowerManager::class.java)?.isIgnoringBatteryOptimizations(c.packageName) == true, true),
        Triple("Location permission", granted(c, Manifest.permission.ACCESS_FINE_LOCATION), true),
        Triple("Installing updates", c.packageManager.canRequestPackageInstalls(), true),
        Triple("Reading texts", granted(c, Manifest.permission.READ_SMS), false),
        Triple("Call history", granted(c, Manifest.permission.READ_CALL_LOG), false),
        Triple("Location all the time", TriggerEngine.backgroundLocation(c), false),
        Triple("Alarms on the minute", TriggerEngine.exactAlarms(c), false),
        Triple("Accessibility", SetupPanel.sendTapEnabled(c), false),
        Triple("Default assistant", SetupPanel.isAssistant(c), false),
        Triple("Screen time", PhoneVitals.usageAllowed(c), false),
        Triple("Step counter", PhoneVitals.stepsAllowed(c), false),
        Triple("Camera", granted(c, Manifest.permission.CAMERA), false),
        Triple("Photos", PhoneVitals.photosAllowed(c), false),
    )

    private fun mayNotify(c: Context) = c.getSystemService(NotificationManager::class.java)?.areNotificationsEnabled() == true

    // ── microphone and speaker ───────────────────────────────────────────────

    /** Beeps while listening: one try tells about both. True when the microphone heard the beep. */
    private fun sound(c: Context, onScreen: Boolean, row: (String, () -> CheckRow?) -> Unit, out: MutableList<CheckRow>): Boolean {
        if (!granted(c, Manifest.permission.RECORD_AUDIO)) return false              // the permission has its own line
        if (LiveAudio.running) { out += CheckRow("Microphone", CheckRow.WORKS, "listening right now"); return false }
        if (!onScreen) { out += CheckRow("Microphone", CheckRow.SKIPPED, "only tried from the phone itself", "PROTOCOLS, Check yourself"); return false }
        var heard = false
        row("Microphone") {
            val (room, beep) = listen { beep(c) }
            heard = heardBeep(room, beep)
            if (heard) out += CheckRow("Speaker", CheckRow.WORKS, "the microphone heard it")
            if (room <= 0.0 && beep <= 0.0) CheckRow("Microphone", CheckRow.BROKEN, "it hears nothing at all", "Is the microphone switched off in Quick Settings, or in use by a call?")
            else CheckRow("Microphone", CheckRow.WORKS, "${db(room)} dB in a quiet moment")
        }
        return heard
    }

    fun beep(c: Context) {
        val t = ToneGenerator(AudioManager.STREAM_MUSIC, 90)
        try { t.startTone(ToneGenerator.TONE_DTMF_5, 700); Thread.sleep(750) } finally { t.release() }
    }

    fun mediaMuted(c: Context) = c.getSystemService(AudioManager::class.java)?.getStreamVolume(AudioManager.STREAM_MUSIC) == 0

    /** Loudness (0 to 1) before and during [noise]. */
    @android.annotation.SuppressLint("MissingPermission")
    private fun listen(noise: () -> Unit): Pair<Double, Double> {
        val rate = 16000
        val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
            maxOf(AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT), rate * 2))
        try {
            check(rec.state == AudioRecord.STATE_INITIALIZED) { "microphone" }
            rec.startRecording()
            fun take(ms: Int): ShortArray { val b = ShortArray(rate * ms / 1000); var n = 0
                while (n < b.size) { val r = rec.read(b, n, b.size - n); if (r <= 0) break; n += r }
                return b.copyOf(n) }
            take(300)                                   // the first moment is often silent or a click
            val room = loudness(take(600))
            val t = Thread { try { noise() } catch (e: Exception) { } }.apply { start() }
            take(150)
            val beep = loudness(take(500))
            t.join(1500)
            return room to beep
        } finally { try { rec.stop() } catch (e: Exception) { }; rec.release() }
    }

    fun loudness(x: ShortArray): Double = if (x.isEmpty()) 0.0 else sqrt(x.sumOf { it.toDouble() * it } / x.size) / 32768.0
    fun db(v: Double): Int = (20 * log10(maxOf(v, 1e-5))).toInt()
    fun heardBeep(room: Double, beep: Double) = beep > 0.001 && db(beep) - db(room) >= 10

    // ── the questions ────────────────────────────────────────────────────────

    fun questions(c: Context, found: Found): List<CheckQuestion> = listOfNotNull(
        if (found.heard) null else CheckQuestion("beep", "Speaker", "Did you just hear a short beep?",
            if (mediaMuted(c)) "nothing heard, the media volume is at zero" else "nothing heard", "Turn the media volume up and try again"),
        CheckQuestion("voice", "The phone's own voice", "Did you hear me say “This is Jarvis”?", "nothing heard", "Android settings, Text-to-speech"),
        if (!mayNotify(c)) null else CheckQuestion("note", "Notes on the screen", "Did a test note from Jarvis just drop down?", "it did not show up", "Android settings, Notifications, Jarvis"),
        if (!LiveAudio.running || !Prefs(c).wakeWord) null else CheckQuestion("wake", "Hey Jarvis", "Say “Hey Jarvis”. Did the phone react?", "it did not wake up", "PROTOCOLS, Wake phrase"),
        if (!LiveAudio.running || !Prefs(c).wakeWord) null else lockedQuestion(VoiceLock.mode(c)),
        acButton(c)?.let { CheckQuestion("ac", "AC by infrared", "Point the phone at the AC. May I send it “${it.replace("temp_", "").replace('_', ' ')}” once?", permission = true) },
    )

    /** The one thing to try on a locked phone. What should happen depends on who may ask there. */
    fun lockedQuestion(mode: VoiceLock.Mode): CheckQuestion = if (mode == VoiceLock.Mode.UNLOCK)
        CheckQuestion("locked", "Hey Jarvis on a locked phone", "Lock the phone and ask “Hey Jarvis, what's on my calendar?”. Did it ask you to unlock, and answer after the unlock?",
            "it did not ask for the unlock, or gave no answer after it", "Set the battery to unrestricted: PROTOCOLS, Clearances")
    else CheckQuestion("locked", "Hey Jarvis on a locked phone", "Lock the phone and ask “Hey Jarvis, what's on my calendar?”. Did it answer you without an unlock?",
            "no answer while locked", "Set the battery to unrestricted: PROTOCOLS, Clearances")

    /** What happens just before a question is asked. Off the main thread. */
    fun before(c: Context, key: String) { when (key) { "beep" -> beep(c); "voice" -> { Announcer.say(c, "This is Jarvis."); Thread.sleep(1800) }; "note" -> { note(c); Thread.sleep(600) } } }

    /** "off" if there is one: an AC that is off already then only beeps. */
    fun acButton(c: Context): String? = if (!IrBlaster.info(c).ok) null else acButton(Prefs(c).irCodes.optJSONObject("ac")?.keys()?.asSequence()?.toList().orEmpty())
    fun acButton(have: List<String>): String? = listOf("off", "power").firstOrNull { it in have } ?: have.minOrNull()

    /** After a yes: the one AC command, then whether it did anything. */
    fun sendAc(c: Context, list: Checklist) {
        val r = PhoneTools.run(c, "remote", JSONObject().put("device", "ac").put("button", acButton(c) ?: "off"))
        if (r.optString("status") == "failed") list.settle(CheckRow("AC by infrared", CheckRow.BROKEN, "the command could not be sent"))
        else list.settle(null, CheckQuestion("ac_seen", "AC by infrared", "Sent. Did the AC beep or react?", "sent, but the AC did not react", "The codes may be for another model, or the phone was too far away"))
    }

    fun note(c: Context): Boolean {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return false
        if (!nm.areNotificationsEnabled()) return false
        nm.createNotificationChannel(NotificationChannel("self_check", "Self-check", NotificationManager.IMPORTANCE_HIGH))
        nm.notify(NOTE, Notification.Builder(c, "self_check").setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN).setAutoCancel(true)
            .setContentTitle("Test note").setContentText("If you can read this, Jarvis can reach you here.").setTimeoutAfter(120_000).build())
        return true
    }
}
