import io
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from roguebench import server, social
from roguebench.storage import Storage


@pytest.fixture
def arena(tmp_path, monkeypatch):
    store = Storage(tmp_path)
    store.create_run({
        "id": "one", "game": "adom", "model_name": "openai-gpt-63-astra",
        "provider": "venice", "model_preset": "venice", "game_version": "3.3.3",
        "status": "running", "steps": 23, "hp": 25, "max_hp": 28, "xp_level": 3,
    })
    monkeypatch.setattr(server, "storage", store)
    monkeypatch.setattr(server, "manager", server.RunManager(store))
    # Skip production startup hooks, which would resume saved games and start backups.
    return TestClient(server.app), store


def test_shared_metadata(arena, monkeypatch):
    client, store = arena
    assert 'content="https://roguebench.sh/social-card.png"' in client.get("/").text
    monkeypatch.setattr(server.manager, "active_runs", lambda: [store.get_run("one")])
    page = client.get("/run/one?v=15-running", headers={"Host": "different.host"})
    assert page.status_code == 200
    assert 'name="twitter:title" content="GPT-6.3 Astra plays ADOM — RogueBench"' in page.text
    assert "Live · Step 23/250 · HP 25/28 · Level 3" in page.text
    image_url = "https://roguebench.sh/run/one/card.png?v=23-running"
    assert page.text.count(image_url) == 2
    assert image_url in client.get("/").text
    assert client.head("/run/one").status_code == 200
    store.update_run("one", status="dead", hp=0, model_name='"><script>bad()</script>')
    html = client.get("/run/one").text
    assert "23-dead" in html and "Died · Step 23/250 · HP 0/28" in html
    assert "<script>bad()" not in html and "&lt;script&gt;bad()" in html
    for path in ("/run/missing", "/run/missing/card.png"):
        assert client.get(path).status_code == 404
    assert not (store.runs_dir / "missing").exists()


def test_live_and_saved_card(arena, monkeypatch):
    client, store = arena
    path = "/run/one/card.png"
    fallback = client.get(path)
    assert fallback.headers["content-type"] == "image/png"
    assert Image.open(io.BytesIO(fallback.content)).size == (1200, 630)
    frame = {"screen": {"cols": 80, "rows": 25, "cx": 0, "cy": 0,
                        "rows_rich": [[{"t": "@", "fg": "green", "b": 1}]]},
             "notes": "ignore notes"}
    monkeypatch.setattr(server.manager, "get_handle", lambda _: SimpleNamespace(last_frame=frame))
    store.update_run("one", steps=24)
    live = client.get(path + "?v=24-running")
    assert live.content == social.render_card(store.get_run("one"), frame["screen"])
    assert live.content != fallback.content
    assert client.head(path).status_code == 200
    monkeypatch.setattr(server.manager, "get_handle", lambda _: None)
    store.append_trace("one", frame)
    with store.trace_path("one").open("ab") as stream:
        stream.write(b'{"incomplete":')
    store.update_run("one", status="completed")
    saved = client.get(path)
    assert saved.content == social.render_card(store.get_run("one"), frame["screen"])
    assert live.content != saved.content
    store.delete_run("one")
    assert client.get(path).status_code == 404
