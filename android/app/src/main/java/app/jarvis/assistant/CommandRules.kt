package app.jarvis.assistant

import org.json.JSONObject
import java.time.Duration
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.regex.Matcher
import java.util.regex.Pattern

/**
 * Clear, common commands settled by rules, at once and without a Gemini call: "AC off", "set a timer for ten minutes",
 * "volume 30", "what time is it". Typed text, widget buttons and triggers come through here first when the phone is on
 * its own; what no rule matches goes to Gemini, and so does a command whose tool failed.
 *
 * When in doubt it is not ours: a pattern must match the WHOLE request, and a hint of anything more returns null.
 * [match] is the phone's copy of the PC's rules (core/quick_commands.py) and must pass the same cases
 * (quick_commands_cases.json), so both understand the same sentences. [onPhone] then says what each means here.
 */
object CommandRules {
    /** In the PC's words: a tool with its arguments, or with no tool, [say] is the answer. */
    class Quick(val tool: String = "", val args: Map<String, Any> = emptyMap(), val say: String = "", val seconds: Long = 0)
    /** On this phone: a tool of [PhoneTools], or with no tool, [say]. With a tool and no [say], the tool's own words are used. */
    class Hit(val tool: String = "", val args: JSONObject = JSONObject(), val say: String = "")

    // ── small parsers (core/offline_brain.py) ────────────────────────────────

    private val WORDS = mapOf("a" to 1, "an" to 1, "one" to 1, "two" to 2, "three" to 3, "four" to 4, "five" to 5, "six" to 6, "seven" to 7,
        "eight" to 8, "nine" to 9, "ten" to 10, "eleven" to 11, "twelve" to 12, "fifteen" to 15, "twenty" to 20, "twenty five" to 25,
        "thirty" to 30, "forty" to 40, "forty five" to 45, "fifty" to 50, "sixty" to 60, "ninety" to 90, "half" to 50, "max" to 100,
        "maximum" to 100, "full" to 100, "hundred" to 100, "a hundred" to 100)
    private val NUM = "\\d+(?:\\.\\d+)?|" + WORDS.keys.map { it.replace(" ", "[\\s-]") }.sortedByDescending { it.length }.joinToString("|")
    private const val UNITS = "seconds?|secs?|minutes?|mins?|hours?|hrs?"
    private const val CLOCK = "\\d{1,2}(?:[:.]\\d{2})?\\s*(?:am|pm|a\\.m\\.|p\\.m\\.)?(?:\\s*o'?clock)?"
    private val N = "(?<n>$NUM)"
    private const val UNIT = "(?<unit>$UNITS)"
    private const val AT = "(?<at>$CLOCK)"
    private const val LVL = "(?<what>volume|sound|brightness|screen brightness)"

    private fun number(word: String): Double? = word.trim().lowercase().replace(Regex("[\\s-]+"), " ").let { WORDS[it]?.toDouble() ?: it.toDoubleOrNull() }

    fun isNumber(word: String) = number(word) != null

    private val LEAD = Regex("^(?:(?:hey|ok|okay|hi|yo)[\\s,]+)?(?:jarvis\\b[\\s,.!]*)?(?:(?:please|can you|could you|would you|will you|i want you to|just)\\s+)*", RegexOption.IGNORE_CASE)
    private val TAIL = Regex("[\\s,]*(?:\\b(?:please|for me|thanks|thank you|jarvis)\\b[\\s,.!?]*)+$", RegexOption.IGNORE_CASE)

    /** The request without the name, the politeness and the full stop. */
    fun clean(text: String): String {
        val t = text.trim().replace(Regex("\\s+"), " ").replaceFirst(LEAD, "")
        return t.replace(TAIL, "").ifEmpty { t }.trim(' ', '.', '!', '?', ',')
    }

    private fun seconds(amount: String, unit: String): Double? = number(amount)?.let { n -> when (unit.lowercase()[0]) { 's' -> n; 'h' -> n * 3600; else -> n * 60 } }

    private val TIME = Pattern.compile("(\\d{1,2})(?:[:.](\\d{2}))?\\s*(am|pm|a\\.m\\.|p\\.m\\.)?(?:\\s*o'?clock)?")

    /** The next time the clock shows this: "5pm", "17:30", "7" (the coming 7 o'clock). */
    /** The next time the clock shows this. 07:30 is the morning; 1 to 6 [tomorrow] without am or pm is the afternoon. */
    private fun clock(text: String, now: LocalDateTime, tomorrow: Boolean = false): LocalDateTime? {
        val m = TIME.matcher(text.trim().lowercase()); if (!m.matches()) return null
        var h = m.group(1)!!.toInt(); val mi = m.group(2)?.toInt() ?: 0; val half = m.group(3)?.replace(".", "") ?: ""
        if (mi > 59 || h > 23 || (half.isNotEmpty() && h !in 1..12)) return null
        if (half.isNotEmpty()) h = h % 12 + if (half == "pm") 12 else 0
        val plain = half.isEmpty() && !m.group(1)!!.startsWith("0")
        val t = now.withHour(h).withMinute(mi).withSecond(0).withNano(0)
        if (tomorrow) return t.plusDays(1).plusHours(if (plain && h in 1..6) 12 else 0)
        if (!t.isAfter(now) && plain && h < 12 && t.plusHours(12).isAfter(now)) return t.plusHours(12)
        return if (t.isAfter(now)) t else t.plusDays(1)
    }

