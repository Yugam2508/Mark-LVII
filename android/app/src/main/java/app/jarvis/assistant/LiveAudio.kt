package app.jarvis.assistant

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import android.os.Handler
import android.os.Looper
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.LinkedBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * The phone as Jarvis's microphone and speaker.
 *
 * Your voice goes up to the PC's Jarvis (the same brain, memory and voice as on the PC) and its
 * voice comes back down and plays here, so there is one Jarvis answering, not two. The microphone
 * is open all the time (no button); the phone's own echo cancellation lets you talk over Jarvis.
 * The PC mutes its own speakers and microphone while the phone is doing this.
 *
 * When the PC can't be reached and the phone has its own Gemini key, the same microphone and speaker serve
 * [SoloVoice] instead ([solo]); it goes back to the PC between two conversations once the PC is there again.
 */
object LiveAudio {
    enum class State { OFF, CONNECTING, LISTENING, SPEAKING }

    interface Listener { fun onState(state: State, level: Float) }

    private const val IN_RATE = 16000
    private const val OUT_RATE = 24000
    private val main = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<Listener>()

    @Volatile var state = State.OFF
        private set
    @Volatile var muted = false
    /** With the wake word on: true after "Hey Jarvis" until it goes back to waiting. */
    @Volatile var awake = false
        private set
    /** False when the PC has no wake word set up (then everything heard goes through). */
    @Volatile var wakeAvailable = true
        private set
    val wakeMode: Boolean get() = ctx?.let { Prefs(it).wakeWord } == true

    private var socket: WebSocket? = null
    private var lockTold = ""; private var lockToldTo: WebSocket? = null
    private var record: AudioRecord? = null
    private var track: AudioTrack? = null
    private var captureThread: Thread? = null
    private var playThread: Thread? = null
    private val playQueue = LinkedBlockingQueue<ByteArray>()
    @Volatile private var wanted = false
    @Volatile private var lastVoiceAt = 0L
    private var retry = 2000L
    private var ctx: Context? = null
    private var audio: AudioManager? = null
    private var savedMode = AudioManager.MODE_NORMAL

    fun add(l: Listener) { listeners.add(l); l.onState(state, 0f) }
    fun remove(l: Listener) { listeners.remove(l) }

    private fun emit(s: State, level: Float = 0f) {
        val changed = s != state
        state = s
        // The microphone reports 25 times a second: only a screen that is open needs that.
        if (!changed && (listeners.isEmpty() || !Power.watching)) return
        main.post {
            listeners.forEach { it.onState(s, level) }
            if (changed) JarvisWidget.refresh(ctx)            // the home-screen widget follows the state
        }
    }

    val running: Boolean get() = wanted

    /** The phone is answering by itself; the PC isn't involved. */
    @Volatile var solo = false
        private set

    fun start(context: Context) {
        val app = context.applicationContext
        if (wanted || Lecture.active) return                      // a lecture is being recorded: nobody talks to Jarvis now
        if (app.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) return
        if (!Prefs(app).usable) return
        ctx = app
        wanted = true
        audio = app.getSystemService(AudioManager::class.java)
        audio?.let {
            savedMode = it.mode
            it.mode = AudioManager.MODE_IN_COMMUNICATION          // enables the phone's echo cancellation path
            route(it)
        }
        connect()
    }

    /** Headphones or a Bluetooth headset when one is connected, else the loudspeaker (never the earpiece). */
    private fun route(am: AudioManager) {
        if (Build.VERSION.SDK_INT >= 31) {
            val prefer = listOf(android.media.AudioDeviceInfo.TYPE_BLE_HEADSET, android.media.AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
                android.media.AudioDeviceInfo.TYPE_WIRED_HEADSET, android.media.AudioDeviceInfo.TYPE_USB_HEADSET,
                android.media.AudioDeviceInfo.TYPE_BUILTIN_SPEAKER)
            val devices = am.availableCommunicationDevices
            val pick = prefer.firstNotNullOfOrNull { t -> devices.firstOrNull { it.type == t } }
            if (pick != null && am.setCommunicationDevice(pick)) return
        }
        @Suppress("DEPRECATION")
        am.isSpeakerphoneOn = !(am.isWiredHeadsetOn || am.isBluetoothScoOn || am.isBluetoothA2dpOn)
    }

