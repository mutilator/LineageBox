// The Map page (map.html): photos and family events on OpenStreetMap, by years. #map carries what the server knows:
// data-tiles and data-attribution (the [map] config), data-admin (folders and places are the admins' to fix) and
// data-lookup (a place may be looked up again on OpenStreetMap: Settings → Map).
// With ?place=image:<id> (or folder:<id>, for an admin) it also puts that photo or folder on the map by hand, and with
// start:<id> or end:<id> where an album's journey started or ended: see placing() below.
document.addEventListener("DOMContentLoaded", () => {
  const box = document.getElementById("map");
  if (!box || !window.L) return;
  const admin = "admin" in box.dataset;
  const map = L.map("map", { worldCopyJump: true }).setView([35, -40], 2);
  // OpenStreetMap refuses tiles asked for without a Referer (osm.wiki/Blocked), and the site's pages send none to
  // other sites (Referrer-Policy: same-origin, app.py): the tiles are told this site's address, never the page's
  L.tileLayer(box.dataset.tiles, {
    maxZoom: 18, referrerPolicy: "strict-origin-when-cross-origin", attribution: credit(box.dataset.attribution),
  }).addTo(map);
  // what the map shows, each in its own layer that the legend ticks on and off (remembered in this browser)
  const kinds = {
    placed: { label: t("Placed by hand"), color: "#b35c00" },
    gps: { label: t("Photos with GPS"), color: "#2f62c9" },
    confirmed: { label: t("Placed by folder name, confirmed"), color: "#1f7a3f" },
    folder: { label: t("Placed by folder name, not checked yet"), color: "#7a3fb8" },
    events: { label: t("Family events"), color: "#b42318" },
    journeys: { label: t("Journeys"), color: "#0e7490" },
  };
  const layers = Object.fromEntries(Object.keys(kinds).map((k) => [k, L.layerGroup()]));
  let hidden = new Set();
  try { hidden = new Set(JSON.parse(localStorage.getItem("lineagebox-map-hidden") || "[]")); } catch {}
  for (const [k, l] of Object.entries(layers)) if (!hidden.has(k)) l.addTo(map);
  // open at the map's top right, but on a phone folded to a Layers button (Leaflet's own: a tap opens it, a tap on the
  // map folds it again), where it covered half the map. Leaflet's picture for the button isn't shipped: it says Layers.
  const legend = L.control.layers(null, Object.fromEntries(Object.entries(kinds).map(([k, v]) =>
    [`<i class="swatch ${k}"></i>${attrText(v.label)}`, layers[k]])),
    { collapsed: matchMedia("(max-width: 760px)").matches }).addTo(map);
  const opener = legend.getContainer().querySelector(".leaflet-control-layers-toggle");
  if (opener) opener.textContent = opener.title = t("Layers");
  map.on("overlayadd overlayremove", (e) => {
    const k = Object.keys(layers).find((key) => layers[key] === e.layer);
    if (e.type === "overlayadd") hidden.delete(k); else hidden.add(k);
    try { localStorage.setItem("lineagebox-map-hidden", JSON.stringify([...hidden])); } catch {}
  });
  // The years shown are those between the slider's two ends (#year-from and #year-to), whichever way round they are:
  // either may be dragged past the other. current: [first, last] of the years asked for, or null for every year;
  // shown: of those on the map, which stay there when what was asked for can't be loaded.
  const from = document.getElementById("year-from"), to = document.getElementById("year-to");
  const range = document.getElementById("year-range"), label = document.getElementById("year-label");
  const note = document.getElementById("map-note"), bars = document.getElementById("years");
  let years = [], current = null, shown = null, fitted = false, journeysDrawn = false;
  const picked = () => [Math.min(from.value, to.value), Math.max(from.value, to.value)].map(Number);
  const wanted = () => {  // what the slider says to show: null when it takes in every year
    const [first, last] = picked();
    return first <= Number(from.min) && last >= Number(from.max) ? null : [first, last];
  };
  // the stretch between the two ends is colored (CSS, .year-range), the label says which years, and their bars are
  // marked
  function painted() {
    const [first, last] = picked(), low = Number(from.min), span = Math.max(1, Number(from.max) - low);
    range.style.setProperty("--first", (first - low) / span);
    range.style.setProperty("--last", (last - low) / span);
    const all = !wanted();
    label.textContent = all ? t("All years") : first === last ? String(first) : `${first}–${last}`;
    bars.classList.toggle("picked", !all);
    bars.querySelectorAll("button").forEach((b) => {
      const y = Number(b.dataset.year);
      b.classList.toggle("on", !all && y >= first && y <= last);
    });
  }

  const el = (tag, props = {}, ...children) => {
    const e = Object.assign(document.createElement(tag), props);
    e.append(...children);
    return e;
  };

  function placePopup(p) {
    const popup = el("div", { className: "map-popup" }, el("b", { textContent: p.name }),
                     el("div", { className: "hint", textContent: tn("{n} photo", "{n} photos", p.count) }));
    const thumbs = el("div", { className: "thumbs" });
    for (const ph of p.photos) {
      thumbs.append(el("a", { href: `/image/${ph.id}` },
                       el("img", { src: `/t/${ph.sha}`, alt: t("A photo at {place}", { place: p.name }), loading: "lazy" })));
    }
    popup.append(thumbs);
    if (p.folder && admin && p.kind === "placed") {  // a folder placed by hand
      popup.append(el("a", { href: `/folder/${p.folder}`, textContent: t("Open the folder") }), " · ",
                   el("a", { href: `/map?place=folder:${p.folder}`, textContent: t("Move it") }));
    } else if (p.folder && admin) {
      popup.append(el("a", { href: `/folder/${p.folder}`, textContent: t("Open the folder") }));
      // the place read from the folder names is where the map shows it: confirmed, or taken back
      const right = p.kind === "confirmed";
      const check = el("p", { className: "confirm" }, right ? t("Confirmed as the right place.") + " " : "");
      const button = el("button", { type: "button", className: right ? "quiet" : "primary",
                                    textContent: right ? t("Undo") : t("Right place") });
      button.onclick = () => confirmPlace(p.name, !right);
      check.append(button);
      popup.append(check);
      const input = el("input", { placeholder: t("look it up as…"), value: p.name });
      const relook = el("button", { type: "button", textContent: t("Look up") });
      const remove = el("button", { type: "button", className: "quiet", textContent: t("Not a place") });
      relook.onclick = () => fix(p.name, input.value);
      remove.onclick = () => fix(p.name, "");
      popup.append(el("details", {}, el("summary", { textContent: t("Wrong place?") }),
                      ...("lookup" in box.dataset ? [input, relook] : []), remove));
    }
    return popup;
  }

  // A journey (journeys.py): an album whose photos were taken in two or more places, drawn in the order the family
  // traveled, with an arrow on each leg. Its line and its stops open the album's own journey page.
  function journeyPopup(j) {
    const popup = el("div", { className: "map-popup" }, el("b", { textContent: j.name }));
    const parts = [tn("{n} stop", "{n} stops", j.stops.length)];
    if (j.km) parts.push(t("{n} km", { n: num(j.km) }));
    if (j.days) parts.push(tn("{n} day", "{n} days", j.days));
    popup.append(el("div", { className: "hint", textContent: parts.join(" · ") }),
                 el("div", { className: "hint", textContent: j.stops.map((s) => s.name).join(" → ") }),
                 el("a", { href: `/album/${j.album_id}/journey`, textContent: t("See the journey") }));
    return popup;
  }

  const DRAWING = 900, AT_A_STOP = 220;  // ms: drawing one leg, and the wait at the place it reaches

  function journeyStop(at) {
    return L.circleMarker(at, { radius: 4, color: kinds.journeys.color, weight: 2, fillOpacity: 0.9,
                                interactive: false });
  }

  function journeyArrow(points) {  // which way the leg went, in the middle of its arc
    const at = Math.floor(points.length / 2);
    return L.marker(points[at], {
      interactive: false, keyboard: false,
      icon: L.divIcon({ className: "map-journey-arrow", iconSize: [16, 16], iconAnchor: [8, 8],
                        html: `<span style="display:block;rotate:${arcTurn(points, at)}deg">➤</span>` }),
    });
  }

  // A journey is drawn as travel maps do it: the first place, then a dashed arc bowing out to the next, a place
  // again, and so on. Every journey on the map draws at the same time, once, when the page opens; after that (a
  // year picked, a layer ticked again) they are simply there, as they are for anyone who asked for less movement.
  // One over the Pacific runs on past the edge of the world (wayRound), while the photos' circles are in the world
  // itself: it is drawn a second time, moved a world over, so that it comes in from the other edge to its other stops.
  function drawJourney(j, drawing) {
    const at = wayRound(j.stops);
    const worlds = [...new Set(at.map((p, i) => Math.round((p[1] - j.stops[i].lon) / 360)))];
    const drawn = worlds.flatMap((n, i) => drawWay(j, at.map(([lat, lng]) => [lat, lng - 360 * n]), drawing, i === 0));
    return drawn.filter((p) => Math.abs(p[1]) <= 180);
  }

  function drawWay(j, at, drawing, first) {
    const arcs = at.slice(1).map((b, i) => arcThrough(map, at[i], b));
    const line = L.polyline([], { color: kinds.journeys.color, weight: 3, opacity: 0.9, dashArray: "7 8",
                                  lineCap: "round" })
      .bindPopup(() => journeyPopup(j), { maxWidth: 280 }).addTo(layers.journeys);
    if (first) reachable(line, tn("{name}: {n} stop", "{name}: {n} stops", j.stops.length, { name: j.name }));
    journeyStop(at[0]).addTo(layers.journeys);
    if (!drawing) {
      line.setLatLngs(arcs.flat());
      arcs.forEach((points, i) => {
        journeyArrow(points).addTo(layers.journeys);
        journeyStop(at[i + 1]).addTo(layers.journeys);
      });
      return arcs.flat();
    }
    let done = [];
    const walk = (leg) => {
      const points = arcs[leg];
      const from = performance.now();
      const frame = (now) => {
        if (!layers.journeys.hasLayer(line)) return;  // the year changed under it, or the layer was ticked off
        const part = Math.min(1, (now - from) / DRAWING);
        line.setLatLngs(done.concat(points.slice(0, Math.max(2, Math.round(points.length * part)))));
        if (part < 1) { requestAnimationFrame(frame); return; }
        done = done.concat(points);
        journeyArrow(points).addTo(layers.journeys);
        journeyStop(at[leg + 1]).addTo(layers.journeys);
        if (leg + 1 < arcs.length) setTimeout(() => walk(leg + 1), AT_A_STOP);
      };
      requestAnimationFrame(frame);
    };
    walk(0);
    return arcs.flat();  // where they go, so the map can fit them all in before the drawing starts
  }

  function eventsPopup(place, list) {
    const popup = el("div", { className: "map-popup" }, el("b", { textContent: place }));
    const ul = el("ul");
    for (const e of list) {
      ul.append(el("li", {}, el("a", { href: `/person/${e.person}#events`, textContent: e.who }),
                   ` ${e.label}${e.date ? " " + e.date : ""}`));
    }
    popup.append(ul);
    return popup;
  }

  // The circles can be reached with Tab, as buttons, and opened with Enter or Space as a click opens them; the popup
  // then has the focus, and closing it (Esc, its ×) gives the focus back to the circle.
  function reachable(marker, label) {
    let byKey = false;
    const ready = () => {
      const path = marker.getElement?.();
      if (!path || path.dataset.reachable) return;
      path.dataset.reachable = "";
      path.setAttribute("tabindex", "0");
      path.setAttribute("role", "button");
      path.setAttribute("aria-label", label);
      path.addEventListener("keydown", (e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        e.preventDefault();
        byKey = true;
        marker.openPopup();
        marker.getPopup()?.getElement()?.querySelector("a, button, input, summary")?.focus();
      });
    };
    marker.on("add", ready);
    ready();
    marker.on("popupclose", () => {
      if (byKey) marker.getElement?.()?.focus();
      byKey = false;
    });
    return marker;
  }

  async function change(url, body) {
    try {
      await post(url, body);
    } catch (err) {
      notice(err.message || t("That didn't work."), { error: true });
      return;
    }
    map.closePopup();
    show(current);
  }
  const fix = (name, query) => change("/api/places/fix", { name, query });
  const confirmPlace = (name, right) => change("/api/places/confirm", { name, right });

  // A bar picks its year alone; shift-click another bar and the years from the first to it are shown together.
  let anchor = null;
  function drawYears() {
    const peak = Math.max(1, ...years.map((y) => y.dated + y.undated));
    bars.replaceChildren(...years.map((y) => {
      const b = el("button", { type: "button", title: t("{year}: {dated} dated, {undated} by file time only", y) },
                   el("i", { className: "dated" }), el("i", { className: "undated" }));
      b.children[0].style.height = `${(100 * y.dated) / peak}%`;
      b.children[1].style.height = `${(100 * y.undated) / peak}%`;
      b.dataset.year = y.year;
      b.onclick = (e) => {
        if (e.shiftKey && anchor != null) {
          show([Math.min(anchor, y.year), Math.max(anchor, y.year)]);
        } else {
          anchor = y.year;
          show([y.year, y.year]);
        }
      };
      return b;
    }));
    if (years.length) {
      for (const end of [from, to]) {
        end.min = years[0].year;
        end.max = years[years.length - 1].year;
      }
    }
  }

  // the slider's ends put at the years on the map
  function pointed(span) {
    if (!span) [from.value, to.value] = [from.min, from.max];
    else if (picked().join() !== span.join()) [from.value, to.value] = span;  // a bar picked them
    painted();
  }

  async function show(span) {
    current = span;
    let d = null, status = 0;  // 0: the server couldn't be reached
    try {
      const r = await fetch(span ? `/api/map?from=${span[0]}&to=${span[1]}` : "/api/map");
      status = r.status;
      if (r.ok) d = await r.json();
    } catch { status = 0; }
    if (current !== span) return;  // the slider moved on while this was on its way: its own answer is coming
    if (!d) {
      current = shown;
      pointed(shown);
      note.textContent = status ? t("The map's photos didn't load ({status}): try the page again.", { status })
        : t("The map's photos didn't load: check the connection and try again.");
      return;
    }
    shown = span;
    if (!years.length) { years = d.years; drawYears(); }
    pointed(span);
    Object.values(layers).forEach((l) => l.clearLayers());
    const points = [];
    for (const p of d.places) {
      reachable(L.circleMarker([p.lat, p.lon], { radius: 5 + Math.sqrt(p.count) * 1.5, color: kinds[p.kind].color, weight: 1, fillOpacity: 0.45 })
        .bindPopup(() => placePopup(p), { maxWidth: 260 }).addTo(layers[p.kind]),
                tn("{place}: {n} photo", "{place}: {n} photos", p.count, { place: p.name }));
      points.push([p.lat, p.lon]);
    }
    const byPlace = {};
    for (const e of d.events) (byPlace[e.place] ||= []).push(e);
    for (const [place, list] of Object.entries(byPlace)) {
      reachable(L.circleMarker([list[0].lat, list[0].lon], { radius: 8, color: kinds.events.color, weight: 2, fillOpacity: 0.25 })
        .bindPopup(() => eventsPopup(place, list)).addTo(layers.events),
                tn("{place}: {n} family event", "{place}: {n} family events", list.length, { place }));
      points.push([list[0].lat, list[0].lon]);
    }
    for (const j of d.journeys || []) points.push(...drawJourney(j, !journeysDrawn && !stillPlease()));
    if (d.journeys?.length) journeysDrawn = true;  // they draw themselves once, when the page opens
    if (points.length && !fitted) { map.fitBounds(points, { padding: [30, 30], maxZoom: 7 }); fitted = true; }
    if (pin) pin.addTo(map);  // above the circles
    const parts = [];
    const unchecked = d.places.filter((p) => p.kind === "folder").length;
    const one = span && span[0] === span[1];
    if (unchecked) {
      parts.push(one ? tn("{n} place from folder names to check this year",
                          "{n} places from folder names to check this year", unchecked)
                 : span ? tn("{n} place from folder names to check in these years",
                             "{n} places from folder names to check in these years", unchecked)
                 : tn("{n} place from folder names to check", "{n} places from folder names to check", unchecked));
    }
    if (d.unplaced) {
      parts.push(one ? tn("{n} photo this year with no place yet", "{n} photos this year with no place yet", d.unplaced)
                 : span ? tn("{n} photo in these years with no place yet", "{n} photos in these years with no place yet",
                             d.unplaced)
                 : tn("{n} photo with no place yet", "{n} photos with no place yet", d.unplaced));
    }
    if (d.journeys?.length) parts.push(tn("{n} journey", "{n} journeys", d.journeys.length));
    if (d.to_find) parts.push(tn("{n} place name still to find", "{n} place names still to find", d.to_find));
    if (d.not_found) parts.push(t("{n} OpenStreetMap didn't know", { n: d.not_found }));
    note.textContent = parts.join(" · ");
  }

  // ---- putting a photo or a folder on the map by hand -------------------------------------------------------------
  // A pin is put down by a click on the map, a town found by name (from the list that comes with LineageBox), or the
  // middle of the map (for the keyboard: arrow keys move the map, + and − zoom), then dragged to the spot and saved.
  // A photo's place is tracked like any change, so the notice offers Undo.
  let pin = null;
  // The photos ticked on another page (app.js left their ids in this tab), to place all at once
  function tickedTarget() {
    try {
      const kept = JSON.parse(sessionStorage.getItem("lineagebox-placing") || "null");
      if (kept?.ids?.length) return { kind: "ticked", ids: kept.ids, sha: null, thumb: kept.thumb, title: kept.title,
                                      back: kept.back || "/", lat: null, lon: null, by_hand: false };
    } catch {}
    return null;
  }

  async function placing(kind, id) {
    const panel = document.getElementById("placing");
    let target = kind === "ticked" ? tickedTarget() : null;
    if (kind !== "ticked") {
      const r = await fetch(`/api/places/target?kind=${kind}&id=${id}`);
      if (!r.ok) { notice(t("That can't be put on the map from here."), { error: true }); return; }
      target = await r.json();
    }
    if (!target) { notice(t("Tick the photos to place first."), { error: true }); return; }
    const where = document.getElementById("placing-where"), save = document.getElementById("placing-save");
    const clear = document.getElementById("placing-clear"), town = document.getElementById("placing-town");
    const list = document.getElementById("placing-towns"), thumb = document.getElementById("placing-thumb");
    // where an album's journey started or ended (journeys.py): a place with no photos needed, home mostly
    const end = kind === "start" || kind === "end";
    document.getElementById("placing-title").textContent = end
      ? (kind === "start" ? t("Where did “{name}” start?", { name: target.title })
        : t("Where did “{name}” end?", { name: target.title }))
      : target.ids?.length > 1 ? t("Where were {what} taken?", { what: target.title })
        : t("Where was {what} taken?", { what: target.title });
    if (end) {
      where.textContent = kind === "start"
        ? t("Click the map where the journey started, or type a town, an address or coordinates, then drag the pin "
            + "to the spot. It needs no photos there: home, say.")
        : t("Click the map where the journey ended, or type a town, an address or coordinates, then drag the pin to "
            + "the spot. It needs no photos there: home, say.");
      clear.textContent = kind === "start" ? t("Start at its first photos instead")
        : t("End at its last photos instead");
    } else if (target.ids) {
      where.textContent = t("Click the map where they were taken, or type a town, an address or coordinates, then drag "
                            + "the pin to the spot.");
    }
    document.getElementById("placing-back").href = target.back;
    const backs = { image: t("Back to the photo"), folder: t("Back to the folder"), album: t("Back to the album"),
                    start: t("Back to the journey"), end: t("Back to the journey") };
    document.getElementById("placing-back").textContent = backs[kind] || t("Back to the photos");
    const picture = target.sha ? `/t/${target.sha}` : target.thumb;
    if (picture) { thumb.src = picture; thumb.hidden = false; }
    panel.hidden = false;
    // The years don't matter to placing, and between the box and the map they pushed the map below the fold on a
    // laptop: the pin landed out of sight
    for (const el of [document.getElementById("years"), document.querySelector(".year-pick")]) {
      if (el) el.style.display = "none";
    }
    clear.hidden = !target.by_hand;
    if (target.lat != null) {
      const place = target.label || t("here");
      where.textContent = target.by_hand && !end ? t("Now {place}, placed by hand: drag the pin to move it.", { place })
        : t("Now {place}: drag the pin to move it.", { place });
    }
    // The drop is turned inside the marker: turned itself (CSS rotate), the marker's place on the map, which Leaflet
    // gives as a transform, was turned with it, and the pin landed far from the spot. Its point is 34 px down.
    const icon = L.divIcon({ className: "map-pin", html: "<span></span>", iconSize: [28, 28], iconAnchor: [14, 34] });
    // A place found by its name (a town of the list, or what OpenStreetMap found) is saved with that name, as the
    // list has no town of under 5,000 people and would name the spot after a bigger one nearby (places.py). Dragging
    // the pin to the very spot keeps it, while the pin stays in the place (its outline, else 10 km around); a click
    // elsewhere is a spot of its own, named by its nearest town.
    let found = null;
    // A click on one of the world's copies beside it (Leaflet repeats it, zoomed out) gives a longitude past 180: the
    // pin stays where it was put, and the spot is that place in the world itself (wrap).
    const within = (ll) => found && (found.box
      ? L.latLngBounds([found.box[0], found.box[1]], [found.box[2], found.box[3]]).pad(0.5).contains(ll)
      : map.distance(ll, [found.lat, found.lon]) <= 10000);
    const put = (latlng, go) => {
      found = null;
      if (!pin) {
        pin = L.marker(latlng, { draggable: true, icon, title: t("Drag to where it was taken"), autoPan: true }).addTo(map);
        pin.on("dragend", () => {
          save.disabled = false;
          if (!within(pin.getLatLng().wrap())) found = null;
        });
      } else pin.setLatLng(latlng);
      save.disabled = false;
      if (go) map.setView(latlng, Math.max(map.getZoom(), 12));
    };
    // what the place found is called, kept with the pin (and for a journey's start or end, its name unless given one)
    let filled = "";
    const call = (f) => {
      if (!f.called) return;
      found = { name: f.called, lat: f.lat, lon: f.lon, box: f.box || null };
      if (end && (!named.value.trim() || named.value === filled)) named.value = filled = f.called;
    };
    // a spot found by coordinates or an address: shown close up, or whole when OpenStreetMap says how big it is
    const putAt = (f, zoom) => {
      put([f.lat, f.lon], false);
      if (f.box) map.fitBounds([[f.box[0], f.box[1]], [f.box[2], f.box[3]]], { maxZoom: zoom });
      else map.setView([f.lat, f.lon], Math.max(map.getZoom(), zoom));
    };
    if (target.lat != null) {
      put([target.lat, target.lon], true);
      save.disabled = true;
      fitted = true;
      if (target.called) found = { name: target.called, lat: target.lat, lon: target.lon, box: null };
    }
    // A journey's start or end has a name ("Home"), may be one of the places the maker's journeys started or ended
    // at before (those of the nearest years first, as home moves), and the start may be the end as well: ticked when
    // the journey has no end yet, or ends where it starts.
    const named = document.getElementById("placing-name"), both = document.getElementById("placing-both");
    if (end) {
      document.getElementById("placing-end").hidden = false;
      named.value = target.name || "";
      named.addEventListener("input", () => { if (pin) save.disabled = false; });
      if (kind === "start") {
        document.getElementById("placing-both-line").hidden = false;
        const other = target.other;
        both.checked = !other || (target.lat != null && other.lat === target.lat && other.lon === target.lon);
        both.addEventListener("change", () => { if (pin) save.disabled = false; });
      }
      const used = target.used || [];
      document.getElementById("placing-used-title").hidden = !used.length;
      document.getElementById("placing-used").replaceChildren(...used.map((u) => {
        const words = [u.name ? (u.town ? `${u.name} (${u.town})` : u.name) : u.town || `${u.lat}, ${u.lon}`];
        if (u.years) words.push(u.years);
        const b = el("button", { type: "button", className: "quiet", textContent: words.join(" · ") });
        b.onclick = () => { put([u.lat, u.lon], true); named.value = u.name; };
        return el("li", {}, b);
      }));
    }
    map.on("click", (e) => put(e.latlng, false));
    // Dragged past the world's edge, the map jumps to the same view of the world itself (worldCopyJump): the pin goes
    // to the copy looked at, or it would be left a world away, out of sight
    map.on("move", () => {
      if (!pin) return;
      const at = pin.getLatLng(), worlds = Math.round((map.getCenter().lng - at.lng) / 360);
      if (worlds) pin.setLatLng([at.lat, at.lng + 360 * worlds]);
    });
    document.getElementById("placing-center").onclick = () => put(map.getCenter(), false);
    const send = async (body) => {
      let d;
      try {
        d = end ? await post(`/api/albums/${id}/journey`,
                             { ...body, side: kind, name: named.value, both: kind === "start" && both.checked })
          : await post(target.ids ? "/api/selection/place"
                       : kind === "image" ? `/api/images/${id}/place` : `/api/folders/${id}/place`,
                       target.ids ? { ...body, image_ids: target.ids, reason: "put on the map together" } : body);
      } catch (err) {
        notice(err.message || t("That didn't work."), { error: true });
        return null;
      }
      if (end) {  // back to the journey, to see it drawn from there
        later(d.message, { undo: d.undo });
        location.href = d.go;
        return null;
      }
      notice(d.message, { undo: d.undo });
      show(current);
      return d;
    };
    save.onclick = async () => {
      const ll = pin.getLatLng().wrap();
      if (await send({ lat: ll.lat, lon: ll.lng, ...(found && !end ? { name: found.name } : {}) })) {
        save.disabled = true;
        clear.hidden = false;
        where.textContent = t("Saved. Drag the pin and save again to move it.");
      }
    };
    clear.onclick = async () => {
      if (await send({ clear: true })) {
        if (pin) { pin.remove(); pin = null; }
        clear.hidden = true;
        save.disabled = true;
        where.textContent = t("Taken off the map. Click the map to put it somewhere else.");
      }
    };
    // The box finds a town from the list that comes with LineageBox ("Springfield, IL"), the spot of coordinates or a
    // map's link, or the town of an address, as one types: nothing goes online. With data-address (places_search), an
    // address is looked up on OpenStreetMap too, but only by its button or Enter: its policy has no searching as one
    // types, and what is typed goes to it then and only then.
    const address = "address" in town.dataset;
    const answers = {};  // the town list's answer for each text typed, so Enter waits for the same one
    const townsFor = (q) => answers[q] ||= fetch(`/api/towns?q=${encodeURIComponent(q)}`)
      .then((r) => (r.ok ? r.json() : { towns: [] })).catch(() => ({ towns: [] }));
    const hint = (text) => el("li", { className: "hint", textContent: text });
    const pick = (f) => {
      if (f.exact) putAt(f, 17); else put([f.lat, f.lon], true);
      call(f);
      list.replaceChildren();
    };
    const lookUp = async (q) => {
      list.replaceChildren(hint(t("Asking OpenStreetMap…")));
      let d;
      try {
        const r = await fetch(`/api/places/address?q=${encodeURIComponent(q)}`,
                              { headers: { "X-Requested-With": "lineagebox" } });
        d = await r.json();
        if (!r.ok) { list.replaceChildren(hint(d.detail || t("That didn't work."))); return; }
      } catch {
        list.replaceChildren(hint(t("OpenStreetMap could not be reached. Type the coordinates, or click the map, instead.")));
        return;
      }
      if (!d.places.length) {
        list.replaceChildren(hint(t("OpenStreetMap doesn't know that address. Try the street and town alone, or the "
                                    + "coordinates, or click the map.")));
        return;
      }
      const go = (f) => {
        putAt(f, 18);
        call(f);
        list.replaceChildren();
        where.textContent = d.street
          ? t("OpenStreetMap knows the street but not the house number: drag the pin to the house, then save.")
          : t("Drag the pin to the very spot if it is off, then save.");
      };
      if (d.places.length === 1) { go(d.places[0]); return; }
      list.replaceChildren(hint(t("Which one?")), ...d.places.map((f) => {
        const b = el("button", { type: "button", className: "quiet", textContent: f.name });
        b.onclick = () => go(f);
        return el("li", {}, b);
      }));
    };
    const offer = (q, d) => {
      const items = [], ofAddress = d.towns.length && d.towns[0].in_address;
      if (address && !d.link && !d.towns.some((f) => f.exact)) {
        const b = el("button", { type: "button", textContent: t("Look up “{what}” on OpenStreetMap", { what: q }) });
        b.onclick = () => lookUp(q);
        items.push(el("li", {}, b));
      }
      if (ofAddress) items.push(hint(address ? t("Or start from its town:") : t("Its town, to start from:")));
      for (const f of d.towns) {
        const b = el("button", { type: "button", className: "quiet", textContent: f.name });
        b.onclick = () => pick(f);
        items.push(el("li", {}, b));
      }
      if (d.link) items.push(hint(t("That link doesn't say where. Open it, then copy the link from the address bar, or "
                                    + "the coordinates.")));
      else if (!d.towns.length) items.push(hint(address ? t("No town of that name in the list.")
        : t("No town of that name in the list: type its coordinates (like 40.7128, -74.006), or zoom in and click.")));
      list.replaceChildren(...items);
    };
    let asking;
    town.addEventListener("input", () => {
      clearTimeout(asking);
      asking = setTimeout(async () => {
        const q = town.value.trim();
        if (q.length < 2) { list.replaceChildren(); return; }
        const d = await townsFor(q);
        if (town.value.trim() === q) offer(q, d);  // an answer to older typing isn't shown over a newer one
      }, 200);
    });
    // Enter: the spot of coordinates, or the one town found; else the address on OpenStreetMap, when that is on
    town.addEventListener("keydown", async (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      clearTimeout(asking);
      const q = town.value.trim();
      if (q.length < 2) return;
      const d = await townsFor(q);
      const towns = d.towns.filter((f) => !f.in_address);
      if (towns.length === 1) pick(towns[0]);
      else if (!towns.length && address && !d.link) lookUp(q);
      else offer(q, d);
    });
  }
  const asked = new URLSearchParams(location.search).get("place") || "";
  const target = asked.match(/^(image|folder|album|start|end):(\d+)$/);
  if (target) placing(target[1], Number(target[2]));  // with no place yet, the map still fits the family's photos
  else if (asked === "ticked") placing("ticked", 0);

  // Dragging either end shows its years at once in the label and the bars, and on the map once it rests a moment.
  // Let go with the ends crossed, they are put back the right way round, so the first is the first again.
  let wait;
  for (const end of [from, to]) {
    end.addEventListener("input", () => {
      painted();
      clearTimeout(wait);
      wait = setTimeout(() => show(wanted()), 250);
    });
    end.addEventListener("pointerup", () => { [from.value, to.value] = picked(); });
  }
  document.getElementById("all-years").onclick = () => { anchor = null; show(null); };
  show(null);
});
