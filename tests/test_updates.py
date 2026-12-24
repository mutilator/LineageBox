"""Versions, the daily look for a newer release, the catalog's copy before an upgrade, the Status page's Update now,
and the updater service, against a Docker that is faked here."""
import dataclasses
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient

from lineagebox import __version__, db, health, settings, updater, updates
from lineagebox.config import ConfigError
from lineagebox.web import app as webapp
from tests.conftest import LAN

APP = {"X-Requested-With": "lineagebox"}
IMAGE = "ghcr.io/example/lineagebox:latest"
WHISPER = "ghcr.io/example/lineagebox-whisper:latest"


def test_versions_in_order():
    assert updates.newer("0.3.0", "0.2.9") and updates.newer("v1.10.0", "1.9.9")
    assert updates.newer("1.2.0", "1.2.0-rc.1") and updates.newer("1.2.0", "1.2.0.dev0")
    assert not updates.newer("1.2.0", "1.2.0") and not updates.newer("1.1.9", "1.2.0")
    assert not updates.newer("nightly", "1.0.0") and not updates.newer("2.0.0", "main")


def github(answer, status=200, seen=None):
    def handle(request):
        if seen is not None:
            seen.append(str(request.url))
        return httpx.Response(status, json=answer)
    return httpx.Client(transport=httpx.MockTransport(handle))


def test_the_daily_look_for_a_newer_release(con, cfg):
    cfg = dataclasses.replace(cfg, update_repository="example/lineagebox")
    asked = []
    release = {"tag_name": "v99.0.0", "html_url": "https://github.com/example/lineagebox/releases/tag/v99.0.0",
               "published_at": "2030-01-02T03:04:05Z"}
    found = updates.check(con, cfg, github(release, seen=asked))
    assert found["version"] == "99.0.0" and asked == ["https://api.github.com/repos/example/lineagebox/releases/latest"]
    assert updates.available(con)["url"].startswith("https://github.com/") and found["published"] == "2030-01-02"
    updates.check(con, cfg, github(release, seen=asked))
    assert len(asked) == 1  # once a day
    # a link that isn't GitHub's is not shown; nor anything when the repository has no releases yet
    bad = updates.check(con, cfg, github({**release, "html_url": "javascript:alert(1)"}), force=True)
    assert bad["url"] == ""
    assert "no releases" in updates.check(con, cfg, github({}, 404), force=True)["problem"]
    assert updates.available(con) is None
    # this version, or switched off: nothing to say
    updates.check(con, cfg, github({**release, "tag_name": f"v{__version__}"}), force=True)
    assert updates.available(con) is None
    assert updates.check(con, dataclasses.replace(cfg, update_check=False), github(release), force=True) is None


def test_a_look_github_doesnt_answer_keeps_the_version_found_before(con, cfg):
    cfg = dataclasses.replace(cfg, update_repository="example/lineagebox")
    release, asked = {"tag_name": "v99.0.0", "published_at": "2030-01-02T03:04:05Z"}, []

    def hours_later(hours):
        last = settings.get(con, updates.KEY)
        then = datetime.fromisoformat(last["checked_at"]) - timedelta(hours=hours)
        settings.put(con, updates.KEY, {**last, "checked_at": then.isoformat(timespec="seconds")})
    updates.check(con, cfg, github(release))
    hours_later(21)
    found = updates.check(con, cfg, github({"message": "API rate limit exceeded"}, 403))
    assert found["problem"] == "GitHub answered 403." and updates.available(con)["version"] == "99.0.0"
    updates.check(con, cfg, github(release, seen=asked))
    assert not asked
    hours_later(1)  # tried again after an hour, not a day
    assert "problem" not in updates.check(con, cfg, github({**release, "tag_name": "v99.0.1"}, seen=asked))
    assert asked and updates.available(con)["version"] == "99.0.1"


def test_a_copy_of_the_catalog_before_an_upgrade_and_none_for_a_downgrade(cfg):
    con = db.connect(cfg, migrate_schema=False)
    db.migrate(con, cfg, upto=10)  # a catalog of an older version
    db.migrate(con, cfg)
    copies = list((cfg.data_dir / db.BACKUPS).glob("catalog-v10-*.db"))
    assert len(copies) == 1
    with sqlite3.connect(copies[0]) as old:
        assert old.execute("PRAGMA user_version").fetchone()[0] == 10
    newest = con.execute("PRAGMA user_version").fetchone()[0]
    con.execute(f"PRAGMA user_version = {newest + 1}")  # as a newer LineageBox would leave it
    con.commit()
    con.close()
    with pytest.raises(ConfigError, match="upgraded by a newer version"):
        db.connect(cfg)


# ---- the Status page ----------------------------------------------------------------------------------------------

def updater_says(cfg, **status):
    folder = updates.folder(cfg)
    folder.mkdir(parents=True, exist_ok=True)
    updater._write_status(folder, {"state": "idle", **status})