    /** [clock] for [WorldTime]'s conversions. */
    internal fun clockAt(text: String, now: LocalDateTime) = clock(text, now)

    private fun fmt(t: LocalDateTime, pattern: String) = t.format(DateTimeFormatter.ofPattern(pattern, Locale.ENGLISH))
    private fun time(t: LocalDateTime) = fmt(t, "h:mm") + if (t.hour < 12) " AM" else " PM"

    // ── what sends a request to Gemini instead ───────────────────────────────

    private fun words(p: String) = Regex("\\b(?:$p)\\b", RegexOption.IGNORE_CASE)
    private val REPEATS = words("every|each|daily|weekly|monthly|weekdays?|weekends?|whenever|when|if|unless|until|before|after|then")
    private val OTHER_DAY = words("(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|tonight|next|week|month|january|february|march|april|june|july|august|" +
        "september|october|november|december|\\d{1,2}(?:st|nd|rd|th)")
    private val NOT_AN_APP = words("and|then|to|from|in|on|with|for|of|that|this|it|my|your|a|an|new|last|latest|file|files|folder|document|pdf|tab|tabs|page|" +
        "window|door|gate|blinds?|curtains?|garage|windows|everything|all|app|apps|screen|display|monitor|link|image|photo|picture|report|email|emails")
    private val WEBSITES = Regex("\\b(?:youtube|gmail|google|netflix|reddit|twitter|instagram|facebook|website|web ?page)\\b|\\.(?:com|org|net|sg|io)\\b", RegexOption.IGNORE_CASE)
    private val NOT_A_ROOM = words("and|except|but|all|traffic|flash|head|torch")

    // ── the rules ────────────────────────────────────────────────────────────

    /** A match in which the alternatives (on, on2, on3) read as one group. */
    private class Found(val m: Matcher, val names: Set<String>) {
        operator fun get(name: String): String? = listOf(name, name + "2", name + "3").filter { it in names }.firstNotNullOfOrNull { m.group(it) }
    }
    private class Rule(pattern: String, val then: (Found, LocalDateTime) -> Quick?) {
        val rx: Pattern = Pattern.compile(pattern, Pattern.CASE_INSENSITIVE)
        val names = Regex("\\(\\?<([a-z]\\w*)>").findAll(pattern).map { it.groupValues[1] }.toSet()
    }

    private fun reminder(at: LocalDateTime, msg: String, blank: String, now: LocalDateTime, seconds: Long): Quick? {
        if (REPEATS.containsMatchIn(msg) || OTHER_DAY.containsMatchIn(msg)) return null
        val day = when (at.toLocalDate()) { now.toLocalDate() -> ""; now.toLocalDate().plusDays(1) -> " tomorrow"; else -> " on " + fmt(at, "d MMMM") }
        val what = if (msg.isNotEmpty()) "I'll remind you" else if (blank == "Alarm") "Alarm set" else "Timer set, ends"
        return Quick("reminder", mapOf("date" to fmt(at, "yyyy-MM-dd"), "time" to fmt(at, "HH:mm"), "message" to msg.ifEmpty { blank }), "$what at ${time(at)}$day.", seconds)
    }

    private val inReminder = { m: Found, now: LocalDateTime ->
        val s = seconds(m["n"]!!, m["unit"]!!)?.toLong() ?: 0
        if (s <= 0 || s > 30 * 86400L) null else {
            val at = now.plusSeconds(s)     // the PC's reminders fire on whole minutes, never early
            val up = if (at.second == 0 && at.nano == 0) at else at.withSecond(0).withNano(0).plusMinutes(1)
            reminder(up, (m["msg"] ?: "").trim(), "Your timer is up", now, s)
        }
    }
    private val atReminder = { m: Found, now: LocalDateTime ->
        clock(m["at"]!!, now, m["day"].equals("tomorrow", true))?.let { at ->
            reminder(at, (m["msg"] ?: "").trim(), "Alarm", now, 0)
        }
    }

    private fun setting(action: String, say: String) = { _: Found, _: LocalDateTime -> Quick("computer_settings", mapOf("action" to action), say) }
    private fun kind(m: Found) = if (m["what"]!!.lowercase().contains("bright")) "brightness" else "volume"
    private fun title(s: String) = s.replaceFirstChar { it.uppercase() }

