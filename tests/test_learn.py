"""Tests for /learn (learn/__init__.py). Each test gets a throwaway course folder,
so neither the real videos nor the VPS are needed (runs in CI)."""
import json

import pytest

import app as site

KEY = "test-key-0123456789abcdef"
VIDEO = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 40     # fake mp4 bytes, 10 KB+


@pytest.fixture()
def course(tmp_path, monkeypatch):
    root, data = tmp_path / "pl", tmp_path / "data"
    (root / "course" / "web").mkdir(parents=True)
    (root / "course" / "web" / "index.html").write_text("<!doctype html><title>course</title>")
    (root / "course" / "web" / "app.js").write_text("console.log(1)")
    (root / "cpp").mkdir()
    (root / "cpp" / "cpp01_build.mp4").write_bytes(VIDEO)
    (root / "src" / "cpp" / "cpp01_build").mkdir(parents=True)
    (root / "src" / "cpp" / "cpp01_build" / "TITLE").write_text("C++ 01: Build\n")
    (root / "src" / "cpp" / "cpp01_build" / "transcript.md").write_text("# C++ 01\n\n## intro\n\nHello.\n")
    (root / "temp" / "course" / "posters" / "cpp").mkdir(parents=True)
    (root / "temp" / "course" / "posters" / "cpp" / "cpp01_build.jpg").write_bytes(b"\xff\xd8jpg")
    (root / "plan").mkdir()
    (root / "plan" / "PLAN-01.md").write_text(
        "## Week 1 (30 Nov - 4 Dec): first week\n**Mon (2026-11-30)**\n"
        "- [x] `cpp01_build`: **Build.** Desc with `code`.\n"
        "- [ ] `linux01_sys`: **Syscalls.** Later.\n")
    monkeypatch.setenv("LEARN_ROOT", str(root))
    monkeypatch.setenv("LEARN_DATA", str(data))
    monkeypatch.setenv("LEARN_KEY", KEY)
    site.app.config["TESTING"] = True
    return root


@pytest.fixture()
def client(course):
    return site.app.test_client()


def login(client, key=KEY):
    return client.post("/learn/api/login", json={"key": key})


# ------------------------------------------------------------------ page and files
def test_bare_path_redirects(client):
    r = client.get("/learn")
    assert r.status_code == 308 and r.headers["Location"].endswith("/learn/")


def test_index_and_static(client):
    assert b"course" in client.get("/learn/").data
    assert client.get("/learn/static/app.js").status_code == 200
    assert client.get("/learn/static/../index.html").status_code == 404
    assert client.get("/learn/static/missing.js").status_code == 404


def test_library_lists_disk_and_plan(client):
    d = client.get("/learn/api/library").get_json()
    v = d["videos"]["cpp01_build"]
    assert v["title"] == "C++ 01: Build" and v["transcript"] is True
    assert v["src"] == "media/cpp/cpp01_build.mp4"          # relative: page lives at /learn/
    assert "linux01_sys" in d["planned"] and "linux01_sys" not in d["videos"]
    assert [t["id"] for t in d["topics"]] == ["cpp", "linux"]
    assert "progress" not in d                                # progress is never public


def test_media_full_and_range(client):
    r = client.get("/learn/media/cpp/cpp01_build.mp4")
    assert r.status_code == 200 and r.data == VIDEO
    r = client.get("/learn/media/cpp/cpp01_build.mp4", headers={"Range": "bytes=10-19"})
    assert r.status_code == 206 and r.data == VIDEO[10:20]
    assert r.headers["Content-Range"] == f"bytes 10-19/{len(VIDEO)}"


@pytest.mark.parametrize("url", [
    "/learn/media/src/cpp01_build.mp4",          # not a topic folder
    "/learn/media/cpp/..%2Fsecret.mp4",
    "/learn/media/cpp/cpp01_build.txt",
    "/learn/media/cpp/nope.mp4",
    "/learn/poster/cpp/nope.jpg",
    "/learn/api/transcript/cpp/nope",
])
def test_media_rejects_bad_paths(client, url):
    assert client.get(url).status_code == 404


