package app.jarvis.assistant

import android.app.AlarmManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import org.json.JSONObject
import java.time.LocalDate
import java.time.ZoneId
import java.util.concurrent.CopyOnWriteArraySet

/** The sentences and choices of "on the move". No Android types: unit-tested. */
object GoRules {
    private val HOWS = mapOf("walk" to GoHow.WALK, "walking" to GoHow.WALK, "run" to GoHow.RUN, "jog" to GoHow.RUN, "running" to GoHow.RUN, "jogging" to GoHow.RUN,
        "ride" to GoHow.CYCLE, "bike ride" to GoHow.CYCLE, "cycle" to GoHow.CYCLE, "cycling" to GoHow.CYCLE, "biking" to GoHow.CYCLE, "drive" to GoHow.DRIVE, "driving" to GoHow.DRIVE)
    fun how(s: String): GoHow? = HOWS[s.trim().lowercase()]

    private const val ING = "walking|running|jogging|cycling|biking|driving"
    private const val MODE = "(?:on[- ]the[- ](?:move|go)|hands[- ]?free)(?: mode)?"
    private val START = Regex("(?:(?:start|turn on|switch on|go) )?$MODE(?: on)?|(?:(?:start|turn on|switch on) )?($ING) mode(?: on)?|start ($ING)|(?:i'm|i am) (?:going|off|heading out) (?:for|on) an? (walk|run|jog|ride|bike ride|cycle|drive)|(?:i'm|i am) ($ING) now")
    private val STOP = Regex("(?:stop|end|turn off|switch off|leave) (?:$MODE|(?:$ING) mode)|(?:$MODE|(?:$ING) mode) off")
    private val BACK = Regex("(?:i'm|i am) (?:back|there)|(?:i've|i have) arrived|i(?:'ve| have)? stopped (?:$ING)")
    private val READ = Regex("(?:read|say|repeat) (?:it|that|the (?:last )?message)(?: (?:again|out|aloud|out loud))*|what did (?:they|he|she) (?:say|write|want)|read (?:it )?again")
    private val LEAVE = Regex("when (?:do|should|must) i (?:(?:have|need) to )?(?:leave|go|set off)")

    /** [t]: the request in lower case without the politeness. [on]: the mode is on; [heard]: a message was announced lately. */
    fun rule(t: String, on: Boolean, heard: Boolean): CommandRules.Hit? {
        fun hit(action: String, how: String = "") = CommandRules.Hit("on_the_move", JSONObject().put("action", action).put("aloud", true).apply { if (how.isNotEmpty()) put("how", how) })
        START.matchEntire(t)?.let { m -> return hit("start", (1..4).map { m.groupValues[it] }.firstOrNull { it.isNotEmpty() }?.let { how(it)!!.name.lowercase() }.orEmpty()) }
        return when {
            STOP.matches(t) || on && BACK.matches(t) -> hit("stop")
            LEAVE.matches(t) -> hit("leave")
            on && heard && READ.matches(t) -> hit("read")
            else -> null
        }
    }

    private val CAR = Regex("\\bcar\\b|\\bauto\\b|carplay|hands-?free|uconnect|\\bsync\\b|mbux|\\b(?:toyota|honda|bmw|audi|mercedes|tesla|hyundai|kia|mazda|nissan|ford|vw|volkswagen|skoda|volvo|lexus|subaru|mitsubishi|suzuki|renault|peugeot|citroen|porsche|byd|mini|seat|opel|chevrolet|jeep)\\b", RegexOption.IGNORE_CASE)
    /** Only by its name: asking Android for more would need another permission. */
    fun isCar(device: String) = CAR.containsMatchIn(device)

    const val ASK = "ask"; const val ALWAYS = "always"; const val NEVER = "never"
    enum class Do { NOTHING, OFFER, START }

