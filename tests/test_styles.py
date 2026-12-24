"""The stylesheets and the pages' markup, as far as they can be checked without a browser: what a stylesheet says for
phones, that one stylesheet doesn't take over a class of another's, and that attributes are spelled as browsers know them."""
import re
from pathlib import Path

import lineagebox

WEB = Path(lineagebox.__file__).parent / "web"


def rules(name: str) -> list[tuple[str, str, dict[str, str]]]:
    """A stylesheet's rules in its order, each selector of a list by itself: the @media it is in ("" for none), the
    selector, and what it sets."""
    css = re.sub(r"/\*.*?\*/", "", (WEB / "static" / name).read_text("utf-8"), flags=re.S)
    found, media = [], ""
    for start, body, end in re.findall(r"([^{};]+)\{(?:([^{}]*)\})?|(\})", css):
        start = " ".join(start.split())
        if end:
            media = ""
        elif start.startswith("@"):
            media = start if not body else media
        else:
            sets = dict(re.findall(r"([\w-]+)\s*:\s*([^;]+)", body))
            found += [(media, selector.strip(), sets) for selector in re.split(r",(?![^(]*\))", start)]
    return found


def says(name: str, selector: str, media: str = "") -> dict[str, str]:
    """What a stylesheet's rules for exactly this selector set, in every @media that has these words."""
    return {k: v.strip() for m, s, sets in rules(name) if s == selector and (media in m if media else not m)
            for k, v in sets.items()}


def test_a_book_has_its_own_portraits():
    """The person page's round .portrait (app.css, on every page) is a fixed height and a grid: a book, which cuts a
    square around the face, says both itself, and outweighs span.portrait."""
    person = says("app.css", ".portrait") | says("app.css", "span.portrait")
    layout = {"display", "width", "height", "border-radius", "background", "flex"}
    assert person.keys() & layout and person.keys() & layout <= says("book.css", ".book .portrait").keys()


def contrast(a: str, b: str) -> float:
    """How far apart two colors are to read, as WCAG works it out: small words need 4.5."""
    def light(color):
        color = color if len(color) == 7 else "#" + "".join(c * 2 for c in color[1:])
        parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in parts)
        return .2126 * r + .7152 * g + .0722 * b
    high, low = sorted((light(a), light(b)), reverse=True)
    return (high + .05) / (low + .05)


def test_words_can_be_read_in_every_theme():
    """The words on each color, in the light theme and in both of the dark one's blocks, which say the same."""
    themes = [says("app.css", ":root"), says("app.css", ':root:not([data-theme="light"])', "prefers-color-scheme: dark"),
              says("app.css", ':root[data-theme="dark"]')]
    assert themes[1] == themes[2]
    for theme in themes:
        for words, on in [("text", "bg"), ("text", "tile"), ("muted", "bg"), ("muted", "surface"), ("muted", "tile"),
                          ("accent", "bg"), ("accent", "surface"), ("on-accent", "accent"), ("danger", "bg"),
                          ("danger", "surface"), ("on-danger", "danger")]:
            assert contrast(theme[f"--{words}"], theme[f"--{on}"]) >= 4.5, (words, on, theme["color-scheme"])


def test_a_link_among_words_is_underlined():
    """Its color is as dark as the gray words around it, so to someone who doesn't see colors well nothing else marked
    it. Said with one tag's weight, so that menus, cards and buttons, which have rules of their own, stay as they are."""
    css = (WEB / "static" / "app.css").read_text("utf-8")
    [(among, link)] = re.findall(r"\n:where\((p:not[^{}]+)\) :is\(a, button\):where\(([^{}]+)\) "
                                 r"{ text-decoration: underline;", css)
    assert {"dd", ".hint", ".meta", ".note"} <= {part.strip() for part in among.split(",")}
    assert "a:not([class]" in link and ".link" in link
    assert says("app.css", "a", "print")["text-decoration"] == "none"


def test_a_choice_that_is_on_keeps_its_words_readable():
    """A chip that is on and is where one is (aria-current, "Direct line only") gets the tinted chip's words with its
    background, not the accent chip's near-white ones."""
    on = says("app.css", ".search-chip.on")
    assert "color-mix" in on["background"] and on["color"] == "var(--text)"
    order = [selector for _, selector, _ in rules("app.css")]
    assert order.index(".search-chip.on") > order.index(".search-chip[aria-current]")


def test_the_tick_photos_bar_leaves_a_phone_its_photos():
    """On a phone, and in a short window, what can be done with the ticked photos is put away until it is asked for."""
    phone = "(max-width: 760px), (max-height: 500px)"
    assert says("app.css", ".bulk-tools") == {"display": "contents"}  # a wide page: all of it in the bar
    assert says("app.css", ".bulk-more") == {"display": "none"}
    assert says("app.css", ".bulk-tools", phone)["display"] == "none"
    assert says("app.css", ".bulk-more", phone)["display"] != "none"
    assert says("app.css", ".tools-open .bulk-tools", phone)["display"] == "flex"
    # it opens upwards: where few photos leave the bar high on the screen, its first boxes would be past the page's top
    assert says("app.css", ":has(+ .select-bar.tools-open)", phone) == {"margin-bottom": "100dvh"}


