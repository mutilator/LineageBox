"""The usage report service (telemetry_service/): it keeps only what a report may hold, one a day from each
LineageBox, never an address; deletes a LineageBox's reports when asked; and its public page adds them up without
showing any LineageBox's number. LineageBox's own side is tests/test_telemetry.py."""
import gzip
import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from lineagebox import telemetry
from lineagebox.telemetry_service import server
from lineagebox.telemetry_service.countries import Countries

ONE = "a" * 32
TWO = "b" * 32


def report(install=ONE, version="1.16.0", **sections):
    return {"schema": 1, "install": install, "version": version, "sections": sections or {
        "setup": {"docker": True, "arch": "arm64", "os": "linux", "python": "3.12", "catalog": 48},
        "features": {"accounts": True, "members": "2-4", "language": "en"},
        "problems": {"retry": {"describe": "1-9"}, "damaged": "0", "services": ["ollama"],
                     "errors": [{"stage": "faces", "error": "ValueError", "at": "faces.py:212", "count": "1-9"}]}}}


@pytest.fixture
def countries(tmp_path):
    path = tmp_path / "dbip-country-lite.csv.gz"
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write("1.0.0.0,1.0.0.255,AU\n8.8.8.0,8.8.8.255,US\n2001:db8::,2001:db8::ffff,ZZ\n"
                "2a00:1450::,2a00:1450:ffff:ffff:ffff:ffff:ffff:ffff,IE\n")
    return Countries.load(path)


@pytest.fixture
def app(tmp_path, countries):
    return server.create_app(tmp_path / "data", countries)


def from_address(client, body, address, path="/v1/report"):
    return client.post(path, json=body, headers={"X-Real-IP": address})


def test_it_keeps_only_what_a_report_may_hold(app):
    client = TestClient(app)
    body = report()
    body["sections"]["setup"]["hostname"] = "millers-nas"                   # not a field
    body["sections"]["features"]["members"] = 7                              # not a range
    body["sections"]["features"]["language"] = "Margaret Miller"             # not a short code
    body["sections"]["problems"]["errors"].append({"stage": "faces", "error": "OSError", "count": "1-9",
                                                   "at": "/home/miller/photos/x.py:1"})
    body["sections"]["photos"] = {"names": ["Margaret"]}                     # not a part
    assert client.post("/v1/report", json=body).status_code == 204
    (row,) = app.state.store.run("SELECT * FROM report")
    kept = json.loads(row["sections"])
    assert row["install"] == ONE and row["version"] == "1.16.0" and row["country"] is None
    assert set(kept) == {"setup", "features", "problems"} and "hostname" not in kept["setup"]
    assert kept["features"] == {"accounts": True}
    assert kept["problems"]["errors"] == [{"stage": "faces", "error": "ValueError", "at": "faces.py:212",
                                           "count": "1-9"}]
    assert "miller" not in json.dumps(kept).lower()


def test_it_refuses_what_isnt_a_report(app):
    client = TestClient(app)
    assert client.post("/v1/report", content=b"not json").status_code == 400
    assert client.post("/v1/report", json={**report(), "schema": 2}).status_code == 400
    assert client.post("/v1/report", json={**report(), "install": "Margaret"}).status_code == 400
    assert client.post("/v1/report", json={**report(), "version": "the latest"}).status_code == 400
    assert client.post("/v1/report", content=b"{" + b" " * server.MAX_BODY + b"}").status_code == 413
    assert app.state.store.run("SELECT count(*) FROM report")[0][0] == 0


def test_one_report_a_day_and_deleting_them(app):
    client = TestClient(app)
    client.post("/v1/report", json=report())
    client.post("/v1/report", json=report(version="1.16.1"))
    client.post("/v1/report", json=report(TWO))
    assert [tuple(r) for r in app.state.store.run("SELECT install, version FROM report ORDER BY install")] == \
        [(ONE, "1.16.1"), (TWO, "1.16.0")]
    assert client.post("/v1/forget", json={"install": ONE}).status_code == 204
    assert [r[0] for r in app.state.store.run("SELECT install FROM report")] == [TWO]
    assert client.post("/v1/forget", json={"install": "x"}).status_code == 400


def test_the_country_only_when_asked_and_never_the_address(app, tmp_path):
    client = TestClient(app)
    from_address(client, report(), "8.8.8.8")
    from_address(client, report(TWO, country={}), "8.8.8.8")
    countries = dict(app.state.store.run("SELECT install, country FROM report"))
    assert countries == {ONE: None, TWO: "US"}
    for file in (tmp_path / "data").iterdir():
        assert b"8.8.8.8" not in file.read_bytes(), file.name