    /**
     * Headphones or a car have connected, or Wi-Fi was left with them on. At home or at a desk (on Wi-Fi) nobody is on the
     * move, so nothing is offered there; and never more than once in three hours for one device. A car is no desk.
     */
    fun offer(on: Boolean, usable: Boolean, wifi: Boolean, car: Boolean, rule: String, askedAt: Long, now: Long): Do = when {
        on || !usable || rule == NEVER || (wifi && !car) -> Do.NOTHING
        rule == ALWAYS -> Do.START
        now - askedAt in 0 until 3 * 3_600_000L -> Do.NOTHING
        else -> Do.OFFER
    }
}

/**
 * ON THE MOVE: walking, running, cycling or driving with the phone out of reach. Messages from people are read out
 * ([GoNews]), Jarvis says when to leave for the next event ([LeaveBy]), answers get shorter, and the page has a few very large
 * buttons ([GoActivity]). It is switched on by asking, or offered when headphones or a car connect, and silent otherwise.
 *
 * It never talks over you, over Jarvis or into a call: what it has to say waits, and what has waited three minutes is
 * dropped ("What did I miss?" still has it). What people wrote is spoken but never written into the conversation, where the
 * model could take it for Jarvis's words. Battery: no GPS and no lock on the processor; it wakes for messages and for
 * the moment to leave.
 */
object GoMode {
    @Volatile var on = false; private set
    @Volatile var how = GoHow.WALK; private set
    @Volatile var lastSaid = ""; private set
    @Volatile var leaveLine = ""; private set
    val listeners: MutableSet<() -> Unit> = CopyOnWriteArraySet()

    private const val LONGEST_MS = 4 * 3_600_000L
    private const val LOOK_MS = 5 * 60_000L
    private const val KEEP_MS = 3 * 60_000L
    private const val HEARD_MS = 10 * 60_000L

    private val main by lazy { Handler(Looper.getMainLooper()) }
    private var ctx: Context? = null
    private var since = 0L
    private var with = ""                                       // the device it began with: when that goes, so does the mode
    private var news = GoNews()
    private var nudge = LeaveBy.Nudge()
    private class Waiting(val line: GoNews.Line, val at: Long)
    private val waiting = ArrayList<Waiting>()                  // on the main thread only, like everything about speaking
    private val notices = ArrayDeque<Pair<String, Long>>()
    @Volatile private var last: Missed.Note? = null
    @Volatile private var lastAt = 0L
    private var trip: LeaveBy.Trip? = null
    private var tripFrom: Pair<Double, Double>? = null
    private var tripAt = 0L

    internal fun sp(c: Context) = c.applicationContext.getSharedPreferences("jarvis_go", Context.MODE_PRIVATE)
    private fun tell() { main.post { listeners.forEach { it() } } }

    // ── on and off ───────────────────────────────────────────────────────────

    fun start(c: Context, how: GoHow, why: String = "") {
        val app = c.applicationContext
        ctx = app; this.how = how
        if (!on) {
            on = true; since = System.currentTimeMillis(); with = GoOffer.device(app)
            forget()
            Telemetry.note("ON THE MOVE", listOf(how.word, why).filter { it.isNotEmpty() }.joinToString(" · "))
        }
        keep(app); GoNote.running(app); tell(); lookSoon()
    }

    fun change(c: Context, how: GoHow) {
        if (!on) return start(c, how)
        this.how = how; trip = null; leaveLine = ""
        keep(c); GoNote.running(c.applicationContext); tell(); lookSoon()
    }

    fun stop(c: Context) {
        if (!on) return
        on = false; with = ""
        forget(); keep(c); GoNote.clear(c)
        main.removeCallbacks(look); main.removeCallbacks(pump); main.post { waiting.clear(); notices.clear() }
        c.getSystemService(AlarmManager::class.java)?.cancel(alarm(c))
        Announcer.stopAside(); tell()
    }

    private fun forget() {
        news = GoNews(); nudge = LeaveBy.Nudge(); last = null; lastSaid = ""; leaveLine = ""; trip = null; tripFrom = null
    }

    private fun keep(c: Context) = sp(c).edit().putBoolean("on", on).putString("how", how.name).putLong("since", since).putString("with", with).apply()

