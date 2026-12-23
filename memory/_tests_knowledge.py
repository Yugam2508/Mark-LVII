"""Offline tests for episodes, the knowledge graph, follow-ups, "you mentioned" hints and the
personal_knowledge plugin. Memory and the conversation log go to a temp folder; the semantic
engine is forced to builtin, so no model and no network.

    python -m pytest -q memory/_tests_knowledge.py
"""
import datetime as dt
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from memory import memory_manager as mm, semantic, episodes, graph, mentions, recall  # noqa: E402
from core import transcript, handoff  # noqa: E402

TMP = pathlib.Path(tempfile.mkdtemp())
mm.MEMORY_PATH = TMP / "long_term.json"
mm.BASE_DIR = TMP
transcript.DIR = TMP / "conversations"
semantic.engine = lambda: semantic._BUILTIN
semantic.warm = lambda: None
handoff.device_name = lambda: "laptop"
transcript.enabled = lambda: True
mentions.hints_enabled = lambda: True
TODAY = dt.date.today()


def _log(day: dt.date, rows: list[tuple[str, str]]):
    transcript.DIR.mkdir(parents=True, exist_ok=True)
    with open(transcript._file(day), "w", encoding="utf-8") as f:
        for i, (who, text) in enumerate(rows):
            f.write(f"10:{i:02d}  {who}: {text}\n")


def _reset():
    if mm.MEMORY_PATH.exists():
        mm.MEMORY_PATH.unlink()
    for p in transcript.DIR.glob("*.md") if transcript.DIR.exists() else []:
        p.unlink()
    (TMP / "memory" / "hints_shown.json").unlink(missing_ok=True)
    mentions._state["last"] = 0.0


def test_episode_digest_and_sync_shape():
    _reset()
    d = TODAY - dt.timedelta(days=3)
    _log(d, [("You", "I've been thinking about the internship at ASML with Ayse"),
             ("Jarvis", "That sounds exciting."),
             ("You", "The internship interview is on Monday and Ayse said to prepare the thesis slides"),
             ("You", "ok thanks")])
    n = episodes.backfill()
    assert n == 1
    eps = mm.load_memory()["episodes"]
    key = f"{d.isoformat()}@laptop"
    assert key in eps
    e = eps[key]
    assert "Ayse" in e["topics"] and "internship" in e["topics"]
    assert e["turns"] == 4 and e["user_turns"] == 3
    assert any("ASML" in h for h in e["highlights"])
    # hidden from facts and the prompt
    assert not any(c == "episodes" for c, _k, _v in mm._fact_rows(mm.load_memory()))
    assert episodes.backfill() == 0          # already digested


def test_when_and_recap_across_devices():
    _reset()
    _log(TODAY - dt.timedelta(days=2), [("You", "Let's plan the GPU upgrade budget for the rig")])
    episodes.backfill()
    # an episode from the other computer, as sync would deliver it
    other = (TODAY - dt.timedelta(days=9)).isoformat()
    mem = mm.load_memory()
    mem["episodes"].update({f"{other}@desk": {
        "value": f"{other} 20:00-21:00, 12 lines; topics: GPU, rtx; said: buying a new GPU for local models",
        "day": other, "device": "desk", "topics": ["GPU"], "highlights": ["buying a new GPU for local models"],
        "start": "20:00", "end": "21:00", "turns": 12}})
    mm.save_memory(mem)
    hits = episodes.when("GPU")
    days = [h["day"] for h in hits]
    assert days[0] == (TODAY - dt.timedelta(days=2)).isoformat()
    assert other in days and any(h["device"] == "desk" for h in hits)
    r = episodes.recap("last 10 days")
    assert len(r["episodes"]) == 2


def test_parse_range():
    wed = dt.date(2026, 12, 9)   # a Wednesday
    assert episodes.parse_range("yesterday", wed) == (dt.date(2026, 12, 8),) * 2
    assert episodes.parse_range("last tuesday", wed) == (dt.date(2026, 12, 8),) * 2
    assert episodes.parse_range("wednesday", wed) == (dt.date(2026, 12, 2),) * 2
    assert episodes.parse_range("this week", wed) == (dt.date(2026, 12, 7), wed)
    assert episodes.parse_range("last week", wed) == (dt.date(2026, 11, 30), dt.date(2026, 12, 6))
    assert episodes.parse_range("last 7 days", wed) == (dt.date(2026, 12, 3), wed)