def test_update_now_on_the_status_page(con, cfg, monkeypatch):
    def refused(path, *args, **kwargs):
        raise PermissionError(13, "Permission denied")
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/status").text
    assert f"This is LineageBox {__version__}" in page
    assert "git pull" in page or "docker compose pull" in page  # the steps for this install, from source or Docker
    assert 'data-api="/api/update"' not in page  # no updater here: the steps to update by hand instead
    assert client.post("/api/update", headers=APP).status_code == 409
    updater_says(cfg)
    assert 'data-api="/api/update"' in client.get("/status").text
    with monkeypatch.context() as m:  # nothing can be written there: said, rather than a server error
        m.setattr(updates.Path, "touch", refused)
        r = client.post("/api/update", headers=APP)
    assert r.status_code == 400 and "can't write in" in r.json()["detail"]
    assert "Updating" in client.post("/api/update", headers=APP).json()["message"]
    assert (updates.folder(cfg) / "requested").exists()
    assert client.get("/api/update").json()["updater"]["requested"]
    assert "already on its way" in client.post("/api/update", headers=APP).json()["message"]


def test_admins_are_told_of_a_newer_release(con, cfg):
    settings.put(con, updates.KEY, {"checked_at": "2030-01-01T00:00:00", "version": "99.0.0",
                                    "url": "https://github.com/example/lineagebox/releases/tag/v99.0.0"})
    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert "Update available" in client.get("/timeline").text
    assert "LineageBox 99.0.0 is out" in client.get("/status").text
    settings.save(con, cfg, {"update_check": False})
    assert "Update available" not in TestClient(webapp.create_app(cfg), client=LAN).get("/timeline").text


# ---- the updater, against a fake Docker -----------------------------------------------------------------------------

