"""The updater service (compose.yaml): newer images for LineageBox's own containers, when an admin presses Update now.

It is the one part of LineageBox with Docker access, which is the same as root on that machine, so it does only this,
and nothing it reads can change what it does:
- It has no network (network_mode: none) and reads no setting, catalog or config file. An update is asked for by the
  file /update/requested being there; the file is never opened.
- Which containers and images come from Docker itself, as compose made them: the containers labeled lineagebox.update
  in the updater's own compose project, each updated to the newest copy of the image name it already runs. Ollama and
  anything else on the machine are never touched.
- It writes one file, /update/status.json, from which the web app shows how an update went. It reads that one back
  when it starts, for whether an update was cut short: whatever is put there can ask for no more than a request does.

An update pulls each image again. A container whose image changed is made again with the same settings, as `docker
compose up -d` would, and put back as it was if the new one doesn't start; the Status page then says the last thing the
new one said. LineageBox's own image comes first, whole: its containers share the catalog, which the first new one
upgrades and the old ones can't open any more once they restart. Whisper's image comes after, so that one that can't be
downloaded holds nothing else up. The updater itself goes last.

The updater, Docker or the machine may stop at any point of it, and the web app must run again without anybody's help:
its page is where people would ask for it.
- A container being replaced has another name (OLD) until its new one runs, or it runs again itself. Whatever has that
  name is put right when the updater starts, and every minute until it is (_tidy).
- An update cut short is finished when the updater starts again (_finish).
- One that failed half way is tried again by itself a few times, and every ten minutes for as long as a container
  doesn't stay up: one on the version before, say, which can't open the upgraded catalog (_again).
"""
import json
import math
import os
import socket
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

from lineagebox.health import UPGRADING

SOCKET = "/var/run/docker.sock"
FOLDER = Path("/update")
LABEL = "lineagebox.update"
PROJECT = "com.docker.compose.project"
SERVICE = "com.docker.compose.service"
COMPOSE_IMAGE = "com.docker.compose.image"  # compose's note of the image a container was made from
OLD = "-old"            # a container being replaced, kept until its new one runs
LOOK_EVERY = 5          # seconds between looks for a request
SPACED = 60             # seconds an update must wait after the last one, however often it is asked for
TIDY_EVERY = 60         # seconds between tries to put right what Docker wouldn't, and looks at what an update left
AGAIN_EVERY = 600       # seconds between further tries of an update that failed half way
TRIES_MOST = 3          # such tries of one that fails or is cut short each time; past that, only while a container
                        # doesn't stay up
HICCUPS = 15            # looks in a row that Docker may not answer, before a container it was asked about is given up
STARTING = 20           # seconds a new container must keep running before its old one is removed, and, for the first
FIRST_LOOK = 90         # on a new image, until its health check has said that the catalog is upgraded: how long to wait
NO_ANSWER = 600         # for the check's first look, for one that takes too long to answer, and for the upgrade itself
UPGRADE_MOST = 7200


class Failed(Exception):
    """Something Docker refused or that went wrong; the message is shown on the Status page."""


class Missing(Failed):
    """Docker has no such thing: an image whose last name moved on to a newer one, say."""


