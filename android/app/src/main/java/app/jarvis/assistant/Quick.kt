package app.jarvis.assistant

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.RemoteInput
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import org.json.JSONObject

/**
 * One way in for everything that runs Jarvis from outside the app — home-screen widget buttons, Quick
 * Settings tiles, the lock-screen controls, launcher shortcuts and automation triggers. An action is either a
 * command for the PC ("Show me my day", "Turn the AC on") or one of the phone's own (local:digest, …; see
 * [Triggers.LOCAL]).
 */
object Quick {
    const val ACTION_RUN = "app.jarvis.assistant.QUICK"
    const val ACTION_ASK = "app.jarvis.assistant.ASK"
    const val EXTRA_CMD = "cmd"
    const val EXTRA_LABEL = "label"
    const val EXTRA_FROM = "from"
    const val KEY_ASK = "ask"
    const val EXTRA_UNLOCKS = "unlocks"
    const val EXTRA_WATCH = "watch"
    /** The label of what an automation runs: that isn't a request of yours. */
    const val TRIGGER = "trigger"

    /** Runs [action]; returns a short line saying what happened (for a toast or a tile's subtitle). */
    fun run(context: Context, action: String, label: String = ""): String {
        val c = context.applicationContext
        val prefs = Prefs(c)
        Telemetry.note("QUICK", (label.ifBlank { Triggers.describeAction(action) }).lowercase().take(48))
        return when (action) {
            "local:digest" -> { DigestNote.post(c, always = true); "Digest posted" }
            "local:digest_clear" -> { DigestNote.clear(c); "Digest cleared" }
            "local:deskmic" -> setDeskMic(c, !prefs.pcSpeakers)
            "local:deskmic_on" -> setDeskMic(c, true)
            "local:deskmic_off" -> setDeskMic(c, false)
            "local:dnd_on", "local:dnd_off" -> PhoneActions.run(c, "dnd", JSONObject().put("on", action == "local:dnd_on")).text
            "local:silent" -> PhoneActions.run(c, "ringer", JSONObject().put("mode", "silent")).text
            "local:ring" -> PhoneActions.run(c, "ringer", JSONObject().put("mode", "normal")).text
            "local:torch" -> {
                val r = PhoneActions.run(c, "flashlight", JSONObject().put("on", !torchOn))
                if (r.ok) { torchOn = !torchOn; HudWidget.refresh(c) }
                r.text
            }
            "local:music" -> {
                val t = NowPlaying.current
                if (t != null) { NowPlaying.press(c, t, if (t.playing) "pause" else "play"); (if (t.playing) "Paused " else "Playing ") + t.words() }
                else NowPlaying.controlOrNull(c, "toggle", "")?.text ?: "Nothing to play"
            }
            "local:quiet" -> PhoneActions.run(c, "dnd", JSONObject().put("on", !quiet(c))).text.also { Handler(Looper.getMainLooper()).postDelayed({ HudWidget.refresh(c) }, 500) }
            "local:ac", "local:ac_on", "local:ac_off" -> {
                val on = if (action == "local:ac") !prefs.acOn else action == "local:ac_on"
                if (Solo.active(c)) return PhoneTools.run(c, "remote", JSONObject().put("device", "ac").put("button", if (on) "on" else "off")).optString("text")
                prefs.acOn = on
                HudWidget.refresh(c)
                send(c, if (on) "Turn the AC on" else "Turn the AC off")
            }
            in Focus.BUTTONS -> Focus.button(c, action).also { LinkService.refresh(c, force = true) }
            else -> if (action.startsWith(Routines.RUN)) Routines.fromButton(c, action.removePrefix(Routines.RUN))
                else if (action.startsWith(Noticed.YES) || action == Noticed.NO) Noticed.button(c, action)
                else if (action.startsWith("local:")) "Unknown action" else send(c, action, label)
        }
    }

    /** The torch, as last heard from Android ([LinkService] listens), whoever switched it. */
    @Volatile var torchOn = false

    fun quiet(c: Context): Boolean = (c.getSystemService(NotificationManager::class.java)?.currentInterruptionFilter ?: 0) > NotificationManager.INTERRUPTION_FILTER_ALL

    private fun send(c: Context, command: String, label: String = ""): String {
        if (!Prefs(c).usable) return "Open Jarvis and set it up first"
        val by = when (label) { TRIGGER -> Hub.By.TRIGGER; "ask" -> Hub.By.WORDS; else -> Hub.By.BUTTON }
        if (Solo.active(c)) { Hub.command(c, command, by); return "On it" }
        return if (Hub.command(c, command, by)) "Sent to Jarvis" else "Queued · sends when the PC is reachable"
    }

