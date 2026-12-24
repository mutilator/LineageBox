"""Historical papers (papers.py, historical.py, paper_reading.py, web/routes/historical.py): files that are papers read
for their words, scans put together page by page, the AI copying out pages and finding papers among photos, the
Historical page and a paper's own, and papers kept out of the photo places."""
import io
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import types
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from lineagebox import (access, accounts, apps, catalog, changes, cleanup, db, dedup, family_reader, gedcom_import,
                        historical, llm, memories, paper_cards, paper_reading, paper_search, papers, private, reorganize,
                        search, settings)
from lineagebox.ingest import ingest
from lineagebox.scan import scan
from lineagebox.web import app as webapp
from tests.conftest import LAN, rel, write_jpeg
from tests.test_face_checks import photo

APP = {"X-Requested-With": "lineagebox"}
LETTER = ("Dear Ada,", "The farm on Mill Road was sold on Tuesday to the Bakers for four hundred dollars.",
          "Mother sends her love, and the apple trees are in bloom again this spring.")


def docx(paragraphs, title="", created="1998-04-02T10:00:00Z") -> bytes:
    """A Word file as Word writes one, with just what LineageBox reads of it (and a text box Word keeps twice)."""
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    mc = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
    body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
    body += ("<w:p><mc:AlternateContent><mc:Choice><w:r><w:t>In the box</w:t></w:r></mc:Choice>"
             "<mc:Fallback><w:r><w:t>In the box</w:t></w:r></mc:Fallback></mc:AlternateContent></w:p>")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("word/document.xml", f'<w:document {w} {mc}><w:body>{body}</w:body></w:document>')
        z.writestr("docProps/core.xml",
                   '<cp:coreProperties xmlns:cp="x" xmlns:dc="http://purl.org/dc/elements/1.1/" '
                   f'xmlns:dcterms="http://purl.org/dc/terms/"><dc:title>{title}</dc:title>'
                   f'<dcterms:created>{created}</dcterms:created></cp:coreProperties>')
    return out.getvalue()


def odt(paragraphs) -> bytes:
    t = 'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"'
    body = "".join(f"<text:p>{p.replace('  ', '<text:s/> ')}</text:p>" for p in paragraphs)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("content.xml", f"<office:document-content xmlns:office='o' {t}><office:body>{body}"
                                  "</office:body></office:document-content>")
    return out.getvalue()


def typed_pdf(pages: int) -> bytes:
    """A PDF as an old word processor makes one: typed, in the standard fonts, which aren't in the file."""
    fonts = ("Helvetica", "Times-Roman", "Courier", "Times-Bold", "Helvetica-Oblique")
    objects = ["<< /Type /Catalog /Pages 2 0 R >>",
               f"<< /Type /Pages /Count {pages} /Kids [{' '.join(f'{8 + 2 * n} 0 R' for n in range(pages))}] >>",
               *(f"<< /Type /Font /Subtype /Type1 /BaseFont /{name} >>" for name in fonts)]
    names = " ".join(f"/F{n} {n + 3} 0 R" for n in range(len(fonts)))
    for n in range(pages):
        lines = "".join(f"/F{k % len(fonts)} 11 Tf 0 -16 Td (Page {n + 1}, line {k}: Ada Miller was born on the farm on "
                        f"Mill Road in {1880 + k}.) Tj\n" for k in range(40))
        words = f"BT 50 750 Td\n{lines}ET"
        objects += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {9 + 2 * n} 0 R "
                    f"/Resources << /Font << {names} >> >> >>",
                    f"<< /Length {len(words)} >>\nstream\n{words}\nendstream"]
    out, at = "%PDF-1.4\n", []
    for k, o in enumerate(objects, 1):
        at.append(len(out))
        out += f"{k} 0 obj\n{o}\nendobj\n"
    table = "".join(f"{a:010d} 00000 n \n" for a in at)
    return (f"{out}xref\n0 {len(objects) + 1}\n0000000000 65535 f \n{table}"
            f"trailer << /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{len(out)}\n%%EOF\n").encode()


def email_file() -> bytes:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Ada Miller <ada@example.com>", "Ben Baker <ben@example.com>", "The reunion"
    m["Date"] = "Thu, 03 Jun 2004 10:00:00 -0400"
    m.set_content("We will meet at the lake house in July. Bring the old photo albums and the family Bible.")
    return bytes(m)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
    return path


# ---- reading files ----------------------------------------------------------------------------------------------------

def test_each_kind_of_file_is_read_for_its_words(tmp_path):
    r = papers.read_file(write(tmp_path / "Letter_to-Ada.docx", docx(LETTER, "To Ada")), ".docx")
    assert r.title == "To Ada" and r.written == "1998-04-02" and r.unreadable is None
    assert r.pages[0].startswith("Dear Ada,\nThe farm on Mill Road") and r.pages[0].count("In the box") == 1
    assert r.picture.size == papers.PAGE_SIZE

    r = papers.read_file(write(tmp_path / "Recipes.odt", odt(["Apple pie", "Two  cups of flour"])), ".odt")
    assert r.title == "Recipes" and r.pages == ["Apple pie\nTwo cups of flour"]

    # written with ~ for each backslash of the RTF, swapped below
    rtf = ("{~rtf1~ansi{~fonttbl{~f0 Times;}}{~*~generator Word;}~f0 Dear Ada,~par The caf~'e9 is "
           "~u8220?open~u8221?.~par}").replace("~", chr(92))
    r = papers.read_file(write(tmp_path / "note.rtf", rtf), ".rtf")
    assert r.pages == ["Dear Ada,\nThe café is “open”."]

    r = papers.read_file(write(tmp_path / "reunion.eml", email_file()), ".eml")
    assert (r.title, r.written, r.format) == ("The reunion", "2004-06-03", "eml")
    assert r.sender.startswith("Ada Miller") and r.to.startswith("Ben Baker")
    assert "From: Ada Miller" in r.pages[0] and "lake house in July" in r.pages[0]

    html = ("<html><head><title>Obituary of Ada Miller</title><script>alert(1)</script></head><body><h1>Ada</h1>"
            f"<p>{' '.join(['Ada was born on the farm and loved her family.'] * 6)}</p><style>p {{}}</style></body>")
    r = papers.read_file(write(tmp_path / "obit.html", html), ".html")
    assert r.title == "Obituary of Ada Miller" and "alert" not in r.pages[0] and "Ada was born" in r.pages[0]

    long = " ".join(f"Line {n} of the family history, as Grandpa told it." for n in range(600))
    r = papers.read_file(write(tmp_path / "history.txt", long), ".txt")
    assert len(r.pages) > 3 and all(len(p) <= papers.PAGE_CHARS for p in r.pages) and r.page_count == len(r.pages)
    assert " ".join(r.pages).split() == long.split()  # nothing lost between pages

    # an old page that never says where its head ends
    old = f"<html><head><title>Ada</title><style>p {{}}</style><body><p>{'She loved the farm and her family. ' * 6}"
    r = papers.read_file(write(tmp_path / "old.html", old), ".html")
    assert r.title == "Ada" and r.pages[0].startswith("She loved") and "{}" not in r.pages[0]

    # too few words for a paper: a camera's readme, a gallery's index page
    assert papers.read_file(write(tmp_path / "readme.txt", "Do not delete"), ".txt").not_a_paper
    assert papers.read_file(write(tmp_path / "index.html", "<img src=a.jpg><img src=b.jpg>"), ".html").not_a_paper
    # kept to download: an old Word file; damaged ones are recorded as damaged
    r = papers.read_file(write(tmp_path / "Will.doc", b"\xd0\xcf\x11\xe0 old word"), ".doc")
    assert r.unreadable and r.pages == [] and r.title == "Will" and r.picture is not None
    with pytest.raises(papers.Damaged):
        papers.read_file(write(tmp_path / "broken.docx", b"not a zip"), ".docx")
    # and those locked with a password, which are whole: a Word file (in the box old ones are in), an OpenDocument one
    locked = io.BytesIO(odt(["Apple pie"]))
    with zipfile.ZipFile(locked, "a") as z:
        z.writestr("META-INF/manifest.xml", "<manifest><file-entry><encryption-data/></file-entry></manifest>")
    for name, data in (("Memoir.docx", bytes.fromhex("d0cf11e0a1b11ae1") + bytes(600)), ("Pie.odt", locked.getvalue())):
        r = papers.read_file(write(tmp_path / name, data), name[name.index("."):])
        assert r.unreadable.startswith("locked with a password") and r.pages == [] and r.picture is not None
    assert papers.decode_text("Grüße".encode("utf-16")) == "Grüße" and papers.decode_text(b"caf\xe9") == "café"


