package app.jarvis.assistant

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Handler
import android.os.Looper
import org.json.JSONObject

/**
 * Moving the conversation between the PC and this phone, and the front door for everything the two do together
 * ([FileDrop], [NowPlaying]). One conversation, two places: the last lines always travel with it.
 *
 *   take_over   the PC says "carry on on my phone": this phone becomes the microphone and speaker. Android doesn't
 *               let an app open the microphone from the background, so then a notification asks for one tap.
 *   hand_back   the conversation is at the PC now: the phone stops listening. "desk": that PC has no microphone, so the
 *               phone stays its microphone and only the voice moves to the PC's speakers.
 *   [carryOnPc] the user asks for that here, also while the phone was answering by itself. The PC answers with hand_back.
 */
object LinkActions {
    val abilities = listOf("take_over", "hand_back") + FileDrop.abilities + NowPlaying.abilities
    private const val NOTE = 91
    private val main by lazy { Handler(Looper.getMainLooper()) }

    fun run(c: Context, action: String, a: JSONObject): PhoneActions.Result = when (action) {
        "take_over" -> takeOver(c.applicationContext, a)
        "hand_back" -> handBack(c.applicationContext, a.optBoolean("desk"))
        in FileDrop.abilities -> FileDrop.run(c, action, a)
        in NowPlaying.abilities -> NowPlaying.run(c, action, a)
        else -> PhoneActions.Result(false, "Unknown")
    }

    /** "User: …" and "Jarvis: …" as the PC writes them. */
    fun lines(a: org.json.JSONArray?): List<Protocol.Event.Said> = (0 until (a?.length() ?: 0)).mapNotNull { i ->
        val s = a!!.optString(i).replace(Regex("\\s+"), " ").trim(); val text = s.substringAfter(": ", "").trim()
        if (text.isEmpty()) null else Protocol.Event.Said(if (s.startsWith("User:")) "user" else "jarvis", text)
    }

    private fun takeOver(c: Context, a: JSONObject): PhoneActions.Result {
        Hub.adopt(lines(a.optJSONArray("turns")))
        if (c.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED)
            return PhoneActions.Result(false, "Jarvis may not use the phone's microphone yet. Open the app and allow it")
        val p = Prefs(c)
        val desk = p.pcSpeakers
        p.pcSpeakers = false
        LiveAudio.wakeSoon()
        if (LiveAudio.running || MainActivity.visible) {
            p.openMic = true
            main.post {
                if (LiveAudio.running && desk) { LiveAudio.stop(); LiveAudio.start(c) }      // it was only the microphone until now
                else if (LiveAudio.running) LiveAudio.wakeNow()
                else LinkService.start(c, listen = true)
            }
            return PhoneActions.Result(true, "Listening on the phone", JSONObject().put("listening", true))
        }
        val nm = c.getSystemService(NotificationManager::class.java)
        nm?.createNotificationChannel(NotificationChannel("carry_on", "Carry on here", NotificationManager.IMPORTANCE_HIGH))
        val n = Notification.Builder(c, "carry_on").setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN)
            .setContentTitle("Carry on here").setContentText("Tap to go on talking to Jarvis on this phone")
            .setContentIntent(Quick.talk(c, 13)).setAutoCancel(true).setTimeoutAfter(LiveAudio.WAKE_SOON_MS).build()
        try { nm?.notify(NOTE, n) } catch (e: SecurityException) { }
        if (nm?.areNotificationsEnabled() != true) return PhoneActions.Result(false, "Open Jarvis on the phone to carry on there; it may not show notifications")
        return PhoneActions.Result(true, "Waiting for a tap on the phone", JSONObject().put("listening", false))
    }

    /** The last lines said here, as the PC writes them. They only matter when a hub passes them on: a PC linked to this
     *  phone has them already. */
    private fun said() = org.json.JSONArray(Solo.lines(12).map { (if (it.first == "user") "User: " else "Jarvis: ") + it.second.take(500) })

    private fun handBack(c: Context, desk: Boolean): PhoneActions.Result {
        // A phone that answers everything by itself can't be the PC's microphone, and Android keeps the microphone
        // closed for an app that is neither listening already nor on the screen.
        val lines = if (Solo.active(c)) said() else null
        val stay = desk && !Solo.active(c) && (LiveAudio.running || MainActivity.visible)
        main.post {
            if (stay) {
                Quick.setDeskMic(c, true)
                if (LiveAudio.running) LiveAudio.wakeSoon() else { Prefs(c).openMic = true; LiveAudio.wakeSoon(); LinkService.start(c, listen = true) }
            } else {
                if (LiveAudio.solo) LiveAudio.sleepNow()
                LiveAudio.stop()
                LinkService.refresh(c, force = true)
            }
        }
        return PhoneActions.Result(true, if (stay) "The phone is the PC's microphone now" else "The phone stopped listening", JSONObject().put("desk", stay).apply { if (lines != null) put("turns", lines) })
    }

    /** Go on at the PC: it gets what was said here, takes the microphone back and speaks up. Returns a line for the user. */
    fun carryOnPc(context: Context): String {
        if (!Hub.files) return "Your PC isn't reachable right now"
        main.post {
            if (LiveAudio.solo) LiveAudio.sleepNow()             // puts what was just said on record first
            Hub.shareMemory()
            Hub.sendRaw(JSONObject().put("type", "carry_on_here").apply { if (Solo.active(context)) put("turns", said()) }.toString())
        }
        return "Carrying on at your PC"
    }
}