def test_poster_and_transcript(client):
    assert client.get("/learn/poster/cpp/cpp01_build.jpg").status_code == 200
    assert b"Hello." in client.get("/learn/api/transcript/cpp/cpp01_build").data


# ------------------------------------------------------------------ key and progress
def test_without_key_progress_is_refused(client):
    assert client.get("/learn/api/whoami").get_json() == {"auth_required": True, "authed": False}
    assert client.get("/learn/api/progress").status_code == 401
    assert client.post("/learn/api/progress", json={"id": "cpp01_build", "watched": True}).status_code == 401


def test_wrong_key_rejected(client):
    r = login(client, "wrong")
    assert r.status_code == 401 and "learn_key" not in r.headers.get("Set-Cookie", "")


def test_login_sets_hardened_cookie(client):
    r = login(client)
    assert r.status_code == 200
    c = r.headers["Set-Cookie"]
    assert "learn_key=" in c and "HttpOnly" in c and "SameSite=Strict" in c and "Path=/learn" in c
    assert client.get("/learn/api/whoami").get_json()["authed"] is True


def test_progress_roundtrip(client, course):
    login(client)
    r = client.post("/learn/api/progress", json={"id": "cpp01_build", "position": 42.5, "duration": 600})
    assert r.status_code == 200 and r.get_json()["record"]["position"] == 42.5
    client.post("/learn/api/progress", json={"id": "cpp01_build", "watched": True})
    got = client.get("/learn/api/progress").get_json()["cpp01_build"]
    assert got["watched"] is True and got["position"] == 42.5
    # stored outside the course folder (LEARN_DATA)
    assert not (course / "course" / "progress.json").exists()


def test_progress_rejects_bad_input(client):
    login(client)
    assert client.post("/learn/api/progress", json={"id": "../x", "watched": True}).status_code == 400
    assert client.post("/learn/api/progress", json={"id": "cpp01_build", "position": "abc"}).status_code == 400


def test_foreign_origin_cannot_write(client):
    login(client)
    r = client.post("/learn/api/progress", json={"id": "cpp01_build", "watched": True},
                    headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert login(client).status_code == 200
    assert client.post("/learn/api/login", json={"key": KEY}, headers={"Origin": "https://evil.example"}).status_code == 403


def test_merge_keeps_watched_and_newest_position(client):
    login(client)
    client.post("/learn/api/progress", json={"id": "cpp01_build", "position": 100})
    server_updated = client.get("/learn/api/progress").get_json()["cpp01_build"]["updated"]
    local = {
        "cpp01_build": {"watched": True, "position": 5, "updated": server_updated - 100},   # older position
        "linux01_sys": {"position": 30, "duration": 600, "updated": server_updated + 10},
        "../bad": {"watched": True},
    }
    r = client.post("/learn/api/progress/merge", json={"progress": local})
    assert r.status_code == 200 and r.get_json()["merged"] == 2
    p = client.get("/learn/api/progress").get_json()
    assert p["cpp01_build"]["watched"] is True and p["cpp01_build"]["position"] == 100
    assert p["linux01_sys"]["position"] == 30 and "../bad" not in p


def test_logout_clears_cookie(client):
    login(client)
    client.post("/learn/api/logout")
    assert client.get("/learn/api/whoami").get_json()["authed"] is False


def test_no_key_configured_disables_login(client, monkeypatch):
    monkeypatch.delenv("LEARN_KEY")
    assert login(client).status_code == 401
    assert client.get("/learn/api/progress").status_code == 401


def test_key_file_is_used(client, course, monkeypatch, tmp_path):
    monkeypatch.delenv("LEARN_KEY")
    (tmp_path / "data").mkdir(exist_ok=True)
    (tmp_path / "data" / "key").write_text("from-file-key\n")
    assert login(client, "from-file-key").status_code == 200


# ------------------------------------------------------------------ the rest of the site still routes
def test_learn_does_not_shadow_other_routes(client):
    assert client.get("/resume").status_code in (200, 404)      # resume pdf present in repo
    assert client.get("/learnx").status_code == 404             # catch-all, no home/public in CI
    assert json.loads(client.get("/learn/api/library").data)    # and /learn still wins
