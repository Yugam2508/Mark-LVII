package app.jarvis.assistant

import android.content.Context

/** The little the app remembers: which PC, and the token that lets this phone back in. */
class Prefs(context: Context) {
    private val app = context.applicationContext
    private val sp = app.getSharedPreferences("jarvis", Context.MODE_PRIVATE)

    /**
     * The PC's address: what was paired with, else the one baked into this build.
     * To bake yours in, put it in android/app/src/main/assets/default_address.txt (git-ignored, so
     * your address stays out of the public repository) and rebuild — then the app never asks.
     */
    val defaultAddress: String by lazy {
        try {
            val text = app.assets.open("default_address.txt").bufferedReader().use { it.readText() }
            Protocol.parseAddress(text)?.baseUrl ?: ""
        } catch (e: Exception) {
            ""
        }
    }

    var baseUrl: String
        get() = (sp.getString("base", "") ?: "").ifEmpty { defaultAddress }
        set(v) = sp.edit().putString("base", v).apply()

    /** When this phone was linked to [baseUrl] (epoch ms), by hand or by following the home; 0 = before this was kept. */
    var pairedAt: Long
        get() = sp.getLong("pairedAt", 0L)
        set(v) = sp.edit().putLong("pairedAt", v).apply()

    /** False while the linked computer is a hub that only looks after the home (a Raspberry Pi): it has no voice, no
     *  mail and no files, so the phone answers by itself. Kept, so that a new link doesn't start with the wrong one. */
    var hubTalks: Boolean
        get() = sp.getBoolean("hubTalks", true)
        set(v) = sp.edit().putBoolean("hubTalks", v).apply()

    /** That hub passes files on to the PC in use (core/home/phone_relay.py). */
    var hubFiles: Boolean
        get() = sp.getBoolean("hubFiles", false)
        set(v) = sp.edit().putBoolean("hubFiles", v).apply()

    var deviceToken: String
        get() = sp.getString("device", "") ?: ""
        set(v) = sp.edit().putString("device", v).apply()

    /** Keep the microphone open and listening (no button). */
    var openMic: Boolean
        get() = sp.getBoolean("openMic", true)
        set(v) = sp.edit().putBoolean("openMic", v).apply()

    /** Let Jarvis hear you while it speaks (needs the phone's echo cancellation; turn off if it hears itself). */
    var duplex: Boolean
        get() = sp.getBoolean("duplex", true)
        set(v) = sp.edit().putBoolean("duplex", v).apply()

    /** Wait for "Hey Jarvis" before anything heard reaches Jarvis (the PC listens for it). */
    /** Desk-mic mode: the phone listens, the PC's speakers answer (for a PC without a good microphone). */
    var pcSpeakers: Boolean
        get() = sp.getBoolean("pcSpeakers", false)
        set(v) = sp.edit().putBoolean("pcSpeakers", v).apply()

    var wakeWord: Boolean
        get() = sp.getBoolean("wakeWord", true)
        set(v) = sp.edit().putBoolean("wakeWord", v).apply()

    /** A short chime and buzz when Jarvis wakes up. */
    var chime: Boolean
        get() = sp.getBoolean("chime", true)
        set(v) = sp.edit().putBoolean("chime", v).apply()

    /** Send the microphone only while someone talks (saves mobile data and battery). */
    var saveData: Boolean
        get() = sp.getBoolean("saveData", true)
        set(v) = sp.edit().putBoolean("saveData", v).apply()

    /** Every Jarvis reply also as a notification while the app isn't on screen (lock screen, smartwatch). */
    var replyNotes: Boolean
        get() = sp.getBoolean("replyNotes", false)
        set(v) = sp.edit().putBoolean("replyNotes", v).apply()

    /** How long answers are ([Moment.LENGTHS]), the same as on the PC. */
    var answerLength: String
        get() = sp.getString("answerLength", "brief") ?: "brief"
        set(v) = sp.edit().putString("answerLength", v).apply()

