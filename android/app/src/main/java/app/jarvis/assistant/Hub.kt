package app.jarvis.assistant

import android.content.Context
import android.os.Build
import android.os.Handler
import android.os.Looper
import okhttp3.Call
import okhttp3.Callback
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.io.IOException
import java.util.concurrent.CopyOnWriteArraySet
import java.util.concurrent.TimeUnit

/**
 * The link to the Jarvis PC. One instance for the whole app, so the main screen and the
 * assistant overlay share a single connection and a single history.
 *
 * Traffic is plain HTTP/WS because the PC's dashboard speaks plain HTTP on port 8000. It is
 * meant to travel inside Tailscale, which is encrypted end to end (WireGuard).
 */
object Hub {
    interface Listener {
        fun onEvent(event: Protocol.Event)
        fun onConnection(connected: Boolean, detail: String)
    }

    private val JSON = "application/json".toMediaType()
    private val http = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .pingInterval(25, TimeUnit.SECONDS)
        .build()
    private val main = Handler(Looper.getMainLooper())
    private val listeners = CopyOnWriteArraySet<Listener>()

    private var socket: WebSocket? = null
    @Volatile private var opening = false        // a login + socket is on its way: don't start a second one
    private var wantConnected = false
    private var retry = 2000L
    private var prefs: Prefs? = null
    private var appContext: Context? = null
    private val worker = java.util.concurrent.Executors.newSingleThreadExecutor()

    /** The last lines of conversation, so a screen that opens late is not blank. */
    val history = ArrayDeque<Protocol.Event.Said>()

    @Volatile var connected = false
        private set

    /** Linked to a PC, not to a hub that only looks after the home ([Prefs.hubTalks]). */
    val pc: Boolean get() = connected && prefs?.hubTalks != false

    /** Files can go now: to the PC itself, or through a hub that passes them on. */
    val files: Boolean get() = connected && prefs?.let { it.hubTalks || it.hubFiles } != false

    fun add(l: Listener) { listeners.add(l); l.onConnection(connected, if (connected) "Connected" else "Not connected") }
    fun remove(l: Listener) { listeners.remove(l) }

    private fun emitConnection(ok: Boolean, detail: String) {
        connected = ok
        if (!ok) {
            NowPlaying.unlinked(); BigRemote.unlinked()
            fromPc?.let { asked(it.copy(kind = "confirm_done")) }        // nothing pressed here would reach it
        }
        main.post {
            Telemetry.connection(ok, detail); listeners.forEach { it.onConnection(ok, detail) }
            appContext?.let { HudWidget.refresh(it); LinkService.refresh(it) }
            LiveAudio.routeCheck()                       // the PC and the phone take over from each other here
        }
    }

    /** Something said or shown by the phone's own brain ([Solo]): it goes to every screen like the PC's. */
    fun publish(e: Protocol.Event) = emit(e)

    /** When the last line was said, by either side (epoch ms). */
    @Volatile var lastSaidAt = 0L
        private set
    private val recentLines = ArrayDeque<Protocol.Event.Said>()

    /** The last [n] lines, whoever answered them. Safe from any thread, and up to date before the screens are. */
    fun recent(n: Int): List<Protocol.Event.Said> = synchronized(recentLines) { recentLines.takeLast(n) }

    private fun emit(e: Protocol.Event) {
        if (e is Protocol.Event.Said) synchronized(recentLines) {
            lastSaidAt = maxOf(lastSaidAt, if (e.at > 0) minOf(e.at, System.currentTimeMillis()) else System.currentTimeMillis())
            recentLines.addLast(e); while (recentLines.size > 60) recentLines.removeFirst()
        }
        main.post {
            if (e is Protocol.Event.Said) {
                history.addLast(e)
                while (history.size > 60) history.removeFirst()
            }
            Telemetry.record(e)
            listeners.forEach { it.onEvent(e) }
            // outside the app: the widget, the lock-screen controls and (for replies) a notification follow along
            appContext?.let { c ->
                if (e is Protocol.Event.Said && !old(e)) ReplyNote.onSaid(c, e)
                // The PC's figures can wait until the display is on ([LinkService] draws them then).
                if (e is Protocol.Event.Said || e is Protocol.Event.Card || (e is Protocol.Event.PcStatus && Power.displayOn(c))) {
                    HudWidget.refresh(c); LinkService.refresh(c)
                }
            }
        }
    }

    /** Said while this phone wasn't linked, and only now told: no reason to buzz. */
    private fun old(e: Protocol.Event.Said) = e.at > 0 && System.currentTimeMillis() - e.at > 120_000

