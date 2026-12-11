"""Core unit tests for RogueBench key encoding, LLM parsing, HUD parsers, and leaderboard."""

from roguebench.games import get_adapter
from roguebench.llm import parse_agent_decision
from roguebench.pty_term import PtyTerminal, ScreenSnapshot, encode_keys, find_hotkeys


def test_encode_keys():
    assert encode_keys("h") == [b"h"]
    assert encode_keys("<ENTER>") == [b"\r"]
    assert encode_keys("<SPACE>g<CTRL-D>") == [b" ", b"g", b"\x04"]
    assert encode_keys("<UP><ESC>") == [b"\x1b[A", b"\x1b"]
    assert encode_keys("<UP><DOWN><LEFT><RIGHT>", app_cursor_keys=True) == [
        b"\x1bOA", b"\x1bOB", b"\x1bOD", b"\x1bOC",
    ]


def test_pyte_rep_sequence():
    from roguebench.pty_term import _RepByteStream, _RepScreen

    scr = _RepScreen(40, 5)
    stream = _RepByteStream(scr)
    stream.feed(b"-\x1b[9b|\r\n| \x1b[8b|")
    assert scr.display[0].rstrip() == "----------|"
    assert scr.display[1].rstrip() == "|         |"


def test_persistent_scratchpad_merge_and_checkpoint(tmp_path):
    from roguebench.llm import parse_agent_decision_full
    from roguebench.runner import (
        format_scratchpad,
        load_checkpoint,
        load_scratchpad_file,
        merge_scratchpad,
        save_checkpoint,
        save_scratchpad_files,
    )

    k, t, n, patch, wiki_ops = parse_agent_decision_full(
        '{"thought":"Entering village","keys":">","scratchpad":{"goals":"Talk to elder","controls":"4/6/8/2 move"}}'
    )
    assert k == ">"
    assert patch == {"goals": "Talk to elder", "controls": "4/6/8/2 move"}
    assert wiki_ops is None

    sp = merge_scratchpad({}, patch, n)
    sp = merge_scratchpad(sp, {"map": "Terinyo at (72,5)"}, None)
    # Untouched sections must be preserved!
    assert sp["goals"] == "Talk to elder"
    assert sp["controls"] == "4/6/8/2 move"
    assert sp["map"] == "Terinyo at (72,5)"
    assert "[controls] 4/6/8/2 move" in format_scratchpad(sp)

    save_scratchpad_files(tmp_path, sp)
    assert load_scratchpad_file(tmp_path) == sp
    assert (tmp_path / "scratchpad.md").exists()

    save_checkpoint(tmp_path, {"step": 42, "scratchpad": sp})
    loaded = load_checkpoint(tmp_path)
    assert loaded["step"] == 42 and loaded["scratchpad"]["map"] == "Terinyo at (72,5)"


def test_parse_agent_decision():
    k, t, n = parse_agent_decision('```json\n{"thought":"Move east","keys":"l","notes":"stairs at (10,5)"}\n```')
    assert k == "l"
    assert t == "Move east"
    assert n == "stairs at (10,5)"

    k2, t2, n2 = parse_agent_decision('Sure! {"thought": "Clear more", "keys": "<SPACE>"}')
    assert k2 == "<SPACE>"
    assert t2 == "Clear more"
    assert n2 is None


def _snap(lines: list[str], cols: int = 80, rows: int = 25) -> ScreenSnapshot:
    padded = lines + [""] * max(0, rows - len(lines))
    return ScreenSnapshot(
        cols=cols, rows=rows, cursor_x=0, cursor_y=0,
        lines=padded[:rows], rich_rows=[], screen_hash="abc123",
    )


def test_adom_hud_parser():
    adom = get_adapter("adom")
    lines = [""] * 23 + [
        "Urist        St:16 Le:11 Wi:14 Dx:15 To:18 Ch: 9 Ap:10 Ma:12 Pe:13 N=",
        "DV/PV: 12/4   H: 32(34)   P: 11(11)   Exp: 2/140       VD:1  Sp:100  M: 87",
    ]
    st = adom.parse_screen(_snap(lines, 80, 25))
    assert st.hp == 32 and st.max_hp == 34
    assert st.xp_level == 2 and st.xp == 140
    assert st.depth == 1 and st.location == "VD:1"
    assert st.game_turns == 87 and st.phase == "playing"


def test_adom_suspend_exits_nested_inventory_before_saving(tmp_path, monkeypatch):
    from unittest.mock import Mock
    from roguebench.games.adom import EXIT_KEY_RE

    assert EXIT_KEY_RE.search("[q] Exit").group(1) == "q"
    assert not EXIT_KEY_RE.search("[a-i] Select item")
    monkeypatch.setattr("time.sleep", lambda _: None)
    term = Mock()
    keys = []
    term.is_alive.side_effect = lambda: len(keys) < 4
    term.snapshot.side_effect = [
        _snap(["[+-] Page down/up -- [a-i] Select item -- [<>] Change menu -- [Zz ] Exit"]),
        _snap(["[<>] Change menu - [Zz ] Exit"]),
        _snap(["DV/PV:4/12    H:35(45)"]),
        _snap(["Do you really want to save? [y/n]"]),
    ]

    def send(key, settle):
        keys.append(key)
        if key == "y":
            saves = tmp_path / "home" / ".adom.data" / "savedg"
            saves.mkdir(parents=True)
            (saves / "Borin.svg").touch()

    term.send_keys.side_effect = send
    assert get_adapter("adom").save_and_quit(term, tmp_path)
    assert keys == ["Z", "Z", "S", "y"]


