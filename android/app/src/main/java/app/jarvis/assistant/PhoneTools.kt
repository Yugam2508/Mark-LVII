package app.jarvis.assistant

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalDateTime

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
        Tool("web_search", "Search the web for anything current or factual you are not sure of: news, prices, opening hours, scores, people, places. Use it instead of guessing.", listOf(s("query", "What to find out, with the place and date if they matter"))),
        Tool("call", "Phone someone. The app asks the user to confirm first.", listOf(s("who", "Contact name or number"))),
        Tool("text", "Send an SMS. The app shows it and asks the user to confirm first.", listOf(s("who", "Contact name or number"), s("message", "The message, in the user's words"))),
        Tool("whatsapp", "Send a WhatsApp message. The app asks the user to confirm first.", listOf(s("who", "Contact name or number"), s("message", "The message, in the user's words"))),
        Tool("contacts", "Look up someone's phone number.", listOf(s("query", "Name or part of it"))),
        Tool("recent_calls", "The latest calls: missed, incoming, outgoing.", listOf(i("limit", "How many", false))),
        Tool("texts", "Read the latest SMS messages.", listOf(s("from", "Only from this person", false), i("limit", "How many", false))),
        Tool("notifications", "Read what is in the notifications now, such as WhatsApp messages and emails.", listOf(s("app", "Only from this app", false), i("limit", "How many", false))),
        Tool("notification_digest", "What did I miss: a short summary of the notifications still waiting, most important first, ready to be read out as it is.", listOf(s("app", "Only from this app", false), b("clear", "Start the next digest from now", false))),
        Tool("reply_notification", "Reply to a message through its notification. The app asks the user to confirm first.", listOf(s("app", "The app, e.g. WhatsApp", false), s("from", "Who it is from"), s("text", "The reply, in the user's words"))),
        Tool("dismiss_notification", "Clear a notification.", listOf(s("app", "The app", false), s("from", "Title or sender", false))),
        Tool("answer_call", "Answer the call that is ringing.", listOf()),
        Tool("decline_call", "Decline the call that is ringing.", listOf()),
        Tool("alarm", "Set an alarm that rings, within the next 24 hours. For another day, or to be reminded of something, use reminder_add.", listOf(i("hour", "0-23"), i("minute", "0-59"), s("label", "What for", false))),
        Tool("timer", "Start a countdown timer.", listOf(i("seconds", "Length in seconds"), s("label", "What for", false))),
        Tool("reminder_add", "Remind the user of something: on any date, repeating, or on arriving at or leaving a place. Shown as a notification with a sound.", listOf(s("what", "What to remind them of"), s("date", "yyyy-MM-dd; leave out for today or for a place", false), s("time", "HH:mm, 24-hour; leave out for a place", false), s("repeat", "How often", false, *Reminders.REPEATS.toTypedArray()), s("place", "'arrive home', 'leave work' or 'leave here' instead of a time; with any repeat it comes each time. A place that isn't known yet is fine: the answer says what the user should do", false))),
        Tool("reminders", "The reminders that are set.", listOf()),
        Tool("reminder_remove", "Remove a reminder.", listOf(s("what", "Its words or its number"))),
        Tool("calendar", "What is in the user's calendar.", listOf(s("date", "First day: yyyy-MM-dd, today, tomorrow or a weekday", false), i("days", "How many days, 1-31", false))),
        Tool("calendar_add", "Put an event in the user's calendar. Tell them if it clashes with something.", listOf(s("title", "What it is"), s("date", "yyyy-MM-dd"), s("start", "HH:mm, 24-hour; leave out for all day", false), i("minutes", "Length, 60 if not said", false), s("place", "Where", false))),
        Tool("weather", "The weather and rain for one of the next seven days, here or in a city.", listOf(s("date", "yyyy-MM-dd, today, tomorrow or a weekday", false), s("city", "Leave out for where the user is", false))),
        Tool("world_clock", "The time in another city or country, the time difference, converting a clock time between places (a flight's departure and landing), and the user's home time zone, used while they travel. Use it instead of working out time zones yourself.",
            listOf(s("action", "time: the time now in a place; difference: hours ahead or behind; convert: a clock time from one place to another; home: set (with place) or tell the home time zone", true, "time", "difference", "convert", "home"),
                s("place", "City, country or zone, e.g. 'London', 'India', 'PST'; 'home' for the home time zone", false), s("time", "For convert: '15:00' or '3pm'", false),
                s("date", "For convert: yyyy-MM-dd, if not the next time that clock time comes round", false), s("from", "For convert: where that time is; 'here' if not said", false),
                s("to", "For convert: where to convert it to; 'here' if not said", false))),
        Tool("my_day", "Everything about one day at once: calendar, weather, reminders and shopping. Pick out what matters when you answer.", listOf(s("date", "yyyy-MM-dd, today or tomorrow", false))),
        Tool("trip", "The user's coming trips: flights, trains, hotels, tickets and what is left to pack, as last heard from the PC. Works without internet. Times are local at each place. Bookings are added and changed on the PC only.",
            listOf(s("ask", "flight: the next flight or train; stay: the hotel now or next; next: whatever comes next; pack: what is left to pack; list: all trips; plan: everything about one trip", true, "flight", "stay", "next", "pack", "list", "plan"),
                s("trip", "Which trip, by where it goes; the next one if not said", false))),
        Tool("shopping", "The user's shopping lists, shared with the PC.", listOf(s("action", "'off' when something was bought or isn't needed", true, "add", "off", "show"), s("items", "The items with amounts, separated by commas; 'all' with off empties the list", false), s("list", "Which list; groceries if not said", false))),
        Tool("look_at_photo", "Look at a photo or screenshot on this phone and answer a question about it: read text, say what it shows, translate a sign.", listOf(s("question", "What to find out from it"), s("kind", "Which pictures", false, "camera", "screenshots", "any"), i("index", "1 for the newest, 2 for the one before", false))),
        Tool("camera", "Look at things together with the user through the phone's camera. open: opens the camera page, for 'look at this', 'what is this?', 'read that sign' or 'how do I fix this?' when they mean something in front of them; while it is open you are sent pictures as they speak. look: one sharper picture, for small print or when you have none. keep: saves a picture to the gallery, ONLY when they ask; otherwise none is kept.",
            listOf(s("action", "What to do", true, "open", "look", "keep", "close"), s("question", "For look: what to find out", false))),
        Tool("contact_add", "A new contact, from a business card, sign or email for instance. Opens the phone's contacts page filled in; the user checks it and presses Save. Copy names and numbers exactly.",
            listOf(s("name", "Full name, or the business", false), s("phone", "The number, with its country code if shown", false), s("email", "Email", false), s("company", "Company", false), s("job", "Job title", false), s("address", "Address", false), s("notes", "Anything else worth keeping, briefly", false))),
        Tool("note", "Quick notes on this phone, copied to the notes on the PC. Keep the user's own words.", listOf(s("action", "What to do", true, "add", "read", "search", "remove"), s("text", "add: the note; read: 'last', 'today' or 'yesterday'; search: words; remove: 'that', 'last' or words", false))),
        Tool("on_the_move", "Hands-free mode for walking, running, cycling or driving: reads out messages and says when to leave. leave: when to leave for the next event with a place, also while the mode is off.", listOf(s("action", "What to do", true, "start", "stop", "status", "read", "leave"), s("how", "For start", false, "walk", "run", "cycle", "drive"))),
        Tool("focus", "Focus time: makes this phone quiet for a while except for calls, alarms and the people the user names, counts down, and says what was missed at the end. For 'focus for 50 minutes', 'stop focus', 'how long left', 'let Sarah through'. A linked PC joins in.",
            listOf(s("action", "What to do", true, "start", "stop", "status", "allow", "disallow"), i("minutes", "For start: 5 to 480; 60 if not said", false), s("task", "For start: what they focus on, if they said it", false),
                s("people", "Who may get through, as the names are in their messages, separated by commas", false), b("always", "For allow: true if it is for every focus time from now on", false))),
        Tool("lecture_notes", "Record a lecture, class, meeting or call around the phone and make notes of it, ONLY when the user asks for it. start stops this conversation until it is over, so say nothing after it. stop ends it and makes the notes. read gives earlier notes.",
            listOf(s("action", "What to do", true, "start", "stop", "status", "read", "keep_sound", "retry"), s("title", "What it is, only if the user said it, e.g. 'Thermodynamics week 6'; for read: words from the title", false),
                s("kind", "What is recorded", false, "lecture", "class", "meeting", "call"), b("keep_sound", "For start: true only if the user wants to keep the sound, which is deleted otherwise", false),
                b("use_gemini", "For retry: true if the user says Gemini may turn the sound into words", false))),
        Tool(Study.TOOL, "Quiz the user from their OWN notes on this phone: lectures recorded here and chapters put here from the PC. For 'quiz me on the last lecture', 'test me on diffraction', 'what am I weak at', 'what should I study'. " +
            "start gives one question at a time: ask it, wait, then answer, which marks it and gives the next.",
            listOf(s("action", "What to do. screen: the quiz on the phone's screen instead of aloud. overview: topics due, planned revision, what is here. remove: take a chapter off the phone", true, "start", "answer", "skip", "stop", "screen", "overview", "remove"),
                s("about", "For start and remove: the lecture, chapter or topic as they said it; 'weak' for topics that went badly; 'revision' for what is planned next", false), i("count", "For start: how many questions, 5 if not said", false),
                s("said", "For answer: what they answered, in their words", false), s("id", "For answer: the question's id, if you were given it", false), s("verdict", "For answer: your judgement, only together with id", false, "right", "partly", "wrong"))),
        Tool(Papers.TOOL, "Sit a past exam paper against the clock on this phone, have it marked, and look back at marked ones. Pages are added, handed in and marked on its own page, which open shows. While one is being sat, help with no question of it except through hint.",
            listOf(s("action", "What to do. begin: start the clock of a paper that has been read. hint: one nudge, only when they ask. hand_in: they are done. results: the last marks, or one question of it", true, "open", "begin", "time", "pause", "resume", "hint", "hand_in", "results"),
                s("question", "For hint and results: which question, e.g. 3b", false), s("stuck", "For hint: what they say they are stuck on", false))),
        Tool("interpreter", "Interpret live, both ways and out loud, between the user and someone who speaks another language, until the user says stop. Use it for 'interpret for me' and 'be my translator', not to translate one sentence. If you don't know the other person's language, ask first.",
            listOf(s("action", "What to do", true, "start", "stop"), s("language_a", "The user's own language; English if not said", false), s("language_b", "The other person's language", false))),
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
        Tool("phone_health", "The phone's storage, memory and temperature, and how fast its battery drops with the screen off (also with and without Jarvis listening).", listOf()),
        Tool("charge_alert", "Tell the user when the battery reaches a level.", listOf(i("level", "Percent"))),
        Tool("cab_fare", "Read the fare for a ride in one cab app (15-30 seconds, takes over the screen, books nothing).", listOf(s("app", "The cab app", true, "Grab", "Gojek", "TADA", "Zig"), s("destination", "Where to"))),
        Tool("remote", "Press a button on an infrared remote (AC, TV, fan…) with the phone's IR blaster. The device doesn't report back, so say it was sent, not that it worked.", listOf(s("device", "ac, tv, fan…"), s("button", "on, off, power, temp_24, volume_up…"), i("repeat", "Times, 1-5", false))),
        Tool("remotes", "List the infrared remotes and buttons that are saved.", listOf()),
        Tool("save_remote", "Save an infrared code the user pasted.", listOf(s("device", "ac, tv, fan…"), s("button", "The button's name"), s("code", "Pronto hex (0000 …) or raw 'frequency,on,off,…'"))),
        Tool("triggers", "List the automations on this phone.", listOf()),
        Tool("trigger_add", "Run a command by itself at a time, or on arriving at or leaving the place where the phone is now.", listOf(s("when", "'07:30', 'weekdays 7am', 'arrive home', 'leave work'"), s("do", "What to do then, in words"))),
        Tool("trigger_remove", "Remove an automation.", listOf(s("id", "Its id, from triggers"))),
        Tool("noticed", "What you noticed the user asks for regularly on this phone, and doing it for them by itself. list for 'what have you noticed about me?'. accept ONLY after the user says yes to an offer or picks one from the list: makes an automation that does it. forget one, forget_all, off / on to stop or restart noticing. On a no, do nothing.",
            listOf(s("action", "What to do", true, "list", "accept", "forget", "forget_all", "on", "off"), s("which", "Its number or words from it, e.g. 'AC'; leave out for the one just offered", false), s("at", "For accept: another time, HH:mm", false),
                s("days", "For accept: other days: daily, weekdays, weekends, 'mon wed'", false), s("skip", "For accept: steps to leave out, separated by ';'", false))),
        Tool("home_routine", "The user's home routines, such as goodnight, home, leaving and morning. Run one when they say its name or its phrase (\"goodnight\", \"I'm leaving\"): this phone does the AC, remotes, sound and alarm steps, and answers what is left for the PC. Say what was left out, briefly.", listOf(s("action", "run one, or list them all with their times", true, "run", "list"), s("name", "For run: the routine or what the user said", false))),
        Tool("screen_read", "Read what is on the phone's screen now, to operate an app step by step.", listOf()),
        Tool("tap", "Tap something on the screen by its words.", listOf(s("text", "The words on it"))),
        Tool("type_text", "Type into the box in focus.", listOf(s("text", "What to type"))),
        Tool("scroll", "Scroll the screen.", listOf(s("direction", "Which way", true, "up", "down"))),
        Tool("nav", "A system button.", listOf(s("where", "Which", true, "back", "home", "recents", "notifications", "quick settings"))),
        Tool("screenshot", "Take a screenshot into the gallery.", listOf()),
        Tool("lock", "Lock the phone.", listOf()),
        Tool("check_yourself", "Open the self-check: it tries what works on this phone and shows the list. For 'check yourself' or 'is everything working'.", listOf()),
        Tool("remember", "Save a lasting fact about the user or something they ask you to remember. It reaches the PC's memory too.", listOf(s("category", "Where it belongs", true, *MemoryBook.CATEGORIES.toTypedArray()), s("key", "A short name, e.g. sister_name"), s("value", "The fact, in one sentence"))),
        Tool("learn_word", "Keep how a name or word is said, and what it was misheard as, for this phone and the PC. For \"it's pronounced...\" and \"no, I said...\".", listOf(s("word", "The name or word, spelled correctly"), s("sounds_like", "Respelled for an English reader, e.g. shiv-awn", false), s("heard_as", "What it was wrongly taken for", false))),
        Tool("recall", "Look in memory for something the user told you.", listOf(s("query", "What to look for; empty for the latest", false))),
        Tool("forget", "Delete something from memory when the user asks. With a person's name it takes away everything about them, after the user confirms.", listOf(s("what", "What to forget"))),
        Tool("person", "What the user has told you about someone in their life, on one card: how they know them, what was last talked about, promises and loans both ways, birthdays, gift ideas. Use it for 'tell me about Priya before I see her', 'what did I promise Dev', 'when is Mum's birthday', 'what could I give Riya'. Say only what is on the card, the most useful first.",
            listOf(s("who", "The name, or 'my sister'; leave out for what is coming up with everyone: birthdays, open promises, whom to call", false))),
        Tool("person_note", "Keep something about a person the user knows. promise: a promise, theirs or the user's (what, date it is due); promise_done, promise_drop; date: a birthday or other yearly date (date, occasion); gift: an idea for a gift; gave: a gift they were given; talked: the user met or spoke to them (what was talked about, date); keep_in_touch: remind the user to call them (every_days, 0 to stop; what = who they are).",
            listOf(s("action", "What to keep", true, "promise", "promise_done", "promise_drop", "date", "gift", "gave", "talked", "keep_in_touch"), s("who", "The person's name", false), s("what", "The promise, the gift, what was talked about, or a note", false),
                s("date", "yyyy-MM-dd, today, tomorrow, yesterday or a weekday; for a birthday MM-dd when the year isn't known", false), s("direction", "For promise: mine if the user promised, theirs if the other person did", false, "mine", "theirs"),
                s("occasion", "For date: birthday if not said, or anniversary, …", false), i("every_days", "For keep_in_touch", false))),
        Tool("show_memory", "Open the page on the phone where the user can look through what you remember, and correct or forget it.", listOf(s("search", "Only about this, e.g. a name", false))),
        Tool("remember_place", "Remember the spot where the phone is now, e.g. where the car is parked.", listOf(s("name", "What to call it"))),
        Tool("find_place", "How far a remembered spot is and which way, or open the directions to it.", listOf(s("name", "What it was called"), b("directions", "Open the directions in the map app", false))),
        Tool("now_playing", "What is playing on this phone: app, title, artist.", listOf()),
        Tool("photos_to_pc", "Send the phone's latest photos or screenshots to the PC in full quality. They wait if the PC is away. Other files: the user shares them to Jarvis from any app.", listOf(i("count", "How many, 1-20", false), s("kind", "Which", false, "camera", "screenshots"))),
        Tool("pick_up", "Open or copy on one device what the user has open or copied on the other, only when they ask: from_pc = 'open what I had on my PC', to_pc = 'open this page on my PC'. Copied text is never shown to you. Only while the PC is reachable.",
            listOf(s("way", "Which way", true, "from_pc", "to_pc"), s("what", "any, page, document (from_pc only), copied, or photo (the newest one, to_pc only)", false, "any", "page", "document", "copied", "photo"))),
        Tool("carry_on_at_pc", "Move this conversation to the PC when the user asks to carry on there. Only works while the PC is reachable.", listOf()),
        Tool("pc_conversation", "What was said between the user and you on their PC in the last half hour. Use it when they carry on with something you know nothing about, or ask where you were.", listOf()),
        Tool("leave_for_pc", "Leave something only the PC can do (files, PC apps, email). It runs when the PC is next reachable. Offer this; use it when the user agrees or asks.", listOf(s("command", "The request, complete in itself"))),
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
        val guard = Solo.guard                                     // the yes comes on another thread
        if (asks(guard, name, a)) {
            val hands = name in Solo.Guard.HANDS
            val what = a.keys().asSequence().joinToString("\n") { "$it: ${a.opt(it)}" }.take(400)
            val (title, detail) = if (hands) "Operate the app on screen" to "After reading outside text, Jarvis wants to do this:\n$what"
                else if (Looking.on) LookRules.card(name, a, Days.now().toLocalDate())
                else name.replace('_', ' ').replaceFirstChar { it.uppercase() } to "After reading outside text, Jarvis wants to do this:\n$what"
            ask(title, detail) {
                if (hands) guard.allowHands()
                val r = act(c, name, a)
                PhoneActions.Result(r.optString("status") != "failed", r.optString("text"))
            }
        } else act(c, name, a).also { if ((name in Solo.Guard.READS && (name != "camera" || (a.optString("action") == "look" && it.optString("status") == "done"))) || name == "on_the_move" && a.optString("action") in setOf("read", "leave")) guard.read() }
    } catch (e: Exception) {
        failed("It failed: ${e.message}")
    }

    /** Looking up your own notes and lists changes nothing. The camera asks only to be switched on, when it may not have been you who wanted that. */
    private fun asks(guard: Solo.Guard, name: String, a: JSONObject): Boolean = when {
        name == "camera" -> a.optString("action") == "open" && !Looking.on && guard.outside()
        name == "note" || name == "shopping" -> a.optString("action") !in setOf("read", "search", "show") && guard.asks(name)
        name == "focus" -> a.optString("action") !in setOf("stop", "status") && guard.asks(name)
        else -> guard.asks(name)
    }

    private fun act(c: Context, name: String, a: JSONObject): JSONObject = try {
        when (name) {
            "web_search" -> TextTalk.search(c, a.optString("query"))
            "call", "text", "whatsapp" -> reach(c, name, a)
            "reply_notification" -> replyTo(c, a)
            "tap" -> if (risky(a.optString("text"))) ask("Tap “${a.optString("text")}”", "In the app open on your phone") { PhoneActions.run(c, name, a) } else of(PhoneActions.run(c, name, a))
            "remote" -> remote(c, a)
            "remotes" -> Prefs(c).irCodes.let { ir -> done(if (ir.length() == 0) "None saved yet" else ir.keys().asSequence().joinToString("; ") { d -> "$d: " + ir.getJSONObject(d).keys().asSequence().joinToString(", ") }) }
            "save_remote" -> saveRemote(c, a)
            "remember" -> done("Saved as " + PhoneMemory.remember(c, a.optString("category"), a.optString("key"), a.optString("value").ifBlank { return failed("Nothing to save") }).replace('_', ' '))
            "learn_word" -> Names.learn(c, a.optString("word"), a.optString("sounds_like"), a.optString("heard_as"))?.let { done("Learnt: " + Names.write(it)) } ?: failed("Which name or word?")
            "recall" -> PhoneMemory.use(c) { it.recall(a.optString("query")) }.let { l -> done(if (l.isEmpty()) "Nothing in memory about that" else l.joinToString("\n") { "${it.key.replace('_', ' ')}: ${it.value} (${it.updated})" }) }
            "show_memory" -> of(PhoneActions.showMemory(c, a.optString("search")))
            "person" -> of(People.about(c, a.optString("who").trim()))
            "person_note" -> of(People.note(c, a))
            "forget" -> People.toForget(c, a.optString("what").replace(Regex("^(?:everything|all)\\s+(?:about|on)\\s+", RegexOption.IGNORE_CASE), "").trim())?.let { (who, n) ->
                ask("Forget $who", "Everything about $who: $n ${if (n == 1) "thing" else "things"} on this phone, and on your PCs also conversations and meeting notes. It can't be undone on the phone.") { People.forget(c, who) } }
                ?: PhoneMemory.forget(c, a.optString("what")).let { l -> if (l.isEmpty()) failed("Nothing in memory matches that") else done("Forgot: " + l.joinToString(", ")) }
            "remember_place" -> place(c, a.optString("name"))
            "find_place" -> offering(c, PlaceStore.find(c, a.optString("name"), a.optBoolean("directions")))
            "photos_to_pc" -> of(FileDrop.photos(c, a.optString("kind"), a.optInt("count", 1)))
            "check_yourself" -> of(SelfCheck.open(c))
            "pick_up" -> of(PickUp.ask(a.optString("way"), a.optString("what")))
            "carry_on_at_pc" -> if (Hub.files) done(LinkActions.carryOnPc(c)) else failed("The PC isn't reachable right now")
            "reminder_add" -> remind(c, a)
            "reminders" -> { val now = LocalDateTime.now()
                val l = Reminders.all(c).map { "${it.id}. ${Reminders.say(it, now.toLocalDate())}" } + Reminders.pc(c).filter { it.at.isAfter(now) }.map { "From the PC: ${Reminders.say(it, now.toLocalDate())}" } + TriggerEngine.reminders(c).map { Places.line(it) }
                done(l.joinToString("\n").ifEmpty { "No reminders are set" }) }
            "reminder_remove" -> removeReminder(c, a.optString("what"))
            "calendar" -> calendar(c, a)
            "calendar_add" -> calendarAdd(c, a)
            "weather" -> weather(c, a.optString("date"), a.optString("city"))
            "interpreter" -> if (a.optString("action") == "stop") { Interpreter.stop(); done("Not interpreting") } else of(Interpreter.start(c, a.optString("language_a"), a.optString("language_b")))
            "my_day" -> myDay(c, a.optString("date"))
            "world_clock" -> WorldTime.tool(a, LocalDateTime.now(), java.time.ZoneId.systemDefault(), TravelNote.home(c)).let { (text, save) ->
                if (save != null && !TravelNote.setHome(c, save)) failed("I couldn't save your home time zone") else done(text) }
            "trip" -> Trips.tool(c, a).let { (text, ok) -> if (ok) done(text) else failed(text) }
            "shopping" -> shopping(c, a)
            "look_at_photo" -> look(c, a)
            "camera" -> Looking.run(c, a)
            "contact_add" -> PhoneActions.newContact(c, a).let { if (!it.ok) failed(it.text) else JSONObject().put("status", "waiting")
                .put("text", "NOT saved yet. The phone's contacts page is open with it filled in, and the user has to press Save there. Say so in one short sentence.") }
            "lecture_notes" -> of(Lecture.run(c, a)).also { if (a.optString("action") == "read") Solo.readPrivate() }
            Study.TOOL -> of(Study.run(c, a))
            Papers.TOOL -> of(Papers.run(c, a))
            "home_routine" -> if (a.optString("action") == "list") done(Routines.list(c)) else of(Routines.runNow(c, a.optString("name")))
            "noticed" -> Noticed.tool(c, a)
            "pc_conversation" -> of(PhoneMemory.pcConversation(c))
            "leave_for_pc" -> if (!Prefs(c).hubTalks) failed("This phone is linked to the home hub, which only does the AC, remotes and routines, so nothing here reaches a PC. It has to be asked on the PC") else { Hub.leaveForPc(c, a.optString("command"), if (Solo.automatic) Hub.By.TRIGGER else Hub.By.WORDS); done("Waiting for the PC") }
            "focus" -> PhoneActions.run(c, name, a).let { if (it.ok) done(it.text) else failed(it.text) }      // without what was missed: other people wrote that
            in names -> of(PhoneActions.run(c, name, a))
            else -> failed("There is no tool called $name on the phone")
        }
    } catch (e: Exception) {
        failed("It failed: ${e.message}")
    }

    private fun key(s: String) = s.lowercase().replace(Regex("\\b(my|the)\\b"), "").replace(Regex("[^a-z0-9]+"), "_").trim('_')

    /** Puts a question in front of the user and returns at once. */
    fun ask(title: String, detail: String, run: () -> PhoneActions.Result): JSONObject {
        Solo.ask(title, detail, run)
        if (Solo.automatic) return JSONObject().put("status", "waiting").put("text", "NOT done yet. It waits on the phone's screen for the user to press and hold: $title. Say so in one short sentence.")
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
                Pick.None -> return failed("Nobody called $who in the contacts. If that is a relation, like a sister, look up the name with recall and try that")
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

    /** The question names the exact conversation, and a yes answers that notification and no other. */
    private fun replyTo(c: Context, a: JSONObject): JSONObject {
        val text = a.optString("text").trim()
        if (text.isEmpty()) return failed("What should the reply say?")
        if (!NotifyService.enabled(c)) return failed("Notification access is off. In the Jarvis app menu choose \"Let Jarvis read notifications\".")
        return when (val p = (a.optString("from") to a.optString("app")).let { if (it.first.isBlank()) GoMode.replyTo() ?: it else it }.let { PhoneActions.whom(it.first, it.second) }) {
            is Missed.Pick.One -> ask("Reply to ${Missed.place(p.note)}", "“$text”" + (if (p.note.text.isBlank()) "" else "\nTo: ${Missed.clip(p.note.text)}")) {
                PhoneActions.run(c, "reply_notification", JSONObject().put("key", p.note.key).put("chat", Missed.chat(p.note.title)).put("text", text))
            }
            is Missed.Pick.Many -> failed("Several people match. Ask which: " + p.names.joinToString(", "))
            is Missed.Pick.None -> failed(p.why + ". A new message can go out with text or whatsapp instead")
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

    // ── the day ──────────────────────────────────────────────────────────────

    private fun remind(c: Context, a: JSONObject): JSONObject {
        val what = a.optString("what").trim().ifEmpty { return failed("Remind them of what?") }
        if (c.getSystemService(android.app.NotificationManager::class.java)?.areNotificationsEnabled() == false)
            return failed("Reminders are notifications, and those are off for Jarvis. Allow Notifications: app menu, PROTOCOLS.")
        if (a.optString("place").isNotBlank()) return offering(c, TriggerEngine.remindAt(c, a.optString("place"), what, each = a.optString("repeat").let { it.isNotBlank() && it != "none" }))
        val now = LocalDateTime.now()
        val time = Days.time(a.optString("time")) ?: return failed("What time? Give it as HH:mm")
        val day = Days.parse(a.optString("date"), now.toLocalDate()) ?: return failed("Give the date as yyyy-MM-dd")
        val repeat = a.optString("repeat").ifBlank { "none" }
        val asked = Reminders.Item(0, what, day.atTime(time), repeat)
        val weekend = repeat == "weekdays" && day.dayOfWeek >= java.time.DayOfWeek.SATURDAY
        val at = if (asked.at.isAfter(now) && !weekend) asked.at else Reminders.next(asked, now) ?: return failed("${Days.whole(asked.at, now.toLocalDate()).replaceFirstChar { it.uppercase() }} has already passed")
        return done("Reminder set: " + Reminders.say(Reminders.add(c, what, at, repeat), now.toLocalDate()))
    }

    private fun calendar(c: Context, a: JSONObject): JSONObject {
        if (!Agenda.allowed(c)) return failed(Agenda.ASK)
        val today = LocalDate.now()
        val from = Days.parse(a.optString("date"), today) ?: return failed("Give the date as yyyy-MM-dd")
        val days = a.optInt("days", 1).coerceIn(1, 31)
        return done(Agenda.say(Agenda.read(c, from, days), from, days, today))
    }

    private fun calendarAdd(c: Context, a: JSONObject): JSONObject {
        if (!Agenda.allowed(c)) return failed(Agenda.ASK)
        val title = a.optString("title").trim().ifEmpty { return failed("What is it called?") }
        val today = LocalDate.now()
        val day = Days.parse(a.optString("date").ifBlank { return failed("Which day?") }, today) ?: return failed("Give the date as yyyy-MM-dd")
        val all = a.optString("start").isBlank()
        val start = day.atTime(if (all) java.time.LocalTime.MIDNIGHT else Days.time(a.optString("start")) ?: return failed("Give the start as HH:mm"))
        val e = Agenda.Event(title, start, if (all) start.plusDays(1) else start.plusMinutes(a.optInt("minutes", 60).coerceIn(5, 1440).toLong()), all, a.optString("place").trim())
        val clash = Agenda.clashes(e, Agenda.read(c, day, 2))
        val name = Agenda.add(c, e) ?: return failed("There is no calendar on this phone that Jarvis can write to")
        return done("Added to $name: $title, " + (if (all) Days.day(day, today) + ", all day" else Days.whole(start, today)) +
            if (clash.isEmpty()) "" else ". It overlaps with " + clash.joinToString(", ") { it.title })
    }

    private val sky by lazy { Hub.client.newBuilder().callTimeout(8, java.util.concurrent.TimeUnit.SECONDS).build() }

    /** Where the weather is wanted: the city asked for, else where the phone is, else the home city. */
    private fun weatherPlace(c: Context, city: String): Sky.Place? {
        if (city.isBlank()) TriggerEngine.here(c)?.let { return Sky.Place("", it.first, it.second) }
        val name = city.ifBlank { Prefs(c).homeCity }.ifBlank { PhoneMemory.use(c) { b -> b.all().firstOrNull { it.category == "identity" && it.key in setOf("city", "home_city", "location", "hometown") }?.value.orEmpty() } }
        return if (name.isBlank()) null else Sky.find(sky, name.substringBefore(","))
    }

    private fun weather(c: Context, date: String, city: String): JSONObject = try {
        val day = Days.parse(date, LocalDate.now()); val p = if (day == null) null else weatherPlace(c, city)
        when {
            day == null -> failed("Give the date as yyyy-MM-dd")
            p == null -> failed(if (city.isBlank()) "The phone doesn't know where it is. Allow Location, or name a city." else "There is no place called $city")
            else -> Sky.say(Sky.forecast(sky, p), day)?.let { done((if (p.name.isEmpty()) "" else "${p.name}. ") + it) } ?: failed("The forecast only covers the next seven days")
        }
    } catch (e: java.io.IOException) { failed("The weather service can't be reached") }

    private fun myDay(c: Context, date: String): JSONObject {
        val today = LocalDate.now()
        val day = Days.parse(date, today) ?: return failed("Give the date as yyyy-MM-dd")
        val out = ArrayList<String>()
        out += if (!Agenda.allowed(c)) "The calendar isn't allowed yet: PROTOCOLS, \"Calendar\"." else {
            // Today's finished events are no longer news.
            val now = LocalDateTime.now()
            Agenda.say(Agenda.read(c, day, 1).filter { it.allDay || it.end.isAfter(now) }, day, 1, today).let { if (day == today && it.startsWith("Nothing")) "Nothing more in the calendar today" else it }
        }
        val w = weather(c, day.toString(), "")
        if (w.optString("status") == "done") out += w.optString("text")
        (Reminders.all(c) + Reminders.pc(c)).filter { it.at.toLocalDate() == day && (day != today || it.at.isAfter(LocalDateTime.now())) }.sortedBy { it.at }.takeIf { it.isNotEmpty() }?.let { l -> out += "Reminders: " + l.joinToString("; ") { "${Days.clock(it.at.toLocalTime())} ${it.what}" } }
        PhoneLists.use(c) { b -> b.lists.values.sumOf { it.size } }.let { if (it > 0) out += "$it ${if (it == 1) "thing" else "things"} to buy" }
        People.use(c) { it.forDay(day, today) }.takeIf { it.isNotEmpty() }?.let { out += "People: " + it.joinToString("; ") }
        if (day == today) Study.dueToday(c).let { if (it.isNotEmpty()) out += it }
        return done(out.joinToString("\n"))
    }

    private fun shopping(c: Context, a: JSONObject): JSONObject {
        val items = a.optString("items"); val list = a.optString("list")
        val r = when (a.optString("action")) {
            "add" -> PhoneLists.use(c, change = true) { it.add(items, list) }.let { l -> if (items.isBlank()) failed("Add what?") else done(if (l.isEmpty()) "That was on the list already" else "Added ${l.joinToString(", ")}") }
            "off" -> PhoneLists.use(c, change = true) { it.off(items, list) }.let { l -> if (l.isEmpty()) failed("Not on the list, or more than one thing matches. " + PhoneLists.use(c) { it.say(list) }) else done("Took off ${l.joinToString(", ")}") }
            else -> return done(PhoneLists.use(c) { it.say(list) })
        }
        Hub.shareMemory()
        return r
    }

    private fun look(c: Context, a: JSONObject): JSONObject {
        val kind = a.optString("kind").let { if (it == "any") "" else it }
        val r = PhoneActions.run(c, "photo_send", JSONObject().put("kind", kind).put("index", a.optInt("index", 1)).put("size", 1600))
        if (!r.ok) return failed(r.text)
        return TextTalk.look(c, a.optString("question"), r.data?.optString("jpeg_b64").orEmpty())
    }

    // ── infrared ─────────────────────────────────────────────────────────────

    private val IR_NAMES = mapOf("aircon" to "ac", "air_con" to "ac", "air_conditioner" to "ac", "air_conditioning" to "ac", "television" to "tv", "telly" to "tv")
    private fun device(s: String) = key(s).let { IR_NAMES[it] ?: it }

    private fun button(have: JSONObject, want: String): String? =
        listOf(want, "temp_$want", "power").firstOrNull { have.has(it) && (it != "power" || want in setOf("on", "off", "power")) }

    /** The saved code [remote] would send for this button, or "". */
    fun buttonCode(c: Context, device: String, button: String): String =
        Prefs(c).irCodes.optJSONObject(device(device))?.let { have -> button(have, key(button))?.let { have.optString(it) } }.orEmpty()

    /** What a press of this remote comes down to, {"device", "button"}. Null for a power button, which could do the opposite. */
    fun pressed(c: Context, a: JSONObject): JSONObject? {
        val dev = device(a.optString("device")); val have = Prefs(c).irCodes.optJSONObject(dev) ?: return null
        return button(have, key(a.optString("button")))?.takeIf { it != "power" }?.let { JSONObject().put("device", dev).put("button", it) }
    }

    /** Is the AC's [button] really one power button, which could just as well do the opposite? */
    fun toggles(c: Context, button: String): Boolean = Prefs(c).irCodes.optJSONObject("ac")?.let { button(it, button) } == "power"

    private fun remote(c: Context, a: JSONObject): JSONObject {
        val p = Prefs(c); val dev = device(a.optString("device"))
        val buttons = p.irCodes.optJSONObject(dev) ?: return failed("No $dev remote is saved on this phone. Codes come over from the PC, or can be pasted here.")
        val want = key(a.optString("button"))
        val button = button(buttons, want)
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

    private fun place(c: Context, name: String): JSONObject = offering(c, PlaceStore.remember(c, name))

    /** After something about a place was done: offers to take older places out of the synced memory, once. */
    private fun offering(c: Context, r: PhoneActions.Result): JSONObject = if (r.ok) done(r.text + PlaceActions.offer(c)) else failed(r.text)

    /** Those with a time and those at a place, by their words ("the milk one", "the one for work") or a number. */
    private fun removeReminder(c: Context, words: String): JSONObject {
        val today = LocalDate.now(); val atPlaces = TriggerEngine.reminders(c)
        // A place reminder has no number to say, so it gets one below zero here.
        val all = Reminders.all(c) + atPlaces.mapIndexed { n, r -> Reminders.Item(-1 - n, Places.line(r), LocalDateTime.now()) }
        val hit = Reminders.find(all, words)
        fun say(i: Reminders.Item) = if (i.id < 0) i.what else "${i.id}. ${Reminders.say(i, today)}"
        if (hit.isEmpty()) return failed("No reminder matches that")
        if (hit.size > 1) return failed("Several match. Ask which, and use its number or its exact words: " + hit.joinToString("; ") { say(it) })
        val i = hit[0]
        if (i.id < 0) TriggerEngine.remove(c, atPlaces[-1 - i.id].id) else Reminders.remove(c, hit)
        return done("Removed: ${i.what}")
    }
}
