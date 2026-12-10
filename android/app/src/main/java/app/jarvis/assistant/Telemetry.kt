package app.jarvis.assistant

/**
 * What the HUD shows about the systems: the PC's last status and a short CPU history, the conversation
 * feed (lines and cards, so the Comms screen opens full), and a live event log. Filled by [Hub] on the
 * main thread; nothing here is saved.
 */
object Telemetry {
    data class Line(val time: Long, val tag: String, val text: String, val warn: Boolean = false)

    val log = ArrayDeque<Line>()
    val cpu = ArrayDeque<Int>()
    val feed = ArrayDeque<Protocol.Event>()
    var pc: Protocol.Event.PcStatus? = null
        private set
    private var linked: Boolean? = null

    fun note(tag: String, text: String, warn: Boolean = false) {
        log.addLast(Line(System.currentTimeMillis(), tag, text, warn))
        while (log.size > 40) log.removeFirst()
    }

    fun connection(ok: Boolean, detail: String) {
        if (linked == ok) return
        linked = ok
        note("LINK", if (ok) "uplink to PC established" else "link down · ${detail.lowercase()}", !ok)
    }

    fun record(e: Protocol.Event) {
        when (e) {
            is Protocol.Event.PcStatus -> {
                if (pc == null) note("PC", "telemetry online · ${e.mark.ifBlank { "Jarvis" }}")
                pc = e
                cpu.addLast(e.cpu); while (cpu.size > 64) cpu.removeFirst()
            }
            is Protocol.Event.Said -> {
                feed.addLast(e); while (feed.size > 80) feed.removeFirst()
                if (e.speaker == "user") note("VOICE", "heard: ${e.text.take(48)}")
            }
            is Protocol.Event.Card -> when (e.kind) {
                "confirm" -> note("AUTH", "awaiting you · ${e.title.lowercase()}", true)
                "confirm_done" -> note("AUTH", "cleared")
                else -> { feed.addLast(e); while (feed.size > 80) feed.removeFirst(); note("CARD", e.title.lowercase().take(48)) }
            }
            is Protocol.Event.PhoneAction -> note("PHONE", "${e.action.replace('_', ' ')} requested by PC")
            is Protocol.Event.Wake -> if (e.awake) note("VOICE", "wake phrase detected")
            else -> Unit
        }
    }
}
