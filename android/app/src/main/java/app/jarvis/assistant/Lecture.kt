package app.jarvis.assistant

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaRecorder
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.VibrationEffect
import android.provider.MediaStore
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.RandomAccessFile
import java.util.Base64
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * "Take notes of this lecture" on the phone alone. While it records, a red sign stays in the notifications, on the lock
 * screen and on every tab of the app, and Jarvis neither listens nor speaks. When it ends the notes are made with the
 * phone's Gemini key and go to the PC's "Lectures and meetings" folder as soon as a PC is there (POST /api/lecture).
 *
 * The sound becomes words on this phone (Android's own recognition, [QuickEar]), so nobody's voice leaves it. A phone
 * that can't do that says so when it starts, and sends the sound to Gemini after the end. If the phone's recognition
 * breaks off half-way, nothing is sent: the user is asked.
 *
 * Everything is on disk first, in this app's private storage (no backup, no sync): one folder for each recording with
 * job.json, sound.pcm, words.txt and notes.md. So whatever ends the app, [goOn] carries on from there. The sound is
 * deleted as soon as its words are written down, unless it is to be kept.
 */
object Lecture {
    const val ABILITY = "lecture_notes"
    private const val MAX_HOURS = 6
    private const val QUIET_MS = 15 * 60_000L         // a break between two halves is not the end
    private const val KEEP_FREE = 300L * 1024 * 1024
    private const val GEMINI_PIECE = 5 * 60 * LectureRules.SECOND
    private const val NOTE = 95
    private const val CHANNEL = "lecture"
    private const val ASK_OTHERS = "Ask the others if they are fine with it."

    /** One recording, as it is on disk. */
    class Job(val dir: File, val o: JSONObject) {
        val sound get() = File(dir, "sound.pcm")
        val words get() = File(dir, "words.txt")
        val notes get() = File(dir, "notes.md")
        val kind: String get() = o.optString("kind", "lecture")
        val title: String get() = o.optString("title").ifEmpty { kind.replaceFirstChar { it.uppercase() } }
        val started get() = o.optLong("started")
        val ended get() = o.optLong("ended")
        val gemini get() = o.optString("way") == LectureRules.GEMINI
        val state: String get() = o.optString("state")

        @Synchronized fun put(vararg p: Pair<String, Any>) {
            p.forEach { (k, v) -> o.put(k, v) }
            val tmp = File(dir, "job.tmp")
            FileOutputStream(tmp).use { it.write(o.toString().toByteArray()); it.fd.sync() }
            if (!tmp.renameTo(File(dir, "job.json"))) throw java.io.IOException("the phone's storage refused it")
        }
        @Synchronized fun drop(k: String) { o.remove(k) }
        fun name() = "$kind notes".replaceFirstChar { it.uppercase() } + if (o.optString("title").isEmpty()) "" else ": $title"
    }

    // States: RECORDING, HEARING (to words), WRITING (to notes), STUCK (the user must choose), MADE
    private const val RECORDING = "recording"
    private const val HEARING = "hearing"
    private const val WRITING = "writing"
    private const val STUCK = "stuck"
    private const val MADE = "made"

    @Volatile private var now: Job? = null
    @Volatile private var talkAt = 0L
    @Volatile private var micOver = CountDownLatch(0)  // the last second is on disk
    private var resume = false                         // Jarvis was listening before
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor { Thread(it, "jarvis-lecture").apply { isDaemon = true } }
    private val sending = Executors.newSingleThreadExecutor { Thread(it, "jarvis-lecture-pc").apply { isDaemon = true } }

    /** The microphone belongs to a recording now. */
    val active: Boolean get() = now != null

    /** "lecture", "meeting" and so on, while one is being recorded. */
    val what: String get() = now?.kind.orEmpty()

    /** For the top of the app: what is being recorded and for how long, or "". */
    fun line(): String = now?.let { "RECORDING ${it.kind.uppercase()}  ${LectureRules.clock(System.currentTimeMillis() - it.started)}" }.orEmpty()

    // ── swapped by tests ─────────────────────────────────────────────────────

    interface Mic { fun read(into: ByteArray): Int; fun close() }
    var openMic: () -> Mic? = ::phoneMic
    var canHear: (Context) -> Boolean = { QuickEar.usable(it) }
    /** The words in [pcm]: "" for none, null when there was an error or nothing was understood. */
    var hear: (Context, ByteArray) -> String? = ::hearHere
    var squeeze: (ByteArray) -> Pair<ByteArray, String> = { pcm -> aac(pcm)?.let { it to "audio/aac" } ?: (LectureRules.wav(pcm) to "audio/wav") }
    var again: Long = 5 * 60_000L
    var pause = 2000L

    // ── the tool ─────────────────────────────────────────────────────────────

    fun run(context: Context, a: JSONObject): PhoneActions.Result {
        val c = context.applicationContext
        return when (a.optString("action")) {
            "start" -> start(c, a)
            "stop" -> if (stop(c)) PhoneActions.Result(true, "Stopped recording. I'll make the notes and tell you when they're ready.") else PhoneActions.Result(false, "Nothing is being recorded on the phone")
            "keep_sound" -> now?.let { it.put("keep" to true); PhoneActions.Result(true, "The sound will be kept in Download/Jarvis") }
                ?: PhoneActions.Result(false, "Nothing is being recorded. The sound of earlier notes was deleted once it was written down")
            "read" -> read(c, a.optString("title"))
            "retry" -> {
                val left = jobs(c).filter { it !== now && it.state != MADE }
                if (left.isEmpty()) return PhoneActions.Result(true, "Every recording on the phone has its notes")
                QuickEar.again()
                left.filter { it.state == STUCK }.forEach { it.put("state" to HEARING, "way" to if (a.optBoolean("use_gemini") && !Solo.automatic) LectureRules.GEMINI else LectureRules.HERE) }
                goOn(c)
                PhoneActions.Result(true, "Trying again now. I'll tell you when the notes are ready")
            }
            else -> {
                val left = jobs(c).count { it !== now && it.state != MADE }; val pc = jobs(c).count { it.state == MADE && !it.o.optBoolean("sent") }
                PhoneActions.Result(true, listOfNotNull(now?.let { "Recording a ${it.kind} for ${LectureRules.clock(System.currentTimeMillis() - it.started)}" } ?: "Not recording",
                    "$left still without notes".takeIf { left > 0 }, "$pc waiting for the PC".takeIf { pc > 0 }).joinToString(". "))
            }
        }
    }

    @Synchronized private fun start(c: Context, a: JSONObject): PhoneActions.Result {
        fun no(s: String) = PhoneActions.Result(false, s)
        if (Solo.automatic) return no("Recording never starts by itself. Say take notes when you want it")   // a trigger went off: nobody asked just now
        if (now != null) return no("It is recording already. Say stop taking notes first")
        if (Interpreter.active) return no("The microphone is busy interpreting. Say stop to end that first")
        if (c.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return no("Allow the microphone for Jarvis on the phone first")
        if (c.getSystemService(NotificationManager::class.java)?.areNotificationsEnabled() == false) return no("Allow notifications for Jarvis first: that is where the phone shows that it is recording")
        if (root(c).usableSpace < 2 * KEEP_FREE) return no("There isn't enough free space on the phone")
        val here = canHear(c)
        if (!here && !Prefs(c).hasKey) return no("This phone can't turn speech into words by itself, and it has no Gemini key to do it with. Add one under PROTOCOLS, Phone brain")
        val kind = a.optString("kind").lowercase().let { if (it in LectureRules.KINDS) it else "lecture" }
        val at = System.currentTimeMillis()
        val job = Job(File(root(c), "$at").apply { mkdirs() }, JSONObject().put("kind", kind).put("title", a.optString("title").trim().replace(Regex("\\s+"), " ").take(120)))
        try { job.put("started" to at, "way" to if (here) LectureRules.HERE else LectureRules.GEMINI, "keep" to a.optBoolean("keep_sound"), "state" to RECORDING) }
        catch (e: Exception) { job.dir.deleteRecursively(); return no("The phone's storage refused it") }
        now = job; talkAt = at; micOver = CountDownLatch(1); resume = LiveAudio.running
        main.post {
            LiveAudio.stop()
            try { LinkService.start(c, listen = true) } catch (e: Exception) { }
            LinkService.refresh(c, force = true)
            val over = micOver
            Thread({ try { record(c, job) } finally { over.countDown() } }, "jarvis-lecture-mic").start()
        }
        buzz(c, 40, 80, 40)
        if (here) worker.execute { listen(c, job) }
        return PhoneActions.Result(true, "Recording this $kind. $ASK_OTHERS " + (if (here) "The sound stays on this phone and is deleted once it is written down. " else
            "This phone can't turn speech into words by itself, so the sound goes to Gemini when you stop. ") + (if (here) "Press STOP or say \"stop taking notes\" when it's over." else "Press STOP when it's over."))
    }

    /** Ends the recording; the notes follow. False when there was none. Safe from any thread. */
    @Synchronized fun stop(context: Context, why: String = ""): Boolean {
        val c = context.applicationContext; val job = now ?: return false
        try { job.put("ended" to System.currentTimeMillis(), "state" to HEARING) } catch (e: Exception) { job.o.put("ended", System.currentTimeMillis()).put("state", HEARING) }
        now = null
        buzz(c, 120)
        if (why.isNotEmpty()) note(c, "Recording ended", why)
        main.post {
            try { LinkService.start(c, listen = resume) } catch (e: Exception) { }
            LinkService.refresh(c, force = true)
        }
        goOn(c)
        return true
    }

    // ── recording ────────────────────────────────────────────────────────────

    private fun phoneMic(): Mic? {
        val min = AudioRecord.getMinBufferSize(LectureRules.RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        // Not the source for calls: that one is made to drop everything but a voice close by.
        val r = try { AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION, LectureRules.RATE, AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT, maxOf(min, LectureRules.SECOND * 4)) } catch (e: Exception) { return null }
        if (r.state != AudioRecord.STATE_INITIALIZED) { r.release(); return null }
        try { r.startRecording() } catch (e: Exception) { r.release(); return null }
        return object : Mic {
            override fun read(into: ByteArray) = r.read(into, 0, into.size)
            override fun close() { try { r.stop() } catch (e: Exception) { }; r.release() }
        }
    }

    private fun record(c: Context, job: Job) {
        var mic: Mic? = null; var why = ""; var misses = 0
        val buf = ByteArray(LectureRules.SECOND); var silent = true; var got = 0L
        val lately = ArrayDeque<Float>()
        try {
            FileOutputStream(job.sound, true).use { out ->
                while (now === job) {
                    val n = (mic ?: openMic().also { mic = it })?.read(buf) ?: -1
                    if (n <= 0) {                                    // a call or another app has it: it comes back
                        mic?.close(); mic = null
                        if (got == 0L && ++misses >= 5) { why = "The phone's microphone couldn't be opened"; break }
                        Thread.sleep(pause); continue
                    }
                    out.write(buf, 0, n); got += n
                    if (silent) silent = (0 until n).all { buf[it].toInt() == 0 }
                    // Android gives a background app silence instead of an error.
                    if (silent && got >= 8L * LectureRules.SECOND) { why = "Android gives Jarvis no sound right now. Open the app, check that the microphone isn't switched off, and start again"; break }
                    LectureRules.levels(buf, n).forEach { lately.addLast(it) }
                    while (lately.size > 100) lately.removeFirst()
                    val t = System.currentTimeMillis()
                    if (LectureRules.talk(lately.toFloatArray())) talkAt = t
                    why = when {
                        t - talkAt > QUIET_MS -> "Nobody has spoken for 15 minutes"
                        t - job.started > MAX_HOURS * 3_600_000L -> "It has been $MAX_HOURS hours"
                        job.dir.usableSpace < KEEP_FREE -> "The phone's storage is almost full"
                        else -> ""
                    }
                    if (why.isNotEmpty()) break
                }
            }
        } catch (e: Exception) { why = "The sound couldn't be saved: ${e.message}" } finally { mic?.close() }
        if (why.isNotEmpty() && now === job) stop(c, why)
    }

    // ── sound to words ───────────────────────────────────────────────────────

    /** Listens along while it records, a few seconds behind. */
    private fun listen(c: Context, job: Job) {
        try { while (now === job && !job.o.optBoolean("lost")) if (!piece(c, job)) Thread.sleep(pause) } catch (e: Exception) { }
    }

    /** The next piece of sound to words, on this phone. False when there is none yet, or none left. */
    private fun piece(c: Context, job: Job): Boolean {
        val last = now !== job; val from = job.o.optLong("heard")
        val pcm = bytes(job, from, (LectureRules.LONGEST + 1) * LectureRules.SECOND)
        val n = LectureRules.cut(pcm, last)
        if (n == 0) return false
        val sound = pcm.copyOf(n)
        var text: String? = ""
        if (LectureRules.levels(sound).let { l -> l.isEmpty() || (l.maxOrNull() ?: 0f) > 0.002f }) {
            text = if (canHear(c)) hear(c, sound) else null
            if (text == null) {
                // One piece may hold nothing to understand. When the recogniser turns out to be gone, go back to where it began to fail.
                if (!job.o.has("miss")) job.put("miss" to from)
                if (!canHear(c)) { job.put("heard" to job.o.getLong("miss"), "lost" to true); return false }
            } else job.drop("miss")
        }
        val said = text.orEmpty().trim()
        if (LectureRules.words(said) >= 3) talkAt = System.currentTimeMillis()
        val end = if (!last) LectureRules.beforeStop(said) else null
        write(job, end ?: said, from + n)
        if (end != null && now === job) { job.put("stopped" to true); stop(c) }
        return true
    }

    private fun write(job: Job, text: String, heard: Long) {
        if (text.isNotEmpty()) FileOutputStream(job.words, true).use { it.write((text + "\n").toByteArray()) }
        job.put("heard" to heard)
    }

    private fun bytes(job: Job, from: Long, most: Int): ByteArray = try {
        RandomAccessFile(job.sound, "r").use { f ->
            val n = minOf(most.toLong(), f.length() - from).coerceAtLeast(0).toInt() and 1.inv()
            ByteArray(n).also { f.seek(from); f.readFully(it) }
        }
    } catch (e: java.io.FileNotFoundException) { ByteArray(0) }

    private fun hearHere(c: Context, pcm: ByteArray): String? {
        val over = CountDownLatch(1); var text: String? = null
        val ear = QuickEar.open(c, {}) { text = it; over.countDown() } ?: return null
        ear.hear(pcm); ear.end()
        if (!over.await(60, TimeUnit.SECONDS)) ear.cancel()
        return text
    }

    /** All that is left, by Gemini. Throws when Gemini can't be reached; what was written down stays. */
    private fun byGemini(c: Context, job: Job) {
        while (true) {
            val from = job.o.optLong("heard"); val pcm = bytes(job, from, GEMINI_PIECE)
            if (pcm.size < LectureRules.SECOND / 2) return
            if ((LectureRules.levels(pcm).maxOrNull() ?: 0f) <= 0.002f) { write(job, "", from + pcm.size); continue }
            val (sound, mime) = squeeze(pcm)
            val said = TextTalk.work(c, Gemini.hearBody(Base64.getEncoder().encodeToString(sound), mime)).trim()
            write(job, if (said.trim('.', ' ') == "NOTHING") "" else said, from + pcm.size)
        }
    }

    /** Sound as AAC, a tenth of its size, or null when this phone's encoder won't. */
    private fun aac(pcm: ByteArray): ByteArray? {
        var codec: MediaCodec? = null
        return try {
            val f = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_AAC, LectureRules.RATE, 1).apply {
                setInteger(MediaFormat.KEY_AAC_PROFILE, MediaCodecInfo.CodecProfileLevel.AACObjectLC); setInteger(MediaFormat.KEY_BIT_RATE, 32_000) }
            val m = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_AAC).also { codec = it }
            m.configure(f, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE); m.start()
            val out = ByteArrayOutputStream(pcm.size / 8); val info = MediaCodec.BufferInfo()
            var at = 0; var told = false; var idle = 0
            while (true) {
                if (!told) m.dequeueInputBuffer(10_000).let { i -> if (i >= 0) {
                    val b = m.getInputBuffer(i)!!; val n = minOf(b.capacity(), pcm.size - at); b.clear(); b.put(pcm, at, n)
                    told = at + n >= pcm.size
                    m.queueInputBuffer(i, 0, n, at * 1_000_000L / LectureRules.SECOND, if (told) MediaCodec.BUFFER_FLAG_END_OF_STREAM else 0); at += n
                } }
                val i = m.dequeueOutputBuffer(info, 10_000)
                if (i < 0) { if (++idle > 500) return null; continue }
                idle = 0
                if (info.size > 0 && info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0) {
                    val frame = ByteArray(info.size); m.getOutputBuffer(i)!!.apply { position(info.offset); get(frame) }
                    out.write(LectureRules.adts(frame.size)); out.write(frame)
                }
                m.releaseOutputBuffer(i, false)
                if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) break
            }
            out.toByteArray().takeIf { it.isNotEmpty() }
        } catch (e: Exception) { null } finally { try { codec?.release() } catch (e: Exception) { } }
    }

    // ── words to notes ───────────────────────────────────────────────────────

    /** Everything that is unfinished: recordings to write down, notes to make, notes to bring to the PC. */
    fun goOn(context: Context) {
        val c = context.applicationContext
        worker.execute {
            for (job in jobs(c)) try { if (job.dir.name != now?.dir?.name && job.state != MADE) finish(c, job) } catch (e: Exception) { later(c, job, e) }
            toPc(c)
        }
    }

    private fun later(c: Context, job: Job, e: Exception) {
        val n = job.o.optInt("tries") + 1
        try { job.put("tries" to n) } catch (x: Exception) { }
        if (n == 1) note(c, "Notes are still to come", "${e.message ?: "Something went wrong"} The ${job.kind} is safe on this phone, and I'll try again.")
        main.removeCallbacksAndMessages(this)
        main.postDelayed({ goOn(c) }, this, again * n.coerceAtMost(12))        // also when the network comes back, and at the next start
    }

    private fun finish(c: Context, job: Job) {
        if (job.state == STUCK) return
        if (!active) micOver.await(5, TimeUnit.SECONDS)
        if (job.state == RECORDING) {                    // Android ended the app
            job.put("ended" to maxOf(job.sound.lastModified(), job.started), "state" to HEARING, "cut" to true)
            note(c, "The recording was cut short", cut(job) + "Start it again if the ${job.kind} is still going on. What was recorded is safe.")
        }
        if (job.state == HEARING) {
            if (job.gemini) byGemini(c, job) else if (!job.o.optBoolean("stopped")) while (canHear(c) && piece(c, job)) Unit
            val left = (job.sound.length() - job.o.optLong("heard")) / LectureRules.SECOND
            if (!job.gemini && !job.o.optBoolean("stopped") && left > 0 && !canHear(c)) { job.put("state" to STUCK); stuck(c, job, left); return }
            job.put("state" to WRITING)
        }
        if (job.o.optBoolean("keep") && job.sound.length() > 0 && !job.o.optBoolean("kept")) { keep(c, job); job.put("kept" to true) }
        job.sound.delete()
        val words = if (job.words.exists()) job.words.readText().trim() else ""
        if (LectureRules.words(words) < LectureRules.MIN_WORDS) {
            job.dir.deleteRecursively()
            note(c, "No notes", "Hardly anything was said, so there is nothing to make notes of."); return
        }
        if (!Prefs(c).hasKey) {                          // the PC has a key and makes them
            job.put("state" to MADE); note(c, job.name(), "Every word is written down. Your PC makes the notes once it is linked."); return
        }
        val parts = LectureRules.parts(words)
        fun ask(s: String) = TextTalk.work(c, Gemini.plainBody(s)).ifBlank { throw TextTalk.Failed(Gemini.Trouble.OTHER) }
        val notes = if (parts.size == 1) ask(LectureRules.prompt(job.kind, job.title, words)) else
            parts.mapIndexed { i, p -> ask(LectureRules.prompt(job.kind, job.title, p, "part ${i + 1} of ${parts.size} of a")) }.let { ask(LectureRules.together(job.kind, job.title, it)) }
        job.notes.writeText(notes)
        job.put("state" to MADE)
        // The notes are other people's words: on a card, never as something Jarvis said.
        Hub.publish(Protocol.Event.Card(job.name(), LectureRules.span(job.started, job.ended) + "\n\n" + notes, "panel"))
        note(c, job.name(), "Your notes are ready. " + (if (job.o.optBoolean("cut")) cut(job) else "") + LectureRules.summary(notes).take(300))
    }

    private fun cut(job: Job) = "Android closed Jarvis at ${LectureRules.span(job.started, job.ended).substringAfterLast('–')}, so the recording ends there. "

    /** The phone stopped understanding: the rest needs the user's word, because Gemini would hear everybody in the room. */
    private fun stuck(c: Context, job: Job, seconds: Long) {
        val part = "${maxOf(1, seconds / 60)} minutes of the ${job.kind}"
        note(c, "Your choice: $part", "This phone couldn't turn $part into words. The recording is still here. Shall Gemini do it? Then the sound is sent to Google.",
            Notification.Action.Builder(null, "Use Gemini", button(c, GEMINI, job)).build(), Notification.Action.Builder(null, "Leave that part out", button(c, SKIP, job)).build())
    }

    internal fun choose(context: Context, action: String, id: String) {
        val c = context.applicationContext
        worker.execute {
            val job = jobs(c).firstOrNull { it.dir.name == id && it.state == STUCK } ?: return@execute
            if (action == GEMINI) job.put("way" to LectureRules.GEMINI, "state" to HEARING) else job.put("state" to WRITING)
            c.getSystemService(NotificationManager::class.java)?.cancel("lecture", NOTE)
            goOn(c)
        }
    }

    private fun keep(c: Context, job: Job) {
        val cr = c.contentResolver
        val row = ContentValues().apply {
            put(MediaStore.Downloads.DISPLAY_NAME, FileNames.safe("${job.title} ${LectureRules.span(job.started, 0)}".replace(':', '.')) + ".wav")
            put(MediaStore.Downloads.MIME_TYPE, "audio/x-wav"); put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS + "/Jarvis"); put(MediaStore.Downloads.IS_PENDING, 1) }
        val uri = cr.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, row) ?: throw java.io.IOException("The sound couldn't be kept.")
        try {
            val head = LectureRules.wav(ByteArray(0)); val size = job.sound.length().toInt()
            java.nio.ByteBuffer.wrap(head).order(java.nio.ByteOrder.LITTLE_ENDIAN).putInt(4, 36 + size).putInt(40, size)
            (cr.openOutputStream(uri) ?: throw java.io.IOException("The sound couldn't be kept.")).use { out -> out.write(head); job.sound.inputStream().use { it.copyTo(out) } }
            cr.update(uri, ContentValues().apply { put(MediaStore.Downloads.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) { try { cr.delete(uri, null, null) } catch (x: Exception) { }; throw e }
    }

    // ── to the PC ────────────────────────────────────────────────────────────

    private fun toPc(c: Context) {
        if (!Hub.files || !Prefs(c).paired) return   // a hub without a screen passes them on to a PC
        sending.execute {
            val wait = jobs(c).filter { it.state == MADE && !it.o.optBoolean("sent") }
            if (wait.isEmpty()) return@execute
            val got = CountDownLatch(1); var token: String? = null
            Hub.freshToken(c) { token = it; got.countDown() }
            got.await(20, TimeUnit.SECONDS)
            for (job in wait) if (!send(c, job, token ?: return@execute)) return@execute
            // The PC has them: the phone only needs the latest at hand.
            jobs(c).filter { it.o.optBoolean("sent") }.dropLast(30).forEach { it.dir.deleteRecursively() }
        }
    }

    fun message(job: Job): JSONObject = JSONObject().put("id", job.dir.name).put("kind", job.kind).put("title", job.o.optString("title"))
        .put("started", job.started / 1000.0).put("ended", job.ended / 1000.0).put("words", job.words.readText().trim())
        .put("notes", if (job.notes.exists()) job.notes.readText() else "")

    private fun send(c: Context, job: Job, token: String): Boolean = try {
        Hub.client.newBuilder().readTimeout(1, TimeUnit.MINUTES).build().newCall(Request.Builder().url("${Prefs(c).baseUrl}/api/lecture")
            .header("Authorization", "Bearer $token").post(message(job).toString().toRequestBody("application/json".toMediaType())).build()).execute()
            .use { it.isSuccessful }.also { if (it) job.put("sent" to true) }
    } catch (e: java.io.IOException) { false }                      // an older PC, or no link: it waits for the next one

    // ── afterwards ───────────────────────────────────────────────────────────

    private fun root(c: Context) = File(c.filesDir, "lectures").apply { mkdirs() }

    /** Oldest first. */
    fun jobs(c: Context): List<Job> = root(c).listFiles { f -> f.isDirectory }.orEmpty().sortedBy { it.name }.mapNotNull { d ->
        now?.takeIf { it.dir.name == d.name } ?: try { Job(d, JSONObject(File(d, "job.json").readText())) } catch (e: Exception) { null } }

    private fun read(c: Context, words: String): PhoneActions.Result {
        val small = setOf("the", "my", "lecture", "meeting", "class", "call", "notes", "last", "latest")
        val want = words.lowercase().split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotEmpty() && it !in small }
        val made = jobs(c).filter { it.notes.exists() }.reversed()
        val job = made.firstOrNull { j -> val hay = (j.title + " " + LectureRules.span(j.started, 0) + " " + j.notes.readText().take(600)).lowercase(); want.all { it in hay } }
            ?: return PhoneActions.Result(false, if (made.isEmpty()) "There are no lecture notes on this phone yet" else "No notes on this phone match that. The latest: " + made.take(4).joinToString("; ") { "${it.title}, ${LectureRules.span(it.started, 0)}" })
        val text = job.notes.readText()
        Hub.publish(Protocol.Event.Card(job.name(), LectureRules.span(job.started, job.ended) + "\n\n" + text, "panel"))
        return PhoneActions.Result(true, "${job.name()}, ${LectureRules.span(job.started, job.ended)}\n" + text.take(6000))
    }

    // ── the sign ─────────────────────────────────────────────────────────────

    /** The notification of [LinkService] for as long as it records, also on the lock screen; null when it doesn't. */
    fun sign(c: Context, channel: String): Notification? {
        val job = now ?: return null
        fun build(title: String) = Notification.Builder(c, channel).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.RED).setContentTitle(title)
            .setOngoing(true).setOnlyAlertOnce(true).setWhen(job.started).setShowWhen(true).setUsesChronometer(true).setVisibility(Notification.VISIBILITY_PUBLIC)
        val how = if (job.gemini) "The sound goes to Gemini when you stop." else "The sound stays on this phone."
        val b = build("● Recording this ${job.kind}").setContentText("$ASK_OTHERS $how").setStyle(Notification.BigTextStyle().bigText("$ASK_OTHERS $how"))
            .setContentIntent(open(c)).addAction(Notification.Action.Builder(null, "STOP", button(c, STOP, job)).build())
        if (Prefs(c).privateLock) b.setVisibility(Notification.VISIBILITY_PRIVATE).setPublicVersion(build("● Recording")
            .addAction(Notification.Action.Builder(null, "STOP", button(c, STOP, job)).build()).build())
        return b.build()
    }

    internal const val STOP = "app.jarvis.assistant.LECTURE_STOP"
    internal const val GEMINI = "app.jarvis.assistant.LECTURE_GEMINI"
    internal const val SKIP = "app.jarvis.assistant.LECTURE_SKIP"

    private fun button(c: Context, action: String, job: Job) = PendingIntent.getBroadcast(c, 95, Intent(c, LectureReceiver::class.java).setAction(action).putExtra("id", job.dir.name),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    private fun open(c: Context) = PendingIntent.getActivity(c, 95, Intent(c, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP), PendingIntent.FLAG_IMMUTABLE)

    private fun note(c: Context, title: String, text: String, vararg actions: Notification.Action) {
        val nm = c.getSystemService(NotificationManager::class.java) ?: return
        nm.createNotificationChannel(NotificationChannel(CHANNEL, "Lecture and meeting notes", NotificationManager.IMPORTANCE_DEFAULT).apply { setSound(null, null) })
        val b = Notification.Builder(c, CHANNEL).setSmallIcon(R.drawable.ic_stat_jarvis).setColor(Hud.CYAN).setContentTitle(title).setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text)).setContentIntent(open(c)).setAutoCancel(true).setVisibility(Notification.VISIBILITY_PRIVATE)
        actions.forEach { b.addAction(it) }
        try { nm.notify("lecture", NOTE, b.build()) } catch (e: SecurityException) { }
    }

    /** Felt, not heard: a lecture hall is quiet. */
    private fun buzz(c: Context, vararg ms: Long) = try {
        @Suppress("DEPRECATION") c.getSystemService(android.os.Vibrator::class.java)?.vibrate(VibrationEffect.createWaveform(longArrayOf(0) + ms, -1))
    } catch (e: Exception) { }
}

class LectureReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Lecture.STOP) Lecture.stop(context) else Lecture.choose(context, intent.action.orEmpty(), intent.getStringExtra("id").orEmpty())
    }
}