class FakeDocker:
    """Enough of the Docker Engine API for updater.py: containers by id and name, images by name and id, a registry
    of the newest image for each name; and the machine it runs on being switched off and on (boot)."""

    def __init__(self):
        self.registry, self.local, self.images, self.containers, self.calls = {}, {}, {}, {}, []
        self.exits = set()  # image ids whose containers stop straight away, or (image id, service) for one of them
        self.said = {}      # image id -> what its containers write in their log
        self.catalog, self.opens = 0, {}  # the catalog's version; image id -> the newest its LineageBox knows
        self.made = 0

    def boot(self):
        """The power was gone. Docker starts what ran, but nothing that was stopped on purpose or never started."""
        for c in self.containers.values():
            if c["HostConfig"]["RestartPolicy"]["Name"] == "unless-stopped" and c["State"]["Status"] in (
                    "running", "restarting"):
                self.started(c)
            elif c["State"]["Status"] != "created":
                c["State"] = {"Running": False, "Status": "exited", "ExitCode": 137}

    def started(self, c):
        service, knows = c["Config"]["Labels"].get(updater.SERVICE), self.opens.get(c["Image"], 0)
        runs = c["Image"] not in self.exits and (c["Image"], service) not in self.exits
        if service != "updater":  # which never opens the catalog
            runs = runs and self.catalog <= knows
            self.catalog = max(self.catalog, knows)  # upgraded, also by one that stops after that
        c["State"] = ({"Running": True, "Status": "running"} if runs else
                      {"Running": False, "Restarting": True, "Status": "restarting", "ExitCode": 1})

    def image(self, name, image_id, cmd=("serve",)):
        self.images[image_id] = {"Id": image_id, "Config": {
            "Env": ["PATH=/venv/bin", "LINEAGEBOX_CONFIG=/app"], "Entrypoint": ["python", "-m", "lineagebox"],
            "Labels": {"org.opencontainers.image.title": "LineageBox"}, "Cmd": list(cmd), "WorkingDir": "/app",
            "ExposedPorts": {"8000/tcp": {}}}}
        self.local[name] = image_id

    def container(self, name, image, service, labeled=True, project="lineagebox", cmd=("serve",)):
        cid = hashlib.sha256(f"{name} {len(self.containers)}".encode()).hexdigest()
        image_id = self.local[image]
        labels = {"com.docker.compose.project": project, "com.docker.compose.service": service,
                  "com.docker.compose.image": image_id, "org.opencontainers.image.title": "LineageBox"}
        if labeled:
            labels["lineagebox.update"] = "true"
        self.containers[cid] = {
            "Id": cid, "Name": f"/{name}", "Image": image_id, "State": {"Running": True, "Status": "running"},
            "Config": {"Image": image, "Hostname": cid[:12],
                       "Env": ["PATH=/venv/bin", "LINEAGEBOX_CONFIG=/app", "TZ=UTC"], "Labels": labels,
                       "Entrypoint": ["python", "-m", "lineagebox"], "Cmd": list(cmd), "WorkingDir": "/app",
                       "ExposedPorts": {"8000/tcp": {}}},
            "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}, "NetworkMode": "lineagebox_default",
                           "Binds": ["/srv/photos:/photos/local"]},
            "NetworkSettings": {"Networks": {"lineagebox_default": {"Aliases": [service, cid[:12]]}}}}
        return cid

    def find(self, key):
        return self.containers.get(key) or next((c for c in self.containers.values()
                                                 if c["Name"] == f"/{key}" or c["Id"].startswith(key)), None)

    def handle(self, request: httpx.Request) -> httpx.Response:
        method, path, q = request.method, request.url.path, dict(request.url.params)
        self.calls.append(f"{method} {path}" + (f"?name={q['name']}" if "name" in q else ""))
        body = json.loads(request.content) if request.content else None
        parts = path.strip("/").split("/")
        if path == "/containers/json":
            wanted = json.loads(q["filters"])["label"]
            out = [{"Id": c["Id"], "Names": [c["Name"]], "State": c["State"]["Status"]}
                   for c in self.containers.values()
                   if all(("=" in w and c["Config"]["Labels"].get(w.split("=")[0]) == w.split("=", 1)[1]) or
                          ("=" not in w and w in c["Config"]["Labels"]) for w in wanted)]
            return httpx.Response(200, json=out)
        if path == "/images/create":
            name = q["fromImage"]
            if name not in self.registry:
                return httpx.Response(200, text=json.dumps({"error": "pull access denied"}) + "\n")
            before = self.local.get(name)
            self.image(name, self.registry[name])
            if before != self.registry[name] and before not in self.local.values():  # as Docker's containerd store:
                self.images.pop(before, None)  # an image whose last name moved on is gone, though containers run on it
            return httpx.Response(200, text=json.dumps({"status": "Downloaded newer image"}) + "\n")
        if parts[0] == "images":
            ref = "/".join(parts[1:-1])
            image_id = self.local.get(ref, ref)
            return httpx.Response(200, json=self.images[image_id]) if image_id in self.images else \
                httpx.Response(404, json={"message": "No such image"})
        if path == "/containers/create":
            if self.find(q["name"]):
                return httpx.Response(409, json={"message": "name in use"})
            image_id = self.local[body["Image"]]
            self.made += 1
            cid = hashlib.sha256(f"{q['name']} new {self.made}".encode()).hexdigest()
            self.containers[cid] = {"Id": cid, "Name": f"/{q['name']}", "Image": image_id, "created": body,
                                    "State": {"Running": False, "Status": "created"},
                                    "Config": {**body, "Labels": body.get("Labels") or {}},
                                    "HostConfig": body["HostConfig"], "NetworkSettings": {"Networks": {}}}
            return httpx.Response(201, json={"Id": cid})
        if parts[0] == "networks":
            return httpx.Response(200)
        c = self.find(parts[1])
        if c is None:
            return httpx.Response(404, json={"message": "No such container"})
        if method == "GET" and parts[-1] == "logs":  # each line with Docker's 8 bytes: the stream, 3 zeros, its length
            lines = [line.encode() + b"\n" for line in self.said.get(c["Image"], "").splitlines()]
            return httpx.Response(200, content=b"".join(b"\x02\0\0\0" + len(line).to_bytes(4, "big") + line
                                                        for line in lines))
        if method == "GET":
            return httpx.Response(200, json=c)
        if method == "DELETE":
            del self.containers[c["Id"]]
            return httpx.Response(204)
        action = parts[2]
        if action == "stop":
            c["State"] = {"Running": False, "Status": "exited"}
        elif action == "start":
            if c["State"]["Running"]:
                return httpx.Response(304)
            if any(o is not c and o["State"]["Running"] and o["Config"]["Labels"].get(updater.SERVICE) == "web" ==
                   c["Config"]["Labels"].get(updater.SERVICE) and o["Id"] != self.ids.get("other")
                   for o in self.containers.values()):
                return httpx.Response(500, json={"message": "Bind for 0.0.0.0:8000 failed: port is already allocated"})
            self.started(c)
        elif action == "rename":
            if self.find(q["name"]):  # a name is one container's
                return httpx.Response(409, json={"message": "Conflict. The container name is already in use"})
            c["Name"] = f"/{q['name']}"
        elif action == "update":
            c["HostConfig"]["RestartPolicy"] = body["RestartPolicy"]
        return httpx.Response(204)


def a_machine():
    """One with LineageBox's containers, and others."""
    d = FakeDocker()
    d.image(IMAGE, "sha256:old")
    d.image("ollama/ollama:0.40.11", "sha256:ollama")
    d.ids = {"web": d.container("lineagebox-web-1", IMAGE, "web"),
             "worker": d.container("lineagebox-worker-1", IMAGE, "worker", cmd=("worker",)),
             "updater": d.container("lineagebox-updater-1", IMAGE, "updater", cmd=("updater",)),
             "ollama": d.container("lineagebox-ollama-1", "ollama/ollama:0.40.11", "ollama", labeled=False),
             "other": d.container("someone-else-1", IMAGE, "web", project="another")}
    return d


@pytest.fixture
def fake(monkeypatch):
    d = a_machine()
    monkeypatch.setattr(updater.socket, "gethostname", lambda: d.ids["updater"][:12])
    monkeypatch.setattr(updater.time, "sleep", lambda s: None)
    return d


def docker_of(d):
    return updater.Docker(httpx.Client(transport=httpx.MockTransport(lambda request: d.handle(request)),
                                       base_url="http://docker"))


def run(d):
    return updater.update(docker_of(d), by_name(d, "lineagebox-updater-1"))


def by_name(d, name):
    return next(c for c in d.containers.values() if c["Name"] == f"/{name}")


