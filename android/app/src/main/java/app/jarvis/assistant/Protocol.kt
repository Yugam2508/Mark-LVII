package app.jarvis.assistant

import org.json.JSONObject

/**
 * Everything the app needs to know about how it talks to a Jarvis PC, with no Android types
 * in it so it can be tested on a plain JVM (see android/README.md).
 *
 * The PC side is dashboard/server.py: pair once with a one-time key, keep the device token,
 * trade it for a fresh session token each time, then a WebSocket at /ws carries the
 * conversation and takes commands.
 */
object Protocol {

    /** A hub address and pairing key found in what the user typed or pasted. */
    data class Pairing(val baseUrl: String, val key: String?)

    private val KEY = Regex("^[A-Za-z0-9]{8}$")

    /**
     * Accepts any of:
     *   http://100.64.0.1:8000/auto-login?key=ABCD1234   (the QR link)
     *   100.64.0.1:8000                                  (address only)
     *   100.64.0.1                                       (default port 8000)
     */
    fun parseAddress(input: String): Pairing? {
        var text = input.trim()
        if (text.isEmpty()) return null
        var key: String? = null
        val q = text.indexOf("?key=")
        if (q >= 0) {
            key = text.substring(q + 5).takeWhile { it.isLetterOrDigit() }.uppercase()
            text = text.substring(0, q)
        }
        text = text.removeSuffix("/auto-login").trimEnd('/')
        if (!text.contains("://")) text = "http://$text"
        val authority = text.substringAfter("://").substringBefore('/')
        if (authority.isEmpty() || authority.contains(' ')) return null
        val hostPart = if (authority.contains(':')) authority else "$authority:8000"
        return Pairing(text.substringBefore("://") + "://" + hostPart, key)
    }

    fun isKey(s: String) = KEY.matches(s.trim())

    fun wsUrl(baseUrl: String, token: String): String =
        baseUrl.replaceFirst("https://", "wss://").replaceFirst("http://", "ws://") + "/ws?token=" + token

    /** The audio socket: the phone's microphone goes up, Jarvis's voice comes down. With [pcSpeakers] (desk-mic
     *  mode) the phone is only the microphone (out=0) and Jarvis answers from the PC's
     *  speakers; the phone can't cancel the PC's echo, so talking over Jarvis (duplex) is off then. */
    fun audioUrl(baseUrl: String, token: String, duplex: Boolean, wake: Boolean = false, pcSpeakers: Boolean = false): String =
        baseUrl.replaceFirst("https://", "wss://").replaceFirst("http://", "ws://") +
            "/ws/phone-audio?token=$token&out=${if (pcSpeakers) 0 else 1}&duplex=${if (duplex && !pcSpeakers) 1 else 0}" + (if (wake) "&wake=1" else "")

    /** Loudness of 16-bit little-endian mono PCM, 0..1 (for the display). */
    fun rms(pcm: ByteArray, length: Int = pcm.size): Float {
        val n = length / 2
        if (n == 0) return 0f
        var sum = 0.0
        for (i in 0 until n) {
            val v = ((pcm[2 * i + 1].toInt() shl 8) or (pcm[2 * i].toInt() and 0xFF)).toShort().toInt()
            sum += v.toDouble() * v
        }
        return (Math.sqrt(sum / n) / 32768.0).toFloat().coerceIn(0f, 1f)
    }

    fun pairBody(key: String, deviceName: String): String =
        JSONObject().put("pin", key.trim().uppercase()).put("name", deviceName).toString()

    /** [trigger]: it went off by itself, so the PC doesn't take it for your words (core/confirm.py). */
    fun commandBody(text: String, trigger: Boolean = false): String =
        JSONObject().put("type", "command").put("text", text).apply { if (trigger) put("by", "trigger") }.toString()

    /** Tells the PC this phone is here and what it can do. */
    fun helloBody(name: String, abilities: List<String>): String =
        JSONObject().put("type", "hello").put("name", name).put("abilities", org.json.JSONArray(abilities)).toString()

    /** Whether a Jarvis screen is open on the phone: the PC then sends its status every few seconds, else rarely. */
    fun watchingBody(on: Boolean): String = JSONObject().put("type", "watching").put("on", on).toString()

    /** The user's answer to a confirmation shown on the PC (and mirrored here). */
    fun confirmBody(title: String, detail: String, accepted: Boolean): String =
        JSONObject().put("type", "confirm_answer").put("title", title).put("detail", detail).put("accepted", accepted).toString()