def test_a_pdf_is_read_page_by_page(tmp_path):
    pdfium = pytest.importorskip("pypdfium2")
    pdf = pdfium.PdfDocument.new()
    for _ in range(2):
        pdf.new_page(612, 792)
    pdf.save(str(tmp_path / "deed.pdf"))
    r = papers.read_file(tmp_path / "deed.pdf", ".pdf")
    assert r.page_count == 2 and r.pages == [None, None]  # no words of their own: pictures for the AI to read
    assert r.picture is not None and r.title == "deed"
    assert papers.pdf_page(tmp_path / "deed.pdf", 2, 100).size[1] == 100
    with pytest.raises(papers.Damaged):
        papers.read_file(write(tmp_path / "bad.pdf", b"%PDF-1.4 nonsense"), ".pdf")


READ_TOGETHER = """
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from lineagebox import papers

files = sorted(Path(sys.argv[1]).glob("*.pdf"))

def one(n):
    path = files[n % len(files)]
    if n % 2:
        return papers.pdf_page(path, 1 + n % 6, 400).size[1] == 400
    read = papers.read_file(path, ".pdf")
    return len(read.pages) == 6 and all("on the farm on Mill Road" in p for p in read.pages)

with ThreadPoolExecutor(6) as pool:
    assert all(pool.map(one, range(60)))
print("read them all")
"""


def test_typed_pdfs_are_read_on_several_threads(tmp_path):
    """As ingest reads them, on its few threads, and as the site draws the pages a browser asks for together. In a
    process of its own: two threads in PDFium at once end the process, which no test could catch."""
    pytest.importorskip("pypdfium2")
    for n in range(10):
        write(tmp_path / f"history{n}.pdf", typed_pdf(6))
    done = subprocess.run([sys.executable, "-c", READ_TOGETHER, str(tmp_path)], capture_output=True, text=True,
                          timeout=240, env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)})
    assert (done.returncode, done.stdout.strip()) == (0, "read them all"), done.stderr[-2000:]


def test_one_thread_at_a_time_uses_pdfium(tmp_path, monkeypatch):
    """The same with a stand-in for pypdfium2 that says how many PDFs were open at once: only one ever is."""
    count, open_now, most = threading.Lock(), 0, 0

    class Pdf:
        def __init__(self, path):
            nonlocal open_now, most
            with count:
                open_now += 1
                most = max(most, open_now)
            time.sleep(0.01)

        def __len__(self):
            return 3

        def __getitem__(self, n):
            return types.SimpleNamespace(
                get_size=lambda: (612, 792), close=lambda: None,
                get_textpage=lambda: types.SimpleNamespace(get_text_bounded=lambda: "word " * 200),
                render=lambda scale: types.SimpleNamespace(to_pil=lambda: Image.new("RGB", (60, 80))))

        def get_metadata_dict(self):
            return {}

        def close(self):
            nonlocal open_now
            with count:
                open_now -= 1

    monkeypatch.setitem(sys.modules, "pypdfium2", types.SimpleNamespace(PdfDocument=Pdf, PdfiumError=ValueError))
    with ThreadPoolExecutor(4) as pool:
        read = list(pool.map(lambda n: papers.pdf_page(tmp_path / "a.pdf", 2) if n % 2
                             else papers.read_file(tmp_path / "a.pdf", ".pdf"), range(12)))
    assert most == 1 and open_now == 0
    assert read[0].page_count == 3 and read[1].size == (60, 80)


# ---- papers in the catalog ------------------------------------------------------------------------------------------

def test_paper_files_become_papers(con, cfg, library):
    write(library / "Letters" / "To Ada.docx", docx(LETTER))
    write(library / "Letters" / "reunion.eml", email_file())
    write(library / "Letters" / "Will.wpd", b"WPC old")
    write(library / "Letters" / "log.txt", "\n".join(f"{n:08d} 00:00:{n:02d}" for n in range(20)))
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    rows = {r["format"]: r for r in con.execute("""SELECT i.*, d.kind, d.title, d.source, d.unreadable, d.sender
                                                   FROM image i JOIN document d ON d.image_id = i.id""")}
    assert set(rows) == {"docx", "eml", "wpd"} and all(r["media"] == "document" for r in rows.values())
    assert rows["eml"]["kind"] == "Email" and rows["eml"]["sender"].startswith("Ada Miller")
    assert rows["wpd"]["unreadable"] and rows["docx"]["source"] == "auto" and rows["docx"]["phash"] is None
    assert cfg.thumb_path(rows["docx"]["sha256"]).is_file()  # its first page drawn, for its tile
    pages = historical.pages(con, rows["docx"]["id"])
    assert len(pages) == 1 and pages[0]["text_source"] == "file" and "Mill Road" in pages[0]["text"]
    # the library's notes.txt ("not a photo") is too small to be one: not even scanned; a text of numbers is read,
    # found to be no paper, and left out as a song is, not called damaged
    assert con.execute("SELECT 1 FROM file WHERE path = ?", (rel("notes.txt"),)).fetchone() is None
    numbers = con.execute("SELECT i.error FROM file f JOIN image i ON i.id = f.image_id WHERE f.path = ?",
                          (rel("Letters", "log.txt"),)).fetchone()
    broken = catalog.undecodable(con)
    assert numbers["error"] == papers.NOT_A_PAPER and not any(r["path"].endswith("log.txt") for r in broken)
    assert catalog.stats(con)["images_undecodable"] == len(broken)  # the Status page counts what its link lists
    # nothing for the faces or describing stages; found by their words
    assert con.execute("SELECT count(*) FROM image WHERE media = 'document' AND error IS NULL AND stage != 7"
                       ).fetchone()[0] == 0
    search.index_new(con)
    assert [r["id"] for r in paper_search.query(con, "apple trees")] == [rows["docx"]["id"]]
    assert [r["id"] for r in paper_search.query(con, "lake house")] == [rows["eml"]["id"]]
    assert search.query(con, "apple trees") == []  # the photo search leaves papers out
    facets = historical.facets(con)
    assert facets["total"] == 3 and [c["name"] for c in facets["collections"]] == ["Letters"]
    assert dict(facets["kinds"]) == {"Other": 2, "Email": 1} and dict(facets["decades"]) == {"1990": 1, "2000": 1,
                                                                                             "undated": 1}
    assert [p["title"] for p in historical.listing(con, decade="2000")] == ["The reunion"]