class Docker:
    """The few Docker Engine API calls an update needs, over the socket, in the daemon's own API version."""

    def __init__(self, http: httpx.Client):
        self.http = http

    def call(self, method: str, path: str, body=None, **params):
        try:
            r = self.http.request(method, path, json=body, params=params or None)
        except httpx.HTTPError as e:
            raise Failed(f"Docker could not be reached ({type(e).__name__})") from None
        if r.status_code == 304:  # already so: stopped, or started
            return None
        if r.status_code >= 400:
            try:
                why = r.json().get("message", r.text)
            except ValueError:
                why = r.text
            raise (Missing if r.status_code == 404 else Failed)(f"Docker: {why.strip()[:300]}")
        return r.json() if r.content and r.headers.get("content-type", "").startswith("application/json") else None

    def last_line(self, container_id: str) -> str:
        """The last thing a container said, for why it stopped; "" if Docker can't say. How LineageBox says why it
        ends comes first ("LineageBox: ..."): Docker may have started it again meanwhile, with a line of its own."""
        try:
            r = self.http.get(f"/containers/{container_id}/logs", params={"stdout": "1", "stderr": "1", "tail": "30"})
        except httpx.HTTPError:
            return ""
        if r.status_code != 200:
            return ""
        data, text = r.content, b""
        while len(data) >= 8 and data[0] <= 2 and data[1:4] == b"\0\0\0":  # each piece: stream, 3 zeros, its length
            end = 8 + int.from_bytes(data[4:8], "big")
            data, text = data[end:], text + data[8:end]
        lines = [line.strip() for line in (text + data).decode("utf-8", "replace").splitlines() if line.strip()]
        why = [line for line in lines if line.startswith("LineageBox: ")] or lines or [""]
        return "".join(c for c in why[-1].removeprefix("LineageBox: ") if c.isprintable())[:500]

    def pull(self, image: str, tell=lambda: None) -> None:
        """Download the newest copy of an image. tell: called about every minute meanwhile."""
        told = time.monotonic()
        try:
            with self.http.stream("POST", "/images/create", params={"fromImage": image}, timeout=None) as r:
                if r.status_code >= 400:
                    r.read()
                    raise Failed(f"{image} could not be downloaded: {r.text.strip()[:300]}")
                for line in r.iter_lines():
                    if time.monotonic() - told >= 60:
                        told = time.monotonic()
                        tell()
                    if line.strip() and "error" in (msg := json.loads(line)):
                        raise Failed(f"{image} could not be downloaded: {msg['error'][:300]}")
        except httpx.HTTPError as e:
            raise Failed(f"Docker could not be reached ({type(e).__name__})") from None


def main(folder: Path = FOLDER, docker: Docker | None = None, rounds: int | None = None) -> None:
    """Look for a request every few seconds, and say every minute that the updater is there. rounds: tests stop it."""
    docker = docker or Docker(httpx.Client(transport=httpx.HTTPTransport(uds=SOCKET), base_url="http://docker",
                                           timeout=120))
    _prepare(folder)
    status = _read_status(folder)
    status.pop("restarting_myself", None)  # the updater before this one said it was handing over: this is it
    cut = status.get("state") == "updating"  # an update was cut short: to be finished
    tries = status["tries"] if isinstance(status.get("tries"), int) else 0  # of one, by itself, since it was asked for
    me, trouble, left, quiet = None, None, [], 0
    start = time.monotonic()
    tidy_at, again_at = start, start + TIDY_EVERY
    last_run, last_write = start - SPACED, start - 60

    def say(message: str) -> None:
        _write_status(folder, {"state": "updating", "message": message, "tries": tries})

    while rounds is None or rounds > 0:
        if me is None or time.monotonic() >= tidy_at:
            try:
                me = me or docker.call("GET", f"/containers/{socket.gethostname()}/json")
                left = _tidy(docker, me, say if cut else lambda message: _write_status(folder, trouble or status))
                for problem in left:  # a leftover is no reason not to update
                    print(f"updater: {problem}", flush=True)
                if trouble:
                    trouble, last_write = None, start - 60
                tidy_at = time.monotonic() + TIDY_EVERY if left else math.inf
                if cut:
                    tries, cut, last_write = tries + 1, False, start - 60
                    status = _finish(docker, me, left, say if tries <= TRIES_MOST else None)
                    status["tries"] = tries
                    again_at = time.monotonic() + (TIDY_EVERY if tries <= TRIES_MOST else AGAIN_EVERY)
            except Failed as e:  # Docker didn't answer: looked for again next time round
                said = f"The updater can't work: {e}"
                if not trouble or trouble["message"] != said:  # (with what it still has to do, if it starts again)
                    trouble, last_write = {**status, "state": "updating" if cut else "failed", "message": said,
                                           "at": None}, start - 60
                me = None
        if (folder / "requested").exists() and time.monotonic() - last_run >= SPACED and not status.get(
                "restarting_myself"):
            (folder / "requested").unlink(missing_ok=True)  # one asked for while this one runs is the next one
            last_write = start - 60
            if me is not None:
                last_run, tries = time.monotonic(), 0
                say("Downloading the newest version…")
                before, status = status, update(docker, me, say)
                if before.get("unfinished") and status["state"] == "failed":  # not downloaded, say: still so
                    status["unfinished"] = True
                tidy_at = again_at = time.monotonic() + TIDY_EVERY
        elif me is not None and status.get("unfinished") and time.monotonic() >= again_at:
            again_at = time.monotonic() + TIDY_EVERY
            seen = _state(docker, me)
            quiet = quiet + 1 if seen == set() else 0
            if seen and ("down" in seen or tries < TRIES_MOST):
                tries, last_write = tries + 1, start - 60
                status = {**_again(docker, me, status, say, "down" in seen, tries), "tries": tries}
                tidy_at, again_at = time.monotonic() + TIDY_EVERY, time.monotonic() + AGAIN_EVERY
            elif quiet >= 10:  # all of them stay up, on one version: nothing is left of it
                status.pop("unfinished")
        if time.monotonic() - last_write >= 60:
            _write_status(folder, trouble or status)
            last_write = time.monotonic()
        if status.get("restarting_myself"):
            return  # the new updater carries on
        time.sleep(LOOK_EVERY)
        if rounds is not None:
            rounds -= 1


