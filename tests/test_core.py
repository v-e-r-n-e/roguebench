"""Core unit tests for RogueBench key encoding, LLM parsing, HUD parsers, and leaderboard."""

from roguebench.games import get_adapter
from roguebench.llm import parse_agent_decision
from roguebench.pty_term import ScreenSnapshot, encode_keys


def test_encode_keys():
    assert encode_keys("h") == [b"h"]
    assert encode_keys("<ENTER>") == [b"\r"]
    assert encode_keys("<SPACE>g<CTRL-D>") == [b" ", b"g", b"\x04"]
    assert encode_keys("<UP><ESC>") == [b"\x1b[A", b"\x1b"]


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