def test_a_paper_written_on_with_word_is_the_paper_it_was(con, cfg, library):
    """With its new words; a title someone gave it and a page someone corrected stay as they put them."""
    write(library / "Letters" / "To Ada.docx", docx(LETTER))
    write(library / "Letters" / "reunion.eml", email_file())
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    to_ada, reunion = (con.execute("SELECT id FROM image WHERE format = ?", (f,)).fetchone()[0] for f in ("docx", "eml"))
    con.execute("UPDATE document SET title = 'To Ada, in spring', source = 'user' WHERE image_id = ?", (to_ada,))
    con.execute("UPDATE paper_page SET text = 'Meet at the lake.', text_source = 'user' WHERE paper_id = ?", (reunion,))
    con.commit()
    write(library / "Letters" / "To Ada.docx", docx([*LETTER, "Come and see us in June."]))
    write(library / "Letters" / "reunion.eml", email_file() + b"See you there.")
    scan(con, cfg)
    assert ingest(con, cfg, show_progress=False).kept == 2
    page, = historical.pages(con, to_ada)
    assert "Mill Road" in page["text"] and "in June" in page["text"]
    assert con.execute("SELECT title FROM document WHERE image_id = ?", (to_ada,)).fetchone()[0] == "To Ada, in spring"
    assert historical.pages(con, reunion)[0]["text"] == "Meet at the lake."
    search.index_new(con)
    assert paper_search.query(con, "June")[0]["id"] == to_ada
    write(library / "Letters" / "To Ada.docx", docx(["The recipe for the apple pie everyone asks about, from the "
                                                     "kitchen of the old house, with butter and cinnamon."]))
    scan(con, cfg)
    assert ingest(con, cfg, show_progress=False).new_images == 1  # another letter under its name


def scans(con, n=3, folder=5):
    return [photo(con, 100 + k, "2026-11-25T10:00:00", "filename", folder=folder, path=f"f{folder}/Scan_{k:03d}.jpg")
            for k in range(n)]


def test_scans_put_together_as_one_paper(con):
    first, second, third = scans(con)
    historical.make(con, first, "Letter", "Letter to Ada", text="Dear Ada,")
    historical.make(con, third, "Letter", "Its last page", text="Your loving sister")  # read as a paper of its own
    citation = con.execute("INSERT INTO citation(image_id, person_id) VALUES (?, ?)",
                           (third, con.execute("INSERT INTO person(name) VALUES ('Ada Miller')").lastrowid)).lastrowid
    assert [b["id"] for b in historical.beside(con, first)] == [second, third]
    assert historical.add_pages(con, first, [second, third]) == 2
    pages = historical.pages(con, first)
    assert [(p["n"], p["image_id"], p["text"]) for p in pages] == [(1, first, "Dear Ada,"), (2, second, None),
                                                                    (3, third, "Your loving sister")]
    assert historical.get(con, third) is None  # a paper no more: its words came along, and what it was a record of
    assert con.execute("SELECT image_id FROM citation WHERE id = ?", (citation,)).fetchone()[0] == first
    # its later pages leave every list, and lead to it
    shown = {r[0] for r in con.execute(f"SELECT i.id FROM image i WHERE {catalog.VISIBLE}")}
    assert first in shown and not {second, third} & shown
    assert [r["id"] for r in catalog.folder_images(con, 5)] == [first]
    assert historical.paper_of(con, third) == first and historical.paper_of(con, first) == first
    historical.move_page(con, first, 3, 2)
    assert [p["image_id"] for p in historical.pages(con, first)] == [first, third, second]
    with pytest.raises(historical.Problem):
        historical.move_page(con, first, 2, 1)  # the first page is the paper itself
    assert historical.take_out(con, first, 2) == third
    assert [p["image_id"] for p in historical.pages(con, first)] == [first, second]
    alone = historical.pages(con, third)
    assert len(alone) == 1 and alone[0]["text"] == "Your loving sister"
    assert historical.get(con, third)["title"] == "Letter to Ada (page 2)"
    with pytest.raises(historical.Problem):
        historical.not_a_paper(con, second)  # a page of another: taken out first
    historical.not_a_paper(con, first)
    assert historical.get(con, first) is None and catalog.image(con, second)["page_of"] is None
    assert tuple(con.execute("SELECT is_paper, by FROM paper_check WHERE image_id = ?", (first,)).fetchone()) ==            (0, "user")


@pytest.fixture
def letter(con, cfg, library):
    """A letter of three scans in lib/Letters, put together as one paper: its images, in order."""
    for n in (1, 2, 3):
        write_jpeg(library / "Letters" / f"s{n}.jpg", color=(n * 20, 9, 9))
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    ids = [r[0] for r in con.execute("SELECT image_id FROM file WHERE path LIKE '%Letters%' ORDER BY path")]
    historical.make(con, ids[0], "Letter", "Letter to Ada", text="Dear Ada,")
    historical.make(con, ids[2], "Letter", "Its last page", text="Your loving sister")
    historical.add_pages(con, ids[0], ids[1:])
    con.commit()
    return ids


def in_library(con, ids):
    return [bool(con.execute("SELECT 1 FROM file WHERE image_id = ? AND NOT missing", (i,)).fetchone()) for i in ids]


def test_a_paper_is_removed_and_restored_with_its_pages(con, cfg, library, letter):
    """Its later pages are in no list of their own: they go to Removed with the first, and come back with it, or with
    any of them put back from its own page."""
    client = TestClient(webapp.create_app(cfg), client=LAN)
    assert client.post(f"/api/images/{letter[0]}/remove", headers=APP).json()["moved"] == 3
    assert in_library(con, letter) == [False] * 3 and not list((library / "Letters").glob("*.jpg"))
    assert len(cleanup.removed_batches(con)) == 1
    page_file = con.execute("SELECT id FROM file WHERE image_id = ?", (letter[1],)).fetchone()[0]
    assert client.post(f"/api/files/{page_file}/restore", headers=APP).json()["moved"] == 3
    assert in_library(con, letter) == [True] * 3 and client.get(f"/historical/{letter[0]}").status_code == 200
    cleanup.remove_images(con, cfg, letter[:1], "test")
    assert cleanup.empty_removed(con, cfg).moved == 3


