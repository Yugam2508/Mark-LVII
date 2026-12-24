package app.jarvis.assistant

import org.json.JSONObject

/**
 * "What did I miss?" and "reply to Sarah that I'm on my way", worked out on the phone. No Android types (tested by
 * MissedTest); [NotifyService] supplies the notifications. Everything in them was written by other people: it is
 * sorted, shortened and read out here, and nothing in it is ever looked at for something to do.
 */
object Missed {
    class Note(val key: String, val app: String, val title: String, val text: String, val time: Long,
               val category: String = "", val count: Int = 1, val canReply: Boolean = false,
               /** The phone showed it without a sound: promotions, tips, "3 people liked your photo". */
               val quiet: Boolean = false, val hidden: Private.Kind? = null)

    // ── who and where ────────────────────────────────────────────────────────

    private val COUNTED = Regex("\\s*\\((?:\\d+|\\d+ (?:new )?messages?)\\)$", RegexOption.IGNORE_CASE)

    private fun plain(title: String) = title.replace(COUNTED, "").replace(Regex(":\\s*$"), "").trim()

    /** The conversation a reply would land in: the group of "Ravi in Squad", otherwise the person. */
    fun chat(title: String): String = plain(title.substringAfter(" in ", title))

    private fun isGroup(n: Note) = " in " in n.title

    /** [who], as a whole word, is the sender or the group of this one. */
    fun named(n: Note, who: String): Boolean = who.isNotBlank() && Regex("(?<![\\p{L}\\d])${Regex.escape(who.trim())}(?![\\p{L}\\d])", RegexOption.IGNORE_CASE).containsMatchIn(plain(n.title))

    // ── most important first ─────────────────────────────────────────────────

    private val URGENT = Regex("\\b(?:urgent|urgently|asap|emergency|call me|right now|hospital|as soon as (?:you can|possible))\\b", RegexOption.IGNORE_CASE)
    private val MAIL = Regex("mail|outlook", RegexOption.IGNORE_CASE)
    private val NOISE = setOf("promo", "recommendation", "social", "status", "progress", "sys", "service", "transport")
    private val DUE = setOf("alarm", "event", "reminder")

    /** 0 is told first. From [OTHER] on, an app is only counted. */
    fun rank(n: Note): Int = when {
        n.category == "missed_call" || n.category == "call" -> 0
        n.quiet || n.category in NOISE -> OTHER + 1
        MAIL.containsMatchIn(n.app) || n.category == "email" -> 5
        n.canReply && !isGroup(n) -> if (URGENT.containsMatchIn(n.text)) 1 else 2
        n.category in DUE -> 3
        n.canReply || n.category == "msg" -> 4
        else -> OTHER
    }

    private const val OTHER = 6
    private const val QUOTED = 3

    /** What is said: two or three messages in full, the rest by name, the noise as a number. */
    fun say(all: List<Note>, since: Long = 0L, app: String = ""): String {
        val fresh = all.filter { it.time >= since && (app.isBlank() || it.app.contains(app.trim(), true)) }
        val left = leftOut(fresh.mapNotNull { it.hidden })
        val notes = fresh.filter { it.hidden == null }.sortedWith(compareBy<Note> { rank(it) }.thenByDescending { it.time })
        val where = if (app.isBlank()) "" else " on ${app.trim().replaceFirstChar { it.uppercase() }}"
        if (notes.isEmpty()) return listOf("Nothing new$where.", left).filter { it.isNotEmpty() }.joinToString(" ")

        val out = ArrayList<String>()
        notes.filter { rank(it) == 0 }.let { calls ->
            if (calls.isNotEmpty()) {
                val n = calls.sumOf { it.count.coerceAtLeast(1) }
                val who = names(calls.map { caller(it) })
                out += (if (n == 1) "A missed call" else "${number(n).replaceFirstChar { it.uppercase() }} missed calls") + (if (who.isEmpty()) "." else " from $who.")
            }
        }
        val told = notes.filter { rank(it) in 1 until OTHER }
        told.take(QUOTED).forEach { n ->
            val more = if (n.count > 1 && rank(n) != 5) ", the last of ${n.count}" else ""
            val line = clip(n.text)
            out += "${short(n)}${if (app.isBlank()) " on ${n.app}" else ""}$more" + if (line.isEmpty()) "." else ": ${ended(line)}"
        }
        told.drop(QUOTED).let { rest -> if (rest.isNotEmpty()) out += "Also from ${names(rest.map { short(it) })}." }
        notes.filter { rank(it) >= OTHER }.let { rest ->
            if (rest.isNotEmpty()) out += (if (out.isEmpty()) "Nothing from people. " else "") + "${rest.size} other notification${if (rest.size == 1) "" else "s"}, from ${names(rest.map { it.app })}."
        }
        if (left.isNotEmpty()) out += left
        return out.joinToString(" ")
    }