    /** Android ended the app on the way and started it again. */
    fun restore(c: Context) {
        val p = sp(c); val began = p.getLong("since", 0L)
        how = GoHow.entries.firstOrNull { it.name == p.getString("how", "") } ?: GoHow.WALK
        if (on || !p.getBoolean("on", false)) return
        if (System.currentTimeMillis() - began !in 0 until LONGEST_MS) { p.edit().putBoolean("on", false).apply(); return }
        val device = p.getString("with", "").orEmpty()
        start(c, how, "carried on"); since = began; with = device; keep(c)
    }

    /** The headphones or the car it began with are gone. A minute's grace: a car's radio goes off at a petrol pump. */
    fun deviceGone(c: Context, name: String) {
        if (!on || name != with) return
        main.postDelayed({ if (on && with == name && GoOffer.device(c) != name) stop(c) }, 60_000L)
    }

    // ── what Jarvis and the rules can ask ────────────────────────────────────

    /** start (how), stop, status, read (the message last announced) or leave. With "aloud" the words are spoken here, as no model is there to say them. */
    fun tool(c: Context, a: JSONObject): PhoneActions.Result {
        val aloud = a.optBoolean("aloud") && on
        return when (a.optString("action")) {
            "start" -> {
                val h = GoRules.how(a.optString("how")) ?: if (GoRules.isCar(GoOffer.device(c))) GoHow.DRIVE else if (on) how else saved(c)
                if (on) change(c, h) else start(c, h, "asked")
                if (MainActivity.visible) try { c.startActivity(GoActivity.intent(c)) } catch (e: Exception) { }
                PhoneActions.Result(true, "On the move, ${h.word}." + if (NotifyService.enabled(c)) "" else " I can't read messages out until you let Jarvis read notifications, in the app menu.")
            }
            "stop" -> { val was = on; stop(c); PhoneActions.Result(true, if (was) "On the move is off." else "It was off already.") }
            "read" -> {
                val n = last?.takeIf { heard() } ?: return PhoneActions.Result(false, "No message was read out lately")
                val text = GoNews().hear(Missed.Note(n.key, n.app, n.title, n.text, System.currentTimeMillis(), n.category, 1, n.canReply), System.currentTimeMillis(), true, GoHow.WALK)?.say
                    ?: "${Missed.place(n)}: ${Missed.clip(n.text, 300)}"
                if (aloud) { say(text); PhoneActions.Result(true, "") } else PhoneActions.Result(true, text)
            }
            "leave" -> {
                val text = plan(c, fresh = true)
                if (aloud) { say(text); PhoneActions.Result(true, "") } else PhoneActions.Result(true, text)
            }
            "status", "" -> PhoneActions.Result(true, if (on) "On the move is on, ${how.word}." + leaveLine.let { if (it.isEmpty()) "" else " $it" } else "On the move is off.")
            else -> PhoneActions.Result(false, "On the move can be started or stopped, read the last message again, or say when to leave")
        }
    }

    private fun saved(c: Context) = GoHow.entries.firstOrNull { it.name == sp(c).getString("how", "") } ?: GoHow.WALK
    fun heard() = on && last != null && System.currentTimeMillis() - lastAt in 0 until HEARD_MS

    /** "Reply that I'm coming" without a name answers the message announced last: its sender and app. */
    fun replyTo(): Pair<String, String>? = last?.takeIf { heard() && it.canReply }?.let { Missed.chat(it.title) to it.app }

    /** For the model's instructions. */
    val manner: String get() = if (!on) "" else "[ON THE MOVE] The user is ${how.word} and can't look at the phone. Answer in one short sentence made to be heard: no lists, links or spelling out, numbers rounded. " +
        "\"Reply…\" without a name means the message that was read out last: call reply_notification with an empty from.\n\n"

    // ── messages ─────────────────────────────────────────────────────────────