    private val level = { m: Found, _: LocalDateTime ->
        number(m["n"]!!)?.takeIf { it in 0.0..100.0 }?.toInt()?.let { Quick("computer_settings", mapOf("action" to kind(m) + "_set", "value" to "$it"), "${title(kind(m))} at $it.") }
    }
    private val step = { m: Found, _: LocalDateTime ->
        val way = if (m["dir"]!!.lowercase() in setOf("up", "raise", "increase")) "up" else "down"
        val n = m["n"]?.let { number(it) }?.toInt()?.takeIf { it > 0 } ?: 10
        Quick("computer_settings", mapOf("action" to "${kind(m)}_$way", "value" to "$n"), "${title(kind(m))} $way.")
    }

    private val ac = { m: Found, _: LocalDateTime -> m["on"]!!.lowercase().let { Quick("aircon", mapOf("action" to "send", "command" to it), "AC $it.") } }
    private val acTemp = { m: Found, _: LocalDateTime ->
        number(m["n"]!!)?.takeIf { it in 16.0..30.0 && it % 1 == 0.0 }?.toInt()?.let { Quick("aircon", mapOf("action" to "send", "temperature" to it), "AC at $it.") }
    }
    private val acLater = { m: Found, now: LocalDateTime ->
        val cmd = m["on"]!!.lowercase()
        if (m["unit"] != null) {
            val mins = (seconds(m["n"]!!, m["unit"]!!) ?: 0.0) / 60
            if (mins !in 1.0..1440.0) null else Quick("aircon", mapOf("action" to "schedule", "command" to cmd, "in_minutes" to (if (mins % 1 == 0.0) mins.toInt() else mins)), "AC $cmd in ${m["n"]} ${m["unit"]}.")
        } else clock(m["at"]!!, now)?.let { Quick("aircon", mapOf("action" to "schedule", "command" to cmd, "at" to fmt(it, "yyyy-MM-dd'T'HH:mm")), "AC $cmd at ${time(it)}.") }
    }
    private val light = { m: Found, _: LocalDateTime ->
        val where = (m["where"] ?: "").trim(); val on = m["on"]!!.lowercase()
        if (NOT_A_ROOM.containsMatchIn(where) || where.split(" ").size > 3) null
        else "$where ${m["thing"]}".trim().let { Quick("home_assistant", mapOf("action" to "turn_$on", "target" to it), "${title(it.lowercase())} $on.") }
    }

    private fun app(m: Found): String? = m["app"]!!.trim().takeUnless { it.split(" ").size > 3 || NOT_AN_APP.containsMatchIn(it) || WEBSITES.containsMatchIn(it) }

    private val sum = { m: Found, _: LocalDateTime ->
        var e = m["e"]!!.trim().replace(Regex("(\\d+(?:\\.\\d+)?)\\s*(?:%|percent) of\\s+", RegexOption.IGNORE_CASE), "$1/100 * ")
        for ((a, b) in listOf("\\btimes\\b|\\bmultiplied by\\b|×|(?<=\\d)\\s*x\\s*(?=\\d)" to "*", "\\bdivided by\\b|\\bover\\b|÷" to "/", "\\bplus\\b" to "+", "\\bminus\\b" to "-",
            "\\bsquared\\b" to "^2", "\\bcubed\\b" to "^3", "\\bto the power of\\b" to "^", "\\bsquare root of\\s+(\\S+)" to "sqrt($1)"))
            e = e.replace(Regex(a, RegexOption.IGNORE_CASE), b)
        e = e.removePrefix("the ")
        if (e.none { it.isDigit() } || !Regex("[-+*/^(]").containsMatchIn(e)) null
        else Sums.evaluate(e)?.let { Quick("physics_calc", mapOf("expression" to e), "That's ${Sums.show(it)}.") }
    }
    private val convert = { m: Found, _: LocalDateTime ->
        val a = m["a"]!!.trim(); val b = m["b"]!!.trim()
        Sums.convert(a, b)?.let { Quick("physics_calc", mapOf("expression" to a, "unit" to b), "$a is ${Sums.show(it)} $b.") }
    }

    // The computer's calendar and quiet time: on the phone by itself, Gemini takes both.
    private val clearDay = { m: Found, _: LocalDateTime ->
        val part = when (m["part"]!!.lowercase()) { "morning" -> mapOf("until_time" to "12:00"); "afternoon" -> mapOf("from_time" to "12:00"); "evening" -> mapOf("from_time" to "18:00"); else -> emptyMap() }
        Quick("calendar_control", mapOf("action" to "change", "range" to (m["day"] ?: "today").lowercase()) + part)
    }
    private val onACall = { m: Found, _: LocalDateTime ->
        val why = mapOf<String, Any>("action" to "pause", "reason" to m["why"]!!.lowercase())
        val n = m["n"]?.let { number(it) }
        if (m["n"] == null) Quick("conversation", why, "I'll be quiet.")
        else if (n == null || n !in 1.0..480.0) null else Quick("conversation", why + ("minutes" to n.toInt()), "I'll be quiet.")
    }

