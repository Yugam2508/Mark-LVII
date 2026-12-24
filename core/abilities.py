"""
core/abilities.py — what Jarvis can do, as things to say.

One list feeds F1 and Ctrl+K (gui/palette.py) and "what can you do with …?" (plugins/about_jarvis.py).

ABILITIES is written by hand, grouped by topic. Each line is a phrase and the plugins it reaches, so
`uncovered()` can tell which loaded plugins nobody has written a phrase for yet. Those are listed too,
under MORE, with phrases taken from their own descriptions: a new plugin is findable the day it lands,
even before it gets a line here.

Choosing a phrase in F1 sends it. Two kinds go into the command box to be edited first: one with a
blank ("text Aarav…"), and one that starts with ~ here, because sending the example as it stands
would record something untrue ("~I spent 12 on lunch") or ring somebody up.
"""
from __future__ import annotations

import re

# (topic, [(phrase, "plugin plugin …")])
ABILITIES: list[tuple[str, list[tuple[str, str]]]] = [
    ("YOUR DAY", [
        ("brief me", "daily_briefing"), ("anything I should know?", "sitrep"), ("show me my day", "my_day"),
        ("~plan my day: thesis 2 hours, gym, call Mum", "my_day"), ("I'm behind, replan", "my_day"),
        ("when should I leave for…", "travel_advisor"), ("plan my errands for this afternoon", "errands"),
        ("put my errands in the calendar", "errands"), ("cheapest cab to…", "cab_fares"), ("what did I miss?", "proactive_alerts"),
        ("why did you tell me that?", "proactive_alerts"), ("speak up less", "interjections proactive_alerts"),
        ("evening review", "night_review"),
    ]),
    ("EVERYDAY", [
        ("what's the weather this weekend?", "weather_report"),
        ("what time is it in London?", "world_clock"), ("convert 9am IST to my time", "world_clock"), ("remind me at 6 to…", "reminder"),
        ("set a timer for 10 minutes", "reminder"), ("search the web for…", "web_search"),
        ("open Spotify", "open_app"), ("volume to 40", "computer_settings"),
        ("find flights to…", "flight_finder"), ("play … on YouTube", "youtube_video"),
        ("every Friday at 17:00 remind me to…", "routines"), ("read this PDF and summarise it", "file_processor"),
    ]),
    ("TALK", [
        ("wait", "voice_interrupt"), ("go on", ""), ("speak faster", "voice_control"),
        ("be briefer", "manners"), ("~call me Yugam", "manners"), ("~it's pronounced shiv-awn", "manners"), ("learn my voice", "voice_profile"),
        ("set up my voice", "voice_setup"), ("how is the wake word doing?", "wake_word_settings"),
        ("I'm on a call", "conversation stay_silent"), ("where were we on my laptop?", "conversation"),
        ("be more sarcastic", "personality"), ("interpret between me and her in Mandarin", "interpreter"),
        ("take dictation", "dictation"),
    ]),
    ("REMEMBER", [
        ("remember that…", "life_profile"), ("what did I tell you yesterday about…", "conversation_history"),
        ("what do you know about me?", "long_term_memory life_profile"), ("show me what you remember", "long_term_memory"),
        ("how do I know…", "personal_knowledge"), ("~I put my passport in the top drawer", "where_is"),
        ("when did I last…", "last_done"), ("~I told Riya I'd send the notes by Friday", "promises"),
        ("~I lent Aarav my Kindle", "lent_owed"), ("take a note…", "notes"),
    ]),
    ("PROTOCOLS & MODES", [
        ("create a night protocol: …", "protocols"), ("initiate night protocol", "protocols"),
        ("~run the study protocol whenever I open VS Code", "protocols"),
        ("what protocols do I have?", "protocols"), ("study mode", "modes"),
        ("new mission: …", "mission_control"), ("mission status", "mission_control"),
    ]),
    ("EMAIL, CALENDAR & NOTES", [
        ("any emails that need a reply?", "gmail_control"), ("sort out the email from…", "gmail_control"), ("~sign in to Google again", "gmail_control"), ("where's my parcel?", "deliveries"), ("who hasn't answered me?", "gmail_control"),
        ("tell me if Sarah hasn't replied by Friday", "gmail_control"), ("draft a reply saying…", "gmail_control writer"),
        ("when am I free tomorrow?", "calendar_control"), ("brief me on my next meeting", "meeting_brief"),
        ("put the action items on my list", "meeting_brief"),
        ("add … to my list", "todo_list"), ("add this to my Jarvis ideas page", "notion"),
        ("find … in my Drive", "google_drive"), ("what do my notes say about…", "knowledge_base"),
        ("search my Uni folder too", "knowledge_base"),
        ("write a cover letter for…", "writer"),
    ]),
    ("THE PHONE", [
        ("~call Mum", "phone_control"), ("text Aarav…", "phone_control"), ("WhatsApp Riya…", "whatsapp_message"),
        ("WhatsApp Mum at 6pm: …", "send_later"), ("any messages?", "phone_messages"),
        ("~reply to him: on my way", "phone_messages"), ("find my phone", "phone_control"),
        ("set an alarm for 7 on my phone", "phone_control"), ("flashlight on", "phone_control"),
        ("remind me to buy milk when I leave work", "phone_control"), ("driving mode", "phone_on_the_move"),
        ("send this to my phone", "phone_alerts"), ("send this page to my phone", "pick_up"),
        ("open what I had on my phone", "pick_up"), ("send what I copied to my phone", "pick_up"),
        ("send my last download to my phone", "phone_files"),
        ("open what I just sent", "phone_files"), ("get my last three photos off my phone", "phone_files"), ("how much have I used my phone today?", "phone_vitals"),
        ("is my phone connected?", "hub"), ("carry on on my phone", "conversation"),
    ]),
    ("MUSIC & VIDEO", [
        ("play my liked songs", "spotify_control"), ("what song is this?", "media_sessions"),
        ("turn Discord down to 30", "app_audio"), ("start a music quiz", "music_quiz"),
        ("what should I watch?", "watchlist"), ("save this to read later", "reading_list screen_helper"),
    ]),
    ("HOME", [
        ("AC on", "aircon"), ("set the AC to 24", "aircon"), ("~every weeknight at 22:30 set the AC to 25", "ac_comfort"),
        ("open the home dashboard", "hub"), ("TV power", "ir_remote"), ("turn off the lights", "home_assistant"), ("goodnight", "home_routines"),
        ("I'm leaving", "home_routines"), ("save this as movie night", "home_scenes"),
        ("what have you noticed about me?", "noticed_patterns"),
        ("is everything OK at home?", "home_health"), ("watch the house", "home_watch"),
        ("what's using the most power?", "home_energy"),
    ]),
    ("THIS PC: FIND & FIX", [
        ("run diagnostics", "diagnostics"), ("why is my PC slow?", "system_insight"),
        ("why did my PC restart?", "crash_doctor"), ("is the internet down?", "net_watch"),
        ("run a speed test", "pc_care"), ("who's on my Wi-Fi?", "net_sentry"),
        ("is anything using my camera or mic?", "privacy_check"), ("run a virus scan", "defender"),
        ("check for Windows updates", "windows_update"), ("how healthy are my drives?", "pc_admin"),
        ("what version of Chrome do I have?", "software_inventory"),
        ("what's listening on my ports?", "dev_tools"), ("what's taking space on C:?", "space_saver file_finder"),
    ]),
    ("THIS PC: FILES", [
        ("where is my CV?", "file_finder"), ("open the Excel file I had yesterday", "recent_files"),
        ("organise my Downloads", "system_tools"), ("keep my Downloads sorted", "folder_autosort"),
        ("what's on this USB drive?", "usb_watch"), ("print the newest download", "print_jobs"),
        ("what did I copy?", "clipboard"),
    ]),
    ("THIS PC: WINDOWS & SCREEN", [
        ("switch to Chrome", "windows_control"), ("save this as my coding layout", "window_layouts"),
        ("close everything except VS Code", "window_cleanup"), ("which window mentions the invoice?", "window_search"),
        ("what does this error say?", "window_reader"), ("summarise this page", "screen_helper"),
        ("fix the text I selected", "selection_edit"), ("screenshot this window", "window_snip"),
        ("record my screen", "screen_record system_tools"), ("new virtual desktop", "virtual_desktops"),
        ("make the monitor dimmer", "monitor_control"), ("dim my monitors in the evening", "eye_care"),
        ("a new wallpaper every day", "wallpaper_daily"), ("make the mouse faster", "input_settings"),
    ]),
    ("THIS PC: APPS & POWER", [
        ("~install VLC", "system_tools"), ("update all my apps", "pc_care"), ("turn Bluetooth on", "system_tools"),
        ("turn on the hotspot", "hotspot"), ("shut down when my downloads finish", "power_timer"),
        ("tell me when the render is done", "job_watch"), ("game mode on", "performance_mode"),
        ("launch…", "games"), ("freeze the game", "app_freeze"), ("~limit games to 1 hour a day", "app_limits"),
        ("how long have I been on YouTube today?", "screen_time"),
        ("read my PC notifications", "pc_notifications"), ("wake my desktop", "device_link"),
    ]),
    ("ON SCREEN", [
        ("close that", "display_control"), ("pin the calendar", "display_control"),
        ("clear the screen", "display_control"), ("show me the big screen", "holo_display"),
        ("brief me on the big screen", "holo_display"),
        ("put it on the other monitor", "holo_display"), ("open the holo page", "holo_display"),
    ]),
    ("THINKING & BACKGROUND WORK", [
        ("think harder about that", "deep_think"), ("look into … and report back", ""),
        ("what are you working on?", "operations"), ("ask Claude Code to…", "claude_code"),
        ("open Claude on the web", "claude_web"), ("tell me when … drops below…", "agent_watch"),
        ("help me decide between…", "decision_journal"),
    ]),
    ("RESEARCH & PAPERS", [
        ("do a literature review on…", "lit_review"), ("find papers on…", "paper_finder"), ("what's my research brief?", "arxiv_watch"),
        ("when's the next CPI?", "markets"), ("remind me before the next jobs report", "deadline_radar"),
        ("who cites number 2?", "paper_finder"), ("save the second one", "paper_finder"), ("let's read the second one", "read_paper"),
        ("explain equation 3", "read_paper"),
        ("~let's write my essay on…", "co_writer"), ("read that paragraph back", "co_writer"), ("make that paragraph shorter", "co_writer"),
        ("which of my papers backs that up?", "co_writer"),
        ("which papers have I read?", "reading_list"), ("watch arXiv for…", "arxiv_watch"),
        ("check the references in my draft", "reference_check"), ("cite it in APA", "citations"),
        ("log a run: …", "lab_notebook"), ("check my LaTeX paper", "latex_doctor"),
        ("how is my thesis word count going?", "writing_progress"), ("what deadlines are coming up?", "deadline_radar"),
    ]),
    ("SCIENCE & DATA", [
        ("plot the file I just downloaded", "data_lab"), ("find the peaks in this data", "signal_lab"),
        ("calculate…", "physics_calc"), ("simulate a pendulum", "quick_sim"),
        ("balance C3H8 + O2 -> CO2 + H2O", "chem_calc"), ("which resistors give 3.3 V from 5 V?", "circuit_calc"),
        ("compare copper and aluminium", "materials"), ("how many samples do I need for…", "stats_planner"),
        ("what's in the sky tonight?", "sky_tonight"),
    ]),
    ("STUDY", [
        ("quiz me on chapter 3 of my notes", "study_coach"), ("plan my revision for the exam on…", "study_coach"),
        ("put chapter 3 on my phone for a quiz", "study_coach"), ("what should I study now?", "study_coach"), ("help me with this problem", "problem_coach"),
        ("check my working in the photo I sent", "problem_coach"), ("where did I go wrong?", "problem_coach"),
        ("check my matrix multiplication", "problem_coach"),
        ("give me a problem on something I'm weak at", "problem_coach"),
        ("let's do last year's mechanics paper against the clock", "study_coach"),
        ("start a 25 minute study session on…", "study_timer"), ("focus for 50 minutes", "focus_guard"), ("let Sarah through while I focus", "focus_guard"),
        ("quiz me on my cards", "flashcards"), ("take notes of this lecture", "lecture_notes"), ("read my notes from Tuesday's lecture", "lecture_notes"),
        ("what grade do I need on the final?", "grade_tracker"), ("mock interview", "mock_interview"),
    ]),
    ("HABITS & TRAINING", [
        ("~log 30 minutes of guitar", "practice_log"), ("~track meditation every day", "habits"),
        ("how are my goals going?", "goals"), ("~slept 11:30 to 7", "sleep_log"),
        ("plan my 70.3 training", "race_plan"), ("how should I fuel a 3 hour ride?", "race_fuel"),
        ("how worn are my running shoes?", "gear_wear"),
    ]),
    ("LIFE ADMIN", [
        ("~I spent 12 on lunch", "money_tracker"), ("~add milk to the shopping list", "shopping_list"),
        ("plan my meals this week", "meal_planner"), ("what's expiring soon?", "renewals"),
        ("whose birthday is next?", "important_dates"), ("who should I catch up with?", "keep_in_touch"),
        ("tell me about Priya before I see her", "long_term_memory"), ("~Priya wants a film camera, remember that for a present", "important_dates"),
        ("what trips are coming up?", "trips"), ("put my trip together from my emails", "trips"), ("when's my flight?", "trips"), ("is my flight on time?", "trips"),
        ("save a bit: …", "comedy_notebook"),
    ]),
    ("LOOKING BACK & MARKETS", [
        ("how did my week go?", "weekly_review"), ("my year in review", "weekly_review"),
        ("what happened on this day?", "on_this_day"), ("how are the markets?", "markets"), ("price a one-year S&P put 5% out", "markets"),
        ("~tell me if the VIX goes above 25", "markets"),
    ]),
    ("JARVIS ITSELF", [
        ("what's new?", "about_jarvis"), ("update yourself", "updater"), ("roll back the update", "updater"),
        ("walk me through the setup", "first_day"), ("check yourself", "self_check"), ("back up Jarvis", "backup"), ("~put my memory back to how it was on Monday", "backup"), ("sync now", "device_sync"),
        ("this PC is my hub", "hub"), ("can you work offline?", "offline_mode"), ("get ready to work offline", "offline_mode"),
        ("which commands run instantly?", "quick_commands"),
    ]),
]

