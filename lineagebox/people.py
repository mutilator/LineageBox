"""Faces -> people: cluster unnamed faces, name clusters, and recognize more faces of named people."""
import json
import math
import sqlite3
import zlib
from collections import Counter, defaultdict

import numpy as np
from scipy.sparse import coo_matrix, csr_matrix
from scipy.sparse.csgraph import connected_components
from sklearn.cluster import HDBSCAN
from sklearn.decomposition import PCA

from lineagebox import clock, errors, events, face_ages, family, search, settings, tours
from lineagebox.catalog import VISIBLE
from lineagebox.faces import MIN_QUALITY, usable_faces_sql
from lineagebox.folders import FolderIndex

# Recognition: a face is labeled automatically only when its best person clearly beats the runner-up.
# Measured on the library LineageBox was developed on: the same adult across decades scores 0.6-0.75; two young
# brothers score ~0.5. Their ages don't tell them apart either: the face's estimated age (face_ages.py) put the older
# brother as the older one in 49% of the 1,357 photos with both, so it is no part of recognition. Their birth dates do
# where they can: nobody is recognized in a photo taken before they were born (_before_birth).
TOP_K = 3
AUTO_SIMILARITY = 0.5
AUTO_MARGIN = 0.1

# Suggestions (People → Seen together): an unnamed face in a photo where others are already named is most likely
# someone else, so its closest match is looked for among everyone not in the photo. Measured on that library, on about
# 4,000 hand-named faces in such photos, each compared with the faces of other days only: the closest person not in
# the photo was right 99.7% of the time when they scored 0.35 and beat the next by 0.05, which 91% of the faces did
# (recognition's own bar reached 68%). Being often photographed with the others made it no more right.
SUGGEST_SIMILARITY = 0.35
SUGGEST_MARGIN = 0.05

# A video keeps one face per person (faces.one_per_person, at 0.6 alike), but someone turned away or in other light
# scores less and is kept as a face of their own, often unnamed beside their own named face. Such a face is named
# after whoever on the video's other frames it is most like (nobody named on its own frame: they are someone else
# there). Measured on that library by leaving each named video face out: at 0.5, beating the next person by 0.05, 51%
# of the faces whose person was named elsewhere in their video were named, none as the wrong one of them, and 1.1% of
# those whose person was not got the name of someone who was (brothers, mostly). From 0.35 (93% right) it is only
# suggested, on Cleanup → Confirm faces.
IN_VIDEO_SIMILARITY = 0.5
IN_VIDEO_SUGGEST = 0.35
IN_VIDEO_MARGIN = 0.05

# A video's faces of someone nobody has named yet, grouped so one answer on Name faces covers them (video_groups). The
# same person turned away, in other light or small is a face of their own (faces.one_per_person keeps one per person
# only at 0.6 alike), so a looser likeness joins them. Measured on that library, on the 1,110 times someone named the
# same person a second time in one video by hand: the faces were alike only 0.4 at the median (0.5 at the 90th
# percentile), and the likeness for naming one at once (IN_VIDEO_SIMILARITY) caught 312 of them. Faces sorted clearest
# first, each joining the earlier face it was most like when they scored 0.4 and it beat the next such face by 0.1
# (a face on the same frame never joins): 2,852 of 13,292 video faces joined a clearer one, and of 317 joined pairs
# both named by hand, 17 were two different people (at 0.45: 11 of 217; at 0.5: 4 of 130). Too many to join without
# asking, so the card shows them ticked, for a person to look at and untick.
VIDEO_GROUP_SIMILARITY = 0.4
VIDEO_GROUP_MARGIN = 0.1

# How sure a name is (People → Name faces, Check faces, yes to the surest at once): the share of faces with its score
# for someone, and its lead over the next likeliest person who can be it, that are them. Measured on the library
# LineageBox was developed on by scoring 5,868 faces named by hand against the hand-named faces of other days, as a new
# photo is, and fitted as a logistic curve in the score and the lead: where it says 96% sure, 95.7% were right; 98.6%,
# 99.0%. Checked against people's own answers about 1,483 faces recognized there: as right up to 98.6% sure (it said
# 93.7%, 93.3% were; 98.6%, 98.7%), but of the faces it was surer of than that, 1.4% were someone else all the same (a
# brother, a face too small to tell), so it never says more than SURE_MOST. Below the lead it was measured from
# (SUGGEST_MARGIN), a name can't be told from the next likeliest: a tie is even, and a face that looks more like someone
# else (a recognized face, after more were named) is less than that, down to none.
SURE_BASE, SURE_SCORE, SURE_LEAD = -2.78, 10.48, 17.06
SURE_MOST = 0.98
SURE_BARS = (0.98, 0.95, 0.9)  # what "yes to every face at least this sure" offers
MEASURED_KEY = "recognized_measured"  # settings: the faces named by hand when the recognized ones were last scored


def how_sure(score: float | None, lead: float | None) -> float | None:
    """How likely a face scoring this for someone, this far ahead of the next likeliest, is them: 0 to SURE_MOST (None
    when either isn't known)."""
    if score is None or lead is None:
        return None
    curve = 1 / (1 + math.exp(-(SURE_BASE + SURE_SCORE * score + SURE_LEAD * lead)))
    return max(0.0, min(SURE_MOST, curve, 0.5 + lead / (2 * SUGGEST_MARGIN)))


def _sure_sql(bar: float, f: str = "f") -> str:
    """SQL: a recognized face f is at least bar sure (how_sure, for a bar from 0.5 up to SURE_MOST)."""
    edge = math.log(bar / (1 - bar)) - 1e-9
    return (f"({f}.assign_lead IS NOT NULL AND {SURE_BASE} + {SURE_SCORE} * {f}.assign_score "
            f"+ {SURE_LEAD} * {f}.assign_lead >= {edge} AND {f}.assign_lead >= {(bar - 0.5) * 2 * SUGGEST_MARGIN - 1e-9})")


# The least sure first (how_sure): by the lead up to SUGGEST_MARGIN, where how sure a face is goes by it, then by the
# score and the lead together, as the curve does. One not scored again yet counts as ahead by recognition's bar.
# least_sure_first() sorts the same way.
_LEAST_SURE_FIRST = (f"min(coalesce(f.assign_lead, {AUTO_MARGIN}), {SUGGEST_MARGIN}), "
                     f"{SURE_SCORE} * coalesce(f.assign_score, 0) "
                     f"+ {SURE_LEAD} * coalesce(f.assign_lead, {AUTO_MARGIN}), f.id")

# A face named by hand (person_id, then the account that named it, if any), and one whose name is taken off, by hand or
# recognized, as if it had never been named (assigned_by: why it is set aside, or None to be named again).
_BY_HAND = ("person_id = ?, assigned_by = 'user', assign_score = NULL, assign_lead = NULL, cluster_id = NULL, "
            "named_by = ?")
_UNNAMED = ("person_id = NULL, assigned_by = ?, assign_score = NULL, assign_lead = NULL, cluster_id = NULL, "
            "named_by = NULL")


def _embeddings(rows) -> np.ndarray:
    return np.frombuffer(b"".join(r["embedding"] for r in rows), dtype=np.float32).reshape(len(rows), -1)


def cluster(con: sqlite3.Connection) -> tuple[int, int]:
    """Re-cluster faces that nobody has named or set aside. Returns (clusters, faces in clusters)."""
    rows = con.execute(f"""SELECT f.id, f.image_id, f.embedding FROM face f JOIN image i ON i.id = f.image_id
                           WHERE f.person_id IS NULL AND f.assigned_by IS NULL AND {usable_faces_sql()} AND {VISIBLE}""").fetchall()
    labels = np.full(len(rows), -1)
    if len(rows) >= 4:
        X = _embeddings(rows)
        if len(X) > 2000:
            # Measured on about 8,000 faces of that library: 128 PCA dimensions gave the purest groups (1.9% of pairs
            # inside a group looked like different people, vs 2.6% at 64 dims, which also merged people into giant
            # groups, and 3.7% unreduced) and ran 7x faster than the full 512 dimensions.
            X = PCA(n_components=128, random_state=0).fit_transform(X)
            X /= np.linalg.norm(X, axis=1, keepdims=True)
        # as HDBSCAN(min_cluster_size=4, min_samples=2) groups the faces themselves, from links worked out here
        labels = HDBSCAN(min_cluster_size=4, min_samples=1, metric="precomputed", copy=True).fit_predict(
            _closest_links(X))
    if len(rows) >= 2:
        labels = _small_groups(rows, labels)
    # Written only once the (minute-long) clustering is done, so the database is not locked meanwhile. A face named
    # in the web app during that minute keeps its name and stays out of the groups.
    con.execute("UPDATE face SET cluster_id = NULL WHERE person_id IS NULL")
    con.executemany("UPDATE face SET cluster_id = ? WHERE id = ? AND person_id IS NULL AND assigned_by IS NULL",
                    ((int(label), r["id"]) for r, label in zip(rows, labels) if label >= 0))
    con.commit()
    clustered = int((labels >= 0).sum())
    return len(set(labels[labels >= 0].tolist())), clustered


# The faces most like each one, kept while they are linked (_closest_links), and how many faces are compared with all
# the others at a time: 45,000 faces then take about 150 MB
LINK_NEAR = 16
LINK_ROWS = 256


def _closest_links(X: np.ndarray) -> csr_matrix:
    """The links HDBSCAN groups faces by: of all the ways to join every face to the others, the one with the shortest
    distances in all (their minimum spanning tree), as a sparse table of distances. HDBSCAN given these makes the very
    groups it makes from the faces: with min_samples=2 how close two faces count as is their distance, and it goes by
    nothing but this tree. It works the tree out itself one face at a time, comparing it with all the others, which
    for 12,000 faces took 24 s and for 20,000 four minutes on a fast PC; here faces are compared hundreds at a time,
    as numpy is quick at: 1 s and 3 s, and 17 s for 45,000.

    X: the faces, a row of length 1 each. Every group of linked faces (at first each face alone) is linked to the face
    outside it that is most like one of its own, until all are one (Boruvka's way), but for the largest group, which
    the others are linked to: looking for its own closest would take the longest."""
    n = len(X)
    kept = min(LINK_NEAR, n - 1)
    group = np.arange(n)
    near, alike = np.empty((n, kept), dtype=np.int64), np.empty((n, kept), dtype=np.float32)

    def look(faces: np.ndarray) -> None:
        """The faces outside its group most like each of these, the most alike first."""
        for start in range(0, len(faces), LINK_ROWS):
            some = faces[start:start + LINK_ROWS]
            sims = X[some] @ X.T
            sims[group[some][:, None] == group[None, :]] = -np.inf
            top = np.argpartition(sims, n - kept, axis=1)[:, n - kept:]
            score = np.take_along_axis(sims, top, axis=1)
            order = np.argsort(-score, axis=1)
            near[some] = np.take_along_axis(top, order, axis=1)
            alike[some] = np.take_along_axis(score, order, axis=1)

    def closest() -> tuple[np.ndarray, np.ndarray]:
        """Each face's closest one outside its group, of those kept, and how alike (-inf: all kept are inside)."""
        outside = group[near] != group[:, None]
        first = outside.argmax(axis=1)
        rows = np.arange(n)
        return near[rows, first], np.where(outside.any(axis=1), alike[rows, first], -np.inf)

    look(np.arange(n))
    links = np.zeros((0, 2), dtype=np.int64)
    scores = np.zeros(0, dtype=np.float32)
    count = n
    while count > 1:
        largest = np.bincount(group).argmax()
        to, score = closest()
        best = np.full(count, -np.inf)
        np.maximum.at(best, group, score)
        # those whose kept faces are all in their own group now, unless even the last of them was less alike than what
        # their group has found: nothing beyond it can be its closest
        again = np.nonzero((score == -np.inf) & (alike[:, -1] > best[group]) & (group != largest))[0]
        if len(again):
            look(again)
            to, score = closest()
        order = np.lexsort((-score, group))
        lead = order[np.r_[True, np.diff(group[order]) > 0]]  # each group's most alike
        lead = lead[group[lead] != largest]
        links = np.concatenate([links, np.stack([lead, to[lead]], axis=1)])
        scores = np.concatenate([scores, score[lead]])
        count, group = connected_components(coo_matrix((np.ones(len(links)), links.T), shape=(n, n)), directed=False)
    # two groups that chose each other have one link, not two
    links, once = np.unique(np.sort(links, axis=1), axis=0, return_index=True)
    # never 0, which a sparse table takes for no link: the same picture twice
    distance = np.sqrt(np.maximum(2 - 2 * scores[once].astype(np.float64), 1e-12))
    a, b = links.T
    return coo_matrix((np.r_[distance, distance], (np.r_[a, b], np.r_[b, a])), shape=(n, n)).tocsr()


