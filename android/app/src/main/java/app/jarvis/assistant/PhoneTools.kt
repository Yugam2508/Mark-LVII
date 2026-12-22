package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * The tools Jarvis has when the phone is on its own: every phone ability the PC can use ([PhoneActions]), plus
 * memory, web search, the IR remotes, and leaving something for the PC. Gemini and [CommandRules] both call [run].
 * Anything that reaches another person, or taps a button that sends, pays or deletes, waits in [Approvals].
 */
object PhoneTools {
    private class P(val name: String, val type: String, val about: String, val required: Boolean = true, val choices: List<String>? = null)
    private class Tool(val name: String, val about: String, val params: List<P>)
    private fun s(n: String, d: String, req: Boolean = true, vararg c: String) = P(n, "STRING", d, req, c.toList().ifEmpty { null })
    private fun i(n: String, d: String, req: Boolean = true) = P(n, "INTEGER", d, req)
    private fun b(n: String, d: String, req: Boolean = true) = P(n, "BOOLEAN", d, req)

    private val TOOLS = listOf(
        Tool("web_search", "Search the web for anything current or factual you are not sure of: news, weather, prices, opening hours, scores, people, places. Use it instead of guessing.", listOf(s("query", "What to find out, with the place and date if they matter"))),
        Tool("call", "Phone someone. The app asks the user to confirm first.", listOf(s("who", "Contact name or number"))),
        Tool("text", "Send an SMS. The app shows it and asks the user to confirm first.", listOf(s("who", "Contact name or number"), s("message", "The message, in the user's words"))),
        Tool("whatsapp", "Send a WhatsApp message. The app asks the user to confirm first.", listOf(s("who", "Contact name or number"), s("message", "The message, in the user's words"))),
        Tool("contacts", "Look up someone's phone number.", listOf(s("query", "Name or part of it"))),
        Tool("recent_calls", "The latest calls: missed, incoming, outgoing.", listOf(i("limit", "How many", false))),
        Tool("texts", "Read the latest SMS messages.", listOf(s("from", "Only from this person", false), i("limit", "How many", false))),
        Tool("notifications", "Read what is in the notifications now, such as WhatsApp messages and emails.", listOf(s("app", "Only from this app", false), i("limit", "How many", false))),
        Tool("notification_digest", "A summary of what piled up in the notifications, by app.", listOf(b("clear", "Start the next digest from now", false))),
        Tool("reply_notification", "Reply to a message through its notification. The app asks the user to confirm first.", listOf(s("app", "The app, e.g. WhatsApp", false), s("from", "Who it is from"), s("text", "The reply, in the user's words"))),
        Tool("dismiss_notification", "Clear a notification.", listOf(s("app", "The app", false), s("from", "Title or sender", false))),
        Tool("answer_call", "Answer the call that is ringing.", listOf()),
        Tool("decline_call", "Decline the call that is ringing.", listOf()),
        Tool("alarm", "Set an alarm.", listOf(i("hour", "0-23"), i("minute", "0-59"), s("label", "What for", false))),
        Tool("timer", "Start a countdown timer.", listOf(i("seconds", "Length in seconds"), s("label", "What for", false))),
        Tool("open_app", "Open an app by name.", listOf(s("name", "The app's name"))),
        Tool("open_url", "Open a web page.", listOf(s("url", "A full https:// address"))),
        Tool("settings", "Open a settings page (Android doesn't let apps flip Wi-Fi or Bluetooth, so the user taps once there).", listOf(s("page", "Which page", true, "bluetooth", "wifi", "hotspot", "mobile data", "nfc", "sound", "display", "location", "battery", "airplane"))),
        Tool("navigate", "Start navigation in Google Maps.", listOf(s("where", "The destination"))),
        Tool("media", "Control whatever is playing.", listOf(s("key", "Which button", true, "play", "pause", "next", "previous"))),
        Tool("volume", "Set or step the media volume.", listOf(i("level", "0-100", false), s("direction", "One step", false, "up", "down"))),
        Tool("ringer", "Ring, vibrate or silent.", listOf(s("mode", "The mode", true, "normal", "vibrate", "silent"))),
        Tool("dnd", "Do Not Disturb.", listOf(b("on", "true for on"))),
        Tool("flashlight", "The torch.", listOf(b("on", "true for on"))),
        Tool("status", "This phone's battery and connection.", listOf()),
        Tool("location", "Where this phone is now.", listOf()),
        Tool("screen_time", "How long the phone or one app was used today.", listOf(s("app", "One app", false))),
        Tool("steps", "Steps walked today.", listOf()),
        Tool("phone_health", "The phone's storage, memory and temperature.", listOf()),
        Tool("charge_alert", "Tell the user when the battery reaches a level.", listOf(i("level", "Percent"))),
        Tool("cab_fare", "Read the fare for a ride in one cab app (15-30 seconds, takes over the screen, books nothing).", listOf(s("app", "The cab app", true, "Grab", "Gojek", "TADA", "Zig"), s("destination", "Where to"))),
        Tool("remote", "Press a button on an infrared remote (AC, TV, fan…) with the phone's IR blaster. The device doesn't report back, so say it was sent, not that it worked.", listOf(s("device", "ac, tv, fan…"), s("button", "on, off, power, temp_24, volume_up…"), i("repeat", "Times, 1-5", false))),
        Tool("remotes", "List the infrared remotes and buttons that are saved.", listOf()),
        Tool("save_remote", "Save an infrared code the user pasted.", listOf(s("device", "ac, tv, fan…"), s("button", "The button's name"), s("code", "Pronto hex (0000 …) or raw 'frequency,on,off,…'"))),
        Tool("triggers", "List the automations on this phone.", listOf()),
        Tool("trigger_add", "Run a command by itself at a time, or on arriving at or leaving the place where the phone is now.", listOf(s("when", "'07:30', 'weekdays 7am', 'arrive home', 'leave work'"), s("do", "What to do then, in words"))),
        Tool("trigger_remove", "Remove an automation.", listOf(s("id", "Its id, from triggers"))),
        Tool("screen_read", "Read what is on the phone's screen now, to operate an app step by step.", listOf()),
        Tool("tap", "Tap something on the screen by its words.", listOf(s("text", "The words on it"))),
        Tool("type_text", "Type into the box in focus.", listOf(s("text", "What to type"))),
        Tool("scroll", "Scroll the screen.", listOf(s("direction", "Which way", true, "up", "down"))),
        Tool("nav", "A system button.", listOf(s("where", "Which", true, "back", "home", "recents", "notifications", "quick settings"))),
        Tool("screenshot", "Take a screenshot into the gallery.", listOf()),
        Tool("lock", "Lock the phone.", listOf()),
        Tool("remember", "Save a lasting fact about the user or something they ask you to remember. It reaches the PC's memory too.", listOf(s("category", "Where it belongs", true, *MemoryBook.CATEGORIES.toTypedArray()), s("key", "A short name, e.g. sister_name"), s("value", "The fact, in one sentence"))),
        Tool("recall", "Look in memory for something the user told you.", listOf(s("query", "What to look for; empty for the latest", false))),
        Tool("forget", "Delete something from memory when the user asks.", listOf(s("what", "What to forget"))),
        Tool("remember_place", "Remember the spot where the phone is now, e.g. where the car is parked.", listOf(s("name", "What to call it"))),
        Tool("find_place", "Where a remembered spot is, with a map link.", listOf(s("name", "What it was called"))),
        Tool("leave_for_pc", "Leave something only the PC can do (files, PC apps, email, calendar, focus sessions). It runs when the PC is next reachable. Offer this; use it when the user agrees or asks.", listOf(s("command", "The request, complete in itself"))),
    )