def _finish(docker: Docker, me: dict, left: list[str], say) -> dict:
    """What became of an update that was cut short, now that _tidy has put it right (left: what it couldn't), and its
    end: with some containers on the new version, which may have upgraded the catalog, the web app on the old one
    couldn't start again. So those left are updated too, with what was downloaded already. say None: it was cut short
    too often, so not now, but only once a container doesn't stay up (main)."""
    said = "The last update stopped half way"
    if say is not None:
        status = update(docker, me, say, download=False)
        if status["updated"]:
            return {**status, "message": f"{said}, and went on later. {status['message']}"}
        if status["state"] == "failed":
            left = [*left, status["message"]]
    if left:
        said = f"{said}, and not all of it could be put right. {' '.join(left)}"
    else:
        said = f"{said}; what it had stopped was started again. Try again."
    return {"state": "failed", "message": said, "unfinished": bool(left) or say is None}


def _again(docker: Docker, me: dict, before: dict, say, down: bool, tries: int) -> dict:
    """An update that failed half way (before: its status), tried again by the updater itself, with what was downloaded
    already. While a container doesn't stay up (down), every second time with a newer version, if there is one: what
    stopped it may be the version's own fault, and nobody can ask for the next one on a page that doesn't open."""
    status = update(docker, me, say, download=down and tries % 2 == 0)
    if status["state"] == "failed":
        return {**status, "unfinished": True}
    if not status["updated"]:  # nothing newer: as it was
        return before
    return {**status, "message": f"The last update stopped half way, and went on later. {status['message']}"}


def _state(docker: Docker, me: dict) -> set[str] | None:
    """What an update left of LineageBox's own containers: "down", one doesn't stay up (Docker starts it again and
    again; one stopped by hand isn't that); "mixed", they are on more than one version. None: Docker didn't answer."""
    try:
        own = [c for c in (docker.call("GET", f"/containers/{c['Id']}/json") for c in _ours(docker, me))
               if c["Config"]["Image"] == me["Config"]["Image"]]
    except Failed:
        return None
    return ({"down"} if any(c["State"].get("Restarting") for c in own) else set()) | (
        {"mixed"} if len({c["Image"] for c in own}) > 1 else set())