def test_graph_from_memory_and_stated_relations():
    _reset()
    mm.update_memory({
        "relationships": {"ayse_relation": {"value": "older sister"},
                          "ayse_job": {"value": "engineer at ASML in Veldhoven"},
                          "wei_relation": {"value": "friend from the physics lab"}},
        "projects": {"thesis": {"value": "thesis on dark matter halos, supervised by Prof Lim"}},
        "identity": {"city": {"value": "Singapore"}},
    })
    graph.relate("Wei", "is in", "lab group")
    graph.relate("lab group", "works on", "thesis")
    g = graph.build()
    r = graph.neighbors("ayse", g=g)
    assert r["found"] and r["kind"] == "person"
    assert any(l["name"] == "You" or l["name"] == "you" for l in r["links"])
    p = graph.path("Wei", "thesis", g=g)
    assert p["found"] and p["steps"] and len(p["steps"]) == 2, p   # via lab group, not via "you"
    assert [s["to"] for s in p["steps"]][-1].lower() == "thesis"
    me = graph.path("ayse", "you", g=g)
    assert me["steps"] and "older sister" in me["steps"][0]["how"]
    assert graph.unrelate("wei", "lab group") == 1
    assert graph.hubs(g=graph.build())


def test_followups_extract_due_and_close():
    _reset()
    mon = dt.date(2026, 12, 7)
    items = mentions.extract("I'll email Prof Lim about the internship tomorrow.", mon)
    assert items and items[0]["task"] == "email Prof Lim about the internship"
    assert items[0]["due"] == "2026-12-08"
    assert mentions.extract("I need to submit the visa form by Friday", mon)[0]["due"] == "2026-12-11"
    assert mentions.extract("I'll go to sleep now", mon) == []
    assert mentions.extract("remind me to call mum at 6", mon) == []
    assert mentions.extract("should I buy the GPU?", mon) == []
    assert mentions.extract("I told Riya I'd send her the lab notes by Friday", mon) == []
    said = TODAY - dt.timedelta(days=2)
    saved = mentions.learn_from_lines(["User: I'm going to book the dentist appointment tomorrow",
                                       "Jarvis: Good idea."], said)
    assert saved == ["book the dentist appointment"]
    lines = mentions.briefing_lines()
    assert lines and "book the dentist appointment" in lines[0]
    assert mentions.briefing_lines() == []          # once a day
    mentions.learn_from_lines(["User: I booked the dentist appointment for next week"])
    assert mentions.open_followups() == []


def test_followup_done_drop_and_stale():
    _reset()
    mentions.add("renew the passport", "today")
    mentions.add("call the bank about the card", "")
    assert len(mentions.open_followups()) == 2
    assert mentions.set_status("passport", "done")["value"] == "renew the passport"
    assert mentions.set_status("1", "dropped")["value"].startswith("call the bank")
    assert mentions.open_followups() == []
    _reset()
    mentions.add("water the plants", "today")
    t = TODAY
    for i in range(3):
        mentions.briefing_lines(t + dt.timedelta(days=i))
    assert mentions.open_followups() == []          # asked twice, then left alone


def test_hint_finds_older_related_line_once():
    _reset()
    _log(TODAY - dt.timedelta(days=5), [("You", "My plan for the hackathon is a gesture controlled drone using the IMU"),
                                        ("Jarvis", "Nice.")])
    note = mentions.hint("I want to work on the hackathon drone gesture code today")
    assert note and "gesture controlled drone" in note and "do not read it out" in note.lower()
    mentions._state["last"] = 0.0
    assert mentions.hint("back to the hackathon drone gesture code again") is None   # shown already
    assert mentions.hint("hi") is None


def test_hint_rate_limit_and_unrelated():
    _reset()
    _log(TODAY - dt.timedelta(days=5), [("You", "My sister Ayse is moving to Delft for university in September")])
    assert mentions.hint("what's the weather like in Tokyo tomorrow morning") is None
    assert mentions.hint("Ayse moving to Delft university soon, any ideas for a gift", now=1e12)
    assert mentions.hint("Ayse Delft university housing tips please", now=1e12 + 5) is None  # too soon


def test_forget_clears_episodes_and_followups():
    _reset()
    _log(TODAY - dt.timedelta(days=1), [("You", "I'll message Priya about the band rehearsal tomorrow")])
    episodes.backfill()
    mentions.learn_from_lines(["User: I'll message Priya about the band rehearsal tomorrow"],
                              TODAY - dt.timedelta(days=1))
    assert mentions.open_followups()
    recall.forget("Priya")
    mem = mm.load_memory()
    assert not mem.get("episodes") and not mentions.open_followups()