def test_nethack_hud_parser():
    nh = get_adapter("nethack")
    lines = [""] * 22 + [
        "RogueBot the Stripling   St:18/05 Dx:13 Co:18 In:8 Wi:10 Ch:7  Lawful",
        "Dlvl:2  $:42  HP:15(18) Pw:2(2) AC:5  Xp:2/25 T:140 S:310 Hungry",
    ]
    st = nh.parse_screen(_snap(lines, 80, 24))
    assert st.depth == 2 and st.gold == 42
    assert st.hp == 15 and st.max_hp == 18
    assert st.xp_level == 2 and st.game_turns == 140 and st.score == 310
    assert "Hungry" in st.status_flags


def test_dcss_hud_parser():
    dcss = get_adapter("dcss")
    lines = [
        "                                          RogueBot the Skirmisher",
        "                                          Health: 24/28",
        "                                          Magic:  0/0",
        "                                          XL: 2   Next: 40%",
        "                                          Place: Dungeon:2",
        "                                          Time: 185.4  Gold: 57",
    ]
    st = dcss.parse_screen(_snap(lines, 80, 24))
    assert st.hp == 24 and st.max_hp == 28
    assert st.depth == 2 and st.xp_level == 2 and st.gold == 57 and st.elapsed_game_time == 185.4 and st.game_turns == 0


def test_brogue_hud_parser():
    brogue = get_adapter("brogue")
    lines = [
        "Depth: 3            ...",
        "Health: 85%         ...",
        "Gold: 240           ...",
        "Hungry              ...",
    ]
    st = brogue.parse_screen(_snap(lines, 100, 34))
    assert st.depth == 3 and st.hp == 85 and st.max_hp == 100 and st.gold == 240
    assert "Hungry" in st.status_flags


def test_angband_hud_parser():
    ang = get_adapter("angband")
    lines = [""] * 24
    lines[2] = "LEVEL      2"
    lines[3] = "EXP       45"
    lines[4] = "AU       210"
    lines[6] = "HP     20/24"
    lines[7] = "SP       0/0"
    lines[23] = "Fast                                                                  100'"
    st = ang.parse_screen(_snap(lines, 80, 24))
    assert st.hp == 20 and st.max_hp == 24
    assert st.xp_level == 2 and st.gold == 210 and st.depth == 2


def test_find_hotkeys_adom_title():
    # ADOM 3.3.3 draws the menu letters bold: '--- [P]lay the Game --- [C]redits ---'
    spans = [
        {"t": "                       ---", "fg": "brown"},
        {"t": " P", "fg": "brown", "b": 1},
        {"t": "lay the Game ---", "fg": "brown"},
        {"t": " C", "fg": "brown", "b": 1},
        {"t": "redits --- ", "fg": "brown"},
    ]
    assert find_hotkeys(spans) == [("P", "Play the Game"), ("C", "Credits")]


def test_find_hotkeys_mid_word_and_ignores_map_and_numbers():
    assert find_hotkeys([{"t": "  E"}, {"t": "x", "b": 1}, {"t": "it"}]) == [("x", "Exit")]
    # Monsters on a map and coloured HUD numbers are not hotkeys.
    assert find_hotkeys([{"t": "|...."}, {"t": "d", "fg": "red"}, {"t": "...@..|"}]) == []
    assert find_hotkeys([{"t": "HP:"}, {"t": "15", "fg": "green"}, {"t": "(18) Pw:2(2)"}]) == []
    assert find_hotkeys([{"t": "Health: "}, {"t": "23/28", "fg": "green"}]) == []


def test_observation_lists_hotkeys_from_terminal_output():
    term = PtyTerminal(["true"], cols=80, rows=25)
    term._feed(
        b"\x1b[24;24H\x1b[33m---\x1b[1m P\x1b[0;33mlay the Game ---"
        b"\x1b[1m C\x1b[0;33mredits ---\x1b[0m"
    )
    obs = term.snapshot().to_llm_observation()
    assert "--- Play the Game --- Credits ---" in obs
    assert "MENU HOTKEYS" in obs
    assert "P = Play the Game" in obs and "C = Credits" in obs


def test_every_game_gets_the_same_instructions():
    """The harness is generic: no game may ship its own guide or keybinding list."""
    from roguebench.games import ADAPTERS
    from roguebench.runner import SYSTEM_PROMPT

    prompts = set()
    for adapter in ADAPTERS.values():
        assert not hasattr(adapter, "system_prompt")
        text = SYSTEM_PROMPT.format(name="X", version="Y", cols=adapter.cols, rows=adapter.rows)
        prompts.add(text.replace(str(adapter.cols), "C").replace(str(adapter.rows), "R"))
    assert len(prompts) == 1