def update(docker: Docker, me: dict, say=lambda message: None, download: bool = True) -> dict:
    """Pull every labeled container's image; make again those whose image changed, the updater last. download: False
    takes the images as they are here already. Returns the status to show."""
    olds = {}
    try:
        for problem in _tidy(docker, me, say):  # a container an earlier update couldn't remove would be in the way
            print(f"updater: {problem}", flush=True)
        mine = [docker.call("GET", f"/containers/{c['Id']}/json") for c in _ours(docker, me)
                if not _old(c["Names"][0])]
        # Each container's image as it is now, read before anything is pulled: in Docker's containerd image store
        # (Docker Desktop's) an image whose name moves on to the newer one is gone at once, though its containers still
        # run on it.
        for c in mine:
            if c["Image"] not in olds:
                try:
                    olds[c["Image"]] = docker.call("GET", f"/images/{c['Image']}/json")
                except Missing:  # gone already (pulled by hand, or by an update that stopped half way)
                    olds[c["Image"]] = None
    except Failed as e:
        return {"state": "failed", "message": str(e), "updated": []}
    # LineageBox's own image first (the web app's; Whisper has one of its own), with the web app the last on it
    own = next((c["Config"]["Image"] for c in mine if _service(c) == "web"), me["Config"].get("Image"))
    mine.sort(key=lambda c: (c["Id"] == me["Id"], c["Config"]["Image"] != own, _service(c) == "web"))
    done, problems, myself, half, unfinished = [], [], None, False, False
    for image in dict.fromkeys(c["Config"]["Image"] for c in mine):
        if image.startswith("sha256:") or "@" in image:
            continue  # run from one exact image: nothing newer to get
        try:
            if download:
                say(f"Downloading {image}…")
                docker.pull(image, lambda: say(f"Downloading {image}…"))
            new, first = docker.call("GET", f"/images/{image}/json", manifests="1"), True
            for c in mine:  # web, worker, copies and the updater share one
                if c["Config"]["Image"] != image or c["Image"] == new["Id"]:
                    continue
                if c["Id"] == me["Id"]:
                    me, myself = c, new
                    continue
                half = True
                _replace(docker, c, new, olds[c["Image"]], say, first)
                first = False
                done.append(_service(c))
        except Failed as e:
            problems.append(str(e))
            if image == own:
                if done:  # the first of them may have upgraded the catalog
                    problems.append("The rest still run the version before, which may not start again after a restart: "
                                    "press Update now again to finish.")
                if half:
                    problems.append("While one of LineageBox's containers doesn't stay up, the updater tries again by "
                                    "itself every ten minutes.")
                myself, unfinished = None, half  # (main: what is left of it)
                break
    if myself:
        try:
            _replace(docker, me, myself, olds[me["Image"]], myself_too=True)
            done.append(_service(me))
        except Failed as e:
            problems.append(str(e))
            myself, unfinished = None, True
    said = [f"Updated {', '.join(done)}."] if done else []
    if not done and not problems:
        said = ["LineageBox is up to date: there was no newer version to install."]
    return {"state": "failed" if problems else "done", "message": " ".join(said + problems), "updated": done,
            **({"unfinished": True} if unfinished else {}), **({"restarting_myself": True} if myself else {})}


def _ours(docker: Docker, me: dict) -> list[dict]:
    """The containers labeled lineagebox.update in the updater's own compose project, as Docker lists them."""
    project = me["Config"]["Labels"].get(PROJECT)
    filters = {"label": [LABEL] + ([f"{PROJECT}={project}"] if project else [])}
    return docker.call("GET", "/containers/json", all="true", filters=json.dumps(filters)) or []


def _replace(docker: Docker, c: dict, new: dict, old_image: dict | None, say=lambda message: None, first: bool = False,
             myself_too: bool = False) -> None:
    """Make container c again from its image's new version (new: as Docker inspects it), with the same settings; put
    it back if that fails. old_image: the image it runs on, as Docker had it before the pull (None: gone already).
    first: the first container on this image, which upgrades the catalog: that is waited for."""
    name = _name(c)
    body, more_networks = create_body(c, old_image or _as_before(c, new), new["Id"], compose_id(new))
    say(f"Restarting {name} with the new version…")
    # Renamed before it is stopped: a name Docker refuses then stops nothing, and if the updater ends in between, _tidy
    # finds it by that name and starts it again.
    docker.call("POST", f"/containers/{c['Id']}/rename", name=name + OLD)
    try:
        if not myself_too:
            docker.call("POST", f"/containers/{c['Id']}/stop", t=60)
        made = docker.call("POST", "/containers/create", body, name=name)["Id"]
        for network, endpoint in more_networks.items():
            docker.call("POST", f"/networks/{network}/connect", {"Container": made, "EndpointConfig": endpoint})
        docker.call("POST", f"/containers/{made}/start")
        if not myself_too:
            _keeps_running(docker, made, f"The new version of {name}", say, first)
    except Failed as e:
        raise Failed(f"{e} {_put_back(docker, c, name, myself_too)}") from None
    if myself_too:  # its successor removes it when it starts (_tidy)
        _stay_ended(docker, c)
        return
    try:
        docker.call("DELETE", f"/containers/{c['Id']}", force="true")
    except Failed as e:  # the new one runs, which is what counts: _tidy tries again
        print(f"updater: {name}{OLD} could not be removed: {e}", flush=True)


