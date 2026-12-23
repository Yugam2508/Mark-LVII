package app.jarvis.assistant

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.NoiseSuppressor
import android.util.Base64
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.nio.ByteBuffer
import java.security.MessageDigest

/**
 * What may be asked for aloud while the phone is locked: harmless things ([LockRules]) by anyone, the rest after an
 * unlock. "My voice" lets the owner's voice stand in for the unlock.
 *
 * That is a convenience and not a lock. Measured with 66 people's recordings (single words, their own devices), on two to
 * three seconds of speech it lets about 1 in 1000 other people through and turns the owner away about 1 time in 5
 * to 1 in 10; a recording or a copy of the voice passes. So the unlock is what the app starts with.
 *
 * The profile is 512 numbers, no sound. It is encrypted with a key the phone's hardware keeps ([SecretStore]) and
 * never leaves the phone, the PC's sync included.
 */
object VoiceLock {
    enum class Mode { UNLOCK, VOICE, ANYONE }

    /** Alike enough to be the owner, for a sentence and for a short "yes" right after one. */
    private const val SAME = 0.55f
    private const val SAME_SHORT = 0.40f
    private const val SENTENCE_MS = 1000
    private const val YES_MS = 280
    private const val YES_WITHIN_MS = 60_000L

    const val SAY = "Unlock your phone first."
    private const val PRINT = "voiceprint"
    private const val MODEL = "campplus.onnx"
    private const val FROM = "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_CAM%2B%2B.onnx"
    private const val SHA = "00eddc01af58afef93d870df1138e41711619b4b7c1c505b48106ee003daa833"

    val PHRASES = listOf("Jarvis, what's on my calendar for tomorrow, and do I need to leave early?",
        "Please turn the volume down a bit, then play something quiet while I work.",
        "Remind me on Friday afternoon to send the report and call my family.")

    fun mode(c: Context): Mode = when {
        !Prefs(c).privateLock -> Mode.ANYONE
        Prefs(c).lockedVoice == "anyone" -> Mode.ANYONE
        Prefs(c).lockedVoice == "voice" && known(c) -> Mode.VOICE
        else -> Mode.UNLOCK
    }

    /** Personal things are held back from whoever is speaking now, until an unlock or the right voice. */
    fun withholds(c: Context): Boolean = mode(c) != Mode.ANYONE && Locked.now(c)

    /** For the PC, which answers when this phone is linked: "", "unlock" or "voice" (then its own voice profile decides). */
    fun forPc(c: Context): String = when {
        Prefs(c).pcSpeakers || !withholds(c) -> ""              // as the PC's desk microphone it is the PC you talk to
        mode(c) == Mode.VOICE -> "voice"
        else -> "unlock"
    }

    @Volatile private var refusedAt = 0L

    /** Null when a spoken request may use [tool] now, else the answer to give instead. Can take a moment: not on the main thread. */
    fun refuse(c: Context, tool: String, args: JSONObject, voice: Utterance): JSONObject? {
        if (LockRules.harmlessTool(tool, args) || !withholds(c)) return null
        if (mode(c) == Mode.VOICE && isOwner(c, voice)) return null
        refusedAt = System.currentTimeMillis()
        return JSONObject().put("status", "locked").put("text", "NOT done: the phone is locked, and this is personal. Say only \"$SAY\" The app tells you when it is unlocked.")
    }

    /** May this voice say yes to what is waiting? */
    fun mayConfirm(c: Context, voice: Utterance): Boolean = !withholds(c) || (mode(c) == Mode.VOICE && (isOwner(c, voice) ||
        (System.currentTimeMillis() - ownerAt < YES_WITHIN_MS && voice.ms >= YES_MS && score(c, voice) >= SAME_SHORT)))

    /** Something was refused a moment ago, so an unlock now means it is still wanted. True once. */
    fun wasRefused(): Boolean = (System.currentTimeMillis() - refusedAt < 60_000L).also { refusedAt = 0L }

    // ── is it the owner? ─────────────────────────────────────────────────────

    @Volatile private var ownerAt = 0L
    private var model: VoicePrint? = null

    private fun isOwner(c: Context, voice: Utterance): Boolean =
        (voice.ms >= SENTENCE_MS && score(c, voice) >= SAME).also { if (it) ownerAt = System.currentTimeMillis() }

    private fun score(c: Context, voice: Utterance): Float = try {
        val mine = print(c)
        val now = mine?.let { open(c)?.of(voice.sound()) }
        if (mine == null || now == null) 0f else VoicePrint.alike(mine, now)
    } catch (e: Throwable) { 0f }                                        // can't tell: not the owner

    @Synchronized private fun open(c: Context): VoicePrint? = model ?: file(c).takeIf { it.exists() }?.readBytes()?.takeIf(::good)?.let { VoicePrint(it) }.also { model = it }