def test_a_search_can_be_read_as_it_is_typed_on_a_phone():
    """The buttons beside it leave the box at the top a few letters' room: it lies over the bar while it is used."""
    using = says("app.css", ".top .search:focus-within", "(max-width: 760px)")
    assert using["position"] == "absolute" and using["inset"] == "0"


def test_keys_are_not_told_to_a_phone():
    """A keyboard hint is hidden where nothing hovers, also one written as a hint in the line (.hint.inline)."""
    assert says("app.css", ".hint.kbd-hint", "(hover: none)") == {"display": "none"}
    order = [selector for _, selector, _ in rules("app.css")]
    assert order.index(".hint.kbd-hint") > order.index(".hint.inline")


def test_no_page_is_wider_than_a_phone():
    """What was wider than a small screen made the whole page slide sideways: tabs in one row, a list's first column as
    wide as its longest words, a folder's path or an address that has nowhere to break."""
    assert says("app.css", ".tree-mode")["flex-wrap"] == "wrap"
    assert says("app.css", "code")["overflow-wrap"] == says("app.css", ".crumbs > *")["overflow-wrap"] == "anywhere"
    assert says("app.css", ":where(label, fieldset)")["min-width"] == "0"
    assert says("app.css", ".story-form")["grid-template-columns"] == "minmax(0, 1fr)"  # a list of people's long names
    lists = [says("app.css", "dl.legend"), says("book.css", ".book-family")]
    assert all(found["grid-template-columns"].startswith("minmax(0, max-content)") for found in lists)


def test_what_is_tapped_is_big_enough_for_a_finger():
    """On a touch screen: the boxes to type in are as tall as the buttons beside them, in letters an iPhone doesn't zoom
    in on, whatever a form's own rule says; and what stays small to look at takes the tap in the 44 px around it."""
    box = ("input:not([type=checkbox]):not([type=radio]):not([type=file]):not([type=range])"
           ":not([type=color], .naming-name *)")  # Name faces' own box is bigger, and stays so
    assert int(says("app.css", ".naming-name input")["min-height"].removesuffix("px")) >= 44
    touch = says("app.css", box, "pointer: coarse")
    assert (touch["min-height"], touch["font-size"]) == ("44px", "max(1rem, 16px)")
    assert says("app.css", "button.x", "pointer: coarse")["min-width"] == "44px"
    around = [selector for media, selector, sets in rules("app.css")
              if "pointer: coarse" in media and sets.get("inset") == "min(0px, (100% - 44px) / 2)"]
    assert len(around) == 1 and all(link in around[0] for link in ("button.link", ".crumbs a", ".face-who a", "a.tag"))


def test_what_is_jumped_to_is_clear_of_the_bars():
    """The top bar and the bar at the foot stay in view: the page keeps their heights free of what Tab or a # goes to,
    once (no part of a page adds the top bar's height again)."""
    assert {"--header-h", "--bar-h"} <= set(re.findall(r"--[\w-]+", says("app.css", "html")["scroll-padding"]))
    assert not [s for _, s, sets in rules("app.css") if "--header-h" in sets.get("scroll-margin-top", "")]


ARIA = {"activedescendant", "autocomplete", "busy", "checked", "controls", "current", "describedby", "disabled",
        "expanded", "haspopup", "hidden", "invalid", "label", "labelledby", "live", "modal", "orientation", "pressed",
        "roledescription", "selected", "valuemax", "valuemin", "valuenow", "valuetext"}


def test_attributes_for_screen_readers_are_spelled_as_browsers_know_them():
    """Two l's in labelledby, though the text is in American English: Firefox reads no name from another spelling."""
    pages = [f for part in ("web", "setup") for f in sorted((WEB.parent / part).rglob("*")) if f.suffix in (".html", ".js")]
    assert len(pages) > 50
    assert not [f"{f.name}: aria-{word}" for f in pages
                for word in re.findall(r"\baria-([a-z]+)", f.read_text("utf-8")) if word not in ARIA]


def test_a_page_s_class_is_not_text_to_translate():
    """The stylesheet and the scripts know a page by its class (viewer-page): a translation of it would undo its layout."""
    classes = [c for f in sorted((WEB / "templates").rglob("*.html"))
               for c in re.findall(r"\{% block body_class %\}(.*?)\{% endblock %\}", f.read_text("utf-8")) if c]
    assert "viewer-page" in classes and all(re.fullmatch(r"[a-z-]+", c) for c in classes)
