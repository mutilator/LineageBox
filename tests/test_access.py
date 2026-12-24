"""Who a family member sees (access.py): the rules of docs/access-control.md on a made-up family, the photos that
follow, and a member's connection holding only those."""
import pytest

from lineagebox import access, catalog, db, family, search, sharing, tagging
from tests import family_fixture as fx


@pytest.fixture
def fam(con, cfg, library):
    return fx.build(con, cfg, library)


def names(fam, ids):
    by_id = {v: k for k, v in fam["people"].items()}
    return {by_id[i] for i in ids}


def test_a_member_sees_the_partners_they_once_had(con, fam):
    """Their own former husband, wife, boyfriend or girlfriend is theirs to see, children between them or not: they
    are in the photos of the years the two were together. Someone else's former partner still needs a child in the
    family, so a brother's ex-girlfriend stays outside it."""
    g = family.load(con)
    p = fam["people"]
    bart = names(fam, access.people_for(g, p["Bart"]))
    assert {"Eve", "Fay"} <= bart          # Eve, with their son Ellis, and Fay, with no children between them
    assert "Fay" not in names(fam, access.people_for(g, p["Cora"]))   # her brother's, not hers
    assert "Ed" in names(fam, access.people_for(g, p["Tina"]))        # her former husband
    assert names(fam, access.people_for(g, p["Sam"])) == names(fam, access.people_for(g, p["Tina"]))


@pytest.mark.parametrize("who", ["Cora", "Sam", "Tina"])
def test_the_rules_on_the_example(con, fam, who):
    g = family.load(con)
    assert names(fam, access.people_for(g, fam["people"][who])) == fx.SEES[who]


def test_a_couple_sees_the_same_family(con, fam):
    g = family.load(con)
    p = fam["people"]
    assert access.people_for(g, p["Sam"]) == access.people_for(g, p["Tina"])
    # Cora sees Sam's wife and her son from before, but not Tina's parents, sister or former husband
    cora = names(fam, access.people_for(g, p["Cora"]))
    assert {"Tina", "Jake"} <= cora and not {"Hank", "Hazel", "Rosa", "Ed", "Hal"} & cora
    # a former partner counts only with a child in the tree; friends and pets are outside it
    assert "Eve" in cora and "Fay" not in cora and not {"Jim", "Rufus", "Zed", "Zoe"} & cora


def test_exceptions_and_people_added(con, fam):
    g = family.load(con)
    p = fam["people"]
    cora = p["Cora"]
    assert "Jim" in names(fam, access.people_for(g, cora, added={p["Jim"]}))  # her friend, whom she added
    shown = access.people_for(g, cora, rules=[(p["Zed"], 1, 0)])
    assert "Zed" in names(fam, shown) and "Zoe" not in names(fam, shown)  # alone
    assert {"Zed", "Zoe"} <= names(fam, access.people_for(g, cora, rules=[(p["Zed"], 1, 1)]))  # with his family
    hidden = names(fam, access.people_for(g, cora, rules=[(p["Bart"], 0, 0)]))
    assert "Bart" not in hidden and "Bella" in hidden
    # "not shown" wins over "shown", and a branch taken away goes with its partners and children
    gone = names(fam, access.people_for(g, cora, rules=[(p["Milo"], 0, 1), (p["Milo"], 1, 0)]))
    assert not {"Milo", "Mel", "Meg", "Mia"} & gone
    assert access.people_for(g, None) == set()  # an account tied to nobody sees nobody


def test_stand_in_parents_and_loops(con, fam):
    p = fam["people"]
    con.execute("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)", (p["Old Rex"], p["Cal"]))  # bad data
    con.commit()
    g = family.load(con)
    assert names(fam, access.people_for(g, p["Cora"])) >= fx.SEES["Cora"]  # finishes, and loses nobody
    assert "Hal" in names(fam, access.people_for(g, p["Tina"]))  # Hank's brother, through their stand-in parent