    /** Desk-mic mode: the phone listens, the PC's speakers answer. Restarts the audio link if it is running. */
    fun setDeskMic(c: Context, on: Boolean): String {
        Prefs(c).pcSpeakers = on
        if (LiveAudio.running) { LiveAudio.stop(); LiveAudio.start(c) }
        LinkService.refresh(c, force = true)
        HudWidget.refresh(c)
        return if (on) "Desk mic on · PC speakers answer" else "Desk mic off · phone answers"
    }

    /**
     * A broadcast that runs [action]; [code] keeps PendingIntents for different buttons apart. [unlocks]: the button is
     * a notification's and [locked], so Android has already asked for the unlock when this arrives.
     */
    fun pending(c: Context, code: Int, action: String, label: String = "", unlocks: Boolean = false): PendingIntent =
        PendingIntent.getBroadcast(c, 4000 + code, Intent(c, QuickReceiver::class.java).setAction(ACTION_RUN)
            .putExtra(EXTRA_CMD, action).putExtra(EXTRA_LABEL, label).putExtra(EXTRA_UNLOCKS, unlocks && android.os.Build.VERSION.SDK_INT >= 31),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    /** Opens the app on CORE with the microphone on (the same as long-pressing power). */
    fun talk(c: Context, code: Int = 9): PendingIntent =
        PendingIntent.getActivity(c, 5000 + code, Intent(Intent.ACTION_ASSIST).setClass(c, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK), PendingIntent.FLAG_IMMUTABLE)

    /**
     * "Ask Jarvis": type (or, on a smartwatch, dictate) a command right in the notification. [from] says which
     * notification asked, so that one can be updated to stop its spinner. On a locked phone only harmless commands run
     * from it; the copy for a smartwatch ([watch]) takes everything, because a watch on your wrist has its own lock.
     */
    fun askAction(c: Context, from: String, watch: Boolean = false): Notification.Action {
        val input = RemoteInput.Builder(KEY_ASK).setLabel("Ask Jarvis…").build()
        val pi = PendingIntent.getBroadcast(c, if (watch) 4903 else if (from == "link") 4901 else 4902,
            Intent(c, QuickReceiver::class.java).setAction(ACTION_ASK).putExtra(EXTRA_FROM, from).putExtra(EXTRA_WATCH, watch),
            PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)     // RemoteInput fills it in
        return Notification.Action.Builder(null, "Ask", pi).addRemoteInput(input).setAllowGeneratedReplies(true).build()
    }
}

/** With "Ask for an unlock" on, this button works only once the phone is unlocked (Android 12 and later). */
fun Notification.Action.Builder.locked(c: Context): Notification.Action.Builder {
    if (android.os.Build.VERSION.SDK_INT >= 31 && Prefs(c).privateLock) setAuthenticationRequired(true)
    return this
}

class QuickReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.action) {
            Quick.ACTION_RUN -> {
                val action = intent.getStringExtra(Quick.EXTRA_CMD) ?: return
                if (!intent.getBooleanExtra(Quick.EXTRA_UNLOCKS, false) && Locked.blocks(context, action)) {
                    Toast.makeText(context, "Unlock your phone first", Toast.LENGTH_SHORT).show(); return
                }
                val said = Quick.run(context, action, intent.getStringExtra(Quick.EXTRA_LABEL).orEmpty())
                Toast.makeText(context, said, Toast.LENGTH_SHORT).show()
            }
            Quick.ACTION_ASK -> {
                val text = RemoteInput.getResultsFromIntent(intent)?.getCharSequence(Quick.KEY_ASK)?.toString()?.trim().orEmpty()
                val from = intent.getStringExtra(Quick.EXTRA_FROM).orEmpty()
                val command = Triggers.parseAction(text)
                val blocked = text.isNotEmpty() && !intent.getBooleanExtra(Quick.EXTRA_WATCH, false) && Locked.blocks(context, command)
                if (text.isNotEmpty() && !blocked) {
                    if (!Solo.active(context)) Hub.history.addLast(Protocol.Event.Said("user", text)); while (Hub.history.size > 60) Hub.history.removeFirst()
                    Quick.run(context, command, "ask")
                }
                // the notification must be posted again, or its reply box keeps spinning
                if (blocked) {
                    Toast.makeText(context, "Unlock your phone first", Toast.LENGTH_SHORT).show()
                    if (from == "reply") ReplyNote.show(context, "Unlock the phone, then ask again.", "Locked", alert = false) else LinkService.refresh(context, force = true)
                } else if (from == "reply") ReplyNote.show(context, if (text.isEmpty()) "…" else "You: $text", "Sent · waiting for Jarvis", alert = false)
                else LinkService.refresh(context, force = true, heard = text)
            }
        }
    }
}

