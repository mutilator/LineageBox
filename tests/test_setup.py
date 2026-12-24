"""The setup wizard (lineagebox/setup/): nas.toml, the compose file it makes from people's answers, what it sees of a
machine through /host, and its server, hosted and on a machine. Where Docker is installed, every file the wizard makes
is read by `docker compose config` too, the same parser people's NAS apps use; where node is, the page's password
escaping is checked against the server's."""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from lineagebox import cli, config as settings, health, setup
from lineagebox.setup import compose, host as hostlib, profiles, server

ROOT = Path(__file__).resolve().parent.parent
SYSTEMS = profiles.load()
DOCKER = shutil.which("docker")
NODE = shutil.which("node")


def answers(**changes):
    """A Synology with one folder of photos, as most people answer; changes on top."""
    a = {"system": "synology", "install_dir": "/volume1/docker/lineagebox", "data": "/volume1/docker/lineagebox/data",
         "puid": 1026, "pgid": 100, "tz": "Europe/Berlin", "port": 8000,
         "sources": [{"kind": "folder", "name": "local", "path": "/volume1/photo"}]}
    a.update(changes)
    return a


def plan(**changes):
    return compose.read(answers(**changes), SYSTEMS)


def config(text, tmp_path):
    """The file as docker compose reads it (`config`, which checks it and needs no daemon), or skip without Docker.
    compose writes a literal $ back as $$; that is undone here."""
    if not DOCKER:
        pytest.skip("Docker isn't installed")
    f = tmp_path / "compose.yaml"
    f.write_text(text, encoding="utf-8", newline="\n")
    r = subprocess.run([DOCKER, "compose", "-f", str(f), "config", "--format", "json"], capture_output=True,
                       text=True, encoding="utf-8", timeout=120)
    if r.returncode and ("is not a docker command" in r.stderr or "unknown command" in r.stderr):
        pytest.skip("Docker has no compose")
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.replace("$$", "$"))