def test_countries_from_the_table(countries):
    assert countries.of("1.0.0.7") == "AU" and countries.of("8.8.8.8") == "US"
    assert countries.of("2a00:1450::1") == "IE" and countries.of("::ffff:8.8.8.8") == "US"
    assert countries.of("2001:db8::1") is None      # ZZ: not a country
    assert countries.of("192.168.1.10") is None     # a home network's
    assert countries.of("9.9.9.9") is None and countries.of("nonsense") is None
    shuffled = Countries([("8.8.8.0", "8.8.8.255", "US"), ("1.0.0.0", "1.0.0.255", "AU"), ("bad", "1.0.0.9", "AU")])
    assert len(shuffled) == 2 and shuffled.of("1.0.0.7") == "AU" and shuffled.of("8.8.8.8") == "US"


def test_the_public_page_adds_them_up_without_showing_any_number(app):
    client = TestClient(app)
    for n, address in enumerate(["8.8.8.1", "8.8.8.2", "8.8.8.3", "1.0.0.1"]):
        install = f"{n:032x}"
        from_address(client, report(install, country={}, setup={"docker": n % 2 == 0, "arch": "arm64"},
                                    problems={"errors": [{"stage": "faces", "error": "ValueError",
                                                          "at": "faces.py:212", "count": "1-9"}]},
                                    updates={"from": "1.15.5"}), address)
    found = client.get("/v1/stats").json()
    assert found["installs"] == 4 and found["versions"] == [["1.16.0", 4]]
    assert found["sections"]["setup"]["fields"]["docker"] == {"yes": 2, "of": 4}
    assert found["sections"]["country"]["fields"]["country"] == [["US", 3], ["other", 1]]  # AU is one: other
    assert found["sections"]["problems"]["fields"]["errors"] == [["faces: ValueError at faces.py:212", 4]]
    assert found["sections"]["updates"]["fields"]["from"] == [["1.15.5 → 1.16.0", 4]]
    page = client.get("/").text
    assert "4</strong> LineageBoxes" in page and "faces: ValueError at faces.py:212" in page
    assert "IP Geolocation by DB-IP" in page
    for n in range(4):
        assert f"{n:032x}" not in page and f"{n:032x}" not in json.dumps(found)
    assert client.get("/stats.css").headers["content-type"].startswith("text/css")


def test_a_day_is_kept_ninety_days_then_only_the_month(app):
    store = app.state.store
    on = date(2026, 12, 9)
    store.put(ONE, "1.15.0", {}, None, day="2026-08-01")
    store.put(ONE, "1.16.0", {}, None, day="2026-12-01")
    store.put(TWO, "1.15.5", {}, None, day="2026-11-20")
    store.put(TWO, "1.16.0", {}, None, day="2026-11-28")
    assert store.sweep(on) == 1  # August's
    months = {r["month"]: (r["installs"], json.loads(r["versions"])) for r in store.run("SELECT * FROM monthly")}
    assert months == {"2026-11": (1, {"1.16.0": 1}), "2026-12": (1, {"1.16.0": 1})}
    assert len(store.run("SELECT * FROM report")) == 3
    assert [tuple(m) for m in server.stats(store, on)["months"]] == [("2026-11", 1), ("2026-12", 1)]


def test_too_many_from_one_address(app):
    client = TestClient(app)
    for n in range(server.PER_HOUR):
        assert from_address(client, report(f"{n:032x}"), "8.8.8.8").status_code == 204
    assert from_address(client, report(), "8.8.8.8").status_code == 429
    assert from_address(client, report(), "8.8.8.9").status_code == 204


def test_a_stopped_service_says_gone(tmp_path):
    client = TestClient(server.create_app(tmp_path, stopped="This service has closed."))
    r = client.post("/v1/report", json=report())
    assert r.status_code == 410 and r.json()["detail"] == "This service has closed."
    assert client.get("/v1/").json()["taking_reports"] is False


def test_what_lineagebox_sends_is_what_it_keeps():
    """Every field telemetry.py may send, at its kind's every value, is kept as it is."""
    samples = {"bool": True, "int": 4, "range": "10k-50k", "word": "qwen3.5:4b", "words": ["ollama"],
               "ranges": {"describe": "1-9"},
               "errors": [{"stage": "faces", "error": "ValueError", "at": "web/routes/x.py:3", "count": "1-9"}]}
    sections = {name: {f: samples[kind] for f, kind in fields.items()} for name, fields in telemetry.FIELDS.items()}
    _, _, kept = server.clean({"schema": 1, "install": ONE, "version": "1.16.0rc1", "sections": sections})
    assert kept == sections