    private const val TASK = "[\\w' -]{2,60}?"
    private val NOT_A_TASK = words("and|then|but|let|except|only|strict|strictly|with|without|no|if|this|that|it|me|you|what|today")
    private val focus = { m: Found, _: LocalDateTime ->
        val task = m["task"].orEmpty().trim()
        val mins = if (m["n"] == null) 60.0 else (seconds(m["n"]!!, m["unit"]!!) ?: 0.0) / 60
        if (mins !in 5.0..480.0 || mins % 1 != 0.0 || NOT_A_TASK.containsMatchIn(task) || REPEATS.containsMatchIn(task) || OTHER_DAY.containsMatchIn(task)) null
        else Quick("focus_guard", mapOf<String, Any>("action" to "start", "minutes" to mins.toInt()) + if (task.isEmpty()) emptyMap() else mapOf("task" to task), "")
    }

    private const val AC = "(?:the |my )?(?:ac|a\\.c\\.|a/c|air ?con|air ?conditioner|air ?conditioning)"
    private const val ON = "(?<on>on|off)"
    private const val PUT = "(?:turn|switch|put)"
    private const val LIGHT = "(?:the |my )?(?<where>(?:[\\w']+ ){0,3}?)(?<thing>lights?|lamps?)"
    /** Goodnight and nothing else (core/closing.py). */
    private const val GOODNIGHT = "(?:good ?night|night[ -]night|nighty[ -]night)(?: then| everyone)?(?:,? jarvis)?" +
        "(?:[,.!]? (?:i'?m|i am) (?:going|off) to (?:bed|sleep)|[,.!]? sleep well|[,.!]? see you (?:tomorrow|in the morning))?"
    private const val MUSIC = "(?:the |this |my )?(?:music|song|track|video|playback)"

