import asyncio
import unittest

from sotoo.broker import Broker, PromptResult
from sotoo.config import Config
from sotoo.state import GateState
from sotoo.store import Store
from tests.helpers import FakePrompter


class BrokerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = GateState()
        self.store = Store(":memory:")
        self.prompter = FakePrompter()
        self.cfg = Config(prompt_timeout=5, launch_mode="all", exempt_targets=["ghostty"])
        self.broker = Broker(self.state, self.store, self.prompter, self.cfg)

    def intent(self, target="firefox", source="rofi", **kw):
        return asyncio.ensure_future(self.broker.handle_intent({"op": "intent", "source": source, "target": target, **kw}))

    async def test_proceed_records_intention(self):
        t = self.intent()
        await self.prompter.shown.wait()
        self.prompter.answer(PromptResult("proceed", intention="watch pg talk", budget_minutes=20))
        resp = await t
        self.assertEqual(resp["decision"], "proceed")
        row = self.store.recent(1)[0]
        self.assertEqual((row["target"], row["intention"], row["budget_minutes"]), ("firefox", "watch pg talk", 20))

    async def test_cancel(self):
        t = self.intent()
        await self.prompter.shown.wait()
        self.prompter.answer(PromptResult("cancel", reason="user"))
        self.assertEqual((await t)["decision"], "cancel")
        self.assertEqual(self.store.recent(1)[0]["decision"], "cancel")

    async def test_bypass_while_sharing_never_prompts(self):
        self.state.set_sharing("hyprland", True)
        resp = await self.intent()
        self.assertEqual((resp["decision"], resp["reason"]), ("bypass", "screenshare"))
        self.assertEqual(self.prompter.asked, [])

    async def test_exempt_target(self):
        resp = await self.intent("ghostty")
        self.assertEqual((resp["decision"], resp["reason"]), ("proceed", "exempt"))
        self.assertEqual(self.prompter.asked, [])

    async def test_list_mode_prompts_only_for_distracting_apps(self):
        self.cfg.launch_mode = "list"
        self.cfg.distracting_targets = ["steam"]
        resp = await self.intent("codium")
        self.assertEqual((resp["decision"], resp["reason"]), ("proceed", "not listed"))
        self.assertEqual(self.prompter.asked, [])
        t = self.intent("steam")
        await self.prompter.shown.wait()
        self.prompter.answer(PromptResult("proceed", intention="one match"))
        self.assertEqual((await t)["decision"], "proceed")

    async def test_list_mode_leaves_firefox_sites_alone(self):
        # The extension decides which sites prompt; the launch list is for Rofi only.
        self.cfg.launch_mode = "list"
        t = self.intent("youtube.com", source="firefox", key="firefox:site:youtube.com")
        await self.prompter.shown.wait()
        self.prompter.answer(PromptResult("proceed", intention="x"))
        self.assertEqual((await t)["decision"], "proceed")

    async def test_duplicate_requests_share_one_prompt(self):
        a, b = self.intent(), self.intent()
        await self.prompter.shown.wait()
        await asyncio.sleep(0)
        self.prompter.answer(PromptResult("proceed", intention="x"))
        ra, rb = await asyncio.gather(a, b)
        self.assertEqual(len(self.prompter.asked), 1)
        self.assertEqual(ra, rb)

    async def test_different_targets_are_queued_not_stacked(self):
        a, b = self.intent("firefox"), self.intent("steam")
        await self.prompter.shown.wait()
        await asyncio.sleep(0.01)
        self.assertEqual([r.target for r in self.prompter.asked], ["firefox"])  # second waits
        self.prompter.answer(PromptResult("cancel"))
        await a
        await asyncio.wait_for(self.prompter.shown.wait(), 1)
        self.assertEqual([r.target for r in self.prompter.asked], ["firefox", "steam"])
        self.prompter.answer(PromptResult("proceed", intention="y"))
        self.assertEqual((await b)["decision"], "proceed")

    async def test_queued_request_bypasses_if_sharing_starts_meanwhile(self):
        a, b = self.intent("firefox"), self.intent("steam")
        await self.prompter.shown.wait()
        self.state.set_sharing("pipewire", True)  # dismisses the visible prompt
        ra, rb = await asyncio.gather(a, b)
        self.assertEqual((ra["decision"], ra["reason"]), ("bypass", "screenshare"))
        self.assertEqual((rb["decision"], rb["reason"]), ("bypass", "screenshare"))
        self.assertEqual(len(self.prompter.asked), 1)

    async def test_timeout_cancels_and_closes_prompt(self):
        self.cfg.prompt_timeout = 0.05
        resp = await self.intent()
        self.assertEqual((resp["decision"], resp["reason"]), ("cancel", "timeout"))
        self.assertEqual(self.prompter.dismissed[-1].reason, "timeout")

    async def test_client_disconnect_does_not_kill_shared_prompt(self):
        a, b = self.intent(), self.intent()
        await self.prompter.shown.wait()
        a.cancel()  # e.g. first rofi wrapper killed
        await asyncio.sleep(0)
        self.prompter.answer(PromptResult("proceed", intention="x"))
        self.assertEqual((await b)["decision"], "proceed")

    async def test_prompt_crash_fails_open(self):
        async def boom(_req):
            raise RuntimeError("no display")

        self.prompter.ask = boom
        resp = await self.intent()
        self.assertEqual((resp["decision"], resp["reason"]), ("proceed", "prompt-error"))


if __name__ == "__main__":
    unittest.main()