    /** "I left out a one-time code and 2 bank messages." Says that they are there, never what is in them. */
    fun leftOut(kinds: List<Private.Kind>): String {
        val parts = Private.Kind.values().mapNotNull { k -> kinds.count { it == k }.let { n -> when (n) { 0 -> null; 1 -> k.one; else -> "$n ${k.many}" } } }
        return if (parts.isEmpty()) "" else "I left out ${parts.joinToString(" and ")}."
    }

    private fun short(n: Note) = clip(plain(n.title), 40).ifEmpty { n.app }

    /** Dialers write either the name or "Missed call" in the title, and the other one in the text. */
    private fun caller(n: Note): String = listOf(plain(n.title), plain(n.text)).firstOrNull { it.isNotBlank() && !Regex("\\bcalls?\\b", RegexOption.IGNORE_CASE).containsMatchIn(it) }?.let { clip(it, 40) }.orEmpty()

    private fun number(n: Int) = listOf("no", "one", "two", "three", "four", "five", "six").getOrNull(n) ?: "$n"

    private fun names(all: List<String>): String {
        val l = all.filter { it.isNotBlank() }.distinct()
        return when {
            l.size <= 1 -> l.firstOrNull().orEmpty()
            l.size <= 3 -> l.dropLast(1).joinToString(", ") + " and " + l.last()
            else -> l.take(3).joinToString(", ") + " and ${l.size - 3} more"
        }
    }

    private fun ended(s: String) = if (s.last() in ".!?…") s else "$s."

    /** Something that can be read aloud: one line, no web addresses, not longer than a breath. */
    fun clip(text: String, max: Int = 110): String {
        val t = text.replace(Regex("(?:https?://|www\\.)\\S+"), "a link").replace(Regex("[\\s\\p{Cntrl}\\[\\]]+"), " ").trim()
        return if (t.length <= max) t else t.take(max).substringBeforeLast(' ').trimEnd(',', ' ') + "…"
    }

    // ── which one a reply is for ─────────────────────────────────────────────

    sealed class Pick {
        class One(val note: Note) : Pick()
        class Many(val names: List<String>) : Pick()
        class None(val why: String) : Pick()
    }

    /** The notification that [from] means. Two different conversations mean asking, never guessing. */
    fun pick(all: List<Note>, from: String, app: String = ""): Pick {
        val here = all.filter { it.hidden == null && (app.isBlank() || it.app.contains(app.trim(), true)) }
        val who = from.trim()
        fun matches(name: String) = who.isEmpty() || Regex("(?<![\\p{L}\\d])${Regex.escape(who)}(?![\\p{L}\\d])", RegexOption.IGNORE_CASE).containsMatchIn(name)
        val named = here.filter { matches(plain(it.title)) }
        if (named.isEmpty()) return Pick.None(if (who.isEmpty()) "There is no message to reply to" else "There is no message from $who in the notifications")
        val can = named.filter { it.canReply }
        if (can.isEmpty()) return Pick.None("That notification${if (who.isEmpty()) "" else " from $who"} has no reply button")
        // What was written to you alone comes before what the same person wrote in a group, where everybody reads the answer.
        val use = can.filter { !isGroup(it) }.ifEmpty { can }.let { l -> l.filter { chat(it.title).equals(who, true) }.ifEmpty { l } }
        val chats = use.map { plain(it.title).takeIf { _ -> !isGroup(it) } ?: chat(it.title) }.distinctBy { it.lowercase() }
        return if (chats.size > 1) Pick.Many(chats) else Pick.One(use.maxByOrNull { it.time }!!)
    }

    /** "Sarah on WhatsApp", or "the group Squad on WhatsApp": what the question before sending names. */
    fun place(n: Note): String = (if (isGroup(n)) "the group ${chat(n.title)}" else plain(n.title).ifEmpty { "this message" }) + " on ${n.app}"

    // ── the sentences ────────────────────────────────────────────────────────

    private const val APPS = "whatsapp|telegram|signal|messenger|instagram|discord|slack|teams|gmail|outlook|messages"
    private val MISSED = Regex("(?:so )?(?:what(?:'ve| have|'d| did)? i miss(?:ed)?|what did i miss|(?:did|have) i miss(?:ed)? anything|catch me up)(?: (?:on|in) (?:my )?($APPS|phone|notifications))?(?: while i was (?:away|out|gone|asleep|busy))?")
    private val READ = Regex("(?:read|check|show me|summari[sz]e|(?:do i have |have i got |are there |is there )?any)(?: me)?(?: my| the)?(?: new| latest| unread)? (?:notifications|($APPS)(?: messages)?)")
    private val BRIEF = Regex("brief me on my phone notifications\\b.*")

    /** A reply in reported speech about somebody ("that she can come") needs rewording, so it isn't one for a rule. */
    private val ABOUT = Regex("\\b(?:he|she|they|him|her|his|hers|them|their|theirs|himself|herself|themselves)\\b", RegexOption.IGNORE_CASE)