def _put_back(docker: Docker, c: dict, name: str, myself_too: bool = False) -> str:
    """The container as it was, in place of the new one, if that was made: whatever has its name by now. It gets the
    name back once it is started, so that if Docker refuses any of this, _tidy finds it and goes on. Returns what to
    say of it."""
    try:
        docker.call("DELETE", f"/containers/{name}", force="true")
    except Missing:
        pass
    except Failed as e:  # it may start all the same
        print(f"updater: {name} could not be removed: {e}", flush=True)
    try:
        if not myself_too:
            docker.call("POST", f"/containers/{c['Id']}/start")
        docker.call("POST", f"/containers/{c['Id']}/rename", name=name)
    except Failed as e:
        return f"The one before couldn't be put back yet ({e}): the updater tries again every minute."
    if myself_too:
        return "The one before goes on."
    try:  # the new one may have upgraded the catalog before it stopped: an older LineageBox won't open that
        _keeps_running(docker, c["Id"], "The one before was put back, but it")
    except Failed as e:
        return f"{e} Once what stopped the new version is cured, press Update now again."
    return "The one before was put back."


def _stay_ended(docker: Docker, me: dict) -> None:
    """This updater ends, now that its successor runs: Docker isn't to start it again. Only once that one runs, or
    neither would after a power cut."""
    try:
        docker.call("POST", f"/containers/{me['Id']}/update", {"RestartPolicy": {"Name": "no"}})
    except Failed as e:  # started again, it finds its successor there and ends again (_go_on)
        print(f"updater: {e}", flush=True)


def _as_before(c: dict, new_image: dict) -> dict:
    """What c's old image is taken to have set, when Docker no longer has it: whatever the new image sets, by name. So
    c's values of the environment variables and labels the new image has give way to the new image's, and the same
    goes for its entrypoint, working folder, user and health check where they are the new image's already."""
    image = new_image.get("Config") or {}
    names = {e.split("=", 1)[0] for e in image.get("Env") or []}
    labels = image.get("Labels") or {}
    cfg = c["Config"]
    return {"Config": {**image, "Env": [e for e in cfg.get("Env") or [] if e.split("=", 1)[0] in names],
                       "Labels": {k: v for k, v in (cfg.get("Labels") or {}).items() if k in labels}}}


def compose_id(image: dict) -> str:
    """The image as compose notes it on the containers it makes (COMPOSE_IMAGE), so that `docker compose up` finds
    nothing to change after an update: its id, or with Docker's containerd image store (where the id is the image
    index's) the digest of its manifest for the platform it runs on. image: as inspected with manifests=1."""
    for m in image.get("Manifests") or []:
        platform = (m.get("ImageData") or {}).get("Platform") or {}
        if m.get("Kind") == "image" and m.get("Available", True) and (platform.get("os"), platform.get(
                "architecture"), platform.get("variant")) == (image.get("Os"), image.get("Architecture"),
                                                               image.get("Variant")):
            return m["ID"]
    return image["Id"]


def create_body(c: dict, old_image: dict, new_image: str, noted: str | None = None) -> tuple[dict, dict]:
    """What creating c again from the new image needs: c's settings, less those it only had from its old image, so the
    new image's own apply (its command, environment, labels...). Also the networks to connect it to after the first.
    noted: the new image as compose notes it (compose_id), when it isn't its id."""
    cfg = dict(c["Config"])
    image = old_image.get("Config") or {}
    for key in ("WorkingDir", "User", "Healthcheck"):
        if cfg.get(key) == image.get(key):
            cfg.pop(key, None)
    if cfg.get("Entrypoint") == image.get("Entrypoint"):
        cfg.pop("Entrypoint", None)
        if cfg.get("Cmd") == image.get("Cmd"):
            cfg.pop("Cmd", None)
    from_image = set(image.get("Env") or [])
    cfg["Env"] = [e for e in cfg.get("Env") or [] if e not in from_image]
    image_labels = image.get("Labels") or {}
    cfg["Labels"] = {k: v for k, v in (cfg.get("Labels") or {}).items() if image_labels.get(k) != v}
    if COMPOSE_IMAGE in cfg["Labels"]:
        cfg["Labels"][COMPOSE_IMAGE] = noted or new_image  # so `docker compose up` sees nothing to change
    cfg["Volumes"] = {k: v for k, v in (cfg.get("Volumes") or {}).items() if k not in (image.get("Volumes") or {})}
    cfg["ExposedPorts"] = {k: v for k, v in (cfg.get("ExposedPorts") or {}).items()
                           if k not in (image.get("ExposedPorts") or {})}
    for port in c["HostConfig"].get("PortBindings") or {}:
        cfg["ExposedPorts"][port] = {}
    if cfg.get("Hostname") == c["Id"][:12]:
        cfg.pop("Hostname", None)  # Docker's default, the container's id: the new one gets its own
    body = {**cfg, "HostConfig": c["HostConfig"]}
    mode = c["HostConfig"].get("NetworkMode") or ""
    networks = (c.get("NetworkSettings") or {}).get("Networks") or {}
    if mode in ("none", "host") or mode.startswith("container:") or not networks:
        return body, {}
    endpoints = {name: _endpoint(n, c["Id"]) for name, n in networks.items()}
    first = mode if mode in endpoints else next(iter(endpoints))
    body["NetworkingConfig"] = {"EndpointsConfig": {first: endpoints.pop(first)}}
    return body, endpoints


