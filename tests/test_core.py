"""Unit tests for Humaira's pure logic — no microphone, network or API key needed.

Run from the project root:  python -m unittest discover tests
"""

from __future__ import annotations

import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


class WakeWordTests(unittest.TestCase):
    def test_name_and_misspellings_are_heard(self):
        from humaira.wake_word import _heard_wake

        for text in ("Humaira, open Gmail", "hey humera what's the time", "Homaira?", "Umaira play a song"):
            self.assertTrue(_heard_wake(text), text)
        for text in ("open the browser", "what is the weather", "human error"):
            self.assertFalse(_heard_wake(text), text)

    def test_command_in_the_same_breath(self):
        from humaira.wake_word import _extract_command

        self.assertEqual(_extract_command("Humaira, open Gmail"), "open Gmail")
        self.assertEqual(_extract_command("Humaira"), "")
        self.assertEqual(_extract_command("open Gmail"), "")

    def test_whisper_hallucinations_are_not_commands(self):
        from humaira.wake_word import _is_real_command

        for text in ("Thank you.", "you", "", "ok", "Thanks for watching", "номер", "ご視聴ありがとうございました"):
            self.assertFalse(_is_real_command(text), text)
        for text in ("open my YouTube", "screenshot", "what time is it", "मौसम कैसा है", "موسم کیسا ہے"):
            self.assertTrue(_is_real_command(text), text)

    def test_abort_needs_her_name_and_a_stop_word(self):
        from humaira.interrupt import is_abort_phrase

        self.assertTrue(is_abort_phrase("stop Humaira"))
        self.assertTrue(is_abort_phrase("Humaira ruko"))
        self.assertFalse(is_abort_phrase("stop the music"))
        self.assertFalse(is_abort_phrase("Humaira, what's the weather"))

    def test_her_name_alone_cuts_her_off(self):
        from humaira.interrupt import command_after_name, is_barge_in

        for text in ("Humaira", "Humaira!", "हुमैरा", "Humaira, open Notepad", "stop humera"):
            self.assertTrue(is_barge_in(text), text)
        for text in ("and then the human said", "हमारा घर", "open Notepad"):
            self.assertFalse(is_barge_in(text), text)
        self.assertEqual(command_after_name("Humaira, open Notepad"), "open Notepad")
        self.assertEqual(command_after_name("Humaira stop"), "")
        self.assertEqual(command_after_name("Humaira"), "")
        self.assertEqual(command_after_name("Humaira? Humaira? Humaira?"), "")


