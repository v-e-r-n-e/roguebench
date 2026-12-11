"""Benchmark invariants. No model credentials or installed games needed."""
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from roguebench.benchmark import interval, run_suite
from roguebench.config import RunConfig
from roguebench.games import ADAPTERS, GameStats, get_adapter
from roguebench.llm import LLMClient
from roguebench.pty_term import PtyTerminal, ScreenSnapshot, encode_keys
from roguebench.runner import RunManager
from roguebench.storage import Storage


def screen(*lines):
    return ScreenSnapshot(100, 34, 0, 0, [""] * (34 - len(lines)) + list(lines), [], "fixed")


def test_same_text_different_selection():
    term = PtyTerminal(["true"], cols=30, rows=5)
    term._feed(b"One  Two\r")
    a = term.snapshot()
    term._feed(b"\x1b[7mOne\x1b[0m\r")
    b = term.snapshot()
    assert a.lines == b.lines and a.screen_hash != b.screen_hash


@pytest.mark.parametrize("game,hud", [
    # HUD excerpts from live PTY sessions on Brogue CE 1.16 and Angband 4.2.5.
    ("brogue", screen("@: You (lit)", "       Health", "  -- Depth: 1 --")),
    ("angband", screen("LEVEL      1", "AU       143", "HP   20/  20", "Town")),
    ("adom", screen("H: 20(20) Exp: 1/0 DrCh Sp:100")),
    ("nethack", screen("Dlvl:1 HP:20(20) Xp:1/0 T:1 S:25")),
    ("dcss", screen("Health: 20/20 XL: 1 Place: Dungeon:1", "Turn: 1")),
])
def test_polling_and_waiting_are_not_progress(game, hud):
    adapter = get_adapter(game)
    s = adapter.parse_screen(hud)
    assert s.phase == "playing"
    initial = s.to_dict()
    for _ in range(600):
        s = adapter.parse_screen(hud, s)
    assert s.to_dict() == initial
    s.game_turns = s.gold = s.score = 100000
    assert adapter.normalized_score(s) == 0


def test_positive_evidence_for_victories(tmp_path):
    d = get_adapter("dcss")
    start = d.parse_screen(screen("Health: 20/20 XL: 1 Gold: 0 Place: Dungeon:1", "Turn: 7"))
    advanced = d.parse_screen(screen("Health: 20/20 XL: 5 Gold: 300 Place: Dungeon:4"), start)
    assert advanced.score > start.score and advanced.game_turns == 7
    left = d.parse_screen(screen("You have escaped!"), advanced)
    assert left.phase == "left" and not left.won and not left.alive
    assert 0 < d.normalized_score(left) < d.normalized_score(advanced)
    (tmp_path / "morgue").mkdir()
    file = tmp_path / "morgue/morgue-RogueBot.txt"
    file.write_text("Got out of the dungeon alive")
    assert not d.parse_postmortem(tmp_path, left).won
    file.write_text("Escaped with the Orb!")
    assert d.normalized_score(d.parse_postmortem(tmp_path, left)) == 100
    nh = get_adapter("nethack")
    assert not nh.parse_screen(screen("You ascend the stairs.")).won
    assert nh.parse_screen(screen("You ascend to the status of Demigoddess...")).won
    assert get_adapter("angband").parse_screen(screen("***WINNER***", "HP    2/  20")).won
    brogue = get_adapter("brogue")
    assert not brogue.parse_screen(screen("Escaped the Dungeons of Doom!")).won
    assert brogue.parse_screen(screen("Congratulations; you have escaped from the Dungeons of Doom!")).won
    (tmp_path / "BrogueRunHistory.txt").write_text("42\t1\tDied\trat\t30\t12\t0\t3\t76\n")
    death = brogue.parse_postmortem(tmp_path, GameStats())
    assert (death.phase, death.game_turns, death.depth) == ("dead", 76, 3)
    adom = get_adapter("adom")
    first = adom.parse_screen(screen("H: 10(10) Exp: 1/0 VD:1 Sp:100 M: 4"))
    later = adom.parse_screen(screen("H: 10(10) Exp: 2/42 VD:2 Sp:100 M: 5"), first)
    assert later.score > first.score
    assert adom.parse_screen(screen("High score list"), later).alive


def test_locked_actions_are_atomic_and_no_recovery_call():
    client = LLMClient(RunConfig(game="adom").resolve_model())
    try:
        with patch.object(client, "_call_openai_compat") as call:
            def reply(content):
                call.reset_mock()
                call.return_value = content, "", 1, 1
                action = client.complete("", [], enable_thinking=True)
                assert call.call_count == 1
                return action.keys
            assert len(encode_keys(reply(json.dumps({"keys": "<RIGHT>" * 4})))) == 4
            client.locked = True
            assert reply(json.dumps({"keys": "<CTRL-X>" * 3})) == "<CTRL-X>" * 3
            for invalid in ("", "oops", '{"keys":123}', '{"keys":"<BAD>"}', '{"keys":"1234"}',
                            '{"keys":"<RIGHT><RIGHT><RIGHT><RIGHT>"}'):
                assert reply(invalid) == ""
    finally:
        client.close()