def page_js(code, info, tmp_path):
    """What code says (say(...)) in setup.js's own scope, in node: the page's functions with api/info's answer, and a
    page where every element there could be is one that takes anything. fetch is the test's to give."""
    if not NODE:
        pytest.skip("node isn't installed")
    js = (ROOT / "lineagebox/setup/static/setup.js").read_text(encoding="utf-8")
    assert js.endswith("\nstart();\n")
    f = tmp_path / "page.js"
    f.write_text("""(async () => {
let fetch = async () => { throw new TypeError("Failed to fetch"); };
const any = new Proxy(function () {}, { set: () => true, apply: () => any,
  get: (t, k) => k === Symbol.toPrimitive ? () => "" : k === Symbol.iterator ? [][Symbol.iterator].bind([]) : any });
const document = any, window = any, sessionStorage = any, localStorage = any, CSS = any;
const say = (v) => process.stdout.write(JSON.stringify(v), () => process.exit(0));
""" + js.removesuffix("start();\n") + f"INFO = {json.dumps(info)};\ninitDefaults();\n{{\n{code}\n}}\n}})();\n",
                 encoding="utf-8", newline="\n")
    r = subprocess.run([NODE, str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def hosted_info():
    return TestClient(server.create_app(hosted=True)).get("/api/info").json()


def errors(p):
    return {x.field: x.text for x in p.problems if x.level == "error"}


def warnings(p):
    return {x.field: x.text for x in p.problems if x.level == "warning"}


# ---- nas.toml
def test_nas_toml_has_nothing_wrong():
    assert profiles.check() == []
    assert {"synology", "qnap", "unraid", "truenas", "linux", "rootless"} <= set(SYSTEMS)
    for s in SYSTEMS.values():
        assert s.get("users"), f"{s['id']} suggests no user"


def test_check_says_what_is_wrong(tmp_path):
    bad = tmp_path / "nas.toml"
    bad.write_text('[[system]]\nid = "Bad Id"\nname = "x"\nsudoo = true\ninstall_dir = "volume1"\n'
                   '[[system.users]]\nuid = "1026"\ngid = 100\nwho = "x"\n'
                   '[[system.models]]\nname = "X1"\narch = "sparc"\n', encoding="utf-8")
    said = " ".join(profiles.check(bad))
    for words in ("lowercase", "sudoo", "whole path", "uid", "arch"):
        assert words in said


def test_ollama_is_the_version_compose_ollama_yaml_runs():
    text = (ROOT / "compose.ollama.yaml").read_text(encoding="utf-8")
    assert f"ollama/ollama:${{OLLAMA_VERSION:-{compose.OLLAMA_VERSION}}}" in text


def test_the_repositorys_compose_yaml_starts_the_wizard(tmp_path):
    """compose.yaml is the wizard's: the image without LINEAGEBOX_SETUP, the machine read-only and the folder to save
    in, as the service web, so that the file the wizard saves takes its place in the same project. compose.manual.yaml,
    for a setup by hand with .env, says LINEAGEBOX_SETUP: done, as the wizard's own files do."""
    c = config((ROOT / "compose.yaml").read_text(encoding="utf-8"), tmp_path)
    assert c["name"] == "lineagebox" and set(c["services"]) == {"web"}
    web = c["services"]["web"]
    assert "LINEAGEBOX_SETUP" not in (web.get("environment") or {}) and not web.get("command")
    mounts = {m["target"]: m for m in web["volumes"]}
    assert mounts["/host"]["source"] in ("/", "\\") and mounts["/host"]["read_only"]
    assert Path(mounts["/install"]["source"]) == tmp_path and not mounts["/install"].get("read_only")
    assert web["user"] == "0:0" and web["cap_drop"] == ["ALL"] and set(web["cap_add"]) == {"CHOWN", "DAC_OVERRIDE",
                                                                                          "FOWNER"}
    assert web["read_only"] and web["restart"] == "no" and web["ports"][0]["published"] == "8000"
    (tmp_path / "manual").mkdir()
    manual = config((ROOT / "compose.manual.yaml").read_text(encoding="utf-8"), tmp_path / "manual")
    for name in ("web", "worker", "copies"):
        assert manual["services"][name]["environment"]["LINEAGEBOX_SETUP"] == "done"
    assert "COMPOSE_FILE=compose.manual.yaml\n" in (ROOT / ".env.example").read_text(encoding="utf-8")


def test_the_image_starts_the_wizard_until_it_is_set_up(tmp_path, monkeypatch):
    cfg = tmp_path / "config.toml"
    cfg.write_text(f'media_root = "{(tmp_path / "photos").as_posix()}"\ndata_dir = "{(tmp_path / "data").as_posix()}"\n',
                   encoding="utf-8")
    monkeypatch.setenv("LINEAGEBOX_CONFIG", str(cfg))
    monkeypatch.delenv("LINEAGEBOX_DATA_DIR", raising=False)
    monkeypatch.delenv("LINEAGEBOX_SETUP", raising=False)
    assert not setup.first_start()                    # from source: never
    monkeypatch.setenv("LINEAGEBOX_SETUP", "wizard")   # the image's (its Dockerfile)
    assert setup.first_start()
    assert health.main() == 0                         # healthy while the wizard is all there is
    called = {}
    monkeypatch.setattr(server, "serve", lambda *a, **k: called.update(args=a, kw=k))
    cli.main(["serve", "--host", "0.0.0.0", "--port", "8000"])
    assert called["args"] == (False, "0.0.0.0", 8000) and called["kw"] == {"first": True}
    monkeypatch.setenv("LINEAGEBOX_SETUP", "done")     # the wizard's file, and compose.manual.yaml
    assert not setup.first_start()
    monkeypatch.setenv("LINEAGEBOX_SETUP", "wizard")
    (tmp_path / "data").mkdir()                       # a compose file from before the wizard mounts its catalog folder
    assert not setup.first_start()


# ---- the file
def test_the_usual_answers_make_the_repository_compose_files_services(tmp_path):
    p = plan()
    assert errors(p) == {}
    c = config(compose.render(p), tmp_path)
    assert set(c["services"]) == {"web", "worker", "copies", "updater"}
    web, worker, copies = c["services"]["web"], c["services"]["worker"], c["services"]["copies"]
    for s in (web, worker, copies):
        assert s["image"] == "ghcr.io/mutilator/lineagebox:latest"
        assert s["environment"]["LINEAGEBOX_SETUP"] == "done"   # the image starts LineageBox, not its wizard
        assert s["user"] == "1026:100"
        assert s["cap_drop"] == ["ALL"] and "no-new-privileges:true" in s["security_opt"]
        assert s["environment"]["TZ"] == "Europe/Berlin"
        assert s["environment"]["LINEAGEBOX_OLLAMA_ENABLED"] == "false"
        mounts = {m["target"]: m for m in s["volumes"]}
        assert mounts["/data"]["source"] == "/volume1/docker/lineagebox/data"
        assert mounts["/photos/local"]["source"] == "/volume1/photo"
        assert mounts["/photos/local"]["bind"]["create_host_path"] is False
    assert {m["target"]: m.get("read_only", False) for m in worker["volumes"]}["/photos/local"] is True
    assert not {m["target"]: m.get("read_only", False) for m in web["volumes"]}["/photos/local"]
    assert web["ports"][0]["published"] == "8000" and web["ports"][0]["host_ip"] == "0.0.0.0"
    assert web["command"] == ["serve", "--host", "0.0.0.0", "--port", "8000"]
    updater = c["services"]["updater"]
    assert updater["network_mode"] == "none" and updater["environment"] == {"PUID": "1026", "PGID": "100"}
    assert {m["target"]: m["source"] for m in updater["volumes"]} == {
        "/var/run/docker.sock": "/var/run/docker.sock", "/update": "/volume1/docker/lineagebox/data/update"}


def test_values_reach_docker_exactly_as_typed(tmp_path):
    odd = 'Großmutter\'s "box" $HOME ${X} \\ end'
    p = plan(about=odd, sources=[{"kind": "folder", "name": "Oma's Fotos", "path": "/volume1/Fotos von Oma/$1 \"a\""}])
    assert errors(p) == {}
    c = config(compose.render(p), tmp_path)
    web = c["services"]["web"]
    assert web["environment"]["LINEAGEBOX_LIBRARY_ABOUT"] == odd
    assert {m["target"]: m["source"] for m in web["volumes"]}["/photos/Oma's Fotos"] == '/volume1/Fotos von Oma/$1 "a"'


def test_quote_inner_escapes_what_yaml_and_compose_would_read():
    assert compose.quote_inner('a"b\\c$d\ne\u2028') == 'a\\"b\\\\c$$d\\u000ae\\u2028'
    assert compose.quote("plain") == '"plain"'


@pytest.mark.skipif(not NODE, reason="node isn't installed")
def test_the_page_escapes_passwords_as_the_server_does():
    """setup.js's quoteInner, run in node, against compose.quote_inner, for the passwords people have."""
    js = (ROOT / "lineagebox/setup/static/setup.js").read_text(encoding="utf-8")
    body = re.search(r"function quoteInner\(text\) \{.*?\n\}", js, re.S).group(0)
    samples = ['pa$$w"rd', "back\\slash", "tab\tnew\nline", "ünïcødé €", "\x7f\x85\u2028\ufeff", "${HOME}", "😀"]
    out = subprocess.run([NODE, "-e", body + "\nprocess.stdout.write(JSON.stringify(JSON.parse(process.argv[1])"
                          ".map(quoteInner)))", json.dumps(samples)], capture_output=True, text=True, encoding="utf-8",
                         timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [compose.quote_inner(s) for s in samples]


def test_a_share_is_a_docker_volume_and_its_password_is_filled_in_later(tmp_path):
    share = {"kind": "smb", "name": "Grandma's PC", "server": r"\\192.168.1.30\Pictures", "username": "anna",
             "has_password": True, "writable": False}
    p = plan(sources=[answers()["sources"][0], share])
    assert errors(p) == {}
    s = p.sources[1]
    assert (s.server, s.share, s.volume, s.target) == ("192.168.1.30", "Pictures", "smb-grandma-s-pc",
                                                       "/photos/Grandma's PC")
    page = compose.render(p)
    assert compose.secret(1) in page and "password=@@password:1@@" in page
    saved = compose.render(p, {1: 'se"cr$t'})
    assert compose.secret(1) not in saved
    c = config(saved, tmp_path)
    opts = c["volumes"]["smb-grandma-s-pc"]["driver_opts"]
    assert opts["device"] == "//192.168.1.30/Pictures" and opts["type"] == "cifs"
    assert opts["o"].startswith('username=anna,password=se"cr$t,vers=3.0,uid=1026,gid=100')
    for name in ("web", "worker", "copies"):   # read-only everywhere, as asked
        mounts = {m["target"]: m for m in c["services"][name]["volumes"]}
        assert mounts["/photos/Grandma's PC"]["read_only"] is True
    assert c["services"]["web"]["environment"]["LINEAGEBOX_WEB_NETWORK_PATHS"] == \
        "Grandma's PC=\\\\192.168.1.30\\Pictures"


@pytest.mark.parametrize("server, share, expected", [
    ("//nas/photos", "", ("nas", "photos")), ("smb://nas/photos/family", "", ("nas", "photos/family")),
    ("nas", "\\photos\\", ("nas", "photos")), (r"\\nas", "photos", ("nas", "photos"))])
def test_shares_are_understood_however_they_are_pasted(server, share, expected):
    assert compose.smb_parts(server, share) == expected


def test_a_guest_share_needs_no_login():
    p = plan(sources=[{"kind": "smb", "name": "nas", "server": "nas", "share": "public"}])
    assert 'o: "guest,vers=3.0' in compose.render(p)
    assert p.problems == []


def test_half_a_login_is_questioned():
    """A page reloaded has forgotten its passwords, and no other answer."""
    share = {"kind": "smb", "name": "nas", "server": "nas", "share": "photos"}
    p = plan(sources=[{**share, "username": "anna", "has_password": False}])
    assert "anna,password=," in compose.render(p)
    assert "no password for anna" in warnings(p)["sources.0.password"] and errors(p) == {}   # some have none
    p = plan(sources=[{**share, "has_password": True}])
    assert 'o: "guest,' in compose.render(p) and "no user name" in warnings(p)["sources.0.username"]
    assert plan(sources=[{**share, "username": "anna", "has_password": True}]).problems == []


def test_a_source_can_have_a_name_the_file_uses_itself(tmp_path):
    sources = [{"kind": "folder", "name": "LineageBox", "path": "/volume1/a"},
               {"kind": "smb", "name": "catalog", "server": "nas", "share": "photos"}]
    p = plan(sources=sources)
    assert errors(p) == {}
    text = compose.render(p)
    keys = re.findall(r"^([\w-]+):", text, re.M)
    assert len(keys) == len(set(keys))
    mounts = {m["target"]: m["source"] for m in config(text, tmp_path)["services"]["web"]["volumes"]}
    assert mounts["/photos/LineageBox"] == "/volume1/a" and mounts["/data"] == "/volume1/docker/lineagebox/data"
    assert "/photos/catalog" in mounts


def test_more_sources_than_the_file_takes_are_not_dropped_quietly():
    many = [{"kind": "folder", "name": f"p{i}", "path": f"/volume1/p{i}"} for i in range(compose.MAX_SOURCES + 2)]
    assert errors(plan(sources=many[:compose.MAX_SOURCES])) == {}
    assert "14" in errors(plan(sources=many))["sources"]


def test_a_catalog_folder_with_a_colon_in_its_path(tmp_path):
    """Docker splits "source:target" at colons, and can't make a folder with one: the updater's is written out, and is
    one of those to make."""
    p = plan(data="/mnt/tank/photos:catalog")
    updater = config(compose.render(p), tmp_path)["services"]["updater"]
    assert {m["target"]: m["source"] for m in updater["volumes"]} == {
        "/var/run/docker.sock": "/var/run/docker.sock", "/update": "/mnt/tank/photos:catalog/update"}
    assert compose.folders_to_make(p) == ["/mnt/tank/photos:catalog", "/mnt/tank/photos:catalog/update"]
    assert compose.folders_to_make(plan(data="C:/lineagebox/data")) == ["C:/lineagebox/data"]   # a drive's isn't one


def test_ai_helpers_in_docker_and_elsewhere(tmp_path):
    p = plan(ollama={"where": "docker", "gpu": "nvidia"}, whisper={"where": "docker", "model": "ggml-small.bin",
                                                                   "language": "de"})
    c = config(compose.render(p), tmp_path)
    env = c["services"]["web"]["environment"]
    assert env["LINEAGEBOX_OLLAMA_URL"] == "http://ollama:11434" and env["LINEAGEBOX_WHISPER_URL"] == "http://whisper:9300"
    assert env["LINEAGEBOX_WHISPER_LANGUAGE"] == "de"
    assert c["services"]["ollama"]["deploy"]["resources"]["reservations"]["devices"][0]["driver"] == "nvidia"
    assert c["services"]["whisper"]["command"] == ["--model", "ggml-small.bin"]
    assert c["services"]["whisper"]["image"] == "ghcr.io/mutilator/lineagebox-whisper:latest"
    p = plan(ollama={"where": "remote", "url": "192.168.1.10"}, whisper={"where": "remote", "url": "pc:9300/"})
    assert (p.ollama_url, p.whisper_url) == ("http://192.168.1.10:11434", "http://pc:9300")
    p = plan(ollama={"where": "docker", "gpu": "amd"})
    text = compose.render(p)
    assert f"ollama/ollama:{compose.OLLAMA_VERSION}-rocm" in text and "/dev/kfd" in text
    assert "LINEAGEBOX_OLLAMA_URL" not in compose.render(plan()) and "ollama:" not in compose.render(plan())


@pytest.mark.parametrize("url, wrong", [
    ("192.0.2.10", ""), ("http://192.0.2.10:11434/", ""), ("https://ai.example.com:443", ""), ("[fd00::5]:11434", ""),
    ("http://192.0.2.10:11434/v1", "nothing after them"), ("http://192.0.2.10:11434/api", "nothing after them"),
    ("http://192.0.2.10:11434/?x", "nothing after them"), ("192.0.2.10:114344", "port"), ("192.0.2.10 11434", "space"),
    ("", "Give the address")])
def test_a_helpers_address_is_one_lineagebox_starts_with(url, wrong, tmp_path, monkeypatch):
    p = plan(ollama={"where": "remote", "url": url}, whisper={"where": "remote", "url": url})
    for where, name in (("ollama.url", "LINEAGEBOX_OLLAMA_URL"), ("whisper.url", "LINEAGEBOX_WHISPER_URL")):
        if wrong:
            assert wrong in errors(p)[where]
        else:
            assert where not in errors(p)
            monkeypatch.setenv(name, re.search(name + r': "(.*)"', compose.render(p))[1])
    (tmp_path / "config.toml").write_text('media_root = "/photos"\ndata_dir = "/data"\n', encoding="utf-8")
    settings.load(tmp_path / "config.toml")   # refuses to start with one it can't use
    assert server.check_service("ollama", "192.0.2.10:11434/v1")["text"] == errors(plan(
        ollama={"where": "remote", "url": "192.0.2.10:11434/v1"}))["ollama.url"]


def test_host_networking_for_routers(tmp_path):
    p = plan(system="openwrt", host_network=True, host_address="192.168.1.1", port=8080,
             ollama={"where": "docker"}, whisper={"where": "docker"})
    assert errors(p) == {}
    c = config(compose.render(p), tmp_path)
    web = c["services"]["web"]
    assert web["network_mode"] == "host" and "ports" not in web and "extra_hosts" not in web
    assert web["command"] == ["serve", "--host", "192.168.1.1", "--port", "8080"]
    assert web["environment"]["LINEAGEBOX_OLLAMA_URL"] == "http://127.0.0.1:11434"
    assert c["services"]["ollama"]["ports"][0]["host_ip"] == "127.0.0.1"
    assert "host_address" in errors(plan(host_network=True, host_address="router"))


def test_photos_of_several_owners_run_as_root_with_three_powers(tmp_path):
    c = config(compose.render(plan(root=True, puid=1026)), tmp_path)
    for name in ("web", "worker", "copies"):
        s = c["services"][name]
        assert s["user"] == "0:0" and sorted(s["cap_add"]) == ["CHOWN", "DAC_OVERRIDE", "FOWNER"]


def test_one_version_and_no_updater():
    text = compose.render(plan(version="v1.10.3", updater=False))
    assert "ghcr.io/mutilator/lineagebox:1.10.3" in text and "updater" not in text.split("services:")[1]
    assert "version" in errors(plan(version="newest"))


def test_network_paths_from_the_nas_name():
    p = plan(host_name="mynas", sources=[{"kind": "folder", "name": "local", "path": "/volume1/photo/Family"}])
    assert p.network_paths == {"local": "\\\\mynas\\photo\\Family"}
    assert plan().network_paths == {}   # no name, no guess
    assert plan(host_name="mynas", network_paths={"local": r"\\other\x"}).network_paths == {"local": r"\\other\x"}


# ---- what is wrong
def test_what_people_get_wrong_is_said_beside_it():
    assert "data" in errors(plan(data="/volume1/photo/lineagebox"))   # the catalog inside the photos
    assert "sources.1.name" in errors(plan(sources=[{"kind": "folder", "name": "local", "path": "/a"},
                                                    {"kind": "folder", "name": "Local", "path": "/b"}]))
    assert "sources.0.name" in errors(plan(sources=[{"kind": "folder", "name": "a/b", "path": "/a"}]))
    assert "sources.0.name" in errors(plan(sources=[{"kind": "folder", "name": "Photos-Removed", "path": "/a"}]))
    assert "sources.1.path" in errors(plan(sources=[{"kind": "folder", "name": "a", "path": "/v/photo"},
                                                    {"kind": "folder", "name": "b", "path": "/v/photo/2012"}]))
    assert "sources.0.path" in errors(plan(sources=[{"kind": "folder", "name": "a", "path": "photos"}]))
    assert "sources.0.username" in errors(plan(sources=[{"kind": "smb", "name": "n", "server": "s", "share": "x",
                                                         "username": "a,b"}]))
    assert "sources" in errors(plan(sources=[]))
    assert "tz" in errors(plan(tz="Berlin time"))
    assert "port" in errors(plan(port=70000))
    assert "puid" in errors(plan(puid="anna"))
    assert errors(plan(sources=[{"kind": "folder", "name": "local", "path": "./photos"}], data="./data")) == {}
    assert plan(data="/volume1/photo/../docker/x/").data == "/volume1/docker/x"   # worked out before it is compared
    assert "data" in errors(plan(data="/volume1/docker/lineagebox/../../photo/catalog"))
    assert plan(data='"D:\\LineageBox\\data"').data == "D:/LineageBox/data"


def test_machines_that_cant_run_it_are_said_so():
    assert "32-bit" in errors(plan(model="DS218j"))["model"]
    assert "Container Manager" in warnings(plan(model="DS218"))["model"]
    assert "memory" in warnings(plan(model="DS220j"))["model"]
    assert "ollama.where" in warnings(plan(model="DS224+", ollama={"where": "docker"}))
    assert "model" not in errors(plan(model="DS920+")) | warnings(plan(model="DS920+"))


def test_root_without_the_root_choice_is_questioned_but_not_when_rootless():
    assert "puid" in warnings(plan(puid=0, pgid=0))
    assert "puid" not in warnings(plan(system="rootless", puid=0, pgid=0))


def test_the_steps_say_how_to_start_it_on_that_machine():
    p = plan(host_name="mynas", sources=[{"kind": "folder", "name": "local", "path": "/volume1/photos", "new": True,
                                          "size_gb": 750}])
    steps = compose.steps(p)
    titles = [s["title"] for s in steps]
    assert titles[0].startswith("Make the shared folder") and "750 GB" in " ".join(steps[0]["lines"])
    folders = next(s for s in steps if s["code"].startswith("sudo mkdir"))
    assert "/volume1/photos" not in folders["code"]   # the NAS makes that one, as a shared folder
    assert "sudo chown 1026:100 /volume1/docker/lineagebox/data" in folders["code"]
    start = next(s for s in steps if s["title"] == "Start LineageBox")
    assert any("Container Manager" in line for line in start["lines"])
    assert "http://mynas:8000" in steps[-1]["lines"][0]
    no_size = compose.steps(plan(sources=[{"kind": "folder", "name": "l", "path": "/volume1/photos", "new": True}]))
    assert not any("{size}" in line or "quota" in line for line in no_size[0]["lines"])
    there = compose.steps(p, ["/volume1/docker/lineagebox/data"])   # made already, and LineageBox's
    assert [s["title"] for s in there] == [t for t in titles if t != "Make the catalog folder"]


def home_plan(system, folder="~/lineagebox", **changes):
    """A Mac, a Windows PC or rootless Docker, with everything new in one folder."""
    return plan(system=system, install_dir=folder, data=f"{folder}/data", puid=0, pgid=0, sources=[
        {"kind": "folder", "name": "local", "new": True, "path": f"{folder}/photos"}], **changes)


@pytest.mark.parametrize("system", ["docker-desktop-mac", "rootless"])
@pytest.mark.parametrize("folder", ["~/lineagebox", "~/Oma's $HOME"])
def test_the_steps_make_and_open_the_folders_the_file_names(system, folder, tmp_path):
    """The commands, run in a shell in a home folder of their own: docker compose takes ~ in the file for that."""
    sh = shutil.which("sh")
    if not sh:
        pytest.skip("no shell")
    p = home_plan(system, folder)
    assert errors(p) == {}
    code = "\n".join(s["code"] for s in compose.steps(p) if s["code"])
    assert "chown" not in code   # the folders are theirs already, and only root could give them to anyone else
    home = tmp_path / "home"
    home.mkdir()
    script = f'HOME="$PWD"\ndocker() {{ pwd > "$HOME/started-in"; }}\n{code}\n'
    r = subprocess.run([sh, "-c", script], cwd=home, capture_output=True, text=True, timeout=60)
    name = folder[2:]
    assert sorted(f.relative_to(home).as_posix() for f in home.rglob("*") if f.is_dir()) == [
        name, f"{name}/data", f"{name}/photos"], r.stderr
    assert (home / "started-in").read_text(encoding="utf-8").strip().endswith(f"/home/{name}")


def test_the_steps_on_a_pc_or_a_mac_are_for_its_own_terminal():
    windows = home_plan("docker-desktop-windows", "C:/lineagebox")
    steps = compose.steps(windows)
    assert steps[0]["code"] == 'mkdir -Force "C:/lineagebox/data"\nmkdir -Force "C:/lineagebox/photos"'
    assert steps[0]["lines"][-1].endswith("In PowerShell:")
    windows.in_place = "save"
    mac = home_plan("docker-desktop-mac")
    for p in (windows, mac):
        said = json.dumps(compose.steps(p))
        assert "SSH" not in said and "sudo" not in said
        assert "http://localhost:8000" in said and "http://localhost:8000" in compose.render(p)
        assert "puid" not in warnings(p)   # root is Docker Desktop's own, not the computer's
    assert "in PowerShell, in that folder:" in json.dumps(compose.steps(windows))
    assert compose.shell("C:/a$b", windows=True) == "'C:/a$b'"


def test_the_page_quotes_paths_as_the_steps_do(tmp_path):
    paths = ["/opt/lineagebox", "~/lineagebox", "~/My Photos", "/srv/Oma's $HOME", "/srv/Fotos für Anna", "/a:b"]
    got = page_js(f"say({json.dumps(paths)}.map(shell));", hosted_info(), tmp_path)
    assert got == [compose.shell(p) for p in paths]


# ---- the machine, through /host
@pytest.fixture
def nas(tmp_path):
    """A Synology's root as the setup container sees it at /host."""
    root = tmp_path / "host"
    (root / "etc.defaults").mkdir(parents=True)
    (root / "etc").mkdir()
    (root / "etc.defaults/synoinfo.conf").write_text('company_title="Synology"\nupnpmodelname="DS920+"\n')
    (root / "etc/hostname").write_text("mynas\n")
    (root / "etc/passwd").write_text("root:x:0:0::/root:/bin/sh\nadmin:x:1024:100::/var/services/homes/admin:/sbin/"
                                     "nologin\nanna:x:1026:100::/var/services/homes/anna:/bin/sh\n")
    (root / "etc/group").write_text("root:x:0:\nusers:x:100:\nadministrators:x:101:admin,anna\n")
    for d in ("volume1/photo/2012", "volume1/photo/@eaDir", "volume1/docker/lineagebox", "proc", "sys"):
        (root / d).mkdir(parents=True)
    return root


def test_the_nas_and_its_people_are_recognized(nas):
    seen = hostlib.Host(nas, nas / "nothing").detect(SYSTEMS)
    assert (seen["system"], seen["model"], seen["host_name"]) == ("synology", "DS920+", "mynas")
    anna = next(u for u in seen["users"] if u["name"] == "anna")
    assert (anna["uid"], anna["gid"], anna["group"]) == (1026, 100, "users")
    assert anna["groups"] == [{"gid": 101, "name": "administrators"}]
    assert [u["name"] for u in seen["users"]] == ["admin", "anna"]   # not root
    assert seen["install_dir"] is None and seen["can_save"] is False


@pytest.fixture
def docker_desktop(tmp_path):
    """/host on Docker Desktop: its own small Linux, with the computer's folders somewhere in it."""
    def make(folder):
        root = tmp_path / "desktop"
        for d in ("etc", "host_mnt", folder):
            (root / d).mkdir(parents=True, exist_ok=True)
        (root / "etc/os-release").write_text('PRETTY_NAME="Docker Desktop"')
        (root / "etc/hostname").write_text("debuerreotype\n")
        (root / "etc/timezone").write_text("Etc/UTC\n")
        (root / "etc/passwd").write_text("root:x:0:0::/root:/bin/sh\nvm:x:1000:1000::/home/vm:/bin/sh\n")
        install = root / folder
        info = tmp_path / "mountinfo"
        info.write_text(f"20 1 0:69 / {root.as_posix()} ro - overlay overlay rw\n"
                        f"30 1 0:69 /{folder} {install.as_posix()} rw - overlay overlay rw\n")
        return hostlib.Host(root, install, info)
    return make


@pytest.mark.parametrize("folder, system, install_dir", [
    ("mnt/host/c/Users/anna/lineagebox", "docker-desktop-windows", "C:/Users/anna/lineagebox"),
    ("host_mnt/c/lineagebox", "docker-desktop-windows", "C:/lineagebox"),
    ("host_mnt/Users/anna/lineagebox", "docker-desktop-mac", "/Users/anna/lineagebox"),
    ("mnt/host/wsl/docker-desktop-bind-mounts/1234", "", None), ("home", "", None)])
def test_docker_desktops_own_linux_isnt_taken_for_the_computer(docker_desktop, folder, system, install_dir):
    seen = docker_desktop(folder).detect(SYSTEMS)
    assert (seen["docker_desktop"], seen["system"], seen["install_dir"]) == (True, system, install_dir)
    assert (seen["host_name"], seen["tz"], seen["users"], seen["install_owner"]) == ("", "", [], None)


def test_docker_desktop_has_a_folder_in_several_places(docker_desktop):
    """The one that gives the computer's own path counts, wherever it is among them."""
    h = docker_desktop("host_mnt/Users/anna/lineagebox")
    first = h.root / "run"
    first.mkdir()
    root = h.root.as_posix()
    h.mountinfo.write_text(f"20 1 0:69 /Users {first.as_posix()} ro - virtiofs virtiofs rw\n"
                           f"21 1 0:69 /Users {root}/host_mnt/Users ro - virtiofs virtiofs rw\n"
                           f"30 1 0:69 /Users/anna/lineagebox {h.install.as_posix()} rw - virtiofs virtiofs rw\n")
    stat = os.stat
    same = [h.install, first / "anna" / "lineagebox"]
    with pytest.MonkeyPatch.context() as m:
        m.setattr(hostlib.os, "stat", lambda p, **o: stat(h.install if Path(p) in same else p, **o))
        assert h.install_dir() == "/Users/anna/lineagebox"


def test_on_docker_desktop_it_looks_at_no_folder_and_saves_in_its_own(docker_desktop, monkeypatch, capsys):
    h = docker_desktop("mnt/host/c/lineagebox")
    c = TestClient(server.create_app(host=h, key="k", first=True))
    k = {"x-setup-key": "k"}
    info = c.get("/api/info", headers=k).json()
    assert not info["can_browse"] and info["can_check"] and info["can_save"]   # Check asks the network, not folders
    asked = []
    monkeypatch.setattr(server.httpx, "get", lambda url, **o: asked.append(url) or server.httpx.Response(200, json={}))
    monkeypatch.setattr(hostlib, "gateway", lambda: "172.17.0.1")   # Docker's Linux, here, and not the computer
    done = c.post("/api/check", headers=k, json={"kind": "ollama", "url": "host.docker.internal"}).json()
    server.check_service("ollama", "host.docker.internal")   # the machine itself, on Linux
    assert done["ok"] and asked == [f"http://{x}:11434/api/version" for x in ("host.docker.internal", "172.17.0.1")]
    assert c.get("/api/browse", headers=k).status_code == 404
    a = answers(system="docker-desktop-windows", install_dir="C:/lineagebox", data="C:/lineagebox/data",
                sources=[{"kind": "folder", "name": "local", "path": "D:/Photos"},
                         {"kind": "folder", "name": "mac", "path": "/Users/anna/Pictures"}])
    assert c.post("/api/compose", headers=k, json={"answers": a}).json()["problems"] == []   # not "no such folder"
    done = c.post("/api/save", headers=k, json={"answers": a}).json()
    assert done["saved"] == "C:/lineagebox/compose.yaml" and (h.install / "data").is_dir()
    assert done["made"] == [{"path": "C:/lineagebox/data", "new": True}]

    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: None)
    monkeypatch.setattr(hostlib, "Host", lambda *a: h)
    server.serve(port=8000, idle_minutes=0, first=True)
    said = capsys.readouterr().out
    assert "http://localhost:8000/?key=" in said and "debuerreotype" not in said and "you type the paths" in said


def test_folders_are_browsed_without_the_systems_own(nas):
    h = hostlib.Host(nas, nas / "nothing")
    top = h.browse("/")
    assert [f["name"] for f in top["folders"]] == ["volume1"]   # not proc or sys
    photo = h.browse("/volume1/photo")
    assert [f["name"] for f in photo["folders"]] == ["2012"] and photo["parent"] == "/volume1"
    assert photo["exists"] and "free_gb" in photo
    assert "error" in h.browse("/volume1/nothing")
    assert h.browse("/volume1/photo/2012")["folders"][0:] == []


def test_links_are_followed_inside_the_machines_root(nas):
    try:
        (nas / "share").mkdir()
        os.symlink("/volume1/photo", nas / "share" / "Photos")   # QNAP's /share/Photos, an absolute link
        os.symlink("../../etc", nas / "volume1" / "up")
    except OSError:
        pytest.skip("this system won't make symbolic links")
    h = hostlib.Host(nas, nas / "nothing")
    assert h.inside("/share/Photos/2012") == nas / "volume1" / "photo" / "2012"
    assert h.inside("/volume1/up/hostname") == nas / "etc" / "hostname"
    assert h.inside("/../../../etc") == nas / "etc"   # never above the root
    assert h.inside("relative") is None


def test_where_the_setup_was_started_is_found_from_the_mounts(nas, tmp_path):
    install = nas / "volume1" / "docker" / "lineagebox"   # the same folder, seen at /install and under /host
    info = tmp_path / "mountinfo"
    info.write_text(f"20 1 0:50 / {nas.as_posix()} ro - ext4 /dev/md0 ro\n"
                    f"21 20 0:51 / {nas.as_posix()}/volume1 ro - btrfs /dev/md2 ro\n"
                    f"22 20 0:60 / {nas.as_posix()}/volume1/old\\040share ro - cifs //old/share ro\n"
                    f"30 1 0:51 /docker/lineagebox {install.as_posix()} rw - btrfs /dev/md2 rw\n")
    h = hostlib.Host(nas, install, info)
    assert h.install_dir() == "/volume1/docker/lineagebox"
    assert h.fs_type("/volume1/photo") == "btrfs" and h.fs_type("/etc") == "ext4"
    assert h.fs_type("/volume1/old share/x") == "cifs" and h.is_network("/volume1/old share")
    assert hostlib.Host(nas, nas / "elsewhere", info).install_dir() is None


def test_who_can_write_by_the_permissions():
    st = SimpleNamespace(st_uid=1026, st_gid=100, st_mode=0o40750)
    assert hostlib.writable(st, 1026, 1) and not hostlib.writable(st, 1027, 100)
    assert hostlib.writable(SimpleNamespace(st_uid=0, st_gid=100, st_mode=0o40770), 1027, 100)
    assert hostlib.writable(st, 0, 0)
    assert hostlib.readable(SimpleNamespace(st_uid=1026, st_gid=100, st_mode=0o40750), 1027, 100)
    assert not hostlib.readable(SimpleNamespace(st_uid=1026, st_gid=100, st_mode=0o40700), 1027, 100)


@pytest.mark.parametrize("mode, writes, said", [
    (0o40700, True, "find no photos there"), (0o40700, False, "find no photos there"),
    (0o40755, True, "Cleanup, uploads and 720p copies"), (0o40755, False, None)])
def test_a_photo_folder_its_user_cant_read_is_said(nas, monkeypatch, mode, writes, said):
    st = SimpleNamespace(st_uid=1026, st_gid=100, st_mode=mode)
    look = hostlib.Host.look
    monkeypatch.setattr(hostlib.Host, "look", lambda self, path, uid=None, gid=None, names=None: {
        **look(self, path, uid, gid, names), "uid": 1026, "gid": 100,
        "readable": hostlib.readable(st, uid, gid), "writable": hostlib.writable(st, uid, gid)})
    p = plan(puid=1027, pgid=1027, sources=[{"kind": "folder", "name": "local", "path": "/volume1/photo",
                                             "writable": writes}])
    problems = [x.text for x in server.look_at_folders(hostlib.Host(nas, nas / "nothing"), p)
                if x.field == "sources.0.path"]
    assert [said in text for text in problems] == ([True] if said else [])


def test_mountinfo_paths_with_spaces():
    m = hostlib.mounts("36 35 98:0 / /host/My\\040Photos rw - cifs //nas/p rw\nnonsense\n")
    assert m == [{"dev": "98:0", "root": "/", "point": "/host/My Photos", "fstype": "cifs"}]


# ---- the page's own part (setup.js)
FAKE_SERVER = """
let up = true, sent = null;
fetch = async (path, o) => {
  if (!up) throw new TypeError("Failed to fetch");
  sent = JSON.parse(o.body).answers;
  return { ok: true, status: 200, json: async () => ({ compose: `port ${sent.port}`, problems: [], steps: [] }) };
};
"""


def test_the_page_gives_no_file_older_than_the_answers(tmp_path):
    """The wizard stops itself once it goes unused: what it said last isn't what was typed since."""
    got = page_js(FAKE_SERVER + """
schedule(true);
const first = [await settle(), R.compose, errors().length];
up = false;
A.port = 8123;
schedule();
const down = [await settle(), errors().map((p) => p.text).join(" ")];
up = true;
say([first, down, [await settle(), R.compose, errors().length]]);
""", hosted_info(), tmp_path)
    assert got[0] == [True, "port 8000", 0] and got[2] == [True, "port 8123", 0]
    assert got[1][0] is False and "doesn't answer" in got[1][1]   # Download, Copy and Save stop at an error


def test_an_answer_changed_while_the_page_asks_is_asked_again(tmp_path):
    got = page_js(FAKE_SERVER + """
schedule(true);
const asking = refresh();
A.port = 8123;
schedule();
await asking;
const between = dirty;
say([between, await settle(), R.compose]);
""", hosted_info(), tmp_path)
    assert got == [True, True, "port 8123"]


def test_a_typed_network_path_stays_with_its_source(tmp_path):
    path = r"\\nas\fam"
    got = page_js(f"const typed = {json.dumps(path)};" + """
const src = A.sources[0];
src.network_path = typed;
src.name = "";
const cleared = payload().network_paths;
src.name = "Family ";
say([cleared, payload().network_paths]);
""", hosted_info(), tmp_path)
    assert got == [{"local": path}, {"Family": path}]   # as compose.read names them


def test_a_new_photos_folder_follows_lineageboxs_until_it_is_typed(tmp_path):
    got = page_js("""
applySystem("linux");
const move = (dir) => { set("install_dir", dir); changed("install_dir", dir); return [A.data, A.sources[0].path]; };
const seen = [move("/srv/lb/")];
set("sources.0.path", "/srv/photos");
changed("sources.0.path", "/srv/photos");
seen.push(move("/srv/other"));
A.sources = [{ ...newSource("folder"), name: "photos", path: "/srv/old", _t: { path: true } }];   // the first is removed
move("/srv/lb");
say([...seen, [A.sources[0].name, A.sources[0].path]]);
""", hosted_info(), tmp_path)
    assert got[:2] == [["/srv/lb/data", "/srv/lb/photos"], ["/srv/other/data", "/srv/photos"]]
    assert got[2] == ["photos", "/srv/old"]   # nothing else of a source follows it


def test_the_page_starts_on_a_user_the_machine_has(tmp_path):
    people = [{"uid": 1026, "gid": 1026, "name": "anna"}, {"uid": 1027, "gid": 100, "name": "ben"}]
    ask = [[SYSTEMS["linux"], {"users": people}], [SYSTEMS["linux"], {"users": [{"uid": 1000, "gid": 100}]}],
           [SYSTEMS["linux"], {}], [SYSTEMS["openwrt"], {"users": people}],
           [SYSTEMS["linux"], {"users": people, "install_owner": {"uid": 1027, "gid": 100}}]]
    got = page_js(f"say({json.dumps(ask)}.map(([s, d]) => {{ const u = firstUser(s, d); return [u.uid, u.gid]; }}));",
                  hosted_info(), tmp_path)
    assert got == [[1026, 1026], [1000, 100], [1000, 1000], [0, 0], [1027, 100]]


# ---- the server
def test_a_request_that_doesnt_say_its_length_is_counted_too():
    c = TestClient(server.create_app(hosted=True))

    def pieces(text, size=1000):
        for i in range(0, len(text), size):
            yield text[i:i + size].encode()

    whole = json.dumps({"answers": answers()})
    made = c.post("/api/compose", content=pieces(whole))
    assert "content-length" not in made.request.headers and made.status_code == 200
    padded = json.dumps({"answers": answers(), "more": "x" * server.MAX_BODY})
    assert c.post("/api/compose", content=pieces(padded)).status_code == 413
    odd = answers(whisper={"where": "docker", "model": []})   # not a name at all: the usual model
    assert compose.Plan().whisper_model in c.post("/api/compose", json={"answers": odd}).json()["compose"]


def test_hosted_it_only_makes_files():
    c = TestClient(server.create_app(hosted=True))
    page = c.get("/")
    assert page.status_code == 200 and "script-src 'self'" in page.headers["content-security-policy"]
    assert c.get("/static/setup.js").status_code == 200
    info = c.get("/api/info").json()
    assert info["mode"] == "hosted" and not info["can_browse"] and not info["can_save"] and info["detected"] is None
    assert not info["locked"] and not info["first"]
    assert any(s["id"] == "synology" for s in info["systems"])
    made = c.post("/api/compose", json={"answers": answers()})
    assert made.status_code == 200 and made.headers["cache-control"] == "no-store"
    body = made.json()
    assert body["compose"].startswith("# LineageBox") and body["problems"] == [] and body["steps"]
    assert c.get("/api/browse").status_code == 404
    assert c.post("/api/save", json={"answers": answers()}).status_code == 404
    assert c.post("/api/check", json={"kind": "ollama", "url": "localhost"}).status_code == 404
    assert c.post("/api/compose", content="x" * 70000, headers={"content-type": "application/json"}).status_code == 413
    assert c.post("/api/compose", content="[1]", headers={"content-type": "application/json"}).status_code == 400


def test_on_a_machine_it_wants_its_key_to_look(nas):
    c = TestClient(server.create_app(host=hostlib.Host(nas, nas / "nothing"), key="k3y"))
    assert c.get("/").status_code == 200   # the page itself is nothing
    missing = answers(sources=[{"kind": "folder", "name": "local", "path": "/volume1/nothing"}])
    for given in ({}, {"x-setup-key": "wrong"}):   # without its key: files from answers, as the hosted one makes
        info = c.get("/api/info", headers=given).json()
        assert info["locked"] and info["wrong_key"] == bool(given)
        assert info["detected"] is None and not info["can_browse"] and not info["can_save"]
        assert c.get("/api/browse?path=/", headers=given).status_code == 401
        assert c.post("/api/check", headers=given, json={"kind": "ollama", "url": "localhost"}).status_code == 401
        made = c.post("/api/compose", headers=given, json={"answers": missing}).json()
        assert made["compose"].startswith("# LineageBox") and not made["problems"]   # nothing of the machine
    k = {"x-setup-key": "k3y"}
    info = c.get("/api/info", headers=k).json()
    assert info["mode"] == "local" and info["can_browse"] and info["detected"]["system"] == "synology"
    assert not info["locked"]
    assert [f["name"] for f in c.get("/api/browse?path=/volume1", headers=k).json()["folders"]] == ["docker", "photo"]
    said = c.post("/api/compose", headers=k, json={"answers": answers(sources=[{"kind": "folder", "name": "local",
                                                                                "path": "/volume1/nothing"}])}).json()
    assert any(p["field"] == "sources.0.path" and "no folder" in p["text"] for p in said["problems"])


def test_save_writes_the_file_and_the_catalog_folder(nas, tmp_path):
    install = nas / "volume1" / "docker" / "lineagebox"
    c = TestClient(server.create_app(host=hostlib.Host(nas, install, tmp_path / "no-mountinfo"), key="k"))
    k = {"x-setup-key": "k"}
    share = {"kind": "smb", "name": "nas", "server": "pc", "share": "p", "username": "anna", "has_password": True}
    a = answers(sources=[answers()["sources"][0], share])
    done = c.post("/api/save", headers=k, json={"answers": a, "secrets": {"1": "s3cret$"}}).json()
    assert done["saved"] == "/volume1/docker/lineagebox/compose.yaml" and done["kept"] is None
    assert done["made"] == [{"path": "/volume1/docker/lineagebox/data", "new": True}] and done["todo"] == []
    assert done["not_given"] == []
    text = (install / "compose.yaml").read_text(encoding="utf-8")
    assert "password=s3cret$$," in text and "@@password" not in text
    assert (install / "data").is_dir()
    if sys.platform != "win32":
        assert (install / "compose.yaml").stat().st_mode & 0o777 == 0o600   # it holds a password
    if hasattr(os, "geteuid") and os.geteuid() == 0:   # as in its container: given to LineageBox's user
        for made in (install / "compose.yaml", install / "data"):
            assert (made.stat().st_uid, made.stat().st_gid) == (1026, 100)
    again = c.post("/api/save", headers=k, json={"answers": a, "secrets": {}})
    assert again.status_code == 409 and again.json()["exists"]
    replaced = c.post("/api/save", headers=k, json={"answers": a, "secrets": {}, "replace": True}).json()
    assert replaced["kept"].startswith("compose.yaml.before-") and (install / replaced["kept"]).exists()
    assert replaced["made"] == [{"path": "/volume1/docker/lineagebox/data", "new": False}]
    bad = c.post("/api/save", headers=k, json={"answers": answers(port="x")})
    assert bad.status_code == 400 and bad.json()["saved"] is None
    elsewhere = c.post("/api/save", headers=k, json={"answers": answers(data="/volume2/catalog"), "replace": True})
    assert elsewhere.json().get("todo") == ["/volume2/catalog"], elsewhere.json()
    out = answers(data="/volume1/docker/lineagebox/../../../../../outside")
    sneaky = c.post("/api/save", headers=k, json={"answers": out, "replace": True}).json()
    assert sneaky["todo"] == ["/outside"] and sneaky["made"] == []   # never made outside the folder it was started in
    assert not (tmp_path / "outside").exists() and not (nas / "outside").exists()


def test_save_again_gives_an_empty_folder_to_the_user_picked_since(nas, tmp_path, monkeypatch):
    """The user is often put right after a first Save. The steps then don't say to make what Save made."""
    install = nas / "volume1" / "docker" / "lineagebox"
    c = TestClient(server.create_app(host=hostlib.Host(nas, install, tmp_path / "no-mountinfo"), key="k"))
    k = {"x-setup-key": "k"}
    owner = {}
    monkeypatch.setattr(server, "_give", lambda path, plan: owner.update({path.name: plan.puid}) or "")

    def save(uid):
        r = c.post("/api/save", headers=k, json={"answers": answers(puid=uid, pgid=uid), "replace": True}).json()
        return r["made"][0]["new"], [s["title"] for s in r["steps"]]

    assert save(1000) == (True, ["Start LineageBox", "Open it"]) and owner["data"] == 1000
    (install / "data" / "update").mkdir()   # the updater's, which Docker makes: still nothing of LineageBox's
    assert save(1026) == (False, ["Start LineageBox", "Open it"]) and owner["data"] == 1026
    (install / "data" / "lineagebox.db").touch()   # one in use stays whose it is
    save(1027)
    assert (owner["data"], owner["compose.yaml"]) == (1026, 1027)


def test_a_disk_that_keeps_its_files_for_one_user_is_said(nas, tmp_path, monkeypatch):
    """A Windows drive shared by WSL's virtiofs: chown says it worked, and every file stays root's."""
    install = nas / "volume1" / "docker" / "lineagebox"
    (install / "photos").mkdir()   # made on Windows, open to anyone, where LineageBox still can't rewrite its own files
    c = TestClient(server.create_app(host=hostlib.Host(nas, install, tmp_path / "no-mountinfo"), key="k"))
    a = answers(sources=[{"kind": "folder", "name": "local", "new": True,
                          "path": "/volume1/docker/lineagebox/photos"}])

    def save(**changes):
        return c.post("/api/save", headers={"x-setup-key": "k"}, json={"answers": {**a, **changes},
                                                                       "replace": True}).json()

    monkeypatch.setattr(server, "_give", lambda path, plan: "" if plan.puid == 0 or path.name == "photos" else "0:0")
    monkeypatch.setattr(server, "ready", lambda machine, plan: [])   # by the permissions, which Windows has none of
    done = save()
    assert done["keeper"] == "0:0" and done["not_given"] == [f"{a['install_dir']}/{d}" for d in ("data", "photos")]
    assert done["steps"][0]["title"] == "Make the folders LineageBox needs"   # which says to give them to its user
    said = {x["field"]: x["text"] for x in done["problems"]}["puid"]
    assert "can't start with this file yet" in said and "Have it run as user 0, group 0" in said
    assert save(system="docker-desktop-windows")["steps"][0]["title"] == "Start LineageBox"   # there, it can't
    done = save(puid=0, pgid=0)   # as the page then says to
    assert done["keeper"] == "" and done["not_given"] == []
    assert not any("can't start" in x["text"] for x in done["problems"])


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() != 0, reason="only root can give files away")
def test_what_the_disk_did_counts_not_what_chown_said(tmp_path, monkeypatch):
    p = plan(puid=1026, pgid=100)
    folder = tmp_path / "data"
    folder.mkdir(mode=0o755)
    assert server._give(folder, p) == "" and folder.stat().st_uid == 1026
    monkeypatch.setattr(os, "chown", lambda *a: None)
    other = tmp_path / "other"
    other.mkdir(mode=0o755)
    assert server._give(other, p) == "0:0" and server._give(other, plan(puid=0, pgid=0)) == ""
    other.chmod(0o775)   # a disk mounted for one group: LineageBox writes there as one of it
    assert server._give(other, plan(puid=1026, pgid=0)) == "" and server._give(other, p) == "0:0"
    other.chmod(0o777)   # a disk without permissions of its own (exFAT): anyone writes there
    assert server._give(other, p) == ""


def test_started_by_the_image_its_file_takes_the_wizards_place(nas, tmp_path):
    install = nas / "volume1" / "docker" / "lineagebox"
    c = TestClient(server.create_app(host=hostlib.Host(nas, install, tmp_path / "no-mountinfo"), key="k", first=True))
    k = {"x-setup-key": "k"}
    info = c.get("/api/info", headers=k).json()
    assert info["first"] and not info["by_hand"]

    def start(made):
        return next(s for s in made.json()["steps"] if s["title"] == "Start LineageBox")

    saved = start(c.post("/api/compose", headers=k, json={"answers": answers()}))
    assert saved["lines"][0].startswith("Save it above") and "Container Manager" in " ".join(saved["lines"])
    assert saved["code"].endswith("sudo docker compose up -d")
    by_hand = start(c.post("/api/compose", json={"answers": answers()}))   # without the key there is no Save
    assert by_hand["lines"][0] == ("Put the file in /volume1/docker/lineagebox as compose.yaml, in place of the one "
                                   "that started this wizard.")
    (install / "compose.yaml").write_text("# the wizard's\n", encoding="utf-8")
    done = c.post("/api/save", headers=k, json={"answers": answers(), "replace": True}).json()
    assert done["kept"].startswith("compose.yaml.before-")
    assert "LINEAGEBOX_SETUP: done" in (install / "compose.yaml").read_text(encoding="utf-8")
    (install / ".env").write_text("PHOTOS=/volume1/photo\n", encoding="utf-8")
    assert c.get("/api/info").json()["by_hand"]   # set up here by hand before the wizard: the page says what to do
    elsewhere = start(TestClient(server.create_app(hosted=True)).post("/api/compose", json={"answers": answers()}))
    assert "Container Manager → Project → Create" in " ".join(elsewhere["lines"])   # a project of its own
    bare = TestClient(server.create_app(host=hostlib.Host(tmp_path / "no", tmp_path / "no"), key="k", first=True))
    alone = start(bare.post("/api/compose", json={"answers": answers()}))   # `docker run <image>`: no compose.yaml
    assert "Container Manager → Project → Create" in " ".join(alone["lines"])


def test_whether_ollama_and_whisper_answer_is_asked_from_here(monkeypatch):
    """The wizard's Check buttons. In a container the machine itself has another address, which is asked in place of
    host.docker.internal; what is shown is what was typed."""
    asked, answer = [], []

    def get(url, timeout):
        asked.append(url)
        if not answer:
            raise server.httpx.ConnectError("refused")
        return answer[0]

    monkeypatch.setattr(server.httpx, "get", get)
    monkeypatch.setattr(server.hostlib, "gateway", lambda: "172.17.0.1")
    said = server.check_service("ollama", "192.0.2.10")
    assert not said["ok"] and "Nothing answered at http://192.0.2.10:11434" in said["text"]
    assert "OLLAMA_HOST" in said["text"]
    answer[:] = [server.httpx.Response(200, json={"version": "0.12.3"})]
    said = server.check_service("ollama", "host.docker.internal")
    assert said == {"ok": True, "text": "Ollama 0.12.3 answers at http://host.docker.internal:11434."}
    assert server.check_service("whisper", "http://192.0.2.10:9300")["ok"]
    assert asked == ["http://192.0.2.10:11434/api/version", "http://172.17.0.1:11434/api/version",
                     "http://192.0.2.10:9300/health"]
    answer[:] = [server.httpx.Response(200, text="<html>Another program</html>")]
    assert "not as Ollama does" in server.check_service("ollama", "192.0.2.10")["text"]
    answer[:] = [server.httpx.Response(404)]
    assert "not as Whisper does (HTTP 404)" in server.check_service("whisper", "192.0.2.10")["text"]
    assert not server.check_service("printer", "192.0.2.10")["ok"] and len(asked) == 5


def test_the_wizard_says_where_to_open_it(nas, monkeypatch, capsys):
    """`lineagebox setup`, up to the web server: on a machine with a key in the address printed, hosted without."""
    import uvicorn
    ran = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **how: ran.append((app, how)))
    server.serve(bind="127.0.0.1", port=8123, root=str(nas), install=str(nas / "nothing"), idle_minutes=0)
    app, how = ran.pop()
    assert (how["host"], how["port"], how["proxy_headers"]) == ("127.0.0.1", 8123, False)
    key = re.search(r"http://[^/]+:8123/\?key=(\S+)", capsys.readouterr().out).group(1)
    assert not TestClient(app).get("/api/info", headers={"x-setup-key": key}).json()["locked"]
    server.serve(hosted=True, bind="127.0.0.1", port=8123)
    assert TestClient(ran.pop()[0]).get("/api/info").json()["mode"] == "hosted"
    assert "key=" not in capsys.readouterr().out


def test_setup_needs_no_config_or_catalog(monkeypatch):
    called = {}
    monkeypatch.setattr(server, "serve", lambda *a: called.setdefault("args", a))
    monkeypatch.setenv("LINEAGEBOX_CONFIG", "/nowhere/config.toml")
    cli.main(["setup", "--hosted", "--port", "9999"])
    assert called["args"][:3] == (True, "0.0.0.0", 9999) and called["args"][-1] == 0
