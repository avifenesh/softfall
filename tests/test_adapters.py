"""Mock-subprocess unit tests for Claude, Codex, OpenCode, Pi, Harness, stderr ring buffer, vision fallback, ModelPool, and Decider."""

import gc
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import decide
import models
import settings
from hands import Stopped


class AdapterBase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        models.clear_vision_cache()
        self.addCleanup(models.clear_vision_cache)
        self.bin_dir = Path(self.dir.name) / "bin"
        self.bin_dir.mkdir()
        self.orig_path = os.environ.get("PATH", "")
        os.environ["PATH"] = f"{self.bin_dir}:{self.orig_path}"
        self.addCleanup(self._restore_path)

    def _restore_path(self):
        os.environ["PATH"] = self.orig_path

    def make_executable(self, name, python_body):
        script = self.bin_dir / name
        script.write_text(f"#!{sys.executable}\n" + textwrap.dedent(python_body))
        script.chmod(script.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return str(script)

    def make_script(self, filename, python_body):
        script = Path(self.dir.name) / filename
        script.write_text(textwrap.dedent(python_body))
        return [sys.executable, str(script)]


class ClaudeAdapterTests(AdapterBase):
    def test_flags_streaming_metering_and_vision_fallback_cache(self):
        log_file = Path(self.dir.name) / "claude_seen.json"
        cmd = self.make_executable(
            "fake-claude",
            f"""
            import json, sys
            log_path = {str(log_file)!r}
            seen = {{"argv": sys.argv[1:], "inputs": []}}
            for line in sys.stdin:
                msg = json.loads(line)
                seen["inputs"].append(msg)
                with open(log_path, "w") as f:
                    json.dump(seen, f)
                content = msg["message"]["content"]
                has_img = any(p.get("type") == "image" for p in content)
                if has_img:
                    print(json.dumps({{"type": "result", "is_error": True, "result": "This model does not support image input"}}), flush=True)
                    continue
                print(json.dumps({{"type": "stream_event", "event": {{"type": "message_start", "message": {{"usage": {{"input_tokens": 11}}}}}}}}), flush=True)
                print(json.dumps({{"type": "stream_event", "event": {{"type": "content_block_delta", "delta": {{"text": '{{"do":"done"}}\\n'}}}}}}), flush=True)
                print(json.dumps({{"type": "result", "is_error": False}}), flush=True)
            """,
        )
        metered = []
        orig_meter = models.meter
        models.meter = lambda name, usage: metered.append((name, usage))
        self.addCleanup(setattr, models, "meter", orig_meter)

        conf = {"command": [cmd], "model": "haiku-text", "effort": "low"}
        m1 = models.Claude("claude", conf, "be helpful")
        self.addCleanup(m1.close)

        out = list(m1.ask("click save", lambda: None, picture="cGlj"))
        self.assertEqual(out, ['{"do":"done"}'])
        self.assertTrue(m1.blind)
        self.assertTrue(m1.reads_only)
        self.assertEqual(metered, [("Claude Code", {"input_tokens": 11})])

        recorded = json.loads(log_file.read_text())
        argv = recorded["argv"]
        for flag in ("-p", "--model", "haiku-text", "--system-prompt", "be helpful", "--tools", "", "--strict-mcp-config", "--no-session-persistence", "--effort", "low"):
            self.assertIn(flag, argv)
        # First turn attempted image, then automatically retried text-only.
        self.assertEqual(len(recorded["inputs"]), 2)
        self.assertEqual(len(recorded["inputs"][0]["message"]["content"]), 2)
        self.assertEqual(len(recorded["inputs"][1]["message"]["content"]), 1)

        # Second Claude instance with same config starts pre-cached as blind/reads_only and skips image immediately.
        m2 = models.Claude("claude", conf, "be helpful")
        self.addCleanup(m2.close)
        self.assertTrue(m2.blind)
        self.assertTrue(m2.reads_only)
        self.assertEqual(list(m2.ask("next", lambda: None, picture="cGlj")), ['{"do":"done"}'])
        recorded2 = json.loads(log_file.read_text())
        self.assertEqual(len(recorded2["inputs"]), 1)
        self.assertEqual(len(recorded2["inputs"][0]["message"]["content"]), 1)


class CodexAdapterTests(AdapterBase):
    def _install_codex(self, mode="normal", log_file=None):
        self.make_executable(
            "codex",
            f"""
            import json, sys
            mode = {mode!r}
            log_path = {str(log_file) if log_file else None!r}
            seen = {{"argv": sys.argv[1:], "messages": []}}
            for line in sys.stdin:
                m = json.loads(line)
                seen["messages"].append(m)
                if log_path:
                    with open(log_path, "w") as f:
                        json.dump(seen, f)
                method = m.get("method")
                if method == "initialize":
                    version = "0.179.0" if mode in ("isolated", "ignored") else "0.178.0"
                    print(json.dumps({{"id": m["id"], "result": {{"userAgent": "softfall/" + version}}}}), flush=True)
                elif method == "model/list":
                    mods = ["text"] if mode == "text_modality" else ["text", "image"]
                    print(json.dumps({{"id": m["id"], "result": {{"data": [{{"model": "gpt-mini", "isDefault": True, "inputModalities": mods}}]}}}}), flush=True)
                elif method == "config/read":
                    print(json.dumps({{"id": m["id"], "result": {{"config": {{"mcp_servers": {{"fs": {{}}}}}}}}}}), flush=True)
                elif method == "thread/start":
                    result = {{"thread": {{"id": "thr-1"}}, "isolatedDynamicTools": mode == "isolated"}}
                    print(json.dumps({{"id": m["id"], "result": result}}), flush=True)
                elif method == "turn/start":
                    if mode == "tool_attempt":
                        print(json.dumps({{"method": "item/started", "params": {{"item": {{"type": "commandExecution"}}}}}}), flush=True)
                        continue
                    if mode in ("limited", "dropped"):
                        info = {{"responseStreamDisconnected": {{"httpStatusCode": 429 if mode == "limited" else None}}}}
                        print(json.dumps({{"method": "error", "params": {{"willRetry": True, "error": {{"message": "Reconnecting... 1/5", "codexErrorInfo": info, "additionalDetails": "request 429"}}}}}}), flush=True)
                    has_img = any(p.get("type") == "image" for p in m["params"]["input"])
                    if mode == "reject_img" and has_img:
                        print(json.dumps({{"method": "error", "params": {{"willRetry": False, "error": {{"message": "This model does not support image input"}}}}}}), flush=True)
                        print(json.dumps({{"method": "turn/completed", "params": {{}}}}), flush=True)
                        continue
                    print(json.dumps({{"method": "item/agentMessage/delta", "params": {{"delta": '{{"do":"done"}}\\n'}}}}), flush=True)
                    print(json.dumps({{"method": "turn/completed", "params": {{}}}}), flush=True)
            """,
        )

    def test_isolated_thread_has_only_the_role_without_inherited_config(self):
        log_file = Path(self.dir.name) / "codex_seen.json"
        for mode in ("isolated", "ignored"):
            self._install_codex(mode=mode, log_file=log_file)
            model = models.Codex("codex", {"model": "gpt-mini", "effort": "low"}, "desktop role")
            self.addCleanup(model.close)
            if mode == "ignored":
                with self.assertRaisesRegex(models.Trouble, "isolat"):
                    list(model.ask("private request", lambda: None))
            else:
                self.assertEqual(list(model.ask("buttons?", lambda: None, picture="cGlj")), ['{"do":"done"}'])
            messages = json.loads(log_file.read_text())["messages"]
            self.assertTrue(messages[0]["params"]["capabilities"]["experimentalApi"])
            self.assertNotIn("config/read", [m["method"] for m in messages])
            start = next(m["params"] for m in messages if m["method"] == "thread/start")
            self.assertTrue(start["isolatedDynamicTools"] and start["ephemeral"])
            self.assertEqual(start["dynamicTools"], [])
            self.assertEqual(start["environments"], [])
            self.assertNotIn("config", start)
            self.assertEqual(start["baseInstructions"], "")
            self.assertEqual(start["developerInstructions"], "desktop role")
            self.assertEqual(start["sandbox"], "read-only")
            turns = [m["params"] for m in messages if m["method"] == "turn/start"]
            if mode == "ignored":
                self.assertFalse(turns)
            else:
                self.assertEqual([p["type"] for p in turns[0]["input"]], ["text", "image"])
                self.assertEqual(turns[0]["effort"], "low")

    def test_flags_rpc_handshake_and_tool_attempt_sigkill(self):
        log_file = Path(self.dir.name) / "codex_seen.json"
        self._install_codex(mode="normal", log_file=log_file)
        m = models.Codex("codex", {"model": "", "effort": "low"}, "sys")
        self.addCleanup(m.close)
        out = list(m.ask("open calc", lambda: None, picture="cGlj"))
        self.assertEqual(out, ['{"do":"done"}'])
        recorded = json.loads(log_file.read_text())
        self.assertEqual(recorded["argv"][0], "app-server")
        self.assertIn("shell_tool", recorded["argv"])
        self.assertIn('web_search="disabled"', recorded["argv"])
        thread_req = next(x for x in recorded["messages"] if x.get("method") == "thread/start")
        config = thread_req["params"]["config"]
        self.assertIs(config["mcp_servers.fs.enabled"], False)
        self.assertIs(config["skills.include_instructions"], False)
        self.assertIs(config["skills.bundled.enabled"], False)
        self.assertIs(config["tools.experimental_request_user_input.enabled"], False)
        self.assertIs(config["tools.update_plan.enabled"], False)
        self.assertEqual(config["project_doc_max_bytes"], 0)
        self.assertIs(config["include_environment_context"], False)
        self.assertEqual(thread_req["params"]["baseInstructions"], "sys")
        self.assertEqual(thread_req["params"]["sandbox"], "read-only")

        # Tool attempt triggers immediate SIGKILL + Trouble.
        self._install_codex(mode="tool_attempt")
        m_tool = models.Codex("codex", {"model": "gpt-mini", "effort": ""}, "sys")
        self.addCleanup(m_tool.close)
        with self.assertRaisesRegex(models.Trouble, "tried to use its own tools"):
            list(m_tool.ask("run shell", lambda: None))
        self.assertFalse(m_tool.up())
        self.assertIsNotNone(m_tool.proc.returncode)

    def test_a_wait_for_the_service_is_told_and_the_answer_still_comes(self):
        for mode, why in (("limited", "rate limit"), ("dropped", "not answering yet"), ("normal", None)):
            self._install_codex(mode=mode)
            m = models.Codex("codex", {"model": "gpt-mini", "effort": ""}, "sys")
            self.addCleanup(m.close)
            told = []
            m.busy = told.append
            self.assertEqual(list(m.ask("hello", lambda: None)), ['{"do":"done"}'], mode)
            self.assertEqual(len(told), 1 if why else 0, mode)
            self.assertIn(why or "", "".join(told))

    def test_vision_fallback_and_input_modalities_cache(self):
        self._install_codex(mode="reject_img")
        m = models.Codex("codex", {"model": "gpt-text", "effort": ""}, "sys")
        self.addCleanup(m.close)
        self.assertEqual(list(m.ask("hello", lambda: None, picture="cGlj")), ['{"do":"done"}'])
        self.assertTrue(m.blind)
        self.assertTrue(m.reads_only)

        # Next instance starts cached as blind.
        m2 = models.Codex("codex", {"model": "gpt-text", "effort": ""}, "sys")
        self.addCleanup(m2.close)
        self.assertTrue(m2.blind)
        self.assertTrue(m2.reads_only)

        # inputModalities without "image" proactively marks blind before sending image.
        models.clear_vision_cache()
        log_file = Path(self.dir.name) / "codex_mod.json"
        self._install_codex(mode="text_modality", log_file=log_file)
        m3 = models.Codex("codex", {"model": "", "effort": ""}, "sys")
        self.addCleanup(m3.close)
        self.assertEqual(list(m3.ask("hello", lambda: None, picture="cGlj")), ['{"do":"done"}'])
        self.assertTrue(m3.blind)
        recorded = json.loads(log_file.read_text())
        turn_reqs = [x for x in recorded["messages"] if x.get("method") == "turn/start"]
        self.assertEqual(len(turn_reqs), 1)
        self.assertEqual(len(turn_reqs[0]["params"]["input"]), 1)


class OpenCodeAndHarnessTests(AdapterBase):
    def test_a_version_timeout_cannot_select_the_unfiltered_legacy_path(self):
        command = str(self.bin_dir / "opencode")
        timeout = subprocess.TimeoutExpired(command, 1)
        with mock.patch.object(subprocess, "check_output", side_effect=[timeout, b"opencode v2.6.7\n"]) as check:
            self.assertTrue(models.opencode_context_hook(command))
            self.assertEqual(check.call_count, 2)
        with mock.patch.object(subprocess, "check_output", return_value=b"unknown"):
            with self.assertRaises(models.Trouble):
                models.opencode_context_hook(command + "-unknown")

    def _write_acp_script(self, name, mode="normal", log_file=None, delay=0.0):
        return self.make_executable(
            name,
            f"""
            import json, os, sys, time
            mode = {mode!r}
            if sys.argv[1:] == ["--version"]:
                print("opencode v2.6.7" if mode == "modern" else "1.2.3")
                sys.exit(0)
            log_path = {str(log_file) if log_file else None!r}
            delay = {delay!r}
            seen = {{"argv": sys.argv[1:], "env_conf": os.environ.get("OPENCODE_CONFIG_CONTENT"), "messages": [],
                    "config": os.getenv("OPENCODE_CONFIG"), "directory": os.getenv("OPENCODE_CONFIG_DIR"),
                    "project_off": os.getenv("OPENCODE_CONFIG_PROJECT_DISABLE"), "claude_off": os.getenv("OPENCODE_DISABLE_CLAUDE_CODE")}}
            sessions = 0
            for line in sys.stdin:
                m = json.loads(line)
                seen["messages"].append(m)
                if log_path:
                    # The reader can overlap a fire-and-forget session/close.
                    with open(log_path + ".tmp", "w") as f:
                        json.dump(seen, f)
                    os.replace(log_path + ".tmp", log_path)
                method = m.get("method")
                if method == "initialize":
                    caps = {{"promptCapabilities": {{"image": False}}}} if mode == "no_img_cap" else {{"sessionCapabilities": {{"close": {{}}}}}}
                    print(json.dumps({{"id": m["id"], "result": {{"agentCapabilities": caps}}}}), flush=True)
                elif method == "session/new":
                    sessions += 1
                    if delay:
                        time.sleep(delay)
                    cur_mode = "wrong" if mode == "bad_mode" else "softfall"
                    opts = [
                        {{"id": "mode", "currentValue": cur_mode, "options": [{{"value": cur_mode}}]}},
                        {{"id": "model", "currentValue": "m1", "options": [{{"value": "m1"}}, {{"value": "m2"}}]}},
                        {{"id": "reasoning_effort", "currentValue": "low", "options": [{{"value": "low"}}]}},
                    ]
                    print(json.dumps({{"id": m["id"], "result": {{"sessionId": "s" + str(sessions), "configOptions": opts}}}}), flush=True)
                elif method == "session/set_config_option":
                    print(json.dumps({{"id": m["id"], "result": {{"ok": True}}}}), flush=True)
                elif method == "session/prompt":
                    if mode == "permission_and_tool_completed":
                        print(json.dumps({{"id": 99, "method": "session/request_permission", "params": {{}}}}), flush=True)
                        # OpenCode allows pending denied tool_call, only kills on completed
                        print(json.dumps({{"method": "session/update", "params": {{"update": {{"sessionUpdate": "tool_call", "status": "pending"}}}}}}), flush=True)
                        print(json.dumps({{"method": "session/update", "params": {{"update": {{"sessionUpdate": "tool_call_update", "status": "completed"}}}}}}), flush=True)
                        continue
                    if mode == "harness_tool_pending":
                        print(json.dumps({{"method": "session/update", "params": {{"update": {{"sessionUpdate": "tool_call", "status": "pending"}}}}}}), flush=True)
                        continue
                    has_img = any(p.get("type") == "image" for p in m["params"]["prompt"])
                    if mode == "reject_img" and has_img:
                        print(json.dumps({{"id": m["id"], "error": {{"code": -32000, "message": "image input is not supported"}}}}), flush=True)
                        continue
                    upd = {{"sessionUpdate": "agent_message_chunk", "content": {{"text": '{{"do":"done"}}\\n'}}}}
                    print(json.dumps({{"method": "session/update", "params": {{"update": upd}}}}), flush=True)
                    print(json.dumps({{"id": m["id"], "result": {{"stopReason": "end_turn"}}}}), flush=True)
            """,
        )

    @unittest.skipUnless(shutil.which("node"), "needs Node to exercise the OpenCode hook")
    def test_opencode_leaves_provider_context_alone_and_removes_coding_environment(self):
        log = Path(self.dir.name) / "guard.json"
        self._write_acp_script("opencode", mode="modern", log_file=log)
        model = models.OpenCode("opencode", {"model": "m2", "effort": "low"}, decide.SYSTEM)
        self.addCleanup(model.close)
        model.ready(lambda: None)
        record = json.loads(log.read_text())
        plugin = Path(record["directory"]) / "context"
        self.assertEqual(json.loads(record["env_conf"])["plugins"], [plugin.as_uri()])
        hook = plugin / json.loads((plugin / "package.json").read_text())["main"]
        run = """
            const plugin = (await import(process.argv[1])).default
            let filter
            const removed = []
            const domain = entries => ({transform: fn => fn({list: () => entries, remove: id => removed.push(id)})})
            await plugin.setup({
                session: {hook: (event, fn) => { if (event === "context") filter = fn }},
                mcp: domain([["server", {}]]), skill: domain([{id: "skill"}])
            })
            console.log(removed.sort().join(","))
            const sources = ["core/instructions", "core/date", "core/environment", "core/temp-dir"].map(key => ({key}))
            const env = {text: "paths", metadata: {experimental: {instructions: sources}}}
            const policy = {text: "provider", metadata: {experimental: {instructions: [{key: "provider/context"}]}}}
            for (const agent of ["softfall", "other"]) {
                const request = {agent, system: [{text: "role"}, env, policy]}
                await filter(request)
                console.log(request.system.map(p => p.text).join(","))
            }
        """
        out = subprocess.check_output(["node", "--input-type=module", "-e", run, hook.as_uri()], text=True, timeout=5)
        self.assertEqual(out.splitlines(), ["server,skill", "role,provider", "role,paths,provider"])
        model.close()
        self.assertFalse(plugin.exists())

    def test_opencode_guard_reuses_process_without_history_or_project_rules(self):
        root = Path(self.dir.name)
        log = root / "guard.json"
        config = root / "opencode.jsonc"
        config.write_text("{}")
        (root / "AGENTS.md").write_text("Unrelated project rules")
        self._write_acp_script("opencode", log_file=log)
        brain = SimpleNamespace(conf=settings.DEFAULTS, log=lambda *_, **__: None, say=self.fail)
        guard = decide.Decider(brain)
        self.addCleanup(guard.close)
        with mock.patch.dict(os.environ, OPENCODE_CONFIG_DIR=str(root), OPENCODE_CONFIG=""):
            model = models.OpenCode("opencode", {"model": "m2", "effort": "low"}, decide.SYSTEM)
            guard.model = model
            guard.ask("SPEECH THAT ENDED: Dinner is ready", lambda: None)
            guard.ask("WAIT FOR: Done\n\nNot yet", lambda: None)
        self.assertIs(guard.model, model)
        seen = json.loads(log.read_text())
        self.assertEqual(seen["project_off"], "1")
        self.assertEqual(seen["claude_off"], "1")
        self.assertEqual(seen["config"], str(config))
        self.assertNotIn("plugins", json.loads(seen["env_conf"]))  # older OpenCode
        self.assertFalse((Path(seen["directory"]) / "AGENTS.md").exists())
        prompts = [r["params"] for r in seen["messages"] if r["method"] == "session/prompt"]
        self.assertEqual([p["sessionId"] for p in prompts], ["s1", "s2"])
        self.assertNotIn("Dinner", str(prompts[1]))
        self.assertIn(decide.RULES["SPEECH THAT ENDED"], prompts[0]["prompt"][0]["text"])
        self.assertNotIn(decide.RULES["WAIT FOR"], prompts[0]["prompt"][0]["text"])
        self.assertIn(decide.RULES["WAIT FOR"], prompts[1]["prompt"][0]["text"])
        self.assertNotIn(decide.RULES["SPEECH THAT ENDED"], prompts[1]["prompt"][0]["text"])
        self.assertEqual(sum(r["method"] == "initialize" for r in seen["messages"]), 1)
        self.assertIn("s1", [r["params"]["sessionId"] for r in seen["messages"] if r["method"] == "session/close"])
        options = [r["params"] for r in seen["messages"] if r["method"] == "session/set_config_option"]
        for session in ("s1", "s2"):
            self.assertEqual({p["configId"]: p["value"] for p in options if p["sessionId"] == session},
                             {"reasoning_effort": "low", "model": "m2"})

    def test_opencode_config_permission_cancel_and_tool_sigkill(self):
        log_file = Path(self.dir.name) / "opencode_seen.json"
        self._write_acp_script("opencode", mode="normal", log_file=log_file)
        m = models.OpenCode("opencode", {"model": "m2", "effort": "low"}, "sys prompt")
        self.addCleanup(m.close)
        self.assertEqual(list(m.ask("go", lambda: None)), ['{"do":"done"}'])
        recorded = json.loads(log_file.read_text())
        self.assertEqual(recorded["argv"], ["acp"])
        env_conf = json.loads(recorded["env_conf"])
        self.assertEqual(env_conf["permission"], {"*": "deny"})
        self.assertEqual(env_conf["default_agent"], "softfall")
        set_opts = [x["params"] for x in recorded["messages"] if x.get("method") == "session/set_config_option"]
        self.assertEqual([(p["configId"], p["value"]) for p in set_opts], [("model", "m2"), ("reasoning_effort", "low")])

        # Bad mode is refused cleanly.
        self._write_acp_script("opencode", mode="bad_mode")
        m_bad = models.OpenCode("opencode", {"model": "", "effort": ""}, "sys")
        self.addCleanup(m_bad.close)
        with self.assertRaisesRegex(models.Trouble, "did not accept"):
            list(m_bad.ask("go", lambda: None))

        # Completed tool call kills OpenCode immediately.
        self._write_acp_script("opencode", mode="permission_and_tool_completed")
        m_tool = models.OpenCode("opencode", {"model": "", "effort": ""}, "sys")
        self.addCleanup(m_tool.close)
        with self.assertRaisesRegex(models.Trouble, "tried to use its own tools"):
            list(m_tool.ask("go", lambda: None))
        self.assertFalse(m_tool.up())

    def test_harness_qwen_flag_tool_sigkill_and_vision_fallback(self):
        with self.assertRaisesRegex(models.Trouble, "Set the command"):
            models.Harness("harness", {"command": [], "model": "", "effort": ""}, "sys")

        log_file = Path(self.dir.name) / "qwen_seen.json"
        self._write_acp_script("qwen", mode="reject_img", log_file=log_file)
        m = models.Harness("harness", {"command": ["qwen", "--acp"], "model": "q1", "effort": ""}, "sys rules")
        self.addCleanup(m.close)
        self.assertEqual(list(m.ask("hi", lambda: None, picture="cGlj")), ['{"do":"done"}'])
        self.assertTrue(m.blind)
        self.assertTrue(m.reads_only)
        recorded = json.loads(log_file.read_text())
        self.assertIn("--chat-recording=false", recorded["argv"])
        prompts = [x["params"]["prompt"] for x in recorded["messages"] if x.get("method") == "session/prompt"]
        self.assertEqual(len(prompts), 2)
        # System briefing was preserved on the text-only retry!
        self.assertIn("sys rules", prompts[1][0]["text"])
        self.assertEqual(len(prompts[1]), 1)

        # Agent declaring promptCapabilities.image=False sets reads_only proactively.
        models.clear_vision_cache()
        log_file2 = Path(self.dir.name) / "cap_seen.json"
        cap_cmd = self._write_acp_script("acp-no-img", mode="no_img_cap", log_file=log_file2)
        m_cap = models.Harness("harness", {"command": [cap_cmd], "model": "", "effort": ""}, "sys")
        self.addCleanup(m_cap.close)
        self.assertEqual(list(m_cap.ask("hi", lambda: None, picture="cGlj")), ['{"do":"done"}'])
        self.assertTrue(m_cap.blind)
        self.assertTrue(m_cap.reads_only)
        recorded2 = json.loads(log_file2.read_text())
        prompts2 = [x["params"]["prompt"] for x in recorded2["messages"] if x.get("method") == "session/prompt"]
        self.assertEqual(len(prompts2), 1)
        self.assertEqual(len(prompts2[0]), 1)

        # Pending tool call in generic Harness immediately SIGKILLs.
        tool_cmd = self._write_acp_script("acp-tool", mode="harness_tool_pending")
        m_tool = models.Harness("harness", {"command": [tool_cmd], "model": "", "effort": ""}, "sys")
        self.addCleanup(m_tool.close)
        with self.assertRaisesRegex(models.Trouble, "tried to use its own tools"):
            list(m_tool.ask("hi", lambda: None))
        self.assertFalse(m_tool.up())


class PiAdapterTests(AdapterBase):
    def test_pi_flags_rpc_and_vision_fallback(self):
        log_file = Path(self.dir.name) / "pi_seen.json"
        self.make_executable(
            "pi",
            f"""
            import json, sys
            log_path = {str(log_file)!r}
            seen = {{"argv": sys.argv[1:], "messages": []}}
            for line in sys.stdin:
                m = json.loads(line)
                seen["messages"].append(m)
                with open(log_path, "w") as f:
                    json.dump(seen, f)
                if m.get("images"):
                    print(json.dumps({{"type": "message_end", "message": {{"stopReason": "error", "errorMessage": "Model is not a vision model"}}}}), flush=True)
                    print(json.dumps({{"type": "agent_end"}}), flush=True)
                    continue
                print(json.dumps({{"type": "message_update", "assistantMessageEvent": {{"type": "text_delta", "delta": '{{"do":"done"}}\\n'}}}}), flush=True)
                print(json.dumps({{"type": "agent_end"}}), flush=True)
            """,
        )
        m = models.Pi("pi", {"model": "openai/mini", "effort": "off"}, "sys")
        self.addCleanup(m.close)
        self.assertEqual(list(m.ask("hello", lambda: None, picture="cGlj")), ['{"do":"done"}'])
        self.assertTrue(m.blind)
        self.assertTrue(m.reads_only)
        recorded = json.loads(log_file.read_text())
        for flag in ("--mode", "rpc", "--no-session", "--no-tools", "--no-mcp", "--no-extensions", "--no-approve", "--model", "openai/mini", "--thinking", "off"):
            self.assertIn(flag, recorded["argv"])
        self.assertEqual(len(recorded["messages"]), 2)
        self.assertIn("images", recorded["messages"][0])
        self.assertNotIn("images", recorded["messages"][1])


class StderrAndPoolHandoffTests(AdapterBase):
    def test_stderr_ring_buffer_surfaces_root_cause_and_bounds_at_8kb(self):
        # Auth/flag failure on stderr surfaces in Trouble instead of generic login message.
        cmd = self.make_script(
            "fail_stderr.py",
            """
            import sys
            sys.stderr.write("A" * 16000 + "\\n")
            sys.stderr.write("\\x1b[31mError: unknown option --bad-flag\\x1b[0m\\n")
            sys.stderr.flush()
            sys.exit(2)
            """,
        )
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            m = models.Claude("claude", {"command": cmd, "model": "sonnet", "effort": ""}, "sys")
            try:
                with self.assertRaisesRegex(models.Trouble, "Error: unknown option --bad-flag"):
                    list(m.ask("hello", lambda: None))
                self.assertLessEqual(len(m.stderr_text().encode("utf-8")), models.Program.STDERR_LIMIT)
                self.assertIn("unknown option --bad-flag", m.stderr_text())
            finally:
                m.close()
            del m
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_model_pool_warm_handoff_with_subprocess_and_decider(self):
        acp_cmd = self.make_executable(
            "slow-acp",
            """
            import json, os, sys, time
            for line in sys.stdin:
                m = json.loads(line)
                method = m.get("method")
                if method == "initialize":
                    print(json.dumps({"id": m["id"], "result": {"agentCapabilities": {}}}), flush=True)
                elif method == "session/new":
                    time.sleep(0.15)
                    print(json.dumps({"id": m["id"], "result": {"sessionId": f"s-{os.getpid()}"}}), flush=True)
                elif method == "session/prompt":
                    upd = {"sessionUpdate": "agent_message_chunk", "content": {"text": "pass\\n"}}
                    print(json.dumps({"method": "session/update", "params": {"update": upd}}), flush=True)
                    print(json.dumps({"id": m["id"], "result": {}}), flush=True)
            """,
        )
        conf = {"planner": "harness", "harness": {"command": [acp_cmd], "model": "", "effort": ""}}
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always", ResourceWarning)
            pool = models.ModelPool(lambda: models.make(conf, "rules"))
            try:
                # Wait for standby to finish spawning and RPC warming.
                end = time.monotonic() + 3.0
                while (pool._standby is None or (pool._standby.warming and pool._standby.warming.is_alive())) and time.monotonic() < end:
                    time.sleep(0.01)
                self.assertIsNotNone(pool._standby)
                self.assertIsNotNone(pool._standby.session)

                # acquire() hands off the pre-warmed instance immediately (~0ms).
                began = time.monotonic()
                m1 = pool.acquire()
                self.assertLess(time.monotonic() - began, 0.05)
                self.assertIsNotNone(m1.session)
                self.assertEqual(list(m1.ask("hi", lambda: None)), ["pass"])
                pool.discard(m1)

                # Wait for background replacement #2 to warm too.
                end = time.monotonic() + 3.0
                while (pool._standby is None or (pool._standby.warming and pool._standby.warming.is_alive())) and time.monotonic() < end:
                    time.sleep(0.01)
                m2 = pool.acquire()
                self.assertNotEqual(m1.proc.pid, m2.proc.pid)
                self.assertIsNotNone(m2.session)
                pool.discard(m2)
            finally:
                pool.close()
            del pool, m1, m2
            gc.collect()
        self.assertEqual([w for w in caught if issubclass(w.category, ResourceWarning)], [])

    def test_decider_uses_model_pool_and_handles_stopped_cleanly(self):
        created = []
        closed = []

        class StubModel:
            def __init__(self, idx, answer="pass"):
                self.idx = idx
                self.answer = answer
                self.is_up = True

            def warm(self):
                pass

            def up(self):
                return self.is_up

            def ask(self, text, alive, picture=None):
                alive()
                yield self.answer

            def close(self):
                self.is_up = False
                closed.append(self.idx)

        def fake_connect(c, system):
            idx = len(created) + 1
            m = StubModel(idx)
            created.append(m)
            return m

        base_conf = {**settings.DEFAULTS, "planner": "claude", "decider": {**settings.DEFAULTS["decider"], "use": "same"}}
        brain_stub = SimpleNamespace(conf=base_conf, log=lambda *_, **__: None, say=lambda *_: None)
        with mock.patch.object(decide, "connect", fake_connect):
            dec = decide.Decider(brain_stub)
            self.addCleanup(dec.close)
            dec.connect()
            first = dec.model
            self.assertEqual(first.idx, 1)
            # Standby #2 warms in background.
            end = time.monotonic() + 1.0
            while len(created) < 2 and time.monotonic() < end:
                time.sleep(0.01)
            self.assertEqual(len(created), 2)

            # Stopped cancels current turn, discards #1 asynchronously, and swaps in pre-warmed #2.
            with self.assertRaises(Stopped):
                dec.ask("WAIT FOR: done", lambda: (_ for _ in ()).throw(Stopped()))
            self.assertEqual(dec.model.idx, 2)
            self.assertTrue(dec.ask("SPEECH THAT ENDED: open files", lambda: None))

            # close() shuts down active model and pool cleanly.
            dec.close()
            self.assertIsNone(dec.model)
            self.assertIsNone(dec.pool)
            self.assertIn(1, closed)
            self.assertIn(2, closed)


if __name__ == "__main__":
    unittest.main()
