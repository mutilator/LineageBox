"""Usage reports (telemetry.py): nothing is sent until an admin has chosen, only the parts ticked are, nothing of the
family is ever in one, every field is in docs/telemetry.md, and Settings → Usage reports shows and saves the choices.
The service is faked (telemetry.test); tests/test_telemetry_service.py tries the real one."""
import dataclasses
import html
import json
import re
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from lineagebox import __version__, accounts, config, settings, telemetry
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.telemetry_service import server
from lineagebox.web import app as webapp
from tests.conftest import LAN

APP = {"X-Requested-With": "lineagebox"}
DOC = (Path(__file__).resolve().parent.parent / "docs" / "telemetry.md").read_text(encoding="utf-8")
EVERYTHING = config.TELEMETRY_SECTIONS


class FakeOllama:
    def graphics_card(self):
        return "part"


def service(answers=None, seen=None):
    """A usage report service that answers each request with the next of answers (status codes; 204 once they run
    out), noting the requests in seen."""
    answers = list(answers or [])

    def handle(request):
        if seen is not None:
            seen.append(request)
        return httpx.Response(answers.pop(0) if answers else 204, json={"detail": "We take no more reports."})
    return httpx.Client(transport=httpx.MockTransport(handle))


def test_nothing_is_sent_until_an_admin_has_chosen(con, cfg):
    assert telemetry.offered(cfg) and telemetry.waiting_choice(con, cfg)
    assert not telemetry.due(con, cfg)
    now = telemetry.choose(con, cfg, list(config.TELEMETRY_SEND))
    assert telemetry.due(con, now) and not telemetry.waiting_choice(con, now)
    assert not telemetry.due(con, dataclasses.replace(now, telemetry_send=()))         # every box unticked
    assert not telemetry.due(con, dataclasses.replace(now, telemetry_enabled=False))   # off in the config
    assert not telemetry.due(con, dataclasses.replace(now, telemetry_url=""))
    assert not telemetry.offered(dataclasses.replace(now, demo_enabled=True))          # a demo never sends


def test_every_part_but_country_is_ticked_to_begin_with(con, cfg):
    assert settings.current(con, cfg).telemetry_send == tuple(s for s in EVERYTHING if s != "country")
    with pytest.raises(settings.Invalid):
        telemetry.choose(con, cfg, ["setup", "photos"])
    with pytest.raises(settings.Invalid):
        telemetry.choose(con, cfg, "setup")  # a list, not letters
    assert telemetry.choose(con, cfg, ["updates", "setup"]).telemetry_send == ("setup", "updates")


def test_a_report_holds_only_what_is_ticked_and_nothing_of_the_family(con, cfg):
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    con.execute("INSERT INTO person(name) VALUES ('Margaret Miller')")
    accounts.add(con, "ruth.baker@example.com", None, "admin")
    con.commit()
    private = dataclasses.replace(cfg, library_about="the Bakers of Maple Street", ollama_model="baker-family-model",
                                  ollama_read_model="qwen3.5:millers")
    report = telemetry.build(con, dataclasses.replace(private, telemetry_send=EVERYTHING), ollama=FakeOllama())
    sent = json.dumps(report)
    paths = [r[0] for r in con.execute("SELECT path FROM file")] + [r[0] for r in con.execute("SELECT path FROM folder")]
    words = {w for p in paths for w in re.split(r"[/.]", p) if len(w) > 3 and not w.isdigit()}
    for secret in {"Margaret", "Miller", "ruth.baker", "example.com", "Bakers", "Maple", "baker-family", "millers",
                   str(cfg.share_root), *words}:
        assert secret.lower() not in sent.lower(), secret
    assert report["sections"]["ai"]["model"] == "other" and report["sections"]["ai"]["read_model"] == "qwen3.5"
    assert report["sections"]["ai"]["graphics_card"] == "part"
    assert report["sections"]["library"]["photos"] == "1-9" and report["sections"]["country"] == {}
    assert report["install"] and report["version"] == __version__
    # every field is one the service keeps, as it was sent
    install, version, kept = server.clean(report)
    assert kept == report["sections"]
    assert set(kept) == set(EVERYTHING)
    for name, part in kept.items():
        assert set(part) <= set(telemetry.FIELDS[name]), name
    # unticked parts aren't there, nor asked for
    only = telemetry.build(con, dataclasses.replace(cfg, telemetry_send=("setup",)), ollama=FakeOllama())
    assert set(only["sections"]) == {"setup"}