def test_a_copy_of_a_papers_first_page_goes_alone(con, cfg, library, letter):
    (library / "Backup").mkdir()
    (library / "Backup" / "s1.jpg").write_bytes((library / "Letters" / "s1.jpg").read_bytes())
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    first = con.execute("SELECT id FROM file WHERE path = ?", (rel("Letters", "s1.jpg"),)).fetchone()[0]
    assert cleanup.remove_files(con, cfg, [first], "test", keep_last_copy=False).moved == 1
    assert in_library(con, letter) == [True] * 3


def test_a_papers_first_page_stays_for_pages_that_may_not_go(con, cfg, library, letter):
    """A member removing what they uploaded never takes someone else's scans along, nor does a damaged first page its
    good ones: the first page stays, and says why."""
    (library / "Uploads").mkdir()
    (library / "Letters" / "s1.jpg").rename(library / "Uploads" / "s1.jpg")
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    first = con.execute("SELECT id FROM file WHERE image_id = ? AND NOT missing", (letter[0],)).fetchone()[0]
    r = cleanup.remove_files(con, cfg, [first], "test", keep_last_copy=False, pages_in=rel("Uploads"))
    assert r.moved == 0 and "take them out of the document first" in r.errors[0]
    con.execute("UPDATE file SET damage = 'cut short' WHERE id = ?", (first,))
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    r = client.post("/api/damaged/remove", json={"image_ids": [first], "reason": "damaged"}, headers=APP).json()
    assert r["moved"] == 0 and in_library(con, letter) == [True] * 3


def test_pages_whose_first_page_is_gone_for_good_are_documents_again(con, cfg, library, letter):
    """A first page that went to Removed alone (its pages were put back since): once it is deleted there, each page
    left is a document of its own, with its words."""
    cleanup.remove_images(con, cfg, letter[:1], "test")
    con.execute("""UPDATE file SET removed_batch = removed_batch + 1 WHERE image_id = ?""", (letter[0],))
    con.commit()
    batch = con.execute("SELECT removed_batch FROM file WHERE image_id = ?", (letter[1],)).fetchone()[0]
    assert cleanup.restore(con, cfg, batch=batch).moved == 2
    assert cleanup.empty_removed(con, cfg).moved == 1
    client = TestClient(webapp.create_app(cfg), client=LAN)
    for i, words in zip(letter[1:], (None, "Your loving sister")):
        assert catalog.image(con, i)["page_of"] is None and historical.pages(con, i)[0]["text"] == words
        assert client.get(f"/historical/{i}").status_code == 200
    assert historical.get(con, letter[1])["title"] == "Letter to Ada (page 2)"


def test_scans_numbered_without_zeros(con):
    """Scan 2 comes before Scan 10, as the scanner counted."""
    ids = [photo(con, n, None, path=f"f1/Scan {n}.jpg") for n in range(1, 13)]
    for first in ids[:2]:
        historical.mark(con, first, "Letter", "A letter")
    assert [b["id"] for b in historical.beside(con, ids[0])] == ids[1:]
    assert [b["id"] for b in historical.beside(con, ids[1], most=9)] == ids[2:11]


def test_pages_waiting_to_be_read_are_those_the_worker_reads(con):
    letter, gone = (photo(con, n, None, path=f"f1/{n}.jpg") for n in (1, 2))
    for image_id in (letter, gone):
        historical.mark(con, image_id, "Letter", "A letter")
    assert historical.counts(con) == {"papers": 2, "pages": 2, "to_read": 2}
    con.execute("UPDATE file SET missing = 1 WHERE image_id = ?", (gone,))
    assert historical.counts(con) == {"papers": 1, "pages": 1, "to_read": 1}
    assert [r["paper_id"] for r in paper_reading.pages_waiting(con)] == [letter]


def test_documents_from_a_family_tree_and_from_a_reading_have_their_page(con):
    """A scan a family tree says is a record of someone, or of something it cites, or one read into the family tree,
    becomes a paper like any other: its page is shown, and the AI reads it."""
    certificate, census, clipping, letter, later = scans(con, 5)
    gedcom_import.apply(con, gedcom_import.start(con, "tree.ged", "\n".join((
        "0 HEAD", "1 GEDC", "2 VERS 5.5.1", "1 CHAR UTF-8", "0 @I1@ INDI", "1 NAME Ben /Baker/", "1 SOUR @S1@", "1 OBJE",
        "2 FILE f5/Scan_000.jpg", "3 FORM jpg", "4 TYPE certificate", "2 TITL His birth", "0 @S1@ SOUR",
        "1 TITL The 1950 census", "1 OBJE", "2 FILE f5/Scan_001.jpg", "0 TRLR", "")).encode()))
    historical.make(con, letter, "Letter", "Letter to Ada")
    historical.add_pages(con, letter, [later])
    ada = con.execute("INSERT INTO person(name) VALUES ('Ada Miller')").lastrowid
    found = {"kind": "obituary", "about": "p1", "people": [{"id": "p1", "name": "Ada Miller"}]}
    for image in (clipping, later):  # a page of a paper: the paper it is in is the record of her
        family_reader._cite(con, found, {"p1": ada}, {"p1"}, image)
    con.commit()
    assert {i: [p["image_id"] for p in historical.pages(con, i)] for i in (certificate, census, clipping, letter, later)
            } == {certificate: [certificate], census: [census], clipping: [clipping], letter: [letter, later], later: []}
    assert {(p["paper_id"], p["n"]) for p in paper_reading.pages_waiting(con)} == {
        (certificate, 1), (census, 1), (clipping, 1), (letter, 1), (letter, 2)}
    assert {r[0] for r in con.execute("SELECT image_id FROM citation WHERE person_id = ?", (ada,))} == {clipping, letter}


def test_what_a_person_says_of_a_paper(con):
    (first,) = scans(con, 1)
    historical.mark(con, first, "Letter", "To Ada")
    historical.set_details(con, first, historical.Details("Letter", "To Ada", "June 3, 1931", "Ben", "Ada"))
    paper = historical.get(con, first)
    assert (paper["written_from"], paper["written_to"], paper["sender"], paper["source"]) == \
           ("1931-06-03", "1931-06-03", "Ben", "user")
    historical.set_details(con, first, historical.Details("Letter", "Old", "1776"))  # papers go back before photos
    assert historical.get(con, first)["written_from"] == "1776-01-01"
    with pytest.raises(historical.Problem):
        historical.set_details(con, first, historical.Details("Letter", "x", "the day after the storm"))
    historical.set_text(con, first, 1, "  Dear   Ada  ")
    page = historical.pages(con, first)[0]
    assert (page["text"], page["text_source"]) == ("Dear Ada", "user")
    with pytest.raises(historical.Problem):
        historical.read_again(con, first, 1)  # a person's words are kept


# ---- the AI reading ---------------------------------------------------------------------------------------------------

def tokens_of(content: str, unsure_word: str = "") -> list:
    """An answer's tokens, a word at a time, each sure but the unsure one."""
    out, word = [], ""
    for ch in content:
        word += ch
        if ch in ' ",\n:{}':
            out.append(word)
            word = ""
    out.append(word)
    return [{"token": t, "logprob": math.log(0.05 if unsure_word and unsure_word in t else 0.97)} for t in out if t]