KEYS = ("Ctrl+K every command · F1 everything you can say · F4 mute · Esc stop talking · F2 layout · "
        "\"Hey Jarvis\" to start talking")


_EDIT_FIRST = {p[1:] for _, rows in ABILITIES for p, _ in rows if p.startswith("~")}
ABILITIES = [(t, [(p.lstrip("~"), names) for p, names in rows]) for t, rows in ABILITIES]


def edit_first(phrase: str) -> bool:
    """An example to put in the command box rather than send as it stands. Phrases taken from a
    plugin's description are examples too: nobody has looked at what sending them would do."""
    return phrase in _EDIT_FIRST or phrase not in _KNOWN


_KNOWN = {p for _, rows in ABILITIES for p, _ in rows}


def covered() -> set[str]:
    return {name for _, rows in ABILITIES for _, names in rows for name in names.split()}


_QUOTED = re.compile(r"(?<![A-Za-z0-9])'([A-Za-z][^'\n]{7,58}?)'(?![A-Za-z])")


def phrases_in(description: str, limit: int = 3) -> list[str]:
    """Example phrases quoted in a plugin's own description ('did anyone call?')."""
    out = []
    for q in _QUOTED.findall(description or ""):
        q = q.strip()
        # Two words or more, and prose rather than parameters ("v0=25, angle=40").
        if " " in q and not re.search(r"[={}|\\]", q) and q not in out:
            out.append(q)
    return out[:limit]