@pytest.fixture
def manager(tmp_path, monkeypatch):
    class StaticTerminal:
        keys_sent = 0
        def __init__(self, **kwargs):
            self.hud = screen("Depth: 1", "HP   20/  20", "Town")
        def start(self): pass
        def close(self): pass
        def drain(self, **kwargs): pass
        def is_alive(self): return True
        def snapshot(self): return self.hud
        def send_keys(self, keys): self.keys_sent += len(encode_keys(keys))

    for game in ("brogue", "angband"):
        monkeypatch.setattr(ADAPTERS[game], "find_binary", lambda: Path(__file__))
    monkeypatch.setattr("roguebench.runner.PtyTerminal", StaticTerminal)
    monkeypatch.setattr("roguebench.runner.time.sleep", lambda delay: None)
    return RunManager(Storage(tmp_path))


def test_official_suites_and_paired_trials(manager):
    db = manager.storage
    for status in ["completed", "running", "error", "suspended", "stopped", "won"]:
        db.create_run(dict(id=status, game="brogue", game_version="1", model_preset="x", provider="x",
                           model_name="idle", steps=30, status=status, normalized_score=99))
    assert db.get_leaderboard()["entries"] == []
    config = RunConfig(game="brogue", seed=42, max_steps=2)
    games = ["brogue", "angband"]
    first = run_suite(manager, games, config, trials=2, baseline="idle")
    assert first["composite_score"] == 0 and first["ci95"] == (0, 0)
    assert [r["seed"] for r in first["trials"]] == [None, 42, None, 43]
    assert all(r["requests"] == r["keystrokes"] == 0 for r in first["trials"])
    rid = first["trials"][0]["id"]
    assert not manager.send_manual_keys(rid, "a")
    assert not manager.pause_run(rid, True)
    assert not manager.suspend_run(rid)
    assert not db.delete_run(rid)
    with pytest.raises(RuntimeError):
        manager.resume_run(rid, extra_steps=50)
    with pytest.raises(RuntimeError):
        manager.start_agent_life(db.get_run(rid)["agent_id"])
    with pytest.raises(ValueError):
        db.seal_suite(first["id"], [])
    run_suite(manager, games, config, trials=2, baseline="scripted")
    run_suite(manager, games, config, trials=1, baseline="idle")
    config.max_steps = 1
    run_suite(manager, games, config, trials=2, baseline="idle")
    lb = db.get_leaderboard()
    assert len(lb["entries"]) == 3
    assert [d["game"] for d in lb["paired"]] == ["brogue"]
    assert lb["unranked"][0]["state"] == "pilot"
    assert interval((1,)) is None


def test_continual_learning_and_failures(manager):
    cfg = RunConfig(game="brogue", seed=42, max_steps=1)
    with patch.object(LLMClient, "_call_openai_compat", return_value=('{"keys":"z"}', "", 4, 2)):
        result = run_suite(manager, ["brogue"], cfg, trials=2, training_lives=1, rates=(1, 2))
    assert result["estimated_usd"] == pytest.approx(32 / 1_000_000)
    assert result["total_runs"] == 2 and result["state"] == "ranked"
    assert [r["seed"] for r in result["trials"]] == [44, 42, 45, 43]
    a, b, c, d = [manager.storage.get_run(r["id"])["agent_id"] for r in result["trials"]]
    assert a == b and c == d and b != c
    with patch.object(LLMClient, "_call_openai_compat", side_effect=RuntimeError("API error")):
        failed = run_suite(manager, ["brogue"], cfg, trials=2, training_lives=1)
    assert failed["failure_rate"] == 1 and failed["composite_score"] is None
    assert len(manager.storage.get_leaderboard()["entries"]) == 1
    with pytest.raises(ValueError):
        manager.start_run(RunConfig(game="brogue", model_preset="fireworks", vision=True))


def test_protocol_ranks_and_export_with_failure(manager, tmp_path):
    cfg = RunConfig(game="brogue", seed=11, max_steps=1)
    with patch("roguebench.runner.PtyTerminal.snapshot", return_value=screen("Depth: 5")):
        high = run_suite(manager, ["brogue"], cfg, trials=2, baseline="scripted")
    run_suite(manager, ["brogue"], cfg, trials=2, baseline="idle")
    with patch("roguebench.runner.PtyTerminal.is_alive", return_value=False), \
            patch("roguebench.runner.PtyTerminal.returncode", return_value=1, create=True):
        failed = run_suite(manager, ["brogue"], cfg, trials=2, baseline="random")
    assert all(r["status"] == "error" for r in failed["trials"])
    output = manager.storage.export_static_bundle(tmp_path / "export")
    report = json.loads((output / "leaderboard.json").read_text())
    assert report["entries"][0]["id"] == high["id"]
    assert [r["rank_within_protocol"] for r in report["entries"]] == [1, 2]
    assert report["paired"][0]["mean_a_minus_b"] == 20
    assert report["paired"][0]["ci95"] == [20, 20]
    assert report["unranked"][0]["failure_rate"] == 1