    fun stop() {
        wanted = false
        if (solo) { solo = false; SoloVoice.end() }
        awake = false
        main.post { JarvisWidget.refresh(ctx) }
        teardown()
        audio?.let {
            if (Build.VERSION.SDK_INT >= 31) it.clearCommunicationDevice()
            @Suppress("DEPRECATION")
            it.isSpeakerphoneOn = false
            it.mode = savedMode
        }
        emit(State.OFF)
    }

    @Volatile private var connecting = false

    private fun connect() {
        val c = ctx ?: return
        if (connecting) return
        if (Solo.active(c) || Interpreter.active) { startSolo(c); return }
        if (solo) { solo = false; SoloVoice.end() }                  // the PC came while the microphone was away
        connecting = true
        emit(State.CONNECTING)
        Hub.freshToken(c) { token ->
            if (!wanted) { connecting = false; return@freshToken }
            if (token == null) {
                connecting = false
                // The PC just went away (the link may not have noticed yet): carry on from the phone.
                if (Solo.ready(c)) main.post { if (wanted && socket == null && !solo) startSolo(c) } else schedule()
                return@freshToken
            }
            val url = Protocol.audioUrl(Prefs(c).baseUrl, token, Prefs(c).duplex, Prefs(c).wakeWord, Prefs(c).pcSpeakers)
            socket = Hub.client.newWebSocket(Request.Builder().url(url).build(), object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    if (socket != null && socket !== webSocket) { webSocket.close(1000, "replaced"); return }
                    retry = 2000L
                    startPlayback()
                    startCapture(webSocket)
                    if (System.currentTimeMillis() < wakeUntil) wakeNow()
                }

                override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                    if (socket !== webSocket) return
                    lastVoiceAt = System.currentTimeMillis()
                    playQueue.offer(bytes.toByteArray())
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    if (socket === webSocket && text.contains("\"flush\"")) flush()
                }

                // Only the current socket's end matters: an old one closing late must not stop the new one.
                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) { if (socket == null || socket === webSocket) dropped() }
                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) { if (socket == null || socket === webSocket) dropped() }
            })
            connecting = false
        }
    }

    private fun startSolo(c: Context) {
        solo = true
        awake = false
        startPlayback()
        SoloVoice.begin(c)
        startCapture(null)
        if (System.currentTimeMillis() < wakeUntil) wakeNow()
    }

    /** The PC came or went, or a setting changed: move to the right one, but never in the middle of a conversation. */
    fun routeCheck() {
        main.post {
            val c = ctx ?: return@post
            if (!wanted || connecting) return@post
            val want = Solo.active(c)
            // The link to the PC is back while this one still waits for its next try: go now.
            if (!want && !solo && socket == null && Hub.connected) { retry = 2000L; main.removeCallbacks(tryAgain); connect(); return@post }
            if (want == solo || (solo && SoloVoice.talking)) return@post
            if (solo) { solo = false; SoloVoice.end() }
            teardown()
            awake = false
            connect()
        }
    }

    private fun dropped() {
        teardown()
        if (wanted) schedule()
    }

    private fun schedule() {
        emit(State.CONNECTING)
        // Long waits are for a PC that is away. A microphone lent to a call or another app comes back soon.
        val away = ctx?.let { !Hub.connected && !Solo.active(it) } == true
        val cap = if (away) ctx?.let { Power.retryCap(it) } ?: 30_000L else 30_000L
        main.removeCallbacks(tryAgain)
        main.postDelayed(tryAgain, retry.coerceAtMost(cap))
        retry = (retry * 2).coerceAtMost(cap)
    }

    private val tryAgain = Runnable { if (wanted && socket == null && (!solo || record == null)) connect() }

    private fun teardown() {
        socket?.close(1000, "bye"); socket = null
        try { record?.stop() } catch (e: Exception) { }
        record?.release(); record = null
        captureThread?.interrupt(); captureThread = null
        try { track?.stop() } catch (e: Exception) { }
        track?.release(); track = null
        playThread?.interrupt(); playThread = null
        playQueue.clear()
    }

    // ── microphone → PC ──────────────────────────────────────────────────────

    /** [ws] is the PC's audio socket, or null when the phone is on its own. */
    private fun startCapture(ws: WebSocket?) {
        val minBuf = AudioRecord.getMinBufferSize(IN_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val rec = try {
            AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, IN_RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, 4096) * 2)
        } catch (e: SecurityException) { return }
        // Another app or a call has the microphone: try again shortly instead of sitting there deaf.
        if (rec.state != AudioRecord.STATE_INITIALIZED) { rec.release(); main.post { if (wanted && record == null) dropped() }; return }
        if (AcousticEchoCanceler.isAvailable()) AcousticEchoCanceler.create(rec.audioSessionId)?.enabled = true
        if (NoiseSuppressor.isAvailable()) NoiseSuppressor.create(rec.audioSessionId)?.enabled = true
        record = rec
        try { rec.startRecording() } catch (e: IllegalStateException) { main.post { if (record === rec) dropped() }; return }
        if (ws == null) retry = 2000L
        emit(State.LISTENING)
        val gate = if (ctx?.let { Prefs(it).saveData } != false) SpeechGate() else null
        captureThread = Thread {
            var lockAge = 0
            val buf = ByteArray(IN_RATE / 1000 * 2 * 40)                // 40 ms frames
            while (wanted && !Thread.currentThread().isInterrupted) {
                val n = rec.read(buf, 0, buf.size)
                if (n <= 0) break
                val level = Protocol.rms(buf, n)
                if (ws == null) {
                    if (!solo || record !== rec) break
                    val now = playing
                    if (!muted) SoloVoice.onFrame(buf.copyOf(n), level, now) else SoloVoice.muted()
                    emit(if (now) State.SPEAKING else State.LISTENING, if (now) 0.6f else (level * 4f).coerceAtMost(1f))
                    continue
                }
                if (!muted && socket === ws) {
                    val frame = buf.copyOf(n)
                    // While Jarvis is talking, keep the line open so you can interrupt it.
                    if (gate != null && System.currentTimeMillis() - lastVoiceAt < 400) gate.hold()
                    val out = gate?.feed(frame, level) ?: listOf(frame)
                    if (out.isNotEmpty() && lockAge++ % 25 == 0) tellLock()     // before the words, so the PC knows who may ask
                    for (f in out) ws.send(ByteString.of(*f))
                }
                val speaking = System.currentTimeMillis() - lastVoiceAt < 400
                emit(if (speaking) State.SPEAKING else State.LISTENING, if (speaking) 0.6f else (level * 4f).coerceAtMost(1f))
            }
            main.post { if (wanted && record === rec) dropped() }        // the microphone was taken away: get it back
        }.apply { name = "jarvis-capture"; isDaemon = true; start() }
    }

    /** Tells the PC whether this phone is locked, when that changed. After an unlock it then does what it had to refuse. */
    @Synchronized fun tellLock() {
        val c = ctx ?: return; val ws = socket ?: return
        if (lockToldTo !== ws) { lockToldTo = ws; lockTold = "" }
        val now = VoiceLock.forPc(c)
        if (now != lockTold) { lockTold = now; ws.send("""{"type":"phone_lock","mode":"$now"}""") }
    }

    // ── PC → speaker ─────────────────────────────────────────────────────────

    private fun startPlayback() {
        val minBuf = AudioTrack.getMinBufferSize(OUT_RATE, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val t = AudioTrack.Builder()
            .setAudioAttributes(AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
                .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH).build())
            .setAudioFormat(AudioFormat.Builder().setSampleRate(OUT_RATE).setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build())
            .setTransferMode(AudioTrack.MODE_STREAM)
            .setBufferSizeInBytes(maxOf(minBuf, OUT_RATE / 2) * 2)        // about a second of cushion for network jitter
            .build()
        track = t
        written = 0L; held = false
        t.play()
        playThread = Thread {
            while (wanted && !Thread.currentThread().isInterrupted) {
                if (held) { try { Thread.sleep(20) } catch (e: InterruptedException) { break }; continue }
                val got = try { playQueue.poll(200, TimeUnit.MILLISECONDS) } catch (e: InterruptedException) { break } ?: continue
                // What a PC sends is as loud as it should be already.
                val chunk = ctx?.takeIf { solo }?.let { Moment.scaled(got, Moment.gain(it)) } ?: got
                // In 40 ms pieces, so "stop" silences it within one of them.
                val turn = flushes
                var at = 0
                while (at < chunk.size && turn == flushes && wanted && track === t) {
                    if (held) { try { Thread.sleep(20) } catch (e: InterruptedException) { return@Thread }; continue }
                    val n = t.write(chunk, at, minOf(OUT_RATE / 1000 * 2 * 40, chunk.size - at))
                    if (n <= 0) break
                    at += n
                    if (turn == flushes) written += n / 2
                }
            }
        }.apply { name = "jarvis-play"; isDaemon = true; start() }
    }

    private val flushes: Int get() = flushCount.get()
    private val flushCount = java.util.concurrent.atomic.AtomicInteger()
    @Volatile private var written = 0L                     // samples given to the speaker since it was last emptied

    /** Jarvis's voice is coming out of the speaker now (Gemini sends it faster than it is spoken). */
    val playing: Boolean get() = !held && pending

    /** There is something left to play, even if it is held back now. */
    val pending: Boolean get() {
        if (playQueue.isNotEmpty()) return true
        val t = track ?: return false
        return try { written - (t.playbackHeadPosition.toLong() and 0xFFFFFFFFL) > OUT_RATE / 20 } catch (e: Exception) { false }
    }

    /** For [SoloVoice]: play this, or be silent now and forget the rest. */
    fun play(pcm: ByteArray) { playQueue.offer(pcm) }
    fun hush() = flush()
    /** Silent while somebody speaks, and on from the same place afterwards. */
    @Synchronized fun hold(on: Boolean) {
        if (on == held) return
        held = on
        try { if (on) track?.pause() else track?.play() } catch (e: Exception) { }
    }
    @Volatile private var held = false

    /** The PC heard "Hey Jarvis" (or went back to waiting): chime, buzz, and show it. */
    fun onWake(nowAwake: Boolean, available: Boolean) {
        val was = awake
        awake = nowAwake
        wakeAvailable = available
        if (nowAwake && !was) cue()
        emit(state)
        main.post { JarvisWidget.refresh(ctx) }
    }

    /** The conversation is moving to this phone: when the microphone opens in the next minutes, no "Hey Jarvis" is needed. */
    fun wakeSoon() { wakeUntil = System.currentTimeMillis() + WAKE_SOON_MS }
    const val WAKE_SOON_MS = 10 * 60_000L
    @Volatile private var wakeUntil = 0L

    /** Tap on the orb: wake Jarvis without saying the phrase. */
    fun wakeNow() { muted = false; wakeUntil = 0L; if (solo) SoloVoice.wake() else socket?.send("""{"type":"wake_now"}""") }
    fun sleepNow() { if (solo) { flush(); if (!Interpreter.stop()) SoloVoice.sleep() } else socket?.send("""{"type":"sleep_now"}""") }

    /** Tap while Jarvis is talking: silence the speaker here at once and tell the PC to stop. */
    fun interruptNow() {
        flush()
        lastVoiceAt = 0L
        Announcer.stop()
        if (solo) SoloVoice.cut() else socket?.send("""{"type":"interrupt"}""")
        emit(State.LISTENING)
    }

    /** A spoken command was done by rule: two short low notes instead of an answer. */
    fun doneCue() {
        val c = ctx ?: return
        if (Prefs(c).chime) try { android.media.ToneGenerator(AudioManager.STREAM_VOICE_CALL, 60).startTone(android.media.ToneGenerator.TONE_PROP_BEEP2, 200) } catch (e: Exception) { }
    }

    private fun cue() {
        val c = ctx ?: return
        if (!Prefs(c).chime) return
        try {
            android.media.ToneGenerator(AudioManager.STREAM_VOICE_CALL, 60)
                .startTone(android.media.ToneGenerator.TONE_PROP_ACK, 120)
        } catch (e: Exception) { }
        try {
            val v = if (Build.VERSION.SDK_INT >= 31) c.getSystemService(android.os.VibratorManager::class.java)?.defaultVibrator
                else @Suppress("DEPRECATION") c.getSystemService(android.os.Vibrator::class.java)
            v?.vibrate(android.os.VibrationEffect.createOneShot(35, android.os.VibrationEffect.DEFAULT_AMPLITUDE))
        } catch (e: Exception) { }
    }

    /** Jarvis was interrupted: drop everything queued and whatever the speaker still holds. */
    @Synchronized private fun flush() {
        playQueue.clear()
        flushCount.incrementAndGet()
        val t = track ?: return
        try { t.pause(); t.flush(); written = 0L; if (!held) t.play() } catch (e: Exception) { }
    }
}