    val names: Set<String> = TOOLS.map { it.name }.toSet()

    val declarations: JSONArray by lazy {
        JSONArray().apply { TOOLS.forEach { t ->
            val d = JSONObject().put("name", t.name).put("description", t.about)
            if (t.params.isNotEmpty()) d.put("parameters", JSONObject().put("type", "OBJECT")
                .put("properties", JSONObject().apply { t.params.forEach { p -> put(p.name, JSONObject().put("type", p.type).put("description", p.about)
                    .apply { p.choices?.let { put("enum", JSONArray(it)) } }) } })
                .put("required", JSONArray(t.params.filter { it.required }.map { it.name })))
            put(d) } }
    }

    /** A button that sends, pays, deletes or posts asks first (the PC's list, plugins/phone_control.py). */
    private val RISKY = Regex("\\b(send|pay|buy|purchase|order|book|checkout|check out|delete|remove|confirm|transfer|post|publish|call|subscribe|install|uninstall|sign out|log out|reset|format|unfriend|block)\\b", RegexOption.IGNORE_CASE)
    private val NUMBER = Regex("^[+()\\d\\s.-]{5,}$")

    fun risky(button: String) = RISKY.containsMatchIn(button)

    private fun done(text: String, data: JSONObject? = null) = JSONObject().put("status", "done").put("text", text).apply { if (data != null) put("data", data) }
    private fun failed(text: String) = JSONObject().put("status", "failed").put("text", text)
    private fun of(r: PhoneActions.Result) = if (r.ok) done(r.text, r.data) else failed(r.text)