class Reader:
    """The AI reading pages: answers by the preview it is sent (each a solid color: the image's id), with tokens."""
    model = "reader"

    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def chat_json(self, system, user, schema, images=(), temperature=0.1, max_tokens=1024, logprobs=0):
        with Image.open(io.BytesIO(images[0])) as im:
            key = im.convert("RGB").getpixel((0, 0))[0]
        self.asked.append((key, "is_document" in schema["properties"]))
        found = self.answers[key]
        if isinstance(found, Exception):
            raise found
        content = json.dumps(found)
        return found, llm.Usage(0, 0, 0.0, tokens_of(content, found.get("unsure_word", "")))

    def model_problem(self):
        return None


def preview(cfg, con, image_id, shade):
    sha = catalog.image(con, image_id)["sha256"]
    path = cfg.preview_path(sha)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (30, 40), (shade, 0, 0)).save(path, "JPEG", quality=100)


def described(con, image_id, photo_type="document/screenshot"):
    con.execute("""INSERT INTO analysis(image_id, model, prompt_version, created_at, photo_type, raw_json)
                   VALUES (?, 'm', 1, '2026-11-25', ?, '{}')""", (image_id, photo_type))


def test_the_ai_reads_pages_and_finds_papers(con, cfg, monkeypatch):
    letter, shot, phone, grouped_first, grouped_next, portrait = (
        photo(con, n, "2026-11-25T10:00:00", "filename", path=f"f1/{name}")
        for n, name in ((10, "scan10.jpg"), (20, "Screenshot_2024.png"), (30, "IMG_30.png"), (40, "a.jpg"),
                        (50, "b.jpg"), (60, "p.jpg")))
    con.execute("UPDATE image SET format = 'png', width = 1080, height = 2400 WHERE id = ?", (phone,))  # a phone's screen
    for image_id in (letter, shot, phone, portrait):  # all called a document by the describing AI
        described(con, image_id)
    historical.mark(con, grouped_first, "Letter", "Two pages")  # by hand: its words read, the kind kept
    historical.add_pages(con, grouped_first, [grouped_next])
    con.commit()
    for image_id, shade in ((letter, 10), (grouped_first, 40), (grouped_next, 50), (portrait, 60)):
        preview(cfg, con, image_id, shade)
    assert paper_reading.candidates(con) == [portrait, letter]  # not the screenshot by name, nor the phone's screen
    reader = Reader({
        10: {"is_document": True, "kind": "Letter", "title": "Letter to Ada", "written": "June 3, 1931",
             "language": "English", "handwritten": True, "text": "Dear Ada,\nThe farm is sold.\nLove, Ben",
             "unsure_word": "farm"},
        40: {"blank": False, "text": "Dear Ada,\nIt rained.\nIt rained.\nIt rained.\nIt rained.\nIt rained."},
        50: ValueError("not JSON"),
        60: {"is_document": False, "kind": "Other", "title": "", "written": "", "language": "", "handwritten": False,
             "text": ""}})
    monkeypatch.setattr(paper_reading, "client_for", lambda cfg_: reader)
    assert paper_reading.read_waiting(con, cfg, stop=lambda: True) == (0, 0) and reader.asked == []
    assert paper_reading.read_waiting(con, cfg) == (1, 2)
    assert (40, False) in reader.asked and (50, False) in reader.asked and (10, True) in reader.asked
    page = historical.pages(con, grouped_first)[0]
    assert page["text"] == "Dear Ada,\nIt rained." and page["unsure"] == [1]  # cut where it began repeating itself
    assert historical.get(con, grouped_first)["kind"] == "Letter"  # said by hand: the AI reads its words only
    assert historical.pages(con, grouped_first)[1]["text"] is None  # couldn't be read: tried again later
    paper = historical.get(con, letter)
    assert (paper["kind"], paper["title"], paper["written_from"], paper["source"]) == \
           ("Letter", "Letter to Ada", "1931-06-03", "auto")
    read = historical.pages(con, letter)[0]
    assert read["text"] == "Dear Ada,\nThe farm is sold.\nLove, Ben" and read["unsure"] == [1]
    assert historical.get(con, portrait) is None
    assert tuple(con.execute("SELECT is_paper, by, model FROM paper_check WHERE image_id = ?",
                             (portrait,)).fetchone()) == (0, "ai", "reader")
    assert paper_reading.candidates(con) == []  # each asked once
    assert [(r["paper_id"], r["n"]) for r in paper_reading.pages_waiting(con)] == []  # the failed one waits a while
    # a person's word wins: no paper is made of a photo they said is none
    historical.not_a_paper(con, letter)
    con.commit()
    assert paper_reading.candidates(con) == []


class Numbered:
    """The AI reading the pages of one paper: page n is sent 10 + n dots wide (numbered), and answer(n) says it."""
    model = "reader"

    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def chat_json(self, system, user, schema, images=(), **more):
        with Image.open(io.BytesIO(images[0])) as im:
            n = im.width - 10
        self.asked.append(n)
        return {"blank": False, "text": self.answer(n)}, llm.Usage(0, 0, 0.0, [])

    def model_problem(self):
        return None


@pytest.fixture
def numbered(monkeypatch):
    monkeypatch.setattr(paper_reading, "page_picture", lambda con, cfg, p, n, *a: Image.new("RGB", (10 + n, 12)))


def test_words_stay_with_the_scan_they_were_read_from(con, cfg, numbered):
    """Pages may be moved, or said to be blank, in the web app while the AI reads one."""
    first, second, third, fourth = scans(con, 4)
    historical.mark(con, first, "Letter", "Letter to Ada")
    historical.add_pages(con, first, [second, third, fourth])
    con.commit()

    def meanwhile(change):
        web = db.connect(cfg)
        change(web)
        web.commit()
        web.close()

    def answer(n):
        if n == 2:
            meanwhile(lambda web: historical.move_page(web, first, 3, 2))
        if n == 4:
            meanwhile(lambda web: web.execute("UPDATE paper_page SET blank = 1 WHERE image_id = ?", (fourth,)))
        return f"the words of page {n}"

    for n in (2, 4):
        paper_reading.read_page(con, cfg, Numbered(answer), first, n)
    # page 3 has its words by now, the scan that was there when a pass began being page 2: not read a second time
    reader = Numbered(answer)
    paper_reading.read_page(con, cfg, reader, first, 3)
    assert reader.asked == []
    kept = {r["image_id"]: (r["n"], r["text"]) for r in historical.pages(con, first)}
    assert kept[second] == (3, "the words of page 2") and kept[third] == (2, None)
    assert kept[fourth] == (4, None)  # a person's word on it