def test_plugin_actions():
    _reset()
    from plugins import personal_knowledge as pk
    mm.update_memory({"relationships": {"ayse_relation": {"value": "older sister"}}})
    assert "graph_relate" in pk.run({"action": "relate", "query": "Ayse", "relation": "works at", "other": "ASML"})
    out = pk.run({"action": "related", "query": "Ayse"})
    assert "ASML" in out
    out = pk.run({"action": "connect", "query": "ASML"})
    assert "hops" in out
    assert "followup_add" in pk.run({"action": "add_followup", "query": "send the CV to ASML", "day": "friday"})
    assert "send the CV" in pk.run({"action": "followups"})
    assert "followup_done" in pk.run({"action": "done", "query": "CV"})
    _log(TODAY, [("You", "Talking about the ASML application with Ayse")])
    episodes.backfill()
    assert "history_recap" in pk.run({"action": "recap", "day": "today"})
    assert "history_when" in pk.run({"action": "when", "query": "ASML application"})
    assert "search_everything" in pk.run({"action": "everything", "query": "ASML"})
    assert "graph_map" in pk.run({"action": "map"})


def test_knowledge_base_hybrid_search():
    from memory import documents
    from plugins import knowledge_base as kb
    folder = TMP / "kb"
    folder.mkdir(exist_ok=True)
    (folder / "physics.md").write_text("Momentum is mass times velocity and is conserved in collisions. "
                                       "Kinetic energy is one half m v squared.", encoding="utf-8")
    (folder / "cooking.md").write_text("Pasta needs salted boiling water for ten minutes.", encoding="utf-8")
    kb._folder = lambda: folder
    documents.DB_FILE = TMP / "documents.db"
    kb.build_index()
    hits = kb.search("momentum conserved collisions")
    assert hits and hits[0][1] == "physics.md"
    assert kb.search("pasta water")[0][1] == "cooking.md"


def test_extract_learns_relations_for_the_graph():
    _reset()
    from memory import extract
    items = [{"category": "relations", "key": "x", "value": "Wei | is in | lab group", "confidence": 0.9},
             {"category": "relations", "key": "y", "value": "not a relation", "confidence": 0.9}]
    out = extract.validate(items, mm.load_memory())
    assert len(out) == 1 and out[0]["key"] == graph.relation_key("Wei", "is in", "lab group")
    mm.update_memory({"relations": {out[0]["key"]: {"value": out[0]["value"], "source": "auto"}}})
    assert graph.neighbors("wei")["links"][0]["name"].lower() == "lab group"


def test_checkup_duplicates_conflicts_stale_and_answers():
    _reset()
    from memory import checkup
    old = (TODAY - dt.timedelta(days=400)).isoformat()
    mem = mm.load_memory()
    mem["identity"] = {"city": {"value": "Delft", "updated": old},
                       "lives_in": {"value": "Singapore", "updated": TODAY.isoformat()}}
    mem["preferences"] = {"coffee": {"value": "likes oat flat white", "updated": old},
                          "coffee_order": {"value": "likes an oat flat white", "updated": TODAY.isoformat()}}
    mem["projects"] = {"gre_prep": {"value": "preparing for the GRE", "updated": old}}
    mem["wishes"] = {"japan": {"value": "visit Japan in March 2025", "updated": TODAY.isoformat()}}
    mm.save_memory(mem)
    r = checkup.checkup()
    assert r["conflicts"] and r["duplicates"]
    stale_keys = [k for _c, k, _v, _w in r["stale"]]
    assert "japan" in stale_keys and "gre_prep" in stale_keys
    before = checkup.question_of_the_day(TODAY - dt.timedelta(days=1))
    assert before and "Delft" in before and "Singapore" in before      # a conflict comes first
    q = checkup.question_of_the_day()
    assert q and "Japan" in q
    assert checkup.question_of_the_day() is None            # one a day
    assert checkup.outdated("") == "wishes/japan: visit Japan in March 2025"
    q2 = checkup.question_of_the_day(TODAY + dt.timedelta(days=1))
    assert q2 and "GRE" in q2
    assert checkup.confirm("") == "projects/gre_prep"
    assert "gre_prep" not in [k for _c, k, _v, _w in checkup.stale()]
    assert checkup.merge_duplicates() == 1
    assert list(mm.load_memory()["preferences"]) == ["coffee_order"]
    assert not any(c == "checkup" for c, _k, _v in mm._fact_rows(mm.load_memory()))


def test_knowledge_base_extra_folders():
    from plugins import knowledge_base as kb
    extra = TMP / "vault"
    extra.mkdir(exist_ok=True)
    (extra / "ideas.md").write_text("Drone gesture control with an IMU glove for the hackathon.", encoding="utf-8")
    kb._extra_folders = lambda: [extra]
    kb.build_index()
    hit = kb.search("IMU glove drone")[0]
    assert hit[1] == "vault/ideas.md"
    kb._extra_folders = lambda: []


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