def test_photos_follow_the_people(con, cfg, fam):
    cora = fx.account(con, fam["people"]["Cora"], "cora@example.com")
    v = access.compute(con, cora)
    ph = fam["photos"]
    seen = {name for name, i in ph.items() if i in v.images}
    # her picnic, her father (recognized), her brother with Tina's father; not Tina's father alone, Zed, the dog,
    # her friend added by hand, a photo with nobody in it, nor the photo an admin hid
    assert seen == {"cora_bart.jpg", "rex.jpg", "hank_sam.jpg"}
    assert all(catalog.image(con, i)["sha256"] in v.shas for i in v.images)
    tina = access.compute(con, fx.account(con, fam["people"]["Tina"], "tina@example.com"))
    assert {"hank.jpg", "hank_sam.jpg"} <= {n for n, i in ph.items() if i in tina.images}
    admin = access.compute(con, fx.account(con, fam["people"]["Sam"], "sam@example.com", "admin"))
    assert admin.admin and admin.sees_image(ph["zed.jpg"])


@pytest.mark.parametrize("part_of", ["live_of", "page_of"])
def test_a_clip_or_page_goes_with_its_photo_unless_hidden_itself(con, cfg, fam, part_of):
    """A Live Photo's clip and a paper's later page are seen with the photo they belong to, by whoever sees that; not
    one an admin hid by itself."""
    cora, ph = fx.account(con, fam["people"]["Cora"], "cora@example.com"), fam["photos"]
    photo, part = ph["cora_bart.jpg"], ph["scenery.jpg"]  # of the two, she sees the first alone
    con.execute(f"UPDATE image SET {part_of} = ? WHERE id = ?", (photo, part))
    con.commit()
    assert {photo, part} <= access.compute(con, cora).images
    con.execute("UPDATE image SET hidden = 1 WHERE id = ?", (part,))
    con.commit()
    seen = access.compute(con, cora).images
    assert photo in seen and part not in seen


def test_hidden_folders_and_uploads(con, cfg, fam):
    ph, p = fam["photos"], fam["people"]
    cora = fx.account(con, p["Cora"], "cora@example.com")
    con.execute("UPDATE folder SET hidden = 1 WHERE path LIKE '%/Family'")  # everything below it too
    con.commit()
    assert not access.compute(con, cora).images & {ph["cora_bart.jpg"], ph["rex.jpg"]}
    # her own uploads stay hers, hidden or not, and photos with nobody in them are seen by whoever uploaded them
    folder = f"{cfg.folders[0]}/Trips"
    con.execute("UPDATE account SET upload_folder = ? WHERE id = ?", (folder, cora["id"]))
    con.commit()
    v = access.compute(con, dict(cora, upload_folder=folder))
    assert ph["scenery.jpg"] in v.images


def test_hiding_a_paper_or_a_live_photo_hides_all_of_it(con, cfg, fam):
    """A folder shared with everyone holds a paper of two pages and a Live Photo with its clip. Hiding the paper (its
    first page) or the Live Photo (its still) hides the page and the clip with it, though a member sees each in its
    own right; whoever uploaded them still sees them."""
    ph, sam = fam["photos"], fx.account(con, fam["people"]["Sam"], "sam@example.com", "admin")
    cora = fx.account(con, fam["people"]["Cora"], "cora@example.com")
    first, page, still, clip = ids = [ph[n] for n in ("scenery.jpg", "aside.jpg", "jim.jpg", "rufus.jpg")]
    folder, path = con.execute("SELECT id, path FROM folder WHERE path LIKE '%/Trips'").fetchone()
    for i in ids:
        con.execute("UPDATE file SET folder_id = ?, path = ? WHERE image_id = ?", (folder, f"{path}/{i}.jpg", i))
    con.execute("UPDATE image SET page_of = ? WHERE id = ?", (first, page))
    con.execute("UPDATE image SET live_of = ? WHERE id = ?", (still, clip))
    sharing.share(con, sam["id"], "folder", folder, None)
    con.commit()
    assert set(ids) <= access.compute(con, cora).images
    con.executemany("UPDATE image SET hidden = 1 WHERE id = ?", ((first,), (still,)))
    con.commit()
    assert not set(ids) & access.compute(con, cora).images
    uploader = dict(cora, upload_folder=path)
    con.execute("UPDATE account SET upload_folder = ? WHERE id = ?", (path, cora["id"]))
    con.commit()
    assert set(ids) <= access.compute(con, uploader).images