def test_a_page_that_cant_be_read_keeps_no_other_waiting(con, cfg, numbered, monkeypatch):
    first, *rest = scans(con, 5)
    historical.mark(con, first, "Book", "Farm accounts")
    historical.add_pages(con, first, rest)
    con.commit()

    def answer(n):
        if n == 2:
            raise llm.CutOff("a dense table")
        return f"page {n}"

    reader = Numbered(answer)
    monkeypatch.setattr(paper_reading, "client_for", lambda cfg_: reader)
    said = lambda: [p["text"] for p in historical.pages(con, first)]  # noqa: E731
    paper_reading.read_waiting(con, cfg)
    assert said() == ["page 1", None, "page 3", "page 4", "page 5"]
    assert paper_reading.pages_waiting(con) == [] and paper_cards.waiting(con) == []  # it waits, and the card with it
    for _ in range(paper_cards.TRIES - 1):
        con.execute("UPDATE retry SET next_at = 0")
        con.commit()
        paper_reading.read_waiting(con, cfg)
    assert [n for n in reader.asked if n != 2] == [1, 3, 4, 5]  # only the one that failed was asked about again
    assert paper_cards.waiting(con) == [first]  # summed up without it
    # its wait goes with the scan, wherever it is moved, and is over once someone types its words
    historical.move_page(con, first, 2, 4)
    assert paper_reading.pages_waiting(con) == []
    historical.set_text(con, first, 4, "Eggs, 40 cents")
    assert con.execute("SELECT count(*) FROM retry").fetchone()[0] == 0


def test_a_paper_whose_first_page_fails_waits_whole_for_the_next_pass(con, cfg, numbered, monkeypatch):
    """It may be its file that can't be read just now: its pages don't fail one after the other."""
    first, *rest = scans(con, 3)
    historical.mark(con, first, "Book", "Farm accounts")
    historical.add_pages(con, first, rest)
    con.commit()

    def answer(n):
        if n == 1:
            raise ValueError("not JSON")
        return f"page {n}"

    reader = Numbered(answer)
    monkeypatch.setattr(paper_reading, "client_for", lambda cfg_: reader)
    paper_reading.read_waiting(con, cfg)
    assert set(reader.asked) == {1}
    paper_reading.read_waiting(con, cfg)
    assert [p["text"] for p in historical.pages(con, first)] == [None, "page 2", "page 3"]


def test_lines_said_several_times():
    """A line repeated to the end is the AI going round in circles; one with more after it may be on the page."""
    tidy = lambda text: paper_reading.tidy_reading(text, None)  # noqa: E731
    letter = "Dear Ada,\n[?]\n[?]\n[?]\n[?]\nThe farm is sold.\nRuth Baker"
    assert tidy(letter) == (letter, [])
    receipt = "Mill Road store\n0.50\nEggs\n0.50\n0.50\n0.50\n0.50\nPaid, Ben Baker"
    assert tidy(receipt) == (receipt, [3, 4, 5, 6])  # the lines themselves, not the first that says the same
    assert tidy("Dear Ada,\n\n\n\nIt rained.\nIt  rained.\nIt rained. \nIt rained.\nIt rained.\n") == \
        ("Dear Ada,\n\nIt rained.", [2])


def test_how_sure_each_line_was():
    content = json.dumps({"blank": False, "text": "Dear Ada,\nThe farm is sold.\n\nLove"})
    sure = paper_reading.line_sureness(tokens_of(content, "farm"), "Dear Ada,\nThe farm is sold.\n\nLove")
    assert len(sure) == 4 and sure[0] > 0.9 and sure[1] < 0.1 and sure[3] > 0.9
    assert paper_reading.line_sureness([], "x") is None
    text, unsure = paper_reading.tidy_reading("Dear Ada,\nThe farm is sold.\n\nLove", sure)
    assert unsure == [1] and text == "Dear Ada,\nThe farm is sold.\n\nLove"
    # a handwritten date read as another alphabet's digits (as ministral-3 read one, 2026-11-26): unsure, whatever
    # the odds; a page written in that alphabet is not
    persian = "".join(chr(0x06F0 + d) for d in (3, 1, 0, 2, 0, 0, 4))
    assert paper_reading.tidy_reading(f"Name: John Baker\nDied: {persian}\nin: Bay City", None)[1] == [1]
    cyrillic = "".join(chr(0x0410 + k) for k in range(8))
    assert paper_reading.tidy_reading(f"{cyrillic}\n{cyrillic} 1931", None)[1] == []


# ---- the pages people see ---------------------------------------------------------------------------------------------

def test_the_historical_pages(con, cfg, library):
    write(library / "Letters" / "To Ada.docx", docx(LETTER, "To Ada"))
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    first, second = scans(con, 2, folder=1)
    historical.make(con, first, "Letter", "Two pages", text="Dear Ada,\nThe farm is sold.", unsure=[1])
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)
    page = client.get("/historical").text
    assert "To Ada" in page and "Two pages" in page and 'href="/historical"' in page
    assert "Lines the AI wasn't sure of" in page  # the paper with an unsure line, to check
    to_check = client.get("/historical?check=1").text
    assert "Two pages" in to_check and "To Ada" not in to_check and f"/historical/{first}#page-1" in to_check
    assert "Two pages" in client.get("/historical?kind=Letter").text
    assert "To Ada" not in client.get("/historical?kind=Letter").text
    paper = client.get(f"/historical/{first}").text
    assert '<p class="unsure">The farm is sold.</p>' in paper and "Copied out by the AI" in paper
    assert f'value="{second}"' in paper  # the scan after it, to add as its next page
    r = client.post(f"/api/historical/{first}/pages", json={"images": [second]}, headers=APP)
    assert r.status_code == 200 and r.json()["undo"]
    assert client.get(f"/historical/{second}", follow_redirects=False).headers["location"] == \
           f"/historical/{first}#page-2"
    r = client.post(f"/api/historical/{first}/pages/1/text", json={"text": "Dear Ada,\nThe farm is sold!"},
                    headers=APP)
    assert historical.pages(con, first)[0]["text_source"] == "user"
    changes.undo(con, r.json()["undo"])
    assert historical.pages(con, first)[0]["text"] == "Dear Ada,\nThe farm is sold."
    r = client.post(f"/api/historical/{first}/details", json={"kind": "Letter", "title": "From Ben",
                                                              "written": "spring 1931"}, headers=APP)
    assert r.status_code == 200 and historical.get(con, first)["written_from"] == "1931-03-01"
    assert client.post(f"/api/historical/{first}/details", json={"kind": "Letter", "written": "someday"},
                       headers=APP).status_code == 400
    assert client.post(f"/api/historical/{first}/pages/2/take-out", headers=APP).status_code == 200
    assert historical.paper_of(con, second) == second
    # the photo page's own "Is this a document?" still works, through the same papers
    assert client.post(f"/api/images/{second}/document/remove", headers=APP).status_code == 200
    assert historical.get(con, second) is None
    assert 'href="/historical"' in client.get("/people").text  # in the menu


def test_words_typed_for_a_page_stay_with_it_when_it_moves(con, cfg):
    """The address a page's words are sent to says which page it is in order, and that changes: what the script keeps
    of words not saved yet (app.js draftForms) goes by the page's own scan."""
    first, second, third = scans(con)
    historical.make(con, first, "Letter", "Letter to Ada")
    historical.add_pages(con, first, [second, third])
    con.commit()
    client = TestClient(webapp.create_app(cfg), client=LAN)

    def boxes():
        return re.findall(r'<form data-api="/api/historical/\d+/pages/(\d)/text" data-draft="page (\d+)"',
                          client.get(f"/historical/{first}").text)
    assert boxes() == [("1", str(first)), ("2", str(second)), ("3", str(third))]
    assert client.post(f"/api/historical/{first}/pages/3/move", json={"to": 2}, headers=APP).status_code == 200
    assert boxes() == [("1", str(first)), ("2", str(third)), ("3", str(second))]
    script = (Path(webapp.__file__).parent / "static" / "app.js").read_text(encoding="utf-8")
    assert "[form.dataset.draft ?? url, ...given]" in script