def test_nothing_newer_changes_nothing(fake):
    fake.registry[IMAGE] = "sha256:old"
    before = {cid: c["Image"] for cid, c in fake.containers.items()}
    status = run(fake)
    assert status["state"] == "done" and "up to date" in status["message"]
    assert {cid: c["Image"] for cid, c in fake.containers.items()} == before


def test_a_newer_image_is_installed_and_the_updater_goes_last(fake):
    fake.registry[IMAGE] = "sha256:new"
    status = run(fake)
    assert status["state"] == "done" and status["updated"] == ["worker", "web", "updater"]
    assert status["restarting_myself"]
    web = by_name(fake, "lineagebox-web-1")
    assert web["Image"] == "sha256:new" and web["State"]["Running"]
    made = web["created"]
    assert made["Env"] == ["TZ=UTC"]  # what came from the old image is left to the new one
    assert "Hostname" not in made and "Cmd" not in made and "Entrypoint" not in made
    assert made["Labels"]["com.docker.compose.image"] == "sha256:new"
    assert made["Labels"]["lineagebox.update"] == "true" and "org.opencontainers.image.title" not in made["Labels"]
    assert made["HostConfig"]["Binds"] == ["/srv/photos:/photos/local"]
    assert made["NetworkingConfig"]["EndpointsConfig"]["lineagebox_default"]["Aliases"] == ["web"]
    assert by_name(fake, "lineagebox-worker-1")["created"]["Cmd"] == ["worker"]  # its own command, not the image's
    # the others are left alone: Ollama (not labeled) and another project's container
    assert fake.containers[fake.ids["ollama"]]["Image"] == "sha256:ollama"
    assert fake.containers[fake.ids["other"]]["Image"] == "sha256:old"
    # the old web and worker are gone; the old updater waits for its successor, and won't be restarted by Docker
    assert not any(c["Name"] in ("/lineagebox-web-1-old", "/lineagebox-worker-1-old") for c in fake.containers.values())
    old_updater = fake.containers[fake.ids["updater"]]
    assert old_updater["Name"] == "/lineagebox-updater-1-old"
    assert old_updater["HostConfig"]["RestartPolicy"] == {"Name": "no"}
    assert by_name(fake, "lineagebox-updater-1")["State"]["Running"]
    # the new updater, starting, removes the old one
    docker = updater.Docker(httpx.Client(transport=httpx.MockTransport(fake.handle), base_url="http://docker"))
    updater._tidy(docker, by_name(fake, "lineagebox-updater-1"))
    assert fake.ids["updater"] not in fake.containers


def test_an_image_docker_has_forgotten_is_taken_from_the_new_one(fake):
    """Pulled by hand before the update (or by one that stopped half way): Docker's containerd image store no longer has
    the image the containers run on. What the new image sets is then taken as what came from an image."""
    fake.registry[IMAGE] = "sha256:new"
    fake.image(IMAGE, "sha256:new")
    fake.images.pop("sha256:old")
    status = run(fake)
    assert status["state"] == "done" and status["updated"] == ["worker", "web", "updater"]
    made = by_name(fake, "lineagebox-web-1")["created"]
    assert made["Env"] == ["TZ=UTC"] and "org.opencontainers.image.title" not in made["Labels"]
    assert by_name(fake, "lineagebox-worker-1")["created"]["Cmd"] == ["worker"]


def test_the_image_as_compose_notes_it():
    """So that `docker compose up` after an update finds nothing to change. Docker's classic image store: the id; its
    containerd store (Docker Desktop's): the id is the image index's, and compose notes the platform's manifest."""
    assert updater.compose_id({"Id": "sha256:config", "Os": "linux", "Architecture": "amd64"}) == "sha256:config"
    board = {"Id": "sha256:index", "Os": "linux", "Architecture": "arm64", "Variant": "v8", "Manifests": [
        {"Kind": "attestation", "ID": "sha256:attestation", "Available": True},
        {"Kind": "image", "ID": "sha256:amd64", "Available": True,
         "ImageData": {"Platform": {"os": "linux", "architecture": "amd64"}}},
        {"Kind": "image", "ID": "sha256:arm64", "Available": True,
         "ImageData": {"Platform": {"os": "linux", "architecture": "arm64", "variant": "v8"}}}]}
    assert updater.compose_id(board) == "sha256:arm64"


def test_a_new_version_that_wont_start_is_put_back(fake):
    fake.registry[IMAGE] = "sha256:new"
    fake.exits.add("sha256:new")
    status = run(fake)
    assert status["state"] == "failed" and "put back" in status["message"]
    worker = fake.containers[fake.ids["worker"]]  # the first one tried: back as it was, running
    assert worker["Name"] == "/lineagebox-worker-1" and worker["State"]["Running"] and worker["Image"] == "sha256:old"
    assert not any(c["Name"].endswith("-old") for c in fake.containers.values())
    assert fake.containers[fake.ids["web"]]["Image"] == "sha256:old"  # nothing after it was touched