class BrainChainTests(unittest.TestCase):
    def test_cooldown_honours_the_provider(self):
        from humaira.llm.chain import _cooldown_for

        self.assertAlmostEqual(_cooldown_for(Exception("Please try again in 1h23m4.5s")), 4986.5)
        self.assertAlmostEqual(_cooldown_for(Exception("Please retry in 54.12s.")), 56.12)
        self.assertEqual(_cooldown_for(Exception("boom")), 60)
        self.assertEqual(_cooldown_for(Exception("try again in 99h")), 6 * 3600)  # capped

    def test_chain_hops_and_parks_a_failing_brain(self):
        from humaira.llm.base import LLMProvider
        from humaira.llm.chain import Brain, ChainProvider

        calls = []

        class Fails(LLMProvider):
            def run_turn(self, messages, tools, system_prompt, on_sentence=None):
                calls.append("bad")
                raise RuntimeError("down")

        class Works(LLMProvider):
            def run_turn(self, messages, tools, system_prompt, on_sentence=None):
                calls.append("good")
                return "hello"

        chain = ChainProvider([Brain("bad", Fails), Brain("good", Works)])
        self.assertEqual(chain.run_turn([], [], ""), "hello")
        self.assertEqual(chain.run_turn([], [], ""), "hello")
        self.assertEqual(calls, ["bad", "good", "good"])  # the failing brain is resting

    def test_next_brain_is_told_what_was_already_done(self):
        from humaira.llm.base import LLMProvider
        from humaira.llm.chain import Brain, ChainProvider

        seen = []

        class DiesAfterTool(LLMProvider):
            def run_turn(self, messages, tools, system_prompt, on_sentence=None):
                err = RuntimeError("rate limit")
                err.tools_done = [("open_application", '{"name": "notepad"}', "Opened Notepad.")]
                raise err

        class Finishes(LLMProvider):
            def run_turn(self, messages, tools, system_prompt, on_sentence=None):
                seen.append(messages[-1]["content"])
                return "Done."

        original = [{"role": "user", "content": "open notepad"}]
        chain = ChainProvider([Brain("a", DiesAfterTool), Brain("b", Finishes)])
        self.assertEqual(chain.run_turn(original, [], ""), "Done.")
        self.assertIn("ALREADY DONE", seen[0])
        self.assertIn("Opened Notepad.", seen[0])
        self.assertEqual(original[0]["content"], "open notepad")  # history itself is untouched

    def test_an_action_is_never_carried_out_twice_in_one_request(self):
        from humaira.llm.base import begin_turn, run_tool

        ran = []

        class Tool:
            def to_dict(self):
                return {"input_schema": {"properties": {"url": {}}}}

            def call(self, args):
                ran.append(args)
                return "Opened."

        begin_turn()
        run_tool(Tool(), "open_website", {"url": "youtube.com", "made_up": 1})
        self.assertEqual(ran, [{"url": "youtube.com"}])                       # invented parameter dropped
        run_tool(Tool(), "open_website", {"url": "youtube.com"})               # same call again
        run_tool(Tool(), "open_in_chrome", {"url": "https://www.youtube.com"})  # same page, other tool
        self.assertEqual(len(ran), 1)
        begin_turn()                                                           # a new request may open it again
        run_tool(Tool(), "open_website", {"url": "youtube.com"})
        self.assertEqual(len(ran), 2)
        self.assertEqual(run_tool(None, "nope", {}), ("Unknown tool: nope", True))

    def test_brain_without_a_key_is_skipped(self):
        from humaira.llm.chain import Brain

        brain = Brain("nokey", lambda: self.fail("must not be built"), api_key_env="HUMAIRA_TEST_MISSING_KEY")
        self.assertIsNone(brain.get())
        self.assertTrue(brain.dead)

    def test_sentences_are_flushed_as_they_complete(self):
        from humaira.llm.openai_provider import OpenAICompatibleProvider, _first_json_object

        said = []
        text = "Done. मैं यहीं हूँ। And more"
        spoken = OpenAICompatibleProvider._flush_sentences(text, 0, said.append)
        self.assertEqual(said, ["Done.", "मैं यहीं हूँ।"])
        self.assertEqual(text[spoken:], "And more")
        self.assertEqual(_first_json_object('{"a": 1}{"b": 2}'), '{"a": 1}')
        self.assertEqual(_first_json_object(""), "{}")


class ToolTests(unittest.TestCase):
    def test_every_routed_tool_exists(self):
        from humaira.tools import all_tools, routing
        from humaira.tools.registry import TOOL_METADATA

        all_tools()
        routed = set(routing.CORE)
        for _keywords, names in routing.GROUPS.values():
            routed |= set(names)
        self.assertEqual(routed - set(TOOL_METADATA), set(), "routing names a tool that does not exist")
        self.assertEqual(set(TOOL_METADATA) - routed, set(), "a tool is never offered to the model")
        self.assertEqual(routing.FIXED - set(TOOL_METADATA), set(), "the local brain's fixed list names a missing tool")

    def test_routing_adds_groups_by_keyword(self):
        from humaira.tools import all_tools, routing

        tools = all_tools()

        def names(text):
            return {t.to_dict()["name"] for t in routing.select(tools, [{"role": "user", "content": text}])}

        self.assertIn("run_powershell", names("hello"))            # core is always there
        self.assertNotIn("shutdown_pc", names("hello"))
        self.assertIn("shutdown_pc", names("please shut down the computer"))
        self.assertIn("check_email", names("any unread email?"))
        self.assertIn("set_reminder", names("मुझे 5 बजे याद दिला देना"))

    def test_read_only_powershell_detection(self):
        from humaira.tools.power_tools import is_read_only_command as ro

        for cmd in ("Get-Process | Sort-Object CPU | Select-Object -First 5", "ipconfig",
                    "[math]::Round((Get-PSDrive C).Free / 1GB)", "winget list",
                    "Get-PSDrive C | Select-Object @{N='Free';E={[math]::Round($_.Free/1GB,2)}}, "
                    "@{Name='Used'; Expression={[math]::Round($_.Used/1GB,2)}}"):
            self.assertTrue(ro(cmd), cmd)
        for cmd in ("Remove-Item x.txt", "Get-Process chrome | Stop-Process", "(Get-Service spooler).Stop()",
                    "[IO.File]::WriteAllText('a.txt', 'x')", "Get-Content a.txt > b.txt", "winget install vlc",
                    "$x = 1", "", "Get-ChildItem | ForEach-Object { Remove-Item $_ }",
                    "Get-Process | ForEach-Object { $_.Kill() }"):
            self.assertFalse(ro(cmd), cmd)

    def test_yes_and_no_in_english_and_hindi(self):
        from humaira.tools.confirmation import interpret_reply

        for reply in ("yes", "Yes, go ahead", "haan"):
            self.assertTrue(interpret_reply(reply), reply)
        for reply in ("no", "", "nahi", "what?"):
            self.assertFalse(interpret_reply(reply), reply)