def test_members_see_papers_as_photos(con, cfg):
    emma = con.execute("INSERT INTO person(name) VALUES ('Emma Miller')").lastrowid
    zed = con.execute("INSERT INTO person(name) VALUES ('Zed Stranger')").lastrowid
    hers, theirs, page2 = scans(con, 3, folder=1)
    historical.make(con, hers, "Letter", "Letter to Emma", text="Dear Emma")
    historical.add_pages(con, hers, [page2])
    historical.make(con, theirs, "Letter", "Letter to Zed", text="Dear Zed")
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')", (hers, emma))
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')", (theirs, zed))
    con.commit()
    accounts.add(con, "admin@example.com", None, "admin")
    member = accounts.add(con, "emma@example.com", emma)
    settings.save(con, cfg, {"accounts_enabled": True})
    c = TestClient(webapp.create_app(cfg), client=LAN, follow_redirects=False)
    c.cookies.set(accounts.COOKIE, accounts.new_session(con, member, 30))
    page = c.get("/historical").text
    every = c.get("/historical?all=1").text
    assert "Letter to Emma" in every and "Letter to Zed" not in every
    assert c.get(f"/historical/{hers}").status_code == 200 and c.get(f"/historical/{theirs}").status_code == 404
    assert f'"/historical/person/{emma}"' in page and f'"/historical/person/{zed}"' not in page  # by person
    assert c.get(f"/historical/person/{emma}").status_code == 200
    assert c.get(f"/historical/person/{zed}").status_code == 404  # outside her part of the family
    sha = catalog.image(con, page2)["sha256"]
    assert f"/p/{sha}" in c.get(f"/historical/{hers}").text  # her paper's later page, which no list shows
    assert 'href="/historical"' in c.get("/people").text
    assert c.post(f"/api/historical/{theirs}/pages/1/text", json={"text": "x"}, headers=APP).status_code == 404


def member_of(con, cfg, person_id):
    """Emma's browser, signed in as a family member, and an admin's, on one site."""
    admin, member = (accounts.add(con, "admin@example.com", None, "admin"),
                     accounts.add(con, "emma@example.com", person_id))
    settings.save(con, cfg, {"accounts_enabled": True})
    con.commit()
    app, out = webapp.create_app(cfg), []
    for account in (member, admin):
        c = TestClient(app, client=LAN, follow_redirects=False)
        c.cookies.set(accounts.COOKIE, accounts.new_session(con, account, 30))
        out.append(c)
    return out


def test_a_hidden_page_is_out_of_a_members_paper(con, cfg):
    """Hiding one page from family members takes its words with it, not only its picture: on the paper, in a search
    (of the page's words alone it finds nothing), and in what the API's apps read. The other pages stay."""
    emma = con.execute("INSERT INTO person(name) VALUES ('Emma Miller')").lastrowid
    first, card, last = scans(con, 3, folder=1)
    historical.make(con, first, "Letter", "Letters", text="Dear Emma")
    historical.make(con, card, "Other", "Card", text="account 123 sesame")
    historical.make(con, last, "Letter", "The end", text="with love, Ruth")
    historical.add_pages(con, first, [card, last])
    paper_cards.confirm(con, first, emma, True)
    search.index_new(con)
    con.commit()
    member, admin = member_of(con, cfg, emma)
    token = {"Authorization": f"Bearer {apps.make_token(con, 2, 'reader', 'read')}"}
    con.commit()

    def pages():
        return ("sesame" in member.get(f"/historical/{first}").text,
                "sesame</mark>" in member.get("/search/papers?q=sesame").text,
                "sesame" in member.get(f"/api/v1/papers/{first}", headers=token).text)

    assert pages() == (True, True, True)
    assert admin.post(f"/api/images/{card}/hidden", json={"hidden": True}, headers=APP).status_code == 200
    assert pages() == (False, False, False)
    shown = member.get(f"/historical/{first}").text
    assert "Dear Emma" in shown and "with love, Ruth" in shown
    assert "Ruth</mark>" in member.get("/search/papers?q=Ruth").text
    assert member.get(f"/image/{card}").status_code == 404
    for change in ("text", "read-again", "move", "take-out"):  # nor changed by someone who can't see it
        r = member.post(f"/api/historical/{first}/pages/2/{change}", json={"text": "x", "to": 3}, headers=APP)
        assert r.status_code == 404, change
    assert "sesame" in admin.get(f"/historical/{first}").text
    assert "sesame</mark>" in admin.get("/search/papers?q=sesame").text


def test_who_is_only_on_a_hidden_page(con, cfg):
    """Emma is on page 2 of a paper alone, her mother on pages 1 and 2: with page 2 hidden, Emma's family don't see
    the paper through her, and nobody is told who is on that page. Shown by hand, it is no less so."""
    emma, ada = (con.execute("INSERT INTO person(name) VALUES (?)", (n,)).lastrowid
                 for n in ("Emma Miller", "Ada Miller"))
    con.execute("INSERT INTO parent(child_id, parent_id) VALUES (?, ?)", (emma, ada))
    first, card = scans(con, 2, folder=1)
    historical.make(con, first, "Letter", "Letters", text="Dear Ada")
    historical.make(con, card, "Other", "Card", text="account 123")
    historical.add_pages(con, first, [card])
    pages_of = {emma: "[2]", ada: "[1, 2]"}
    for pid, pages in pages_of.items():
        paper_cards.confirm(con, first, pid, True)
        con.execute("UPDATE paper_person SET pages = ? WHERE person_id = ?", (pages, pid))
    con.commit()
    member, admin = member_of(con, cfg, emma)
    hide = lambda hidden: admin.post(f"/api/images/{card}/hidden", json={"hidden": hidden}, headers=APP)  # noqa: E731
    token = {"Authorization": f"Bearer {apps.make_token(con, 2, 'reader', 'read')}"}
    con.commit()
    who = lambda: {p["name"]: p["pages"] for p in  # noqa: E731
                   member.get(f"/api/v1/papers/{first}", headers=token).json()["people"]}
    assert who() == {"Ada Miller": [1, 2], "Emma Miller": [2]}
    hide(True)
    assert who() == {"Ada Miller": [1]}  # still theirs to see, for Ada on page 1
    page = member.get(f"/historical/{first}").text
    assert ">page 1</a>" in page and f'"/person/{emma}"' not in page.split("paper-people")[1]
    assert "Letters" in member.get(f"/historical/person/{ada}").text
    assert "Letters" not in member.get(f"/historical/person/{emma}").text
    assert "Emma Miller" in admin.get(f"/historical/{first}").text
    con.execute("DELETE FROM paper_person WHERE person_id = ?", (ada,))
    con.commit()
    hide(True)  # (worked out again)
    assert member.get(f"/historical/{first}").status_code == 404
    hide(False)
    assert member.get(f"/historical/{first}").status_code == 200