def test_the_status_says_why_the_new_version_stopped(fake):
    """Its container goes, and its log with it: the reason is in the message, less Docker's own bytes."""
    fake.registry[IMAGE] = "sha256:new"
    fake.exits.add("sha256:new")
    fake.said["sha256:new"] = ("Starting\nLineageBox: Before upgrading the catalog, LineageBox makes a copy of it, and "
                               "that failed (disk is full).\nStarting")  # Docker started it again meanwhile
    said = run(fake)["message"]
    assert "stopped: Before upgrading the catalog" in said and "(disk is full). The one before was put back." in said


def test_one_put_back_that_cant_open_the_upgraded_catalog_is_said(fake):
    """The new version upgraded the catalog and then stopped: the version before refuses it, so it isn't running."""
    fake.registry[IMAGE] = "sha256:new"
    fake.exits.update({"sha256:new", "sha256:old"})
    fake.said.update({"sha256:new": "MemoryError", "sha256:old": "LineageBox: This catalog was upgraded by a newer "
                                                                 "version of LineageBox."})
    status = run(fake)
    assert status["state"] == "failed" and "stopped: MemoryError." in status["message"]
    assert "was put back, but it stopped: This catalog was upgraded by a newer version" in status["message"]
    assert "press Update now again" in status["message"]


def test_the_first_new_container_is_waited_for_until_the_catalog_is_upgraded(fake, monkeypatch):
    """The upgrade of a large catalog takes longer than a container needs to look started, and can still fail: its
    health check says when it is over (health.py), and until then the others stay as they are."""
    fake.registry[IMAGE] = "sha256:new"
    fake.said["sha256:new"] = "LineageBox: The disk filled up while the catalog was being upgraded."
    looks, waited = [], []

    def sleep(seconds):  # the new worker: no look yet, then the upgrade for ten minutes, then the disk is full
        waited.append(seconds)
        worker = by_name(fake, "lineagebox-worker-1")
        if worker["Image"] == "sha256:new":
            looks.append(1)
            log = [] if len(looks) < 30 else [{"ExitCode": 1, "Output": f"unhealthy: {health.UPGRADING} (version 40)"}]
            worker["State"]["Health"] = {"Status": "starting" if len(looks) < 60 else "unhealthy", "Log": log}
            if len(looks) == 300:
                worker["State"].update(Running=False, Status="exited", ExitCode=1)
    monkeypatch.setattr(updater.time, "sleep", sleep)
    seen = []
    docker = docker_of(fake)
    status = updater.update(docker, by_name(fake, "lineagebox-updater-1"), seen.append)
    assert status["state"] == "failed" and "The disk filled up" in status["message"]
    assert fake.containers[fake.ids["worker"]]["State"]["Running"]  # back, and web wasn't touched
    assert fake.containers[fake.ids["web"]]["Image"] == "sha256:old"
    assert sum("takes a while to upgrade" in said for said in seen) == 9  # so the Status page knows it is alive

    def upgraded(seconds):
        waited.append(seconds)
        worker = by_name(fake, "lineagebox-worker-1")
        if worker["Image"] == "sha256:new":
            worker["State"]["Health"] = {"Status": "healthy", "Log": [{"ExitCode": 0, "Output": "ok"}]}
    waited.clear()
    monkeypatch.setattr(updater.time, "sleep", upgraded)
    assert run(fake)["updated"] == ["worker", "web", "updater"]
    assert sum(waited) == 2 * updater.STARTING  # no longer than that for each, once it has said so


def test_an_image_that_wont_download_holds_up_only_its_own_containers(fake):
    """The new worker upgrades the catalog, which the old web app couldn't open once it starts again: LineageBox's own
    containers all go to the new version, or none, whatever becomes of Whisper's image."""
    fake.image(WHISPER, "sha256:whisper")
    whisper = fake.container("lineagebox-whisper-1", WHISPER, "whisper")
    fake.registry[IMAGE] = "sha256:new"  # Whisper's can't be downloaded just now
    status = run(fake)
    assert status["state"] == "failed" and status["updated"] == ["worker", "web", "updater"]
    assert f"Updated worker, web, updater. {WHISPER} could not be downloaded" in status["message"]
    assert fake.containers[whisper]["State"]["Running"] and fake.containers[whisper]["Image"] == "sha256:whisper"
    # and LineageBox's own: nothing is touched, Whisper's neither
    fake.registry = {WHISPER: "sha256:whisper2"}
    fake.local[IMAGE] = "sha256:newer"
    status = run(fake)
    assert status["state"] == "failed" and status["updated"] == []
    assert fake.containers[whisper]["Image"] == "sha256:whisper"


def test_a_web_container_that_wont_start_says_the_rest_is_on_the_new_version(fake):
    fake.registry[IMAGE] = "sha256:new"
    real = fake.handle

    def handle(request):
        if request.url.path == "/containers/create" and request.url.params["name"] == "lineagebox-web-1":
            return httpx.Response(500, json={"message": "driver failed programming external connectivity"})
        return real(request)
    fake.handle = handle
    status = run(fake)
    assert status["state"] == "failed" and status["updated"] == ["worker"] and "restarting_myself" not in status
    assert "The one before was put back." in status["message"] and "press Update now again" in status["message"]
    assert by_name(fake, "lineagebox-web-1")["State"]["Running"]