    /** The phone's answer to an action the PC asked for. */
    fun resultBody(id: String, ok: Boolean, text: String, data: JSONObject? = null): String {
        val o = JSONObject().put("type", "result").put("id", id).put("ok", ok).put("text", text)
        if (data != null) o.put("data", data)
        return o.toString()
    }

    /** What the server can send down the socket. */
    sealed class Event {
        /** speaker: "user" | "jarvis". [at]: when the PC says it was said (epoch ms), 0 for just now. */
        data class Said(val speaker: String, val text: String, val at: Long = 0L) : Event()
        data class System(val text: String) : Event()
        data class Status(val state: String) : Event()                     // "active" | "sleeping"
        /** Something Jarvis showed on the PC (a panel, or a notice that stays): shown here too. */
        data class Card(val title: String, val text: String, val kind: String, val own: Boolean = false) : Event() {
            /** A question that waits for a yes, or the end of one. [own]: this phone asks, not the PC. */
            val asks: Boolean get() = kind == "confirm" || kind == "confirm_done"
        }
        /** The PC asks this phone to do something (call, text, ...). Answered with resultBody. */
        class PhoneAction(val id: String, val action: String, val args: JSONObject) : Event()
        /** The PC heard "Hey Jarvis" (awake) or went back to waiting; available=false: no wake word on the PC. */
        data class Wake(val awake: Boolean, val available: Boolean) : Event()
        /** How the PC is doing: its Mark, load and battery (-1 = no battery), and up to four short "mission" lines
         *  (focus session, next trip, streaks, messages waiting to send) for the HUD. */
        data class PcStatus(val mark: String, val cpu: Int, val mem: Int, val battery: Int, val charging: Boolean,
                            val missions: List<String> = emptyList()) : Event()
    }

    /** The PC sends its last lines again each time the link comes up; this tells which ones were here already. */
    class Seen(private val keep: Int = 400) {
        private val seqs = LinkedHashSet<String>()
        /** True the first time a message with this "seq" comes by, and always for one that has none. */
        @Synchronized fun fresh(json: String): Boolean {
            val at = json.indexOf("\"seq\"")
            if (at < 0) return true
            val seq = try { JSONObject(json).optString("seq") } catch (e: Exception) { "" }
            if (seq.isEmpty()) return true
            if (!seqs.add(seq)) return false
            if (seqs.size > keep) seqs.remove(seqs.first())
            return true
        }
    }

    /** At most four non-blank lines of at most 80 characters. */
    fun missions(a: org.json.JSONArray?): List<String> {
        if (a == null) return emptyList()
        return (0 until a.length()).map { a.optString(it).trim() }.filter { it.isNotEmpty() }.take(4).map { it.take(80) }
    }

    fun parseEvent(json: String): Event? = try {
        val o = JSONObject(json)
        when (o.optString("type")) {
            "log" -> {
                val text = o.optString("text").trim()
                if (text.isEmpty()) null else Event.Said(o.optString("speaker", "jarvis"), text, (o.optDouble("at", 0.0) * 1000).toLong())
            }
            "sys" -> Event.System(o.optString("text"))
            "status" -> Event.Status(o.optString("state"))
            "card" -> {
                val text = o.optString("text").trim()
                if (o.optString("title").isEmpty() && text.isEmpty()) null
                else Event.Card(o.optString("title"), text, o.optString("kind", "panel"))
            }
            "phone_wake" -> Event.Wake(o.optBoolean("awake", false), o.optBoolean("available", true))
            "pc_status" -> Event.PcStatus(o.optString("mark"), o.optInt("cpu", 0), o.optInt("mem", 0),
                o.optInt("battery", -1), o.optBoolean("charging", false), missions(o.optJSONArray("missions")))
            "phone_action" -> {
                val id = o.optString("id")
                if (id.isEmpty()) null else Event.PhoneAction(id, o.optString("action"), o.optJSONObject("args") ?: JSONObject())
            }
            else -> null
        }
    } catch (e: Exception) {
        null
    }

    /** Pulls "ok", "token", "device_token" and "error" out of the pairing / login replies. */
    data class AuthReply(val ok: Boolean, val token: String?, val deviceToken: String?, val error: String?)

    fun parseAuth(json: String): AuthReply = try {
        val o = JSONObject(json)
        AuthReply(o.optBoolean("ok"), o.optString("token").ifEmpty { null },
            o.optString("device_token").ifEmpty { null }, o.optString("error").ifEmpty { null })
    } catch (e: Exception) {
        AuthReply(false, null, null, "The PC sent something unexpected")
    }
}