def _endpoint(network: dict, container_id: str) -> dict:
    aliases = [a for a in network.get("Aliases") or [] if a != container_id[:12]]
    return {"Aliases": aliases or None, "IPAMConfig": network.get("IPAMConfig"), "Links": network.get("Links"),
            "DriverOpts": network.get("DriverOpts")}


def _keeps_running(docker: Docker, container_id: str, what: str, say=lambda message: None, first: bool = False) -> None:
    """Wait until a container that was just started is sure to stay up: STARTING seconds, and, for the first on a new
    image, until its catalog is upgraded, which can take minutes and is where a full disk would stop it. what: the
    container, as the message names it when it stops. Docker not answering a look says nothing of the container, and
    a slow disk that upgrades a catalog can keep it from answering: only HICCUPS of them in a row end it."""
    before, silent = None, 0
    for waited in range(2, UPGRADE_MOST, 2):
        time.sleep(2)
        try:
            now, silent = docker.call("GET", f"/containers/{container_id}/json"), 0
        except Missing:
            raise
        except Failed:
            silent += 1
            if silent >= HICCUPS:
                raise
            say("Waiting for Docker to answer…")
            continue
        state, restarts = now["State"], now.get("RestartCount") or 0
        before = restarts if before is None else before
        if not state.get("Running") or state.get("Restarting") or restarts > before:
            why = docker.last_line(container_id).rstrip(".") or f"exit code {state.get('ExitCode')}"
            raise Failed(f"{what} stopped: {why}.")
        if waited >= STARTING and not (first and _upgrading(state, waited)):
            return
        if waited % 60 == 0:  # so that the Status page knows the updater is there
            say("The new version is getting ready. The catalog of a large library takes a while to upgrade…")


def _upgrading(state: dict, waited: int) -> bool:
    """Whether a new container's catalog is still being upgraded, as far as its health check has said (health.py). A
    check that hasn't looked yet, or got no answer in time, may still do so; a container without one can't."""
    health = state.get("Health") or {}
    if health.get("Status") in (None, "none", "healthy"):
        return False
    looks = health.get("Log") or []
    if not looks:
        return waited < FIRST_LOOK
    if looks[-1].get("ExitCode") not in (0, 1):  # Docker's own: it took too long
        return waited < NO_ANSWER
    return UPGRADING in (looks[-1].get("Output") or "")


def _tidy(docker: Docker, me: dict, say=lambda message: None) -> list[str]:
    """Put right what an update left that was cut short, or that Docker refused a part of: an old container with no new
    one is started again and gets its own name back; one whose new one keeps running is removed; one whose new one was
    never started, or doesn't run, gets it started, or is put back if it won't. Returns what couldn't be done, or
    what became of it."""
    names = {c["Names"][0].lstrip("/"): c for c in _ours(docker, me)}
    left = []
    for name, c in names.items():
        if not _old(name):
            continue
        name = name[:-len(OLD)]
        current = names.get(name)
        try:
            if c["Id"] == me["Id"]:
                _go_on(docker, me, current, name)
            elif current is None:  # started first: once it has its name, nothing here would look for it again
                docker.call("POST", f"/containers/{c['Id']}/start")
                docker.call("POST", f"/containers/{c['Id']}/rename", name=name)
            else:
                if current["Id"] != me["Id"]:
                    _take_over(docker, docker.call("GET", f"/containers/{c['Id']}/json"), current["Id"], name, say)
                docker.call("DELETE", f"/containers/{c['Id']}", force="true")
        except Failed as e:
            left.append(f"{name}: {e}")
    return left