    /** Whisper back, be short when rushed, speak up in noise ([Moment]). */
    var fitMoment: Boolean
        get() = sp.getBoolean("fitMoment", true)
        set(v) = sp.edit().putBoolean("fitMoment", v).apply()

    /** "Be quiet until morning", said on this phone (epoch ms). */
    var quietUntil: Long
        get() = sp.getLong("quietUntil", 0L)
        set(v) = sp.edit().putLong("quietUntil", v).apply()

    /** The PC's quiet hours, HH:MM; empty for none. */
    var quietFrom: String
        get() = sp.getString("quietFrom", "23:00") ?: ""
        set(v) = sp.edit().putString("quietFrom", v).apply()
    var quietTo: String
        get() = sp.getString("quietTo", "07:00") ?: ""
        set(v) = sp.edit().putString("quietTo", v).apply()

    /** What was wished here about the last few and the PC hasn't heard yet. */
    var styleNews: org.json.JSONObject?
        get() = sp.getString("styleNews", null)?.let { try { org.json.JSONObject(it) } catch (e: Exception) { null } }
        set(v) = sp.edit().putString("styleNews", v?.toString()).apply()

    /** What the AC was last told (the IR blaster can't read it back): for the AC tile and widget button. */
    var acOn: Boolean
        get() = sp.getBoolean("acOn", false)
        set(v) = sp.edit().putBoolean("acOn", v).putLong("acAt", System.currentTimeMillis()).apply()

    /** When this phone last sent the AC something (epoch ms); 0 = never, so [acOn] means nothing yet. */
    val acAt: Long get() = sp.getLong("acAt", 0L)

    /** Notice what you ask for regularly and offer to do it ([Noticed]). */
    var noticing: Boolean
        get() = sp.getBoolean("noticing", true)
        set(v) = sp.edit().putBoolean("noticing", v).apply()

    /** Run the home routines' phone steps here at their times while no PC is on ([Routines]). */
    var phoneRoutines: Boolean
        get() = sp.getBoolean("phoneRoutines", true)
        set(v) = sp.edit().putBoolean("phoneRoutines", v).apply()

    /** Where the weather is for when the phone doesn't know where it is; from the PC's settings. */
    var homeCity: String
        get() = sp.getString("homeCity", "") ?: ""
        set(v) = sp.edit().putString("homeCity", v).apply()

    /** When a PC last sent its memory over the link (epoch ms). */
    var pcHeardAt: Long
        get() = sp.getLong("pcHeardAt", 0L)
        set(v) = sp.edit().putLong("pcHeardAt", v).apply()

    /** The widget's buttons, in order (ids from [Deck.KEYS]). */
    var widgetKeys: List<String>
        get() = (sp.getString("widgetKeys", "") ?: "").split(',').filter { it.isNotEmpty() }
        set(v) = sp.edit().putString("widgetKeys", v.joinToString(",")).apply()

    /** On a locked phone only harmless things work without an unlock ([Locked]), and replies follow Android's own setting for sensitive notifications. */
    var privateLock: Boolean
        get() = sp.getBoolean("privateLock", true)
        set(v) = sp.edit().putBoolean("privateLock", v).apply()

    /** Personal things asked for aloud on a locked phone ([VoiceLock]): after an "unlock", for my "voice", or for "anyone". */
    var lockedVoice: String
        get() = sp.getString("lockedVoice", "unlock") ?: "unlock"
        set(v) = sp.edit().putString("lockedVoice", v).apply()

    /** The battery's full charge in microampere hours, as [PowerLog] learnt it; 0 when unknown. */
    var fullCharge: Long
        get() = sp.getLong("fullCharge", 0L)
        set(v) = sp.edit().putLong("fullCharge", v).apply()

    /** How large the app's small text is drawn: 0 as designed first, 1 standard, 2 large. */
    var textSize: Int
        get() = sp.getInt("textSize", 1)
        set(v) = sp.edit().putInt("textSize", v.coerceIn(0, 2)).apply()