def test_an_image_built_here_cannot_be_downloaded(fake):
    status = run(fake)  # nothing in the registry
    assert status["state"] == "failed" and "could not be downloaded" in status["message"]
    assert all(c["State"]["Running"] for c in fake.containers.values())


def test_an_update_stopped_half_way_is_put_right(fake):
    docker = updater.Docker(httpx.Client(transport=httpx.MockTransport(fake.handle), base_url="http://docker"))
    fake.containers[fake.ids["worker"]]["Name"] = "/lineagebox-worker-1-old"  # renamed, the new one never made
    fake.containers[fake.ids["worker"]]["State"] = {"Running": False, "Status": "exited"}
    updater._tidy(docker, fake.containers[fake.ids["updater"]])
    assert fake.containers[fake.ids["worker"]]["Name"] == "/lineagebox-worker-1"
    assert fake.containers[fake.ids["worker"]]["State"]["Running"]


def test_a_leftover_in_the_way_is_removed_or_nothing_is_stopped(fake):
    """A container an earlier update replaced and couldn't remove has the name the next one needs."""
    fake.registry[IMAGE] = "sha256:new"
    left = fake.container("lineagebox-web-1-old", IMAGE, "web")
    fake.containers[left]["State"] = {"Running": False, "Status": "exited"}
    real, web = fake.handle, fake.containers[fake.ids["web"]]

    def busy(request):
        if request.method == "DELETE" and request.url.path.endswith(left):
            return httpx.Response(500, json={"message": "device or resource busy"})
        return real(request)
    fake.handle = busy
    status = run(fake)
    assert status["state"] == "failed" and "already in use" in status["message"]
    assert web["State"]["Running"] and not any(call.startswith(f"POST /containers/{web['Id']}/stop")
                                               for call in fake.calls)
    fake.handle = real
    assert run(fake)["updated"] == ["web", "updater"] and left not in fake.containers


def test_a_replaced_container_that_cant_be_removed_ends_nothing(fake):
    fake.registry[IMAGE] = "sha256:new"
    real, refused = fake.handle, []

    def handle(request):
        if request.method == "DELETE" and not refused:
            refused.append(request)
            return httpx.Response(500, json={"message": "device or resource busy"})
        return real(request)
    fake.handle = handle
    assert run(fake)["updated"] == ["worker", "web", "updater"] and refused


@pytest.mark.parametrize("cut", ["stop", "create", "start"])
def test_power_lost_while_the_web_app_is_replaced(fake, tmp_path, cut):
    """Docker starts neither a container that was stopped on purpose nor one never started: the updater does, when the
    machine is on again. The rest of the update follows, as the web app on the old version may not open the catalog
    the new worker has upgraded, and nobody could press Update now."""
    fake.registry[IMAGE] = "sha256:new"
    real, folder = fake.handle, tmp_path / "update"

    class PowerLost(BaseException):
        pass

    def handle(request):
        path, web = request.url.path, "lineagebox-web-1"
        if path.endswith(f"/{cut}") and (request.url.params.get("name") == web or fake.find(path.split("/")[2]) and
                                         fake.find(path.split("/")[2])["Name"].startswith(f"/{web}")):
            if cut == "stop":
                real(request)
            raise PowerLost
        return real(request)
    folder.mkdir()
    (folder / "requested").touch()
    fake.handle = handle
    with pytest.raises(PowerLost):
        updater.main(folder, docker_of(fake), rounds=1)
    fake.handle, fake.registry = real, {}  # and the internet isn't back yet
    updater.main(folder, docker_of(fake), rounds=1)
    web = by_name(fake, "lineagebox-web-1")
    assert web["State"]["Running"] and web["Image"] == by_name(fake, "lineagebox-worker-1")["Image"] == "sha256:new"
    status = json.loads((folder / "status.json").read_text())
    assert status["state"] == "done" and "stopped half way, and went on later" in status["message"]
    updater._tidy(docker_of(fake), by_name(fake, "lineagebox-updater-1"))
    assert not any(c["Name"].endswith("-old") for c in fake.containers.values())


def test_a_new_container_never_started_that_wont_run_gives_way_to_the_old_one(fake, tmp_path):
    fake.exits.add("sha256:new")
    fake.registry[IMAGE] = "sha256:new"
    fake.image(IMAGE, "sha256:new")
    old = fake.containers[fake.ids["worker"]]
    old.update(Name="/lineagebox-worker-1-old", State={"Running": False, "Status": "exited"})
    new = fake.container("lineagebox-worker-1", IMAGE, "worker", cmd=("worker",))
    fake.containers[new].update(State={"Running": False, "Status": "created"}, NetworkSettings={"Networks": {}})
    left = updater._tidy(docker_of(fake), fake.containers[fake.ids["updater"]])
    assert len(left) == 1 and "The one before was put back" in left[0]
    assert new not in fake.containers and old["Name"] == "/lineagebox-worker-1" and old["State"]["Running"]
    assert "POST /networks/lineagebox_default/connect" not in fake.calls  # its first network comes with its making


