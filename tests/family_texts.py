"""Made-up texts for the family reader, each with the AI's answer when it reads it right, what the tree should be
offered from it, and answers with the mistakes small models make (tests/test_family_texts.py goes through them).

The rules that check an answer against its text (family_reader.tidy) were each written for one model's mistake, and
can spoil an answer that was right. So a new rule, or a changed one, has to leave every right answer here alone; and a
mistake it is written for goes here too, with a text it was made on. Nothing here is about a real family.

An answer's people are written a line each, as the AI lists them:
    p4 Susan / Carter (Baker), f dead, daughter of p1 & wife of p5
is Susan Carter, born Baker, female, deceased. A nickname is in quotes after the given names; m, f or ? is the sex;
"dead", "alive" or "unsaid" whether they live (alive when left out)."""
import re
from dataclasses import dataclass, field


@dataclass
class Text:
    about: str                 # what is particular to it, and the test's name
    text: str
    people: str                # the right answer's people, a line each
    links: str                 # the tree's links: "Emma: Tom, Kim" (parents), "Tom = Kim", "Tom x Ann" (former),
    #                            "Tom ~ Ruth" (brother and sister, no parents given)
    kind: str = "obituary"
    more: dict = field(default_factory=dict)       # what else the answer says of someone: {"p1": {"died": "2015"}}
    marriages: list = field(default_factory=list)  # ("p1", "p2", {"date": "May 5, 1951"})
    names: list = field(default_factory=list)      # names worked out from the family: ["Susan Carter (born Baker)"]
    facts: dict = field(default_factory=dict)      # life events: {"Tom": ["DEAT 3 MAR 2015 in Lima, Ohio, USA"]}
    wed: list = field(default_factory=list)        # marriages: ["Tom and Kim 1951"]
    slips: dict = field(default_factory=dict)      # answers with a mistake in them that come to the same: what the
    #                            mistake is -> the lines of people it has otherwise, or added


_LINE = re.compile(r'(?P<id>p\d+[a-z]?) (?P<given>[^"/]*?) ?(?:"(?P<nickname>[^"]+)")? ?/ ?(?P<surname>[^,(]*?) ?'
                   r'(?:\((?P<birth_surname>[^)]+)\))?, (?P<sex>[mf?])(?: (?P<living>dead|alive|unsaid))?'
                   r'(?:, (?P<ties>.+))?')


def people_of(lines: str) -> dict[str, dict]:
    """The people of an answer, by id, from their lines."""
    out = {}
    for line in filter(None, map(str.strip, lines.splitlines())):
        m = _LINE.fullmatch(line)
        assert m, f"can't read the line {line!r}"
        p = {k: m[k] or "" for k in ("id", "given", "nickname", "surname", "birth_surname")}
        p["sex"] = {"m": "male", "f": "female"}.get(m["sex"], "unknown")
        p["living"] = {"dead": "deceased", "unsaid": "unknown"}.get(m["living"], "living")
        ties = [dict(zip(("is", "of"), t.rsplit(" of ", 1))) for t in (m["ties"] or "").split(" & ") if t]
        p |= ties[0] if ties else {"is": "", "of": ""}
        out[p["id"]] = p | {"also": ties[1:], "suffix": "", "born": "", "died": ""}
    return dict(sorted(out.items(), key=lambda kv: (int(re.sub(r"\D", "", kv[0])), kv[0])))  # p4b follows p4


def answer_of(t: Text, slip: str = "") -> dict:
    """The right answer to a text, or the one with a mistake."""
    people = people_of("\n".join((t.people, t.slips.get(slip, ""))))
    for x, more in t.more.items():
        people[x] = people[x] | more
    return {"kind": t.kind, "written": "", "about": {}, "people": list(people.values()),
            "marriages": [{"a": a, "b": b, **more} for a, b, more in t.marriages]}