def uncovered(tools) -> list[tuple[str, str]]:
    """[(phrase, name)] for loaded plugins without a line above. `tools`: (name, description, brief)."""
    have, out = covered(), []
    for name, description, brief in tools:
        if name in have:
            continue
        found = phrases_in(description)
        if not found:
            topic = (brief or name.replace("_", " ")).split(":")[0].strip().rstrip(".")
            found = [f"what can you do with {topic[:1].lower() + topic[1:]}?"[:80]]
        out += [(p, name) for p in found]
    return out


def loaded_tools() -> list[tuple[str, str, str]]:
    """(name, description, brief) of the plugins that are loaded, without loading any."""
    import sys
    out = []
    for mod, m in list(sys.modules.items()):
        if mod.startswith("plugins.") and isinstance(getattr(m, "PLUGIN", None), dict):
            d = m.PLUGIN
            if d.get("name"):
                out.append((str(d["name"]), str(d.get("description") or ""), str(d.get("brief") or "")))
    return sorted(out)


def entries(tools=None) -> list[tuple[str, str, str]]:
    """Every (topic, phrase, words to search by)."""
    tools = loaded_tools() if tools is None else tools
    briefs = {n: b for n, _, b in tools}
    out = []
    for topic, rows in ABILITIES:
        for phrase, names in rows:
            words = " ".join(n.replace("_", " ") + " " + briefs.get(n, "") for n in names.split())
            out.append((topic, phrase, words))
    out += [("MORE", p, n.replace("_", " ") + " " + briefs.get(n, "")) for p, n in uncovered(tools)]
    return out