def test_broadcast_encodes_each_event_once_for_all_viewers(tmp_path):
    import asyncio
    import json

    from roguebench.runner import RunManager
    from roguebench.storage import Storage

    event = {"type": "step", "run_id": "r1", "screen": {"rows_rich": [[{"t": "│@·#"}]]}}

    async def scenario():
        manager = RunManager(Storage(tmp_path))
        manager.bind_loop(asyncio.get_running_loop())
        a, b = manager.subscribe(), manager.subscribe()
        manager.broadcast(event)
        got_a = await asyncio.wait_for(a.get(), 1)
        got_b = await asyncio.wait_for(b.get(), 1)
        return got_a, got_b

    got_a, got_b = asyncio.run(scenario())
    assert isinstance(got_a, str) and got_a is got_b
    assert json.loads(got_a) == event
    assert "│@·#" in got_a  # sent as UTF-8, not \u escapes, same as send_json


def test_key_proxy_routing(monkeypatch):
    from dataclasses import replace

    from roguebench.backup import r2_configured
    from roguebench.config import MODEL_PRESETS

    monkeypatch.setenv("OPENAI_API_KEY", "real-key-on-server")
    for var in ("ROGUEBENCH_KEY_PROXY_URL", "ROGUEBENCH_KEY_PROXY_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    openai = MODEL_PRESETS["openai"]
    assert openai.effective_base_url() == "https://api.openai.com/v1"
    assert openai.resolve_api_key() == "real-key-on-server"

    monkeypatch.setenv("ROGUEBENCH_KEY_PROXY_URL", "https://keys.example.dev/")
    monkeypatch.setenv("ROGUEBENCH_KEY_PROXY_TOKEN", "proxy-token")
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    # Proxied providers use the proxy URL and its token, and count as available with no key set.
    assert openai.effective_base_url() == "https://keys.example.dev/llm/openai"
    assert openai.resolve_api_key() == "proxy-token"
    assert openai.to_public_dict()["available"] is True
    assert MODEL_PRESETS["anthropic"].effective_base_url() == "https://keys.example.dev/llm/anthropic"
    # A custom endpoint is never sent the proxy token, and neither is a provider the proxy doesn't hold.
    custom = replace(openai, base_url="https://my-own-endpoint.example/v1")
    assert custom.effective_base_url() == "https://my-own-endpoint.example/v1"
    assert custom.resolve_api_key() != "proxy-token"
    hub = MODEL_PRESETS["llm-hub"]
    assert hub.effective_base_url() == hub.base_url and hub.resolve_api_key() != "proxy-token"
    # Backups go through the proxy too, with no Cloudflare credentials on the server.
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    assert r2_configured()


def test_flare_presets_reach_the_model_with_or_without_a_local_server():
    # The presets are built at import, so each setup runs in a fresh interpreter.
    import os
    import subprocess
    import sys
    from pathlib import Path

    code = (
        "from roguebench.config import MODEL_PRESETS as M\n"
        "for k in ('ds41-flash', 'ds41-flash-think'):\n"
        "    s = M[k]\n"
        "    print(s.base_url, s.api_key_env or '-', s.resolve_api_key(), s.to_public_dict()['available'])"
    )
    base = {k: v for k, v in os.environ.items()
            if k not in ("ROGUEBENCH_LLM_URL", "LLMHUB_LITELLM_BASE_URL", "LLMHUB_LITELLM_API_KEY")}

    def presets(**env):
        out = subprocess.run([sys.executable, "-c", code], env={**base, **env}, check=True,
                             cwd=Path(__file__).resolve().parent.parent, capture_output=True, text=True)
        return [line.split() for line in out.stdout.splitlines()]

    hub = "https://llm-hub.stonecat-avior.ts.net/v1"
    assert presets(LLMHUB_LITELLM_API_KEY="hub-key") == [[hub, "LLMHUB_LITELLM_API_KEY", "hub-key", "True"]] * 2
    assert presets() == [[hub, "LLMHUB_LITELLM_API_KEY", "not-needed", "False"]] * 2
    local = "http://127.0.0.1:8000/v1"
    assert presets(ROGUEBENCH_LLM_URL=local, LLMHUB_LITELLM_API_KEY="hub-key") == [[local, "-", "not-needed", "True"]] * 2


def test_provider_request_settings_and_claude_declines():
    import dataclasses

    from roguebench.config import MODEL_PRESETS
    from roguebench.llm import LLMClient

    class Reply:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    def payload_for(key, thinking, reply, model=None):
        spec = MODEL_PRESETS[key]
        if model:
            spec = dataclasses.replace(spec, model=model)
        client = LLMClient(spec)
        sent = {}

        def post(url, headers, json):
            sent.update(json)
            return Reply(reply)

        client.client.post = post
        decision = client.complete("system", [{"role": "user", "content": "screen"}], enable_thinking=thinking)
        client.close()
        return sent, decision

    chat = {"choices": [{"message": {"content": '{"keys": "P"}'}}], "usage": {}}
    sent, _ = payload_for("openai", False, chat)
    assert "max_tokens" not in sent and "temperature" not in sent
    assert sent["max_completion_tokens"] == 1024 and sent["reasoning_effort"] == "low"
    # Each OpenAI generation has its own lowest reasoning setting
    for model, least in (("gpt-5", "minimal"), ("gpt-5-mini", "minimal"), ("gpt-5.5", "none"), ("gpt-5.4-mini", "none"), ("o3", "low")):
        sent, _ = payload_for("openai", False, chat, model=model)
        assert sent["reasoning_effort"] == least and "temperature" not in sent, model
    sent, _ = payload_for("openai", False, chat, model="gpt-4.1")
    assert "max_completion_tokens" in sent and sent["temperature"] == 0.5 and "reasoning_effort" not in sent
    sent, _ = payload_for("openrouter", False, chat)
    assert sent["max_tokens"] == 1024 and sent["temperature"] == 0.5

    message = {"content": [{"type": "text", "text": '{"keys": "P"}'}], "stop_reason": "end_turn", "usage": {}}
    sent, _ = payload_for("anthropic", False, message)
    assert sent["thinking"] == {"type": "between_tools"} and sent["output_config"] == {"effort": "low"}
    assert "temperature" not in sent
    sent, _ = payload_for("anthropic", True, message)
    assert sent["thinking"] == {"type": "adaptive"}
    sent, _ = payload_for("anthropic", False, message, model="claude-opus-5-5")
    assert "thinking" not in sent

    declined = {"content": [], "stop_reason": "refusal", "usage": {},
                "stop_details": {"type": "refusal", "category": "reasoning_extraction"}}
    _, decision = payload_for("anthropic", False, declined)
    assert "Claude declined this step: reasoning_extraction" in decision.reasoning


def test_model_calls_wait_out_temporary_failures():
    import threading
    import time

    import httpx
    import pytest

    from roguebench.config import MODEL_PRESETS
    from roguebench.llm import LLMClient

    ok = {"choices": [{"message": {"content": '{"keys": "P"}'}}], "usage": {}}

    class Reply:
        def __init__(self, status, body=None, headers=None):
            self.status_code = status
            self.body = body or {"error": {"message": "Bad Gateway"}}
            self.headers = headers or {}
            self.text = ""
            self.reason_phrase = ""

        def json(self):
            return self.body

    def client_with(replies, base=0.001, budget=5.0):
        c = LLMClient(MODEL_PRESETS["openrouter"])
        c.retry_base_s, c.retry_budget_s = base, budget
        calls = []

        def post(url, headers, json):
            calls.append(1)
            r = replies.pop(0) if len(replies) > 1 else replies[0]
            if isinstance(r, Exception):
                raise r
            return r

        c.client.post = post
        return c, calls

    def ask(c):
        return c.complete("system", [{"role": "user", "content": "screen"}], enable_thinking=False)

    # A gateway blip and a dropped connection are waited out
    c, calls = client_with([Reply(502), httpx.ConnectError("refused"), Reply(503), Reply(200, ok)])
    assert ask(c).keys == "P" and len(calls) == 4

    # Retry-After is honoured (capped, at least 1 s): here it is the only wait
    c, calls = client_with([Reply(429, headers={"retry-after": "1"}), Reply(200, ok)], base=10)
    t = time.monotonic()
    assert ask(c).keys == "P" and 0.9 < time.monotonic() - t < 3

    # Errors that waiting can't fix fail at once
    for status in (400, 401, 402, 404, 412):
        c, calls = client_with([Reply(status)])
        with pytest.raises(RuntimeError, match=f"HTTP {status}"):
            ask(c)
        assert len(calls) == 1

    # A server that stays down is given up on once the budget is spent
    c, calls = client_with([Reply(502)], base=0.01, budget=0.2)
    with pytest.raises(RuntimeError, match=r"HTTP 502 .*gave up after \d+ tries"):
        ask(c)
    assert len(calls) > 2

    # Stopping the run abandons a model call that is still thinking, so the game can be saved
    c, calls = client_with([Reply(200, ok)])
    slow_post = c.client.post

    def thinking(url, headers, json):
        time.sleep(5)
        return slow_post(url, headers, json)

    c.client.post = thinking
    threading.Timer(0.2, c.close).start()
    t = time.monotonic()
    with pytest.raises(httpx.ReadError, match="abandoned"):
        ask(c)
    assert time.monotonic() - t < 1.5

    # Stopping the run ends a long wait straight away
    c, calls = client_with([Reply(502)], base=60, budget=600)
    threading.Timer(0.1, c.close).start()
    t = time.monotonic()
    with pytest.raises(RuntimeError, match="HTTP 502"):
        ask(c)
    assert time.monotonic() - t < 2


def test_prompt_caching_per_provider(tmp_path):
    import dataclasses
    import sqlite3

    from roguebench.config import MODEL_PRESETS
    from roguebench.llm import LLMClient
    from roguebench.storage import SCHEMA_SQL, Storage

    class Reply:
        status_code = 200

        def __init__(self, body):
            self.body = body

        def json(self):
            return self.body

    history = [
        {"role": "user", "content": "Step 1 | started"},
        {"role": "assistant", "content": '{"thought":"go","keys":"P"}'},
    ]
    screen = {"role": "user", "content": "SCREEN"}
    openai_reply = {
        "choices": [{"message": {"content": '{"keys": "P"}'}}],
        "usage": {"prompt_tokens": 5000, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 4096}},
    }
    claude_reply = {
        "content": [{"type": "text", "text": '{"keys": "P"}'}],
        "usage": {"input_tokens": 40, "cache_read_input_tokens": 4000, "cache_creation_input_tokens": 300, "output_tokens": 9},
    }

    def send(key, messages, reply, model=None, cache_key="run-1"):
        spec = MODEL_PRESETS[key]
        if model:
            spec = dataclasses.replace(spec, model=model)
        client = LLMClient(spec)
        client.cache_key = cache_key
        sent = {}

        def post(url, headers, json):
            sent.update(json)
            return Reply(reply)

        client.client.post = post
        decision = client.complete("system", messages, enable_thinking=False)
        return sent, decision, client

    # Claude: cache points on the system prompt and the end of the history, not the new screen
    sent, decision, client = send("anthropic", [*history, screen], claude_reply)
    assert sent["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert sent["messages"][-2]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert sent["messages"][-1]["content"] == "SCREEN"
    assert sent["messages"][0]["content"] == "Step 1 | started"
    # The prompt size counts cached tokens too, so compaction still triggers
    assert decision.prompt_tokens == 4340
    assert (client.cache_read_tokens, client.cache_write_tokens) == (4000, 300)
    # The caller's history is left as it was
    assert history[1]["content"] == '{"thought":"go","keys":"P"}'
    # A first step has no history to mark
    sent, _, _ = send("anthropic", [screen], claude_reply)
    assert sent["messages"] == [{"role": "user", "content": "SCREEN"}]

    # OpenAI before gpt-5.6 caches on its own; a per-run key keeps a run on the same cache
    sent, decision, client = send("openai", [*history, screen], openai_reply, model="gpt-5.5")
    assert sent["prompt_cache_key"] == "run-1"
    assert "cache_control" not in str(sent) and "prompt_cache" not in str(sent["messages"])
    assert "prompt_cache_options" not in sent
    assert decision.prompt_tokens == 5000 and client.cache_read_tokens == 4096

    # gpt-5.6 and later: explicit marks on the system prompt, the end of the history, and where
    # the previous step's history ended (OpenAI only checks marked points), never the screen
    longer = [*history, {"role": "user", "content": "Step 2 | moved"}, {"role": "assistant", "content": '{"keys":"l"}'}]
    for model in ("gpt-6.2-sol", "gpt-5.6-terra"):
        sent, _, _ = send("openai", [*longer, screen], openai_reply, model=model)
        mark = {"mode": "explicit"}
        msgs = sent["messages"]
        assert sent["prompt_cache_options"] == {"mode": "explicit"}
        assert msgs[0]["role"] == "system" and msgs[0]["content"][0]["prompt_cache_breakpoint"] == mark
        assert msgs[-2]["content"][-1]["prompt_cache_breakpoint"] == mark  # this step's history
        assert msgs[-4]["content"][-1]["prompt_cache_breakpoint"] == mark  # the last step's
        assert msgs[-1]["content"] == "SCREEN" and msgs[1]["content"] == "Step 1 | started"

    # A newer model that rejects the lowest reasoning setting: retry with the lowest it lists
    spec = dataclasses.replace(MODEL_PRESETS["openai"], model="gpt-7-nova")
    client = LLMClient(spec)
    efforts = []

    class Bad(Reply):
        status_code = 400
        text = ""
        reason_phrase = ""
        headers = {}

    def post(url, headers, json):
        efforts.append(json["reasoning_effort"])
        if json["reasoning_effort"] == "low":
            return Bad({"error": {"message": "Unsupported value: 'reasoning_effort' does not support 'low' with this model. Supported values are: 'medium', 'high'."}})
        return Reply(openai_reply)

    client.client.post = post
    assert client.complete("system", [screen], enable_thinking=False).keys == "P"
    assert client.complete("system", [screen], enable_thinking=False).keys == "P"
    assert efforts == ["low", "medium", "medium"]  # remembered after the first refusal

    # Claude through OpenRouter needs the marks; other OpenRouter models don't get them
    sent, _, _ = send("openrouter", [*history, screen], openai_reply, model="anthropic/claude-sonnet-5.5")
    assert sent["messages"][0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert sent["messages"][-2]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert sent["messages"][-1]["content"] == "SCREEN"
    for key in ("openrouter", "gemini", "ds41-flash"):
        sent, _, client = send(key, [*history, screen], {**openai_reply, "usage": {"prompt_tokens": 10, "prompt_cache_hit_tokens": 7}})
        assert "cache_control" not in str(sent) and "prompt_cache_key" not in sent
        assert client.cache_read_tokens == 7  # DeepSeek's own name for it

    # The run record gains the cache totals, also on a database made before they existed
    db = tmp_path / "old" / "roguebench.db"
    db.parent.mkdir()
    before = "\n".join(line for line in SCHEMA_SQL.splitlines() if "cache_" not in line)
    with sqlite3.connect(db) as conn:
        conn.executescript(before)
        assert "cache_read_tokens" not in {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    Storage(tmp_path / "old")
    with sqlite3.connect(db) as conn:
        cols = {row[1] for row in conn.execute("PRAGMA table_info(runs)")}
    assert {"cache_read_tokens", "cache_write_tokens"} <= cols


def test_agent_wiki_unbounded_and_safe(tmp_path):
    from roguebench.llm import parse_agent_decision_full
    from roguebench.wiki import AgentWiki, normalize_page_name

    # Traversal segments are stripped safely inside wiki/
    assert normalize_page_name("../../etc/passwd") == "etc/passwd.md"
    assert normalize_page_name("places/terinyo.md") == "places/terinyo.md"
    assert normalize_page_name("   /.. / ") is None

    wiki = AgentWiki(tmp_path)
    huge_body = "# Deep Lore\n" + ("entry line with details\n" * 2500)  # >50 KB, unbounded
    res = wiki.apply_ops(
        {
            "write": {
                "index": "# Map\nSee [[places/terinyo]] and [[lore]]",
                "places/terinyo": "# Terinyo\nElder is north.",
                "lore": huge_body,
            },
            "append": {"places/terinyo": "- Shop is west."},
            "read": ["places/terinyo", "does-not-exist"],
        }
    )
    assert set(res["written"]) == {"index", "places/terinyo", "lore"}
    assert res["appended"] == ["places/terinyo"]
    assert "Shop is west." in res["opened"]["places/terinyo"]
    assert res["missing"] == ["does-not-exist"]

    # Verify unbounded storage (exact byte length preserved)
    lore = wiki.read_page("lore")
    assert lore is not None and lore[1] == huge_body

    # Prompt context shows catalog, auto-pins [[index]], and shows opened pages
    ctx = wiki.build_prompt_context(res["opened"], res["missing"])
    assert "YOUR WIKI CATALOG:" in ctx
    assert "WIKI PAGE [[index]]:" in ctx
    assert "WIKI PAGE [[places/terinyo]]:" in ctx
    assert "WIKI READ NOT FOUND: does-not-exist" in ctx

    # Delete works
    dres = wiki.apply_ops({"delete": ["lore"]})
    assert dres["deleted"] == ["lore"]
    assert wiki.read_page("lore") is None

    # Decision parser supports wiki-only turn (keys == "")
    k, thought, _, _, wops = parse_agent_decision_full(
        '{"thought":"Consult village notes","keys":"","wiki":{"read":["places/terinyo"]}}'
    )
    assert k == ""
    assert thought == "Consult village notes"
    assert wops == {"read": ["places/terinyo"]}


def test_auto_compaction_and_wiki_consolidation(tmp_path):
    import json

    from roguebench.runner import compact_history
    from roguebench.wiki import AgentWiki

    class _FakeLLM:
        def __init__(self, fail: bool = False):
            self.fail = fail

        def complete_raw(self, system_prompt, messages, enable_thinking=False, max_tokens=2048):
            if self.fail:
                raise RuntimeError("transient provider timeout")
            return (
                json.dumps(
                    {
                        "summary": "Explored town, learned movement keys, heading to first cave.",
                        "wiki": {
                            "write": {"index": "# Index\n- [[controls]]\n- [[places/cave]]"},
                            "append": {"controls": "- Arrow keys move\n- '>' descends stairs"},
                        },
                    }
                ),
                420,
                110,
            )

    wiki = AgentWiki(tmp_path)
    history = []
    for i in range(1, 13):
        history.append({"role": "user", "content": f"Step {i} | moved east"})
        history.append({"role": "assistant", "content": json.dumps({"thought": f"step {i}", "keys": "l"})})

    recent, summary, info = compact_history(
        llm=_FakeLLM(),
        wiki=wiki,
        history=history,
        compacted_summary="",
        keep_recent=4,
        run_dir=tmp_path,
        step=12,
    )
    assert info["compacted"] is True and info["fallback"] is False
    assert info["turns_compacted"] == 8
    assert len(recent) == 8  # 4 most recent turns kept verbatim
    assert "heading to first cave" in summary
    assert wiki.read_page("index") is not None
    assert "'>' descends stairs" in wiki.read_page("controls")[1]
    assert (tmp_path / "compaction_log.jsonl").exists()

    # Fallback must never crash a run when LLM fails
    recent2, summary2, info2 = compact_history(
        llm=_FakeLLM(fail=True),
        wiki=wiki,
        history=history,
        compacted_summary=summary,
        keep_recent=4,
        run_dir=tmp_path,
        step=24,
    )
    assert info2["compacted"] is True and info2["fallback"] is True
    assert len(recent2) == 8
    assert "heading to first cave" in summary2


def test_backup_includes_wiki_and_compaction_log(tmp_path):
    import tarfile

    from roguebench.backup import build_backup_archive
    from roguebench.storage import Storage
    from roguebench.wiki import AgentWiki

    storage = Storage(tmp_path / "data")
    rid = "adom-test-wiki"
    rdir = storage.run_dir(rid)
    wiki = AgentWiki(rdir)
    wiki.write_page("places/terinyo", "# Terinyo\nSafe town.")
    (rdir / "compaction_log.jsonl").write_text('{"step":24}\n', encoding="utf-8")

    archive = tmp_path / "backup.tar.gz"
    build_backup_archive(storage, archive)
    with tarfile.open(archive, "r:gz") as tf:
        names = set(tf.getnames())
    assert f"runs/{rid}/wiki/places/terinyo.md" in names
    assert f"runs/{rid}/compaction_log.jsonl" in names


def test_wiki_ops_normalizes_object_and_list_shapes():
    from roguebench.llm import _extract_wiki_ops

    # Single-record {page, content} shape -> {controls: ...}
    ops1 = _extract_wiki_ops({"wiki": {"write": {"page": "controls", "content": "Arrows move"}}})
    assert ops1 == {"write": {"controls": "Arrows move"}}

    # List of {page, content} records
    ops2 = _extract_wiki_ops(
        {"wiki": {"append": [{"title": "journal", "text": "Day 1"}, {"name": "places/town", "body": "Safe"}]}}
    )
    assert ops2 == {"append": {"journal": "Day 1", "places/town": "Safe"}}

    # Literal placeholder key remapped to index
    ops3 = _extract_wiki_ops({"wiki": {"write": {"page_name": "# Index"}}})
    assert ops3 == {"write": {"index": "# Index"}}


def test_thinking_truncation_recovery():
    from roguebench.config import MODEL_PRESETS
    from roguebench.llm import LLMClient

    calls = []

    class _MockClient(LLMClient):
        def _call_openai_compat(self, system_prompt, messages, thinking, max_tokens):
            calls.append((thinking, max_tokens))
            if thinking:
                # Simulate thinking exhausting max_tokens and returning empty content
                return "", "Thinking deeply about moving west to (70,7)...", 500, 6144
            return '{"thought":"Moving west","keys":"<LEFT>"}', "", 600, 30

    client = _MockClient(MODEL_PRESETS["llm-hub-think"])
    try:
        dec = client.complete("sys", [{"role": "user", "content": "obs"}], enable_thinking=True)
    finally:
        client.close()

    assert calls == [(True, 6144), (False, 768)]
    assert dec.keys == "<LEFT>"
    assert dec.thought == "Moving west"
    assert dec.prompt_tokens == 1100
    assert dec.completion_tokens == 6174


def test_local_cursor_grid_in_observation():
    lines = [""] * 25
    lines[6] = " " * 70 + "^^^.^"
    lines[7] = " " * 70 + "..@.."
    lines[8] = " " * 70 + "o.~^^"
    snap = ScreenSnapshot(
        cols=80, rows=25, cursor_x=72, cursor_y=7,
        lines=lines, rich_rows=[], screen_hash="h",
    )
    obs = snap.to_llm_observation()
    assert "LOCAL VIEW AROUND CURSOR (72,7):" in obs
    assert "70 71 72 73 74" in obs
    assert "r07|" in obs and "@" in obs


def test_render_screen_png_vga():
    import base64
    import io
    from PIL import Image

    from roguebench.llm import VGA_FONT_PATH, render_screen_png_b64

    assert VGA_FONT_PATH.is_file()
    rich = [[{"t": " " * 80}] for _ in range(25)]
    rich[7] = [{"t": " " * 72}, {"t": "@", "fg": "yellow", "b": 1}, {"t": " " * 7}]
    snap = ScreenSnapshot(
        cols=80, rows=25, cursor_x=72, cursor_y=7,
        lines=[" " * 80] * 25, rich_rows=rich, screen_hash="vga",
    )
    raw = base64.b64decode(render_screen_png_b64(snap))
    img = Image.open(io.BytesIO(raw))
    assert img.size == (80 * 9 + 16, 25 * 16 + 16)
    # Cursor underline pixel at (72, 7) must be bright yellow
    assert img.getpixel((8 + 72 * 9 + 4, 8 + 7 * 16 + 15)) == (255, 255, 85)


def test_screen_diff_and_index_pin_cap_and_500k_defaults(tmp_path):
    from roguebench.config import RunConfig
    from roguebench.runner import _summarize_screen_diff
    from roguebench.wiki import MAX_PINNED_INDEX_CHARS, AgentWiki

    cfg = RunConfig(game="adom")
    assert cfg.compact_every_turns == 0
    assert cfg.compact_token_threshold == 500_000
    assert cfg.compact_keep_recent == 32

    s1 = ScreenSnapshot(
        cols=80, rows=25, cursor_x=74, cursor_y=4,
        lines=["", ""] + [""] * 23, rich_rows=[], screen_hash="h1",
    )
    s2 = ScreenSnapshot(
        cols=80, rows=25, cursor_x=74, cursor_y=4,
        lines=["You don't see anything specific to handle."] + [""] * 24, rich_rows=[], screen_hash="h2",
    )
    diff = _summarize_screen_diff(s1, s2)
    assert "cursor stayed (74,4)" in diff
    assert "You don't see anything specific to handle." in diff

    # Unbounded index.md on disk, soft-capped in auto-pin, full on explicit read
    wiki = AgentWiki(tmp_path)
    big_index = "# Big Index\n" + ("bullet item\n" * 600)
    assert len(big_index) > MAX_PINNED_INDEX_CHARS
    wiki.write_page("index", big_index)
    pinned = wiki.build_prompt_context()
    assert "truncated in auto-pin" in pinned
    assert len(pinned) < len(big_index)
    full_opened = wiki.build_prompt_context(opened_pages={"index": big_index})
    assert "truncated in auto-pin" not in full_opened
    assert big_index in full_opened

    # Double-escaped JSON newlines are normalized while preserving backtick code spans
    wiki.write_page("escaped", r"# Title\n- [[controls]]\n- literal `\n` kept")
    page = wiki.read_page("escaped")
    assert page is not None
    assert page[1] == "# Title\n- [[controls]]\n- literal `\\n` kept"


def test_agent_model_persistent_wiki_postmortem_and_backup(tmp_path):
    import json
    import tarfile

    from roguebench.backup import build_backup_archive
    from roguebench.config import RunConfig
    from roguebench.games import GameStats
    from roguebench.runner import RunManager, reflect_on_life
    from roguebench.storage import Storage
    from roguebench.wiki import AgentWiki

    storage = Storage(tmp_path / "data")
    mgr = RunManager(storage)
    cfg = RunConfig(game="adom", model_preset="llm-hub", agent_name="DwarfScholar", auto_next_life=True, max_lives=5)
    agent = mgr.create_agent(cfg)
    aid = agent["id"]
    assert agent["name"] == "DwarfScholar"
    assert agent["auto_next_life"] == 1
    assert agent["max_lives"] == 5

    # Life 1 & Life 2 share the exact same Agent wiki directory
    assert storage.next_attempt_num(aid) == 1
    storage.create_run({
        "id": "adom-life-1", "agent_id": aid, "attempt_num": 1,
        "game": "adom", "game_version": "3.3.3", "model_preset": "llm-hub",
        "model_name": "DeepSeek-V4.1-Flash", "provider": "flare",
        "status": "dead", "steps": 80, "max_steps": 250,
        "normalized_score": 12.5, "max_depth": 1, "xp_level": 2,
        "cause_of_death": "killed by a kobold",
    })
    assert storage.next_attempt_num(aid) == 2
    storage.create_run({
        "id": "adom-life-2", "agent_id": aid, "attempt_num": 2,
        "game": "adom", "game_version": "3.3.3", "model_preset": "llm-hub",
        "model_name": "DeepSeek-V4.1-Flash", "provider": "flare",
        "status": "dead", "steps": 140, "max_steps": 250,
        "normalized_score": 34.0, "max_depth": 3, "xp_level": 4,
    })

    wdir1 = storage.wiki_base_dir("adom-life-1")
    wdir2 = storage.wiki_base_dir("adom-life-2")
    assert wdir1 == wdir2 == storage.agent_dir(aid)

    wiki = AgentWiki(wdir1)
    wiki.write_page("index", "# DwarfScholar Wiki\n- [[lessons]]")

    class _FakeLLM:
        def complete_raw(self, system_prompt, messages, enable_thinking=False, max_tokens=2048):
            return (
                json.dumps({
                    "thought": "Kobolds hit hard at level 1; heal before engaging.",
                    "wiki": {"append": {"lessons": "- Life #1: don't fight kobolds at low HP"}},
                }),
                300,
                80,
            )

    refl = reflect_on_life(
        llm=_FakeLLM(),
        wiki=wiki,
        final_stats=GameStats(depth=1, xp_level=2, score=150, alive=False, cause_of_death="killed by a kobold"),
        final_status="dead",
        attempt_num=1,
        step=80,
        final_snap=None,
    )
    assert refl["ok"] is True
    assert "lessons" in refl["wiki"]["appended"]
    assert "don't fight kobolds" in wiki.read_page("lessons")[1]

    # Enriched agent reports progression across lives + wiki page count
    loaded = storage.get_agent(aid)
    assert loaded["lives"] == 2
    assert loaded["attempt1_score"] == 12.5
    assert loaded["best_score"] == 34.0
    assert loaded["best_depth"] == 3
    assert loaded["wiki_pages"] == 2
    assert [p["attempt_num"] for p in loaded["progression"]] == [1, 2]

    # R2 backup archive includes persistent Agent wiki pages
    archive = tmp_path / "backup.tar.gz"
    build_backup_archive(storage, archive)
    with tarfile.open(archive, "r:gz") as tf:
        names = set(tf.getnames())
    assert f"agents/{aid}/wiki/index.md" in names
    assert f"agents/{aid}/wiki/lessons.md" in names

    # Deleting agent cleans up its runs and directory
    assert storage.delete_agent(aid) is True
    assert storage.get_agent(aid) is None
    assert storage.get_run("adom-life-1") is None