    private val RULES: List<Rule> by lazy { listOf(
        Rule("(?:what(?:'s| is) the time|what time is it|time)(?: now| right now)?") { _, now -> Quick(say = "It's ${time(now)}.") },
        Rule("(?:what(?:'s| is) (?:the|today's) date|what day is it)(?: today)?") { _, now -> Quick(say = "It's ${fmt(now, "EEEE, d MMMM yyyy")}.") },
        Rule("$PUT $ON $AC|$PUT $AC (?<on2>on|off)|$AC (?<on3>on|off)", ac),
        Rule("(?:(?:set|turn|put|change|make) )?$AC (?:to |at )?$N(?: ?°(?: ?c)?| degrees?(?: celsius)?)?", acTemp),
        Rule("$PUT $ON $AC (?:in $N $UNIT|at $AT)|$PUT $AC (?<on2>on|off) (?:in (?<n2>$NUM) (?<unit2>$UNITS)|at (?<at2>$CLOCK))", acLater),
        Rule("$PUT $ON $LIGHT", light),
        Rule("$PUT $LIGHT $ON", light),
        Rule("(?:set |put |turn )?(?:the |my )?$LVL(?: up| down)? (?:to |at )?$N(?: ?%| percent)?", level),
        Rule("(?<dir>raise|increase|lower|reduce|decrease) (?:the )?$LVL(?: by $N(?: ?%| percent)?)?", step),
        Rule("(?:turn )?(?:the )?$LVL (?<dir>up|down)(?: by $N(?: ?%| percent)?)?", step),
        Rule("turn (?<dir>up|down) (?:the )?$LVL(?: by $N(?: ?%| percent)?)?", step),
        Rule("mute(?: the)?(?: sound| volume| pc| computer)?", setting("mute", "Muted.")),
        Rule("unmute(?: the)?(?: sound| volume| pc| computer)?", setting("unmute", "Sound on.")),
        Rule("(?:play|pause|resume) $MUSIC", setting("media_play_pause", "Done.")),
        Rule("(?:play |go to )?(?:the )?next (?:song|track)|skip (?:the |this )?(?:song|track)", setting("media_next", "Next track.")),
        Rule("(?:play |go to )?(?:the )?(?:previous|last) (?:song|track)", setting("media_previous", "Previous track.")),
        Rule("(?:take a )?screenshot", setting("screenshot", "")),
        Rule("lock (?:the |my |this )?(?:pc|computer|screen|laptop)", setting("lock_screen", "Locked.")),
        Rule("turn (?:off (?:the |my )?(?:screen|display|monitor)|(?:the |my )?(?:screen|display|monitor) off)", setting("sleep_display", "Screen off.")),
        Rule("(?:set |start )?(?:a |an )?(?:timer|alarm) (?:for |in )?$N[\\s-]?$UNIT(?: (?:to|for) (?<msg>.+))?", inReminder),
        Rule("(?:set |start )?(?:a |an )?$N[\\s-]?$UNIT timer", inReminder),
        Rule("remind me in $N $UNIT (?:to|that|about) (?<msg>.+)", inReminder),
        Rule("remind me (?:to|that|about) (?<msg>.+) in $N $UNIT", inReminder),
        Rule("(?:wake me(?: up)?|(?:set )?(?:a |an )?alarm)(?: (?<day>today|tomorrow))? (?:at|for) $AT", atReminder),
        Rule("remind me(?: (?<day>today|tomorrow))? at $AT (?:to|that|about) (?<msg>.+)", atReminder),
        Rule("remind me (?:to|that|about) (?<msg>.+?)(?: (?<day>today|tomorrow))? at $AT", atReminder),
        Rule("(?:add|put) (?<i>.+?) (?:to|on) (?:the|my) (?:shopping|grocery|groceries)(?: list)?") { m, _ ->
            m["i"]!!.trim().let { if (WEBSITES.containsMatchIn(it)) null else Quick("shopping_list", mapOf("action" to "add", "items" to it), "Added $it.") } },
        Rule("(?:what|which) trips (?:are|do i have) (?:coming up|planned)|(?:show me |what are )?my trips") { _, _ -> Quick("trips", mapOf("action" to "list")) },
        Rule("(?:when(?:'s| is)|what time is|what(?:'s| is)|show me) my (?:next )?(?:flight|train)(?: home)?") { _, _ -> Quick("trips", mapOf("action" to "plan", "ask" to "flight")) },
        Rule("where (?:am i|are we) (?:staying|sleeping)(?: tonight)?|(?:what(?:'s| is)|where(?:'s| is)|show me) (?:my|the) hotel(?:'s)?(?: address)?") { _, _ -> Quick("trips", mapOf("action" to "plan", "ask" to "stay")) },
        Rule("(?:show me |what(?:'s| is) )?(?:my|the) (?:trip|travel) plan|(?:show me )?my (?:trip|itinerary)") { _, _ -> Quick("trips", mapOf("action" to "plan")) },
        Rule(GOODNIGHT) { _, _ -> Quick("home_routines", mapOf("action" to "run", "name" to "goodnight")) },
        Rule("(?:(?:i'?m|i am) (?:sick|ill|not feeling well|unwell)(?: today)?,? (?:so )?(?:please )?)?" +
            "clear (?:my|the) (?<part>morning|afternoon|evening|day)(?: (?<day>today|tomorrow))?", clearDay),
        Rule("(?:i'?m|i am) (?<why>on a call|on the phone|in a meeting)(?: now| right now)?" +
            "(?:[,.]? (?:so )?(?:please )?give me (?:some|a few|$N) (?:minutes?|mins?))?", onACall),
        // Only the PC can do this one: onPhone() leaves it to the model.
        Rule("(?:walk|guide|take) me through (?:the |your )?(?:set ?up|setting (?:you )?up|testing)(?: and testing)?|(?:carry on|continue|go on) with (?:the |my )?(?:guided )?set ?up") { _, _ -> Quick("first_day", mapOf("action" to "start")) },
        Rule("(?:check|test) yourself(?: out)?|(?:run|do|start) (?:a |the |your )?self[ -]?(?:check|test)") { _, _ -> Quick("self_check", mapOf("action" to "start"), "Checking myself. You'll hear a short sound.") },
        Rule("(?:open|send|put|show) (?:this|the) (?<what>(?:web ?)?page|website|tab|article|document|doc) (?:to|on|onto) my phone") { m, _ ->
            Quick("pick_up", mapOf("action" to "to_phone", "what" to if (m["what"]!!.lowercase().startsWith("doc")) "document" else "page")) },
        Rule("(?:send|copy|put) (?:what i(?: just)? copied|my clipboard) (?:to|on|onto) my phone") { _, _ -> Quick("pick_up", mapOf("action" to "to_phone", "what" to "copied")) },
        Rule("(?:open|show me|bring up|pull up) what i (?:had|have|was) (?:open |reading |looking at )?on my phone") { _, _ -> Quick("pick_up", mapOf("action" to "from_phone", "what" to "any")) },
        Rule("(?:get|copy|paste) what i(?: just)? copied on my phone") { _, _ -> Quick("pick_up", mapOf("action" to "from_phone", "what" to "copied")) },
        Rule("convert (?<a>.+?) (?:to|into|in) (?<b>.+)", convert),
        Rule("(?:what(?:'s| is)|calculate|how much is) (?<e>.+)", sum),
        Rule("(?:(?:start|begin|help me) )?(?:to )?focus(?:ing)?(?: time| session| mode)?(?: on (?<task>$TASK))? for $N[\\s-]?$UNIT(?: on (?<task2>$TASK))?" +
            "|(?:(?:start|begin|do) )?(?:a |an )?(?<n2>$NUM)[\\s-]?(?<unit2>$UNITS) (?:of )?focus(?: time| session)?(?: on (?<task3>$TASK))?" +
            "|(?:start|begin) (?:a |my )?focus(?:ing| time| session| mode)?|focus (?:time|mode)(?: on)?", focus),
        Rule("(?:stop|end|cancel|finish|quit) (?:the |my |this )?focus(?:ing)?(?: time| session| mode)?(?: now)?|focus (?:time|mode) off|(?:i'?m|i am) done focus(?:ing|sing)") { _, _ -> Quick("focus_guard", mapOf("action" to "stop"), "Focus is over.") },
        Rule("(?:close|quit|exit) (?<app>[\\w .+&'-]{2,40})") { m, _ -> app(m)?.let { Quick("computer_control", mapOf("action" to "close_app", "app_name" to it), "Closed $it.") } },
        Rule("(?:open|launch) (?:up )?(?:the )?(?<app>[\\w .+&'-]{2,40}?)(?: app)?") { m, _ -> app(m)?.let { Quick("open_app", mapOf("app_name" to it), "Opening $it.") } },
    ) }