    /** From [NotifyService], for each new notification. */
    fun onNote(c: Context, n: Missed.Note) {
        if (!on) return
        val filter = c.getSystemService(NotificationManager::class.java)?.currentInterruptionFilter ?: 0
        if (filter > NotificationManager.INTERRUPTION_FILTER_ALL) return          // Do Not Disturb means Jarvis too
        main.post {
            val now = System.currentTimeMillis()
            if (on) news.hear(n, now, GoOffer.device(c).isNotEmpty(), how)?.let { waiting += Waiting(it, now); soon(1200) }
        }
    }

    // ── speaking ─────────────────────────────────────────────────────────────

    private fun say(text: String) { main.post { if (on && text.isNotEmpty()) { notices.addLast(text to System.currentTimeMillis()); soon(0) } } }
    private fun soon(ms: Long) { main.removeCallbacks(pump); main.postDelayed(pump, ms) }

    private val pump: Runnable = Runnable {
        val c = ctx ?: return@Runnable
        if (!on) return@Runnable
        val now = System.currentTimeMillis()
        val still = waiting.isNotEmpty().let { if (it) NotifyService.notes().map { n -> n.key }.toSet() else emptySet() }
        waiting.removeAll { now - it.at > KEEP_MS || it.line.note.key !in still }      // too old, or read on another screen by now
        notices.removeAll { now - it.second > KEEP_MS }
        if (waiting.isEmpty() && notices.isEmpty()) return@Runnable
        if (free(c)) {
            val text = notices.removeFirstOrNull()?.first ?: run {
                val lines = waiting.map { it.line }; waiting.clear()
                last = lines.last().note; lastAt = now
                news.together(lines, GoOffer.device(c).isNotEmpty())
            }
            lastSaid = text; tell()
            Announcer.aside(c, text)
        }
        soon(1500)
    }

    /** Nobody is talking or being recorded: not you, not Jarvis, not somebody on the phone; and no question is waiting for your yes. */
    private fun free(c: Context): Boolean {
        val am = c.getSystemService(AudioManager::class.java)
        val mode = am?.mode ?: AudioManager.MODE_NORMAL
        // While Jarvis listens the phone is in "communication" because of him: then a call shows by its own microphone.
        val calls = am?.activeRecordingConfigurations?.count { it.clientAudioSource == android.media.MediaRecorder.AudioSource.VOICE_COMMUNICATION } ?: 0
        val call = mode == AudioManager.MODE_IN_CALL || mode == AudioManager.MODE_RINGTONE || (if (LiveAudio.running) calls > 1 else mode == AudioManager.MODE_IN_COMMUNICATION)
        return !call && !Interpreter.active && !Lecture.active && !Looking.on && !Announcer.talking && !SoloVoice.talking && LiveAudio.state != LiveAudio.State.SPEAKING &&
            !(LiveAudio.running && !LiveAudio.solo && LiveAudio.wakeMode && LiveAudio.awake) && Hub.questions().isEmpty()
    }

    // ── when to leave ────────────────────────────────────────────────────────

    private val look: Runnable = Runnable { lookNow { } }
    private fun lookSoon() { main.removeCallbacks(look); main.postDelayed(look, 1500) }

    /** Every few minutes, and at the moment itself by an alarm: timers stand still while the phone sleeps in a pocket. */
    fun lookNow(done: () -> Unit) {
        val c = ctx
        if (c == null || !on) return done()
        if (System.currentTimeMillis() - since > LONGEST_MS) { stop(c); return done() }
        main.removeCallbacks(look); main.postDelayed(look, LOOK_MS)
        Solo.background { try { plan(c, fresh = false) } finally { done() } }
    }