class ReminderTimeTests(unittest.TestCase):
    NOW = dt.datetime(2026, 11, 25, 14, 0)  # a Wednesday, 2 pm

    def when(self, **kw):
        from humaira.tools.reminders import parse_when

        return parse_when(now=self.NOW, **kw)

    def test_relative(self):
        self.assertEqual(self.when(minutes=20), self.NOW + dt.timedelta(minutes=20))
        self.assertEqual(self.when(at="in 1 hour 30 minutes"), self.NOW + dt.timedelta(minutes=90))

    def test_clock_times(self):
        self.assertEqual(self.when(at="5pm"), dt.datetime(2026, 11, 25, 17, 0))
        self.assertEqual(self.when(at="tomorrow 9am"), dt.datetime(2026, 11, 26, 9, 0))
        self.assertEqual(self.when(at="tonight"), dt.datetime(2026, 11, 25, 21, 0))
        self.assertEqual(self.when(at="monday 10am"), dt.datetime(2026, 11, 30, 10, 0))

    def test_bare_hour_means_the_next_sensible_one(self):
        self.assertEqual(self.when(at="at 5"), dt.datetime(2026, 11, 25, 17, 0))

    def test_nonsense_is_rejected(self):
        with self.assertRaises(ValueError):
            self.when(at="sometime soon")
        with self.assertRaises(ValueError):
            self.when()


class VoiceTests(unittest.TestCase):
    def test_text_is_cleaned_for_speech(self):
        from humaira.tts import clean_for_speech

        self.assertEqual(clean_for_speech("**Done** — see https://example.com/x 🙂"), "Done — see a link")
        self.assertEqual(clean_for_speech("- one\n- two"), "one two")
        self.assertEqual(clean_for_speech(""), "")

    def test_each_sentence_gets_the_accent_of_its_language(self):
        from humaira.tts import language_of

        self.assertEqual(language_of("Good evening, Mister ji. How was your day?"), "en")
        self.assertEqual(language_of("आज बहुत थक गए हो क्या?"), "hi")
        self.assertEqual(language_of("लो, Chrome खुल गया, Mister ji।"), "hi")
        self.assertEqual(language_of("Shukriya tum wapas aa gaye, main bas tumhe dekh rahi thi."), "hi")
        self.assertEqual(language_of("آج آپ کا دن کیسا رہا؟"), "ur")
        self.assertEqual(language_of("I do not have that saved yet."), "en")   # "do" alone is not Hinglish

    def test_arabic_phrases_are_respelled_for_the_voice(self):
        from humaira.tts import for_speaking, language_of

        self.assertEqual(language_of("Wa alaikum assalam, Mister ji."), "hi")
        self.assertEqual(for_speaking("Wa alaikum assalam, Mister ji.", "hi"), "वअलैकुम अस्सलाम, मिस्टर जी.")
        self.assertIn("इंशाअल्लाह", for_speaking("Insha'Allah sab theek hoga", "hi"))
        self.assertEqual(for_speaking("Insha'Allah it works", "en"), "Insha'Allah it works")   # only the Hindi voice

    def test_lip_sync_timeline_covers_the_clip(self):
        from humaira.avatar import phonemes_to_timeline

        timeline = phonemes_to_timeline("həlˈO", 1.0)
        self.assertTrue(timeline)
        self.assertTrue(all(0.0 <= t <= 1.0 for t, _ in timeline))