def test_an_update_that_stops_the_updater_each_time_is_left_alone(fake, tmp_path):
    fake.registry[IMAGE] = "sha256:new"
    fake.image(IMAGE, "sha256:new")
    folder = tmp_path / "update"
    folder.mkdir()
    (folder / "status.json").write_text(json.dumps({"state": "updating", "tries": updater.TRIES_MOST}))
    updater.main(folder, docker_of(fake), rounds=1)
    assert "started again. Try again." in json.loads((folder / "status.json").read_text())["message"]
    assert fake.containers[fake.ids["web"]]["Image"] == "sha256:old"


class PowerLost(BaseException):
    pass


class Machine:
    """A machine on which an update is asked for, whose updaters run (main) on a clock of their own. what: what
    happens at a call to Docker, by its number since the machine was last switched on: the power goes "before" or
    "after" it is done, or it is "refused"."""

    def __init__(self, monkeypatch, folder, **docker):
        self.docker, self.folder, self.now, self.what = a_machine(), folder, 0.0, {}
        self.docker.registry[IMAGE] = "sha256:new"
        self.docker.opens = {"sha256:new": 1, "sha256:fixed": 1}
        vars(self.docker).update(docker)
        monkeypatch.setattr(updater, "time", self)
        monkeypatch.setattr(updater, "_keeps_running", self.quickly(updater._keeps_running))
        monkeypatch.setattr(updater.socket, "gethostname", lambda: self.runs[:12])
        self.http = updater.Docker(httpx.Client(transport=httpx.MockTransport(self.handle), base_url="http://docker"))
        folder.mkdir(exist_ok=True)
        (folder / "requested").touch()

    @staticmethod
    def quickly(keeps_running):
        """STARTING's twenty seconds are looked at once, not ten times: or this takes ten times as long."""
        def run(*args, **more):
            with pytest.MonkeyPatch.context() as m:
                m.setattr(updater, "STARTING", 2)
                return keeps_running(*args, **more)
        return run

    def sleep(self, seconds):
        self.now += seconds

    def monotonic(self):
        return self.now

    time = monotonic

    def handle(self, request):
        me = self.docker.containers.get(self.runs)
        if me is None:  # an updater that was removed is gone
            raise SystemExit
        what = self.what.pop(len(self.docker.calls), None)
        if what == "before":
            raise PowerLost
        if what == "refused":
            self.docker.calls.append("refused")
            return httpx.Response(500, json={"message": "device or resource busy"})
        answer = self.docker.handle(request)
        if what == "after":
            raise PowerLost
        return answer

    def on(self, minutes, what=None):
        """Switched on for some minutes, less if the power goes. Every updater that runs is run, those made last first
        (as the successor of one does). Returns how many calls were made."""
        self.docker.calls, self.what, ran = [], dict(what or {}), set()
        try:
            while todo := [c["Id"] for c in self.docker.containers.values() if c["Id"] not in ran and
                           c["State"]["Running"] and c["Config"]["Labels"].get(updater.SERVICE) == "updater"]:
                self.runs = todo[-1]
                ran.add(self.runs)
                try:
                    updater.main(self.folder, self.http, rounds=minutes * 60 // updater.LOOK_EVERY)
                except SystemExit:
                    pass
                me = self.docker.containers.get(self.runs)
                if me and me["HostConfig"]["RestartPolicy"]["Name"] == "no":  # it ended, for its successor
                    me["State"] = {"Running": False, "Status": "exited"}
        except PowerLost:
            self.docker.boot()
        return len(self.docker.calls)

    def status(self):
        return json.loads((self.folder / "status.json").read_text())

    def versions(self):
        """service -> the image its one container runs on; what else there is of it, or doesn't run, by its name."""
        out = {}
        for c in self.docker.containers.values():
            if c["Id"] not in (self.docker.ids["ollama"], self.docker.ids["other"]):
                right = c["State"]["Running"] and not c["Name"].endswith("-old")
                out[c["Config"]["Labels"][updater.SERVICE] if right else c["Name"]] = c["Image"]
        return out


ALL_NEW = {"web": "sha256:new", "worker": "sha256:new", "updater": "sha256:new"}


def test_the_power_may_go_at_any_moment_of_an_update(monkeypatch, tmp_path):
    """Whatever was done by then: when the machine is on again, all containers run, on the new version, and nothing is
    left over. The new worker has upgraded the catalog, which the old web app couldn't open; and Docker starts again
    neither a container that was stopped on purpose nor one never started, be it the updater."""
    calls = Machine(monkeypatch, tmp_path / "update").on(1)
    assert calls > 25
    for n in range(calls):
        for when in ("before", "after"):
            for again in ({}, {9: "after"}):  # and it goes a second time, soon after
                machine = Machine(monkeypatch, tmp_path / "update")
                machine.on(1, {n: when})
                downloaded = machine.docker.local[IMAGE] == "sha256:new"
                machine.docker.registry = {}  # and the internet isn't back yet
                if again:
                    machine.on(1, again)
                machine.on(5)
                assert machine.versions() == (ALL_NEW if downloaded else dict.fromkeys(ALL_NEW, "sha256:old")), \
                    (n, when, again, machine.docker.calls)


def test_docker_may_refuse_any_call_of_an_update(monkeypatch, tmp_path):
    """Once: what it refused is put right by the updater itself, and the update goes on."""
    for n in range(2, Machine(monkeypatch, tmp_path / "update").on(1)):
        machine = Machine(monkeypatch, tmp_path / "update")
        machine.on(15, {n: "refused"})
        if machine.docker.local[IMAGE] == "sha256:new" and machine.versions()["worker"] == "sha256:new":
            assert machine.versions() == ALL_NEW, (n, machine.docker.calls)
        else:  # nothing was replaced: all as it was
            assert machine.versions() == dict.fromkeys(ALL_NEW, "sha256:old"), (n, machine.docker.calls)


def test_a_web_app_that_doesnt_run_any_more_is_updated_without_being_asked(monkeypatch, tmp_path):
    """The new version upgraded the catalog and its web app doesn't start, so the one before, put back, can't open the
    catalog: there is no page to press Update now on. The updater goes on trying, and gets the next release."""
    machine = Machine(monkeypatch, tmp_path / "update", exits={("sha256:new", "web")})
    machine.on(25)
    assert "web" not in machine.versions() and machine.versions()["worker"] == "sha256:new"
    assert "tries again by itself" in machine.status()["message"]
    machine.docker.registry[IMAGE] = "sha256:fixed"
    machine.docker.boot()
    machine.on(25)
    assert machine.versions() == dict.fromkeys(ALL_NEW, "sha256:fixed")
    assert machine.status()["state"] == "done"


def test_one_put_back_that_runs_is_left_alone(monkeypatch, tmp_path):
    """A release that doesn't change the catalog: the web app before it goes on, and isn't stopped every ten minutes for
    another try. Nor is a container somebody stopped started."""
    machine = Machine(monkeypatch, tmp_path / "update", exits={("sha256:new", "web")}, opens={})
    machine.on(60)
    assert machine.versions() == {"worker": "sha256:new", "web": "sha256:old", "updater": "sha256:old"}
    assert sum("create?name=lineagebox-web-1" in call for call in machine.docker.calls) == 1 + updater.TRIES_MOST
    web = by_name(machine.docker, "lineagebox-web-1")
    web["State"] = {"Running": False, "Status": "exited"}
    machine.on(60)
    assert not web["State"]["Running"] and not any("/create" in call for call in machine.docker.calls)


def test_a_full_disk_doesnt_stop_the_updater(monkeypatch, tmp_path):
    """The status can't be written then, and it is no time to leave containers stopped."""
    machine = Machine(monkeypatch, tmp_path / "update")

    def full(*args):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(updater.os, "replace", full)
    machine.on(1)
    assert machine.versions() == ALL_NEW


def test_the_updater_takes_requests_again_once_docker_answers(fake, tmp_path, monkeypatch):
    """Docker refusing something as the updater starts isn't for good; and a request it can't take is answered, not
    left waiting."""
    fake.registry[IMAGE] = "sha256:new"
    fake.container("lineagebox-worker-1-old", IMAGE, "worker")
    real, refuses = fake.handle, [""]
    fake.handle = lambda request: (httpx.Response(500, json={"message": "device or resource busy"})
                                   if any(request.method.startswith(m) for m in refuses) else real(request))
    folder = tmp_path / "update"
    folder.mkdir()
    (folder / "requested").touch()
    updater.main(folder, docker_of(fake), rounds=2)
    assert not (folder / "requested").exists()
    status = json.loads((folder / "status.json").read_text())
    assert status["state"] == "failed" and "can't work: Docker: device or resource busy" in status["message"]
    # it answers, but for the leftover it can't remove yet; then for that too
    naps = iter([lambda: refuses.__setitem__(0, "DELETE"), refuses.clear, (folder / "requested").touch])
    monkeypatch.setattr(updater.time, "sleep", lambda seconds: next(naps, lambda: None)())
    monkeypatch.setattr(updater, "_keeps_running", lambda *a, **k: None)
    updater.main(folder, docker_of(fake), rounds=5)
    assert not (folder / "requested").exists() and by_name(fake, "lineagebox-web-1")["Image"] == "sha256:new"
    assert not any(c["Name"] == "/lineagebox-worker-1-old" for c in fake.containers.values())


def test_the_updater_only_looks_for_the_request_file(fake, tmp_path):
    """It acts when the file is there and never reads it; it says it is there every minute."""
    fake.registry[IMAGE] = "sha256:old"
    docker = updater.Docker(httpx.Client(transport=httpx.MockTransport(fake.handle), base_url="http://docker"))
    folder = tmp_path / "update"
    updater.main(folder, docker, rounds=1)
    assert json.loads((folder / "status.json").read_text())["state"] == "idle"
    assert not any("images/create" in call for call in fake.calls)
    (folder / "requested").write_text("docker run --privileged evil")  # whatever it holds, it is never read
    updater.main(folder, docker, rounds=1)
    assert not (folder / "requested").exists()
    status = json.loads((folder / "status.json").read_text())
    assert status["state"] == "done" and "up to date" in status["message"]
    assert [c for c in fake.calls if c.startswith("POST /images/create")] == ["POST /images/create"]