def test_every_part_and_field_is_in_the_documentation():
    for name, fields in telemetry.FIELDS.items():
        assert f"(`{name}`)" in DOC, name
        for field in fields:
            assert f"| `{field}` |" in DOC, f"{name}.{field}"
    for field in ("schema", "install", "version"):
        assert f"| `{field}` |" in DOC
    for label in telemetry.RANGE_LABELS:
        assert f"`{label}`" in DOC, label


def test_numbers_as_ranges_and_models_by_their_public_names():
    assert [telemetry.about(n) for n in (0, 1, 9, 10, 23_140, 2_000_000)] == \
        ["0", "1-9", "1-9", "10-99", "10k-50k", "1M+"]
    assert telemetry.about(12.5, telemetry.MEMORY) == "8-16GB"
    # a family's people in fine steps under 10,000, none above; its accounts in finer ones still
    assert [telemetry.about(n, telemetry.PEOPLE) for n in (0, 9, 30, 120, 773, 2_300, 9_999, 250_000)] == [
        "0", "1-9", "25-49", "100-249", "500-999", "1k-2.5k", "5k-10k", "10k+"]
    assert [telemetry.about(n, telemetry.MEMBERS) for n in (0, 1, 3, 12, 400)] == ["0", "1", "2-4", "10-24", "50+"]
    assert telemetry.about(0.3, telemetry.STORAGE) == "under 10GB"
    assert telemetry.model_name("qwen3.5:4b") == "qwen3.5:4b"
    assert telemetry.model_name("gemma3:12b-it-QAT") == "gemma3:12b-it-qat"
    assert telemetry.model_name("ministral-3") == "ministral-3"
    assert telemetry.model_name("nomic-embed-text:latest") == "nomic-embed-text:latest"
    assert telemetry.model_name("qwen3.5:smith-family") == "qwen3.5"  # a tag that isn't a size is left out
    assert telemetry.model_name("Smith-Family:latest") == "other"
    assert telemetry.model_name("hf.co/someone/model") == "other"
    assert telemetry.model_name("") == ""


def test_sending_keeps_what_was_sent_and_stops_when_the_service_says_so(con, cfg):
    now = telemetry.choose(con, cfg, ["setup", "updates"])
    seen = []
    report = telemetry.send(con, now, service(seen=seen))
    request = seen[0]
    assert str(request.url) == "https://telemetry.test/v1/report"
    assert request.headers["user-agent"] == f"LineageBox/{__version__} (usage report)"
    assert json.loads(request.content) == report and set(report["sections"]) == {"setup", "updates"}
    last = settings.get(con, telemetry.LAST_KEY)
    assert last["sent_at"] and last["report"] == report and last["version"] == __version__
    assert not telemetry.due(con, now)  # once a day
    # the same number each day
    assert telemetry.send(con, now, service())["install"] == report["install"]

    telemetry.send(con, now, service([503]))
    assert "503" in settings.get(con, telemetry.LAST_KEY)["problem"]
    assert settings.get(con, telemetry.LAST_KEY)["report"] == report  # the last one sent stays to look at

    telemetry.send(con, now, service([410]))
    assert settings.get(con, telemetry.STOPPED_KEY)["detail"] == "We take no more reports."
    settings.put(con, telemetry.LAST_KEY, {})
    assert not telemetry.due(con, now) and not telemetry.waiting_choice(con, now)


def test_an_update_since_the_last_report_says_where_it_came_from(con, cfg):
    now = telemetry.choose(con, cfg, ["updates"])
    assert telemetry.build(con, now)["sections"]["updates"] == {}
    settings.put(con, telemetry.LAST_KEY, {"version": "1.15.5"})
    assert telemetry.build(con, now)["sections"]["updates"] == {"from": "1.15.5"}