    /** Lines of a conversation held elsewhere, oldest first: they join this one so the phone can carry on from them. */
    fun adopt(lines: List<Protocol.Event.Said>) {
        val new = synchronized(recentLines) {
            lines.filter { l -> recentLines.none { it.speaker == l.speaker && it.text.take(200) == l.text.take(200) } }.onEach {
                recentLines.addLast(it); while (recentLines.size > 60) recentLines.removeFirst()
            }
        }
        if (lines.isNotEmpty()) lastSaidAt = System.currentTimeMillis()
        main.post { new.forEach { history.addLast(it) }; while (history.size > 60) history.removeFirst() }
    }

    private val seen = Protocol.Seen()

    /** The shared HTTP client (the audio socket uses it too). */
    val client: OkHttpClient get() = http

    /** A fresh session token for this paired phone, or null (unreachable, or the PC forgot the phone). */
    fun freshToken(context: Context, done: (String?) -> Unit) {
        val p = Prefs(context)
        if (!p.paired) { done(null); return }
        val login = Request.Builder().url("${p.baseUrl}/api/device-login")
            .post("""{"device_token":"${p.deviceToken}"}""".toRequestBody(JSON)).build()
        http.newCall(login).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) = done(null)
            override fun onResponse(call: Call, response: Response) {
                done(Protocol.parseAuth(response.body?.string().orEmpty()).token)
            }
        })
    }

    /** Is the PC there right now? A PC that was just switched off still looks connected for a while. Not on the main thread. */
    fun answers(context: Context): Boolean {
        if (!connected) return false
        val got = java.util.concurrent.ArrayBlockingQueue<Boolean>(1)
        freshToken(context) { got.offer(it != null) }
        return got.poll(5, TimeUnit.SECONDS) == true
    }

    // ── pairing ──────────────────────────────────────────────────────────────

    /** Trade the one-time key shown on the PC for a durable device token. */
    fun pair(context: Context, baseUrl: String, key: String, done: (Boolean, String) -> Unit) {
        val req = Request.Builder().url("$baseUrl/api/pair")
            .post(Protocol.pairBody(key, Build.MODEL).toRequestBody(JSON)).build()
        http.newCall(req).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) {
                main.post { done(false, "Couldn't reach the PC at $baseUrl. Is Tailscale on, and Jarvis running?") }
            }

            override fun onResponse(call: Call, response: Response) {
                val reply = Protocol.parseAuth(response.body?.string().orEmpty())
                if (reply.ok && reply.deviceToken != null) {
                    val p = Prefs(context)
                    p.baseUrl = baseUrl
                    p.deviceToken = reply.deviceToken
                    p.pairedAt = System.currentTimeMillis(); p.hubTalks = true
                    main.post { done(true, "Paired") }
                } else {
                    main.post { done(false, reply.error ?: "The PC refused the key") }
                }
            }
        })
    }

    // ── the home moves to another computer ───────────────────────────────────

    /**
     * The old hub says where the home lives now (core/home/move.py), at once and again each time the phone links to it.
     * The new hub knows this phone already, so it only has to be tried and then used. Someone who has linked the phone
     * to this PC by hand since then meant it, so that stays. Not on the main thread.
     */
    fun followHome(c: Context, moved: org.json.JSONObject): Boolean {
        val p = Prefs(c)
        val at = moved.optLong("at") * 1000
        val url = Protocol.parseAddress(moved.optString("url"))?.baseUrl ?: return false
        if (!p.paired || at <= 0 || p.pairedAt >= at || url == p.baseUrl) return false
        val login = Request.Builder().url("$url/api/device-login")
            .post("""{"device_token":"${p.deviceToken}"}""".toRequestBody(JSON)).build()
        val known = try { http.newCall(login).execute().use { Protocol.parseAuth(it.body?.string().orEmpty()).token != null } } catch (e: Exception) { false }
        if (!known) return false                         // not reachable from here yet: the next link to the old hub asks again
        p.baseUrl = url; p.pairedAt = at; p.hubTalks = true
        emit(Protocol.Event.Said("jarvis", "The home moved to ${moved.optString("name").ifBlank { "another computer" }}. This phone is linked to it now.", at = System.currentTimeMillis()))
        main.post { val old = socket; socket = null; old?.close(1000, "moved"); emitConnection(false, "Moving to the new hub"); retry = 2000L; if (wantConnected) openSocket() }
        return true
    }

    /** What the linked computer says about itself, with its memory. */
    fun onPc(c: Context, o: org.json.JSONObject) {
        o.optJSONObject("hub_moved")?.let { if (followHome(c, it)) return }
        val talks = o.optBoolean("talks", true)
        val p = Prefs(c)
        if (!talks) { p.hubFiles = o.optBoolean("files", false); if (p.hubFiles) FileDrop.flush(c) }
        if (p.hubTalks == talks) return
        p.hubTalks = talks
        LiveAudio.routeCheck()
        main.post { HudWidget.refresh(c); LinkService.refresh(c) }
    }

    // ── connection ───────────────────────────────────────────────────────────

    fun connect(context: Context) {
        appContext = context.applicationContext
        prefs = Prefs(context)
        if (prefs?.paired != true) { emitConnection(false, if (Solo.ready(context)) "Phone brain" else "Not paired yet"); return }
        if (wantConnected && socket != null) return
        wantConnected = true
        openSocket()
    }

    fun disconnect() {
        wantConnected = false
        socket?.close(1000, "bye")
        socket = null
        emitConnection(false, "Disconnected")
    }

    private fun openSocket() {
        val p = prefs ?: return
        if (opening) return
        opening = true
        val login = Request.Builder().url("${p.baseUrl}/api/device-login")
            .post("""{"device_token":"${p.deviceToken}"}""".toRequestBody(JSON)).build()
        http.newCall(login).enqueue(object : Callback {
            override fun onFailure(call: Call, e: IOException) { opening = false; scheduleRetry("Can't reach the PC") }

            override fun onResponse(call: Call, response: Response) {
                val body = response.body?.string().orEmpty()
                opening = false
                if (response.code == 401) {
                    // The PC says it doesn't know this phone (revoked, or an older Jarvis that
                    // forgot paired phones when it restarted): pair again with a new key.
                    wantConnected = false
                    p.forgetDevice()
                    emitConnection(false, "The PC no longer knows this phone. Press Remote Control on it and enter the new key.")
                    return
                }
                val reply = Protocol.parseAuth(body)
                if (!reply.ok || reply.token == null) { scheduleRetry("Login failed"); return }
                socket = http.newWebSocket(
                    Request.Builder().url(Protocol.wsUrl(p.baseUrl, reply.token)).build(),
                    object : WebSocketListener() {
                        override fun onOpen(webSocket: WebSocket, response: Response) {
                            retry = 2000L
                            emitConnection(true, "Connected")
                            // Tell the PC this phone is here and what it can do, then send anything that waited.
                            webSocket.send(Protocol.helloBody(Build.MODEL, PhoneActions.abilities))
                            flushOutbox(webSocket)
                            HomeWatch.resend { webSocket.send(it) }
                            toldWatching = null; main.post(tellWatching)
                            shareMemory()
                            flushPcQueue(webSocket)
                            NowPlaying.linked()
                            BigRemote.linked()
                            appContext?.let { c -> main.postDelayed({ FileDrop.flush(c); Lecture.goOn(c) }, 1500) }
                        }

                        override fun onMessage(webSocket: WebSocket, text: String) {
                            heardPcAt = System.currentTimeMillis()
                            if (!seen.fresh(text)) return
                            if (text.startsWith("{") && text.contains("\"pc_media\"")) {
                                val o = try { org.json.JSONObject(text) } catch (e: Exception) { null }
                                if (o?.optString("type") == "pc_media") { NowPlaying.fromPc(o); return }
                            }
                            if (text.startsWith("{") && text.contains("\"big_state\"")) {
                                val o = try { org.json.JSONObject(text) } catch (e: Exception) { null }
                                if (o?.optString("type") == "big_state") { BigRemote.fromPc(o); return }
                            }
                            if (text.startsWith("{") && text.contains("\"phone_memory\"")) {
                                val o = try { org.json.JSONObject(text) } catch (e: Exception) { null }
                                if (o?.optString("type") == "phone_memory") { appContext?.let { c -> worker.execute { try { PhoneMemory.onPc(c, o); onPc(c, o) } catch (e: Exception) { } } }; return }
                            }
                            if (text.startsWith("{") && text.contains("\"hub_moved\"")) {
                                val o = try { org.json.JSONObject(text) } catch (e: Exception) { null }
                                if (o?.optString("type") == "hub_moved") { appContext?.let { c -> worker.execute { followHome(c, o) } }; return }
                            }
                            val e = Protocol.parseEvent(text) ?: return
                            when (e) {
                                is Protocol.Event.PhoneAction -> handle(webSocket, e)
                                is Protocol.Event.Card -> if (e.asks) asked(e) else emit(e)
                                is Protocol.Event.Wake -> { LiveAudio.onWake(e.awake, e.available); emit(e) }
                                else -> emit(e)
                            }
                        }

                        // A late "closed" from a socket that was already replaced must not take down the new one.
                        override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                            if (socket != null && socket !== webSocket) return
                            socket = null; scheduleRetry("Connection closed")
                        }

                        override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                            if (socket != null && socket !== webSocket) return
                            socket = null; scheduleRetry("Connection lost")
                        }
                    })
            }
        })
    }

    /** The PC asked this phone to do something: do it off the main thread and answer. */
    private fun handle(ws: WebSocket, a: Protocol.Event.PhoneAction) {
        val ctx = appContext ?: return
        worker.execute {
            val r = Routines.answer(ctx, a.action, a.args) ?: PhoneActions.run(ctx, a.action, a.args)
            ws.send(Protocol.resultBody(a.id, r.ok, r.text, r.data))
        }
    }

    private fun scheduleRetry(why: String) {
        emitConnection(false, why)
        if (!wantConnected) return
        // The longer the PC is away the rarer the tries; [nudge] ends the wait when something changes.
        val cap = appContext?.let { Power.retryCap(it) } ?: 30_000L
        main.removeCallbacks(tryAgain)
        main.postDelayed(tryAgain, retry.coerceAtMost(cap))
        retry = (retry * 2).coerceAtMost(cap)
    }

    private val tryAgain = Runnable { if (wantConnected && socket == null) { PowerLog.tries++; openSocket() } }
    private var nudgedAt = 0L

    /** The network changed, the phone was unlocked or Jarvis was opened: look for the PC now, not when the wait is over. */
    fun nudge(context: Context) {
        main.post {
            if (!wantConnected || socket != null || opening || prefs?.paired != true) return@post
            val now = System.currentTimeMillis()
            if (now - nudgedAt in 0 until 5_000L) return@post
            nudgedAt = now; retry = 2000L
            main.removeCallbacks(tryAgain)
            openSocket()
        }
    }

    private var toldWatching: Boolean? = null
    private val tellWatching: Runnable = object : Runnable {
        override fun run() {
            val on = Power.watching
            if (toldWatching == on) return
            if (sendRaw(Protocol.watchingBody(on))) toldWatching = on
            else if (connected) main.postDelayed(this, 500L)          // the socket has only just opened
        }
    }

    /** Tells the PC whether a Jarvis screen is open, so it sends its status often only while someone is looking. */
    fun watching(on: Boolean) {
        main.removeCallbacks(tellWatching)
        main.postDelayed(tellWatching, if (on) 0L else 1500L)        // changing tabs closes and opens a screen
    }

    // ── sending ──────────────────────────────────────────────────────────────

    private val outbox = java.util.concurrent.ConcurrentLinkedQueue<String>()

    /**
     * A raw JSON message for the PC (a notification that just arrived, something shared). False when not
     * connected; with `queue`, it is kept and sent as soon as the link is back (the last 20 are kept).
     */
    fun sendRaw(json: String, queue: Boolean = false): Boolean {
        val s = socket
        if (s != null && connected && s.send(json)) return true
        if (queue) {
            outbox.add(json)
            while (outbox.size > 20) outbox.poll()
        }
        return false
    }

    /** The answer to a confirmation: the phone's own question, or else the PC's. */
    fun confirm(card: Protocol.Event.Card, accepted: Boolean) {
        if (card.own) {
            // Answered elsewhere or out of time: nothing is left to ask.
            if (!Solo.answer(card.title, card.text, accepted) && Solo.approvals.waiting() == null) card.copy(kind = "confirm_done").let { ConfirmNote.update(appContext, it); emit(it) }
            return
        }
        // It leaves the screen now; the PC may take a moment to say so.
        asked(card.copy(kind = "confirm_done"))
        if (!sendRaw(Protocol.confirmBody(card.title, card.text, accepted))) Solo.said("jarvis", "I couldn't reach your PC, so it didn't hear your answer: ${card.title}.")
    }

    /** The PC's question on this phone, until it is answered. */
    @Volatile private var fromPc: Protocol.Event.Card? = null

    /** What waits for a yes now, for a screen that was not there when it was asked. */
    fun questions(): List<Protocol.Event.Card> = listOfNotNull(Solo.approvals.waiting()?.let { Protocol.Event.Card(it.title, it.detail, "confirm", own = true) }, fromPc)

    private fun asked(e: Protocol.Event.Card) {
        fromPc = e.takeIf { it.kind == "confirm" }
        ConfirmNote.update(appContext, e); emit(e)
    }

    /** Send the PC what the phone learned and what was said here; it answers with its memory ([PhoneMemory.onPc]). */
    fun shareMemory() {
        val c = appContext ?: return
        val s = socket ?: return
        if (!connected) { main.postDelayed({ if (connected && socket === s) shareMemory() }, 500); return }
        worker.execute { try { s.send(PhoneMemory.message(c)) } catch (e: Exception) { } }
    }

    /** A request only the PC can carry out, kept on the phone (also over a restart) until the PC is back. */
    fun leaveForPc(context: Context, command: String, by: By = By.WORDS) {
        val text = command.trim().ifEmpty { return }
        if (send(text, pcOnly = true, by = by)) return
        val p = Prefs(context)
        val at = java.text.SimpleDateFormat("d MMM HH:mm", java.util.Locale.ENGLISH).format(java.util.Date())
        val whole = "$text (asked on the phone on $at, while this PC was away)"
        synchronized(outbox) { p.pcQueue = p.pcQueue.put(if (by == By.TRIGGER) org.json.JSONObject(Protocol.commandBody(whole, auto = true)) else whole) }
    }

    private fun flushPcQueue(ws: WebSocket) {
        val p = prefs ?: return
        if (!p.hubTalks) return                          // they are for a PC
        synchronized(outbox) {
            val q = p.pcQueue
            if (q.length() == 0) return
            for (i in 0 until q.length()) if (!ws.send(q.optJSONObject(i)?.toString() ?: Protocol.commandBody(q.optString(i)))) return
            p.pcQueue = org.json.JSONArray()
        }
    }

    private fun flushOutbox(ws: WebSocket) {
        while (true) {
            val m = outbox.poll() ?: break
            if (!ws.send(m)) { outbox.add(m); break }
        }
    }

    /**
     * A command from outside the app (widget, tile, lock screen, trigger, shortcut): sent now, or kept and sent
     * the moment the link is back. Jarvis's answer then shows as a notification ([ReplyNote]). True when sent now.
     */
    fun command(context: Context, text: String, by: By = By.WORDS): Boolean {
        ReplyNote.expect()
        if (appContext == null) appContext = context.applicationContext
        if (send(text, pcOnly = false, by = by)) return true          // not for the interpreter to read out
        sendRaw(Protocol.commandBody(text, auto = by == By.TRIGGER), queue = true)
        try { LinkService.start(context) } catch (e: Exception) { }   // Android may refuse from the background
        connect(context)
        return false
    }

    /** Say something to Jarvis as text: to the PC, or to the phone's own brain when the PC isn't there. False when neither is. */
    fun send(text: String): Boolean = Interpreter.typed(text) || send(text, pcOnly = false)

    /** A command behind a button: for Jarvis, also while the interpreter is on. */
    fun press(command: String): Boolean = send(command, pcOnly = false, by = By.BUTTON)

    /** Where a command comes from: your own words just now, a button you pressed, or a trigger that went off by itself. */
    enum class By { WORDS, BUTTON, TRIGGER }

    private fun solo(c: Context, text: String, by: By) = if (by == By.TRIGGER) Solo.automatic(c, text) else Solo.send(c, text, words = by == By.WORDS)

    private fun send(text: String, pcOnly: Boolean, by: By = By.WORDS): Boolean {
        val c = appContext
        if (!pcOnly && c != null && Solo.active(c)) { solo(c, text, by); return true }
        // The PC came back while this phone's own question was waiting: that is the one you see, and answer.
        if (!pcOnly && by == By.WORDS && Solo.answerByWords(text)) return true
        val s = socket ?: return false
        if (!connected || !s.send(Protocol.commandBody(text, auto = by == By.TRIGGER))) return false
        if (!pcOnly && c != null && Solo.ready(c)) watch(c, s, text, by)
        return true
    }

    @Volatile private var heardPcAt = 0L

    /**
     * A PC that was switched off a moment ago still looks connected for up to a minute. When it says nothing at all
     * after a command and doesn't answer the door either, the phone takes over and answers instead.
     */
    private fun watch(c: Context, s: WebSocket, text: String, by: By) {
        val at = System.currentTimeMillis()
        main.postDelayed({
            if (socket === s && heardPcAt < at) freshToken(c) { token ->
                if (token == null && socket === s && heardPcAt < at) {
                    s.cancel()
                    solo(c, text, by)
                }
            }
        }, 5000)
    }
}
