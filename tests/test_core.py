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

    k, t, n, patch = parse_agent_decision_full(
        '{"thought":"Entering village","keys":">","scratchpad":{"goals":"Talk to elder","controls":"4/6/8/2 move"}}'
    )
    assert k == ">"
    assert patch == {"goals": "Talk to elder", "controls": "4/6/8/2 move"}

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
    assert st.depth == 2 and st.xp_level == 2 and st.gold == 57 and st.game_turns == 185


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