def test_a_members_connection_holds_only_what_they_see(con, cfg, fam):
    p, ph = fam["people"], fam["photos"]
    v = access.compute(con, fx.account(con, p["Cora"], "cora@example.com"))
    c = access.scope(db.connect(cfg, migrate_schema=False), v)
    try:
        assert catalog.image(c, ph["zed.jpg"]) is None and catalog.image(c, ph["cora_bart.jpg"]) is not None
        assert catalog.person(c, p["Zed"]) is None and catalog.person(c, p["Bart"]) is not None
        listed = {r["name"] for r in catalog.people(c)}
        assert "Zed" not in listed and "Hank" not in listed and {"Cora", "Bart", "Rex", "Sam"} <= listed
        assert search.query(c, fx.SECRET) == [] and search.query(c, "Zed") == []
        assert fx.SECRET not in str(catalog.tags(c)) and tagging.names(c) == []
        # Tina's father is not hers to see, but he is in a photo of her brother: that one is hers
        assert {r["id"] for r in catalog.person_images(c, p["Hank"])} == {ph["hank_sam.jpg"]}
        g = family.load(c)  # her part of the tree only, worked out from her
        assert set(g.people) == v.people and family.me(c) == p["Cora"]
        assert c.execute("SELECT count(*) FROM event").fetchone()[0] == 0  # Zed's birth
        # a write through one of her views fails instead of reaching rows she can't see
        with pytest.raises(Exception, match="view"):
            c.execute("UPDATE face SET person_id = NULL")
        with pytest.raises(Exception, match="view"):
            c.execute("INSERT INTO person(name) VALUES ('x')")
    finally:
        c.close()
    # an admin's connection is untouched
    c = access.scope(db.connect(cfg, migrate_schema=False), access.EVERYONE)
    assert catalog.image(c, ph["zed.jpg"]) is not None
    c.close()


def test_a_few_photos_asked_for_cost_the_same_however_many_a_member_sees(con, cfg, fam):
    """A member's views only check their rows against what the member sees (access.CHECK_ONLY): the few ids a query
    asks for are what it looks up, not the tens of thousands the member sees, one by one (Home's memories took
    minutes that way). Counted in SQLite's steps, not timed."""
    v = access.compute(con, fx.account(con, fam["people"]["Cora"], "cora@example.com"))
    c = access.scope(db.connect(cfg, migrate_schema=False), v)
    try:
        picnic = fam["photos"]["cora_bart.jpg"]
        c.executemany("INSERT INTO temp.seen_image VALUES (?)", ((i,) for i in range(1_000_000, 1_020_000)))
        steps = []
        c.set_progress_handler(lambda: steps.append(1), 1000)
        found = [c.execute(f"SELECT * FROM {table} WHERE image_id IN (SELECT value FROM json_each(?))",
                           (f"[{picnic}]",)).fetchall() for table in ("face", "image_tag", "file")]
        assert found[0] and found[2]  # her picnic's faces and file: still hers
        assert len(steps) < 10
    finally:
        c.close()


def test_viewers_are_kept_and_refreshed(con, fam):
    viewers = access.Viewers()
    cora = fx.account(con, fam["people"]["Cora"], "cora@example.com")
    first = viewers.get(con, cora)
    assert viewers.get(con, cora) is first
    viewers.changed()
    assert viewers.get(con, cora) is not first