    /** Runs a tool. Never throws. Slow ones (search, fares) take seconds, so call it off the main thread. */
    fun run(c: Context, name: String, a: JSONObject): JSONObject = try {
        if (Solo.guard.asks(name)) {
            val hands = name in Solo.Guard.HANDS
            val what = a.keys().asSequence().joinToString("\n") { "$it: ${a.opt(it)}" }.take(400)
            ask(if (hands) "Operate the app on screen" else name.replace('_', ' ').replaceFirstChar { it.uppercase() }, "After reading outside text, Jarvis wants to do this:\n$what") {
                if (hands) Solo.guard.allowHands()
                val r = act(c, name, a)
                PhoneActions.Result(r.optString("status") != "failed", r.optString("text"))
            }
        } else act(c, name, a).also { if (name in Solo.Guard.READS) Solo.guard.read() }
    } catch (e: Exception) {
        failed("It failed: ${e.message}")
    }

    private fun act(c: Context, name: String, a: JSONObject): JSONObject = try {
        when (name) {
            "web_search" -> TextTalk.search(c, a.optString("query"))
            "call", "text", "whatsapp" -> reach(c, name, a)
            "reply_notification" -> ask("Reply to ${a.optString("from").ifBlank { a.optString("app") }}", a.optString("text")) { PhoneActions.run(c, name, a) }
            "tap" -> if (risky(a.optString("text"))) ask("Tap “${a.optString("text")}”", "In the app open on your phone") { PhoneActions.run(c, name, a) } else of(PhoneActions.run(c, name, a))
            "remote" -> remote(c, a)
            "remotes" -> Prefs(c).irCodes.let { ir -> done(if (ir.length() == 0) "None saved yet" else ir.keys().asSequence().joinToString("; ") { d -> "$d: " + ir.getJSONObject(d).keys().asSequence().joinToString(", ") }) }
            "save_remote" -> saveRemote(c, a)
            "remember" -> done("Saved as " + PhoneMemory.remember(c, a.optString("category"), a.optString("key"), a.optString("value").ifBlank { return failed("Nothing to save") }).replace('_', ' '))
            "recall" -> PhoneMemory.use(c) { it.recall(a.optString("query")) }.let { l -> done(if (l.isEmpty()) "Nothing in memory about that" else l.joinToString("\n") { "${it.key.replace('_', ' ')}: ${it.value} (${it.updated})" }) }
            "forget" -> PhoneMemory.forget(c, a.optString("what")).let { l -> if (l.isEmpty()) failed("Nothing in memory matches that") else done("Forgot: " + l.joinToString(", ")) }
            "remember_place" -> place(c, a.optString("name"))
            "find_place" -> PhoneMemory.use(c) { b -> b.recall("place " + a.optString("name"), 20).firstOrNull { it.key.startsWith("place_") && it.key.contains(key(a.optString("name"))) } }
                ?.let { done("${it.value} (saved ${it.updated})") } ?: failed("No place saved by that name")
            "leave_for_pc" -> { Hub.leaveForPc(c, a.optString("command")); done("Waiting for the PC") }
            in names -> of(PhoneActions.run(c, name, a))
            else -> failed("There is no tool called $name on the phone")
        }
    } catch (e: Exception) {
        failed("It failed: ${e.message}")
    }

    private fun key(s: String) = s.lowercase().replace(Regex("\\b(my|the)\\b"), "").replace(Regex("[^a-z0-9]+"), "_").trim('_')

    /** Puts a question in front of the user and returns at once. */
    private fun ask(title: String, detail: String, run: () -> PhoneActions.Result): JSONObject {
        Solo.ask(title, detail, run)
        return JSONObject().put("status", "waiting").put("text", "NOT done yet. The user must confirm on the phone or say confirm: $title. Ask them in one short sentence, reading a message back. The app does it when they confirm, and tells you.")
    }