    /** Works out the trip to the next event, shows it, and speaks when it is time. Off the main thread. Returns the answer in words. */
    @Synchronized private fun plan(c: Context, fresh: Boolean): String {
        if (!Agenda.allowed(c)) return Agenda.ASK
        val now = Days.now()
        val events = try { Agenda.read(c, LocalDate.now(), 2) } catch (e: Exception) { return "I couldn't read the calendar" }
        val e = LeaveBy.next(events, now) ?: run { clearTrip(); return "Nothing with a place in the next four hours." }
        val from = TriggerEngine.here(c) ?: run { clearTrip(); return "I don't know where the phone is. Allow Location for Jarvis: app menu, PROTOCOLS." }
        val old = trip; val at = System.currentTimeMillis()
        val moved = tripFrom?.let { Places.metres(it.first, it.second, from.first, from.second) > 300 } ?: true
        val t = if (!fresh && old != null && old.event == e && old.how == how && !moved && at - tripAt < 20 * 60_000L) old
            else LeaveBy.plan(Hub.client, e, from, how)?.also { trip = it; tripFrom = from; tripAt = at }
        if (t == null) { clearTrip(); return "You are there already, or I can't find ${GoNews.speakable(e.place).ifEmpty { "the place" }} on the map." }
        val words = LeaveBy.say(t, now)
        if (!on) return words
        val line = "Leave by %02d:%02d · %s".format(t.leave.hour, t.leave.minute, Missed.clip(e.title, 50))
        if (line != leaveLine) { leaveLine = line; tell() }
        if (nudge.due(t, now) && !fresh) say(words)
        val next = listOf(t.leave.minusMinutes(10), t.leave).firstOrNull { it.isAfter(now) }
        if (next != null) try {
            c.getSystemService(AlarmManager::class.java)?.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, next.atZone(ZoneId.systemDefault()).toInstant().toEpochMilli(), alarm(c))
        } catch (x: SecurityException) { }
        return words
    }

    private fun clearTrip() { trip = null; tripFrom = null; if (leaveLine.isNotEmpty()) { leaveLine = ""; tell() } }

    private fun alarm(c: Context): PendingIntent = GoNote.pending(c, GoReceiver.LOOK, "")
}

/** Headphones and cars: which one is there, what the user said about each, and the quiet offer. */
object GoOffer {
    private val HEADPHONES = setOf(AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLUETOOTH_SCO, AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET,
        AudioDeviceInfo.TYPE_USB_HEADSET, AudioDeviceInfo.TYPE_HEARING_AID, AudioDeviceInfo.TYPE_BLE_HEADSET)
    private var watch: AudioDeviceCallback? = null

    private fun name(d: AudioDeviceInfo): String = when (d.type) {
        AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET, AudioDeviceInfo.TYPE_USB_HEADSET -> "headphones"
        else -> d.productName?.toString()?.trim()?.take(40)?.takeIf { it.isNotEmpty() && it != android.os.Build.MODEL } ?: "headphones"
    }

    /** What only the user hears now, or "" when it is the loudspeaker. */
    fun device(c: Context): String = c.getSystemService(AudioManager::class.java)?.getDevices(AudioManager.GET_DEVICES_OUTPUTS)?.firstOrNull { it.type in HEADPHONES }?.let { name(it) }.orEmpty()

    /** Costs nothing while nothing connects. */
    fun attach(c: Context) {
        val am = c.getSystemService(AudioManager::class.java) ?: return
        detach(c)
        val had = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).map { it.id }.toSet()      // Android reports those first: they aren't news
        watch = object : AudioDeviceCallback() {
            override fun onAudioDevicesAdded(added: Array<out AudioDeviceInfo>) { if (added.any { it.isSink && it.type in HEADPHONES && it.id !in had }) check(c) }
            override fun onAudioDevicesRemoved(gone: Array<out AudioDeviceInfo>) { gone.filter { it.isSink && it.type in HEADPHONES }.map { name(it) }.distinct().forEach { GoMode.deviceGone(c, it); GoNote.withdraw(c, it) } }
        }.also { am.registerAudioDeviceCallback(it, Handler(Looper.getMainLooper())) }
    }

    fun detach(c: Context) { watch?.let { c.getSystemService(AudioManager::class.java)?.unregisterAudioDeviceCallback(it) }; watch = null }

    fun check(c: Context) {
        val d = device(c).ifEmpty { return }
        val p = GoMode.sp(c); val car = GoRules.isCar(d); val now = System.currentTimeMillis()
        val how = GoHow.entries.firstOrNull { it.name == p.getString("how_$d", "") } ?: if (car) GoHow.DRIVE else GoHow.WALK
        val wifi = HomeWatch.last?.let { try { JSONObject(it).optBoolean("wifi") } catch (e: Exception) { false } } ?: false
        when (GoRules.offer(GoMode.on, Prefs(c).usable, wifi, car, p.getString("rule_$d", GoRules.ASK)!!, p.getLong("asked_$d", 0L), now)) {
            GoRules.Do.START -> GoMode.start(c, how, d)
            GoRules.Do.OFFER -> { p.edit().putLong("asked_$d", now).apply(); GoNote.offer(c, d, how) }
            GoRules.Do.NOTHING -> Unit
        }
    }

    fun choose(c: Context, device: String, rule: String) = GoMode.sp(c).edit().putString("rule_$device", rule).apply()
}