/**
 * Jarvis's answers as a notification while the app isn't on screen: always after something you started from
 * a widget, tile, the lock screen or a trigger, and for everything with "Replies to lock screen & watch" on.
 * It is an ordinary (not ongoing) notification so smartwatches mirror it, with an Ask box — on Wear OS that
 * box takes your voice, so you can talk to Jarvis from the watch.
 */
object ReplyNote {
    private const val ID = 78
    private const val CHANNEL = "replies"
    @Volatile private var expectUntil = 0L
    private val main = Handler(Looper.getMainLooper())

    /** A command just went out from outside the app: show what comes back for the next 90 seconds. */
    fun expect() { expectUntil = System.currentTimeMillis() + 90_000 }

    fun onSaid(c: Context, e: Protocol.Event.Said) {
        if (e.speaker != "jarvis" || MainActivity.visible || AskActivity.open) return
        val waiting = System.currentTimeMillis() < expectUntil
        if (!waiting && !Prefs(c).replyNotes) return
        show(c, e.text, if (waiting) "Answer" else "Jarvis", alert = true)
    }

    fun show(c: Context, text: String, sub: String, alert: Boolean) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Jarvis replies (lock screen & watch)", NotificationManager.IMPORTANCE_DEFAULT).apply {
            lockscreenVisibility = Notification.VISIBILITY_PRIVATE; setSound(null, null); enableVibration(true)
            vibrationPattern = longArrayOf(0, 40, 60, 40)
        })
        val open = PendingIntent.getActivity(c, 5100, Intent(c, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)
        val n = Notification.Builder(c, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
            .setContentTitle("JARVIS · $sub".uppercase())
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(open).setAutoCancel(true)
            .setOnlyAlertOnce(!alert)
            .setCategory(Notification.CATEGORY_MESSAGE)
            .addAction(Quick.askAction(c, "reply"))
            .addAction(Notification.Action.Builder(null, "Talk", Quick.talk(c, 11)).build())
            .extend(Notification.WearableExtender().addAction(Quick.askAction(c, "reply", watch = true)))
            .build()
        main.post { try { nm.notify(ID, n) } catch (e: SecurityException) { } }
    }
}

/**
 * The digest as a notification: a headline ("12 alerts · 4 apps · 1 call") and one line per app. "Brief me"
 * hands it to Jarvis to read out and say what needs an answer; "Clear" starts the next digest from now.
 */
object DigestNote {
    private const val ID = 79
    private const val CHANNEL = "digest"

    fun summary(c: Context): Digest.Summary = Digest.build(NotifyService.snapshot(), Prefs(c).digestSince)

    fun post(c: Context, always: Boolean = false) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        val s = summary(c)
        if (s.empty && !always) return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Notification digest", NotificationManager.IMPORTANCE_DEFAULT).apply { setSound(null, null) })
        val style = Notification.InboxStyle().setBigContentTitle("SIGNAL DIGEST · ${Digest.headline(s).uppercase()}")
        val lines = if (!NotifyService.enabled(c)) listOf("Give Jarvis notification access (PROTOCOLS) to build a digest")
            else Digest.lines(s).ifEmpty { listOf("Nothing new since the last digest") }
        lines.forEach { style.addLine(it) }
        val brief = "Brief me on my phone notifications: what came in and what needs an answer"
        val clear = PendingIntent.getBroadcast(c, 5201, Intent(c, QuickReceiver::class.java).setAction(Quick.ACTION_RUN)
            .putExtra(Quick.EXTRA_CMD, "local:digest_clear"), PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        val n = Notification.Builder(c, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.AMBER)
            .setContentTitle("Signal digest")
            .setContentText(Digest.headline(s))
            .setStyle(style)
            .setAutoCancel(true)
            .setContentIntent(Quick.talk(c, 12))
            .addAction(Notification.Action.Builder(null, "Brief me", Quick.pending(c, 60, brief, "brief me", unlocks = true)).locked(c).build())
            .addAction(Notification.Action.Builder(null, "Clear", clear).build())
            .build()
        try { nm.notify(ID, n) } catch (e: SecurityException) { }
    }

    fun clear(c: Context) {
        Prefs(c).digestSince = System.currentTimeMillis()
        c.getSystemService(NotificationManager::class.java)?.cancel(ID)
        HudWidget.refresh(c)
    }
}