# Groups of 2 or 3: HDBSCAN groups 4 faces or more (smaller made it split people's groups up: at 2, 1,649 groups of
# that library's 7,716 hand-named faces instead of 347), so someone in only two or three photos was never grouped.
# Among the faces it leaves out, each is linked to its closest other (never one of its own photo: nobody is in a photo
# twice) when they score SMALL_GROUP_SIMILARITY, and what those links join, if 2 or 3 faces, is a group. Measured on
# those hand-named faces (1,354 left out by HDBSCAN): at 0.5, 135 pairs were one person 99.3% of the time and 72
# threes 100% (joined fours and more were 92%, so they are left out); at 0.45, 99.2% and 98.6%.
SMALL_GROUP_SIMILARITY = 0.5
SMALL_GROUP_MOST = 3


def _small_groups(rows, labels: np.ndarray) -> np.ndarray:
    """labels with the faces HDBSCAN left out (-1) grouped in twos and threes where they are plainly one person."""
    left = np.nonzero(labels < 0)[0]
    if len(left) < 2:
        return labels
    X = _embeddings([rows[i] for i in left])
    photo = np.array([rows[i]["image_id"] for i in left])
    closest, score = np.empty(len(left), dtype=int), np.empty(len(left), dtype=np.float32)
    for start in range(0, len(left), 1024):  # 1,024 rows at a time: a big library leaves out thousands
        sims = X[start:start + 1024] @ X.T
        sims[photo[start:start + 1024, None] == photo[None, :]] = -1.0  # itself, and its photo's other faces
        closest[start:start + 1024], score[start:start + 1024] = sims.argmax(axis=1), sims.max(axis=1)
    parent = list(range(len(left)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(left)):
        if score[i] >= SMALL_GROUP_SIMILARITY:
            parent[root(i)] = root(int(closest[i]))
    joined = defaultdict(list)
    for i in range(len(left)):
        joined[root(i)].append(i)
    out, label = labels.copy(), int(labels.max()) + 1
    for members in sorted(joined.values(), key=min):
        if 2 <= len(members) <= SMALL_GROUP_MOST:
            out[left[members]] = label
            label += 1
    return out


def existing_person_id(con: sqlite3.Connection, name: str, pid: int | None = None,
                       among: set[int] | None = None) -> int | None:
    """person_id's answer when the name box means someone already there, else None (nobody new is made)."""
    name = " ".join(name.split())
    if not name:
        raise Problem("Type a name.")
    if pid is not None and (among is None or pid in among):
        row = con.execute("SELECT name FROM person WHERE id = ?", (pid,)).fetchone()
        if row and " ".join(row[0].split()).lower() == name.lower():
            return pid
    found = [r[0] for r in con.execute("SELECT id FROM person WHERE lower(name) = lower(?) ORDER BY id", (name,))
             if among is None or r[0] in among]
    if len(found) == 1:
        return found[0]
    if found:
        raise Problem(f"{len(found)} people are called {name}: pick the one you mean from the names suggested as you "
                      "type.")
    return None


def person_from_box(con: sqlite3.Connection, value) -> int:
    """The person a page's name box sent: their id, picked from its suggestions, else a name that is one person's (a
    reading's or a GEDCOM import's who is who). Raises Problem for someone merged or removed since the page was made,
    and for a name nobody or several people have."""
    value = str(value).strip()
    if value.isdecimal():
        if not con.execute("SELECT 1 FROM person WHERE id = ?", (int(value),)).fetchone():
            raise Problem("Someone picked was merged or removed since the page was opened: reload it and pick again.")
        return int(value)
    found = existing_person_id(con, value)
    if found is None:
        raise Problem(f"Nobody in the tree is called {' '.join(value.split())}.")
    return found


def person_id(con: sqlite3.Connection, name: str, pid: int | None = None, among: set[int] | None = None,
              added_by: int | None = None) -> int:
    """The person a name box means: the one picked from its suggestions (pid, while the box still holds their name),
    else the one person with that name, else someone new (with the name split for GEDCOM, to be checked).

    Two people may have the same name, so a name two people have must be picked from the suggestions. among: the
    people whoever typed it can see (None: everyone). A family member's name that matches nobody they can see is
    someone new, even when someone outside their part of the family has it; added_by records their account on them.
    """
    found = existing_person_id(con, name, pid, among)
    if found is not None:
        return found
    name = " ".join(name.split())
    given, surname = events.split_name(name)
    return con.execute("""INSERT INTO person(name, uid, given_name, surname, name_type, added_by)
                          VALUES (?, ?, ?, ?, 'birth', ?)""",
                       (name, events.new_uid(), given, surname, added_by)).lastrowid


def name_faces(con: sqlite3.Connection, face_ids: list[int], name: str, pid: int | None = None,
               among: set[int] | None = None, by: int | None = None) -> int:
    """Name faces by hand (see person_id for name, pid and among, and name_as for what naming does); by is the account
    naming them, if any."""
    return name_as(con, face_ids, person_id(con, name, pid, among, by), by)


def name_as(con: sqlite3.Connection, face_ids: list[int], pid: int, by: int | None = None) -> int:
    """Name faces as someone already chosen, by hand: a name typed, or yes to "Is this them?" (is_them). A face that
    had someone else's name (put right with Fix on its photo) is noted as not them, so it is never suggested or
    recognized as them again; one noted as not this person before is them after all. A face recognized as them that
    is now named by hand counts for recognition, which learns only from faces named by hand. Returns pid."""
    ids = json.dumps(face_ids)
    renamed = [r[0] for r in con.execute("""SELECT id FROM face WHERE id IN (SELECT value FROM json_each(?))
                                            AND person_id IS NOT ?""", (ids, pid))]
    wrong = _named_in_videos(con, renamed)
    con.execute("""INSERT OR IGNORE INTO face_not_person(face_id, person_id)
                   SELECT id, person_id FROM face WHERE id IN (SELECT value FROM json_each(?))
                     AND person_id IS NOT NULL AND person_id != ?""", (ids, pid))
    con.execute("DELETE FROM face_not_person WHERE face_id IN (SELECT value FROM json_each(?)) AND person_id = ?",
                (ids, pid))
    con.executemany(f"UPDATE face SET {_BY_HAND} WHERE id = ?", ((pid, by, f) for f in face_ids))
    _reindex_faces(con, renamed)  # only photos whose names changed: the search doesn't tell by hand from recognized
    _take_back_in_videos(con, wrong)
    name_in_videos(con, _videos_of(con, renamed))
    return pid


def cluster_faces(con: sqlite3.Connection, cluster_id: int) -> list[int]:
    """The unnamed faces of a group (on a family member's connection, those in photos they can see)."""
    return [r[0] for r in con.execute("SELECT id FROM face WHERE cluster_id = ? AND person_id IS NULL", (cluster_id,))]


def suggest_name(folders: FolderIndex, image_ids: list[int], taken: set[str]) -> str | None:
    """A name from folder names ("Tom/2013", "Sis") when most of a group's photos are filed under it.

    Only a suggestion for the person naming the group: in the test run each person-named folder had one dominant
    face group, but other people appear in those folders too. Names already given to someone are skipped.
    """
    if not image_ids:
        return None
    counts: dict[str, int] = defaultdict(int)
    for image_id in image_ids:
        for name in folders.context(image_id).people:
            counts[name] += 1
    for name, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        if n / len(image_ids) >= 0.5 and name.lower() not in taken:
            return name
    return None


def names_given(con: sqlite3.Connection) -> set[str]:
    """The names, in small letters, of everyone in a photo: the ones suggest_name leaves out."""
    # made small here: SQLite's lower() knows only A to Z, and Élodie would be suggested for a stranger
    return {name.lower() for (name,) in con.execute("""SELECT name FROM person WHERE id IN
                                                       (SELECT person_id FROM face UNION SELECT person_id FROM image_person)
                                                    """)}


def rename(con: sqlite3.Connection, pid: int, new_name: str, merge_same: bool = True) -> int:
    """Rename a person. With merge_same, when one other person already has the name, they are the same person typed
    twice ("jak" and "Jake") and are merged. Family members' renames never merge: they don't see everyone, and two
    people may have the same name. Returns the surviving id."""
    new_name = " ".join(new_name.split())
    if not new_name:
        raise Problem("Type a name.")
    if merge_same and (into := same_name(con, pid, new_name)) is not None:
        return merge(con, pid, into)
    given, surname = events.split_name(new_name)  # the parts follow, to be checked again
    con.execute("UPDATE person SET name = ?, given_name = ?, surname = ?, names_checked = 0 WHERE id = ?",
                (new_name, given, surname, pid))  # kept in place, so tours still find them
    _reindex_faces(con, [r[0] for r in con.execute("SELECT id FROM face WHERE person_id = ?", (pid,))])
    _reindex_images(con, _linked_to(con, pid))  # and photos and papers they were linked to, found by the name too
    return pid


def same_name(con: sqlite3.Connection, pid: int, new_name: str) -> int | None:
    """Whom renaming pid to new_name would merge them into (rename's merge_same): the one other person with that
    name, unless they are a relative (John Smith and his grandson John Smith are two people). None: nobody."""
    others = [r[0] for r in con.execute("SELECT id FROM person WHERE lower(name) = lower(?) AND id != ?",
                                        (" ".join(new_name.split()), pid))]
    if len(others) == 1 and family.load(con).blood(pid, others[0]) is None:
        return others[0]
    return None


def merge(con: sqlite3.Connection, pid: int, into: int) -> int:
    """One person named twice ("jak" and "Jake"): pid's faces, photos, details, family and tours go to into, and pid
    is removed. Details only into left blank are taken from pid. Returns into."""
    if pid == into:
        return into
    moved = [r[0] for r in con.execute("SELECT id FROM face WHERE person_id = ?", (pid,))]
    added = _linked_to(con, pid)  # photos pid was added to by hand, and pid's papers: found by the name kept, after
    con.execute("UPDATE face SET person_id = ? WHERE person_id = ?", (into, pid))
    con.execute("""UPDATE person SET sex = coalesce(sex, (SELECT sex FROM person WHERE id = :old)),
                                     notes = coalesce(notes, (SELECT notes FROM person WHERE id = :old)),
                                     biography = coalesce(biography, (SELECT biography FROM person WHERE id = :old)),
                                     cover_face_id = coalesce(cover_face_id,
                                                              (SELECT cover_face_id FROM person WHERE id = :old))
                   WHERE id = :new""", {"old": pid, "new": into})
    events.move(con, pid, into)  # births, deaths and the like; also person.birth_date and deceased
    # A group a member put pid in no longer counts as theirs: whether they go on seeing into is the admin's choice
    # (merge_same's keep_seeing), not a side effect of the merge.
    con.execute("UPDATE person_group SET added_by = NULL WHERE person_id = ?", (pid,))
    # Every other row that refers to a person comes along: deleting pid would drop it (ON DELETE CASCADE) or unlink it
    # (an account's person, ON DELETE SET NULL). family.merge and tours.merge do the family links and tours.
    for table in ("person_name", "person_group", "image_person", "face_not_person", "external_id", "citation",
                  "source_citation", "tree_media", "access_rule", "account", "story", "imported"):
        con.execute(f"UPDATE OR IGNORE {table} SET person_id = ? WHERE person_id = ?", (into, pid))
    con.execute("DELETE FROM image_person WHERE person_id = ?", (pid,))  # photos into was already added to
    _carry_papers(con, pid, into)
    # their UID from the tree they came in with, so a file that names them again finds into (gedcom_import.match)
    con.execute("""INSERT OR IGNORE INTO external_id(uid, person_id)
                   SELECT uid, ? FROM person WHERE id = ? AND uid IS NOT NULL""", (into, pid))
    try:
        family.merge(con, pid, into)
    except family.Problem as e:  # nothing is saved: the caller's transaction is not committed
        raise Problem(str(e)) from None
    tours.merge(con, pid, into)
    con.execute("DELETE FROM person WHERE id = ?", (pid,))
    _reindex_faces(con, moved)
    _reindex_images(con, added)
    return into


def _carry_papers(con: sqlite3.Connection, pid: int, into: int) -> None:
    """The papers pid is linked to go to into (paper_person; deleting pid would drop them). A paper both are linked to
    keeps into's link, with the pages each is on; a person's word (user) beats the AI's guess, and a "not them" for
    into gives way only to pid's link by hand. A "not them" for pid says nothing of into."""
    rank = {"user": 3, "auto": 2, "suggested": 1, "not": 0}
    for r in con.execute("SELECT * FROM paper_person WHERE person_id = ?", (pid,)).fetchall():
        have = con.execute("SELECT * FROM paper_person WHERE paper_id = ? AND person_id = ?",
                           (r["paper_id"], into)).fetchone()
        if have is None:
            con.execute("UPDATE paper_person SET person_id = ? WHERE paper_id = ? AND person_id = ?",
                        (into, r["paper_id"], pid))
            continue
        pages = sorted({*_page_numbers(have["pages"]), *_page_numbers(r["pages"])}) if have["pages"] and r["pages"]             else None if not (have["pages"] or r["pages"]) else _page_numbers(have["pages"] or r["pages"])
        better = r if rank.get(r["state"], 0) > rank.get(have["state"], 0) else have
        if have["state"] == "not" and r["state"] != "user":
            better = have
        con.execute("""UPDATE paper_person SET state = ?, role = ?, pages = ?, name = coalesce(name, ?)
                       WHERE paper_id = ? AND person_id = ?""",
                    (better["state"], better["role"], json.dumps(pages) if pages else None, r["name"],
                     r["paper_id"], into))


def _page_numbers(pages: str | None) -> list[int]:
    try:
        found = json.loads(pages) if pages else []
    except ValueError:
        return []
    return [n for n in found if isinstance(n, int)] if isinstance(found, list) else []


def why_kept(con: sqlite3.Connection, pid: int) -> str | None:
    """Why someone can't be removed (remove), or None when they can: someone with an account stays, as the account
    shows the family from them."""
    name = (con.execute("SELECT name FROM person WHERE id = ?", (pid,)).fetchone() or ["They"])[0]
    account = con.execute("SELECT email FROM account WHERE person_id = ?", (pid,)).fetchone()
    if account:
        return f"{name} has an account ({account[0]}): remove it first (Settings, Accounts)."
    told = con.execute("SELECT count(*) FROM story WHERE person_id = ? AND removed_at IS NULL", (pid,)).fetchone()[0]
    if told:  # the family's own voices: never lost with a person removed by mistake
        return (f"{name} has {told} recorded stor{'y' if told == 1 else 'ies'}: take "
                f"{'it' if told == 1 else 'them'} away first, or merge {name} into whoever it really is.")
    return None


def in_photos(con: sqlite3.Connection, pid: int) -> bool:
    """Whether someone is named in any photo, by a face or added by hand: removing them takes their name off those."""
    return con.execute("""SELECT EXISTS (SELECT 1 FROM face WHERE person_id = :p)
                                 OR EXISTS (SELECT 1 FROM image_person WHERE person_id = :p)""",
                       {"p": pid}).fetchone()[0]


def remove(con: sqlite3.Connection, pid: int) -> tuple[str, int]:
    """Take someone out of the catalog: added by mistake (by a reading, an import or by hand), or a name nobody wants
    any more. Every face named as them, by hand or recognized, loses the name and is unnamed again, as if it had never
    been named: it is grouped with the other unnamed faces, recognized as whoever it clearly is, or named by hand.
    Photos they were added to by hand leave them out. Their family links, life events, other names, groups,
    citations and "not them" marks go with them (ON DELETE CASCADE); tours that picked them leave them out, and
    "This is me" is cleared if it was them. Returns (their name, how many faces lost it). Commits."""
    row = con.execute("SELECT name FROM person WHERE id = ?", (pid,)).fetchone()
    if row is None:
        raise Problem("They were removed already.")
    if why := why_kept(con, pid):
        raise Problem(why)
    photos = [r[0] for r in con.execute("""SELECT image_id FROM face WHERE person_id = :p
                                           UNION SELECT image_id FROM image_person WHERE person_id = :p""", {"p": pid})]
    tours.forget(con, pid)
    if settings.get(con, "me") == pid:
        settings.forget(con, "me")
    unnamed = con.execute(f"UPDATE face SET {_UNNAMED} WHERE person_id = ?", (None, pid)).rowcount
    con.execute("DELETE FROM person WHERE id = ?", (pid,))  # face.person_id has no ON DELETE: the faces go first
    _reindex_images(con, photos)  # commits the removal first: their name is no longer found in those photos
    return row[0], unnamed


# ---- groups: people who aren't family, by what they are ------------------------------------------------------------

GROUP_SUGGESTIONS = ("Family friends", "Friends", "Kids' friends", "Teachers", "Coaches", "Classmates", "Coworkers",
                     "Neighbors", "Babysitters", "Band members")


class Problem(errors.Problem):
    """A change that cannot be made; the message is shown to the person who asked for it."""


def add_to_group(con: sqlite3.Connection, pid: int, group: str, added_by: int | None = None) -> str:
    """Put someone in a group (teachers, the kids' friends, a band seen at a concert). A group's name is written the
    way it was first written: 'teachers' joins 'Teachers'. added_by: the family member's account that did it (they
    go on seeing the people of their groups)."""
    group = group_name(con, group)
    if not group or len(group) > 60:
        raise Problem("Give the group a short name, like Teachers or Foo Fighters.")
    con.execute("INSERT OR IGNORE INTO person_group(person_id, name, added_by) VALUES (?, ?, ?)", (pid, group, added_by))
    return group


# Someone's own family shares a group of theirs: a family friend's wife and children are the family's friends too.
# Who counts: those family.relations_to finds under these headings (never the far ones, "wife's great-aunt", nor former
# family), and never the viewer's own family under them: a friend's son who married into the family is family.
FAMILY_OF = ("partner", "parents", "siblings", "children", "grandchildren", "grandparents", "aunts and uncles",
             "nieces and nephews", "cousins", "in-laws", "step-family")


def group_family(con: sqlite3.Connection, pid: int, group: str) -> list[dict]:
    """Someone's family (FAMILY_OF) not in a group yet, to ask whether they go in it too: [{"id", "name", "how"}],
    the closest first, "how" what they are to them ("wife", "son"). On a member's connection, only people they see."""
    g = family.load(con)
    if pid not in g.people:
        return []
    ego = family.me(con)
    ours = family.relations_to(g, ego) if ego is not None else {}
    already = {r[0] for r in con.execute("SELECT person_id FROM person_group WHERE lower(name) = lower(?)",
                                         (group_name(con, group),))}
    out = []
    for x, k in sorted(family.relations_to(g, pid).items(), key=lambda kv: (kv[1].distance, g.name(kv[0]).lower())):
        if x == pid or x == ego or k.group not in FAMILY_OF or x in already:
            continue
        if x in ours and ours[x].group in FAMILY_OF:
            continue
        out.append({"id": x, "name": g.name(x), "how": k.label})
    return out


def group_name(con: sqlite3.Connection, group: str) -> str:
    """A group's name as it was first written ('teachers' is 'Teachers'), else as given, its spaces tidied."""
    group = " ".join(group.split())
    same = con.execute("SELECT name FROM person_group WHERE lower(name) = lower(?) LIMIT 1", (group,)).fetchone()
    return same[0] if same else group


def remove_from_group(con: sqlite3.Connection, pid: int, group: str) -> None:
    con.execute("DELETE FROM person_group WHERE person_id = ? AND name = ?", (pid, group))


def groups(con: sqlite3.Connection) -> dict[str, list[int]]:
    """Group name -> its people, by name."""
    out: dict[str, list[int]] = {}
    for name, pid in con.execute("""SELECT g.name, g.person_id FROM person_group g JOIN person p ON p.id = g.person_id
                                    ORDER BY g.name COLLATE NOCASE, p.name COLLATE NOCASE"""):
        out.setdefault(name, []).append(pid)
    return out


def person_groups(con: sqlite3.Connection, pid: int) -> list[str]:
    return [r[0] for r in con.execute("SELECT name FROM person_group WHERE person_id = ? ORDER BY name COLLATE NOCASE",
                                      (pid,))]


def also_known(con: sqlite3.Connection) -> dict[int, str]:
    """person id -> their other names and groups, as one line of text (the People page's filter looks in it)."""
    out: dict[int, list[str]] = {}
    for pid, text in con.execute("SELECT person_id, name FROM person_name UNION ALL SELECT person_id, name FROM person_group"):
        out.setdefault(pid, []).append(text)
    return {pid: " · ".join(texts) for pid, texts in out.items()}


def set_aside(con: sqlite3.Connection, face_ids: list[int], reason: str = "rejected") -> None:
    """Unassign faces and keep them out of clustering and recognition (strangers, statues, wrong matches)."""
    con.executemany(f"UPDATE face SET {_UNNAMED} WHERE id = ?", ((reason, f) for f in face_ids))
    _reindex_faces(con, face_ids)


def unnamed_faces(con: sqlite3.Connection, image_id: int) -> list[int]:
    """The faces of a photo or video that nobody has named or set aside, usable or not (a video keeps faces from a
    frame every 10 seconds, so strangers pile up). Named, recognized and already set aside faces are never among them."""
    return [r[0] for r in con.execute("SELECT id FROM face WHERE image_id = ? AND person_id IS NULL "
                                      "AND assigned_by IS NULL ORDER BY id", (image_id,))]


def not_them(con: sqlite3.Connection, face_ids: list[int]) -> None:
    """Faces named as the wrong person: their name comes off and it is noted they are not that person, so they are
    neither suggested nor recognized as them again, and stay on their photo to be named as whoever they are."""
    wrong = _named_in_videos(con, face_ids)
    con.execute("""INSERT OR IGNORE INTO face_not_person(face_id, person_id)
                   SELECT id, person_id FROM face WHERE id IN (SELECT value FROM json_each(?)) AND person_id IS NOT NULL""",
                (json.dumps(face_ids),))
    con.executemany(f"UPDATE face SET {_UNNAMED} WHERE id = ?", ((None, f) for f in face_ids))
    _reindex_faces(con, face_ids)
    _take_back_in_videos(con, wrong)


def least_typical_first(con: sqlite3.Connection, pid: int) -> list[sqlite3.Row]:
    """The faces named by hand as this person, those least like the rest first, so a wrong one (a stranger named along
    with a whole group) is easy to spot. Each face is scored by its TOP_K closest other faces, so a childhood face is
    compared with the other childhood faces rather than with the adult ones."""
    rows = con.execute("SELECT id, image_id, embedding FROM face WHERE person_id = ? AND assigned_by = 'user' ORDER BY id",
                       (pid,)).fetchall()
    if len(rows) < 3:
        return rows
    X = _embeddings(rows)
    k = min(TOP_K, len(rows) - 1)
    fit = np.empty(len(rows), dtype=np.float32)
    for start in range(0, len(X), 1024):
        sims = X[start:start + 1024] @ X.T
        sims[np.arange(len(sims)), np.arange(start, start + len(sims))] = -1.0  # not with itself
        fit[start:start + 1024] = np.partition(sims, -k, axis=1)[:, -k:].mean(axis=1)
    return [rows[i] for i in np.argsort(fit, kind="stable")]


# Recognition learns from the faces named by hand, but of a video's faces of one person only from the clearest: a video
# keeps several faces of someone (turned away, small, in other light), and a person naming one of them names its
# look-alikes on the card along with it, so most of those faces are unclear ones named for convenience, not examples
# worth teaching from. Their names stay; they just aren't compared with. Every face named by hand on a photo is one.
# Measured on the library LineageBox was developed on: 1,110 of the 13,292 faces on videos were a second (or later)
# face of a person named by hand in the same video. Ties in clearness go to the lowest id. The faces of a person
# who may be compared with, as a sub-select with face's own columns (the window runs over faces named by hand only).
_TEACHING = """(SELECT * FROM (SELECT face.*, row_number() OVER (PARTITION BY person_id, image_id
                                                              ORDER BY quality DESC, id) AS clearest
                              FROM face WHERE assigned_by = 'user') WHERE frame IS NULL OR clearest = 1)"""

# The faces named by hand, as _person_scores compares with them (_TEACHING), for each catalog file: (what they were
# when read, people, embeddings, each person's rows). A photo's page asks who its faces look like, and reading every face named
# by hand again for it took most of its time on a big library; kept while none of them changes (~2 KB a face).
_HAND_NAMED: dict[str, tuple] = {}
COMPARED = 256  # faces compared with all of those at a time (_person_scores)


def _limited(con: sqlite3.Connection) -> bool:
    """Whether this is a member's connection, on which only their part of the faces is there to read."""
    return con.execute("SELECT 1 FROM temp.sqlite_master WHERE name = 'face'").fetchone() is not None


def _hand_named_faces(con: sqlite3.Connection) -> tuple[list[int], np.ndarray, list[slice]]:
    """(the people named by hand, their faces' embeddings, the rows of each person's, which are side by side), read
    again only when the faces named by hand changed (by face_assigned, the index alone). A member's connection sees
    only their part of the faces: theirs is read each time, never kept."""
    limited = _limited(con)
    if not limited:
        mark = tuple(con.execute("""SELECT count(*), coalesce(max(id), 0), total(person_id), total(id * person_id)
                                    FROM face WHERE assigned_by = 'user'""").fetchone())
        where = next((r[2] for r in con.execute("PRAGMA database_list") if r[1] == "main"), "")
        if (kept := _HAND_NAMED.get(where)) is not None and kept[0] == mark:
            return kept[1:]
    known = con.execute(f"SELECT person_id, embedding FROM {_TEACHING} ORDER BY person_id").fetchall()
    of = Counter(r["person_id"] for r in known)
    ends = np.cumsum([of[p] for p in sorted(of)])
    found = (sorted(of), _embeddings(known) if known else np.zeros((0, 0), np.float32),
             [slice(int(end) - of[p], int(end)) for p, end in zip(sorted(of), ends)])
    if not limited:
        _HAND_NAMED[where] = (mark, *found)
    return found


def _person_scores(con: sqlite3.Connection, faces: list[sqlite3.Row]) -> tuple[list[int], np.ndarray]:
    """How like each person named by hand every face is: (those people, a row of scores per face). A face's score for
    someone is the mean of its TOP_K closest faces of theirs, so a childhood face is compared with their childhood
    faces."""
    people, K, theirs = _hand_named_faces(con)
    scores = np.full((len(faces), len(people)), -1.0, dtype=np.float32)
    if not people or not faces:
        return people, scores
    U = _embeddings(faces)
    for start in range(0, len(U), COMPARED):
        sims = K @ U[start:start + COMPARED].T
        each = np.arange(sims.shape[1])
        for p, rows in enumerate(theirs):
            s, total = sims[rows], np.zeros(sims.shape[1], dtype=np.float32)
            k = min(TOP_K, len(s))
            for _ in range(k):  # the best, then the best but that one...: a quarter of the time sorting them all took
                closest = s.argmax(axis=0)
                total += s[closest, each]
                s[closest, each] = -np.inf
            scores[start:start + COMPARED, p] = total / k
    return people, scores


NAMED_IN_FEW = 1000  # photos asked about one by one (_named_in)


def _named_in(con: sqlite3.Connection, image_ids=None) -> defaultdict[int, set[int]]:
    """image id -> the people named there by face (by hand or recognized): in every photo, or in these."""
    out, only = defaultdict(set), None if image_ids is None else set(image_ids)
    if only is not None and len(only) <= NAMED_IN_FEW:
        for image_id, pid in con.execute("""SELECT image_id, person_id FROM face WHERE person_id IS NOT NULL
                                            AND image_id IN (SELECT value FROM json_each(?))""",
                                         (json.dumps(sorted(only)),)):
            out[image_id].add(pid)
        return out
    # many: from two indexes, without the faces themselves, whose embeddings are hundreds of megabytes to read
    named = dict(con.execute("SELECT id, person_id FROM face WHERE person_id IS NOT NULL").fetchall())
    for image_id, face_id in con.execute("SELECT image_id, id FROM face"):
        if face_id in named and (only is None or image_id in only):
            out[image_id].add(named[face_id])
    return out


def _not_them(con: sqlite3.Connection) -> defaultdict[int, set[int]]:
    """face id -> the people it was said not to be."""
    out = defaultdict(set)
    for face_id, pid in con.execute("SELECT face_id, person_id FROM face_not_person"):
        out[face_id].add(pid)
    return out


def identify(con: sqlite3.Connection, face_ids: list[int] | None = None) -> int:
    """Label unassigned faces (all, or those given) that clearly match one named person. Returns the number
    labeled."""
    only = "AND f.id IN (SELECT value FROM json_each(:ids))" if face_ids is not None else ""
    unknown = con.execute(f"""SELECT f.id, f.image_id, f.embedding, i.taken_at, i.taken_at_source, i.date_to FROM face f
                              JOIN image i ON i.id = f.image_id
                              WHERE f.person_id IS NULL AND f.assigned_by IS NULL AND {usable_faces_sql()} AND {VISIBLE}
                                {only}""", {"ids": json.dumps(face_ids or [])}).fetchall()
    people, scores = _person_scores(con, unknown)
    if not people or not unknown:
        return 0
    order = np.argsort(-scores, axis=1)
    best, second = order[:, 0], order[:, 1] if len(people) > 1 else None
    rows = np.arange(len(unknown))
    best_score = scores[rows, best]
    margin = best_score - (scores[rows, second] if second is not None else -1.0)
    # one person appears at most once per photo, including people already named there; and never as someone the face
    # was said not to be
    taken = _named_in(con, None if face_ids is None else [r["image_id"] for r in unknown])
    not_them, births = _not_them(con), face_ages.earliest_births(con)
    labeled = []
    for i in np.argsort(-best_score):
        if best_score[i] < AUTO_SIMILARITY or margin[i] < AUTO_MARGIN:
            continue
        r, pid = unknown[i], people[best[i]]
        if pid in taken[r["image_id"]] or pid in not_them[r["id"]] or _before_birth(r, births.get(pid)):
            continue
        taken[r["image_id"]].add(pid)
        labeled.append((pid, float(best_score[i]), float(margin[i]), r["id"]))
    return (len(_recognized(con, labeled))
            + name_in_videos(con, _videos_of(con, face_ids) if face_ids is not None else None))


def _recognized(con: sqlite3.Connection, found: list[tuple[int, float, float | None, int]]) -> list[int]:
    """Name faces recognized as someone: (person, score, lead over the next likeliest or None, face). Working out who
    they are takes a minute or more on a big library, and what people said meanwhile stands: a face named or set aside
    since, one said not to be them and one beside a face now named as them keep that, and nobody merged or removed
    since is named. Returns the faces named."""
    named = [f for pid, score, lead, f in found if con.execute("""
        UPDATE face SET person_id = :p, assigned_by = 'auto', assign_score = :score, assign_lead = :lead, cluster_id = NULL
        WHERE id = :f AND person_id IS NULL AND assigned_by IS NULL
          AND EXISTS (SELECT 1 FROM person WHERE id = :p)
          AND NOT EXISTS (SELECT 1 FROM face_not_person WHERE face_id = :f AND person_id = :p)
          AND NOT EXISTS (SELECT 1 FROM face n WHERE n.image_id = face.image_id AND n.frame IS face.frame
                          AND n.person_id = :p)""", {"p": pid, "score": score, "lead": lead, "f": f}).rowcount]
    _reindex_faces(con, named)
    return named


FIND_MORE_KEY = "find_more"  # settings: when someone asked for more photos of the people named (People), until it is done


def ask_find_more(con: sqlite3.Connection) -> None:
    """Have the worker look for more photos of the people named, and group the faces left, right away (find_more)."""
    settings.put(con, FIND_MORE_KEY, clock.now())
    settings.put(con, "run_requested", clock.now())


def finding_more(con: sqlite3.Connection) -> bool:
    """Whether that was asked for and isn't done yet."""
    return settings.get(con, FIND_MORE_KEY) is not None


def find_more(con: sqlite3.Connection) -> tuple[int, int]:
    """The faces that clearly match someone named are recognized, and those left are grouped again: the worker's, as
    asked on People (ask_find_more). On a big library it takes a minute or more, and in the web app it would keep
    everyone's pages waiting. Returns (faces recognized, unnamed groups)."""
    asked = settings.get(con, FIND_MORE_KEY)
    done = identify(con), cluster(con)[0]
    if settings.get(con, FIND_MORE_KEY) == asked:  # not asked again meanwhile, with more people named
        settings.forget(con, FIND_MORE_KEY)
        con.commit()
    return done


def name_in_videos(con: sqlite3.Connection, video_ids: list[int] | None = None) -> int:
    """Name the unnamed faces of videos (all, or these) that are plainly someone named on another of the video's frames
    (IN_VIDEO_SIMILARITY). Returns how many were named."""
    if video_ids is not None and not video_ids:
        return 0
    not_them, births, labeled = _not_them(con), face_ages.earliest_births(con), []
    for faces in _video_faces(con, video_ids).values():
        found = [(f, hit) for f in faces
                 if f["person_id"] is None and (hit := _in_video(faces, f, not_them, IN_VIDEO_SIMILARITY))]
        on_frame = defaultdict(set)  # who this names on each frame: nobody twice on one, the likelier face first
        for f, (pid, score) in sorted(found, key=lambda x: -x[1][1]):
            if pid not in on_frame[f["frame"]] and not _before_birth(f, births.get(pid)):
                on_frame[f["frame"]].add(pid)
                labeled.append((pid, score, None, f["id"]))  # its lead: measure_recognized
    return len(_recognized(con, labeled))


def _named_in_videos(con: sqlite3.Connection, face_ids: list[int]) -> list[tuple[int, int]]:
    """(video, person named) of those of these faces that are on videos and named: asked before the name changes, for
    _take_back_in_videos after."""
    return [tuple(r) for r in con.execute("""SELECT DISTINCT image_id, person_id FROM face WHERE frame IS NOT NULL
                                             AND person_id IS NOT NULL AND id IN (SELECT value FROM json_each(?))""",
                                          (json.dumps(face_ids),))]


def _take_back_in_videos(con: sqlite3.Connection, wrong: list[tuple[int, int]]) -> None:
    """A name put right on a face of a video, or taken off it, is put right on the video's other faces that took it
    from that one (name_in_videos): wrong is each (video, person it wasn't). Only names recognized: one given by hand
    stays, and so does one recognized that is like a face still named as them by hand there. Those that lose it are
    looked at again, for whoever they clearly are now: that may be the same person, by their other photos."""
    freed = []
    for video, pid in wrong:
        faces = con.execute("""SELECT id, assigned_by, embedding FROM face WHERE image_id = ? AND person_id = ?
                               AND assigned_by IN ('user', 'auto')""", (video, pid)).fetchall()
        by_hand = [np.frombuffer(f["embedding"], np.float32) for f in faces if f["assigned_by"] == "user"]
        for f in faces:
            e = np.frombuffer(f["embedding"], np.float32)
            if f["assigned_by"] == "auto" and max((float(e @ h) for h in by_hand), default=-1.0) < IN_VIDEO_SIMILARITY:
                freed.append(f["id"])
    if freed:
        con.executemany(f"UPDATE face SET {_UNNAMED} WHERE id = ? AND assigned_by = 'auto'", ((None, f) for f in freed))
        _reindex_faces(con, freed)
        identify(con, freed)


def measure_recognized(con: sqlite3.Connection) -> int:
    """Score each face recognized automatically again, against the faces named by hand now, with its lead over the next
    likeliest person who can be it (not named in its photo already, not said not to be it), so how sure it is
    (how_sure) follows what was named since: one that now looks more like someone else is asked about first. Only when
    the faces named by hand changed since the last time, or some recognized faces have no lead yet (one named after the
    same person on a video's other frames). Nobody born after the photo counts as the next likeliest, as in identify.
    Returns how many were scored."""
    mark = list(con.execute("""SELECT count(*), coalesce(max(id), 0), total(person_id) FROM face
                               WHERE assigned_by = 'user'""").fetchone())
    if settings.get(con, MEASURED_KEY) == mark and not con.execute(
            "SELECT 1 FROM face WHERE assigned_by = 'auto' AND assign_lead IS NULL LIMIT 1").fetchone():
        return 0
    faces = con.execute("""SELECT f.id, f.image_id, f.person_id, f.embedding, i.taken_at, i.taken_at_source, i.date_to
                           FROM face f JOIN image i ON i.id = f.image_id WHERE f.assigned_by = 'auto'""").fetchall()
    who, scores = _person_scores(con, faces)
    column = {p: n for n, p in enumerate(who)}
    named_in, not_them, births = _named_in(con), _not_them(con), face_ages.earliest_births(con)
    out = []
    for f, s in zip(faces, scores):
        own = column.get(f["person_id"])
        if own is None:  # none of their faces is named by hand any more: nothing to be sure of
            out.append((-1.0, -1.0, f["id"]))
            continue
        others = s.copy()
        others[own] = -1.0
        for pid in (named_in[f["image_id"]] | not_them[f["id"]]) - {f["person_id"]}:
            if pid in column:
                others[column[pid]] = -1.0
        while len(who) > 1 and others.max() > -1.0 and _before_birth(f, births.get(who[int(others.argmax())])):
            others[int(others.argmax())] = -1.0
        out.append((float(s[own]), float(s[own] - others.max()) if len(who) > 1 else 1.0, f["id"]))
    con.executemany("UPDATE face SET assign_score = ?, assign_lead = ? WHERE id = ? AND assigned_by = 'auto'", out)
    settings.put(con, MEASURED_KEY, mark)
    con.commit()
    return len(out)


def _videos_of(con: sqlite3.Connection, face_ids: list[int]) -> list[int]:
    return [r[0] for r in con.execute("""SELECT DISTINCT image_id FROM face WHERE frame IS NOT NULL
                                         AND id IN (SELECT value FROM json_each(?))""", (json.dumps(face_ids),))]


def _video_faces(con: sqlite3.Connection, video_ids: list[int] | None) -> dict[int, list[sqlite3.Row]]:
    """video -> its faces good enough to name, named (by hand or recognized) or not named yet, of videos where someone
    is named."""
    if video_ids is not None and not video_ids:
        return {}
    only = "AND f.image_id IN (SELECT value FROM json_each(:ids))" if video_ids is not None else ""
    out = defaultdict(list)
    for r in con.execute(f"""
            SELECT f.id, f.image_id, f.person_id, f.embedding, f.frame, i.taken_at, i.taken_at_source, i.date_to
            FROM face f JOIN image i ON i.id = f.image_id
            WHERE f.frame IS NOT NULL AND i.media = 'video' AND {usable_faces_sql()} AND {VISIBLE} {only}
              AND (f.person_id IS NULL AND f.assigned_by IS NULL OR f.assigned_by IN ('user', 'auto'))
              AND EXISTS (SELECT 1 FROM face n WHERE n.image_id = f.image_id AND n.assigned_by IN ('user', 'auto'))""",
                         {"ids": json.dumps(video_ids or [])}):
        out[r["image_id"]].append(r)
    return out


def _in_video(faces: list[sqlite3.Row], f: sqlite3.Row, not_them, least: float) -> tuple[int, float] | None:
    """(person, score) when an unnamed face of a video is most like someone named on another of its frames, they score
    `least` and beat the next such person by IN_VIDEO_MARGIN; else None. Nobody named on its own frame can be it, nor
    anyone it was said not to be."""
    e = np.frombuffer(f["embedding"], np.float32)
    beside = {n["person_id"] for n in faces if n["person_id"] is not None and n["frame"] == f["frame"]}
    best = {}
    for n in faces:
        pid = n["person_id"]
        if pid is not None and n["frame"] != f["frame"] and pid not in beside and pid not in not_them[f["id"]]:
            best[pid] = max(best.get(pid, -1.0), float(e @ np.frombuffer(n["embedding"], np.float32)))
    ranked = sorted(best.items(), key=lambda kv: -kv[1])
    if not ranked or ranked[0][1] < least or ranked[0][1] - (ranked[1][1] if len(ranked) > 1 else 0) < IN_VIDEO_MARGIN:
        return None
    return ranked[0]


def video_groups(unnamed: list, named: list) -> list[list[int]]:
    """The groups of a video's faces that look like one person nobody has named (VIDEO_GROUP_SIMILARITY): lists of
    face ids, clearest first, of two faces or more. unnamed: the faces to group, named: the faces already named (by hand
    or recognized), which only rival them: rows with id, embedding, frame and quality. A face most like a named one joins
    no group (naming a face names those like it in its video already, name_in_videos), nor does one that isn't clearly
    most like one face over the rest (VIDEO_GROUP_MARGIN); two faces on one frame are never in a group, and a face most
    like one on its own frame is someone else, so it starts a group of its own."""
    anchors = [{"e": np.frombuffer(f["embedding"], np.float32), "named": True, "frames": {f["frame"]}, "ids": [f["id"]]}
               for f in named]
    for f in sorted(unnamed, key=lambda f: (-(f["quality"] or 0), f["id"])):  # clearest first
        e = np.frombuffer(f["embedding"], np.float32)
        ranked = sorted(((float(e @ a["e"]), n) for n, a in enumerate(anchors)), reverse=True)
        if ranked and ranked[0][0] >= VIDEO_GROUP_SIMILARITY and \
                ranked[0][0] - (ranked[1][0] if len(ranked) > 1 else 0) >= VIDEO_GROUP_MARGIN:
            best = anchors[ranked[0][1]]
            if best["named"]:
                continue  # theirs to name already: in no group
            if f["frame"] not in best["frames"]:
                best["ids"].append(f["id"])
                best["frames"].add(f["frame"])
                continue
        anchors.append({"e": e, "named": False, "frames": {f["frame"]}, "ids": [f["id"]]})
    return [a["ids"] for a in anchors if not a["named"] and len(a["ids"]) > 1]


def video_group_of(con: sqlite3.Connection, face_id: int) -> list[int]:
    """The faces grouped with an unnamed face of a video (video_groups), clearest first and the face among them; just
    the face when it has none, or isn't an unnamed face of a video. On a member's connection, a video they see."""
    row = con.execute("""SELECT image_id, frame, person_id, assigned_by FROM face WHERE id = ?""", (face_id,)).fetchone()
    if row is None or row["frame"] is None or row["person_id"] is not None or row["assigned_by"] is not None:
        return [face_id]
    rows = con.execute(f"""SELECT f.id, f.person_id, f.embedding, f.frame, f.quality FROM face f
                           JOIN image i ON i.id = f.image_id
                           WHERE f.image_id = ? AND f.frame IS NOT NULL AND {usable_faces_sql()}
                             AND (f.person_id IS NULL AND f.assigned_by IS NULL OR f.assigned_by IN ('user', 'auto'))""",
                        (row["image_id"],)).fetchall()
    unnamed = [r for r in rows if r["person_id"] is None]
    for group in video_groups(unnamed, [r for r in rows if r["person_id"] is not None]):
        if face_id in group:
            return group
    return [face_id]


def to_finish(con: sqlite3.Connection, offset: int = 0, limit: int = 25) -> tuple[list[dict], int]:
    """Photos and videos with two or more people named and faces still unnamed (Cleanup → Confirm faces), the most
    people named first: each with who is named in it, and its unnamed faces with who each most likely is (in a photo,
    the likeliest person not named in it yet; in a video, the likeliest named on its other frames). Returns (the page,
    how many there are). On a member's connection, only people they see are suggested, and those named in a photo
    whom they don't see come with the name None."""
    # from the photos with a face to name (a few thousand), then who is named in them: half the time of counting who
    # is named in every photo first
    rows = con.execute(f"""
        WITH unfinished AS (SELECT DISTINCT f.image_id FROM face f JOIN image i ON i.id = f.image_id
                            WHERE f.person_id IS NULL AND f.assigned_by IS NULL AND {usable_faces_sql()}),
             named AS (SELECT image_id, person_id FROM face
                       WHERE person_id IS NOT NULL AND assigned_by IN ('user', 'auto') AND image_id IN unfinished
                       UNION SELECT image_id, person_id FROM image_person WHERE image_id IN unfinished)
        SELECT i.id, i.sha256, i.media, i.taken_at, count(DISTINCT n.person_id) AS named
        FROM named n JOIN image i ON i.id = n.image_id
        WHERE {VISIBLE}
        GROUP BY i.id HAVING named >= 2 ORDER BY named DESC, i.taken_at DESC, i.id""").fetchall()
    shown = rows[offset:offset + limit]
    if not shown:  # only how many (Cleanup's count), or past the last page: nobody's faces to guess at
        return [], len(rows)
    ids = json.dumps([r["id"] for r in shown])
    names = dict(con.execute("SELECT id, name FROM person"))
    named = defaultdict(set)
    for image_id, pid in con.execute("""
            SELECT image_id, person_id FROM face WHERE person_id IS NOT NULL AND assigned_by IN ('user', 'auto')
              AND image_id IN (SELECT value FROM json_each(:ids))
            UNION SELECT image_id, person_id FROM image_person WHERE image_id IN (SELECT value FROM json_each(:ids))""",
                                     {"ids": ids}):
        named[image_id].add(pid)
    unnamed = con.execute(f"""SELECT f.id, f.image_id, f.embedding, f.frame, i.taken_at, i.taken_at_source, i.date_to
                              FROM face f JOIN image i ON i.id = f.image_id
                              WHERE f.image_id IN (SELECT value FROM json_each(?)) AND f.person_id IS NULL
                                AND f.assigned_by IS NULL AND {usable_faces_sql()} ORDER BY f.frame, f.x1""",
                          (ids,)).fetchall()
    guess = {f["id"]: pid for (_, pid), (_, f, _) in
             _likeliest(con, [f for f in unnamed if f["frame"] is None], _named_in(con, named)).items()}
    videos, not_them = _video_faces(con, [r["id"] for r in shown if r["media"] == "video"]), _not_them(con)
    for f in unnamed:
        if f["frame"] is not None and (found := _in_video(videos.get(f["image_id"], []), f, not_them,
                                                          IN_VIDEO_SUGGEST)):
            guess[f["id"]] = found[0]
    out = []
    for r in shown:
        faces = [{"id": f["id"], "suggest": (guess[f["id"]], names[guess[f["id"]]])
                  if guess.get(f["id"]) in names else None} for f in unnamed if f["image_id"] == r["id"]]
        out.append({"id": r["id"], "sha": r["sha256"], "media": r["media"], "taken_at": r["taken_at"], "faces": faces,
                    "named": sorted(((p, names.get(p)) for p in named[r["id"]]), key=lambda pn: pn[1] or "")})
    return out, len(rows)


# Unnamed faces good enough to name (f, joined to its image i) in photos where someone is named by face
_BESIDE_NAMED = f"""f.person_id IS NULL AND f.assigned_by IS NULL AND {usable_faces_sql()} AND {VISIBLE}
                    AND EXISTS (SELECT 1 FROM face n WHERE n.image_id = f.image_id AND n.person_id IS NOT NULL)"""


def beside_named(con: sqlite3.Connection) -> int:
    """How many unnamed faces are in photos where someone is named, for which together() looks for who they are."""
    sql = f"SELECT count(*) FROM face f JOIN image i ON i.id = f.image_id WHERE {_BESIDE_NAMED}"
    return con.execute(sql).fetchone()[0]


# Who the unnamed faces beside people named most likely are, kept in the settings: comparing each of them with every face
# named by hand takes seconds on a big library (3 s on a fast PC for 16,000 with 27,000), and People → Name faces and
# Cleanup → Confirm faces would have someone wait for it. {"mark": what it goes by, as it was (_beside_mark), "faces":
# [[face, person, score, lead over the next likeliest], ...], "waiting": every unnamed face then (_waiting), "said":
# [[face, person it isn't], ...]}. The worker keeps it up on every pass (keep_beside).
BESIDE_KEY = "faces_beside"
# Faces to name times faces named by hand compared while someone waits when what is kept is behind: a tenth of a second
# on a PC, a second or so on a small router
BESIDE_AT_ONCE = 4_000_000


def _beside_mark(con: sqlite3.Connection) -> list:
    """What likely_beside goes by, in a few numbers: the faces named, set aside and waiting and what they were said not
    to be (the indexes alone), when people were born, and which photos there are to see, with their dates (one shown
    again, or whose date was put right)."""
    faces = con.execute("""SELECT coalesce(assigned_by, ''), count(*), total(id), total(person_id), total(id * person_id)
                           FROM face GROUP BY assigned_by ORDER BY 1""").fetchall()
    said = con.execute("SELECT count(*), total(face_id), total(face_id * person_id) FROM face_not_person").fetchone()
    births = zlib.crc32(json.dumps(sorted(face_ages.earliest_births(con).items())).encode())
    photos = con.execute(f"""SELECT i.id || coalesce(i.taken_at_source, '') || coalesce(
                                    CASE i.taken_at_source WHEN 'user' THEN i.date_to ELSE i.taken_at END, '')
                             FROM image i WHERE {VISIBLE} ORDER BY i.id""")
    return [[*map(list, faces)], list(said), births, zlib.crc32("\n".join(r[0] for r in photos).encode())]


def _waiting(con: sqlite3.Connection) -> list[int]:
    """Every face nobody has named or set aside, whatever photo it is in (the index alone)."""
    return [i for (i,) in con.execute("SELECT id FROM main.face WHERE person_id IS NULL AND assigned_by IS NULL")]


def _said_not(con: sqlite3.Connection) -> set[tuple[int, int]]:
    """Every (face, person) where someone said the face isn't them."""
    return set(map(tuple, con.execute("SELECT face_id, person_id FROM main.face_not_person")))


def likely_beside(con: sqlite3.Connection, only=None) -> list[list]:
    """Who the unnamed faces (every one, or only these) in photos where someone is named most likely are (_likeliest),
    as [face, person, score, lead]: worked out against everyone, on a connection that sees everyone."""
    these = "AND f.id IN (SELECT value FROM json_each(:only))" if only is not None else ""
    faces = con.execute(f"""SELECT f.id, f.image_id, f.embedding, i.taken_at, i.taken_at_source, i.date_to FROM face f
                            JOIN image i ON i.id = f.image_id WHERE {_BESIDE_NAMED} {these}""",
                        {"only": json.dumps(list(only or []))}).fetchall()
    named_in = _named_in(con, None if only is None else [f["image_id"] for f in faces])
    return [[f["id"], pid, round(score, 4), round(lead, 4)]
            for (_, pid), (score, f, lead) in _likeliest(con, faces, named_in).items()]


def keep_beside(con: sqlite3.Connection) -> list[list]:
    """likely_beside, worked out again when what it goes by changed, and kept (BESIDE_KEY)."""
    mark, kept = _beside_mark(con), settings.get(con, BESIDE_KEY)
    if kept is not None and kept["mark"] == mark:
        return kept["faces"]
    waiting, said, faces = _waiting(con), _said_not(con), likely_beside(con)
    settings.put(con, BESIDE_KEY, {"mark": mark, "faces": faces, "waiting": waiting, "said": sorted(said)})
    return faces


def kept_beside(con: sqlite3.Connection) -> tuple[list[list], bool]:
    """(likely_beside as last kept, whether it is still what it would be), for someone waiting: worked out now only
    when that takes a moment (BESIDE_AT_ONCE), or when it never was. Else only for the faces that wait now and didn't
    then, or were said not to be someone and aren't any more, if they are few: an answer undone, which whoever undid
    it looks for next, or a face found since."""
    kept, mark = settings.get(con, BESIDE_KEY), _beside_mark(con)
    if kept is not None and kept["mark"] == mark:
        return kept["faces"], True
    if kept is not None:
        count = {by: n for by, n, *_ in mark[0]}
        by_hand = count.get("user", 0)
        if count.get("", 0) * by_hand > BESIDE_AT_ONCE:
            since = set(_waiting(con)).difference(kept["waiting"])
            since |= {face for face, _ in set(map(tuple, kept["said"])) - _said_not(con)}
            few = since and len(since) * by_hand <= BESIDE_AT_ONCE
            return kept["faces"] + (likely_beside(con, since) if few else []), False
    return keep_beside(con), True


def together(con: sqlite3.Connection, likely: list[list] | None = None) -> list[dict]:
    """Unnamed faces in photos where someone is already named, by who they most likely are. Each group has the person,
    their faces (the likeliest first) and who else is in those photos as (person id, photos), the largest group first.
    On a member's connection, only photos and people they see are in it. likely: likely_beside as it was a while ago
    (kept_beside), else worked out now; what no longer holds is left out of it: a face named or set aside since, one
    said not to be them, a photo where they are named since or that is from before they were born. Of two faces of one
    photo that may be them, only the likelier is in it (nobody is in a photo twice)."""
    found = {face: (pid, score, lead) for face, pid, score, lead in (likely_beside(con) if likely is None else likely)}
    ids = json.dumps(list(found))
    faces = con.execute(f"""SELECT f.id, f.image_id, i.taken_at, i.taken_at_source, i.date_to FROM face f
                            JOIN image i ON i.id = f.image_id WHERE f.id IN (SELECT value FROM json_each(?))
                            AND f.person_id IS NULL AND f.assigned_by IS NULL AND {VISIBLE}""", (ids,)).fetchall()
    named_in = _named_in(con, [f["image_id"] for f in faces])
    not_them = set(map(tuple, con.execute("""SELECT face_id, person_id FROM face_not_person
                                             WHERE face_id IN (SELECT value FROM json_each(?))""", (ids,))))
    shown, births = {pid for (pid,) in con.execute("SELECT id FROM person")}, face_ages.earliest_births(con)
    groups, there = {}, set()
    for f in sorted(faces, key=lambda f: -found[f["id"]][1]):
        pid, score, lead = found[f["id"]]
        beside = named_in[f["image_id"]]
        if (pid not in shown or not beside or pid in beside or (f["id"], pid) in not_them
                or (f["image_id"], pid) in there or _before_birth(f, births.get(pid))):
            continue
        there.add((f["image_id"], pid))
        g = groups.setdefault(pid, {"person_id": pid, "faces": [], "seen_with": Counter()})
        g["faces"].append({"id": f["id"], "image_id": f["image_id"], "score": score, "sure": how_sure(score, lead)})
        g["seen_with"].update(beside & shown)
    for g in groups.values():
        g["faces"].sort(key=lambda f: (-f["score"], f["id"]))
        g["seen_with"] = g["seen_with"].most_common()
    return sorted(groups.values(), key=lambda g: (-len(g["faces"]), g["person_id"]))


_PEOPLE = 10 ** 8  # more than there are: a face and its person as one number (names_given_now)


def names_given_now(con: sqlite3.Connection) -> np.ndarray:
    """Each named face with its person, as one number: what still_together tells the names given since by. It is read
    for every card of Name faces, so from the index alone, and of every face, whoever is looking."""
    return np.fromiter((n for (n,) in con.execute(f"""SELECT id * {_PEOPLE} + person_id FROM main.face
                                                      WHERE person_id IS NOT NULL""")), dtype=np.int64)


def still_together(con: sqlite3.Connection, groups: list[dict], names: np.ndarray) -> list[dict]:
    """together()'s groups as they were a while ago, without what was answered since: faces named or set aside, those
    said not to be them, and those in a photo where they were named since (names: names_given_now at the time), or of
    someone who is gone; and, on a member's connection, without photos and people they no longer see. A tenth of what
    working them out again takes."""
    waiting, shown = set(_waiting(con)), {pid for (pid,) in con.execute("SELECT id FROM person")}
    if _limited(con):
        waiting &= {i for (i,) in con.execute("SELECT id FROM face WHERE id IN (SELECT value FROM json_each(?))",
                                              (json.dumps([f["id"] for g in groups for f in g["faces"]]),))}
    not_them = _said_not(con)
    since = (np.setdiff1d(names_given_now(con), names, assume_unique=True) // _PEOPLE).tolist()
    named = set(map(tuple, con.execute("""SELECT image_id, person_id FROM main.face
                                          WHERE id IN (SELECT value FROM json_each(?))""", (json.dumps(since),))))
    out = []
    for g in groups:
        pid = g["person_id"]
        faces = [f for f in g["faces"] if f["id"] in waiting and (f["id"], pid) not in not_them
                 and (f["image_id"], pid) not in named]
        if faces and pid in shown:
            out.append({**g, "faces": faces})
    return out


def suggest_for_photo(con: sqlite3.Connection, image_id: int) -> dict[int, tuple[int, float, float]]:
    """face id -> (person id, score, how sure) for the unnamed faces of a photo that look enough like someone not named in it yet
    (see _likeliest), for its page. Any face clear enough to compare counts, even a small one: the person looking at
    the photo decides."""
    faces = con.execute(f"""SELECT f.id, f.image_id, f.embedding, i.taken_at, i.taken_at_source, i.date_to FROM face f
                            JOIN image i ON i.id = f.image_id
                            WHERE f.image_id = ? AND f.person_id IS NULL AND f.quality >= {MIN_QUALITY}
                              AND (f.assigned_by IS NULL OR f.assigned_by = 'rejected')""", (image_id,)).fetchall()
    if not faces:
        return {}
    return {f["id"]: (pid, score, how_sure(score, lead))
            for (_, pid), (score, f, lead) in _likeliest(con, faces, _named_in(con, [image_id])).items()}


def _likeliest(con: sqlite3.Connection, faces: list[sqlite3.Row],
               named_in: defaultdict[int, set[int]]) -> dict[tuple[int, int], tuple[float, sqlite3.Row, float]]:
    """Who each face most likely is: the closest person not named in its photo yet (nobody is in a photo twice), not
    born after it and not said to be someone else, when they score SUGGEST_SIMILARITY and beat the next such person by
    SUGGEST_MARGIN. (photo, person) -> (score, face, its lead over the next); of two faces in one photo, only the
    likelier."""
    people, scores = _person_scores(con, faces)
    not_them, births = _not_them(con), face_ages.earliest_births(con)
    likeliest = {}
    for f, s in zip(faces, scores):
        found = []  # the closest two who can be this face
        for p in np.argsort(-s):
            pid = people[p]
            if pid in named_in[f["image_id"]] or pid in not_them[f["id"]] or _before_birth(f, births.get(pid)):
                continue
            found.append(p)
            if len(found) == 2:
                break
        if not found:
            continue
        score, runner_up = float(s[found[0]]), float(s[found[1]]) if len(found) > 1 else -1.0
        key = (f["image_id"], people[found[0]])
        if score < SUGGEST_SIMILARITY or score - runner_up < SUGGEST_MARGIN:
            continue
        if score > likeliest.get(key, (-1.0,))[0]:
            likeliest[key] = (score, f, score - runner_up)
    return likeliest


def confirm(con: sqlite3.Connection, pid: int, yes: list[int], no: list[int], by: int | None = None) -> int:
    """Faces suggested as someone (People → Seen together): those ticked are named as them by hand (is_them); those
    unticked are noted as not them (not_this_person), so they are neither suggested nor recognized as them again and
    stay free to be named as anyone else. What was said by hand of a face since the page was opened stays. Returns how
    many are them now."""
    not_this_person(con, pid, no)
    return len(is_them(con, pid, yes, by))


# ---- one face at a time (People → Name faces, Check faces, a face tapped on its photo) -----------------------------

def is_them(con: sqlite3.Connection, pid: int, face_ids: list[int], by: int | None = None) -> list[int]:
    """Yes to "Is this them?": the faces are named as them by hand (name_as), whether they were unnamed, recognized
    automatically (as them, or wrongly as someone else) or set aside as a stranger. A face someone named by hand as
    someone else, or said isn't a face, keeps that: an answer from a page opened before never undoes it (Fix, on the
    photo, renames it); one named by hand as them already stays as it is. Returns the faces that are them now."""
    rows = con.execute("SELECT id, person_id, assigned_by FROM face WHERE id IN (SELECT value FROM json_each(?))",
                       (json.dumps(face_ids),)).fetchall()
    change = [r["id"] for r in rows if r["assigned_by"] in (None, "auto", "rejected")]
    if change:
        name_as(con, change, pid, by)
    return change + [r["id"] for r in rows if r["assigned_by"] == "user" and r["person_id"] == pid]


def not_this_person(con: sqlite3.Connection, pid: int, face_ids: list[int]) -> list[int]:
    """No to "Is this them?": noted, so the faces are neither suggested nor recognized as them again, and the next
    likeliest person can be suggested instead. One named as them, recognized or by hand, loses the name and waits to
    be named as whoever it is; one named as someone else keeps that name. Returns the faces that lost the name."""
    ids = json.dumps(face_ids)
    con.execute("""INSERT OR IGNORE INTO face_not_person(face_id, person_id)
                   SELECT id, ? FROM face WHERE id IN (SELECT value FROM json_each(?))""", (pid, ids))
    theirs = [r[0] for r in con.execute("""SELECT id FROM face WHERE id IN (SELECT value FROM json_each(?))
                                           AND person_id = ?""", (ids, pid))]
    wrong = _named_in_videos(con, theirs)
    con.executemany(f"UPDATE face SET {_UNNAMED} WHERE id = ?", ((None, f) for f in theirs))
    _reindex_faces(con, theirs)
    _take_back_in_videos(con, wrong)
    return theirs


def suggest_for_face(con: sqlite3.Connection, face_id: int) -> tuple[int, float, float] | None:
    """Who one unnamed face most likely is, worked out as for its photo's page (suggest_for_photo): (person, score,
    how sure), or None when nobody is close enough, or clearly ahead of the next."""
    row = con.execute("SELECT image_id FROM face WHERE id = ?", (face_id,)).fetchone()
    return suggest_for_photo(con, row[0]).get(face_id) if row else None


def looks_more_like(con: sqlite3.Connection, face_id: int) -> tuple[int, float, float] | None:
    """Who a face recognized automatically looks more like than the name it was given, now that more faces are named
    by hand (measure_recognized found its name behind): (person, score, how sure), how sure against everyone who can
    be it, the name it has too. Name faces asks about them instead: the face is first in the queue, being the least
    sure of its name, and asking whether it is the name it was given would ask about the less likely of the two.
    Nobody named elsewhere in its photo, said not to be it or born after it can be it. None when its name is still the
    likeliest, or nobody else looks enough like it to suggest (SUGGEST_SIMILARITY)."""
    f = con.execute("""SELECT f.id, f.image_id, f.person_id, f.embedding, f.assign_lead, i.taken_at, i.taken_at_source,
                              i.date_to FROM face f JOIN image i ON i.id = f.image_id
                       WHERE f.id = ? AND f.assigned_by = 'auto'""", (face_id,)).fetchone()
    if f is None or f["assign_lead"] is None or f["assign_lead"] >= 0:
        return None
    who, scores = _person_scores(con, [f])
    cannot = {pid for (pid,) in con.execute("""SELECT person_id FROM face WHERE image_id = ? AND id != ?
                                                AND person_id IS NOT NULL
                                              UNION SELECT person_id FROM face_not_person WHERE face_id = ?""",
                                           (f["image_id"], face_id, face_id))}
    births = face_ages.earliest_births(con)
    found = [p for p in np.argsort(-scores[0]) if who[p] not in cannot and not _before_birth(f, births.get(who[p]))][:2]
    if not found or who[found[0]] == f["person_id"] or scores[0][found[0]] < SUGGEST_SIMILARITY:
        return None
    score = float(scores[0][found[0]])
    lead = score - (float(scores[0][found[1]]) if len(found) > 1 else -1.0)
    return who[found[0]], score, how_sure(score, lead)


def recognized_to_check(con: sqlite3.Connection) -> list[tuple[int, int]]:
    """Faces recognized automatically that nobody has said yes or no to, as (face, person), the least sure first
    (how_sure): the likeliest to be wrong, and those that teach recognition the most once confirmed (it learns only
    from faces named by hand). On a member's connection, those in photos they see, of people they see."""
    # the photos once, not again for each of their faces: a third of the time with 50,000 recognized
    there = {i for (i,) in con.execute(f"SELECT i.id FROM image i WHERE {VISIBLE}")}
    return [(r[0], r[1]) for r in con.execute(f"""
        SELECT f.id, f.person_id, f.image_id FROM face f
        WHERE f.assigned_by = 'auto' AND f.person_id IN (SELECT id FROM person)
        ORDER BY {_LEAST_SURE_FIRST}""") if r[2] in there]


def recognized_sure(con: sqlite3.Connection, bar: float) -> dict[int, list[int]]:
    """Of the faces recognized_to_check lists, those at least bar sure (how_sure), by person."""
    out = defaultdict(list)
    for fid, pid in con.execute(f"""SELECT f.id, f.person_id FROM face f JOIN image i ON i.id = f.image_id
                                    WHERE f.assigned_by = 'auto' AND {VISIBLE} AND f.person_id IN (SELECT id FROM person)
                                      AND {_sure_sql(bar)} ORDER BY f.id"""):
        out[pid].append(fid)
    return dict(out)


def least_sure_first(faces) -> list[dict]:
    """Recognized faces (rows with assign_score and assign_lead), each with how sure it is ("sure"), in the order
    recognized_to_check gives them (_LEAST_SURE_FIRST)."""
    def order(f):
        lead = f["assign_lead"] if f["assign_lead"] is not None else AUTO_MARGIN
        return min(lead, SUGGEST_MARGIN), SURE_SCORE * (f["assign_score"] or 0) + SURE_LEAD * lead, f["id"]

    return sorted(({**dict(f), "sure": how_sure(f["assign_score"], f["assign_lead"])} for f in faces), key=order)


def unnamed_groups(con: sqlite3.Connection) -> list[int]:
    """The groups of faces nobody has named (cluster), the largest first."""
    return [r[0] for r in con.execute("""SELECT cluster_id FROM face WHERE cluster_id IS NOT NULL AND person_id IS NULL
                                         GROUP BY cluster_id ORDER BY count(*) DESC, cluster_id""")]


def group_faces(con: sqlite3.Connection, cluster_id: int) -> list[sqlite3.Row]:
    """A group's unnamed faces (id, image_id), the clearest first."""
    return con.execute("""SELECT id, image_id FROM face WHERE cluster_id = ? AND person_id IS NULL
                          ORDER BY quality DESC, id""", (cluster_id,)).fetchall()


# "Looks like …" on a group nobody has named (Cleanup → Confirm faces → Unnamed groups, People → Name faces). Its faces
# fell short of recognition one by one, but together they may still plainly be someone. Measured on that library by
# taking each person's hand-named faces of one day as a group (1,299 groups) against everyone's faces of other days:
# the person its faces scored best for on average was right 97.7% of the time. Scoring GROUP_SIMILARITY and
# GROUP_MARGIN ahead of the next, 92% of the groups had a name and 99.9% of those were right; of the 369 groups most of
# whose faces recognition would not have named alone, 71% had one and 99.6% were right, and the young brothers'
# groups, which recognition can't tell apart face by face, were all right. Faces set aside as strangers, grouped the
# same way, were taken for someone in 36 of 554 groups, so it is a suggestion that a person says yes to.
GROUP_SIMILARITY = 0.4
GROUP_MARGIN = 0.05
GROUP_FACES = 12  # a group's clearest faces, compared


def looks_like(con: sqlite3.Connection, cluster_ids) -> dict[int, tuple[int, float, int]]:
    """cluster -> (person, score, how many of its faces are in photos taken before they were born) for unnamed groups
    that, their faces taken together, look like someone named by hand (see GROUP_SIMILARITY). Someone counts for a face
    only if they can be it, as for one face (_likeliest): not named in its photo already, not said not to be it, not
    born after it; and for a group only if they can be at least half of its faces. Worked out against everyone: show a
    member only the people they see."""
    if not cluster_ids:
        return {}
    rows = con.execute("""SELECT f.id, f.image_id, f.cluster_id, f.embedding, i.taken_at, i.taken_at_source, i.date_to
                          FROM face f JOIN image i ON i.id = f.image_id
                          WHERE f.cluster_id IN (SELECT value FROM json_each(?)) AND f.person_id IS NULL
                          ORDER BY f.cluster_id, f.quality DESC, f.id""", (json.dumps(list(cluster_ids)),)).fetchall()
    groups = defaultdict(list)
    for r in rows:
        if len(groups[r["cluster_id"]]) < GROUP_FACES:
            groups[r["cluster_id"]].append(r)
    faces = [f for g in groups.values() for f in g]
    people, scores = _person_scores(con, faces)
    if len(people) < 1 or not faces:
        return {}
    column = {p: n for n, p in enumerate(people)}
    named_in = _named_in(con, [f["image_id"] for f in faces])
    not_them, births = _not_them(con), face_ages.earliest_births(con)
    able = np.ones(scores.shape, dtype=bool)
    unborn = np.zeros(scores.shape, dtype=bool)
    for n, f in enumerate(faces):
        before = {p for p, b in births.items() if p in column and _before_birth(f, b)}
        for pid in before:
            unborn[n, column[pid]] = True
        for pid in named_in[f["image_id"]] | not_them[f["id"]] | before:
            if pid in column:
                able[n, column[pid]] = False
    out, start = {}, 0
    for cid, group in groups.items():
        s, ok = scores[start:start + len(group)], able[start:start + len(group)]
        start += len(group)
        counts = ok.sum(axis=0)
        mean = np.where(counts * 2 >= len(group), (s * ok).sum(axis=0) / np.maximum(counts, 1), -1.0)
        order = np.argsort(-mean)
        best = float(mean[order[0]])
        runner_up = float(mean[order[1]]) if len(order) > 1 else -1.0
        if best >= GROUP_SIMILARITY and best - runner_up >= GROUP_MARGIN:
            out[cid] = (people[order[0]], best, int(unborn[start - len(group):start, order[0]].sum()))
    return out


def _before_birth(face, born: str | None) -> bool:
    """Whether the photo was taken before the person was born (by its camera date, or by the last day the date set by
    hand allows): then it isn't them."""
    if not born:
        return False
    if face["taken_at_source"] == "user":
        latest = face["date_to"]
    elif face["taken_at_source"] in ("exif", "camera", "filename", "copy"):
        latest = face["taken_at"]
    else:
        return False
    return bool(latest) and latest[:len(born)] < born


def _reindex_faces(con: sqlite3.Connection, face_ids: list[int]) -> None:
    con.commit()  # the names first
    if not face_ids:
        return
    image_ids = set()
    for start in range(0, len(face_ids), 900):  # stay under SQLite's bound-parameter limit
        chunk = face_ids[start:start + 900]
        image_ids |= {r[0] for r in con.execute(
            f"SELECT image_id FROM face WHERE id IN ({','.join('?' * len(chunk))})", chunk)}
    _reindex_images(con, image_ids)


def _linked_to(con: sqlite3.Connection, pid: int) -> list[int]:
    """The photos someone was added to by hand (their face wasn't found), and the historical papers they are linked
    to: search finds those by their name too."""
    return [r[0] for r in con.execute("""SELECT image_id FROM image_person WHERE person_id = :pid
                                         UNION SELECT paper_id FROM paper_person WHERE person_id = :pid
                                         UNION SELECT c.image_id FROM citation c JOIN document d
                                           ON d.image_id = c.image_id WHERE c.person_id = :pid""", {"pid": pid})]


def _reindex_images(con: sqlite3.Connection, image_ids) -> None:
    """The search index of photos whose names changed (and their copies), after committing that change: a few photos
    per write, so nobody waits on it."""
    con.commit()
    folders = FolderIndex(con)
    for n, image_id in enumerate(search.with_copies(con, image_ids), 1):
        search.index_image(con, image_id, folders)
        if n % search.COMMIT_EVERY == 0:
            con.commit()
    con.commit()


# ---- the same person, added twice --------------------------------------------------------------------------------

SAME_OK_KEY = "same_person_ok"  # settings: pairs ("12-40") an admin said are different people


def maybe_same(con: sqlite3.Connection, different: set[str] = frozenset()) -> list[dict]:
    """People family members added who may already be in the catalog (Cleanup → Same person?): the same name, one's
    other name, or the same first and last name with a middle name left out; with their birth years and how alike
    their hand-named faces are. A member who can't see someone types their name as someone new, so these are
    likely."""
    persons = {r["id"]: r for r in con.execute("SELECT id, name, added_by FROM person")}

    def keys(name: str):
        words = name.lower().split()
        yield " ".join(words)
        if len(words) > 2:
            yield f"{words[0]} {words[-1]}"

    by_key = defaultdict(set)
    for pid, r in persons.items():
        for k in keys(r["name"]):
            by_key[k].add(pid)
    for pid, name in con.execute("SELECT person_id, name FROM person_name"):
        for k in keys(name):
            by_key[k].add(pid)
    pairs = set()
    for ids in by_key.values():
        for a in ids:
            for b in ids:
                if a != b and persons[a]["added_by"] and (not persons[b]["added_by"] or a > b):
                    if f"{min(a, b)}-{max(a, b)}" not in different:
                        pairs.add((a, b))
    births = {pid: when[:4] for pid, when in con.execute(
        "SELECT person_id, sort_date FROM event WHERE tag = 'BIRT' AND sort_date IS NOT NULL")}
    faces = _hand_named(con)
    by_name = {frozenset(pair) for pair in pairs}
    found = [("name", a, b, _alike(faces, a, b) if a in faces and b in faces else None) for a, b in pairs]
    found += [("face", small, big, alike) for small, big, alike in same_by_face(con, faces)
              if frozenset((small, big)) not in by_name and f"{min(small, big)}-{max(small, big)}" not in different]
    out = []
    for why, a, b, alike in found:
        out.append({"added": a, "other": b, "added_name": persons[a]["name"], "other_name": persons[b]["name"],
                    "added_by": persons[a]["added_by"], "born": (births.get(a), births.get(b)), "alike": alike,
                    "look_alike": alike is not None and alike >= DUPLICATE_SIMILARITY, "why": why})
    return sorted(out, key=lambda m: (m["why"] != "name", -(m["alike"] or 0), m["added_name"].lower()))


# The same person named twice, found by their faces (Cleanup → Same person?), whoever added them. Two people are
# compared from the one with fewer faces named by hand: for each of their faces, its 3 closest of the other's, the
# median of that over their faces. Measured on that library: one person's faces of one day against their other faces
# (as if named again on that day) scored 0.4 or more 94% of the time, while of 5,836 pairs of different people never
# in one photo together, the closest scored 0.35. Two people in one photo, or related in the family tree, are two
# people and never compared. Comparing everyone's every face would take too long for a page, so a first look compares
# DUPLICATE_SAMPLE faces of each, spread over the years, and only pairs scoring DUPLICATE_FIRST_LOOK (which kept 99.2%
# of those found) are compared face by face.
DUPLICATE_SIMILARITY = 0.4
DUPLICATE_FIRST_LOOK = 0.2
DUPLICATE_SAMPLE = 12


def _hand_named(con: sqlite3.Connection) -> dict[int, np.ndarray]:
    """person -> their faces named by hand that recognition learns from (_TEACHING), embeddings, oldest photo first."""
    rows = con.execute(f"""SELECT f.person_id, f.embedding FROM {_TEACHING} f JOIN image i ON i.id = f.image_id
                           ORDER BY f.person_id, i.taken_at, f.id""").fetchall()
    out = defaultdict(list)
    for r in rows:
        out[r["person_id"]].append(r)
    return {pid: _embeddings(rs) for pid, rs in out.items()}


def _alike(faces: dict[int, np.ndarray], a: int, b: int) -> float:
    """How alike two people's faces are (see DUPLICATE_SIMILARITY), from the one with fewer faces."""
    small, big = (faces[a], faces[b]) if len(faces[a]) <= len(faces[b]) else (faces[b], faces[a])
    sims = small @ big.T
    k = min(TOP_K, sims.shape[1])
    return float(np.median(np.sort(sims, axis=1)[:, -k:].mean(axis=1)))


def same_by_face(con: sqlite3.Connection, faces: dict[int, np.ndarray] | None = None) -> list[tuple[int, int, float]]:
    """Pairs of people whose faces named by hand look like one person (DUPLICATE_SIMILARITY), as (the one with fewer
    faces, the other, how alike), the most alike first. Two people seen in one photo, or related in the family tree,
    are left out."""
    faces = {p: f for p, f in (faces if faces is not None else _hand_named(con)).items() if len(f) >= 2}
    if len(faces) < 2:
        return []
    g = family.load(con)
    pids = sorted(faces)
    # the first look: DUPLICATE_SAMPLE faces of each, spread over their photos, all at once
    spread = {p: faces[p][np.unique(np.linspace(0, len(faces[p]) - 1, DUPLICATE_SAMPLE).round().astype(int))]
              for p in pids}
    have = np.array([len(spread[p]) for p in pids])
    sample = np.zeros((len(pids), DUPLICATE_SAMPLE, faces[pids[0]].shape[1]), dtype=np.float32)
    for n, p in enumerate(pids):
        sample[n, :have[n]] = spread[p]
    k, flat = np.minimum(TOP_K, have), sample.reshape(-1, sample.shape[2])
    looked = []  # (the one with fewer faces, the other) of the pairs worth comparing face by face
    for n, a in enumerate(pids):
        sims = (spread[a] @ flat.T).reshape(len(spread[a]), len(pids), DUPLICATE_SAMPLE)  # a's x everyone's
        sims[:, np.arange(DUPLICATE_SAMPLE)[None, :] >= have[:, None]] = -2.0  # rows past their faces
        top = -np.sort(-sims, axis=2).cumsum(axis=2)[:, np.arange(len(pids)), k - 1] / k
        first_look = np.median(top, axis=0)
        for m in np.nonzero(first_look >= DUPLICATE_FIRST_LOOK)[0]:
            b = pids[m]
            small, big = (a, b) if (len(faces[a]), a) < (len(faces[b]), b) else (b, a)
            if b == a or small != a:
                continue
            if g.blood(a, b) is not None or b in g.partners.get(a, {}):
                continue
            looked.append((a, b))
    together = _seen_together(con, {p for pair in looked for p in pair})
    found = [(a, b, alike) for a, b in looked if (min(a, b), max(a, b)) not in together
             and (alike := _alike(faces, a, b)) >= DUPLICATE_SIMILARITY]
    return sorted(found, key=lambda x: -x[2])


def _seen_together(con: sqlite3.Connection, people: set[int]) -> set[tuple[int, int]]:
    """The pairs of these people (lower id first) named in one photo, by face or by hand. Asked of these alone: every
    photo's pairs took a third of a second of Cleanup's count."""
    ids = json.dumps(sorted(people))
    return {(a, b) for a, b in con.execute("""
        WITH shown AS (SELECT image_id, person_id FROM face WHERE person_id IN (SELECT value FROM json_each(:ids))
                       UNION SELECT image_id, person_id FROM image_person
                       WHERE person_id IN (SELECT value FROM json_each(:ids)))
        SELECT DISTINCT a.person_id, b.person_id FROM shown a
        JOIN shown b ON b.image_id = a.image_id AND b.person_id > a.person_id""", {"ids": ids})}