    /** A talk begins on a locked phone: have the model ready by the time it is needed. */
    fun prepare(c: Context) { if (mode(c) == Mode.VOICE && Locked.now(c)) Solo.background { try { open(c) } catch (e: Throwable) { } } }
    /** The talk is over; the model takes memory. */
    fun rest() { if (model != null) Solo.background { synchronized(this) { model?.close(); model = null } }; ownerAt = 0L }

    // ── the profile ──────────────────────────────────────────────────────────

    fun known(c: Context): Boolean = SecretStore(c).has(PRINT)
    fun forget(c: Context) { SecretStore(c).set(PRINT, ""); if (Prefs(c).lockedVoice == "voice") Prefs(c).lockedVoice = "unlock"; rest() }

    private fun print(c: Context): FloatArray? = SecretStore(c).get(PRINT).takeIf { it.isNotEmpty() }?.let {
        val b = ByteBuffer.wrap(Base64.decode(it, Base64.NO_WRAP)); FloatArray(b.remaining() / 4) { b.float } }

    private fun keep(c: Context, v: FloatArray): Boolean =
        SecretStore(c).set(PRINT, Base64.encodeToString(ByteBuffer.allocate(v.size * 4).apply { v.forEach { putFloat(it) } }.array(), Base64.NO_WRAP))

    private fun file(c: Context) = File(c.filesDir, MODEL)
    private fun good(b: ByteArray) = MessageDigest.getInstance("SHA-256").digest(b).joinToString("") { "%02x".format(it) } == SHA

    private fun fetch(c: Context): Boolean {
        val f = file(c)
        if (f.exists() && good(f.readBytes())) return true
        val bytes = Hub.client.newCall(Request.Builder().url(FROM).build()).execute().use { if (it.isSuccessful) it.body?.bytes() else null }
        if (bytes == null || !good(bytes)) return false
        val tmp = File(c.filesDir, "$MODEL.part"); tmp.writeBytes(bytes)
        return tmp.renameTo(f)
    }

    @Volatile var learning = false
        private set

    /** Listens while the owner reads [PHRASES]. [step] says how it goes, [done] how it ended (null: learnt); both off the main thread. */
    fun learn(c: Context, step: (String) -> Unit, done: (String?) -> Unit) {
        if (learning) return
        learning = true
        Solo.background {
            val listening = LiveAudio.running
            val trouble = try {
                step("Fetching the voice model (28 MB, once)…")
                if (Locked.now(c)) SAY
                else if (!fetch(c)) "The voice model didn't arrive. Is the phone online?"
                else { if (listening) LiveAudio.stop(); listen(c, step) }
            } catch (e: Throwable) { "It didn't work: ${e.message}" }
            learning = false; rest()
            if (listening) LinkService.start(c, listen = true)
            done(trouble)
        }
    }

    @SuppressLint("MissingPermission")
    private fun listen(c: Context, step: (String) -> Unit): String? {
        if (c.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) != android.content.pm.PackageManager.PERMISSION_GRANTED) return "Allow the microphone first."
        val parts = ArrayList<ByteArray>()
        // The same source as the conversation, or the profile would fit a microphone that sounds different.
        val rec = AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, 16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, 16000)
        try {
            if (rec.state != AudioRecord.STATE_INITIALIZED) return "Another app is using the microphone."
            if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(rec.audioSessionId)?.enabled = true
            rec.startRecording()
            val until = System.currentTimeMillis() + 60_000L
            var u = Utterance(); val buf = ByteArray(1280); var told = -1
            while (parts.size < PARTS && System.currentTimeMillis() < until) {
                val n = rec.read(buf, 0, buf.size)
                if (n <= 0) return "The microphone stopped."
                u.add(buf.copyOf(n), Protocol.rms(buf, n))
                if (u.ms >= PART_MS) { parts += u.sound(); u = Utterance() }
                val pct = (parts.size * PART_MS + u.ms) * 100 / (PARTS * PART_MS)
                if (pct / 10 != told) { told = pct / 10; step("Read these aloud, as you would talk to Jarvis · $pct%") }
            }
        } finally { try { rec.stop() } catch (e: Exception) { }; rec.release() }
        if (parts.size < PARTS) return "I heard too little. Hold the phone closer and try again."
        val prints = open(c)?.let { m -> parts.mapNotNull { m.of(it) } }.orEmpty()
        val v = Profile.from(prints) ?: return "The recordings differ too much, perhaps from noise or a second voice. Try again somewhere quiet."
        return if (keep(c, v)) null else "The phone wouldn't store it safely, so nothing was kept."
    }

    private const val PARTS = 5
    private const val PART_MS = 2400

    /** One profile out of several samples, or null when they aren't plainly one person. */
    object Profile {
        fun from(prints: List<FloatArray>): FloatArray? {
            if (prints.size < 3) return null
            val all = VoicePrint.mean(prints)
            return all.takeIf { prints.all { p -> VoicePrint.alike(p, all) >= 0.6f } }
        }
    }
}