    private fun reach(c: Context, how: String, a: JSONObject): JSONObject {
        val who = a.optString("who").trim(); val message = a.optString("message").trim()
        if (who.isEmpty()) return failed("Who?")
        if (how != "call" && message.isEmpty()) return failed("What should the message say?")
        val (name, number) = if (NUMBER.matches(who)) who to who.filter { it.isDigit() || it == '+' } else {
            val r = PhoneActions.run(c, "contacts", JSONObject().put("query", who))
            if (!r.ok) return failed(r.text)
            val found = r.data?.optJSONArray("contacts") ?: JSONArray()
            when (val p = pick(who, (0 until found.length()).map { found.getJSONObject(it).let { o -> o.optString("name") to o.optString("number") } })) {
                is Pick.One -> p.name to p.number.filter { it.isDigit() || it == '+' }
                is Pick.Many -> return failed("Several people match. Ask which: " + p.names.joinToString(", "))
                Pick.None -> return failed("Nobody called $who in the contacts")
            }
        }
        val args = JSONObject().put("number", number).put("message", message)
        val shown = if (name == number) number else "$name ($number)"
        return when (how) {
            "call" -> ask("Call $name", shown) { PhoneActions.run(c, "call", args) }
            "text" -> ask("Text $name", "$shown\n“$message”") { PhoneActions.run(c, "text", args) }
            else -> ask("WhatsApp $name", "$shown\n“$message”") { PhoneActions.run(c, "whatsapp", args) }
        }
    }

    sealed class Pick { class One(val name: String, val number: String) : Pick(); class Many(val names: List<String>) : Pick(); object None : Pick() }

    /** One person for a spoken name: an exact match wins; two different people means asking. */
    fun pick(who: String, found: List<Pair<String, String>>): Pick {
        val with = found.filter { it.second.isNotBlank() }
        val use = with.filter { it.first.equals(who, true) }.ifEmpty { with }
        val names = use.map { it.first }.distinct()
        return when (names.size) { 0 -> Pick.None; 1 -> Pick.One(use[0].first, use[0].second); else -> Pick.Many(names) }
    }

    // ── infrared ─────────────────────────────────────────────────────────────

    private val IR_NAMES = mapOf("aircon" to "ac", "air_con" to "ac", "air_conditioner" to "ac", "air_conditioning" to "ac", "television" to "tv", "telly" to "tv")
    private fun device(s: String) = key(s).let { IR_NAMES[it] ?: it }

    private fun remote(c: Context, a: JSONObject): JSONObject {
        val p = Prefs(c); val dev = device(a.optString("device"))
        val buttons = p.irCodes.optJSONObject(dev) ?: return failed("No $dev remote is saved on this phone. Codes come over from the PC, or can be pasted here.")
        val want = key(a.optString("button"))
        val button = listOf(want, "temp_$want", "power").firstOrNull { buttons.has(it) && (it != "power" || want in setOf("on", "off", "power")) }
            ?: return failed("The $dev remote has no $want. It has: " + buttons.keys().asSequence().joinToString(", "))
        val r = PhoneActions.run(c, "ir_send", JSONObject().put("code", buttons.getString(button)).put("repeat", a.optInt("repeat", 1)))
        if (r.ok && dev == "ac") {
            p.acOn = button != "off"; HudWidget.refresh(c)
            Hub.sendRaw(HomePage.acSent(button, System.currentTimeMillis()), queue = true)   // the PC keeps the AC's state and its hours
        }
        return if (r.ok) done("Sent ${button.removePrefix("temp_")} to the ${if (dev.length <= 3) dev.uppercase() else dev.replace('_', ' ')}" + if (button == "power" && want != "power") ". It is one power button, so it may have done the opposite" else "") else failed(r.text)
    }

    private fun saveRemote(c: Context, a: JSONObject): JSONObject {
        val code = a.optString("code").trim().replace(Regex("\\s+"), " ")
        if (IrBlaster.parse(code) == null) return failed("That isn't Pronto hex or a raw list")
        val dev = device(a.optString("device")); val button = key(a.optString("button"))
        if (dev.isEmpty() || button.isEmpty()) return failed("Which device and button is it for?")
        val p = Prefs(c); val ir = p.irCodes
        (ir.optJSONObject(dev) ?: JSONObject().also { ir.put(dev, it) }).put(button, code)
        p.irCodes = ir
        Hub.sendRaw(HomePage.irSaved(dev, button, code), queue = true)
        return done("Saved $button for the $dev")
    }

    private fun place(c: Context, name: String): JSONObject {
        if (key(name).isEmpty()) return failed("What should I call it?")
        val r = PhoneActions.run(c, "location", JSONObject())
        if (!r.ok) return failed(r.text)
        PhoneMemory.remember(c, "notes", "place_" + key(name), "$name was left at ${r.data?.optString("map")}")
        return done("Saved where $name is. " + r.text)
    }
}