/** The two quiet notifications: the offer, and that the mode is on, with its END. */
object GoNote {
    private const val CHANNEL = "move"
    private const val ID = 5310

    fun pending(c: Context, action: String, device: String): PendingIntent = PendingIntent.getBroadcast(c, 5320 + listOf(GoReceiver.LOOK, GoReceiver.END, GoReceiver.ALWAYS, GoReceiver.NEVER).indexOf(action),
        Intent(c, GoReceiver::class.java).setAction(action).putExtra("device", device), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    private fun post(c: Context, tag: String, build: (Notification.Builder) -> Unit) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "On the move", NotificationManager.IMPORTANCE_LOW))
        try { nm.notify(tag, ID, Notification.Builder(c, CHANNEL).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN).setOnlyAlertOnce(true).also(build).build()) } catch (e: SecurityException) { }
    }

    fun running(c: Context) {
        c.getSystemService(NotificationManager::class.java)?.cancel("offer", ID)
        post(c, "on") {
            it.setContentTitle("On the move · ${GoMode.how.word}").setContentText("Reading out messages from people, also while locked").setOngoing(true).setContentIntent(GoActivity.pending(c, 1))
                .addAction(Notification.Action.Builder(null, "End", pending(c, GoReceiver.END, "")).build())
        }
    }

    fun offer(c: Context, device: String, how: GoHow) = post(c, "offer") {
        it.setContentTitle("On the move?").setContentText("I can read out messages and say when to leave").setAutoCancel(true).setTimeoutAfter(15 * 60_000L)
            .setContentIntent(GoActivity.pending(c, 2, how))
            .addAction(Notification.Action.Builder(null, "Start", GoActivity.pending(c, 2, how)).build())
            .addAction(Notification.Action.Builder(null, "Always with $device", pending(c, GoReceiver.ALWAYS, device)).locked(c).build())
            .addAction(Notification.Action.Builder(null, "Not with this", pending(c, GoReceiver.NEVER, device)).locked(c).build())
    }

    fun withdraw(c: Context, device: String) { if (GoOffer.device(c) != device) c.getSystemService(NotificationManager::class.java)?.cancel("offer", ID) }
    fun clear(c: Context) { c.getSystemService(NotificationManager::class.java)?.let { it.cancel("on", ID); it.cancel("offer", ID) } }
}

class GoReceiver : BroadcastReceiver() {
    override fun onReceive(c: Context, i: Intent) {
        val app = c.applicationContext; val device = i.getStringExtra("device").orEmpty()
        when (i.action) {
            LOOK -> { val r = goAsync(); GoMode.lookNow { try { r?.finish() } catch (e: Exception) { } } }
            END -> GoMode.stop(app)
            ALWAYS -> { GoOffer.choose(app, device, GoRules.ALWAYS); GoMode.start(app, if (GoRules.isCar(device)) GoHow.DRIVE else GoHow.WALK, device) }
            NEVER -> { GoOffer.choose(app, device, GoRules.NEVER); GoNote.clear(app) }
        }
    }

    companion object {
        const val LOOK = "app.jarvis.assistant.GO_LOOK"
        const val END = "app.jarvis.assistant.GO_END"
        const val ALWAYS = "app.jarvis.assistant.GO_ALWAYS"
        const val NEVER = "app.jarvis.assistant.GO_NEVER"
    }
}