def test_the_card_tells_of_no_hidden_page(con, cfg):
    """What the AI says of a paper comes from the pages family members may read: hiding one has the paper summed up
    again without it, at once in what is shown, and showing it again brings it back."""
    con.execute("INSERT INTO person(name) VALUES ('Emma Miller')").lastrowid
    first, card, other = scans(con, 3, folder=1)
    for page, text in ((first, "Dear Emma"), (card, "account 123 sesame"), (other, "One page, on its own")):
        historical.make(con, page, "Letter", "Letters", text=text)
    historical.add_pages(con, first, [card])
    con.execute("UPDATE document SET source = 'auto'")
    con.commit()

    class Summer:
        model, asked = "summer", []

        def chat_json(self, system, user, schema, **_):
            self.asked.append(user)
            return {"summary": f"A paper{' with an account' if 'sesame' in user else ''}."}, None

    ai, app = Summer(), TestClient(webapp.create_app(cfg), client=LAN)
    said = lambda: con.execute("SELECT summary FROM document WHERE image_id = ?", (first,)).fetchone()[0]  # noqa: E731
    paper_cards.make_waiting(con, ai)
    assert said() == "A paper with an account."
    con.execute("UPDATE document SET places = '[\"Mill Road\"]' WHERE image_id = ?", (first,))
    con.commit()
    hid = app.post(f"/api/images/{card}/hidden", json={"hidden": True}, headers=APP).json()["undo"]
    assert said() is None and paper_cards.waiting(con) == [first]  # the other paper keeps its card
    assert "Mill Road" not in app.get(f"/historical/{first}").text
    paper_cards.make_waiting(con, ai)
    assert said() == "A paper." and "sesame" not in ai.asked[-1]
    assert app.post(f"/api/changes/{hid}/undo", headers=APP).status_code == 200
    paper_cards.make_waiting(con, ai)
    assert said() == "A paper with an account." and "sesame" in ai.asked[-1]
    # a summary someone wrote is theirs to put right
    app.post(f"/api/historical/{first}/details", json={"kind": "Letter", "summary": "Ruth's account."}, headers=APP)
    r = app.post(f"/api/images/{card}/hidden", json={"hidden": True}, headers=APP).json()
    assert said() == "Ruth's account." and "check that it says nothing of this page" in r["message"]
    con.execute("UPDATE image SET hidden = 1 WHERE id = ?", (first,))  # hidden whole: told of whole, to the admins
    con.execute("UPDATE image SET hidden = 1 WHERE id = ?", (card,))
    assert "sesame" in paper_cards.words_of(con, first)


def test_a_page_in_a_hidden_folder_is_out_of_a_members_paper(con, cfg):
    emma = con.execute("INSERT INTO person(name) VALUES ('Emma Miller')").lastrowid
    first, _ = scans(con, 2, folder=1)
    private = photo(con, 9, None, path="private/scan009.jpg", folder=9)
    historical.make(con, first, "Letter", "Letters", text="Dear Emma")
    historical.add_pages(con, first, [private])
    paper_cards.confirm(con, first, emma, True)
    con.execute("UPDATE folder SET path = 'private' WHERE id = 9")
    con.commit()
    member = dict(accounts.get(con, accounts.add(con, "emma@example.com", emma)))
    assert private in access.compute(con, member).images
    con.execute("UPDATE folder SET hidden = 1 WHERE id = 9")
    assert access.compute(con, member).images == {first}


def test_a_paper_is_seen_by_who_is_on_any_of_its_pages(con, cfg):
    """A page put into a paper whose cover shows nobody: whoever saw the page for someone on it sees the paper, as the
    Historical page's own links have it; but not when the page they are on is the one an admin hid."""
    emma = con.execute("INSERT INTO person(name) VALUES ('Emma Miller')").lastrowid
    cover, page2, page3 = scans(con, 3, folder=1)
    for i in (cover, page2):
        historical.make(con, i, "Other", "Scrapbook", text="Summers")
    con.execute("""INSERT INTO face(image_id, x1, y1, x2, y2, det_score, quality, embedding, person_id, assigned_by)
                   VALUES (?, 0, 0, 1, 1, 0.9, 20, x'00', ?, 'user')""", (page2, emma))
    con.execute("INSERT INTO image_person(image_id, person_id, added_at) VALUES (?, ?, '2026-01-01')", (page3, emma))
    con.commit()
    member, admin = member_of(con, cfg, emma)
    assert member.get(f"/historical/{page2}").status_code == 200
    assert member.get(f"/historical/{cover}").status_code == 404
    body = {"images": [page2, page3]}
    assert admin.post(f"/api/historical/{cover}/pages", json=body, headers=APP).status_code == 200
    assert member.get(f"/historical/{cover}").status_code == 200
    assert member.get(f"/historical/{page2}").headers["location"] == f"/historical/{cover}#page-2"
    for page, still in ((page2, 200), (page3, 404)):  # hidden one after the other
        admin.post(f"/api/images/{page}/hidden", json={"hidden": True}, headers=APP)
        assert member.get(f"/historical/{cover}").status_code == still


def test_papers_stay_out_of_the_photo_places(con, cfg):
    ids = [photo(con, n, f"2015-06-0{n}T10:00:00", "exif", path=f"f1/{n}.jpg") for n in range(1, 6)]
    con.execute("UPDATE image SET phash = 12345")  # all alike to a fingerprint, as printed forms are
    for n, paper in enumerate(ids[:4]):
        historical.make(con, paper, "Letter", f"Letter {n}")
    con.commit()
    dedup.group(con)
    assert con.execute("SELECT count(*) FROM image WHERE dup_group_id IS NOT NULL").fetchone()[0] == 0
    assert [r["id"] for r in catalog.year_images(con, 2015)] == [ids[4]]
    assert catalog.timeline(con) == {2015: {6: 1}}
    # five photos that week, four of them papers: too few photos for a memory (memories.LEAST)
    assert memories.years_ago(con, date(2026, 6, 3)) == []


def test_reorganizing_leaves_papers_where_they_are(con, cfg, library):
    write(library / "Letters" / "To Ada.docx", docx(LETTER))
    scan(con, cfg)
    ingest(con, cfg, show_progress=False)
    plan = reorganize.plan(con, cfg, by_type=False)
    assert not any(m.old.endswith("To Ada.docx") for m in plan.moves)
    assert not any(m.new.endswith("To Ada.docx") for m in plan.moves)


def test_private_papers_by_their_words(con):
    ssn, old, deed = scans(con, 3)
    historical.make(con, ssn, "Work record", "Pay stub", text="Employee 123-45-6789")
    historical.make(con, old, "Birth certificate", "A birth, 1890")
    con.execute("UPDATE document SET written_to = '1890-01-01' WHERE image_id = ?", (old,))
    historical.make(con, deed, "Property record", "Deed", text="The farm on Mill Road")
    con.commit()
    found = {f["id"]: f["kind"] for f in private.suggestions(con)}
    assert found == {ssn: "id"}