def test_worker_errors_are_kept_as_their_kind_and_line_only(con, cfg):
    now = telemetry.choose(con, cfg, ["problems"])
    try:
        settings.check("ingest_threads", "a secret path /home/miller", now)
    except settings.Invalid as e:
        telemetry.note_error(con, now, "XMP sidecars", e)
        telemetry.note_error(con, now, "XMP sidecars", e)
    kept = settings.get(con, telemetry.ERRORS_KEY)
    (key, times), = kept.items()
    stage, kind, at = key.split("|")
    assert (stage, kind, times) == ("xmp sidecars", "Invalid", 2) and re.fullmatch(r"settings\.py:\d+", at)
    errors = telemetry.build(con, now)["sections"]["problems"]["errors"]
    assert errors == [{"stage": "xmp sidecars", "error": "Invalid", "at": at, "count": "1-9"}]
    assert "miller" not in json.dumps(errors)
    telemetry.send(con, now, service())
    assert settings.get(con, telemetry.ERRORS_KEY) is None  # sent: counted again from nothing
    # not kept at all when problems aren't reported
    later = telemetry.choose(con, now, ["setup"])
    telemetry.note_error(con, later, "faces", ValueError("x"))
    assert settings.get(con, telemetry.ERRORS_KEY) is None


def test_deleting_what_was_sent(con, cfg):
    now = telemetry.choose(con, cfg, ["setup"])
    assert telemetry.forget(con, now, service()) is False  # nothing sent yet
    first = telemetry.send(con, now, service())["install"]
    with pytest.raises(telemetry.Problem):
        telemetry.forget(con, now, service([500]))
    assert telemetry.install_id(con, make=False) == first
    seen = []
    assert telemetry.forget(con, now, service(seen=seen))
    assert str(seen[0].url) == "https://telemetry.test/v1/forget" and json.loads(seen[0].content) == {"install": first}
    assert telemetry.install_id(con, make=False) == "" and settings.get(con, telemetry.LAST_KEY) is None
    assert telemetry.send(con, now, service())["install"] != first


def test_config_gives_the_parts_to_begin_with(monkeypatch, tmp_path):
    monkeypatch.setenv("LINEAGEBOX_MEDIA_ROOT", str(tmp_path))
    monkeypatch.setenv("LINEAGEBOX_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LINEAGEBOX_TELEMETRY_SEND", "setup, features")
    monkeypatch.setenv("LINEAGEBOX_TELEMETRY_ENABLED", "false")
    loaded = config.load()
    assert loaded.telemetry_send == ("setup", "features") and loaded.telemetry_enabled is False
    monkeypatch.setenv("LINEAGEBOX_TELEMETRY_SEND", "setup,photos")
    with pytest.raises(config.ConfigError, match="photos"):
        config.load()


def test_compose_passes_the_usage_report_settings_from_env():
    text = (Path(__file__).resolve().parent.parent / "compose.manual.yaml").read_text(encoding="utf-8")
    for name in ("LINEAGEBOX_TELEMETRY_ENABLED", "LINEAGEBOX_TELEMETRY_SEND"):
        assert f"    {name}: ${{{name}:-}}" in text  # a line in .env reaches the containers


def test_the_usage_reports_page(cfg, con):
    client = TestClient(webapp.create_app(cfg), client=LAN)
    menu = client.get("/settings").text
    assert 'href="/settings/usage-reports" class="update-ready"' in menu  # the menu asks until someone chooses
    assert 'href="/settings/usage-reports"' in menu.split('id="updates"')[1]  # and Settings → Updates links to it
    page = html.unescape(client.get("/settings/usage-reports").text)
    assert "https://github.com/mutilator/LineageBox/wiki/Telemetry" in page
    assert "Nothing has been sent yet" in page
    assert page.count('name="send[]"') == len(EVERYTHING)
    assert 'value="country">' in page and 'value="setup" checked>' in page
    assert '"library": {' in page  # what the next report holds

    r = client.post("/api/usage-reports", json={"send": ["setup", "features"]}, headers=APP)
    assert r.status_code == 200
    assert settings.current(con, cfg).telemetry_send == ("setup", "features") and settings.get(con, telemetry.SEEN_KEY)
    page = html.unescape(client.get("/settings/usage-reports").text)
    assert 'class="update-ready"' not in page and "Nothing has been sent yet" not in page
    assert '"features": {' in page and '"library": {' not in page
    assert client.post("/api/usage-reports", json={"send": ["photos"]}, headers=APP).status_code == 400
    assert client.post("/api/usage-reports/forget", headers=APP).json()["message"].startswith("No report")


def test_a_demo_sends_none(cfg, con):
    demo = dataclasses.replace(cfg, demo_enabled=True)
    assert settings.current(con, demo).telemetry_send == ()
    assert not telemetry.offered(demo) and not telemetry.waiting_choice(con, demo)