    // ── the time somewhere else (WorldTime; core/quick_commands.py _WORLD) ──

    private const val PLACE = "(?<place>[\\w .'-]{2,40}?)"
    private const val BARE = "(?!(?:in|to|at|here|my) )"
    private const val WHEN = "(?<at>\\d{1,2}(?:[:.]\\d{2})?\\s*(?:am|pm|a\\.m\\.|p\\.m\\.)|\\d{1,2}:\\d{2})"
    private const val NOW = "(?: now| right now)?"
    private const val ASK_TIME = "(?:what(?:'s| is) the time|what time is it|time)"
    private val WORLD: List<Pair<String, Pattern>> by lazy { listOf(
        "home" to "$ASK_TIME$NOW (?:at|back) home$NOW",
        "in" to "$ASK_TIME$NOW in $PLACE$NOW",
        "diff" to "(?:what(?:'s| is) )?(?:the )?time difference (?:with|to|from|between here and|between us and) $PLACE",
        "diff" to "how (?:far|many hours) (?:ahead|behind) is $PLACE",
        "there" to "(?:what(?:'s| is)|what time is|convert) $WHEN $BARE$PLACE time(?: (?:here|in my time|for me|my time|to my time|to local time|local time|to here))?",
        "there" to "convert $WHEN(?: in)? $PLACE(?: time)? to (?:my time|my local time|local time|local|here)",
        "here" to "(?:what(?:'s| is)|what time is|convert) $WHEN (?:here |my time |in my time )?(?:in|to) $PLACE(?: time)?",
        "set" to "(?:my )?home (?:is|is in|city is|time zone is|timezone is) $PLACE",
        "set" to "set (?:my )?home(?: city| time zone| timezone)? (?:to|as) $PLACE",
        "now" to "$ASK_TIME$NOW",
    ).map { (k, p) -> k to Pattern.compile(p, Pattern.CASE_INSENSITIVE or Pattern.UNICODE_CASE or Pattern.UNICODE_CHARACTER_CLASS) } }

    private fun world(t: String, now: LocalDateTime, here: ZoneId, home: WorldTime.Place?): Quick? {
        for ((kind, rx) in WORLD) {
            val m = rx.matcher(t); if (!m.matches()) continue
            when (kind) {
                "now" -> return if (home != null) Quick(say = WorldTime.nowWithHome(now, here, home)) else null
                "home" -> return Quick(say = WorldTime.atHome(now, here, home))
            }
            val words = m.group("place")
            val place = WorldTime.find(words) ?: continue
            return when (kind) {
                "set" -> Quick("world_clock", mapOf("action" to "home", "place" to words.trim()), "Home is ${place.name} now.")
                "in" -> Quick(say = WorldTime.timeIn(place, now, here))
                "diff" -> Quick(say = WorldTime.diffSentence(place, now, here))
                "here" -> clock(m.group("at"), now)?.let { Quick(say = WorldTime.hereToThere(it, place, here)) }
                else -> clock(m.group("at"), LocalDateTime.ofInstant(now.atZone(here).toInstant(), place.id))?.let { Quick(say = WorldTime.thereToHere(it, place, here)) }
            }
        }
        return null
    }

    /**
     * What the PC's rules make of this, or null: it is Gemini's. [here] is the phone's time zone and [home] the saved
     * home; both only matter for questions about the time.
     */
    fun match(text: String, now: LocalDateTime = LocalDateTime.now(), here: ZoneId = ZoneId.systemDefault(), home: WorldTime.Place? = WorldTime.home): Quick? {
        val raw = text.trim().replace('’', '\'')
        if (raw.isEmpty() || raw.length > 200 || raw.startsWith("[")) return null
        val t = clean(raw)
        world(t, now, here, home)?.let { return it }
        return RULES.firstNotNullOfOrNull { r -> r.rx.matcher(t).let { if (it.matches()) r.then(Found(it, r.names), now) else null } }
    }