def _go_on(docker: Docker, me: dict, current: dict | None, name: str) -> None:
    """This very updater, already replaced: it was cut short on handing over. If its successor (current) runs, that
    one carries on and removes it, and this one ends; else this one gets its name back and goes on."""
    if current is not None:
        try:
            if current["State"] != "running":
                raise Failed("never started")
            _keeps_running(docker, current["Id"], "The new updater")
        except Failed:
            docker.call("DELETE", f"/containers/{current['Id']}", force="true")
        else:
            _stay_ended(docker, me)
            raise SystemExit
    docker.call("POST", f"/containers/{me['Id']}/rename", name=name)


def _take_over(docker: Docker, c: dict, new: str, name: str, say) -> None:
    """The rest of _replace for a container that was made (new: its id) and may not have been started: its networks,
    its start, and whether it stays up. If not, the old one (c) is put back."""
    made = docker.call("GET", f"/containers/{new}/json")
    if _settled(made):  # only its old one was still to be removed
        return
    try:
        has = (made.get("NetworkSettings") or {}).get("Networks") or {}
        for network, endpoint in create_body(c, {}, "")[1].items():
            if network not in has:
                docker.call("POST", f"/networks/{network}/connect", {"Container": new, "EndpointConfig": endpoint})
        docker.call("POST", f"/containers/{new}/start")
        _keeps_running(docker, new, "The new version", say, first=True)
    except Failed as e:
        raise Failed(f"{e} {_put_back(docker, c, name)}") from None


def _settled(c: dict) -> bool:
    """Whether a container has been up for longer than a new one is waited for: it isn't given up for a restart that
    has nothing to do with the update, made by hand just now, say."""
    state = c["State"]
    try:
        up = time.time() - datetime.fromisoformat(f"{state['StartedAt'][:19]}+00:00").timestamp()
    except (KeyError, TypeError, ValueError):
        return False
    return bool(state.get("Running")) and not state.get("Restarting") and up > STARTING and not _upgrading(
        state, int(min(up, UPGRADE_MOST)))


def _old(name: str) -> bool:
    return name.lstrip("/").endswith(OLD)


def _name(c: dict) -> str:
    return c["Name"].lstrip("/")


def _service(c: dict) -> str:
    return c["Config"]["Labels"].get(SERVICE) or _name(c)


def _prepare(folder: Path) -> None:
    """The folder the web app writes its request in: it may have been made by Docker (as root) for the mount."""
    folder.mkdir(parents=True, exist_ok=True)
    uid, gid = (int(os.environ.get(k) or 1000) for k in ("PUID", "PGID"))  # compose.yaml's default
    try:
        os.chown(folder, uid, gid)  # Linux, where the updater runs
        os.chmod(folder, 0o775)
    except (OSError, AttributeError):
        pass


def _read_status(folder: Path) -> dict:
    """Its own last status (the file only it writes), to go on showing how the last update went."""
    try:
        state = json.loads((folder / "status.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = None
    return state if isinstance(state, dict) and state.get("state") else {"state": "idle"}


def _write_status(folder: Path, status: dict) -> None:
    """status.json, replaced in one step, with when the updater was last there (seen) and when this happened (at). A
    disk with no room for it (which can be why the update failed) mustn't stop the updater: containers are waiting to be
    put back."""
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    out = {**status, "seen": now, "at": status.get("at") or now}
    status["at"] = out["at"]
    tmp = folder / "status.json.part"
    try:
        tmp.write_text(json.dumps(out), encoding="utf-8")
        try:
            os.chmod(tmp, 0o644)
        except OSError:
            pass
        os.replace(tmp, folder / "status.json")
    except OSError as e:
        print(f"updater: {folder / 'status.json'} can't be written: {e}", flush=True)
