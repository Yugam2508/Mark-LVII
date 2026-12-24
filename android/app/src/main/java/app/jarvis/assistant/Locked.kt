package app.jarvis.assistant

import android.app.Activity
import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.os.Bundle

/**
 * What the buttons, tiles and boxes outside the app may do while the phone is locked. With "Ask for an unlock" on
 * (PROTOCOLS, Display & lock screen; on unless switched off) only harmless things run; the rest waits for an unlock,
 * because whoever holds the phone could press them. What is said aloud follows [VoiceLock]. Automation triggers
 * aren't covered, since nobody presses those.
 */
object Locked {
    /** The phone needs its PIN, pattern, face or finger now. False when it has none, or while Smart Lock keeps it open. */
    fun now(c: Context): Boolean = c.getSystemService(KeyguardManager::class.java)?.isDeviceLocked == true

    /** Someone at a locked phone, with the setting on. */
    fun guarded(c: Context): Boolean = Prefs(c).privateLock && now(c)

    fun blocks(c: Context, action: String): Boolean = !LockRules.harmless(action) && guarded(c)
}

/** Which actions are harmless. No Android types: unit-tested. */
object LockRules {
    private val LOCAL = setOf("local:torch", "local:quiet", "local:dnd_on", "local:dnd_off", "local:silent", "local:ring",
        "local:music", "local:ac", "local:ac_on", "local:ac_off") + Focus.BUTTONS
    private val SETTINGS = Regex("(?:volume|brightness|media)_.+|mute|unmute")

    /**
     * True for the torch, music, sound, the AC, room lights, timers and reminders, sums and the time. Whatever sends,
     * calls, opens or closes something on a PC, or answers with anything personal is not; nor is what no rule knows.
     */
    fun harmless(action: String): Boolean {
        val a = action.trim()
        if (a.startsWith("local:")) return a in LOCAL
        val q = CommandRules.match(a) ?: return false
        return when (q.tool) {
            "", "reminder", "aircon", "physics_calc", "focus_guard" -> true
            "computer_settings" -> SETTINGS.matches(q.args["action"].toString())
            "home_assistant" -> Regex("\\b(?:lights?|lamps?)$", RegexOption.IGNORE_CASE).containsMatchIn(q.args["target"].toString())
            else -> false
        }
    }

    private val ANYONE = setOf("web_search", "answer_call", "decline_call", "alarm", "timer", "weather", "media", "volume", "ringer", "dnd",
        "flashlight", "status", "phone_health", "charge_alert", "remote", "remotes", "lock", "now_playing")

    /** The same line for the phone's own tools ([PhoneTools]). A reminder at a place would say where home is. */
    fun harmlessTool(tool: String, args: org.json.JSONObject): Boolean =
        tool.isEmpty() || tool in ANYONE || (tool == "world_clock" && !args.optString("action").trim().equals("home", true)) || (tool == "reminder_add" && args.optString("place").isBlank()) ||
            (tool == "note" && args.optString("action") == "add") || (tool == "on_the_move" && args.optString("action") == "stop") ||
            (tool == "focus" && args.optString("action") in setOf("start", "stop"))
}

/** Asks for the unlock, then opens Jarvis listening: for the assistant button pressed on a locked phone. Shows nothing itself. */
class UnlockActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val k = getSystemService(KeyguardManager::class.java)
        if (k == null || !k.isKeyguardLocked) { go(); return }
        k.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
            override fun onDismissSucceeded() = go()
            override fun onDismissCancelled() = finish()
            override fun onDismissError() = finish()
        })
    }

    private fun go() {
        startActivity(Intent(Intent.ACTION_ASSIST).setClass(this, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        finish()
    }
}