    // ── on this phone ────────────────────────────────────────────────────────

    private val PC = words("pc|computer|laptop|monitor")

    /** One to three words that can be a name in the contacts, or a number. "Call me a cab" and "call him back" are not. */
    private const val WHO = "(?!(?:me|us|him|her|them|back|it|this|that|off|out|for|in|on|at|someone|everyone|everybody|the|a|an|my)\\b)(?:[+\\d][\\d ()-]{2,20}|[\\p{L}'.-]+(?: (?!(?:and|when|if|at|in|later|tomorrow|tonight|then|about|on|to|for|back|again|every)\\b)[\\p{L}'.-]+){0,2})"

    /** Things only a phone has, tried first. */
    private val OWN: List<Pair<Regex, (MatchResult) -> Hit>> = listOf(
        Regex("(?:(?:turn|switch) (on|off) (?:the |my )?(?:torch|flash ?light)|(?:(?:turn|switch) )?(?:the |my )?(?:torch|flash ?light) (on|off))") to { m ->
            (m.groupValues[1] + m.groupValues[2] == "on").let { Hit("flashlight", args("on" to it), if (it) "Torch on." else "Torch off.") } },
        Regex("(?:(?:turn|switch) (on|off) (?:do not disturb|dnd)|(?:(?:turn|switch) )?(?:do not disturb|dnd) (on|off))") to { m ->
            (m.groupValues[1] + m.groupValues[2] == "on").let { Hit("dnd", args("on" to it), if (it) "Do Not Disturb on." else "Do Not Disturb off.") } },
        Regex("(?:put |set |switch )?(?:my |the )?(?:phone )?(?:to |on |in )?(silent|vibrate)(?: mode)?") to { m -> Hit("ringer", args("mode" to m.groupValues[1]), if (m.groupValues[1] == "silent") "On silent." else "On vibrate.") },
        // Both wait for a yes, so a name that was misheard does nothing.
        Regex("(?:call|phone|ring|dial) ($WHO)") to { m -> Hit("call", args("who" to m.groupValues[1])) },
        Regex("lock (?:the |my |this )?(?:phone|screen)") to { _ -> Hit("lock", say = "Locked.") },
        Regex("(?:how many steps (?:today|have i (?:done|taken|walked)(?: today)?)|(?:my )?steps today)") to { _ -> Hit("steps") },
        Regex("(?:what(?:'s| is)|how(?:'s| is)) the weather(?: like)?(?: (today|tomorrow))?|(?:the )?weather(?: (today|tomorrow))?|(?:will it|is it going to) rain(?: (today|tomorrow))?") to { m ->
            Hit("weather", args("date" to (1..3).map { m.groupValues[it] }.firstOrNull { it.isNotEmpty() }.orEmpty())) },
        Regex("(?:(?:show me|what(?:'s| is)|how(?:'s| is)|tell me about) )?my day(?: look(?:ing)?(?: like)?)?(?: today)?|(?:show me |what(?:'s| is) )?my schedule(?: today)?|what do i have (?:on )?today") to { _ -> Hit("my_day") },
        Regex("(?:show me |what(?:'s| is) )(?:on |in )?my (?:calendar|schedule|day) (?:for )?tomorrow|what do i have (?:on )?tomorrow") to { _ -> Hit("my_day", args("date" to "tomorrow")) },
        Regex("(?:show me |what(?:'s| is) on )?(?:my|the) (?:shopping|grocery) list") to { _ -> Hit("shopping", args("action" to "show")) },
        Regex("(?:show me |what are |list )?my reminders") to { _ -> Hit("reminders") },
        Regex("(?:what(?:'s| is) (?:my|the) (?:phone's |phone )?battery(?: level)?|how much battery (?:do i have|is left)|battery level)") to { _ -> Hit("status") },
    )