class FeelingAndSkillTests(unittest.TestCase):
    def test_feeling_tag_is_taken_out_of_her_words(self):
        from humaira.main import take_feeling

        self.assertEqual(take_feeling("[loving] मैं यहीं हूँ।"), ("loving", "मैं यहीं हूँ।"))
        self.assertEqual(take_feeling("[ Happy ]  Hello there."), ("happy", "Hello there."))
        self.assertEqual(take_feeling("No tag here."), ("", "No tag here."))
        self.assertEqual(take_feeling("[sad]"), ("sad", ""))
        self.assertEqual(take_feeling("[loving] [Mister ji, haan.] Main yahin hoon."), ("loving", "Mister ji, haan. Main yahin hoon."))

    def test_she_always_says_aap(self):
        from humaira.main import respectful, take_feeling

        self.assertEqual(respectful("तुम्हारी याद आ रही थी, तुम कहाँ थे?"), "आपकी याद आ रही थी, आप कहाँ थे?")
        self.assertEqual(respectful("Main tumhare saath hoon, tum so jao."), "Main aapke saath hoon, aap so jao.")
        self.assertEqual(take_feeling("[loving] तुम्हें देखकर अच्छा लगा")[1], "आपको देखकर अच्छा लगा")
        self.assertEqual(respectful("The tumbler is full."), "The tumbler is full.")

    def test_every_feeling_has_a_face(self):
        from humaira.avatar import FEELINGS
        from humaira.main import SYSTEM_PROMPT, _FEELING_TAG

        offered = set(_FEELING_TAG.findall(SYSTEM_PROMPT))
        self.assertTrue(offered)
        self.assertEqual({f.lower() for f in offered} - set(FEELINGS), set())

    def test_skills_load_and_new_ones_can_be_learned(self):
        import shutil

        from humaira import skills

        names = {s["name"] for s in skills.list_skills()}
        self.assertIn("research-a-topic", names)
        self.assertIn("search_web", skills.read_skill("research-a-topic"))
        self.assertIsNone(skills.read_skill("no-such-skill"))
        self.assertIn("research-a-topic", skills.prompt_section())
        try:
            self.assertEqual(skills.write_skill("Test Skill!", "for the test", "1. do it"), "test-skill")
            self.assertEqual(skills.read_skill("test-skill"), "1. do it")
        finally:
            shutil.rmtree(skills.SKILLS_DIR / "test-skill", ignore_errors=True)

    def test_skills_only_name_tools_that_exist(self):
        import re

        from humaira import skills
        from humaira.tools import all_tools
        from humaira.tools.registry import TOOL_METADATA

        all_tools()
        for s in skills.list_skills():
            for tool in re.findall(r"`([a-z_]+)`", skills.read_skill(s["name"])):
                self.assertIn(tool, TOOL_METADATA, f"skill {s['name']} names a missing tool")


class DiaryTests(unittest.TestCase):
    def setUp(self):
        import tempfile

        from humaira import diary

        self.diary = diary
        self._real = diary.DIARY_FILE
        self._dir = tempfile.TemporaryDirectory()
        diary.DIARY_FILE = Path(self._dir.name) / "diary.jsonl"

    def tearDown(self):
        self.diary.DIARY_FILE = self._real
        self._dir.cleanup()

    def test_recalls_recent_and_related_lines(self):
        d, now = self.diary, dt.datetime(2026, 11, 26, 12, 0)
        d.add("He told me his brother Imran is getting married in January.", 3, now - dt.timedelta(days=40))
        d.add("He was tired after work.", 1, now - dt.timedelta(days=20))
        for i in range(3):
            d.add(f"Ordinary evening number {i}.", 1, now - dt.timedelta(days=3 - i))
        lines = d.recall("my brother called today", now=now)
        self.assertEqual(len(lines), 4)                       # 3 latest + the related one
        self.assertIn("Imran", lines[0])                      # oldest first, so the wedding leads
        self.assertTrue(lines[0].startswith("5 weeks ago"))
        self.assertNotIn("tired", " ".join(lines))            # unrelated and not recent
        self.assertIn("Imran", d.prompt_section("brother"))
        self.assertEqual(d.recall("anything", now=now, related=0)[-1], "yesterday: Ordinary evening number 2.")

    def test_she_writes_her_own_lines(self):
        class Brain:
            def run_turn(self, messages, tools, system_prompt, on_sentence=None):
                return 'Sure: [{"text": "He missed me today.", "weight": 2}, {"text": ""}]'

        self.assertEqual(self.diary.write_after(Brain(), [{"role": "user", "content": "hi"}], ""), 1)
        self.assertEqual(self.diary.entries()[0]["weight"], 2)