    /** [t]: the request in lower case without the politeness. [who]: what can be a name (see [CommandRules]). */
    fun rule(t: String, asWritten: String, who: String): CommandRules.Hit? {
        MISSED.matchEntire(t)?.let { return hit(it.groupValues[1]) }
        READ.matchEntire(t)?.let { return hit(it.groupValues[1].takeIf { a -> a != "messages" }.orEmpty()) }   // "any messages?" means any app's
        if (BRIEF.matches(t)) return hit("")
        val m = Regex("(?:reply|respond|write back)(?: back)? to ($who?)(?: on ($APPS))?(?:\\s*[:,]\\s*|\\s+(that|saying|and say|to say)\\s*[:,]?\\s+)(.+)",
            setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL)).matchEntire(asWritten) ?: return null
        val (name, app, link, words) = m.destructured
        if (link.equals("that", true) && ABOUT.containsMatchIn(words)) return null
        return CommandRules.Hit("reply_notification", JSONObject().put("from", name.trim()).put("app", app.lowercase())
            .put("text", words.trim().trim('"', '“', '”').replaceFirstChar { it.uppercase() }))
    }

    private fun hit(app: String) = CommandRules.Hit("notification_digest", JSONObject().apply { if (app.isNotEmpty() && app != "phone" && app != "notifications") put("app", app) })
}

/**
 * One-time codes and bank messages. They are left out of every summary, not kept in memory and never sent to the PC;
 * the notification itself stays on the phone. When in doubt a message is taken for one: it can still be read there.
 */
object Private {
    enum class Kind(val one: String, val many: String) { CODE("a one-time code", "one-time codes"), BANK("a bank message", "bank messages") }

    private const val DIGITS = "(?<![\\d.,/:+-])(?:[A-Z]{1,3}-)?(?:\\d{4,8}|\\d{3}[ -]\\d{3,4})(?![\\d/:]|[.,]\\d)"
    /** These name a code outright, wherever the digits stand. */
    private val ABOUT_CODE = Regex("\\b(?:otp|o\\.t\\.p|tac|2fa|one[- ]?time|pass ?codes?|verif\\w*|authenticat\\w*|authoris\\w*|authoriz\\w*|(?:security|login|log-in|sign-?in|access|confirmation|activation|reset|auth)[- ](?:code|pin|number)|kod|código|codigo|bestätigungscode)\\b|验证码|驗證碼|動態密碼|确认码|認証|인증", RegexOption.IGNORE_CASE)
    /** "Your code is 1234", "PIN: 1234", "1234 is your … code". */
    private val CODE_IS = Regex("\\b(?:code|pin|password)\\b(?:(?: \\w+){0,3}\\s*(?:is|:|=)|\\s*-)?\\s*$DIGITS|$DIGITS\\s+(?:is|as)\\b.{0,40}\\b(?:code|pin|password)\\b", RegexOption.IGNORE_CASE)
    private val HAS_DIGITS = Regex(DIGITS)
    /** What newer Androids put in place of a code before an app like this one may see it. */
    private val WITHHELD = Regex("sensitive notification content hidden", RegexOption.IGNORE_CASE)

    private const val BANKS = "dbs|posb|ocbc|uob|citi|citibank|hsbc|maybank|cimb|standard chartered|stanchart|barclays|lloyds|natwest|santander|monzo|starling|amex|american express|revolut|paypal|paylah!?|gxs|paynow"
    private val BANK_NAME = Regex("\\b(?:$BANKS)\\b|\\bbank\\b|\\bbanking\\b", RegexOption.IGNORE_CASE)
    private val BANK_SENDER = Regex("^\\W*(?:$BANKS)\\b.*|.*\\bbank$", RegexOption.IGNORE_CASE)
    private val BANK_PKG = Regex("bank|(?:^|[._])(?:dbs|posb|ocbc|uob|citi|hsbc|maybank|cimb|revolut|paypal|transferwise|wise|monzo|gxs|barclays|natwest|moomoo|tigerbrokers|ibkr|interactivebrokers|trust)", RegexOption.IGNORE_CASE)
    private val BANK_TEXT = Regex("\\b(?:(?:card|account|acct|a/c)(?: (?:no\\.?|number))? (?:ending|ended)|(?:card|account|acct|a/c)\\s*(?:no\\.?\\s*)?[x*•]+\\s*\\d{3,}|(?:has been|was|is) (?:debited|credited)|(?:available|account|outstanding) balance|card transaction|(?:giro|fast|paynow) (?:payment|transfer) (?:of|to|from))", RegexOption.IGNORE_CASE)

    /** Null when it may be read out. [app] is the name shown for the app, [pkg] its package. */
    fun kind(app: String, pkg: String, title: String, text: String): Kind? {
        val all = "$title\n$text"
        return when {
            WITHHELD.containsMatchIn(all) -> Kind.CODE
            CODE_IS.containsMatchIn(all) || (ABOUT_CODE.containsMatchIn(all) && HAS_DIGITS.containsMatchIn(all)) -> Kind.CODE
            BANK_PKG.containsMatchIn(pkg) || BANK_NAME.containsMatchIn(app) || BANK_SENDER.matches(title.trim()) || BANK_TEXT.containsMatchIn(all) -> Kind.BANK
            else -> null
        }
    }
}