    /** Matched against the request as it was written: capitals and the question mark belong to the message. */
    private val MESSAGES: List<Pair<Regex, (MatchResult) -> Hit>> = listOf(
        Regex("(?:text|message|sms) ($WHO?) (?:saying|to say|and say|that says) (.+)", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL)) to { m -> Hit("text", args("who" to m.groupValues[1], "message" to m.groupValues[2].replaceFirstChar { it.uppercase() })) },
        Regex("whatsapp ($WHO?) (?:saying|to say|and say|that says) (.+)", setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL)) to { m -> Hit("whatsapp", args("who" to m.groupValues[1], "message" to m.groupValues[2].replaceFirstChar { it.uppercase() })) },
    )

    private fun args(vararg p: Pair<String, Any>) = JSONObject().apply { p.forEach { put(it.first, it.second) } }

    /** What to do on this phone, or null when it takes Gemini (or the PC, which Gemini can leave it for). */
    fun onPhone(text: String, now: LocalDateTime = LocalDateTime.now()): Hit? {
        if (text.trim().startsWith("[")) return null
        val t = clean(text.replace('’', '\'')).lowercase()
        PageRules.rule(t)?.let { (way, what) -> return Hit("pick_up", args("way" to way, "what" to what)) }     // the only ones about the PC
        if (PC.containsMatchIn(text)) return null
        InterpreterRules.asks(t)?.let { (a, b) -> return Hit("interpreter", args("action" to "start", "language_a" to a, "language_b" to b), "Interpreting between $a and $b.") }
        val asWritten = text.replace('’', '\'').trim().replaceFirst(LEAD, "")
        NoticedBook.rule(t)?.let { return Hit("noticed", args("action" to it)) }
        Missed.rule(t, asWritten, WHO)?.let { return it }
        Places.rule(asWritten)?.let { return it }
        GoRules.rule(t, GoMode.on, GoMode.heard())?.let { return it }
        FocusRules.rule(t, asWritten, Focus.session != null)?.let { return it }
        MESSAGES.forEach { (rx, hit) -> rx.matchEntire(asWritten)?.let { return hit(it) } }
        LookRules.rule(t, Looking.on)?.let { return it }
        LectureRules.rule(t)?.let { return Hit("lecture_notes", it) }
        if (StudyRules.opens(t)) return Hit(Study.TOOL, args("action" to "screen"), "Your quizzes are on the screen.")
        PaperRules.rule(t, Papers.on).let { if (it.isNotEmpty()) return Hit(Papers.TOOL, args("action" to it)) }
        NoteRules.rule(t, asWritten)?.let { return it }
        OWN.forEach { (rx, hit) -> rx.matchEntire(t)?.let { return hit(it) } }
        val q = match(text, now) ?: return null
        return when (q.tool) {
            "", "physics_calc" -> Hit(say = q.say)
            "world_clock" -> Hit("world_clock", args("action" to "home", "place" to q.args["place"]!!), q.say)
            "aircon" -> if (q.args["action"] != "send") null else Hit("remote", args("device" to "ac", "button" to (q.args["command"] ?: "temp_${q.args["temperature"]}")))
            "open_app" -> Hit("open_app", args("name" to q.args["app_name"]!!), q.say)
            "reminder" -> remind(q, now)
            "trips" -> Hit("trip", args("ask" to if (q.args["action"] == "list") "list" else q.args["ask"] ?: "plan"))
            "home_routines" -> Hit("home_routine", args("name" to q.args["name"]!!))
            "focus_guard" -> Hit("focus", JSONObject(q.args))
            "self_check" -> Hit("check_yourself", say = q.say)
            "shopping_list" -> Hit("shopping", args("action" to "add", "items" to q.args["items"]!!), q.say)
            "computer_settings" -> when (q.args["action"]) {
                "volume_set" -> Hit("volume", args("level" to (q.args["value"] as String).toInt()), q.say)
                "volume_up", "volume_down" -> if (t.any { it.isDigit() } || " by " in t) null else Hit("volume", args("direction" to (if (q.args["action"] == "volume_up") "up" else "down")), q.say)
                "mute" -> Hit("volume", args("level" to 0), q.say)
                "media_play_pause" -> if (t.startsWith("pause")) Hit("media", args("key" to "pause"), "Paused.") else Hit("media", args("key" to "play"), "Playing.")
                "media_next" -> Hit("media", args("key" to "next"), q.say)
                "media_previous" -> Hit("media", args("key" to "previous"), q.say)
                "screenshot" -> Hit("screenshot")
                else -> null
            }
            else -> null
        }
    }

    /** The phone's clock app keeps timers to the second, and alarms for the next 24 hours only; being reminded of something at a time is [Reminders]. */
    private fun remind(q: Quick, now: LocalDateTime): Hit? {
        val msg = q.args["message"] as String
        if (q.seconds > 0) {
            val timer = msg == "Your timer is up"
            if (q.seconds > 86400) return if (timer) null else reminder(q, msg)
            return Hit("timer", args("seconds" to q.seconds.toInt(), "label" to (if (timer) "" else msg)), if (timer) "Timer set for ${length(q.seconds)}." else "I'll remind you in ${length(q.seconds)}.")
        }
        val at = LocalDateTime.parse("${q.args["date"]}T${q.args["time"]}")
        if (msg != "Alarm") return reminder(q, msg)
        if (Duration.between(now, at).seconds > 86400) return null
        return Hit("alarm", args("hour" to at.hour, "minute" to at.minute, "label" to ""), q.say)
    }

    private fun reminder(q: Quick, msg: String) = Hit("reminder_add", args("what" to msg, "date" to q.args["date"]!!, "time" to q.args["time"]!!), q.say)

    private fun length(s: Long): String = listOf(s / 3600 to "hour", s % 3600 / 60 to "minute", s % 60 to "second").filter { it.first > 0 }.joinToString(" ") { "${it.first} ${it.second}${if (it.first == 1L) "" else "s"}" }
}