class PhoneTests(unittest.TestCase):
    def make(self):
        import tempfile

        from humaira import telegram_bridge as tb

        self._dir = tempfile.TemporaryDirectory()
        self._real = tb.LINK_FILE
        tb.LINK_FILE = Path(self._dir.name) / "link.json"
        self.addCleanup(lambda: (setattr(tb, "LINK_FILE", self._real), self._dir.cleanup()))
        sent = []

        class Assistant:
            def handle(self, text, speak=True, source="voice"):
                return f"did: {text} ({source}, spoke={speak})"

        def api(method, **params):
            sent.append((method, params.get("chat_id"), params.get("text")))
            return {}

        return tb.TelegramBridge(Assistant(), token="x", api=api), sent

    @staticmethod
    def msg(chat, text):
        return {"update_id": 1, "message": {"chat": {"id": chat}, "text": text}}

    def test_only_the_linked_phone_is_obeyed(self):
        import time

        bridge, sent = self.make()
        bridge.handle_update(self.msg(111, "open notepad"))          # a stranger, before linking
        self.assertIn("six-digit code", sent[-1][2])
        bridge.handle_update(self.msg(222, bridge.code))              # the owner sends the code
        self.assertEqual(bridge.owner, 222)
        bridge.handle_update(self.msg(111, "open notepad"))          # the stranger again
        self.assertIn("belongs to someone else", sent[-1][2])
        bridge.handle_update(self.msg(222, "open notepad"))
        for _ in range(50):
            if any(t and t.startswith("did:") for _, _, t in sent):
                break
            time.sleep(0.05)
        self.assertIn(("sendMessage", 222, "did: open notepad (phone, spoke=False)"), sent)

    def test_risky_actions_are_confirmed_in_the_chat(self):
        from humaira.tools import confirmation

        asked = []
        with confirmation.through(asked.append, lambda: "yes"):
            self.assertTrue(confirmation.confirm_action("delete a file"))
        with confirmation.through(asked.append, lambda: ""):
            self.assertFalse(confirmation.confirm_action("delete a file"))   # silence cancels
        self.assertEqual(len(asked), 2)


class MomentTests(unittest.TestCase):
    def test_she_knows_the_hour(self):
        from humaira.today import part_of_day

        at = lambda h: part_of_day(dt.datetime(2026, 11, 26, h, 30))[0]
        self.assertEqual([at(h) for h in (1, 5, 9, 14, 18, 22)],
                         ["the middle of the night", "early morning", "morning", "afternoon", "evening", "night"])
        self.assertIn("Never say good morning", part_of_day(dt.datetime(2026, 11, 26, 1, 30))[1])

    def test_the_hour_is_remarked_on_once_not_every_turn(self):
        from humaira import today

        class NoFaith:
            def get(self, key, default=None):
                return False if key == "faith.enabled" else default

        night = dt.datetime(2026, 11, 26, 2, 30)
        self.assertIn("still up", today.context(night, NoFaith(), greeting=True))
        later = today.context(night, NoFaith(), greeting=False)
        self.assertIn("middle of the night", later)       # she still knows the hour
        self.assertIn("do not bring up the time", later)   # but does not keep saying it

    def test_she_knows_the_day(self):
        from humaira.today import occasions

        self.assertEqual(occasions(dt.date(2027, 1, 26)), ["Republic Day"])
        self.assertEqual(occasions(dt.date(2026, 11, 27)), ["Friday (Jumu'ah)"])
        self.assertEqual(occasions(dt.date(2027, 3, 10), hijri=(10, 1)), ["Eid ul-Fitr"])
        self.assertEqual(occasions(dt.date(2027, 2, 20), hijri=(9, 12)), ["Ramadan, the 12th roza"])
        mine = [{"date": "06-14", "name": "her birthday"}, {"date": "2027-10-29", "name": "Diwali"}]
        self.assertEqual(occasions(dt.date(2028, 6, 14), extra=mine), ["her birthday"])
        self.assertEqual(occasions(dt.date(2027, 10, 29), extra=mine), ["Diwali", "Friday (Jumu'ah)"])


class ConfigTests(unittest.TestCase):
    def test_config_has_what_the_code_needs(self):
        from humaira.config import PROJECT_ROOT, get_settings
        from humaira.llm.base import OPENAI_STYLE

        s = get_settings()
        brains = s.get("llm.brains")
        self.assertTrue(brains)
        for b in brains:
            self.assertIn(b.get("provider"), OPENAI_STYLE + ("anthropic", "ollama"), b)
            self.assertTrue(b.get("name"), b)
        self.assertEqual(len({b["name"] for b in brains}), len(brains), "brain names must be unique")
        self.assertIn(s.get("app.mode"), ("text", "push_to_talk", "wake_word"))
        self.assertTrue((PROJECT_ROOT / s.get("tts.voice_sample")).exists())


if __name__ == "__main__":
    unittest.main()