    /** The automation triggers, as JSON (see [Triggers]). */
    var triggers: List<Triggers.Rule>
        get() = Triggers.fromJson(sp.getString("triggers", "[]"))
        set(v) = sp.edit().putString("triggers", Triggers.toJson(v)).apply()

    /** The notification digest covers what arrived after this (epoch ms). */
    var digestSince: Long
        get() = sp.getLong("digestSince", 0L)
        set(v) = sp.edit().putLong("digestSince", v).apply()

    fun lastFired(id: String): Long = sp.getLong("fired_$id", 0L)
    fun setFired(id: String, at: Long) = sp.edit().putLong("fired_$id", at).apply()

    // ── the phone on its own (Solo.kt) ──

    /** Clear spoken commands run by rule, heard by the phone's own speech recognition. */
    var quickVoice: Boolean
        get() = sp.getBoolean("quickVoice", true)
        set(v) = sp.edit().putBoolean("quickVoice", v).apply()

    /** Always answer from the phone, even while the PC is reachable. */
    var phoneOnly: Boolean
        get() = sp.getBoolean("phoneOnly", false)
        set(v) = sp.edit().putBoolean("phoneOnly", v).apply()

    /** What Jarvis calls you; empty = the name in its memory. */
    var userName: String
        get() = sp.getString("userName", "") ?: ""
        set(v) = sp.edit().putString("userName", v).apply()

    /** Jarvis's Gemini voice, the same as on the PC once they have synced. */
    var voice: String
        get() = sp.getString("voice", "Charon") ?: "Charon"
        set(v) = sp.edit().putString("voice", v).apply()

    /** Remote codes for the IR blaster, copied from the PC or saved here: {"ac": {"on": code}, "tv": {…}}. */
    var irCodes: org.json.JSONObject
        get() = try { org.json.JSONObject(sp.getString("irCodes", "{}") ?: "{}") } catch (e: Exception) { org.json.JSONObject() }
        set(v) = sp.edit().putString("irCodes", v.toString()).apply()

    var memorySyncedAt: Long
        get() = sp.getLong("memorySyncedAt", 0L)
        set(v) = sp.edit().putLong("memorySyncedAt", v).apply()

    /** Things asked for on the phone that only the PC can do, waiting for it (JSON list of commands). */
    var pcQueue: org.json.JSONArray
        get() = try { org.json.JSONArray(sp.getString("pcQueue", "[]")) } catch (e: Exception) { org.json.JSONArray() }
        set(v) = sp.edit().putString("pcQueue", v.toString()).apply()

    /** The Gemini key is on this phone, so Jarvis works without a PC. */
    val hasKey: Boolean get() = SecretStore(app).has(SecretStore.GEMINI)

    /** There is a Jarvis to talk to: a PC, or this phone by itself. */
    val usable: Boolean get() = paired || hasKey

    val paired: Boolean get()= baseUrl.isNotEmpty() && deviceToken.isNotEmpty()

    /** A first run that can connect by itself: an address is known and no phone token yet. */
    val canAutoConnect: Boolean get() = defaultAddress.isNotEmpty() && deviceToken.isEmpty()

    /** The PC forgot this phone: drop the token but keep the address, so only a new key is needed. */
    fun forgetDevice() = sp.edit().remove("device").apply()

    fun forget() = sp.edit().remove("base").remove("device").apply()

    /** The home time zone ("Asia/Singapore") and how to say it, for the time at home while travelling (TravelNote). */
    var homeZone: String
        get() = sp.getString("homeZone", "") ?: ""
        set(v) = sp.edit().putString("homeZone", v).apply()

    var homeName: String
        get() = sp.getString("homeName", "") ?: ""
        set(v) = sp.edit().putString("homeName", v).apply()

    /** The time zone the last travel note was about ("" when the phone is on home time). */
    var travelZone: String
        get() = sp.getString("travelZone", "") ?: ""
        set(v) = sp.edit().putString("travelZone", v).apply()
}