TEXTS = [
    Text("a usual obituary", """
Henry L. "Hank" Baker, 84, of Lakeview, Ohio, died Monday, May 9, 2016, at Mercy Hospital in Lima. He was born June 2,
1931, in Dayton, Ohio, the son of William and Martha (Klein) Baker. On June 1, 1957, he married Linda Hale in Lima; she
survives. Also surviving are their children, Thomas (Kim) Baker of Toledo and Susan (David) Carter of Lakeview; his
grandchildren, Emma and Jake Carter; and his brother, Paul Baker of Dayton. He was preceded in death by his parents and
a sister, Ruth Lind. Hank worked as a machinist at Acme Industries for 30 years. Burial will be at Oak Hill Cemetery,
Lakeview. Arrangements are by Hale Funeral Home & Cremation Services.""",
         people="""
         p1 Henry L. "Hank" / Baker, m dead
         p2 William / Baker, m dead, father of p1
         p3 Martha / Baker (Klein), f dead, mother of p1
         p4 Linda / Baker (Hale), f, wife of p1
         p5 Thomas / Baker, m, son of p1
         p6 Kim / Baker, f, wife of p5
         p7 Susan / Carter, f, daughter of p1
         p8 David / Carter, m, husband of p7
         p9 Emma / Carter, f, granddaughter of p1
         p10 Jake / Carter, m, grandson of p1
         p11 Paul / Baker, m, brother of p1
         p12 Ruth / Lind, f dead, sister of p1""",
         more={"p1": {"died": "May 9, 2016", "died_place": "Lima, Ohio", "died_at": "Mercy Hospital", "age": 84,
                      "born": "June 2, 1931", "born_place": "Dayton, Ohio", "lived_in": "Lakeview, Ohio",
                      "buried_place": "Oak Hill Cemetery, Lakeview, Ohio",
                      "events": [{"kind": "worked as", "what": "machinist at Acme Industries for 30 years"}]},
               "p5": {"lived_in": "Toledo, Ohio"}, "p7": {"lived_in": "Lakeview, Ohio"},
               "p11": {"lived_in": "Dayton, Ohio"}},
         marriages=[("p1", "p4", {"date": "June 1, 1957", "place": "Lima, Ohio"})],
         links="David = Susan; Henry = Linda; Henry ~ Paul; Henry ~ Ruth; Henry: Martha, William; "
               "Kim = Thomas; Martha = William; Susan: Henry, Linda; Thomas: Henry, Linda",
         names=["Susan Carter (born Baker)", "Ruth Lind (born Baker)"],
         facts={"Henry": ["BIRT 2 JUN 1931 in Dayton, Ohio, USA",
                          "DEAT 9 MAY 2016 in Lima, Ohio, USA (At Mercy Hospital)",
                          "BURI in Oak Hill Cemetery, Lakeview, Ohio, USA",
                          "OCCU (Machinist at Acme Industries for 30 years)"],
                "William": ["DEAT BEF 9 MAY 2016"],
                "Martha": ["DEAT BEF 9 MAY 2016"],
                "Thomas": ["RESI 2016 in Toledo, Ohio, USA"],
                "Susan": ["RESI 2016 in Lakeview, Ohio, USA"],
                "Paul": ["RESI 2016 in Dayton, Ohio, USA"],
                "Ruth": ["DEAT BEF 9 MAY 2016"]},
         wed=["Henry and Linda 1 JUN 1957 in Lima, Ohio, USA"],
         slips={"the wife by her birth name": """
                p4 Linda / Hale, f, wife of p1""",
                "the brother-in-law made of a surname": """
                p13 Lind /, m dead, husband of p12"""}),
    Text("children after a semicolon, then grandchildren and a brother", """
Frank Romano, 78, of Lima, Ohio, died May 9, 2016. He is survived by his wife of 50 years, Nora; their children, Peter
(Joan) Romano of Dayton; Julia Carter of Lima; his granddaughter, Ivy; his son-in-law, Owen Carter; and his sister,
Clara Hale.""",
         people="""
         p1 Frank / Romano, m dead
         p2 Nora / Romano, f, wife of p1
         p3 Peter / Romano, m, son of p1
         p4 Joan / Romano, f, wife of p3
         p5 Julia / Carter, f, daughter of p1
         p6 Ivy /, f, granddaughter of p1
         p7 Owen / Carter, m, son-in-law of p1
         p8 Clara / Hale, f, sister of p1""",
         more={"p1": {"died": "May 9, 2016", "age": 78, "lived_in": "Lima, Ohio"}, "p3": {"lived_in": "Dayton, Ohio"},
               "p5": {"lived_in": "Lima, Ohio"}},
         marriages=[("p1", "p2", {"years": 50})],
         links="Clara ~ Frank; Frank = Nora; Joan = Peter; Julia = Owen; Julia: Frank, Nora; "
               "Peter: Frank, Nora",
         names=["Julia Carter (born Romano)", "Clara Hale (born Romano)"],
         facts={"Frank": ["BIRT BET 1937 AND 1938", "DEAT 9 MAY 2016"],
                "Peter": ["RESI 2016 in Dayton, Ohio, USA"],
                "Julia": ["RESI 2016 in Lima, Ohio, USA"]},
         wed=["Frank and Nora ABT 1966 (50 years of marriage by May 9, 2016)"]),
    Text("a wife who was his best friend, and a friend", """
Walter Klein, 80, passed away on June 9, 2018, in Ionia, Michigan. He leaves his wife and best friend, Linda; his son,
Thomas Klein; his sister, Mary; her dear friend Rose Ortiz; and his hunting friends, Bob Hale and Jim Lind.""",
         people="""
         p1 Walter / Klein, m dead
         p2 Linda / Klein, f, wife of p1
         p3 Thomas / Klein, m, son of p1
         p4 Mary /, f, sister of p1""",
         more={"p1": {"died": "June 9, 2018", "died_place": "Ionia, Michigan", "age": 80}},
         links="Linda = Walter; Mary ~ Walter; Thomas: Walter",
         names=["Mary Klein"],
         facts={"Walter": ["BIRT BET 1937 AND 1938", "DEAT 9 JUN 2018 in Ionia, Michigan, USA"]},
         slips={"the friends as family": """
                p5 Rose / Ortiz, f, sister of p1
                p6 Bob / Hale, m, brother of p1
                p7 Jim / Lind, m, brother of p1"""}),
    Text("a husband who died long before", """
Ann Miller, 83, of Lakeview, Ohio, died March 3, 2015. She was preceded in death by her husband of 50 years, Thomas, who
died in 2001, and by her infant daughter, Rose. She is survived by a son, James Miller of Lima, and four grandchildren.
Cremation has taken place.""",
         people="""
         p1 Ann / Miller, f dead
         p2 Thomas / Miller, m dead, husband of p1
         p3 Rose / Miller, f dead, daughter of p1
         p4 James / Miller, m, son of p1""",
         more={"p1": {"died": "March 3, 2015", "age": 83, "lived_in": "Lakeview, Ohio", "cremated": True},
               "p2": {"died": "2001"}, "p4": {"lived_in": "Lima, Ohio"}},
         marriages=[("p1", "p2", {"years": 50})],
         links="Ann = Thomas; James: Ann; Rose: Ann",
         facts={"Ann": ["BIRT BET 1931 AND 1932", "DEAT 3 MAR 2015", "CREM"],
                "Thomas": ["DEAT 2001"],
                "Rose": ["DEAT BEF 3 MAR 2015"],
                "James": ["RESI 2015 in Lima, Ohio, USA"]},
         wed=["Ann and Thomas ABT 1951 (50 years of marriage by 2001, when Thomas died)"]),
    Text("a second marriage after a divorce", """
Robert Lind, 71, died October 4, 2009, in Akron, Ohio. He married Carol Hale in 1960; Robert and Carol divorced in 1975.
He married Joan Baker on May 5, 1980, in Akron, and she survives with his daughters from his first marriage, Beth Lind
and Amy (Mark) Klein; and a stepson, Eric Baker.""",
         people="""
         p1 Robert / Lind, m dead
         p2 Carol / Lind (Hale), f unsaid, former wife of p1
         p3 Joan / Lind (Baker), f, wife of p1
         p4 Beth / Lind, f, daughter of p1
         p5 Amy / Klein, f, daughter of p1
         p6 Mark / Klein, m, husband of p5
         p7 Eric / Baker, m, stepson of p1""",
         more={"p1": {"died": "October 4, 2009", "died_place": "Akron, Ohio", "age": 71}},
         marriages=[("p1", "p2", {"date": "1960"}), ("p1", "p3", {"date": "May 5, 1980", "place": "Akron, Ohio"})],
         links="Amy = Mark; Amy: Robert; Beth: Robert; Carol x Robert; Joan = Robert",
         names=["Amy Klein (born Lind)"],
         facts={"Robert": ["BIRT BET 1937 AND 1938", "DEAT 4 OCT 2009 in Akron, Ohio, USA"]},
         wed=["Robert and Carol 1960", "Robert and Joan 5 MAY 1980 in Akron, Ohio, USA"],
         slips={"the first wife as his wife still": """
                p2 Carol / Lind (Hale), f unsaid, wife of p1"""}),
    Text("born abroad", """
Karl Baker, 91, of Lakeview, Ohio, died January 7, 1998, in Lima, Ohio. He was born March 4, 1906, in Germany, to Otto
and Greta Baker. He came to Ohio in 1923 and farmed near Lakeview. He served in Korea. His wife, Emma, survives.""",
         people="""
         p1 Karl / Baker, m dead
         p2 Otto / Baker, m unsaid, father of p1
         p3 Greta / Baker, f unsaid, mother of p1
         p4 Emma / Baker, f, wife of p1""",
         more={"p1": {"died": "January 7, 1998", "died_place": "Lima, Ohio", "age": 91, "born": "March 4, 1906",
                      "born_place": "Germany", "lived_in": "Lakeview, Ohio",
                      "events": [{"kind": "military service", "what": "", "place": "Korea"}]}},
         links="Emma = Karl; Greta = Otto; Karl: Greta, Otto",
         facts={"Karl": ["BIRT 4 MAR 1906 in Germany", "DEAT 7 JAN 1998 in Lima, Ohio, USA", "MILI in Korea"]}),
    Text("relatives only by their first names, in typed notes", """
Karen's daughter is Emma. Paul's wife is Linda, and their son is Jake. Paul is Karen's brother. The Millers raised
Emma after 1990.""", kind="notes",
         people="""
         p1 Karen / Miller, f unsaid
         p2 Emma / Miller, f unsaid, daughter of p1
         p3 Paul /, m unsaid, brother of p1
         p4 Linda /, f unsaid, wife of p3
         p5 Jake /, m unsaid, son of p3 & son of p4""",
         links="Emma: Karen; Jake: Linda, Paul; Karen ~ Paul; Linda = Paul"),
    Text("a birth announcement with both pairs of grandparents", """
Mark and Susan Miller of Lima, Ohio, announce the birth of their son, Owen Patrick, on March 3, 2001, at Mercy Hospital.
He joins a sister, Lily. Grandparents are David and Ruth Carter of Dayton, and Judith Miller of Lima. Great-grandmother
is Edna Hale.""", kind="birth announcement",
         people="""
         p1 Owen Patrick / Miller, m
         p2 Mark / Miller, m, father of p1
         p3 Susan / Miller, f, mother of p1
         p4 Lily / Miller, f, sister of p1
         p5 David / Carter, m, grandfather of p1
         p6 Ruth / Carter, f, grandmother of p1 & wife of p5
         p7 Judith / Miller, f, grandmother of p1
         p8 Edna / Hale, f, great-grandmother of p1""",
         more={"p1": {"born": "March 3, 2001", "born_place": "Lima, Ohio"}, "p2": {"lived_in": "Lima, Ohio"},
               "p3": {"lived_in": "Lima, Ohio"}, "p5": {"lived_in": "Dayton, Ohio"},
               "p6": {"lived_in": "Dayton, Ohio"}, "p7": {"lived_in": "Lima, Ohio"}},
         links="David = Ruth; Lily ~ Owen; Mark = Susan; Owen: Mark, Susan",
         facts={"Owen": ["BIRT 3 MAR 2001 in Lima, Ohio, USA"]},
         slips={"the grandparents as the mother's parents": """
                p5 David / Carter, m, father of p3
                p6 Ruth / Carter, f, mother of p3 & wife of p5"""}),
    Text("a wedding, with who stood up", """
Anna Carter and Thomas Miller were married on May 5, 1951, at St. John's Church in Lima, Ohio. The bride is the daughter
of William and Martha Carter of Dayton. The groom is the son of Henry and Edna Miller. Ruth Carter, sister of the bride,
was maid of honor. Bridesmaids were Amy Jensen and Joyce Ortiz. Kevin Lowe, a friend of the groom, was best man.""",
         kind="wedding announcement",
         people="""
         p1 Anna / Miller (Carter), f
         p2 Thomas / Miller, m, husband of p1
         p3 William / Carter, m, father of p1
         p4 Martha / Carter, f, mother of p1
         p5 Henry / Miller, m, father of p2
         p6 Edna / Miller, f, mother of p2
         p7 Ruth / Carter, f, sister of p1""",
         more={"p3": {"lived_in": "Dayton, Ohio"}, "p4": {"lived_in": "Dayton, Ohio"}},
         marriages=[("p1", "p2", {"date": "May 5, 1951", "place": "Lima, Ohio"})],
         links="Anna = Thomas; Anna ~ Ruth; Anna: Martha, William; Edna = Henry; Martha = William; "
               "Thomas: Edna, Henry",
         wed=["Anna and Thomas 5 MAY 1951 in Lima, Ohio, USA"],
         slips={"the bridesmaids and the best man as family": """
                p8 Amy / Jensen, f, sister of p1
                p9 Joyce / Ortiz, f, sister of p1
                p10 Kevin / Lowe, m, brother of p2""",
                "the bride by her birth name": """
                p1 Anna / Carter, f"""}),
    Text("fifty years married, parents of some and grandparents of others", """
Walter and Ruth Baker of Lima, Ohio, celebrated their 50th wedding anniversary on June 1, 2007. They were married June
1, 1957, in Dayton. They are the parents of Mark and Susan, and the grandparents of Emma and Jake.""",
         kind="anniversary announcement",
         people="""
         p1 Walter / Baker, m
         p2 Ruth / Baker, f, wife of p1
         p3 Mark / Baker, m, son of p1 & son of p2
         p4 Susan / Baker, f, daughter of p1 & daughter of p2
         p5 Emma /, f, granddaughter of p1
         p6 Jake /, m, grandson of p1""",
         more={"p1": {"lived_in": "Lima, Ohio"}, "p2": {"lived_in": "Lima, Ohio"}},
         marriages=[("p1", "p2", {"date": "June 1, 1957", "place": "Dayton, Ohio", "years": 50})],
         links="Mark: Ruth, Walter; Ruth = Walter; Susan: Ruth, Walter",
         wed=["Walter and Ruth 1 JUN 1957 in Dayton, Ohio, USA"],
         slips={"the children with no parents, or one": """
                p3 Mark / Baker, m
                p4 Susan / Baker, f, daughter of p1"""}),
    Text("an adopted son, a foster child and half-siblings", """
Edna Hale, 77, of Ionia, Michigan, died May 1, 2003. Surviving are her adopted son, Rick Hale; her foster child, Dana
Ortiz; a half-brother, Steve Klein; and her stepdaughter, Joyce Lind.""",
         people="""
         p1 Edna / Hale, f dead
         p2 Rick / Hale, m, adopted son of p1
         p3 Dana / Ortiz, ?, foster child of p1
         p4 Steve / Klein, m, half-brother of p1
         p5 Joyce / Lind, f, stepdaughter of p1""",
         more={"p1": {"died": "May 1, 2003", "age": 77, "lived_in": "Ionia, Michigan"}},
         links="Dana: Edna; Rick: Edna",
         facts={"Edna": ["BIRT BET 1925 AND 1926", "DEAT 1 MAY 2003"]}),
    Text("partners of another surname, and one named beside the other", """
Jane Miller, 66, died July 7, 2019, in Toledo, Ohio. She leaves her partner, Carl Lind; her daughters, Beth (Tom Hale)
Miller and Rita Miller and her wife, Dana Klein; and her brother, James (Marty) Baker.""",
         people="""
         p1 Jane / Miller, f dead
         p2 Carl / Lind, m, partner of p1
         p3 Beth / Miller, f, daughter of p1
         p4 Tom / Hale, m, partner of p3
         p5 Rita / Miller, f, daughter of p1
         p6 Dana / Klein, f, wife of p5
         p7 James / Baker, m, brother of p1
         p8 Marty / Baker, ?, spouse of p7""",
         more={"p1": {"died": "July 7, 2019", "died_place": "Toledo, Ohio", "age": 66}},
         links="Beth = Tom; Beth: Jane; Carl = Jane; Dana = Rita; James = Marty; James ~ Jane; "
               "Rita: Jane",
         facts={"Jane": ["BIRT BET 1952 AND 1953", "DEAT 7 JUL 2019 in Toledo, Ohio, USA"]},
         slips={"the partner by her surname": """
                p4 Tom / Miller, m, husband of p3"""}),
    Text("pallbearers, one of them a grandson", """
Rose Baker, 88, died April 2, 1996, in Lima, Ohio. Her son Tom Baker survives her, with her grandson Jim Baker.
Pallbearers were Mike Baker, Steve Lenhart and her grandson Jim. Interment was in Greenlawn Cemetery, Lima.""",
         people="""
         p1 Rose / Baker, f dead
         p2 Tom / Baker, m, son of p1
         p3 Jim / Baker, m, grandson of p1""",
         more={"p1": {"died": "April 2, 1996", "died_place": "Lima, Ohio", "age": 88,
                      "buried_place": "Greenlawn Cemetery, Lima, Ohio"}},
         links="Tom: Rose",
         facts={"Rose": ["BIRT BET 1907 AND 1908", "DEAT 2 APR 1996 in Lima, Ohio, USA",
                         "BURI in Greenlawn Cemetery, Lima, Ohio, USA"]},
         slips={"the pallbearers as sons": """
                p4 Mike / Baker, m, son of p1
                p5 Steve / Lenhart, m, son-in-law of p1"""}),
    Text("a pepere of a French-Canadian family", """
Lucien Girard, 90, of Fall River, Massachusetts, died on November 30, 1999. Beloved husband of the late Yvette (Morin)
Girard. Cherished pépère of Denise and Andre. Father of Claire Girard. Brother of the late Armand Girard.""",
         people="""
         p1 Lucien / Girard, m dead
         p2 Yvette / Girard (Morin), f dead, wife of p1
         p3 Denise /, f, granddaughter of p1
         p4 Andre /, m, grandson of p1
         p5 Claire / Girard, f, daughter of p1
         p6 Armand / Girard, m dead, brother of p1""",
         more={"p1": {"died": "November 30, 1999", "age": 90, "lived_in": "Fall River, Massachusetts"}},
         links="Armand ~ Lucien; Claire: Lucien; Lucien = Yvette",
         facts={"Lucien": ["BIRT BET 1908 AND 1909", "DEAT 30 NOV 1999"],
                "Yvette": ["DEAT BEF 30 NOV 1999"],
                "Armand": ["DEAT BEF 30 NOV 1999"]}),
    Text("a notice that never names whom it is about", """
Beloved wife of Albert Baker, predeceased 1979. Loving mother of Gerry Baker and Cheryl Miller. Sister of Rose.""",
         people="""
         p1 /, f dead, wife of p2 & mother of p3 & mother of p4
         p2 Albert / Baker, m dead, husband of p1
         p3 Gerry / Baker, m, son of p1
         p4 Cheryl / Miller, f, daughter of p1
         p5 Rose /, f unsaid, sister of p1""",
         more={"p2": {"died": "1979"}},
         links="? = Albert; ? ~ Rose; Cheryl: ?; Gerry: ?",
         names=["Baker", "Cheryl Miller (born Baker)"],
         facts={"?": ["DEAT"],
                "Albert": ["DEAT 1979"]}),
    Text("an engagement, which is no marriage yet", """
Mr. and Mrs. George Hale of Akron, Ohio, announce the engagement of their daughter, Nancy Ann, to Philip Romano, son of
Mrs. Clara Romano. A June 1968 wedding is planned.""", kind="engagement announcement",
         people="""
         p1 Nancy Ann / Hale, f
         p2 George / Hale, m, father of p1
         p3 Philip / Romano, m, fiance of p1
         p4 Clara / Romano, f, mother of p3""",
         more={"p2": {"lived_in": "Akron, Ohio"}},
         links="Nancy = Philip; Nancy: George; Philip: Clara"),
    Text("a page of a family Bible", """
William Lind and Martha Klein were married June 3, 1889. Their children: Erik, born 1890; Lars, born 1892, died 1893;
Olga, born August 9, 1895.""", kind="family record",
         people="""
         p1 William / Lind, m unsaid
         p2 Martha / Lind (Klein), f unsaid, wife of p1
         p3 Erik / Lind, m unsaid, son of p1 & son of p2
         p4 Lars / Lind, m dead, son of p1 & son of p2
         p5 Olga / Lind, f unsaid, daughter of p1 & daughter of p2""",
         more={"p3": {"born": "1890"}, "p4": {"born": "1892", "died": "1893"}, "p5": {"born": "August 9, 1895"}},
         marriages=[("p1", "p2", {"date": "June 3, 1889"})],
         links="Erik: Martha, William; Lars: Martha, William; Martha = William; Olga: Martha, William",
         facts={"Erik": ["BIRT 1890"],
                "Lars": ["BIRT 1892", "DEAT 1893"],
                "Olga": ["BIRT 9 AUG 1895"]},
         wed=["William and Martha 3 JUN 1889"],
         slips={"the children as the father's alone": """
                p3 Erik / Lind, m unsaid, son of p1
                p5 Olga / Lind, f unsaid, daughter of p1"""}),
    Text("a surname all in small letters", """
henry bakker died may 9 2016 in lima ohio. he leaves his wife ruth and sons peter bakker and john bakker""",
         people="""
         p1 Henry / Bakker, m dead
         p2 Ruth / Bakker, f, wife of p1
         p3 Peter / Bakker, m, son of p1
         p4 John / Bakker, m, son of p1""",
         more={"p1": {"died": "May 9, 2016", "died_place": "Lima, Ohio"}},
         links="Henry = Ruth; John: Henry; Peter: Henry",
         facts={"Henry": ["DEAT 9 MAY 2016 in Lima, Ohio, USA"]},
         slips={"the surname as it is usually spelled": """
                p1 Henry / Baker, m dead
                p2 Ruth / Baker, f, wife of p1
                p3 Peter / Baker, m, son of p1
                p4 John / Baker, m, son of p1"""}),
    Text("work, the service, and what he only enjoyed", """
James Miller, 79, of Marion, Ohio, died June 15, 2011. He graduated from Marion High School in 1950 and served in the
US Army. He worked as a mail carrier for 31 years, retiring from the Post Office in 1994. He enjoyed fishing, and
coached Little League. He moved to Marion from Lima in 1955. Surviving are his wife, Kim, and a son, Jake.""",
         people="""
         p1 James / Miller, m dead
         p2 Kim / Miller, f, wife of p1
         p3 Jake / Miller, m, son of p1""",
         more={"p1": {"died": "June 15, 2011", "age": 79, "lived_in": "Marion, Ohio", "events": [
             {"kind": "graduated", "what": "Marion High School", "date": "1950"},
             {"kind": "military service", "what": "US Army"},
             {"kind": "worked as", "what": "mail carrier for 31 years"},
             {"kind": "retired", "what": "the Post Office", "date": "1994"},
             {"kind": "moved", "what": "from Lima", "place": "Marion, Ohio", "date": "1955"}]}},
         links="Jake: James; James = Kim",
         facts={"James": ["BIRT BET 1931 AND 1932", "DEAT 15 JUN 2011", "GRAD 1950 (Marion High School)",
                          "MILI (US Army)",
                          "OCCU (Mail carrier for 31 years)", "RETI 1994 (From the Post Office)",
                          "RESI 1955 in Marion, Ohio, USA (Moved from Lima)"]}),
    Text("in-laws, nieces and an uncle", """
Dorothy Klein, 70, of Dayton, Ohio, died August 8, 2008. Survivors include her daughter-in-law, Rita Klein; her
brother-in-law, Carl Klein; her nieces, Amy Jo Lind and Beth Lind; her nephew, Owen Lind; her uncle, Fred Hale; and her
mother-in-law, Edna Klein. Her husband, Mark, and her son, Steve, died before her.""",
         people="""
         p1 Dorothy / Klein, f dead
         p2 Rita / Klein, f, daughter-in-law of p1
         p3 Carl / Klein, m, brother-in-law of p1
         p4 Amy Jo / Lind, f, niece of p1
         p5 Beth / Lind, f, niece of p1
         p6 Owen / Lind, m, nephew of p1
         p7 Fred / Hale, m, uncle of p1
         p8 Edna / Klein, f, mother-in-law of p1
         p9 Mark / Klein, m dead, husband of p1
         p10 Steve / Klein, m dead, son of p1""",
         more={"p1": {"died": "August 8, 2008", "age": 70, "lived_in": "Dayton, Ohio"}},
         links="Dorothy = Mark; Rita = Steve; Steve: Dorothy",
         facts={"Dorothy": ["BIRT BET 1937 AND 1938", "DEAT 8 AUG 2008"],
                "Mark": ["DEAT BEF 8 AUG 2008"],
                "Steve": ["DEAT BEF 8 AUG 2008"]},
         slips={"a middle name as a niece": """
                p4 Amy / Lind, f, niece of p1
                p4b Jo / Lind, f, niece of p1"""}),
    Text("parents named as whose daughter she was", """
Clara May Foster, daughter of William and Martha, was born in 1880 in Marion, Ohio. Her brother was George Foster. Her
sister Julia Marsh lived in Lima.""", kind="notes",
         people="""
         p1 Clara May / Foster, f unsaid
         p2 William / Foster, m unsaid, father of p1
         p3 Martha / Foster, f unsaid, mother of p1
         p4 George / Foster, m unsaid, brother of p1
         p5 Julia / Marsh, f unsaid, sister of p1""",
         more={"p1": {"born": "1880", "born_place": "Marion, Ohio"}},
         links="Clara ~ George; Clara ~ Julia; Clara: Martha, William; Martha = William",
         names=["Julia Marsh (born Foster)"],
         facts={"Clara": ["BIRT 1880 in Marion, Ohio, USA"]},
         slips={"her mother left out of her relatives": """
                p3 Martha / Foster, f unsaid""",
                "the sister's surname as a husband": """
                p6 Marsh /, m unsaid, husband of p5"""}),
    Text("a mother and a daughter of one name", """
Mary Hale, 90, died February 2, 2002, at home in Lima, Ohio. Her daughter Mary Klein and her granddaughter Rose Klein
cared for her. Her sons, Paul and John Hale, died before her. Cremation will follow the service.""",
         people="""
         p1 Mary / Hale, f dead
         p2 Mary / Klein, f, daughter of p1
         p3 Rose / Klein, f, granddaughter of p1
         p4 Paul / Hale, m dead, son of p1
         p5 John / Hale, m dead, son of p1""",
         more={"p1": {"died": "February 2, 2002", "died_place": "Lima, Ohio", "died_at": "home", "age": 90}},
         links="John: Mary Hale; Mary Klein: Mary Hale; Paul: Mary Hale",
         facts={"Mary Hale": ["BIRT BET 1911 AND 1912", "DEAT 2 FEB 2002 in Lima, Ohio, USA (At home)", "CREM"],
                "Paul": ["DEAT BEF 2 FEB 2002"],
                "John": ["DEAT BEF 2 FEB 2002"]},
         slips={"the granddaughter as the daughter's": """
                p3 Rose / Klein, f, granddaughter of p2"""}),
    Text("a letter, whose writer is not said to be family", """
Dear Ruth, Your cousin Peter was married to Olga Lind in Sicily on June 9, 1923. They had two sons, Erik and Lars. Lars
died in 1931. Uncle Frank sends his love.""", kind="letter",
         people="""
         p1 Ruth /, f unsaid
         p2 Peter /, m unsaid, cousin of p1
         p3 Olga / (Lind), f unsaid, wife of p2
         p4 Erik /, m unsaid, son of p2 & son of p3
         p5 Lars /, m dead, son of p2 & son of p3
         p6 Frank /, m unsaid, uncle of p1""",
         more={"p5": {"died": "1931"}},
         marriages=[("p2", "p3", {"date": "June 9, 1923", "place": "Sicily"})],
         links="Erik: Olga, Peter; Lars: Olga, Peter; Olga = Peter",
         facts={"Lars": ["DEAT 1931"]},
         wed=["Peter and Olga 9 JUN 1923 in Sicily"]),
    Text("two husbands, and a firm called Brothers", """
Helen Ortiz (nee Klein), 92, formerly of Marion, Ohio, died December 24, 2020, in Columbus, Ohio. She was preceded in
death by her first husband, John Hale, in 1961; her second husband, Luis Ortiz, in 1999; her daughter, Grace Hale; and
her brothers, Mark and Philip. Helen kept the books at Miller Brothers Garage, where her best friend Edna also worked.
She leaves a son, Daniel (Amy) Hale of Columbus; three grandchildren, Kate, Leo and Max; and many nieces and nephews.
In lieu of flowers, give to the Friends of the Marion Library.""",
         people="""
         p1 Helen / Ortiz (Klein), f dead
         p2 John / Hale, m dead, former husband of p1
         p3 Luis / Ortiz, m dead, husband of p1
         p4 Grace / Hale, f dead, daughter of p1
         p5 Mark /, m dead, brother of p1
         p6 Philip /, m dead, brother of p1
         p7 Daniel / Hale, m, son of p1
         p8 Amy / Hale, f, wife of p7
         p9 Kate /, ?, grandchild of p1
         p10 Leo /, ?, grandchild of p1
         p11 Max /, ?, grandchild of p1""",
         more={"p1": {"died": "December 24, 2020", "died_place": "Columbus, Ohio", "age": 92,
                      "events": [{"kind": "worked as", "what": "kept the books at Miller Brothers Garage"}]},
               "p2": {"died": "1961"}, "p3": {"died": "1999"}, "p7": {"lived_in": "Columbus, Ohio"}},
         links="Amy = Daniel; Daniel: Helen; Grace: Helen; Helen = Luis; Helen x John; Helen ~ Mark; "
               "Helen ~ Philip",
         names=["Mark Klein", "Philip Klein"],
         facts={"Helen": ["BIRT BET 1927 AND 1928", "DEAT 24 DEC 2020 in Columbus, Ohio, USA",
                          "OCCU (Kept the books at Miller Brothers Garage)"],
                "John": ["DEAT 1961"],
                "Luis": ["DEAT 1999"],
                "Grace": ["DEAT BEF 24 DEC 2020"],
                "Mark": ["DEAT BEF 24 DEC 2020"],
                "Philip": ["DEAT BEF 24 DEC 2020"],
                "Daniel": ["RESI 2020 in Columbus, Ohio, USA"]}),
    Text("a young child", """
Lily Grace Carter, 4, daughter of David and Susan (Baker) Carter of Lima, Ohio, died Saturday, July 4, 1964. Besides her
parents she leaves a brother, Mark; her maternal grandparents, Walter and Ruth Baker; her paternal grandmother, Clara
Carter; and several aunts and uncles. She was buried July 7 in Oak Hill Cemetery, Lakeview.""",
         people="""
         p1 Lily Grace / Carter, f dead
         p2 David / Carter, m, father of p1
         p3 Susan / Carter (Baker), f, mother of p1
         p4 Mark / Carter, m, brother of p1
         p5 Walter / Baker, m, grandfather of p1
         p6 Ruth / Baker, f, grandmother of p1
         p7 Clara / Carter, f, grandmother of p1""",
         more={"p1": {"died": "July 4, 1964", "age": 4, "buried": "July 7, 1964",
                      "buried_place": "Oak Hill Cemetery, Lakeview, Ohio"},
               "p2": {"lived_in": "Lima, Ohio"}, "p3": {"lived_in": "Lima, Ohio"}},
         links="David = Susan; Lily ~ Mark; Lily: David, Susan",
         facts={"Lily": ["BIRT BET 1959 AND 1960", "DEAT 4 JUL 1964",
                         "BURI 7 JUL 1964 in Oak Hill Cemetery, Lakeview, Ohio, USA"],
                "David": ["RESI 1964 in Lima, Ohio, USA"],
                "Susan": ["RESI 1964 in Lima, Ohio, USA"]},
         slips={"the grandparents as the mother's parents": """
                p5 Walter / Baker, m, father of p3
                p6 Ruth / Baker, f, mother of p3"""}),
    Text("children named with their husbands and wives in words", """
Joseph Hale, 85, of Ionia, Michigan, died September 1, 2012. He and Martha Klein were married in Ionia on October 10, 1950.
She survives, as do their children: Rita and her husband, Tom Lind; Steve and his wife, Beth; and Jim; along with five
grandchildren, among them Dana Lind, and Joseph's sister, Olga Romano of Detroit. A daughter, Alice, died in 1970.""",
         people="""
         p1 Joseph / Hale, m dead
         p2 Martha / Hale (Klein), f, wife of p1
         p3 Rita / Lind, f, daughter of p1
         p4 Tom / Lind, m, husband of p3
         p5 Steve / Hale, m, son of p1
         p6 Beth / Hale, f, wife of p5
         p7 Jim / Hale, m, son of p1
         p8 Dana / Lind, ?, grandchild of p1
         p9 Olga / Romano, f, sister of p1
         p10 Alice / Hale, f dead, daughter of p1""",
         more={"p1": {"died": "September 1, 2012", "age": 85, "lived_in": "Ionia, Michigan"},
               "p9": {"lived_in": "Detroit, Michigan"}, "p10": {"died": "1970"}},
         marriages=[("p1", "p2", {"date": "October 10, 1950", "place": "Ionia, Michigan"})],
         links="Alice: Joseph; Beth = Steve; Jim: Joseph, Martha; Joseph = Martha; Joseph ~ Olga; "
               "Rita = Tom; Rita: Joseph, Martha; Steve: Joseph, Martha",
         names=["Rita Lind (born Hale)", "Olga Romano (born Hale)"],
         facts={"Joseph": ["BIRT BET 1926 AND 1927", "DEAT 1 SEP 2012"],
                "Olga": ["RESI 2012 in Detroit, Michigan, USA"],
                "Alice": ["DEAT 1970"]},
         wed=["Joseph and Martha 10 OCT 1950 in Ionia, Michigan, USA"]),
    Text("cities of other states and countries", """
George Lind, 74, of Zanesville, Ohio, died November 11, 2001. Surviving are his sons, Erik of Pittsburgh and Lars of
Toronto; a daughter, Nora Hale of Dayton; and a brother, Olaf Lind of Norway. Private cremation was held.""",
         people="""
         p1 George / Lind, m dead
         p2 Erik / Lind, m, son of p1
         p3 Lars / Lind, m, son of p1
         p4 Nora / Hale, f, daughter of p1
         p5 Olaf / Lind, m, brother of p1""",
         more={"p1": {"died": "November 11, 2001", "age": 74, "lived_in": "Zanesville, Ohio", "cremated": True},
               "p2": {"lived_in": "Pittsburgh"}, "p3": {"lived_in": "Toronto"}, "p4": {"lived_in": "Dayton"},
               "p5": {"lived_in": "Norway"}},
         links="Erik: George; George ~ Olaf; Lars: George; Nora: George",
         names=["Nora Hale (born Lind)"],
         facts={"George": ["BIRT BET 1926 AND 1927", "DEAT 11 NOV 2001", "CREM"],
                "Erik": ["RESI 2001 in Pittsburgh, Pennsylvania, USA"],
                "Lars": ["RESI 2001 in Toronto"],
                "Nora": ["RESI 2001 in Dayton, Ohio, USA"],
                "Olaf": ["RESI 2001 in Norway"]}),
    Text("what someone remembers of the family", """
My grandmother Edna Klein was born in Bavaria around 1890 and came over with her sister Greta. She married Otto Baker, a
butcher, in 1912. They had two children, Walter and Rose. Walter's boys are Mark and Tom. Aunt Rose never married; she
taught school in Akron, Ohio, for forty years.""", kind="notes",
         people="""
         p1 Edna / Baker (Klein), f unsaid
         p2 Greta / Klein, f unsaid, sister of p1
         p3 Otto / Baker, m unsaid, husband of p1
         p4 Walter / Baker, m unsaid, son of p1 & son of p3
         p5 Rose / Baker, f unsaid, daughter of p1 & daughter of p3
         p6 Mark / Baker, m unsaid, son of p4
         p7 Tom / Baker, m unsaid, son of p4""",
         more={"p1": {"born": "around 1890", "born_place": "Bavaria"},
               "p3": {"events": [{"kind": "worked as", "what": "butcher"}]},
               "p5": {"events": [{"kind": "worked as", "what": "taught school for forty years",
                                  "place": "Akron, Ohio"}]}},
         marriages=[("p1", "p3", {"date": "1912"})],
         links="Edna = Otto; Edna ~ Greta; Mark: Walter; Rose: Edna, Otto; Tom: Walter; "
               "Walter: Edna, Otto",
         facts={"Edna": ["BIRT ABT 1890 in Bavaria"],
                "Otto": ["OCCU (Butcher)"],
                "Rose": ["OCCU in Akron, Ohio, USA (Taught school for forty years)"]},
         wed=["Edna and Otto 1912"]),
    Text("names and towns that begin like family words", """
Stephen Baker, 81, of Lima, Ohio, died May 2, 2014. Surviving are his wife, Joan; their children, Stephanie Klein of
Great Falls, Montana, Steven (Lisa) Baker of Grandview and Mark Baker; and a step-son, Eric Hale. Stephen, a devoted
husband and father, was cremated.""",
         people="""
         p1 Stephen / Baker, m dead
         p2 Joan / Baker, f, wife of p1
         p3 Stephanie / Klein, f, daughter of p1
         p4 Steven / Baker, m, son of p1
         p5 Lisa / Baker, f, wife of p4
         p6 Mark / Baker, m, son of p1
         p7 Eric / Hale, m, stepson of p1""",
         more={"p1": {"died": "May 2, 2014", "age": 81, "lived_in": "Lima, Ohio"},
               "p3": {"lived_in": "Great Falls, Montana"}, "p4": {"lived_in": "Grandview, Ohio"}},
         links="Joan = Stephen; Lisa = Steven; Mark: Joan, Stephen; Stephanie: Joan, Stephen; Steven: Joan, Stephen",
         names=["Stephanie Klein (born Baker)"],
         facts={"Stephen": ["BIRT BET 1932 AND 1933", "DEAT 2 MAY 2014", "CREM"],
                "Stephanie": ["RESI 2014 in Great Falls, Montana, USA"],
                "Steven": ["RESI 2014 in Grandview, Ohio, USA"]}),
    Text("a good friend to many, and his family after that", """
Walter "Bud" Hale, 77, of Marion, Ohio, died June 1, 2010. Bud was a good friend to many. Linda, his wife of 50 years,
survives him, with a son, Tom, and a sister, June Lind. Pallbearers will be Mark, Jim and Steve Hale, grandsons of the
deceased, and Al Baker.""",
         people="""
         p1 Walter "Bud" / Hale, m dead
         p2 Linda / Hale, f, wife of p1
         p3 Tom / Hale, m, son of p1
         p4 June / Lind, f, sister of p1
         p5 Mark / Hale, m, grandson of p1
         p6 Jim / Hale, m, grandson of p1
         p7 Steve / Hale, m, grandson of p1""",
         more={"p1": {"died": "June 1, 2010", "age": 77, "lived_in": "Marion, Ohio"}},
         marriages=[("p1", "p2", {"years": 50})],
         links="June ~ Walter; Linda = Walter; Tom: Walter",
         names=["June Lind (born Hale)"],
         facts={"Walter": ["BIRT BET 1932 AND 1933", "DEAT 1 JUN 2010"]},
         wed=["Walter and Linda ABT 1960 (50 years of marriage by June 1, 2010)"]),
    Text("who they were after each name", """
Helen Klein, 88, Lima, Ohio, died March 9, 2005. Survivors: Thomas Klein, son; Rose Hale, friend; Amy Klein,
granddaughter; Carl Lind, brother.""",
         people="""
         p1 Helen / Klein, f dead
         p2 Thomas / Klein, m, son of p1
         p3 Amy / Klein, f, granddaughter of p1
         p4 Carl / Lind, m, brother of p1""",
         more={"p1": {"died": "March 9, 2005", "age": 88, "lived_in": "Lima, Ohio"}},
         links="Carl ~ Helen; Thomas: Helen",
         facts={"Helen": ["BIRT BET 1916 AND 1917", "DEAT 9 MAR 2005"]}),
    Text("a companion, and family and friends", """
Dale Romano, 68, of Akron, Ohio, died August 1, 2018. He is survived by his longtime companion and best friend, Carol
Hale, and will be missed by his family and friends, above all Beth, Rick and Joe.""",
         people="""
         p1 Dale / Romano, m dead
         p2 Carol / Hale, f, partner of p1
         p3 Beth / Romano, f, daughter of p1
         p4 Rick / Romano, m, son of p1
         p5 Joe / Romano, m, brother of p1""",
         more={"p1": {"died": "August 1, 2018", "age": 68, "lived_in": "Akron, Ohio"}},
         links="Beth: Dale; Carol = Dale; Dale ~ Joe; Rick: Dale",
         facts={"Dale": ["BIRT BET 1949 AND 1950", "DEAT 1 AUG 2018"]}),
    Text("a town called as a country", """
Joyce Lind, 72, of Peru, Indiana, died July 5, 2013. She was born in Germany. She leaves two sons, Eric of Peru and Karl
of Mexico. Her brother, Otto Klein, who served in Lebanon and at Fort Knox, died before her.""",
         people="""
         p1 Joyce / Lind, f dead
         p2 Eric / Lind, m, son of p1
         p3 Karl / Lind, m, son of p1
         p4 Otto / Klein, m dead, brother of p1""",
         more={"p1": {"died": "July 5, 2013", "age": 72, "born_place": "Germany", "lived_in": "Peru, Indiana"},
               "p2": {"lived_in": "Peru"}, "p3": {"lived_in": "Mexico"},
               "p4": {"events": [{"kind": "military service", "what": "", "place": "Lebanon"},
                                 {"kind": "military service", "what": "", "place": "Fort Knox"}]}},
         links="Eric: Joyce; Joyce ~ Otto; Karl: Joyce",
         facts={"Joyce": ["BIRT BET 1940 AND 1941 in Germany", "DEAT 5 JUL 2013"],
                "Eric": ["RESI 2013 in Peru, Indiana, USA"],
                "Karl": ["RESI 2013 in Mexico"],
                "Otto": ["DEAT BEF 5 JUL 2013", "MILI in Lebanon", "MILI in Fort Knox"]}),
    Text("parents who are not a couple any more", """
Amber Klein, 22, of Lima, Ohio, died June 3, 2010. She is survived by her mother, Tina (Greg) Baker; her father, Steve
Klein; her fiancé and best friend, Josh Lind; a daughter, Lexi; and a half brother, Austin Baker.""",
         people="""
         p1 Amber / Klein, f dead
         p2 Tina / Baker, f, mother of p1
         p3 Greg / Baker, m, stepfather of p1 & husband of p2
         p4 Steve / Klein, m, father of p1
         p5 Josh / Lind, m, fiance of p1
         p6 Lexi /, f, daughter of p1
         p7 Austin / Baker, m, half-brother of p1""",
         more={"p1": {"died": "June 3, 2010", "age": 22, "lived_in": "Lima, Ohio"}},
         links="Amber = Josh; Amber: Steve, Tina; Greg = Tina; Lexi: Amber",
         names=["Lexi Klein"],
         facts={"Amber": ["BIRT BET 1987 AND 1988", "DEAT 3 JUN 2010"]}),
    Text("widowed twice, with children of the first", """
Irene Hale, 87, of Oberlin, Ohio, died January 15, 2016. In 1949 she married Ralph Miller, who died in 1972. In 1980
she married Homer Hale, who died in 2001. Surviving are her children, Gary Miller, Rod Miller and Vicki (Rex) Carter.""",
         people="""
         p1 Irene / Hale, f dead
         p2 Ralph / Miller, m dead, former husband of p1
         p3 Homer / Hale, m dead, husband of p1
         p4 Gary / Miller, m, son of p1
         p5 Rod / Miller, m, son of p1
         p6 Vicki / Carter, f, daughter of p1
         p7 Rex / Carter, m, husband of p6""",
         more={"p1": {"died": "January 15, 2016", "age": 87, "lived_in": "Oberlin, Ohio"}, "p2": {"died": "1972"},
               "p3": {"died": "2001"}},
         marriages=[("p1", "p2", {"date": "1949"}), ("p1", "p3", {"date": "1980"})],
         links="Gary: Irene; Homer = Irene; Irene x Ralph; Rex = Vicki; Rod: Irene; Vicki: Irene",
         facts={"Irene": ["BIRT BET 1928 AND 1929", "DEAT 15 JAN 2016"],
                "Ralph": ["DEAT 1972"],
                "Homer": ["DEAT 2001"]},
         wed=["Irene and Ralph 1949", "Irene and Homer 1980"]),
    Text("a family called Friend", """
Rosemary Friend, 80, of Marion, Ohio, died March 1, 2012. Surviving are her sons, David Friend and Brian Friend; a
brother, Ted Usher; and friends Wanda and Joy.""",
         people="""
         p1 Rosemary / Friend (Usher), f dead
         p2 David / Friend, m, son of p1
         p3 Brian / Friend, m, son of p1
         p4 Ted / Usher, m, brother of p1""",
         more={"p1": {"died": "March 1, 2012", "age": 80, "lived_in": "Marion, Ohio"}},
         links="Brian: Rosemary; David: Rosemary; Rosemary ~ Ted",
         facts={"Rosemary": ["BIRT BET 1931 AND 1932", "DEAT 1 MAR 2012"]},
         slips={"the friends as sisters": """
                p5 Wanda /, f, sister of p1
                p6 Joy /, f, sister of p1"""}),
]