def topics() -> list[str]:
    return [t for t, _ in ABILITIES]


_STOP = set("a an the my your you can do does what with for of to in on and or is are i me it about how jarvis "
            "help things stuff show tell".split())


_SAME = {"aircon": "ac", "conditioner": "ac", "conditioning": "ac", "computer": "pc", "laptop": "pc",
         "desktop": "pc", "mobile": "phone", "android": "phone", "song": "music", "spotify": "music",
         "mail": "email", "gmail": "email", "film": "video", "movie": "video", "studying": "study",
         "exam": "study", "house": "home", "stock": "market", "document": "file", "wifi": "internet"}


def _words(text: str) -> set[str]:
    text = text.lower().replace("wi-fi", "wifi")
    found = {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", text) if w not in _STOP}
    return found | {_SAME[w] for w in found if w in _SAME}


def search(query: str, tools=None, limit: int = 14) -> list[tuple[str, str]]:
    """(topic, phrase) pairs about something, best first."""
    want = _words(query)
    if not want:
        return []
    scored = []
    for i, (topic, phrase, words) in enumerate(entries(tools)):
        s = 3 * len(want & _words(phrase)) + 3 * len(want & _words(topic)) + len(want & _words(words))
        if s:
            scored.append((-s, i, topic, phrase))
    return [(t, p) for _, _, t, p in sorted(scored)[:limit]]


def as_text(rows=None) -> str:
    """For a panel: a topic per paragraph."""
    if rows is None:
        rows = [(t, p) for t, p, _ in entries()]
    by_topic: dict[str, list[str]] = {}
    for t, p in rows:
        by_topic.setdefault(t, []).append(f'"{p}"')
    return "\n\n".join(f"{t}\n" + " · ".join(ps) for t, ps in by_topic.items())