def test_invalid_decision_consumes_budget_without_input(manager):
    cfg = RunConfig(game="brogue", seed=42, max_steps=3)
    with patch.object(LLMClient, "_call_openai_compat", return_value=("invalid", "", 4, 2)):
        result = run_suite(manager, ["brogue"], cfg, trials=1)
    trial = result["trials"][0]
    assert trial["steps"] == trial["invalid_actions"] == 3
    assert trial["keystrokes"] == 0
    assert trial["normalized_score"] == 0


@pytest.mark.parametrize("mode,scale,size", [
    ("text", 1, None),
    ("image", 0.5, (368, 208)),
    ("image", 0.75, (552, 312)),
    ("image", 1.0, (736, 416)),
    ("hybrid", 1.5, (1104, 624)),
    ("image", 2, (1472, 832)),
])
def test_observation_modes_and_scales(mode, scale, size):
    import base64
    import io

    from PIL import Image
    from roguebench.runner import game_prompt, screen_message

    term = PtyTerminal(["true"], cols=80, rows=25)
    term._feed(b"Top left\x1b[25;77HLast")
    cfg = RunConfig(game="adom", observation=mode, image_scale=scale)
    content = screen_message(cfg, term.snapshot(), "My notes")["content"]
    if size:
        assert len(content) == 2 and content[0]["text"].startswith("My notes")
        img = Image.open(io.BytesIO(base64.b64decode(content[1]["image_url"]["url"].split(",")[1])))
        assert img.size == size
        # Both corners survive scaling.
        assert img.crop((0, 0, size[0] // 2, size[1] // 2)).getbbox()
        assert img.crop((size[0] // 2, size[1] // 2, *size)).getbbox()
        content = content[0]["text"]
    if mode == "image":
        assert content == "My notes"
        assert "MENU HOTKEYS" not in game_prompt(cfg)
    else:
        assert "Top left" in content and "Last" in content


def test_image_history_stays_small_and_contains_no_screen_transcript(manager):
    import dataclasses

    cfg = RunConfig(game="brogue", seed=42, max_steps=6, observation="image", history_window=2)
    terminal = PtyTerminal(["true"], cols=100, rows=34)
    terminal._feed(b"Depth: 1")
    prompts = []

    def complete(system, messages, thinking, tokens):
        prompts.append(messages)
        terminal._feed(b"\rSecret status %d" % len(prompts))
        return '{"keys":"h","thought":"moving"}', "", 5, 2

    with patch("roguebench.runner.PtyTerminal.snapshot", side_effect=terminal.snapshot), \
            patch.object(LLMClient, "_call_openai_compat", side_effect=complete):
        result = run_suite(manager, ["brogue"], cfg, trials=1)
        assert result["state"] == "pilot" and len(prompts) == 6
        assert result["protocol"]["screen_pixels"]["brogue"] == (916, 560)
        for prompt in prompts:
            assert len(prompt) <= 5
            assert all(isinstance(m["content"], str) for m in prompt[:-1])
            assert "Secret status" not in str(prompt)
            assert prompt[-1]["content"][-1]["type"] == "image_url"
        prompts.clear()
        no_history = dataclasses.replace(cfg, history_window=0)
        other = run_suite(manager, ["brogue"], no_history, trials=1)
        assert all(len(p) == 1 for p in prompts)
        assert other["protocol_id"] != result["protocol_id"]
        smaller = run_suite(manager, ["brogue"], dataclasses.replace(cfg, image_scale=0.75), trials=1)
        assert smaller["protocol_id"] != result["protocol_id"]
    run_id = other["trials"][0]["id"]
    config = json.loads(manager.storage.get_run(run_id)["config_json"])
    assert config["history_window"] == 0 and config["observation"] == "image"
    assert json.loads((manager.storage.run_dir(run_id) / "checkpoint.json").read_text())["history"] == []


def test_context_validation_and_legacy_vision():
    assert RunConfig(game="adom", vision=True).observation == "hybrid"
    assert RunConfig(game="adom").observation == "text"
    for options in (dict(image_scale=0.5), dict(observation="image", image_scale=0),
                    dict(history_window=-1), dict(observation="bad"), dict(vision=True, observation="text")):
        with pytest.raises(ValueError):
            RunConfig(game="adom", **options)
