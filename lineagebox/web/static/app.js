// Photo page: arrow keys step through the current folder/year/search, Esc goes back (or out of only the photo).
// Anything with data-api (buttons, forms) posts to this app's JSON API, with data-body as the body if given (a button's
// data-with: what that form holds);
// data-remove / data-reload / data-go / data-then say what to do afterwards, data-show where to put its message,
// data-html where to put the HTML it answers with.

document.addEventListener("keydown", (e) => {
  if (e.altKey || e.ctrlKey || e.metaKey || e.target.closest("input, textarea, select, video, audio, dialog")) return;
  const follow = (selector) => {
    const link = document.querySelector(selector);
    if (!link) return;
    if (link.closest("[data-viewer]")) goStep(link.href);  // a photo in place of this one (Back goes to the list)
    else location.href = link.href;
  };
  if (e.key === "ArrowLeft") follow('a[rel="prev"]');
  else if (e.key === "ArrowRight") follow('a[rel="next"]');
  else if (e.key === "Escape" && document.body.classList.contains("immersive")) setImmersive(false);
  else if (e.key === "Escape") document.querySelector("[data-back]")?.click();
});

// Video page: frames, faces and transcript lines with data-seek jump the player to that moment.
document.addEventListener("click", (e) => {
  const seek = e.target.closest("[data-seek]");
  const player = document.getElementById("player");
  if (!seek || !player) return;
  player.currentTime = parseFloat(seek.dataset.seek);
  player.play();
});

// Asks this site for something (a part of a page, or one of its APIs) and gives the answer, or an Error that says why
// not in words for whoever pressed: what LineageBox said, never the browser's own ("Failed to fetch") nor the page a
// web proxy answers with while LineageBox restarts. Its status is with it; failed() shows it. The header tells the
// site it isn't a page someone opened: signed out meanwhile, it answers 401 rather than with the sign-in page.
const unreachable = () => new Error(t("LineageBox can't be reached. Check the connection and try again."));
async function request(url, options = {}) {
  let r;
  try {
    r = await fetch(url, { ...options, headers: { "X-Requested-With": "lineagebox", ...options.headers } });
  } catch {
    throw unreachable();
  }
  if (r.ok) return r;
  let detail;
  try { detail = JSON.parse(await r.text()).detail; } catch {}
  if (Array.isArray(detail)) detail = detail.map((d) => d.msg ?? d).join("; "); // FastAPI's own, should one come
  if (r.status === 401) detail = t("You have been signed out. Sign in and try again.");
  else if (!detail && r.status === 413) detail = t("That is too large to send.");
  else if (!detail && [502, 503, 504].includes(r.status)) {
    detail = t("LineageBox isn't answering just now. Try again in a moment.");
  }
  throw Object.assign(new Error(detail || t("LineageBox answered with an error ({status}).", { status: r.status })),
    { status: r.status });
}

async function post(url, body) {
  const r = await request(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  return r.status === 204 ? {} : r.json().catch(() => { throw unreachable(); });  // a public Wi-Fi's own page, say
}

// What went wrong (an Error of request()), at the foot of the page; signed out meanwhile, with the way back in.
function failed(err, said = t("That didn't work: {why}", { why: err.message })) {
  notice(err.status === 401 ? err.message : said, { error: true, signIn: err.status === 401 });
}

// A message at the foot of the page, instead of the browser's alert box: what went wrong (it stays until closed), or
// what was just done, with Undo beside a change that can be put back (answered with its change id as "undo"). It
// slides up as it comes, marked ✓ for what was done and ! for what went wrong, above the tick-photos bar where the
// page has one. One at a time; a new one takes the place of the last. Kept over a reload (later()), so a change that
// loads the page again still says what it did.
// A screen reader speaks a message for certain only when the place for it is on the page already and its words then
// change: two places wait out of sight, and get the message's words a moment after it is shown (also after a reload).
const spoken = ["status", "alert"].map((role) => {
  const place = document.createElement("div");
  place.setAttribute("role", role);
  place.style.cssText = "position:fixed;width:1px;height:1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap";
  document.body.append(place);
  return place;
});
let speaking = 0;
function speak(text, error) {
  clearTimeout(speaking);
  spoken.forEach((place) => (place.textContent = ""));  // the same words again are a change as well
  speaking = setTimeout(() => (spoken[error ? 1 : 0].textContent = text), 200);
}
function notice(text, { error = false, undo = null, signIn = false } = {}) {
  let bar = document.getElementById("notice");
  if (!bar) {
    bar = Object.assign(document.createElement("div"), { id: "notice" });
    document.body.append(bar);
  }
  clearTimeout(bar.closing);
  speak(text, error);
  bar.className = error ? "error" : "";
  const mark = Object.assign(document.createElement("span"), { className: "mark", textContent: error ? "!" : "✓" });
  mark.setAttribute("aria-hidden", "true");
  bar.replaceChildren(mark, Object.assign(document.createElement("span"), { textContent: text }));
  if (undo) {
    const button = Object.assign(document.createElement("button"), { type: "button", textContent: t("Undo") });
    button.dataset.api = `/api/changes/${undo}/undo-own`;
    bar.append(button);
  }
  if (signIn) {
    const button = Object.assign(document.createElement("button"), { type: "button", textContent: t("Sign in") });
    button.addEventListener("click", () => {
      location.href = `/signin?${new URLSearchParams({ next: location.pathname + location.search })}`;
    });
    bar.append(button);
  }
  const close = Object.assign(document.createElement("button"),
    { type: "button", className: "quiet close", textContent: "×", title: t("Close") });
  close.setAttribute("aria-label", t("Close"));
  close.addEventListener("click", () => (bar.hidden = true));
  bar.append(close);
  bar.hidden = false;
  bar.style.animation = "none";  // said again: it slides up afresh, so the second change is noticed as well
  void bar.offsetWidth;
  bar.style.animation = "";
  if (!error) bar.closing = setTimeout(() => (bar.hidden = true), undo ? 15000 : 8000);
}
// How high the bar at the foot of the page is, for app.css (--bar-h): a message stands over it, not across it, and what
// Tab goes to is scrolled clear of it.
const footBar = document.querySelector(".select-bar, .read-apply");
if (footBar && "ResizeObserver" in window) {
  new ResizeObserver(() => document.documentElement.style.setProperty("--bar-h", `${footBar.offsetHeight}px`)).observe(footBar);
}
function later(text, options) {
  try { sessionStorage.setItem("lineagebox-notice", JSON.stringify([text, options])); } catch {}
}
try {
  const kept = JSON.parse(sessionStorage.getItem("lineagebox-notice") || "null");
  sessionStorage.removeItem("lineagebox-notice");
  if (kept) notice(...kept);
} catch {}

// The catalog is served over plain http on the LAN, where navigator.clipboard is not available.
function copyText(button, text) {
  const area = Object.assign(document.createElement("textarea"), { value: text });
  document.body.append(area);
  area.select();
  const copied = document.execCommand("copy");
  area.remove();
  if (!copied) {
    prompt(t("Copy this path:"), text);
    return;
  }
  const label = button.textContent;
  button.textContent = t("Copied");
  setTimeout(() => (button.textContent = label), 1500);
}

// Where the keyboard is. What was pressed is switched off while its change is on its way, or is gone with it, or the
// page is loaded again: each drops the keyboard's focus, and Tab would start at the top of the page once more. It is
// given back to what had it, or where that is gone to the control after it (else before it) that is still there; over
// a reload the place is kept in this tab. Only after a key: a click or a tap leaves nothing focused.
const CONTROLS = 'a[href], button, summary, select, textarea, input:not([type="hidden"])';
const TYPED_IN = 'textarea, input:not([type="checkbox"], [type="radio"], [type="submit"], [type="button"], [type="file"])';
const KEYS_PLACE = "lineagebox-keys-place";
let byKeys = false;  // the last thing pressed was a key
let keysKept = null;  // the place kept over the reload, until it is found again or something else is pressed
addEventListener("keydown", () => ([byKeys, keysKept] = [true, null]), true);
addEventListener("pointerdown", () => ([byKeys, keysKept] = [false, null]), true);

// Every control of the part, with what tells it again once the page has been loaded anew: what it does or where it
// goes, else its words, and which of those alike it is.
function controlsOf(part) {
  const seen = new Map();
  return [...part.querySelectorAll(CONTROLS)].map((el) => {
    const does = el.dataset.api || el.getAttribute("href") || el.id || el.getAttribute("name")
      || el.getAttribute("aria-label") || el.textContent.trim().slice(0, 40);
    const sign = `${el.tagName} ${el.closest("form")?.dataset.api ?? ""} ${does}`, n = seen.get(sign) ?? 0;
    seen.set(sign, n + 1);
    return { el, sign, n };
  });
}
function keysPlace() {  // the control with the focus, then those after it and those before it, the nearest first
  const at = document.activeElement, part = at?.closest("main");
  if (!byKeys || !part || !at.matches(CONTROLS)) return null;
  if (at.matches(TYPED_IN) && matchMedia("(pointer: coarse)").matches) return null;  // its keyboard would come up again
  const all = controlsOf(part), i = all.findIndex((c) => c.el === at);
  return [all[i], ...all.slice(i + 1, i + 60), ...all.slice(Math.max(0, i - 60), i).reverse()];
}
// What to focus for a control: itself, or the heading or the button that opens what it is folded away in.
function wayTo(el) {
  let to = el;
  for (let d = el.parentElement?.closest("details, [hidden]"); d; d = d.parentElement?.closest("details, [hidden]")) {
    if (!d.matches("details")) to = d.id ? document.querySelector(`[data-toggle="#${d.id}"]`) : null;
    else if (!d.open) to = d.querySelector(":scope > summary");
    if (!to) return null;
  }
  return !to.disabled && to.getClientRects().length ? to : null;
}
const nothingFocused = () => [null, document.body].includes(document.activeElement);
function keysBack(place) {
  if (!place || !nothingFocused()) return;
  const [at] = place;
  // put on the page afresh meanwhile (data-html): the new one like it
  const same = at.el.isConnected ? at : controlsOf(document).find((c) => c.sign === at.sign && c.n === at.n);
  for (const { el } of same ? [same, ...place] : place) {
    const to = el.isConnected && wayTo(el);
    if (to) return to.focus({ preventScroll: true });
  }
}
function keepKeysPlace(place) {  // the page is about to be loaded again
  if (!place) return;
  try {
    sessionStorage.setItem(KEYS_PLACE, JSON.stringify({ page: location.pathname, typed: place[0].el.matches(TYPED_IN),
                                                        place: place.map(({ sign, n }) => [sign, n]) }));
  } catch {}
}
// all: every part of the page is there. Until then only what had the focus is looked for, not what was beside it.
function keysAfterReload(all) {
  if (!keysKept) return;
  if (!nothingFocused()) return void (keysKept = null);
  const now = controlsOf(document.querySelector("main"));
  for (const [i, [sign, n]] of keysKept.place.entries()) {
    if (i && !all) return;
    const alike = now.filter((c) => c.sign === sign);
    const to = alike.length && wayTo((alike[n] ?? alike.at(-1)).el);
    if (!to) continue;
    // typed in, and sent: Tab goes on from its form (or the fold that is in), while the page's keys (← →) work again
    const around = !i && keysKept.typed && (to.matches("summary") ? to.parentElement : to.form);
    if (around) {
      around.tabIndex = -1;
      around.style.outline = "none";
    }
    (around || to).focus({ preventScroll: true });
    return void (keysKept = null);
  }
}

// A form's data-confirm can name its choices: "{into}" becomes the text of the option picked in "into".
function confirmText(el) {
  return el.dataset.confirm.replace(/\{(\w+)\}/g, (_, name) => {
    const field = el.elements?.[name];
    return field?.selectedOptions?.[0]?.text ?? field?.value ?? "";
  });
}

// What is being sent now, with what its form held then. Sent again meanwhile, it waits: Enter in an album's caption both
// submits its form and, through data-submit, changes it, and the second would go without the fields the first has
// switched off. Once the first is done, a form is sent again only if it holds something else by then (another pick on
// a reading's page, made while the first was on its way).
const sending = new Map(), resend = new WeakSet();
const unanswered = new WeakMap();  // a form -> what it held as it was sent, while nothing has said if it was saved
// A change that leads to another page, or loads this one again: what was pressed stays switched off until the page is
// gone, so it isn't sent twice while the next one is on its way (a comment saved twice, on a slow connection). It is
// switched on again on a page the browser kept and shows again (Back), and where the page is still here after a while
// (leaving was called off, or the address is another app's).
const awaitingPage = new Map();  // the button or form -> what switches it on again
const LEAVES_WITHIN = 20000;  // ms
addEventListener("pageshow", (e) => e.persisted && awaitingPage.forEach((switchOn) => switchOn()));
// The address is another place on the page shown (its #): the browser goes there without loading the page.
function onThisPage(address) {
  const to = new URL(address, location.href);
  return to.hash !== "" && to.href.split("#")[0] === location.href.split("#")[0];
}
const formState = (form) => JSON.stringify([...form.elements].filter((e) => e.name)
  .map((e) => [e.name, /^(checkbox|radio)$/.test(e.type) ? e.checked : e.value]));

async function run(el, url, body) {
  if (sending.has(el)) {
    const switchOn = awaitingPage.get(el);
    if (!switchOn && el.matches("form")) resend.add(el);
    if (!switchOn || !el.matches("form") || formState(el) === sending.get(el)) return;
    switchOn();  // done, and its page is on the way: something else picked in it since is sent as well
  }
  if (el.dataset.confirm && !confirm(confirmText(el))) return;
  const place = keysPlace();
  sending.set(el, el.matches("form") ? formState(el) : "");
  const controls = el.matches("form") ? el.querySelectorAll("button, input") : [el];
  // what says it is busy: the button, or a form's submit button with data-busy ("Making the changes…")
  const busy = el.matches("form") ? el.querySelector('button[type="submit"][data-busy]') : el.dataset.busy && el;
  const label = busy?.textContent;
  controls.forEach((c) => (c.disabled = true));
  if (busy) busy.textContent = busy.dataset.busy;
  // the form whose boxes this answers for: itself, or a button's in it ("use the automatic date", in the date's)
  const form = el.closest("form"), held = form && (form === el || form.dataset.api === url) ? boxesHeld(form) : null;
  let leaving = false, stays = false;
  const usable = () => {
    controls.forEach((c) => (c.disabled = false));
    if (busy) busy.textContent = label;
    if (el.matches("form") && el.querySelector("[data-needs]")) followNeeds(el); // those switched off stay off
  };
  const switchOn = () => {
    awaitingPage.delete(el);
    sending.delete(el);
    usable();
  };
  try {
    await ticksSaved; // the ticks just clicked are kept before what follows them (who is who) loads the page again
    if (el.matches("form")) unanswered.set(el, formState(el));
    let result = await post(url, body);
    unanswered.delete(el);
    // a change that needs a yes first (a rename that merges two people): asked, then sent again with "again" added
    if (result.confirm) {
      if (!confirm(result.confirm)) return;
      result = await post(url, { ...(body ?? {}), ...(result.again ?? { merge: true }) });
    }
    // a change that asks which of some more it goes to (a group: their family too), or for a text to check (a birth
    // name's first names): sent again with the answer, and with "again" added
    if (result.choose) {
      const picked = await choose(result.choose);
      if (picked === null) return;
      result = await post(url, { ...(body ?? {}), ...(result.choose.again ?? {}), [result.choose.field]: picked });
    }
    everyone = null; // a name just given may be a new person: suggest them from now on
    if (held) draftSent(form, held);
    if (url.startsWith("/auth/signout")) forgetDrafts();
    // what is said is shown now, or after the page this leads to has loaded
    const elsewhere = result.go || (!el.dataset.remove && (el.dataset.go || el.dataset.then));
    const leaves = elsewhere || (!el.dataset.remove && ("reload" in el.dataset || result.reload));
    // a story recorded and not kept yet would be lost with the page: it isn't loaded again until that is done
    stays = !!leaves && storyUnsent() && (!elsewhere || !mayLeave());
    const say = leaves && !stays ? later : notice;
    if (result.errors?.length) {
      const more = result.more_errors ? t(" …and {n} more", { n: num(result.more_errors) }) : "";
      say(t("{moved} done. Not these: {errors}", { moved: result.moved, errors: result.errors.join("; ") }) + more,
          { error: true });
    }
    if (el.dataset.show && result.message) document.querySelector(el.dataset.show).textContent = result.message;
    else if (!result.errors?.length && stays) {
      say(t("{done} This page shows it once your recording is kept.", { done: result.message || t("Done.") }),
          { undo: result.undo });
    } else if (!result.errors?.length && (result.message || result.undo)) {
      say(result.message || t("Done."), { undo: result.undo });
    }
    if (el.dataset.followUpdate) followUpdate(el);
    if (el.dataset.html && result.html) {
      const into = document.querySelector(el.dataset.html);
      into.innerHTML = result.html;
      shownIn(into);
    }
    if (stays) return result;
    if (el.dataset.refocus) try { sessionStorage.setItem("lineagebox-refocus", el.dataset.refocus); } catch {}
    if (leaves && resend.has(el) && formState(el) !== sending.get(el)) return result;  // sent again first (below)
    leaving = leaves && !onThisPage(result.go || (el.dataset.go ? el.dataset.go + result.person_id
      : el.dataset.then || location.pathname));
    if (result.go) setTimeout(() => (location.href = result.go), (result.wait ?? 0) * 1000);
    else if (el.dataset.remove) {
      const form = el.closest("form.select-form");
      (el.closest(el.dataset.remove) || document.querySelector(el.dataset.remove))?.remove();
      if (form) updateSelection(form);
    }
    else if (el.dataset.go) location.href = el.dataset.go + result.person_id;
    else if (el.dataset.then) location.href = el.dataset.then;
    else if ("reload" in el.dataset || result.reload) {  // result.reload: only when something changed
      keepPhotoPlace();
      if (!el.dataset.refocus) keepKeysPlace(place);
      location.reload();
    }
    return result;  // it was done (the tick-photos bar then forgets the photos it moved)
  } catch (err) {
    if (err.status) unanswered.delete(el);  // it wasn't; without one, the page was left meanwhile or nothing answers
    failed(err);
  } finally {
    const sent = sending.get(el);
    if (leaving || stays) {
      awaitingPage.set(el, switchOn);
      if (leaving) setTimeout(() => awaitingPage.get(el) === switchOn && switchOn(), LEAVES_WITHIN);
      else if (el.matches("form")) usable();  // a second tag during a recording; the same again isn't sent (above)
    } else {
      switchOn();
      if (resend.delete(el) && formState(el) !== sent) el.requestSubmit();
    }
    if (!leaving) keysBack(place);
  }
}

// Typed, and not sent yet. Most changes load the page again, and ‹ › puts another photo in its place, so what was
// being typed in the page's other boxes (a long comment, a letter's words) would be gone without a word. It is kept
// in this tab as the page is left, and put back when the page is opened again, marked "Not saved yet". Only in the
// forms about the family's photos, papers and people (DRAFT_FORMS): never a password, a code or a token, nor
// anything on the Settings pages. A form that was sent, or put away with Cancel, keeps nothing; signing out forgets
// all of it, in the browser's other tabs as well, and so does a day.
const DRAFTS = "lineagebox-drafts";
const SIGNED_OUT = "lineagebox-signed-out";  // when someone last signed out in this browser, for its other tabs
const DRAFT_FORMS = new RegExp("^/api/(albums|backs|camera-clock|clusters|comments|faces|family|folders(?!/watch)|"
  + "historical|images|people|shares|sources|stories|tags)\\b");
const DRAFT_BOXES = 'textarea, select, input:not([type="hidden"], [type="password"], [type="file"], [type="submit"], '
  + '[type="button"], [autocomplete="one-time-code"])';
const DRAFT_KEPT = 24 * 60 * 60 * 1000;  // ms
const DRAFT_PAGES = 50;  // the latest so many pages with something typed in them
const typedIn = new WeakSet();  // the boxes someone typed or picked something in (not those a script filled in)
const boxSent = new WeakMap();  // a box of a form sent from this page -> what it held then
const draftWho = document.querySelector(".top .avatar")?.title ?? "";  // on a shared computer, only for whose they are
let draftsOff = !document.querySelector(".top .profile");  // the sign-in page: nobody's
let draftsWaiting = {};  // kept, for forms not on the page yet (a part that loads later)
const pageCame = Date.now();

const boxHolds = (box) => (/^(checkbox|radio)$/.test(box.type) ? box.checked : box.value);
function boxCame(box) {  // what it holds with nothing typed in it: as sent, else as the page came
  if (boxSent.has(box)) return boxSent.get(box);
  if (/^(checkbox|radio)$/.test(box.type)) return box.defaultChecked;
  if (box.matches("select")) return ([...box.options].find((o) => o.defaultSelected) ?? box.options[0])?.value ?? "";
  return box.defaultValue;
}
const draftBoxes = (form) => [...form.elements].filter((box) => box.name && box.matches(DRAFT_BOXES));
const boxesHeld = (form) => new Map(draftBoxes(form).map((box) => [box, boxHolds(box)]));
const hasDraft = (form) => draftBoxes(form).some((box) => typedIn.has(box) && boxHolds(box) !== boxCame(box));
function draftSent(form, held) {  // held: boxesHeld() as it was sent
  held.forEach((value, box) => boxSent.set(box, value));
  form.querySelector(".draft-note")?.remove();
  if (document.hidden) keepDrafts();  // kept as the page went out of sight, before the answer: not any more
}
function dropDraft(form) {  // put away with Cancel
  draftBoxes(form).forEach((box) => typedIn.delete(box));
  form.querySelector(".draft-note")?.remove();
}
function draftForms() {  // the page's forms -> the name each one's draft is kept under
  const out = new Map(), seen = new Map();
  document.querySelectorAll("form[data-api], form[data-story-form]").forEach((form) => {
    const url = form.dataset.api ?? form.dataset.storyForm;
    if (!DRAFT_FORMS.test(url) || form.matches("[data-ticks], [data-faces], .select-form")) return;
    const given = [...form.elements].filter((el) => el.type === "hidden" && el.name).map((el) => `${el.name}=${el.value}`);
    // data-draft: whose words they are, where the address only says which in order (a paper's pages can be moved)
    const name = [form.dataset.draft ?? url, ...given].join(" "), n = seen.get(name) ?? 0;
    seen.set(name, n + 1);
    out.set(form, n ? `${name} (${n})` : name);
  });
  return out;
}
function signedOutSince(at) {
  try { return Number(localStorage.getItem(SIGNED_OUT)) >= at; } catch { return false; }
}
function draftsKept() {
  try {
    const kept = JSON.parse(sessionStorage.getItem(DRAFTS) || "null");
    if (kept && signedOutSince(kept.at)) sessionStorage.removeItem(DRAFTS);
    else if (kept?.who === draftWho) return kept.pages;
  } catch {}
  return {};
}
function keepDrafts() {
  if (draftsOff || signedOutSince(pageCame)) return;
  const forms = { ...draftsWaiting };
  draftForms().forEach((name, form) => {
    if (form.closest("[hidden]") || !hasDraft(form)) return;  // hidden: put away again (cancel)
    // sent, and the page is left before the answer: saved most likely, and put back only if the page doesn't show it
    const sent = unanswered.get(form) === formState(form);
    const seen = {};
    forms[name] = { sent, boxes: draftBoxes(form).map((box) => ({
      name: box.name, n: (seen[box.name] = (seen[box.name] ?? -1) + 1), holds: boxHolds(box), came: boxCame(box),
      words: box.matches("textarea, input:not([type=checkbox], [type=radio])"),
      picked: box.dataset.pickedId && [box.dataset.pickedId, box.dataset.pickedName] })) };
  });
  const pages = draftsKept(), at = Date.now();
  if (Object.keys(forms).length) pages[location.pathname] = { at, forms };
  else delete pages[location.pathname];
  const latest = Object.entries(pages).filter(([, page]) => at - page.at < DRAFT_KEPT)
    .sort((a, b) => b[1].at - a[1].at).slice(0, DRAFT_PAGES);
  try {
    if (latest.length) {
      sessionStorage.setItem(DRAFTS, JSON.stringify({ who: draftWho, at, pages: Object.fromEntries(latest) }));
    } else sessionStorage.removeItem(DRAFTS);
  } catch {}
}
function forgetDrafts() {
  draftsOff = true;
  try {
    sessionStorage.removeItem(DRAFTS);
    localStorage.setItem(SIGNED_OUT, Date.now());
  } catch {}
}
addEventListener("storage", (e) => e.key === SIGNED_OUT && draftsKept());  // signed out in another tab
const inOneLine = (text) => fold(text).replace(/\s+/g, " ").trim();
function putBackDrafts() {
  if (draftsOff || !Object.keys(draftsWaiting).length) return;
  draftForms().forEach((name, form) => {
    const kept = draftsWaiting[name];
    if (!kept) return;
    delete draftsWaiting[name];
    if (kept.sent) {
      const shown = inOneLine(document.querySelector("main").textContent);
      if (kept.boxes.every(({ words, holds, came }) => !words || holds === came || shown.includes(inOneLine(holds)))) return;
    }
    let back = false;
    for (const { name: box, n, holds, came, picked } of kept.boxes) {
      const el = draftBoxes(form).filter((b) => b.name === box)[n];
      // a box that comes with something else by now keeps it, but for words written at length
      if (!el || holds === boxCame(el) || (came !== boxCame(el) && !el.matches("textarea"))) continue;
      if (typeof holds === "boolean") el.checked = holds;
      else el.value = holds;
      if (picked) [el.dataset.pickedId, el.dataset.pickedName] = picked;
      typedIn.add(el);
      back = true;
    }
    if (!back) return;
    updateShown(form);
    const hidden = form.closest("[hidden][id]");
    const button = hidden && document.querySelector(`[data-toggle="#${hidden.id}"]`);
    if (button) toggle(button, true, false);
    for (let d = form.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;
    form.append(Object.assign(document.createElement("span"),
      { className: "hint inline draft-note", textContent: t("Not saved yet.") }));
  });
}
const draftsHere = draftsKept()[location.pathname];
if (draftsHere && Date.now() - draftsHere.at < DRAFT_KEPT) draftsWaiting = draftsHere.forms;
putBackDrafts();
for (const type of ["input", "change"]) {
  document.addEventListener(type, (e) => {
    if (!e.isTrusted) return;
    typedIn.add(e.target);
    const note = e.target.form?.querySelector?.(".draft-note");
    if (note && !hasDraft(e.target.form)) note.remove();
  }, true);
}
addEventListener("pagehide", keepDrafts);
document.addEventListener("visibilitychange", () => document.hidden && keepDrafts());  // a phone may drop the page then

// Status page, Update now: follows the updater until the new version answers (the page then shows it), or says how
// the update ended. While LineageBox restarts nothing answers, which is expected.
function followUpdate(el) {
  const said = document.querySelector(el.dataset.show);
  const started = Date.now();
  const look = async () => {
    try {
      const r = await fetch("/api/update");
      if (!r.ok) throw new Error(r.status);
      const now = await r.json();
      if (now.version !== el.dataset.followUpdate) return location.reload();
      const u = now.updater || {};
      if (u.message) said.textContent = u.message;
      if (!u.requested && u.state !== "updating" && Date.parse(u.at) > started - 5000) return;  // done, or failed
    } catch {
      said.textContent = t("LineageBox is restarting with the new version…");
    }
    if (Date.now() - started < 15 * 60 * 1000) setTimeout(look, 3000);
    else said.textContent = t("The update is taking a long time: `docker compose logs updater` says what it is doing.");
  };
  setTimeout(look, 3000);
}

// Cleanup lists: tick photos (clicking a photo ticks it), then move the ticked ones to the Removed folder. Faces
// suggested as someone (data-faces forms) are ticked the same way.
// A count button's words for n ticked: data-label-one for one ("1 is fine as it is"), else data-label; {n} the number.
const countLabel = (button, n) => (n === 1 && button.dataset.labelOne ? button.dataset.labelOne : button.dataset.label)
  .replace("{n}", num(n));

function updateSelection(form) {
  // a list whose ticks are kept (ticksKept, at the end): also those further down or on its other pages
  const kept = ticksKept(form);
  const n = kept?.size ?? form.querySelectorAll('input[name="image"]:checked, input[name="face"]:checked').length;
  if (kept) sayTicked(form, n);
  form.querySelectorAll("button[data-label]").forEach((submit) => {
    submit.textContent = countLabel(submit, n);
    submit.disabled = n === 0;
  });
}

// On a phone the tick-photos bar is a line or two, and "Do something with them" shows the rest of it over that, until it
// is pressed again, Esc is, or something was done (app.css; on a wider page all of it always shows).
function bulkTools(bar, open) {
  const button = bar?.querySelector("[data-bulk-more]");
  if (!button) return;
  bar.classList.toggle("tools-open", open);
  button.setAttribute("aria-expanded", open);
  if (!open && button.offsetHeight && bar.querySelector(".bulk-tools").contains(document.activeElement)) button.focus();
}
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-bulk-more]");
  if (button) bulkTools(button.closest(".select-bar"), button.getAttribute("aria-expanded") !== "true");
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape" || e.target.matches?.('input[aria-expanded="true"]')) return;  // its names close first
  bulkTools(e.target.closest?.(".select-bar.tools-open"), false);
});

// A change made to the ticked photos that leaves them ticked (the tick-photos bar's data-keep buttons: a tag,
// someone added, a date, an album, describing again). The list itself doesn't change, so it would look as though
// nothing had happened: the box it was typed in is emptied, and the photos it changed flash. What it did is said at
// the foot of the page (run(), notice()).
function bulkDone(form, pressed, ids) {
  pressed?.closest(".bulk-field")?.querySelectorAll("input").forEach((input) => {
    if (input.name === "ai_model") return;  // which model to describe with: how, not what was done, so it stays
    input.value = "";
    delete input.dataset.pickedId;
    delete input.dataset.pickedName;
  });
  const changed = new Set(ids);
  const tiles = [...form.querySelectorAll('.pick input[name="image"]')]
    .filter((box) => changed.has(Number(box.value))).map((box) => box.closest(".pick"));
  tiles.forEach((tile) => tile.classList.remove("just-done"));
  void form.offsetWidth;  // pressed twice over: the flash starts afresh rather than not showing at all
  tiles.forEach((tile) => {
    tile.classList.add("just-done");
    tile.addEventListener("animationend", () => tile.classList.remove("just-done"), { once: true });
  });
  bulkTools(form.querySelector(".select-bar"), false);  // on a phone, off the photos it was done to
}

// Settings forms: lists from checkboxes named "x[]", other checkboxes as on/off, the checked radio, everything
// else as typed.
function settingsBody(form) {
  const body = {};
  for (const el of form.elements) {
    if (!el.name || el.disabled) continue;
    if (el.name.endsWith("[]")) {
      const key = el.name.slice(0, -2);
      body[key] ??= [];
      if (el.checked) body[key].push(el.value);
    } else if (el.type === "radio") {
      if (el.checked) body[el.name] = el.value;
    } else if (el.type === "checkbox") {
      body[el.name] = el.checked; // a switch: on or off
    } else {
      body[el.name] = el.value;
    }
  }
  return body;
}
// Forms with data-files send the text of their chosen files (certificates), with the other fields as typed.
async function filesBody(form) {
  const body = {};
  for (const el of form.elements) {
    if (!el.name) continue;
    body[el.name] = el.type === "file" ? (el.files[0] ? await el.files[0].text() : "") : el.value;
  }
  return body;
}
// Forms with data-photos send their chosen photos as a list of data: URLs, each made a JPEG at most 2,000 pixels
// across first (a phone's photo is many times that to send, and the AI reads at less), with the other fields as typed.
// One the browser can't draw (HEIC, on some) goes as it is, and the server says whether it can read it.
async function smaller(file, most = 2000) {
  try {
    const picture = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, most / Math.max(picture.width, picture.height));
    const canvas = Object.assign(document.createElement("canvas"),
      { width: Math.round(picture.width * scale), height: Math.round(picture.height * scale) });
    canvas.getContext("2d").drawImage(picture, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.9);
  } catch {
    return new Promise((done, failed) => {
      const reader = new FileReader();
      reader.onload = () => done(reader.result);
      reader.onerror = () => failed(reader.error ?? new Error(file.name));  // the error, not the event: it has words
      reader.readAsDataURL(file);
    });
  }
}
async function photosBody(form) {
  const body = {};
  for (const el of form.elements) {
    if (!el.name) continue;
    body[el.name] = el.type === "file" ? await Promise.all([...el.files].map((f) => smaller(f))) : el.value;
  }
  return body;
}

// Ticked changes that need another (data-needs: its value, or several, space apart) are switched off while that one
// isn't ticked, and so not sent: a new person's life events, when the person isn't to be added.
function followNeeds(form) {
  const boxes = [...form.querySelectorAll('input[type="checkbox"]')];
  for (let round = 0; round < 5; round++) {  // switching one off can switch off those that need it
    const on = new Set(boxes.filter((b) => b.checked && !b.disabled).map((b) => b.value));
    let changed = false;
    for (const box of boxes.filter((b) => b.dataset.needs)) {
      const off = !box.dataset.needs.split(" ").every((key) => on.has(key));
      if (box.disabled !== off) [box.disabled, changed] = [off, true];
    }
    if (!changed) break;
  }
}
document.querySelectorAll("form").forEach((form) => form.querySelector("[data-needs]") && followNeeds(form));
// A button with data-when="name" reads data-when-on while its form's checkbox of that name is ticked, and
// data-when-off while it isn't (Backs of prints: "Apply date and remove back", or only "Apply date"; the same for
// "Ignore date read").
function followWhen(form) {
  form.querySelectorAll("button[data-when]").forEach((button) => {
    const box = form.elements[button.dataset.when];
    if (box) button.textContent = box.checked ? button.dataset.whenOn : button.dataset.whenOff;
  });
}
document.querySelectorAll("form").forEach((form) => form.querySelector("[data-when]") && followWhen(form));
// A form with data-ticks="url" sends every box's tick to it as they change, so a page loaded again (a reading's, when
// who someone is is picked) shows them as they were left. One at a time, in order; run() waits for them.
let ticksSaved = Promise.resolve();
function saveTicks(form) {
  if (!form?.dataset.ticks) return;
  const boxes = form.querySelectorAll('input[type="checkbox"]');
  const ticked = Object.fromEntries([...boxes].map((b) => [b.value, b.checked]));
  ticksSaved = ticksSaved.then(() => post(form.dataset.ticks, { ticked }))
    .catch((err) => failed(err, t("Those ticks weren't kept: {why}", { why: err.message })));
}
// A button with data-tick="all" or "none" ticks, or unticks, every box of its form.
document.addEventListener("click", (e) => {
  const button = e.target.closest("button[data-tick]");
  if (!button) return;
  button.form.querySelectorAll('input[type="checkbox"]').forEach((box) => (box.checked = button.dataset.tick === "all"));
  followNeeds(button.form);
  saveTicks(button.form);
});
document.addEventListener("change", (e) => {
  const form = e.target.closest("form");
  if (form?.querySelector("[data-needs]")) followNeeds(form);
  if (form?.querySelector("[data-when]")) followWhen(form);
  if (e.target.matches('input[type="checkbox"]')) saveTicks(form);
  // a field with data-submit sends its form as soon as it is changed (who someone is, on a reading's page)
  if (e.target.matches("[data-submit]")) e.target.form?.requestSubmit();
});
document.querySelectorAll("form.select-form, form[data-faces]").forEach(updateSelection);
document.addEventListener("change", (e) => {
  const form = e.target.closest("form.select-form, form[data-faces]");
  if (form) updateSelection(form);
});

document.addEventListener("submit", (e) => {
  const form = e.target.closest("form[data-api], form.select-form");
  if (!form) return;
  e.preventDefault();
  if (form.matches(".select-form")) {
    const ids = tickedIds(form);  // with those ticked further down the list, or on its other pages
    const body = { image_ids: ids, reason: form.dataset.reason };
    for (const el of form.elements) {
      if (el.name && el.name !== "image" && el.matches("input:not([type=checkbox])")) body[el.name] = el.value.trim();
    }
    addPicked(form, body);
    const pressed = e.submitter;
    // the moved or kept photos drop off the page; tagging them (data-keep) leaves them, ticked
    const keep = "keep" in (pressed?.dataset ?? {});
    // photos ticked out of sight (Select all on a big list, or on other pages): moving them is asked first
    const here = form.querySelectorAll('input[name="image"]:checked').length;
    if (!keep && ids.length > here && !confirm(t("{action}? {n} photos are ticked, and only {here} of them are on this page.",
        { action: (pressed?.textContent || "").trim(), n: num(ids.length), here: num(here) }))) return;
    if (keep) delete form.dataset.reload;
    else form.dataset.reload = "";
    run(form, pressed?.dataset.api || form.dataset.selectApi, body).then((done) => {
      if (done && !keep) forgetTicks(form);  // moved away: not ticked when the page comes back
      if (done && keep) bulkDone(form, pressed, ids);  // they stay in the list: it shows on them that it was done
      if (!done || keep) updateSelection(form);  // else its page is on the way: nothing in it is pressed again
    });
  } else if ("settings" in form.dataset) {
    run(form, form.dataset.api, addPicked(form, settingsBody(form)));
  } else if ("files" in form.dataset) {
    filesBody(form).then((body) => run(form, form.dataset.api, body));
  } else if ("photos" in form.dataset) {
    photosBody(form).then((body) => run(form, form.dataset.api, body),
      (err) => notice(t("A photo couldn't be read: {why}", { why: err?.message || String(err) }), { error: true }));
  } else if ("faces" in form.dataset) {
    // faces suggested as someone: the ticked ones are them and the rest are not; "None of these" says none are
    const boxes = [...form.querySelectorAll('input[name="face"]')];
    const none = "none" in (e.submitter?.dataset ?? {});
    const ids = (ticked) => boxes.filter((b) => !none && b.checked === ticked).map((b) => Number(b.value));
    run(form, form.dataset.api, { yes: ids(true), no: none ? boxes.map((b) => Number(b.value)) : ids(false) });
  } else {
    const body = Object.fromEntries(new FormData(form));
    // a submit button with a name says which it was (Backs of prints: Ignore date read beside Apply date); done by
    // hand, as FormData(form, submitter) isn't in every browser the family uses
    if (e.submitter?.name) body[e.submitter.name] = e.submitter.value;
    run(form, form.dataset.api, addPicked(form, body));
  }
});

document.addEventListener("click", (e) => {
  const pick = e.target.closest("button[data-select]");
  if (pick) {
    // "all", "none", or which photos to tick and no others (a selector: an album's ".no-place", album.html)
    const form = pick.closest("form"), which = pick.dataset.select;
    const only = which === "all" || which === "none" ? null : which;
    form.querySelectorAll('input[name="image"]')
      .forEach((i) => (i.checked = only ? !!i.closest(only) : which === "all"));
    if (only && ticksKept(form)) {
      keepTicks(new Set([...form.querySelectorAll('input[name="image"]:checked')].map((b) => Number(b.value))));
    } else if (ticksKept(form)) tickEverything(form, which === "all");  // the whole list, loaded or not
    updateSelection(form);
    return;
  }
  const button = e.target.closest("button[data-api]:not([type=submit])");
  if (button) {
    // data-with: what a form holds goes along, saved or not (an import's who is who, with Bring it in)
    const form = button.dataset.with && document.querySelector(button.dataset.with);
    run(button, button.dataset.api, form ? addPicked(form, settingsBody(form))
      : button.dataset.body ? JSON.parse(button.dataset.body) : undefined);
    return;
  }
  const copy = e.target.closest("[data-copy]");
  if (copy) copyText(copy, copy.dataset.copy);
});

// Status page: the progress part reloads itself while the tab is visible, every 10 seconds or data-every. One that
// answers with data-reload-page (a reading the AI has finished) has the whole page loaded again.
document.querySelectorAll("[data-live]").forEach((el) => {
  const asking = setInterval(async () => {
    if (document.hidden) return;
    try {
      const r = await request(el.dataset.live);
      el.innerHTML = await r.text();
      if (el.querySelector("[data-reload-page]")) location.reload();
    } catch (err) {
      if (err.status !== 401) return;  // asked again next time
      clearInterval(asking);
      failed(err);
    }
  }, (Number(el.dataset.every) || 10) * 1000);
});

// A link with data-double="url": one click follows it (a moment later, to tell it from a double click), a double
// click goes to the url instead. Family: one click puts someone in the middle, a double click opens their page.
let doubleWait;
document.addEventListener("click", (e) => {
  const link = e.target.closest("a[data-double]");
  if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;  // a new tab or window, as usual
  e.preventDefault();
  clearTimeout(doubleWait);
  if (e.detail >= 2) location.href = link.dataset.double;
  else doubleWait = setTimeout(() => (location.href = link.href), 250);
});

// A button with data-append="url" puts what the url answers in place of its part (.more-part): on Home, a member's
// family's next older photos, with the button for those before them.
document.addEventListener("click", async (e) => {
  const button = e.target.closest("button[data-append]");
  if (!button) return;
  const label = button.textContent;
  button.disabled = true;
  if (button.dataset.busy) button.textContent = button.dataset.busy;
  try {
    const r = await request(button.dataset.append);
    (button.closest(".more-part") ?? button).outerHTML = await r.text();
  } catch (err) {
    button.disabled = false;
    button.textContent = label;
    failed(err);
  }
});

// A details element with data-keep-open (an account, on the Accounts page) opens when the address's # names it, and
// puts its id there while it is open: a change that loads the page again leaves it open.
document.querySelectorAll("details[data-keep-open][id]").forEach((d) => {
  if (location.hash === `#${d.id}`) {
    d.open = true;
    d.scrollIntoView({ block: "start" });
  }
  d.addEventListener("toggle", () => {
    if (d.open) history.replaceState(null, "", `#${d.id}`);
    else if (location.hash === `#${d.id}`) history.replaceState(null, "", location.pathname + location.search);
  });
});

// A button with data-open="selector" opens the form it names in its place (a person's page: + Add to …'s page, the
// questions under their facts, a family's empty box) with every fold around it, and starts in its first box, or in
// data-focus's. data-word fills in what a relative is (an empty box for a mother), data-tag the kind of life event.
// Cancel (data-close) folds its form away again. The add menu and a card's ⋯ fold on a click elsewhere, or Esc.
document.addEventListener("click", (e) => {
  const opener = e.target.closest("[data-open]");
  const target = opener && document.querySelector(opener.dataset.open);
  document.querySelectorAll("details.add-menu[open], details.card-menu[open]").forEach((d) => {
    if (!d.contains(e.target) && d !== target) d.removeAttribute("open");
  });
  if (target) {
    e.preventDefault();
    opener.closest("details.add-menu")?.removeAttribute("open");
    for (let d = target.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;
    const fill = (selector, value, kind) => {
      const box = target.querySelector(selector);
      if (box && value) { box.value = value; box.dispatchEvent(new Event(kind, { bubbles: true })); }
    };
    fill("[name=word]", opener.dataset.word, "input");
    fill("select[name=tag]", opener.dataset.tag, "change");
    const field = (opener.dataset.focus && target.querySelector(opener.dataset.focus))
      || target.querySelector("textarea, input:not([type=hidden]), select") || target.querySelector("summary");
    if (!target.matches(".add-menu")) target.scrollIntoView({ block: "center", behavior: "smooth" });
    field?.focus({ preventScroll: true });
    return;
  }
  const folded = e.target.closest("[data-close]")?.closest("details");
  folded?.removeAttribute("open");
  folded?.querySelectorAll("form").forEach(dropDraft);
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  document.querySelectorAll("details.add-menu[open], details.card-menu[open]").forEach((d) => {
    if (d.contains(document.activeElement)) d.querySelector("summary").focus();
    d.removeAttribute("open");
  });
});

// A part with data-on-open="url" in a details element loads the first time it is wanted: when the details opens, or
// as soon as its heading is pointed at (a Timeline year's events, which show a moment later).
function loadOnOpen(part) {
  if (!part || part.dataset.loading) return;
  part.dataset.loading = "1";
  request(part.dataset.onOpen)
    .then((r) => r.text())
    .then((html) => {
      part.innerHTML = html;
      putBackDrafts();
    })
    .catch((err) => {
      if (err.status === 401) failed(err);
      delete part.dataset.loading;  // asked again next time
      const note = part.querySelector(".loading");
      if (note) note.textContent = t("Couldn't load: point at it again to try again");
    });
}
document.addEventListener("toggle", (e) => {
  if (e.target.open) loadOnOpen(e.target.querySelector?.(":scope > [data-on-open]"));
}, true);
document.querySelectorAll("details > summary").forEach((summary) => {
  const part = summary.parentElement.querySelector(":scope > [data-on-open]");
  if (part) summary.addEventListener("mouseenter", () => loadOnOpen(part), { once: true });
});
// A person's Edit panel has a Save in each row. Closed with something typed and not saved, it stays open the first
// time and says which rows those are; closed again, it folds, with the words still in their boxes.
document.addEventListener("click", (e) => {
  const panel = e.target.closest("summary")?.parentElement;
  if (!panel?.matches(".person-edit[open]")) return;
  const changed = (box) => (box.type === "checkbox" ? box.checked !== box.defaultChecked
    : box.matches("select") ? box.selectedIndex !== Math.max(0, [...box.options].findIndex((o) => o.defaultSelected))
    : box.value !== box.defaultValue);
  const unsaved = [...panel.querySelectorAll("form[data-api]")].filter((form) =>
    !form.querySelector(".draft-note") && [...form.querySelectorAll("input, select")].some(changed));
  if (!unsaved.length) return;
  e.preventDefault();
  for (const form of unsaved) {
    form.querySelector('button[type="submit"]').after(Object.assign(document.createElement("span"),
      { className: "hint inline draft-note", textContent: t("Not saved yet.") }));
  }
  notice(t("Something you typed isn't saved yet. Press Save beside it, or Close again to leave it."), { error: true });
});
// A link with data-swap="selector" loads what it points to into the part around it that the selector names, instead
// of going there: a person's faces to choose a portrait from, one year at a time.
document.addEventListener("click", async (e) => {
  const link = e.target.closest("a[data-swap]");
  const part = link?.closest(link.dataset.swap);
  if (!part || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
  e.preventDefault();
  try {
    const r = await request(link.href);
    part.innerHTML = await r.text();
  } catch (err) {
    failed(err, t("That didn't load: {why}", { why: err.message }));
  }
});

// Parts that take a while to work out (the Tours page's suggestions, the Cleanup page's numbers) load once the rest of
// the page is shown, one after another in the page's order. Asked for all at once they only held each other up: the
// server works out one thing at a time in Python, so the Cleanup page's 18 numbers took twice as long together as one
// by one, and a click into one of its cards waited behind all of them (10 s instead of under 1 on a big library).
// Leaving the page asks for no more of them, so the next page waits for one at most. While the catalog is busy (503)
// one is asked for again a few times; one that can't be had says so in place of its Loading… (class "loading").
let leaving = null;  // while the browser is leaving the page: a promise kept if it stays after all
function leave() {  // a download, or leaving called off (Stay on a page that is uploading): after 10 s, go on
  leaving ??= new Promise((stay) => setTimeout(() => { leaving = null; stay(); }, 10000));
}
addEventListener("beforeunload", leave);
window.navigation?.addEventListener("navigate", (e) => {  // where there is one: Safari on iPhones has no beforeunload
  if (!e.destination.sameDocument && e.downloadRequest == null) leave();  // a download's is its name, maybe ""
});
(async () => {
  const parts = [...document.querySelectorAll("[data-later]")];
  for (const el of parts) {
    while (leaving) await leaving;
    await loadLater(el);
    keysAfterReload(el === parts.at(-1));
  }
})();
async function loadLater(el) {
  for (let tries = 1; ; tries++) {
    try {
      const r = await request(el.dataset.later);
      el.innerHTML = await r.text();
      shownIn(el);
      putBackDrafts();
      return void placeCards(el);
    } catch (err) {
      if (err.status !== 503 || tries === 4) break;
    }
    await new Promise((done) => setTimeout(done, 3000));
  }
  el.querySelectorAll(".loading").forEach((x) => {
    x.textContent = t("Couldn't load");
    x.title = t("Reload the page to try again");
  });
}
// A part's cards that say where they go (data-goes="#id": on the Cleanup page, Needs attention or No issues, by their
// numbers) move there as they come. The parts load one after another in the page's order, so each place keeps it.
function placeCards(part) {
  part.querySelectorAll("[data-goes]").forEach((card) => document.querySelector(card.dataset.goes)?.append(card));
}

// Live filters: typing in an input with data-filter="selector" hides the elements it selects whose data-text (or
// text) lacks any of the typed words. A button with data-fill="#input" data-value="..." types that into it.
// data-limit="30": with nothing typed, only that many show; a button with data-more="#input" shows that many more
// (and an element with data-more-left="#input" says how many are left). Typing finds among all of them.
// Buttons with data-segment="#input" data-value="kind" are one choice of several (People: All, With photos, No photos):
// the one pressed shows only the elements whose data-kind is its value, "" all of them. A button with
// data-clear="#input" is shown while something is typed, and empties it. Accents don't matter ("nunez" finds Núñez).
function runFilter(input) {
  const words = fold(input.value).split(/\s+/).filter(Boolean);
  const limit = words.length || !input.dataset.limit ? Infinity : Number(input.dataset.limit);
  const kind = input.dataset.kind || "";
  let shown = 0, matched = 0;
  document.querySelectorAll(input.dataset.filter).forEach((el) => {
    const text = words.length ? fold(el.dataset.text || el.textContent) : "";
    const match = (!kind || el.dataset.kind === kind) && words.every((w) => text.includes(w));
    matched += match;
    el.hidden = !match || matched > limit;
    shown += !el.hidden;
  });
  const clear = document.querySelector(`[data-clear="#${input.id}"]`);
  if (clear) clear.hidden = !input.value;
  const count = input.dataset.count && document.querySelector(input.dataset.count);
  if (count) count.textContent = words.length ? t("{n} shown", { n: shown }) : "";
  const more = document.querySelector(`[data-more="#${input.id}"]`);
  if (more) more.closest("p").hidden = matched <= shown;
  const left = document.querySelector(`[data-more-left="#${input.id}"]`);
  if (left) left.textContent = t("{n} more", { n: num(matched - shown) });
}
document.addEventListener("click", (e) => {
  const more = e.target.closest("[data-more]");
  if (!more) return;
  const input = document.querySelector(more.dataset.more);
  input.dataset.limit = Number(input.dataset.limit) + Number(input.dataset.step || 30);
  runFilter(input);
});
document.querySelectorAll("input[data-filter]").forEach((input) => {
  input.addEventListener("input", () => runFilter(input));
  if (input.value) runFilter(input);
});
document.addEventListener("click", (e) => {
  const chip = e.target.closest("[data-fill]");
  if (!chip) return;
  const input = document.querySelector(chip.dataset.fill);
  input.value = input.value === chip.dataset.value ? "" : chip.dataset.value;
  runFilter(input);
});
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-segment], [data-clear]");
  const input = button && document.querySelector(button.dataset.segment || button.dataset.clear);
  if (!input) return;
  if (button.dataset.segment) {
    input.dataset.kind = button.dataset.value;
    document.querySelectorAll(`[data-segment="${button.dataset.segment}"]`).forEach((b) =>
      b.setAttribute("aria-pressed", b === button));
  } else {
    input.value = "";
    input.focus();
  }
  runFilter(input);
});

// Bars with several buttons: Enter in an input with data-enter="#button" presses that button, not the form's first.
document.addEventListener("keydown", (e) => {
  const input = e.key === "Enter" && e.target.closest("input[data-enter]");
  if (!input) return;
  e.preventDefault();
  document.querySelector(input.dataset.enter)?.click();
});

// A button with data-toggle="#id" shows or hides that element, ready to type in (Fix on a face named on a photo shows
// a box for who it is instead); data-toggle-label is the button's text while it is open. Esc in it hides it again.
function toggle(button, open, focus = true) {
  const target = document.querySelector(button.dataset.toggle);
  if (!target || target.hidden === !open) return;
  target.hidden = !open;
  button.setAttribute("aria-expanded", open);
  const label = button.dataset.toggleLabel;
  if (label) [button.dataset.toggleLabel, button.textContent] = [button.textContent, label];
  if (focus) (open ? target.querySelector("input, textarea") : button)?.focus();
}
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-toggle]");
  if (button) toggle(button, document.querySelector(button.dataset.toggle)?.hidden);
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  const button = [...document.querySelectorAll('[data-toggle][aria-expanded="true"]')]
    .find((b) => document.querySelector(b.dataset.toggle)?.contains(e.target));
  if (button) toggle(button, false);
});

// An input with data-suggest="url" fills its datalist from that url (a JSON list) the first time it is used.
document.addEventListener("focusin", async (e) => {
  const input = e.target.closest("input[data-suggest]");
  if (!input || "suggested" in input.dataset || !input.list) return;
  input.dataset.suggested = "";
  try {
    const r = await request(input.dataset.suggest);
    input.list.replaceChildren(...(await r.json()).map((value) => Object.assign(document.createElement("option"), { value })));
  } catch {
    delete input.dataset.suggested;  // asked for again the next time it is used
  }
});

// Boxes names are typed in (data-names) suggest people as they are typed: by any part of their name or other names,
// with their face, years and photos, so that two people of the same name can be told apart. A click or a tap on one
// uses it at once (useName), and so does Enter on one picked with ↓ ↑; Tab takes it and moves on; Esc closes. Enter
// with none picked, or "Or someone new" at the foot of the list, uses the name as typed: someone new, unless it is
// someone's whole name. The list stays in sight on a phone, over its box when the keyboard leaves no room under it.
function fold(text) { return text.normalize("NFD").replace(/[̀-ͯ]/g, "").toLowerCase(); }
const nameBox = { input: null, box: null, found: [], on: -1 };
let everyone = null; // fetched when a name box is first used, and again after any change
function people() {  // null: they couldn't be fetched (a busy catalog, no connection), and are asked for again next time
  everyone ??= request("/api/people/names")
    .then((r) => r.json())
    .then((list) => list.map((p) => ({ ...p, words: fold(p.name).split(/\s+/), alsoWords: fold(p.also).split(/[\s·]+/).filter(Boolean) })))
    .catch(() => (everyone = null));
  return everyone;
}

function matchingPeople(list, text) {
  const typed = fold(text).split(/\s+/).filter(Boolean);
  if (!typed.length) return [];
  const whole = typed.join(" ");
  const found = [];
  for (const p of list) {
    const inName = typed.every((t) => p.words.some((w) => w.startsWith(t)));
    if (!inName && !typed.every((t) => [...p.words, ...p.alsoWords].some((w) => w.startsWith(t)))) continue;
    found.push({ ...p, rank: fold(p.name).startsWith(whole) ? 0 : inName ? 1 : 2 });
  }
  found.sort((a, b) => a.rank - b.rank || b.photos - a.photos || a.name.localeCompare(b.name));
  return found.slice(0, 8);
}

function closeNames() {
  nameBox.box?.remove();
  nameBox.input?.setAttribute("aria-expanded", "false");
  nameBox.input?.removeAttribute("aria-activedescendant");
  Object.assign(nameBox, { box: null, found: [], on: -1 });
}

async function suggestNames(input) {
  const list = await people();
  if (document.activeElement !== input) return;
  closeNames();
  const text = input.value.trim();
  const found = matchingPeople(list ?? [], text);
  if (!found.length && !text) return;
  const box = Object.assign(document.createElement("ul"), { className: "suggest-box", id: "name-suggestions" });
  box.setAttribute("role", "listbox");
  if (!list) {  // not "Someone new": it may be someone's name
    const none = Object.assign(document.createElement("li"), {
      className: "new", textContent: t("The list of names didn't load: type on to try again.") });
    none.style.pointerEvents = "none";
    box.append(none);
  }
  found.forEach((p, i) => {
    const li = Object.assign(document.createElement("li"), { id: `name-suggestion-${i}` });
    li.setAttribute("role", "option");
    li.append(p.face ? Object.assign(document.createElement("img"), { src: `/face/${p.face}`, alt: "" })
                     : Object.assign(document.createElement("span"), { className: "ph" }));
    const about = [p.rank === 2 && t("also {name}", { name: p.also }), p.about,
                   p.photos ? tn("{n} photo", "{n} photos", p.photos) : t("no photos yet")];
    const who = document.createElement("span");
    who.append(Object.assign(document.createElement("b"), { textContent: p.name }),
               Object.assign(document.createElement("small"), { textContent: about.filter(Boolean).join(" · ") }));
    li.append(who);
    li.addEventListener("click", () => {
      takeName(input, p);
      useName(input);
    });
    box.append(li);
  });
  if (list && text && !found.some((p) => fold(p.name) === fold(text))) {
    const added = Object.assign(document.createElement("li"), {
      className: "new", textContent: `${found.length ? t("Or someone new") : t("Someone new")}: “${text}”` });
    added.addEventListener("click", () => {
      closeNames();
      useName(input);
    });
    box.append(added);
  }
  box.addEventListener("mousedown", (e) => e.preventDefault()); // clicking a name leaves the typing where it is
  box.style.minWidth = `${input.getBoundingClientRect().width}px`;
  (input.closest("dialog[open]") || document.body).append(box);
  input.setAttribute("aria-expanded", "true");
  Object.assign(nameBox, { input, box, found, on: -1 });
  placeNames();
}

// The list goes under its box, or over it when there is more room there, within what shows of the page: on a phone
// the keyboard covers the foot of the screen (the visual viewport is the rest), and the list of a box low on the
// screen would be behind it. It is fixed to the screen, and follows its box as the page or a panel (a photo's details
// on a phone) scrolls, and as the keyboard comes up and the browser brings the box into sight.
function placeNames() {
  const { input, box } = nameBox;
  if (!box) return;
  const r = input.getBoundingClientRect();
  const v = window.visualViewport;
  const top = v ? v.offsetTop : 0, bottom = top + (v ? v.height : innerHeight);
  const left = v ? v.offsetLeft : 0, right = left + (v ? v.width : innerWidth);
  const below = bottom - r.bottom - 8, above = r.top - top - 8;
  const up = below < Math.min(box.scrollHeight, 200) && above > below;
  box.style.maxHeight = `${Math.max(80, Math.min(up ? above : below, innerHeight / 2))}px`;
  box.style.top = `${up ? Math.max(top + 4, r.top - 2 - box.offsetHeight) : r.bottom + 2}px`;
  box.style.left = `${Math.max(left + 4, Math.min(r.left, right - box.offsetWidth - 4))}px`;
}
addEventListener("resize", placeNames);
window.visualViewport?.addEventListener("resize", placeNames);
window.visualViewport?.addEventListener("scroll", placeNames);
document.addEventListener("scroll", placeNames, { capture: true, passive: true });

// A name picked from the list (or "Or someone new") is used at once: a box that is all its form asks for sends it
// (names the face, adds the person); data-enter presses that button (the tick-photos bar's Add); data-names-go sends
// the form whatever else is in it (Who someone is on a reading's page, the choices beside it already made), and
// data-names-stay only fills the box (one row of a form sent at the end). Otherwise the form asks for more (what
// someone is to them, an account's role): the next thing to fill is focused.
function useName(input) {
  const button = input.dataset.enter && document.querySelector(input.dataset.enter);
  if (button) {
    if (!button.disabled) button.click();
    return;
  }
  const form = input.form;
  if (!form || "namesStay" in input.dataset) return;
  const others = [...form.elements].filter((e) => e !== input && !e.disabled && !e.closest("[hidden]")
    && e.matches('input:not([type="hidden"]):not([type="submit"]):not([type="button"]), select, textarea'));
  if ("namesGo" in input.dataset || !others.length) return form.requestSubmit();
  const after = (e) => input.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING;
  (others.find((e) => e.required && !e.value) || others.find(after) || form.querySelector('[type="submit"]'))?.focus();
}

// Two people may have the same name: the one picked is remembered, and sent as "<box's name>_id" with the form while
// the box still holds their name (addPicked). A name typed and not picked is looked up, or is someone new.
function takeName(input, p) {
  input.value = p.name;
  input.dataset.pickedId = p.id;
  input.dataset.pickedName = p.name;
  closeNames();
}

function addPicked(form, body) {
  form.querySelectorAll("input[data-names]").forEach((input) => {
    if (input.dataset.pickedId && input.name && input.value.trim() === input.dataset.pickedName) {
      body[`${input.name}_id`] = Number(input.dataset.pickedId);
    }
  });
  return body;
}

function highlightName(step) {
  const n = nameBox.found.length;
  if (!n) return;
  nameBox.on = nameBox.on + step >= n ? -1 : nameBox.on + step < -1 ? n - 1 : nameBox.on + step;
  [...nameBox.box.querySelectorAll("li[role=option]")].forEach((li, i) => {
    li.classList.toggle("on", i === nameBox.on);
    if (i === nameBox.on) li.scrollIntoView({ block: "nearest" });
  });
  if (nameBox.on >= 0) nameBox.input.setAttribute("aria-activedescendant", `name-suggestion-${nameBox.on}`);
  else nameBox.input.removeAttribute("aria-activedescendant");
}

// in the capture phase, so the box has the keys before Enter sends the form and Esc leaves the box
document.addEventListener("keydown", (e) => {
  if (!nameBox.box || e.target !== nameBox.input) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    highlightName(e.key === "ArrowDown" ? 1 : -1);
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    closeNames();
  } else if (e.key === "Enter" && nameBox.on >= 0) {  // as a click on it: used at once (useName)
    e.preventDefault();
    e.stopPropagation();
    const input = nameBox.input;
    takeName(input, nameBox.found[nameBox.on]);
    useName(input);
  } else if (e.key === "Enter" || e.key === "Tab") {
    if (nameBox.on >= 0) takeName(nameBox.input, nameBox.found[nameBox.on]);
    else closeNames();
  }
}, true);
document.addEventListener("input", (e) => {
  if (e.target.matches?.("input[data-names]")) suggestNames(e.target);
});
document.addEventListener("focusin", (e) => {
  const input = e.target.closest?.("input[data-names]");
  if (!input) return;
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", "name-suggestions");
  people();
  if (input.value.trim()) suggestNames(input); // a name suggested from folder names: who it could be
});
document.addEventListener("focusout", (e) => {
  if (e.target === nameBox.input) closeNames();
});

// Forms: parts marked data-show-if="field=a,b" show only while that field is a or b (tour types, adding a child).
function updateShown(form) {
  form.querySelectorAll("[data-show-if]").forEach((el) => {
    const [name, values] = el.dataset.showIf.split("=");
    el.hidden = !values.split(",").includes(form.elements[name]?.value.trim().toLowerCase());
  });
}
function shownIn(root) {  // the page's forms, and those of a part put in later (data-later, data-html)
  root.querySelectorAll("form").forEach(updateShown);
}
shownIn(document);
document.addEventListener("input", (e) => e.target.form && updateShown(e.target.form));
document.addEventListener("change", (e) => {
  if (e.target.form) updateShown(e.target.form);
  if (e.target.form?.matches("[data-autosubmit]")) e.target.form.submit();
});

// Tour wizard: how many photos the answers so far give, and the name they make (until a name is typed).
document.querySelectorAll("form[data-preview]").forEach((form) => {
  const out = form.querySelector("[data-preview-out]");
  const name = form.querySelector("[data-auto-name]");
  let timer, asked = 0;  // asked: an answer that comes after a later question's is left out
  name?.addEventListener("input", () => (name.dataset.touched = ""));
  const refresh = () => {
    clearTimeout(timer);
    const mine = ++asked;
    timer = setTimeout(async () => {
      try {
        const result = await post(form.dataset.preview, settingsBody(form));
        if (mine !== asked) return;
        out.textContent = result.message ?? "";
        if (result.name && name && !("touched" in name.dataset)) name.value = result.name;
      } catch {}
    }, 250);
  };
  form.addEventListener("change", refresh);
  refresh();
});

// Tour page: the slideshow, full screen. Space pauses, ← → step, Esc leaves. It is a dialog that holds the focus while
// it plays (a screen reader stays in it), and gives it back to the button that opened it.
document.addEventListener("click", (e) => {
  const play = e.target.closest("[data-play]");
  if (play) playTour(JSON.parse(document.querySelector(play.dataset.play).textContent), Number(play.dataset.seconds) || 5);
});

// Slideshow music (music.py): the tracks the page lists (#slideshow-music), in a random order, one after another and
// round again, quieter while a video plays its own sound. Muted in this browser while someone wants it so (the
// player's ♪ button, or m), for every slideshow after.
const MUSIC_MUTED = "lineagebox-music-muted";
const MUSIC_VOLUME = 0.6;

function slideshowMusic() {
  let tracks = [];
  try { tracks = JSON.parse(document.getElementById("slideshow-music")?.textContent || "[]"); } catch {}
  if (!tracks.length) return null;
  const shuffle = () => {
    const out = [...tracks];
    for (let k = out.length - 1; k > 0; k--) {
      const j = Math.floor(Math.random() * (k + 1));
      [out[k], out[j]] = [out[j], out[k]];
    }
    return out;
  };
  let order = shuffle(), at = 0, failed = 0, playing = false;
  const audio = new Audio();
  audio.volume = MUSIC_VOLUME;
  let muted = false;
  try { muted = localStorage.getItem(MUSIC_MUTED) === "1"; } catch {}
  audio.muted = muted;
  const load = () => { audio.src = order[at].url; if (playing) audio.play().catch(() => {}); };
  const next = () => {
    at += 1;
    if (at >= order.length) { order = shuffle(); at = 0; }
    load();
  };
  audio.addEventListener("ended", () => { failed = 0; next(); });
  audio.addEventListener("error", () => { if (++failed < tracks.length) next(); });  // one that won't play: the next
  load();
  return {
    play() { playing = true; audio.play().catch(() => {}); },
    pause() { playing = false; audio.pause(); },
    quieter(on) { audio.volume = on ? MUSIC_VOLUME / 5 : MUSIC_VOLUME; },
    stop() { playing = false; audio.pause(); audio.removeAttribute("src"); audio.load(); },
    get muted() { return muted; },
    toggle() {
      muted = !muted;
      audio.muted = muted;
      try { localStorage.setItem(MUSIC_MUTED, muted ? "1" : "0"); } catch {}
      return muted;
    },
  };
}

// The ♪ button of a player: music on or off, as it says and shows (pressed: off).
function musicButton(button, player) {
  const said = () => {
    button.setAttribute("aria-pressed", player.muted ? "true" : "false");
    button.setAttribute("aria-label", player.muted ? t("Music off") : t("Music on"));
    button.classList.toggle("off", player.muted);
  };
  said();
  return () => { player.toggle(); said(); };
}

function playTour(slides, seconds) {
  let i = 0;
  let paused = false;
  let timer;
  const music = slideshowMusic();
  const opener = document.activeElement;
  const box = document.createElement("dialog");
  box.className = "player";
  box.setAttribute("aria-label", slides[0]?.title ? t("Slideshow: {title}", { title: slides[0].title }) : t("Slideshow"));
  box.innerHTML = `<div class="slide"></div><div class="caption"><span class="words"></span><span class="when"></span><span class="who"></span></div>
    <div class="controls"><button type="button" data-act="prev" aria-label="${attrText(t("Previous photo"))}" title="${attrText(t("Previous photo (←)"))}">‹</button>
    <button type="button" data-act="pause" aria-label="${attrText(t("Pause"))}" title="${attrText(t("Pause or go on (space)"))}">❚❚</button>
    <button type="button" data-act="next" aria-label="${attrText(t("Next photo"))}" title="${attrText(t("Next photo (→)"))}">›</button><span class="count"></span>
    ${music ? `<button type="button" class="music-mute" data-act="mute" title="${attrText(t("Music on or off (m), in this browser"))}">♪</button>` : ""}
    <button type="button" data-act="close" aria-label="${attrText(t("Close the slideshow"))}" title="${attrText(t("Close the slideshow (Esc)"))}">×</button></div>`;
  document.body.append(box);
  box.showModal();  // the page behind it can't be reached until it closes
  const stage = box.querySelector(".slide");
  const pauseButton = box.querySelector('[data-act="pause"]');
  const mute = music ? musicButton(box.querySelector('[data-act="mute"]'), music) : () => {};
  pauseButton.focus();

  // a photo shows for the tour's seconds; a video plays to its end (or, one that can't be played, for those seconds)
  const schedule = () => {
    clearTimeout(timer);
    if (!paused && !slides[i].video) timer = setTimeout(next, seconds * 1000);
  };
  const show = () => {
    const s = slides[i];
    const media = s.title !== undefined ? titleCard(s)  // the first slide: the tour's or album's name (Tours with stories)
      : s.video
      ? Object.assign(document.createElement("video"), { src: s.src, poster: s.poster, autoplay: !paused, playsInline: true })
      : Object.assign(document.createElement("img"), { src: s.src, alt: s.caption || s.people });
    if (s.video) {
      media.addEventListener("ended", () => !paused && next());
      media.addEventListener("error", () => { if (!paused) timer = setTimeout(next, seconds * 1000); });
    }
    stage.replaceChildren(media);
    music?.quieter(Boolean(s.video && s.sound));  // a video's own sound over the music; a silent film has none
    box.querySelector(".words").textContent = s.caption || "";
    box.querySelector(".when").textContent = s.when;
    box.querySelector(".who").textContent = s.people;
    box.querySelector(".count").textContent = `${i + 1} / ${slides.length}`;
    if (slides[i + 1] && !slides[i + 1].video) new Image().src = slides[i + 1].src;
    schedule();
  };
  let over = false;  // it ran to its end: Play then starts it again from the first
  const next = () => {
    if (i < slides.length - 1) {
      i++;
      show();
    } else {
      setPaused(true);
      over = true;
    }
  };
  const prev = () => {
    if (i > 0) {
      i--;
      show();
    }
  };
  const setPaused = (value) => {
    paused = value;
    if (!paused && i === slides.length - 1 && (over || !slides[i].video)) {  // a video paused partway goes on
      i = 0;
      show();
    }
    over = false;
    pauseButton.textContent = paused ? "▶" : "❚❚";
    pauseButton.setAttribute("aria-label", paused ? t("Play") : t("Pause"));
    const video = stage.querySelector("video");
    if (video) paused ? video.pause() : video.play();
    if (music) paused ? music.pause() : music.play();
    schedule();
  };
  const close = () => {
    clearTimeout(timer);
    music?.stop();
    document.removeEventListener("keydown", keys, true);
    document.removeEventListener("fullscreenchange", left);
    if (document.fullscreenElement) document.exitFullscreen();
    if (box.open) box.close();
    box.remove();
    if (opener?.isConnected) opener.focus();
  };
  const keys = (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowRight") next();
    else if (e.key === "ArrowLeft") prev();
    else if (e.key === " " && e.target.closest?.("button:not([data-act=pause])")) return;  // Space presses the button
    else if (e.key === " ") setPaused(!paused);
    else if (e.key === "m" && music) mute();
    else return;
    e.preventDefault();
    e.stopPropagation();
  };
  const left = () => !document.fullscreenElement && close();  // Esc in full screen only leaves full screen
  document.addEventListener("keydown", keys, true);
  box.addEventListener("cancel", (e) => { e.preventDefault(); close(); });  // Esc, as the browser tells a dialog
  box.addEventListener("click", (e) => {
    const act = e.target.closest("[data-act]")?.dataset.act;
    if (act === "prev") prev();
    else if (act === "next") next();
    else if (act === "pause") setPaused(!paused);
    else if (act === "mute") mute();
    else if (act === "close") close();
  });
  box.requestFullscreen?.().then(() => document.addEventListener("fullscreenchange", left), () => {});
  show();
  music?.play();  // Play was pressed: browsers let sound start now
}

// Tags page: the list follows the filter box as you type.
document.querySelectorAll("form[data-filter]").forEach((form) => {
  const target = document.querySelector(form.dataset.filter);
  let timer, asked = 0;  // asked: the list for what was typed before may come after the one for what is typed now
  const refresh = () => {
    clearTimeout(timer);
    const mine = ++asked;
    timer = setTimeout(async () => {
      const query = new URLSearchParams(new FormData(form)).toString();
      history.replaceState(null, "", `${form.action}?${query}`);
      try {
        const r = await request(`${form.action}?${query}`);
        const html = await r.text();
        if (mine === asked) target.innerHTML = html;
      } catch (err) {
        if (mine === asked) failed(err, t("That didn't load: {why}", { why: err.message }));
      }
    }, 200);
  };
  form.addEventListener("input", refresh);
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    refresh();
  });
});

// Keyboard: ? opens the help, / the search, g then a letter goes to a page (as listed in the help), Esc leaves the box
// being typed in. Anything with data-key="x" is focused (a box) or pressed (a button, a link) by that key, opening
// the panel it is in; data-key-label says what it does in the help. A form with data-refocus="x" presses x again
// once the page has reloaded after saving it, ready for the next one (life events, tags).
const GO = { h: "/home", f: "/", t: "/timeline", m: "/map", p: "/people", a: "/family", o: "/tours", g: "/tags", c: "/cleanup",
             s: "/status", e: "/settings" };
let goNext = 0;

function keyTarget(key) {
  return [...document.querySelectorAll("main [data-key]")].find((el) => el.dataset.key === key && !el.closest("[hidden]"));
}

function pressKey(key) {
  const el = keyTarget(key);
  if (!el) return false;
  for (let d = el.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;
  if (el.closest(".bulk-tools")) bulkTools(el.closest(".select-bar"), true);
  if (el.matches("input, select, textarea")) {
    el.focus();
    el.scrollIntoView({ block: "center" });
    if (el.select && el.type !== "checkbox" && el.type !== "radio") el.select();
  } else {
    el.click();
  }
  return true;
}

function keyLabel(el) {
  return el.dataset.keyLabel || el.getAttribute("aria-label") || el.placeholder || el.textContent.trim();
}

function showHelp() {
  const dialog = document.getElementById("help");
  if (!dialog) return;
  const list = dialog.querySelector("[data-page-keys]");
  list.querySelectorAll("[data-found]").forEach((el) => el.remove());
  const found = new Map();  // what it does -> its keys
  document.querySelectorAll("main [data-key]").forEach((el) => {
    const keys = found.get(keyLabel(el)) ?? [];
    if (!keys.includes(el.dataset.key)) keys.push(el.dataset.key);
    found.set(keyLabel(el), keys);
  });
  for (let [label, keys] of found) {
    if (keys.length > 2 && keys.every((k) => /^\d$/.test(k))) keys = [`${keys[0]}–${keys.at(-1)}`];
    const dt = document.createElement("dt");
    keys.forEach((k) => dt.append(Object.assign(document.createElement("kbd"), { textContent: k })));
    const dd = Object.assign(document.createElement("dd"), { textContent: label });
    dt.dataset.found = dd.dataset.found = "";
    list.append(dt, dd);
  }
  dialog.querySelector("[data-no-keys]").hidden = list.children.length > 0;
  dialog.showModal();
}

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
  if (e.target.closest("input, textarea, select, [contenteditable]")) {
    if (e.key === "Escape" && !e.target.closest("dialog")) e.target.blur();
    return;
  }
  if (e.target.closest("video, audio, dialog")) return;  // ← → seek in a player, Space plays it
  if (e.key.length === 1 && lettersOff()) return;  // keys of one letter or sign, turned off in the help (at the end)
  if (Date.now() < goNext) {
    goNext = 0;
    if (GO[e.key]) {
      e.preventDefault();
      location.href = GO[e.key];
    }
    return;
  }
  if (e.key === "?") showHelp();
  else if (e.key === "/") document.querySelector(".search input")?.focus();
  else if (e.key === "g") goNext = Date.now() + 1500;
  else if (!pressKey(e.key)) return;
  e.preventDefault();
});

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-help]")) showHelp();
});

// The top bar's buttons: ☰ (on a phone, the menu at the side over the page) and the round one (who is signed in,
// with Sign out, and how the site looks). A panel opens on a click and closes on a click anywhere else, on Esc, or as
// the keyboard goes on past it.
const topBar = document.querySelector("header.top");
const phone = matchMedia("(max-width: 760px)");

function openPanel(button) {
  topBar?.querySelectorAll("[data-panel]").forEach((b) => {
    const open = b === button && b.getAttribute("aria-expanded") !== "true";
    b.setAttribute("aria-expanded", String(open));
    const panel = document.getElementById(b.dataset.panel);
    panel.classList.toggle("open", open);
    // the menu comes after the rest of the top bar: the keyboard starts at its first line
    if (open && b.dataset.panel === "menu") panel.querySelector("a[href]")?.focus();
  });
}
document.addEventListener("focusout", (e) => {
  const button = topBar?.querySelector("[data-panel][aria-expanded=true]"), to = e.relatedTarget;
  if (button && to && !button.contains(to) && !document.getElementById(button.dataset.panel).contains(to)) openPanel(null);
});

phone.addEventListener("change", () => openPanel(null));  // no ☰ past a phone's width: the menu is beside the page

// The menu at the side: its words, or its icons alone (the button at its foot), kept in this browser; theme.js puts
// the choice on <html> before the page is drawn.
const SIDE_KEY = "lineagebox-side";
const sideToggle = document.querySelector("[data-side-toggle]");
sideToggle?.setAttribute("aria-pressed", String(document.documentElement.dataset.side === "icons"));
sideToggle?.addEventListener("click", () => {
  const icons = document.documentElement.dataset.side !== "icons";
  if (icons) document.documentElement.dataset.side = "icons";
  else delete document.documentElement.dataset.side;
  sideToggle.setAttribute("aria-pressed", String(icons));
  try {
    if (icons) localStorage.setItem(SIDE_KEY, "icons");
    else localStorage.removeItem(SIDE_KEY);
  } catch { /* kept for this page only */ }
});

document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-panel]");
  if (button) openPanel(button);
  else if (!e.target.closest(".profile-menu.open, nav.open")) openPanel(null);
});
document.addEventListener("keydown", (e) => {  // before the photo page's Esc, which goes back
  const open = topBar?.querySelector("[data-panel][aria-expanded=true]");
  if (e.key !== "Escape" || !open) return;
  e.stopImmediatePropagation();
  openPanel(null);
  open.focus();
}, true);

// Each key is in its button's or box's tooltip (not while such keys are turned off).
if (!lettersOff()) {
  document.querySelectorAll("main [data-key]").forEach((el) => {
    el.title = t("{label} (key {key})", { label: el.title || keyLabel(el), key: el.dataset.key });
  });
}

try {
  const again = sessionStorage.getItem("lineagebox-refocus");
  sessionStorage.removeItem("lineagebox-refocus");
  if (again) pressKey(again);
} catch {}
try {
  const kept = JSON.parse(sessionStorage.getItem(KEYS_PLACE) || "null");
  sessionStorage.removeItem(KEYS_PLACE);
  if (kept?.page === location.pathname) keysKept = kept;
  keysAfterReload(!document.querySelector("[data-later]"));
} catch {}

// ---- Back goes where you came from -----------------------------------------------------------------------------
// A photo opened from a list (a grid, Home's days, a person's faces, a place on the map) remembers that list in this
// tab: Back goes back to it, scrolled to where it was, and ← → step through it where the photo's address doesn't say
// what it is in (Home, the map, recently added). Stepping replaces the photo in the browser's history instead of
// adding to it, so the browser's own Back goes to the list too.
const FROM_KEY = "lineagebox-from";
const STEP_KEY = "lineagebox-step";
function goStep(href) {
  if (!mayLeave()) return;
  try {
    sessionStorage.setItem(STEP_KEY, "1");
    if (document.body.classList.contains("immersive")) sessionStorage.setItem("lineagebox-immersive", "1");
  } catch {}
  location.replace(href);
}
const photoLink = (a) => {
  const url = new URL(a.href, location.href);
  const m = url.origin === location.origin && url.pathname.match(/^\/image\/(\d+)$/);
  return m ? { id: Number(m[1]), href: url.pathname + url.search,
               sha: a.querySelector('img[src^="/t/"]')?.getAttribute("src").slice(3) } : null;
};
document.addEventListener("click", (e) => {
  const link = e.target.closest("a[href]");
  if (!link || link.target === "_blank" || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button > 0) return;
  if (link.closest("[data-viewer]") || !photoLink(link)) return;  // from a photo (stepping, similar photos): kept
  const holder = link.closest("[data-list], .grid, .thumbs, .days, .faces") || link.closest("main") || document.body;
  const seen = new Set();
  const items = [...holder.querySelectorAll("a[href]")].map(photoLink)
    .filter((it) => it && !seen.has(it.id) && seen.add(it.id));
  try {
    sessionStorage.setItem(FROM_KEY, JSON.stringify({ url: location.href, y: scrollY, items: items.slice(0, 3000),
                                                      opened: true }));
  } catch {}
}, true);  // capture: before the map's popups keep the click to themselves
try {  // back on a list without the browser's own Back: where it was scrolled to
  const back = JSON.parse(sessionStorage.getItem("lineagebox-scroll") || "null");
  if (back?.url === location.href) {
    sessionStorage.removeItem("lineagebox-scroll");
    const to = () => scrollTo(0, back.y);
    to();
    addEventListener("load", to, { once: true });
    setTimeout(to, 700);  // parts loaded after the page (Home's days)
  }
} catch {}

document.querySelectorAll("[data-viewer]").forEach((viewer) => {
  let from = null;
  let stepped = false;
  try {
    from = JSON.parse(sessionStorage.getItem(FROM_KEY) || "null");
    stepped = sessionStorage.getItem(STEP_KEY) === "1";
    sessionStorage.removeItem(STEP_KEY);
  } catch {}
  if (!from) return;
  if (from.opened || stepped) {  // this history entry is one step on from the list: the browser's Back goes there
    history.replaceState({ ...(history.state || {}), lbFrom: from.url }, "");
    if (from.opened) {
      from.opened = false;
      try { sessionStorage.setItem(FROM_KEY, JSON.stringify(from)); } catch {}
    }
  }
  if (history.state?.lbFrom === from.url) {
    viewer.querySelectorAll("[data-back]").forEach((a) => {
      a.href = from.url;
      a.addEventListener("click", (e) => {
        e.preventDefault();
        history.back();
      });
    });
  }
  const id = Number(viewer.dataset.image);
  const at = from.items.findIndex((it) => it.id === id);
  if (at < 0 || viewer.querySelector('a[rel="prev"], a[rel="next"]') || from.items.length < 2) return;
  const stage = viewer.querySelector("[data-stage]");
  for (const [rel, item, label, mark] of [["prev", from.items[at - 1], t("Previous photo"), "‹"],
                                          ["next", from.items[at + 1], t("Next photo"), "›"]]) {
    if (!item) continue;
    const step = Object.assign(document.createElement("a"), { className: `step ${rel}`, rel, href: item.href,
                                                              textContent: mark });
    step.setAttribute("aria-label", label);
    stage.append(step);
  }
  const count = viewer.querySelector("[data-count]");
  if (count && !count.textContent.trim()) count.textContent = t("{at} of {all}", { at: num(at + 1), all: num(from.items.length) });
  const ahead = from.items[at + 1]?.sha;
  if (ahead) document.head.append(Object.assign(document.createElement("link"), { rel: "prefetch", href: `/p/${ahead}` }));
});
// A change made on a photo's page can move it in the list it was opened from: a new date moves it in a folder, a year
// or a tag, which go by date. The page comes back from that change with its place as it was (its number, ‹ › to the
// photos that were either side of it, Back to where it was in the list), so going on through a folder carries on from
// there, not from wherever the change put it. Kept only across the reload a change makes (run()), for that one photo.
const PLACE_KEY = "lineagebox-place";
function keepPhotoPlace() {
  const viewer = document.querySelector("[data-viewer]");
  if (!viewer) return;
  const href = (selector) => viewer.querySelector(selector)?.getAttribute("href") ?? null;
  try {
    sessionStorage.setItem(PLACE_KEY, JSON.stringify({
      url: location.href, prev: href('a.step[rel="prev"]'), next: href('a.step[rel="next"]'), back: href("[data-back]"),
      count: viewer.querySelector("[data-count]")?.textContent ?? "" }));
  } catch {}
}
(() => {
  let kept = null;
  try {
    kept = JSON.parse(sessionStorage.getItem(PLACE_KEY) || "null");
    sessionStorage.removeItem(PLACE_KEY);
  } catch {}
  const viewer = document.querySelector("[data-viewer]");
  if (!kept || !viewer || kept.url !== location.href) return;
  const back = viewer.querySelector("[data-back]");
  const moved = { next: viewer.querySelector('a.step[rel="next"]')?.getAttribute("href"), back: back?.getAttribute("href") };
  for (const [rel, mark, label] of [["prev", "‹", t("Previous photo")], ["next", "›", t("Next photo")]]) {
    let link = viewer.querySelector(`a.step[rel="${rel}"]`);
    if (!kept[rel]) {
      link?.remove();
      continue;
    }
    if (!link) {
      link = Object.assign(document.createElement("a"), { className: `step ${rel}`, rel, textContent: mark });
      link.setAttribute("aria-label", label);
      viewer.querySelector("[data-stage]")?.append(link);
    }
    link.setAttribute("href", kept[rel]);
  }
  const count = viewer.querySelector("[data-count]");
  if (count && kept.count) count.textContent = kept.count;
  if (back && kept.back && history.state?.lbFrom === undefined) back.setAttribute("href", kept.back);
  // Remove photo… goes on to the photo that was next, as ›
  document.querySelectorAll("[data-then]").forEach((el) => {
    if (el.dataset.then && [moved.next, moved.back].includes(el.dataset.then)) el.dataset.then = kept.next || kept.back;
  });
})();

document.addEventListener("click", (e) => {  // ‹ › on a photo: in place of this one, not after it
  const link = e.target.closest('[data-viewer] a[rel="prev"], [data-viewer] a[rel="next"]');
  if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.button > 0) return;
  e.preventDefault();
  goStep(link.href);
});

// ---- The photo page (data-viewer): only the photo, zoom, swipe, the faces on it, and the details sheet ------------
// On a phone a swipe steps to the next or previous photo, a tap shows only the photo (another tap brings the rest
// back), pinching or a double tap zooms in (a drag then moves about it), and the details are a sheet at the foot that
// a tap or a swipe on its handle slides up. With a mouse: ‹ › and ← →, a double click or Ctrl and the wheel zoom, ⛶
// shows only the photo. The faces found on it are outlined; one clicked or tapped is named in the details.
function setImmersive(on) {
  document.body.classList.toggle("immersive", on);
  if (on && document.fullscreenEnabled && !document.fullscreenElement) {
    document.documentElement.requestFullscreen?.().catch(() => {});
  } else if (!on && document.fullscreenElement) {
    document.exitFullscreen?.().catch(() => {});
  }
  dispatchEvent(new Event("resize"));
}
document.addEventListener("fullscreenchange", () => {
  if (!document.fullscreenElement && document.querySelector("[data-viewer]")) document.body.classList.remove("immersive");
});

document.querySelectorAll("[data-viewer]").forEach((viewer) => {
  const stage = viewer.querySelector("[data-stage]");
  const zoomBox = viewer.querySelector("[data-zoom]");
  const photo = viewer.querySelector("[data-photo]");
  const boxes = viewer.querySelector("[data-face-boxes]");
  const sheet = viewer.querySelector("[data-sheet]");
  const handle = viewer.querySelector("[data-sheet-toggle]");
  try {
    if (sessionStorage.getItem("lineagebox-immersive")) document.body.classList.add("immersive");
    sessionStorage.removeItem("lineagebox-immersive");
  } catch {}
  viewer.querySelector("[data-full]")?.addEventListener("click", () =>
    setImmersive(!document.body.classList.contains("immersive")));

  // the details sheet (on a phone): its handle's tap or swipe slides it up or down
  const openSheet = (open) => {
    viewer.classList.toggle("sheet-open", open);
    handle?.setAttribute("aria-expanded", open);
    handle?.setAttribute("aria-label", open ? t("Hide the details") : t("Show the details"));
    if (!open && sheet) sheet.scrollTop = 0;
  };
  let grabbed = null, swipedAt = 0;
  handle?.addEventListener("pointerdown", (e) => (grabbed = e.clientY));
  handle?.addEventListener("pointerup", (e) => {
    const dy = grabbed === null ? 0 : e.clientY - grabbed;
    grabbed = null;
    if (Math.abs(dy) > 30) {
      openSheet(dy < 0);
      swipedAt = performance.now();
    }
  });
  handle?.addEventListener("click", () => {
    // a mouse's drag ends in a click, which is the swipe's; a finger's swipe sends none, so the next tap is a tap
    if (performance.now() - swipedAt > 400) openSheet(!viewer.classList.contains("sheet-open"));
  });
  sheet?.addEventListener("focusin", (e) => e.target !== handle && openSheet(true));  // a key that types in it

  // the faces on the photo: the boxes lie over the picture as shown (its element is the picture's own shape)
  const fit = () => {
    if (!boxes || !photo) return;
    Object.assign(boxes.style, { left: `${photo.offsetLeft}px`, top: `${photo.offsetTop}px`,
                                 width: `${photo.offsetWidth}px`, height: `${photo.offsetHeight}px` });
  };
  if (photo) {
    if (photo.complete) fit();
    photo.addEventListener("load", fit);
    addEventListener("resize", fit);
  }
  const facesButton = viewer.querySelector("[data-faces-toggle]");
  const showFaces = (on) => {
    boxes?.classList.toggle("off", !on);
    facesButton?.setAttribute("aria-pressed", on);
  };
  let facesOn = true;
  try { facesOn = localStorage.getItem("lineagebox-faces") !== "off"; } catch {}
  showFaces(facesOn);
  facesButton?.addEventListener("click", () => {
    facesOn = !facesOn;
    showFaces(facesOn);
    try { localStorage.setItem("lineagebox-faces", facesOn ? "on" : "off"); } catch {}
  });
  boxes?.addEventListener("click", (e) => {
    const box = e.target.closest("[data-face-box]");
    const row = box && document.getElementById(`f${box.dataset.faceBox}`);
    if (!row) return;
    for (let d = row.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;  // a crowd's fold
    openSheet(true);
    row.scrollIntoView({ block: "center", behavior: "smooth" });
    row.classList.add("lit");
    setTimeout(() => row.classList.remove("lit"), 2500);
    const input = row.querySelector(":scope > form input[name=name]");
    if (input) input.focus({ preventScroll: true });
    else row.querySelector('[data-toggle][aria-expanded="false"]')?.click();  // named: Fix, to say who it is instead
  });

  // a Live Photo: its clip plays over the still, where the still is, and is gone when it ends (data-live-clip, its
  // address: data-live is a part of the page fetched again as it changes)
  viewer.querySelector("[data-live-clip]")?.addEventListener("click", (e) => {
    if (!photo || zoomBox.querySelector("video.live")) return;
    const clip = Object.assign(document.createElement("video"),
      { src: e.currentTarget.dataset.liveClip, autoplay: true, playsInline: true, className: "live" });
    Object.assign(clip.style, { left: `${photo.offsetLeft}px`, top: `${photo.offsetTop}px`,
                                width: `${photo.offsetWidth}px`, height: `${photo.offsetHeight}px` });
    const done = () => clip.remove();
    clip.addEventListener("ended", done);
    clip.addEventListener("error", done);
    clip.addEventListener("click", done);
    zoomBox.append(clip);
  });

  if (!photo) return;
  // zoom and move about: the stage's content is scaled from its top left corner, then moved by x, y
  stage.style.touchAction = "none";
  let scale = 1, x = 0, y = 0;
  const apply = (smooth) => {
    zoomBox.style.transition = smooth ? "transform .2s" : "none";
    zoomBox.style.transform = scale === 1 ? "" : `translate(${x}px, ${y}px) scale(${scale})`;
    viewer.classList.toggle("zoomed", scale > 1);
  };
  const clamp = () => {
    x = Math.min(0, Math.max(stage.clientWidth * (1 - scale), x));
    y = Math.min(0, Math.max(stage.clientHeight * (1 - scale), y));
  };
  const zoomAt = (px, py, to) => {  // px, py: a point on the stage, which stays where it is
    const cx = (px - x) / scale, cy = (py - y) / scale;
    scale = to;
    x = px - cx * scale;
    y = py - cy * scale;
    if (scale <= 1.02) [scale, x, y] = [1, 0, 0];
    clamp();
  };
  const pointers = new Map();
  let start = null;   // one finger (or the mouse) down: where, on a face or not, and where the photo was
  let pinch = null;   // two fingers: how far apart, and the zoom then
  let lastTap = -Infinity, tapTimer = 0;
  let swallow = false;  // the click that ends a swipe, a drag or a pinch begun on a face doesn't open that face
  const grab = (id) => { try { stage.setPointerCapture?.(id); } catch {} };  // one already lifted can't be
  const dragged = () => {
    swallow = true;
    setTimeout(() => (swallow = false), 400);
  };
  stage.addEventListener("click", (e) => {
    if (!swallow || !e.target.closest(".face-box")) return;
    swallow = false;
    e.preventDefault();
    e.stopPropagation();
  }, true);
  const local = (e) => {
    const r = stage.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top];
  };
  const middle = () => {
    const [a, b] = [...pointers.values()];
    return { d: Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY) || 1,
             at: local({ clientX: (a.clientX + b.clientX) / 2, clientY: (a.clientY + b.clientY) / 2 }) };
  };
  stage.addEventListener("pointerdown", (e) => {
    // a face lies over much of a portrait: a swipe or a pinch may begin on one, while a tap on it is the face's own,
    // so the stage takes the finger only once it moves or a second one comes down
    const face = !!e.target.closest(".face-box");
    if (e.target.closest("a, button:not(.face-box), video, .note") || (e.pointerType === "mouse" && e.button !== 0)) return;
    swallow = false;
    if (!face) grab(e.pointerId);
    pointers.set(e.pointerId, e);
    if (pointers.size === 1) {
      start = { x: e.clientX, y: e.clientY, ox: x, oy: y, moved: false, face };
    } else if (pointers.size === 2) {
      pointers.forEach((_, id) => grab(id));
      const m = middle();
      pinch = { d: m.d, at: m.at, scale, ox: x, oy: y };
      start = null;
    }
  });
  stage.addEventListener("pointermove", (e) => {
    if (!pointers.has(e.pointerId)) return;
    // a mouse that pressed a face, and was let go outside the photo: it holds nothing any more
    if (e.pointerType === "mouse" && !e.buttons) {
      pointers.delete(e.pointerId);
      start = null;
      return;
    }
    pointers.set(e.pointerId, e);
    if (pinch && pointers.size === 2) {
      const m = middle();
      const to = Math.min(5, Math.max(1, pinch.scale * m.d / pinch.d));
      // what was under the fingers when they came down stays under them
      const cx = (pinch.at[0] - pinch.ox) / pinch.scale, cy = (pinch.at[1] - pinch.oy) / pinch.scale;
      scale = to;
      x = m.at[0] - cx * scale;
      y = m.at[1] - cy * scale;
      clamp();
      apply(false);
      return;
    }
    if (!start) return;
    const dx = e.clientX - start.x, dy = e.clientY - start.y;
    if (!start.moved && Math.abs(dx) + Math.abs(dy) > 8) {
      start.moved = true;
      // (a mouse's drag does nothing on a photo that isn't zoomed: there an unsteady click on a face is still one)
      if (start.face && (scale > 1 || e.pointerType !== "mouse")) grab(e.pointerId);
    }
    if (scale > 1) {
      x = start.ox + dx;
      y = start.oy + dy;
      clamp();
      apply(false);
    } else if (e.pointerType !== "mouse" && start.moved && Math.abs(dx) > Math.abs(dy)) {
      zoomBox.style.transition = "none";
      zoomBox.style.transform = `translateX(${dx}px)`;  // the photo follows the finger
    }
  });
  const end = (e) => {
    if (!pointers.delete(e.pointerId)) return;
    if (pinch) {
      dragged();
      if (pointers.size < 2) {
        pinch = null;
        if (scale <= 1.02) [scale, x, y] = [1, 0, 0];
        apply(true);
      }
      return;
    }
    const s0 = start;
    start = null;
    if (!s0) return;
    const dx = e.clientX - s0.x, dy = e.clientY - s0.y;
    if (e.type === "pointercancel") return apply(true);
    if (s0.face && !s0.moved) return;  // a tap on a face: its click names it (boxes, above)
    if (s0.face && (scale > 1 || e.pointerType !== "mouse")) dragged();
    if (scale === 1 && s0.moved) {
      const link = Math.abs(dx) > 60 && Math.abs(dx) > 1.5 * Math.abs(dy) && e.pointerType !== "mouse"
        && viewer.querySelector(`a[rel="${dx < 0 ? "next" : "prev"}"]`);
      if (link) {
        zoomBox.style.transition = "transform .15s";
        zoomBox.style.transform = `translateX(${dx < 0 ? -100 : 100}vw)`;
        if (storyUnsent()) setTimeout(() => apply(true), 300);  // asked first, and stayed: the photo comes back
        return goStep(link.href);
      }
      return apply(true);  // nothing that way: it springs back
    }
    if (s0.moved) return;  // moved about a zoomed photo
    // a tap or click: two close together zoom in there, or out; a finger's tap alone shows only the photo
    const now = performance.now();
    if (now - lastTap < 300) {
      clearTimeout(tapTimer);
      lastTap = 0;
      if (scale > 1) [scale, x, y] = [1, 0, 0];
      else zoomAt(...local(e), 2.5);
      return apply(true);
    }
    lastTap = now;
    if (e.pointerType !== "mouse") {
      tapTimer = setTimeout(() => setImmersive(!document.body.classList.contains("immersive")), 300);
    }
  };
  stage.addEventListener("pointerup", end);
  stage.addEventListener("pointercancel", end);
  stage.addEventListener("wheel", (e) => {  // Ctrl and the wheel, or a trackpad's pinch
    if (!e.ctrlKey) return;
    e.preventDefault();
    zoomAt(...local(e), Math.min(5, Math.max(1, scale * Math.exp(-e.deltaY / 200))));
    apply(false);
  }, { passive: false });
  addEventListener("resize", () => {
    [scale, x, y] = [1, 0, 0];
    apply(false);
  });
});

// Tick-photos bar: Download sends the ticked photos' ids as a plain form, and the browser saves the zip it gets back.
document.addEventListener("click", (e) => {
  const button = e.target.closest("button[data-download]");
  if (!button) return;
  const ids = tickedIds(button.closest("form"));  // with those ticked further down the list or on its other pages
  if (!ids.length) return notice(t("Tick the photos to download first."), { error: true });
  const most = Number(button.dataset.most);  // one zip holds so many (common.ZIP_MOST): never fewer than were ticked
  if (most && ids.length > most) {
    return notice(t("That's {n} photos: one download holds at most {most}. Tick fewer, and download them in parts.",
      { n: num(ids.length), most: num(most) }), { error: true });
  }
  const form = Object.assign(document.createElement("form"), { method: "post", action: "/download" });
  ids.forEach((id) => form.append(Object.assign(document.createElement("input"), { type: "hidden", name: "image", value: id })));
  document.body.append(form);
  form.submit();
  form.remove();
  bulkTools(button.closest(".select-bar"), false);
});

// Upload page: files and folders dropped or picked go up 3 at a time, each as the body of its own request (so a big
// video is never held in memory), with a bar for each. XMLHttpRequest, because fetch can't tell how far an upload is.
document.querySelectorAll("[data-upload]").forEach((zone) => {
  const list = zone.querySelector("[data-upload-list]");
  const status = zone.querySelector("[data-upload-status]");
  const folder = zone.querySelector('input[name="folder"]');
  const queue = [];
  let running = 0, left = 0, done = 0, failed = 0, there = 0;

  const show = () => {
    const more = (there ? t(", {n} already here", { n: there }) : "")
      + (failed ? t(", {n} not taken", { n: failed }) : "");
    status.textContent = left
      ? t("{done} uploaded, {left} to go", { done, left }) + more + "…"
      : t("{done} uploaded", { done }) + more + (done ? t(". They show here once the worker has read them.") : ".");
  };
  const into = () => folder.value.trim();  // the folder typed as files are picked: theirs, whatever is typed after
  const send = ({ file, path, item, folder }) => {
    running++;
    const bar = item.querySelector("progress");
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/upload?${new URLSearchParams({ path, folder })}`);
    xhr.setRequestHeader("X-Requested-With", "lineagebox");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) bar.value = e.loaded / e.total; };
    item.classList.remove("failed");
    item.querySelector("button")?.remove();
    xhr.onload = () => {
      let answer = {};
      try { answer = JSON.parse(xhr.responseText); } catch {}
      const detail = answer.detail ?? "";
      if (xhr.status === 200 && answer.already) {  // the same file sent before: kept once
        there++;
        item.classList.add("ok");
        bar.value = 1;
        item.querySelector("small").textContent = t("already here");
      } else if (xhr.status === 200) { done++; item.classList.add("ok"); bar.value = 1; }
      else fail(item, detail || t("didn't work ({status})", { status: xhr.status }), xhr.status >= 500 || [408, 429].includes(xhr.status));
    };
    xhr.onerror = () => fail(item, t("the connection dropped"), true);
    xhr.onloadend = () => { running--; left--; show(); next(); };
    xhr.send(file);
  };
  // A file that wasn't taken for a reason that may pass (the connection, a busy server) can be sent again.
  const fail = (item, why, again) => {
    failed++;
    item.classList.add("failed");
    item.querySelector("small").textContent = why;
    if (!again) return;
    const retry = Object.assign(document.createElement("button"), { type: "button", className: "quiet",
                                                                    textContent: t("Try again") });
    retry.addEventListener("click", () => {
      failed--;
      left++;
      item.querySelector("small").textContent = "";
      queue.push(item.upload);
      show();
      next();
    });
    item.append(retry);
  };
  const next = () => { while (running < 3 && queue.length) send(queue.shift()); };
  const add = (file, path, folder) => {
    const item = document.createElement("li");
    item.append(Object.assign(document.createElement("span"), { textContent: folder ? `${folder} / ${path}` : path }),
                Object.assign(document.createElement("progress"), { max: 1, value: 0, title: t("Sending {path}", { path }) }),
                document.createElement("small"));
    list.prepend(item);
    item.upload = { file, path, item, folder };
    queue.push(item.upload);
    left++;
    show();
    next();
  };
  // a dropped folder: every file in it, with its path, however deep (a folder's entries come a batch at a time)
  const walk = async (entry, path, folder) => {
    if (entry.isFile) return new Promise((ok) => entry.file((f) => { add(f, path + f.name, folder); ok(); }, ok));
    const reader = entry.createReader();
    for (;;) {
      const batch = await new Promise((ok) => reader.readEntries(ok, () => ok([])));
      if (!batch.length) break;
      for (const child of batch) await walk(child, `${path}${entry.name}/`, folder);
    }
  };
  zone.querySelectorAll("[data-pick]").forEach((input) => input.addEventListener("change", () => {
    [...input.files].forEach((f) => add(f, f.webkitRelativePath || f.name, into()));
    input.value = "";
  }));
  const drop = zone.querySelector("[data-drop]");
  drop.addEventListener("dragover", (e) => { e.preventDefault(); drop.classList.add("over"); });
  drop.addEventListener("dragleave", () => drop.classList.remove("over"));
  drop.addEventListener("drop", (e) => {
    e.preventDefault();
    drop.classList.remove("over");
    const entries = [...e.dataTransfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean);
    if (entries.length) entries.forEach((entry) => walk(entry, "", into()));
    else [...e.dataTransfer.files].forEach((f) => add(f, f.name, into()));
  });
  addEventListener("beforeunload", (e) => { if (left) e.preventDefault(); });  // leaving mid-upload asks first
});

// Slideshow music (music.html): each track picked goes as a request's body of its own, one after another.
document.getElementById("music-upload")?.addEventListener("click", async () => {
  const files = [...document.getElementById("music-file").files], note = document.getElementById("music-note");
  if (!files.length) { note.textContent = t("Pick a file first."); return; }
  for (const [n, file] of files.entries()) {
    note.textContent = t("Adding {name} ({n} of {count})…", { name: file.name, n: n + 1, count: files.length });
    let r, result = {};
    try {
      r = await fetch(`/api/music?name=${encodeURIComponent(file.name)}`, {
        method: "POST", body: file, headers: { "X-Requested-With": "lineagebox", "Content-Type": "application/octet-stream" } });
      try { result = JSON.parse(await r.text()); } catch {}
    } catch {
      note.textContent = t("The file didn't get through: check the connection and try again.");
      return;
    }
    if (!r.ok) { note.textContent = result.detail || t("That didn't work ({status}).", { status: r.status }); return; }
  }
  location.reload();
});

// Family page: a GEDCOM file to bring in goes as the request's body; the matches are then shown for checking.
document.getElementById("gedcom-upload")?.addEventListener("click", async () => {
  const file = document.getElementById("gedcom-file").files[0], note = document.getElementById("gedcom-note");
  if (!file) { note.textContent = t("Pick a file first."); return; }
  note.textContent = t("Reading it and looking for who is who…");
  let r, result = {};
  try {
    r = await fetch(`/api/family/import?name=${encodeURIComponent(file.name)}`, {
      method: "POST", body: file, headers: { "X-Requested-With": "lineagebox", "Content-Type": "application/octet-stream" } });
    try { result = JSON.parse(await r.text()); } catch {}  // a proxy's error page, say
  } catch {
    note.textContent = t("The file didn't get through: check the connection and try again.");
    return;
  }
  if (r.ok && result.go) location.href = result.go;
  else note.textContent = result.detail || t("That didn't work ({status}).", { status: r.status });
});

// Settings: the menu at the side shows one part of the page at a time (each a data-part). Which one the address's #
// says: the part holding that panel or heading (#https, #add, as other pages link to them), else the first part. Its
// link in the menu is marked. Without this script every part shows, one under another, and the menu's links jump to
// them.
const settingsParts = [...document.querySelectorAll("[data-part]")];

function showSettingsPart(e) {  // e: the # changed (a link in the menu); none: the page opened
  if (!settingsParts.length) return;
  let id = "";
  try { id = decodeURIComponent(location.hash.slice(1)); } catch {}
  const target = id ? document.getElementById(id) : null;
  const part = target?.closest("[data-part]") ?? settingsParts[0];
  settingsParts.forEach((p) => (p.hidden = p !== part));
  // inside a folded part of a panel (Address and HTTPS: a free address, a name of your own): unfolded
  for (let d = target?.closest("details"); d; d = d.parentElement?.closest("details")) d.open = true;
  document.querySelectorAll(".settings-nav a[href^='/settings#']").forEach((link) => {
    const its = document.getElementById(link.hash.slice(1))?.closest("[data-part]");
    if (its === part) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  if (!target || (e && target === part.firstElementChild)) {
    if (e) scrollTo(0, 0);  // a part picked in the menu shows from the top
  } else {
    target.scrollIntoView();  // as the browser does for a #, now that its part shows (#https, #add)
  }
}
showSettingsPart();
addEventListener("hashchange", showSettingsPart);

// Back from Sign in with Google through ourplace.here (google_relay.html): Google's token is after the #, which no
// server sees; it is taken off the address at once, and posted here to be checked (routes/signin.py)
document.querySelectorAll("[data-google-relay]").forEach((box) => {
  const got = new URLSearchParams(location.hash.slice(1));
  history.replaceState(null, "", location.pathname);
  post("/auth/google/relay", { id_token: got.get("id_token") ?? "", state: got.get("state") ?? "",
                               error: got.get("error") ?? "" })
    .then((result) => location.replace(result.go || "/"))
    .catch((err) => {
      const problem = box.querySelector("[data-relay-problem]");
      problem.textContent = err.message;
      problem.hidden = false;
    });
});

// Pointing at a photo or a face for a moment (PEEK_AFTER ms: Settings → Browsing, on <body>) shows the whole photo
// larger beside it: what is around a face tells who it is, without opening the photo. Once one shows, the next photo
// pointed at shows at once; moving off, scrolling, clicking or a key puts it away. It never takes the pointer, so ↗
// and × stay clickable under it. On touch screens, where nothing is pointed at, holding a finger on a face for a moment
// shows its photo until the finger is lifted (the tap it would have been does nothing). Not when the setting is 0;
// covers (folders, memories, suggested tours) are left alone.
const PEEK_AFTER = Number(document.body.dataset.hoverPreview ?? 500);
const PEEK_WARM = 400;  // ms after one is put away in which the next shows without waiting
const PEEK_HOLD = 450;  // ms a finger is held on a face before its photo shows
if (PEEK_AFTER > 0) {
  const fine = matchMedia("(hover: hover) and (pointer: fine)").matches;
  const skip = ".folder-card, .memory, .suggestion, .player, .peek, [data-no-preview]";
  const peek = document.createElement("div");
  peek.className = "peek";
  peek.hidden = true;
  peek.setAttribute("aria-hidden", "true");
  peek.innerHTML = '<div class="peek-in"><img alt=""><span class="peek-face"></span></div>';
  document.body.append(peek);
  const inner = peek.firstElementChild;
  const pic = inner.querySelector("img");
  const mark = inner.querySelector(".peek-face");
  const faces = new Map();  // face id -> what /api/faces/{id}/photo said
  let at = null;  // {holder, img} pointed at
  let timer = 0;
  let warm = 0;
  let turn = 0;  // which showing is current: a picture that loads late for an earlier one is dropped

  const pointedAt = (node) => {
    const holder = node?.closest?.(".tile, .face, img");
    const img = holder?.matches("img") ? holder : holder?.querySelector("img");
    if (!img || img.closest(skip) || !/^\/(t|face)\//.test(img.getAttribute("src") || "")) return null;
    return { holder, img };
  };
  const about = async (img) => {
    const src = img.getAttribute("src");
    let m = src.match(/^\/t\/(\w+)/);
    if (m) return { full: `/p/${m[1]}`, low: src, w: img.naturalWidth, h: img.naturalHeight };
    m = src.match(/^\/face\/(\d+)/);
    if (!m) return null;
    if (!faces.has(m[1])) {
      faces.set(m[1], fetch(`/api/faces/${m[1]}/photo`).then((r) => (r.ok ? r.json() : null)).catch(() => null));
    }
    const f = await faces.get(m[1]);
    return f && { full: f.src, low: f.thumb, box: f.box, w: f.width, h: f.height };
  };
  const place = (rect, w, h) => {  // beside what is pointed at, on the side with more room; w, h: as shown
    const edge = 12;
    const gap = 16;
    const right = innerWidth - rect.right - gap - edge;
    const left = rect.left - gap - edge;
    const scale = Math.min(Math.min(innerWidth * 0.55, 1000) / w, (innerHeight * 0.8) / h, Math.max(right, left, 320) / w);
    const pw = Math.round(w * scale);
    const ph = Math.round(h * scale);
    const x = right >= left ? rect.right + gap : rect.left - gap - pw;
    peek.style.left = `${Math.max(edge, Math.min(x, innerWidth - pw - edge))}px`;
    peek.style.top = `${Math.max(edge, Math.min(rect.top + rect.height / 2 - ph / 2, innerHeight - ph - edge))}px`;
    peek.style.width = `${pw}px`;
    peek.style.height = `${ph}px`;
    return [pw, ph];
  };
  const show = async (t) => {
    const mine = ++turn;
    const info = await about(t.img);
    if (!info || mine !== turn) return;
    let { w, h } = info;
    if (!w || !h) {  // its shape isn't known: from the picture itself
      const probe = new Image();
      probe.src = info.low || info.full;
      try {
        await probe.decode();
      } catch {
        return;
      }
      if (mine !== turn) return;
      [w, h] = [probe.naturalWidth, probe.naturalHeight];
    }
    const turned = Number(t.img.className.match(/\bturn-(90|180|270)\b/)?.[1] || 0);  // Turned photos: as turned
    const across = turned === 90 || turned === 270;
    const [pw, ph] = place(t.holder.getBoundingClientRect(), across ? h : w, across ? w : h);
    inner.style.width = `${across ? ph : pw}px`;
    inner.style.height = `${across ? pw : ph}px`;
    inner.style.transform = `translate(-50%, -50%) rotate(${turned}deg)`;
    mark.hidden = !info.box;
    if (info.box) {
      const [x1, y1, x2, y2] = info.box;
      Object.assign(mark.style, { left: `${x1 * 100}%`, top: `${y1 * 100}%`, width: `${(x2 - x1) * 100}%`,
                                  height: `${(y2 - y1) * 100}%` });
    }
    if (info.low) pic.src = info.low;  // the small picture at once, the large one once it is in
    else pic.removeAttribute("src");
    peek.hidden = false;
    const big = new Image();
    big.src = info.full;
    big.decode().then(() => mine === turn && (pic.src = info.full)).catch(() => {});
  };
  const hide = (cold) => {
    clearTimeout(timer);
    turn++;
    warm = cold || peek.hidden ? 0 : performance.now() + PEEK_WARM;
    peek.hidden = true;
    at = null;
  };
  if (fine) {
    document.addEventListener("mouseover", (e) => {
      if (e.buttons) return;  // a button held: dragging (an album's photo into place, a pin), not looking
      const t = pointedAt(e.target);
      if (!t || t.holder === at?.holder) return;
      clearTimeout(timer);
      at = t;
      if (!peek.hidden || performance.now() < warm) show(t);
      else timer = setTimeout(() => show(t), PEEK_AFTER);
    });
    document.addEventListener("mouseout", (e) => {
      if (!at || at.holder.contains(e.relatedTarget) || pointedAt(e.relatedTarget)) return;  // within, or on to another
      hide(false);
    });
  } else {
    let held = false;  // a face's photo shown by holding a finger on it
    document.addEventListener("touchstart", (e) => {
      const t = pointedAt(e.target);
      clearTimeout(timer);
      held = false;
      if (!t || !t.img.getAttribute("src").startsWith("/face/")) return;
      timer = setTimeout(() => { held = true; show(t); }, PEEK_HOLD);
    }, { passive: true });
    document.addEventListener("touchmove", () => clearTimeout(timer), { passive: true });
    document.addEventListener("touchend", (e) => {
      clearTimeout(timer);
      if (!held) return;
      held = false;
      if (e.cancelable) e.preventDefault();  // only a look: the face isn't opened or ticked
      hide(true);
    });
    document.addEventListener("contextmenu", (e) => { if (pointedAt(e.target)?.img.src.includes("/face/")) e.preventDefault(); });
  }
  for (const type of ["scroll", "mousedown", "keydown", "blur"]) addEventListener(type, () => hide(true), { capture: true, passive: true });
}

// Home's row of memories: ‹ › scroll it by what shows of it.
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-scroll]");
  const row = button && document.querySelector(button.dataset.scroll);
  if (row) row.scrollBy({ left: Number(button.dataset.by || 1) * row.clientWidth * 0.9, behavior: "smooth" });
});

// Folded groups on the Family page and the Timeline's years (details with data-glance): pointing at one's heading for
// a moment shows its cards floating over what follows, so one can be clicked without unfolding it, and moving off puts
// them away. A click on the heading keeps it unfolded, and another folds it again; on touch screens a tap does that. A
// link in the heading (a Timeline year) is followed as usual.
const GLANCE_AFTER = 250;   // ms pointing at a heading before its cards show
const GLANCE_LINGER = 300;  // ms off it before they go: time to cross a gap, or to come back
if (matchMedia("(hover: hover) and (pointer: fine)").matches) {
  const putAway = (group) => {
    group.classList.remove("glancing");
    group.open = false;
  };
  document.querySelectorAll("details[data-glance]").forEach((group) => {
    const heading = group.querySelector(":scope > summary");
    let opening = 0;
    let closing = 0;
    heading.addEventListener("mouseenter", () => {
      if (group.open) return;
      opening = setTimeout(() => {
        document.querySelectorAll("details.glancing").forEach((other) => other !== group && putAway(other));
        group.classList.add("glancing");
        group.open = true;
      }, GLANCE_AFTER);
    });
    heading.addEventListener("mouseleave", () => clearTimeout(opening));
    group.addEventListener("mouseenter", () => clearTimeout(closing));
    group.addEventListener("mouseleave", () => {
      clearTimeout(opening);
      if (group.classList.contains("glancing")) closing = setTimeout(() => putAway(group), GLANCE_LINGER);
    });
    heading.addEventListener("click", (e) => {
      clearTimeout(opening);
      // folded or unfolded for good, or a link: the click does as usual
      if (!group.classList.contains("glancing") || e.target.closest("a[href]")) return;
      e.preventDefault();  // showing for a moment: now it stays
      group.classList.remove("glancing");
    });
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") document.querySelectorAll("details.glancing").forEach(putAway);
  });
}

// The whole line down from one ancestor (family_tree.html): the tree on a sheet in a frame. Dragging moves it (so do
// the arrow keys, the frame focused); the wheel, a pinch and the buttons (+ − 0) zoom. A click on someone (not at the
// end of a drag) shows their line (data-line, from family.lines): the tree glides onto them and marks them, or, for
// someone who married in, the tree of the family they come from comes in around them, and Back goes to the one before.
// A double click, or a click on the one marked, opens their page. It starts with all of the tree if that is still
// readable, else its top at a readable size; or on the person asked for (data-person), marked.
const treeFrame = document.querySelector("[data-pan-zoom]");
if (treeFrame) {
  const sheet = treeFrame.firstElementChild;
  const READABLE = 0.6;  // the smallest zoom it starts at, and that a click on someone brings them to
  const MOST = 3;
  const EDGE = 16;       // px around the tree when all of it shows
  const KEEP = 60;       // px of the tree that always stay in the frame
  const GLIDE = matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : 450;  // ms a move onto someone takes
  const DOUBLE = 250;    // ms a click waits, to be told from the first of a double click
  let scale = 1;
  let x = 0;
  let y = 0;
  treeFrame.classList.add("panning");  // without this script the frame just scrolls
  const across = () => sheet.offsetWidth;  // as laid out, before zooming
  const down = () => sheet.offsetHeight;
  const fitScale = () => Math.min(1, (treeFrame.clientWidth - 2 * EDGE) / across(),
                                  (treeFrame.clientHeight - 2 * EDGE) / down());
  const show = () => {
    x = Math.min(treeFrame.clientWidth - KEEP, Math.max(KEEP - across() * scale, x));
    y = Math.min(treeFrame.clientHeight - KEEP, Math.max(KEEP - down() * scale, y));
    sheet.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
  };
  let gliding;
  const glide = () => {  // the next show() moves the sheet there smoothly, and it fades in if it was faded out
    if (!GLIDE) return;
    sheet.style.transition = `transform ${GLIDE}ms ease, opacity ${GLIDE}ms ease`;
    clearTimeout(gliding);
    gliding = setTimeout(() => (sheet.style.transition = ""), GLIDE);
  };
  const still = () => {  // a glide stops where it has got to, to be dragged or zoomed from there
    if (!sheet.style.transition) return;
    const m = new DOMMatrix(getComputedStyle(sheet).transform);
    sheet.style.transition = "";
    [x, y, scale] = [m.e, m.f, m.a];
    show();
  };
  const zoomAt = (factor, px, py) => {  // px, py: the point that stays put, from the frame's corner
    still();
    const s = Math.min(MOST, Math.max(Math.min(0.25, fitScale()), scale * factor));
    x = px - ((px - x) * s) / scale;
    y = py - ((py - y) * s) / scale;
    scale = s;
    show();
  };
  const fit = () => {
    still();
    scale = fitScale();
    x = (treeFrame.clientWidth - across() * scale) / 2;
    y = Math.max(EDGE, (treeFrame.clientHeight - down() * scale) / 2);
    show();
  };
  const spot = (card) => {  // the middle of a card on the sheet, before zooming (the sheet not gliding)
    const s = sheet.getBoundingClientRect();
    const c = card.getBoundingClientRect();
    return [(c.left + c.width / 2 - s.left) / scale, (c.top + c.height / 2 - s.top) / scale];
  };
  const onto = (card, size = 1) => {  // that card at that size, across the middle and a third of the way down (or the
    // tree in the middle, if it fits across; its top at the top, if they are near it)
    const [cx, cy] = spot(card);
    scale = size;
    x = across() * size <= treeFrame.clientWidth ? (treeFrame.clientWidth - across() * size) / 2
      : treeFrame.clientWidth / 2 - cx * size;
    y = Math.min(EDGE, treeFrame.clientHeight / 3 - cy * size);
    show();
  };
  let marked = null;  // the card marked: a click on it opens their page
  // on one person's bloodline (a click: theirs) or everyone on one chart, the tree stays so
  const lineLink = (card) => `/family/tree?root=${card.dataset.line}&person=${card.dataset.id}`
    + (treeFrame.dataset.mode ? `&${treeFrame.dataset.mode}=1` : "");
  const mark = (card) => {
    if (marked?.isConnected) {
      marked.classList.remove("here");
      marked.href = lineLink(marked);
      marked.title = marked.dataset.was ?? "";
    }
    marked = card;
    if (!card) return;
    card.classList.add("here");
    card.dataset.was = card.title;
    card.href = `/person/${card.dataset.id}`;
    card.title = t("Open {name}'s page", { name: card.querySelector(".name")?.textContent || "" });
  };
  const start = () => {
    const wanted = treeFrame.dataset.person && sheet.querySelector(`a.fcard[data-id="${treeFrame.dataset.person}"]`);
    mark(wanted || null);
    if (wanted) {
      onto(wanted);
    } else if (fitScale() >= READABLE) {
      fit();
    } else {
      scale = READABLE;
      x = (treeFrame.clientWidth - across() * scale) / 2;  // the top of the tree, in the middle
      y = EDGE;
      show();
    }
  };
  start();
  addEventListener("resize", show);

  // Another line's tree, from its page (doc): it fades in around the one clicked (card), who glides from where they
  // were to the middle, while the tree they were in fades out going along with them. No card after Back or Forward.
  const treeOf = (url) => fetch(url).then((r) => {
    if (!r.ok) throw new Error(String(r.status));
    return r.text();
  }).then((html) => new DOMParser().parseFromString(html, "text/html"));
  const arrive = (doc, card) => {
    const frame = doc.querySelector("[data-pan-zoom]");
    const came = frame?.querySelector(".tree-sheet");
    if (!came) throw new Error("no tree");  // signed out, say: the page itself shows why
    still();
    const focused = sheet.contains(document.activeElement);
    const before = card?.isConnected ? [x, y, ...spot(card)] : null;
    const leaving = sheet.cloneNode(true);
    leaving.classList.add("leaving");
    leaving.inert = true;
    sheet.before(leaving);
    sheet.replaceChildren(...came.childNodes);
    sheet.className = came.className;  // a chart is laid out to a size of its own (family.chart)
    sheet.style.width = came.style.width;
    sheet.style.height = came.style.height;
    for (const part of ["nav.crumbs h1", ".tree-mode", "[data-tree-hints]"]) {  // whose bloodline, and what is shown
      const was = document.querySelector(part);
      const now = doc.querySelector(part);
      if (was && now) was.replaceWith(document.importNode(now, true));
    }
    treeFrame.dataset.root = frame.dataset.root;
    if (frame.dataset.person) treeFrame.dataset.person = frame.dataset.person;
    else delete treeFrame.dataset.person;
    const here = before && sheet.querySelector(`a.fcard[data-id="${card.dataset.id}"]`);
    const [cx, cy] = here ? spot(here) : [0, 0];
    sheet.style.opacity = "0";
    if (here) {  // where they were
      x = before[0] + (before[2] - cx) * scale;
      y = before[1] + (before[3] - cy) * scale;
      show();
    }
    void sheet.offsetWidth;  // that is where both start from
    glide();
    sheet.style.opacity = "";
    if (GLIDE) leaving.style.transition = `transform ${GLIDE}ms ease, opacity ${GLIDE * 0.6}ms ease`;
    if (here) {
      mark(here);
      onto(here, Math.max(scale, READABLE));
      leaving.style.transform = `translate(${x + (cx - before[2]) * scale}px, ${y + (cy - before[3]) * scale}px) `
        + `scale(${scale})`;
    } else {
      start();
    }
    leaving.style.opacity = "0";
    setTimeout(() => leaving.remove(), GLIDE);
    if (focused) (here || treeFrame).focus({ preventScroll: true });
    const pick = document.querySelector(".tree-pick select");
    const picked = doc.querySelector(".tree-pick select");
    if (pick && picked) {
      pick.replaceChildren(...picked.childNodes);
      pick.value = treeFrame.dataset.root;
    }
    const picture = document.querySelector("[data-tree-picture]");
    const named = doc.querySelector("[data-tree-picture]");
    if (picture && named) picture.dataset.file = named.dataset.file;
    document.title = doc.title;
  };
  let waiting;  // the click waiting to be told from a double click
  let asked = 0;  // which tree was asked for last: one that comes after it is left out
  treeFrame.addEventListener("click", (e) => {
    const card = e.target.closest("a.fcard[data-id]");
    if (!card || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;  // a new tab or window, as usual
    e.preventDefault();
    clearTimeout(waiting);
    if (e.detail >= 2 || card === marked) {
      location.href = `/person/${card.dataset.id}`;
      return;
    }
    const url = lineLink(card);
    const ticket = ++asked;
    const other = card.dataset.line !== treeFrame.dataset.root ? treeOf(url) : null;  // asked for now: here sooner
    other?.catch(() => {});  // a double click leaves it unused
    waiting = setTimeout(() => {
      if (!other) {
        still();
        glide();
        onto(card, Math.max(scale, READABLE));
        mark(card);
        treeFrame.dataset.person = card.dataset.id;
        history.replaceState(history.state, "", url);
        document.querySelectorAll(".tree-mode a").forEach((a) => {  // One line, Everyone connected: around them too
          const to = new URL(a.href);
          to.searchParams.set("person", card.dataset.id);
          a.href = to.pathname + to.search;
        });
        return;
      }
      treeFrame.classList.add("loading");
      other.then((doc) => {
        if (ticket !== asked) return;
        arrive(doc, card);
        history.pushState(null, "", url);
      }).catch(() => ticket === asked && (location.href = url))
        .finally(() => treeFrame.classList.remove("loading"));
    }, DOUBLE);
  });
  addEventListener("popstate", () => {  // Back or Forward to another line's tree
    if ((new URLSearchParams(location.search).get("root") ?? "") === treeFrame.dataset.root) return;
    const ticket = ++asked;
    treeOf(location.href).then((doc) => ticket === asked && arrive(doc, null)).catch(() => location.reload());
  });

  const pointers = new Map();  // pointer id -> [x, y], last seen
  let from = null;      // where the first pointer went down
  let dragged = false;  // it moved far enough to be a drag, not a click
  let swallow = false;  // the click that ends a drag opens nothing
  let spread = 0;       // between two fingers, last seen
  const together = () => {
    const [[ax, ay], [bx, by]] = [...pointers.values()];
    const r = treeFrame.getBoundingClientRect();
    return { mid: [(ax + bx) / 2 - r.left, (ay + by) / 2 - r.top], apart: Math.hypot(ax - bx, ay - by) };
  };
  treeFrame.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse" && e.button !== 0) return;
    still();
    pointers.set(e.pointerId, [e.clientX, e.clientY]);
    if (pointers.size === 1) {
      from = [e.clientX, e.clientY];
      dragged = false;
    } else if (pointers.size === 2) {
      spread = together().apart;
      dragged = true;
    }
  });
  treeFrame.addEventListener("pointermove", (e) => {
    const was = pointers.get(e.pointerId);
    if (!was) return;
    if (!dragged) {
      if (Math.hypot(e.clientX - from[0], e.clientY - from[1]) < 5) return;
      dragged = true;
      treeFrame.setPointerCapture(e.pointerId);
      treeFrame.classList.add("dragging");
    }
    if (pointers.size === 2) {
      const before = together();
      pointers.set(e.pointerId, [e.clientX, e.clientY]);
      const now = together();
      x += now.mid[0] - before.mid[0];
      y += now.mid[1] - before.mid[1];
      zoomAt(now.apart / (spread || now.apart), ...now.mid);
      spread = now.apart;
      return;
    }
    pointers.set(e.pointerId, [e.clientX, e.clientY]);
    x += e.clientX - was[0];
    y += e.clientY - was[1];
    show();
  });
  const lifted = (e) => {
    if (!pointers.delete(e.pointerId)) return;
    if (pointers.size) return;
    treeFrame.classList.remove("dragging");
    if (dragged) {
      swallow = true;
      setTimeout(() => (swallow = false));
    }
  };
  treeFrame.addEventListener("pointerup", lifted);
  treeFrame.addEventListener("pointercancel", lifted);
  treeFrame.addEventListener("click", (e) => {
    if (!swallow) return;
    e.preventDefault();
    e.stopPropagation();
    swallow = false;
  }, true);
  treeFrame.addEventListener("dragstart", (e) => e.preventDefault());  // a card's picture or link isn't dragged off
  treeFrame.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = treeFrame.getBoundingClientRect();
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? treeFrame.clientHeight : 1;
    // a pinch on a touchpad comes as the wheel with Ctrl, in small steps
    zoomAt(Math.exp(-e.deltaY * unit * (e.ctrlKey ? 0.01 : 0.0015)), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  treeFrame.addEventListener("keydown", (e) => {
    const by = { ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80] }[e.key];
    if (!by || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    e.stopPropagation();
    still();
    x += by[0];
    y += by[1];
    show();
  });
  document.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-zoom]");
    if (!button) return;
    if (button.dataset.zoom === "fit") fit();
    else zoomAt(button.dataset.zoom === "in" ? 1.25 : 0.8, treeFrame.clientWidth / 2, treeFrame.clientHeight / 2);
  });

  document.querySelector("[data-tree-picture]")?.addEventListener("click", async (e) => {
    const button = e.currentTarget;
    const note = document.querySelector("[data-tree-note]");
    const said = note.textContent;
    button.disabled = true;
    note.textContent = t("Drawing the picture…");
    try {
      const picture = await treePicture(sheet);
      const link = Object.assign(document.createElement("a"),
                                 { href: URL.createObjectURL(picture), download: button.dataset.file });
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 60_000);
      note.textContent = said;
    } catch (err) {
      note.textContent = t("The picture couldn't be made: {why}", { why: err.message });
    } finally {
      button.disabled = false;
    }
  });
}

// The tree as one PNG, drawn from the page as it is laid out: each box's background and border, the lines between
// the cards (the stylesheet draws them with ::before and ::after), the faces and the words. Twice the size it is on
// screen, or less for a tree too large for the browser to hold as one picture. Always in the light colors, on white,
// whichever the page shows: the picture is printed, sent and shown elsewhere.
const PICTURE_MOST_SIDE = 16_384;         // px: browsers refuse a canvas wider or taller
const PICTURE_MOST_PIXELS = 120_000_000;  // and one larger than about this
async function treePicture(sheet) {
  const held = sheet.style.transform;
  const root = document.documentElement;
  const theme = root.dataset.theme;
  sheet.style.transform = "none";  // measured as laid out, unzoomed
  root.classList.add("drawing");  // no color fades (app.css) while the light colors are read
  root.dataset.theme = "light";
  const origin = sheet.getBoundingClientRect();
  const items = [];
  try {
    measure(sheet, origin, items, 1);
  } finally {
    sheet.style.transform = held;
    if (theme) root.dataset.theme = theme;
    else delete root.dataset.theme;
    void getComputedStyle(sheet).color;  // the page's own colors back before fades are allowed again
    root.classList.remove("drawing");
  }
  const faces = new Map();  // src -> the picture, loaded once (a card off screen may not have loaded its own)
  await Promise.all(items.filter((i) => i.kind === "img").map(async (i) => {
    const src = i.el.currentSrc || i.el.src;
    if (!faces.has(src)) {
      const picture = new Image();
      picture.src = src;
      faces.set(src, picture.decode().then(() => picture, () => null));
    }
    i.picture = await faces.get(src);
  }));
  const width = Math.ceil(origin.width);
  const height = Math.ceil(origin.height);
  const background = "#ffffff";
  let scale = Math.min(2, PICTURE_MOST_SIDE / width, PICTURE_MOST_SIDE / height,
                       Math.sqrt(PICTURE_MOST_PIXELS / (width * height)));
  for (; scale >= 0.05; scale /= 2) {  // a browser that can't hold that much gives no picture: smaller, then
    const canvas = Object.assign(document.createElement("canvas"),
                                 { width: Math.round(width * scale), height: Math.round(height * scale) });
    const ctx = canvas.getContext("2d");
    if (!ctx) continue;
    ctx.scale(scale, scale);
    ctx.fillStyle = background;
    ctx.fillRect(0, 0, width, height);
    items.forEach((i) => drawItem(ctx, i));
    const blob = await new Promise((done) => canvas.toBlob(done, "image/png"));
    if (blob) return blob;
  }
  throw new Error(t("the tree is too large for this browser to draw as one picture"));
}

const painted = (color) => color && color !== "transparent" && !/(,\s*0\)|\/\s*0\))$/.test(color);

function corners(cs, box) {  // each corner's radius, in px: "10px", "50%" (a round face), "999px" (a pill)
  return ["TopLeft", "TopRight", "BottomRight", "BottomLeft"].map((k) => {
    const value = cs[`border${k}Radius`].split(" ")[0];
    const n = parseFloat(value) || 0;
    return Math.min(value.endsWith("%") ? (n / 100) * Math.min(box.w, box.h) : n, box.w / 2, box.h / 2);
  });
}

function boxLook(cs, box) {  // what there is to draw of a box: its fill and its borders; null when nothing
  const sides = ["Top", "Right", "Bottom", "Left"].map((s) => {
    const side = { w: parseFloat(cs[`border${s}Width`]) || 0, style: cs[`border${s}Style`],
                   color: cs[`border${s}Color`] };
    return side.w > 0 && side.style !== "none" && side.style !== "hidden" && painted(side.color) ? side : null;
  });
  const fill = painted(cs.backgroundColor) ? cs.backgroundColor : null;
  return fill || sides.some(Boolean) ? { fill, sides, radius: corners(cs, box) } : null;
}

function measure(el, origin, items, alpha) {
  const cs = getComputedStyle(el);
  if (cs.display === "none" || cs.visibility === "hidden") return;
  alpha *= Number(cs.opacity);
  const r = el.getBoundingClientRect();
  const box = { x: r.left - origin.left, y: r.top - origin.top, w: r.width, h: r.height };
  const look = boxLook(cs, box);
  if (look) items.push({ kind: "box", box, look, alpha });
  if (el.tagName === "IMG") items.push({ kind: "img", el, box, radius: corners(cs, box), alpha });
  pseudo(el, "::before", cs, box, items, alpha, -1);
  const mark = items.length;
  const over = [];  // what the stylesheet lays over the rest (adopted, step: across the corner of the face): drawn last
  for (const child of el.childNodes) {
    if (child.nodeType === Node.TEXT_NODE) wordItems(child, cs, origin, items, alpha);
    else if (child.nodeType !== Node.ELEMENT_NODE) continue;
    else if (getComputedStyle(child).position === "absolute") over.push(child);
    else measure(child, origin, items, alpha);
  }
  pseudo(el, "::after", cs, box, items, alpha, mark);
  over.forEach((child) => measure(child, origin, items, alpha));
}

function pseudo(el, which, owner, ownerBox, items, alpha, mark) {
  const cs = getComputedStyle(el, which);
  if (cs.content === "none" || cs.content === "normal" || cs.display === "none") return;
  alpha *= Number(cs.opacity);
  const px = (v) => parseFloat(v) || 0;
  if (cs.position === "absolute") {  // a line between cards, placed against its li or ul (position: relative)
    // the stylesheet's * { box-sizing } doesn't reach ::before and ::after: their width is inside the border
    const extra = (a, b) => (cs.boxSizing === "border-box" ? 0 : px(cs[`padding${a}`]) + px(cs[`padding${b}`]) +
                                                               px(cs[`border${a}Width`]) + px(cs[`border${b}Width`]));
    const w = px(cs.width) + extra("Left", "Right");
    const h = px(cs.height) + extra("Top", "Bottom");
    const inner = { x: ownerBox.x + px(owner.borderLeftWidth), y: ownerBox.y + px(owner.borderTopWidth),
                    w: ownerBox.w - px(owner.borderLeftWidth) - px(owner.borderRightWidth) };
    const x = cs.left !== "auto" ? inner.x + px(cs.left) : inner.x + inner.w - px(cs.right) - w;
    const box = { x, y: inner.y + px(cs.top), w, h };
    const look = boxLook(cs, box);
    if (look) items.push({ kind: "box", box, look, alpha });
    return;
  }
  // words the stylesheet adds after an element's own (the † after a name): after its last word
  const text = cs.content.replace(/^["']|["']$/g, "");
  const last = mark < 0 ? null : items.slice(mark).findLast((i) => i.kind === "text");
  if (!text.trim() || !last) return;
  items.push({ kind: "text", text, x: last.right, y: last.y, h: last.h, right: last.right, alpha, color: cs.color,
               font: `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}` });
}

function wordItems(node, cs, origin, items, alpha) {
  if (!node.data.trim()) return;
  const font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const upper = cs.textTransform === "uppercase";
  const range = document.createRange();
  const add = (text, r) => items.push({ kind: "text", text: upper ? text.toUpperCase() : text, x: r.left - origin.left,
                                        y: r.top - origin.top, h: r.height, right: r.right - origin.left, font,
                                        color: cs.color, alpha });
  for (const m of node.data.matchAll(/\S+/g)) {
    range.setStart(node, m.index);
    range.setEnd(node, m.index + m[0].length);
    const rects = [...range.getClientRects()].filter((r) => r.width > 0);
    if (rects.length === 1) {
      add(m[0], rects[0]);
      continue;
    }
    for (let i = 0; i < m[0].length; i++) {  // a long name broken across lines: letter by letter
      range.setStart(node, m.index + i);
      range.setEnd(node, m.index + i + 1);
      const r = range.getClientRects()[0];
      if (r) add(m[0][i], r);
    }
  }
}

function pen(ctx, side) {
  ctx.strokeStyle = side.color;
  ctx.lineWidth = side.w;
  ctx.setLineDash(side.style === "dashed" ? [side.w * 3, side.w * 2] : side.style === "dotted" ? [side.w, side.w] : []);
}

function drawItem(ctx, item) {
  ctx.globalAlpha = item.alpha;
  if (item.kind === "text") {
    ctx.font = item.font;
    ctx.fillStyle = item.color;
    ctx.textBaseline = "alphabetic";
    const m = ctx.measureText(item.text);
    const [up, below] = [m.fontBoundingBoxAscent, m.fontBoundingBoxDescent];
    ctx.fillText(item.text, item.x, up ? item.y + (item.h - up - below) / 2 + up : item.y + item.h * 0.8);
    return;
  }
  const { x, y, w, h } = item.box;
  if (item.kind === "img") {
    const p = item.picture;
    if (!p?.naturalWidth) return;
    ctx.save();
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, item.radius);
    ctx.clip();
    const s = Math.max(w / p.naturalWidth, h / p.naturalHeight);  // object-fit: cover
    ctx.drawImage(p, x + (w - p.naturalWidth * s) / 2, y + (h - p.naturalHeight * s) / 2, p.naturalWidth * s,
                  p.naturalHeight * s);
    ctx.restore();
    return;
  }
  const { fill, sides, radius } = item.look;
  if (fill) {
    ctx.fillStyle = fill;
    ctx.beginPath();
    ctx.roundRect(x, y, w, h, radius);
    ctx.fill();
  }
  if (sides.every(Boolean)) {  // a card's frame
    const bw = sides[0].w;
    pen(ctx, sides[0]);
    ctx.beginPath();
    ctx.roundRect(x + bw / 2, y + bw / 2, w - bw, h - bw, radius.map((r) => Math.max(0, r - bw / 2)));
    ctx.stroke();
    return;
  }
  // some sides only (the lines between cards): each run of sides one after another as one line, rounded where the
  // stylesheet rounds the corner between two. Side k goes from corner k to corner k + 1 (top, right, bottom, left).
  const half = (k) => (sides[k]?.w || 0) / 2;
  const at = [[x + half(3), y + half(0)], [x + w - half(1), y + half(0)], [x + w - half(1), y + h - half(2)],
              [x + half(3), y + h - half(2)]];
  for (let first = 0; first < 4; first++) {
    if (!sides[first] || sides[(first + 3) % 4]) continue;  // a run starts where the side before it isn't drawn
    pen(ctx, sides[first]);
    ctx.beginPath();
    ctx.moveTo(...at[first]);
    let k = first;
    while (sides[(k + 1) % 4]) {
      ctx.arcTo(...at[(k + 1) % 4], ...at[(k + 2) % 4], radius[(k + 1) % 4]);
      k = (k + 1) % 4;
    }
    ctx.lineTo(...at[(k + 1) % 4]);
    ctx.stroke();
  }
}

// Passkeys (routes/passkeys.py). A button with data-passkey signs in with one ("signin"), makes the first with an
// admin's link ("invite": the link's token is after its #, which never reaches the server) or adds one to the account
// signed in ("add"). The server says what to ask for, the browser asks the person to unlock their phone or computer,
// and the server checks what it signed. [data-passkey-able] shows where this browser can use passkeys,
// [data-passkey-unable] where it can't; #passkey-said says what went wrong.
const passkeysWork = !!(window.PublicKeyCredential && window.isSecureContext && navigator.credentials);
document.querySelectorAll(passkeysWork ? "[data-passkey-able]" : "[data-passkey-unable]")
  .forEach((el) => (el.hidden = false));

// WebAuthn's JSON has its bytes as base64url
const fromB64url = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/")
  .padEnd(Math.ceil(s.length / 4) * 4, "=")), (c) => c.charCodeAt(0));
const toB64url = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)))
  .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

function passkeyOptions(o) {
  const out = { ...o, challenge: fromB64url(o.challenge) };
  if (o.user) out.user = { ...o.user, id: fromB64url(o.user.id) };
  for (const list of ["excludeCredentials", "allowCredentials"]) {
    if (o[list]) out[list] = o[list].map((c) => ({ ...c, id: fromB64url(c.id) }));
  }
  return out;
}

function passkeyAnswer(cred) {
  const r = cred.response;
  const response = { clientDataJSON: toB64url(r.clientDataJSON) };
  if (r.attestationObject) {  // a passkey made
    response.attestationObject = toB64url(r.attestationObject);
    response.transports = r.getTransports?.() ?? [];
  } else {  // a passkey used
    response.authenticatorData = toB64url(r.authenticatorData);
    response.signature = toB64url(r.signature);
    if (r.userHandle) response.userHandle = toB64url(r.userHandle);
  }
  return { id: cred.id, rawId: toB64url(cred.rawId), type: cred.type, response,
           authenticatorAttachment: cred.authenticatorAttachment || undefined,
           clientExtensionResults: cred.getClientExtensionResults?.() ?? {} };
}

function passkeyTrouble(err) {
  if (err.name === "NotAllowedError" || err.name === "AbortError") {
    return t("The passkey wasn't used: it was canceled, or took too long. Try again.");
  }
  if (err.name === "InvalidStateError") return t("This phone or computer has a passkey for this account already.");
  if (err.name === "SecurityError") return t("Passkeys don't work on this address.");
  if (err.name === "NotSupportedError") return t("This phone or computer can't make the kind of passkey this site needs.");
  return err.message;
}

function passkeySay(words) {
  const said = document.getElementById("passkey-said");
  if (!said) return notice(words, { error: true });
  said.textContent = words;
  said.hidden = !words;
}

const PASSKEY_URLS = {
  signin: ["/auth/passkey/start", "/auth/passkey/finish"],
  invite: ["/auth/invite/start", "/auth/invite/finish"],
  add: ["/api/passkeys/start", "/api/passkeys/finish"],
};

async function usePasskey(button) {
  const kind = button.dataset.passkey;
  const [start, finish] = PASSKEY_URLS[kind];
  button.disabled = true;
  passkeySay("");
  try {
    const body = kind === "signin" ? { next: button.dataset.next || "/" }
      : kind === "invite" ? { token: location.hash.slice(1) } : undefined;
    const { options } = await post(start, body);
    const publicKey = passkeyOptions(options);
    const cred = kind === "signin" ? await navigator.credentials.get({ publicKey })
      : await navigator.credentials.create({ publicKey });
    const result = await post(finish, { credential: passkeyAnswer(cred) });
    if (result.go) location.href = result.go;
    else location.reload();
  } catch (err) {
    passkeySay(err instanceof DOMException ? passkeyTrouble(err) : err.message);
    button.disabled = false;
  }
}

document.addEventListener("click", (e) => {
  const button = e.target.closest("button[data-passkey]");
  if (button) usePasskey(button);
});

// An admin's link (passkey_invite.html): whom it is for, before making the passkey
const invite = document.querySelector("[data-invite]");
if (invite) {
  const token = location.hash.slice(1);
  if (!token) passkeySay(t("This link is missing its end. Open the whole link you were sent, or ask for it again."));
  else {
    post("/auth/invite/check", { token }).then((found) => {
      invite.querySelector("[data-invite-name]").textContent = found.who;
      invite.querySelector("[data-invite-email]").textContent = found.who === found.email ? "" : found.email;
      invite.querySelector("[data-invite-who]").hidden = false;
    }, (err) => passkeySay(err.message));
  }
}

// ---- Search as it is typed (the box at the top, data-search-suggest="url") ----------------------------------------
// The people, family words ("cousins"), places, tags and years that go with the end of what is typed are offered in
// a list under the box (the url: GET /api/search/suggest, from what the viewer can see). Picking a person, a place
// or a year adds it to the search as a filter, in place of the words typed for it; a tag or a family word goes into
// the words. On the search page the box keeps that search's filters (form[data-search-keep]), so new words narrow
// the same search. ↓ ↑ pick one, Enter takes it (or searches for what is typed), Esc closes the list; on a phone,
// tap one.
const searchBox = { input: null, box: null, items: [], on: -1, timer: 0, asked: 0 };
const SEARCH_KINDS = { person: "People", family: "Family", place: "Places", tag: "Tags", year: "Years" };

function searchKept() {
  const form = document.querySelector("form[data-search-keep]");
  return new URLSearchParams(form ? new FormData(form) : undefined);
}

function searchFor(words, add = {}) {
  const params = searchKept();
  params.delete("q");
  if (words.trim()) params.set("q", words.trim());
  for (const [name, value] of Object.entries(add)) {
    if (name === "people") {
      const ids = (params.get("people") || "").split(",").filter(Boolean);
      params.set("people", [...new Set([...ids, value])].join(","));
    } else {
      params.set(name, value);
    }
  }
  const query = params.toString();
  location.href = query ? `/search?${query}` : "/search";
}

function closeSearchSuggest() {
  clearTimeout(searchBox.timer);
  searchBox.box?.remove();
  searchBox.input?.setAttribute("aria-expanded", "false");
  searchBox.input?.removeAttribute("aria-activedescendant");
  Object.assign(searchBox, { box: null, items: [], on: -1 });
}

function takeSuggestion(item) {
  closeSearchSuggest();
  searchFor([item.keep, item.words].filter(Boolean).join(" "), item.add || {});
}

function placeSearchSuggest(input, box) {
  const r = input.getBoundingClientRect();
  if (innerWidth <= 760) {
    Object.assign(box.style, { left: "16px", right: "16px", top: `${r.bottom + 4}px` });
    return;
  }
  Object.assign(box.style, { top: `${r.bottom + 4}px`, minWidth: `${r.width}px` });
  box.style.left = `${Math.max(16, Math.min(r.left, innerWidth - 16 - box.offsetWidth))}px`;
}

async function suggestSearch(input) {
  const asked = ++searchBox.asked;
  const text = input.value;
  if (!text.trim()) return closeSearchSuggest();
  let items = [];
  try {
    const params = new URLSearchParams({ q: text });
    const people = searchKept().get("people");
    if (people) params.set("people", people);
    const r = await fetch(`${input.dataset.searchSuggest}?${params}`, { headers: { "X-Requested-With": "lineagebox" } });
    if (r.ok) items = (await r.json()).items || [];
  } catch {}
  if (asked !== searchBox.asked || document.activeElement !== input) return; // typed on since, or gone from the box
  closeSearchSuggest();
  if (!items.length) return;
  const box = Object.assign(document.createElement("ul"), { className: "suggest-box search-suggest", id: "search-suggestions" });
  box.setAttribute("role", "listbox");
  box.setAttribute("aria-label", t("Suggestions"));
  let kind = null;
  items.forEach((item, i) => {
    if (item.kind !== kind) {
      kind = item.kind;
      const head = Object.assign(document.createElement("li"), { className: "head", textContent: SEARCH_KINDS[kind] || kind });
      head.setAttribute("role", "presentation");
      box.append(head);
    }
    const li = Object.assign(document.createElement("li"), { id: `search-suggestion-${i}` });
    li.setAttribute("role", "option");
    if (item.kind === "person") {
      li.append(item.face ? Object.assign(document.createElement("img"), { src: `/face/${item.face}`, alt: "" })
                          : Object.assign(document.createElement("span"), { className: "ph" }));
    }
    const what = document.createElement("span");
    what.append(Object.assign(document.createElement("b"), { textContent: item.label }),
                Object.assign(document.createElement("small"), { textContent: item.about || "" }));
    li.append(what);
    li.addEventListener("click", () => takeSuggestion(item));
    box.append(li);
  });
  box.addEventListener("mousedown", (e) => e.preventDefault()); // a click or tap leaves the typing where it is
  document.body.append(box);
  placeSearchSuggest(input, box);
  input.setAttribute("aria-expanded", "true");
  Object.assign(searchBox, { input, box, items, on: -1 });
}

function highlightSearch(step) {
  const n = searchBox.items.length;
  if (!n) return;
  const on = searchBox.on + step;
  searchBox.on = on >= n ? -1 : on < -1 ? n - 1 : on;
  searchBox.box.querySelectorAll("li[role=option]").forEach((li, i) => {
    li.classList.toggle("on", i === searchBox.on);
    if (i === searchBox.on) li.scrollIntoView({ block: "nearest" });
  });
  if (searchBox.on >= 0) searchBox.input.setAttribute("aria-activedescendant", `search-suggestion-${searchBox.on}`);
  else searchBox.input.removeAttribute("aria-activedescendant");
}

document.addEventListener("input", (e) => {
  const input = e.target.closest?.("input[data-search-suggest]");
  if (!input) return;
  clearTimeout(searchBox.timer);
  searchBox.timer = setTimeout(() => suggestSearch(input), 120);
});
// in the capture phase, so the list has the keys before Enter sends the form and Esc leaves the box
document.addEventListener("keydown", (e) => {
  if (!searchBox.box || e.target !== searchBox.input) return;
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    highlightSearch(e.key === "ArrowDown" ? 1 : -1);
  } else if (e.key === "Escape") {
    e.preventDefault();
    e.stopPropagation();
    closeSearchSuggest();
  } else if (e.key === "Enter" && searchBox.on >= 0) {
    e.preventDefault();
    takeSuggestion(searchBox.items[searchBox.on]);
  } else if (e.key === "Tab") {
    closeSearchSuggest();
  }
}, true);
document.addEventListener("focusin", (e) => {
  const input = e.target.closest?.("input[data-search-suggest]");
  if (!input) return;
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", "search-suggestions");
  input.setAttribute("aria-expanded", "false");
});
document.addEventListener("focusout", (e) => {
  if (e.target === searchBox.input) closeSearchSuggest();
});
// on the search page, words typed in the box search with the page's filters still on
document.addEventListener("submit", (e) => {
  const input = e.target.querySelector?.("input[data-search-suggest]");
  if (!input || !document.querySelector("form[data-search-keep]")) return;
  e.preventDefault();
  closeSearchSuggest();
  searchFor(input.value);
});
addEventListener("resize", closeSearchSuggest);

// ---- Naming faces one at a time (People → Name faces: name_faces.html, routes/naming.py) --------------------------
// The card in [data-naming] asks "Is this …?" (Yes, No, Skip) about one face, or has a box for who it is, or for who
// a group of faces is. Anything in it with data-answer (a button, the Skip link, a form) is posted to its data-url, with
// data-body or the form's fields, and then the next card comes from the server, without loading the page again:
// after "no", the same face's card again (data-again: who else it may be, or a box for who it is); after "skip", the
// next one but those passed over (data-skip-face, data-skip-group: kept in the address, so a reload keeps the place);
// after anything else ("yes", "done", a name typed), the next one. Y, N and S press Yes, No and Skip (data-key), and →
// skips too. A [data-naming] with data-face="id" holds a card about one face on a page of its own (a face tapped on
// its photo, from GET /people/name/face/{id}?one=1): instead of a next card it gets a "naming:done" event, whose
// detail has the face, the answer ("yes", "named", "skip", "done") and what the server said (person_id, message).
// A face of a video can have more like it under it (.naming-more, ticked): they go along as {together: [ids]}.
// Check faces (person_faces.html): form[data-yes-faces="url"] sends its ticked faces as {yes: [...]}, then reloads.
const namingSay = (text, options = {}) => (typeof notice === "function" ? notice(text, options)
                                           : options.error && alert(text));
let namingBusy = false;

function namingQuery(root) {
  const q = new URLSearchParams();
  if (root.dataset.face) q.set("one", "1");
  if (root.dataset.only) q.set("only", root.dataset.only);
  if (root.dataset.skip) q.set("skip", root.dataset.skip);
  if (root.dataset.skipGroups) q.set("skip_groups", root.dataset.skipGroups);
  return q.toString();
}

async function namingLoad(root, url) {
  const q = namingQuery(root);
  const r = await request(q ? `${url}${url.includes("?") ? "&" : "?"}${q}` : url);
  const html = await r.text();
  closeNames();
  root.classList.remove("busy");  // the new card isn't dimmed for a moment
  root.innerHTML = html;
  if (!lettersOff()) {
    root.querySelectorAll("[data-key]").forEach((el) => (el.title = `${el.title || keyLabel(el)} (key ${el.dataset.key})`));
  }
  root.querySelector("[data-naming-focus]")?.focus({ preventScroll: true });  // read out; the keys work from there
  if (root.getBoundingClientRect().top < 0) root.scrollIntoView({ block: "start" });
  namingLeft(root);
  if (!root.dataset.face) history.replaceState(null, "", `/people/name${q ? `?${q}` : ""}`);
}

// How many each step has left, on the buttons above the card: the steps the new card came with (those before its own)
function namingLeft(root) {
  const left = JSON.parse(root.querySelector("[data-naming-left]")?.dataset.namingLeft ?? "{}");
  const steps = [...document.querySelectorAll(".naming-steps a[data-step]")];
  for (const a of steps) if (a.dataset.step in left) a.dataset.left = left[a.dataset.step];
  const all = steps.reduce((sum, a) => sum + Number(a.dataset.left ?? 0), 0);
  for (const a of steps) {
    const n = a.dataset.step ? Number(a.dataset.left) : all;
    a.querySelector("span").textContent = num(n);
    if (a.dataset.step) a.classList.toggle("empty", !n);
  }
}

function namingPass(root, key, id) {
  if (!id) return;
  const ids = (root.dataset[key] || "").split(",").filter(Boolean);
  root.dataset[key] = [...ids, id].slice(-2000).join(",");
}

async function namingAnswer(el) {
  const root = el.closest("[data-naming]");
  if (!root || namingBusy) return;
  namingBusy = true;
  root.classList.add("busy");
  const answer = el.dataset.answer;
  try {
    let result = {};
    if (el.dataset.url) {
      const form = el.matches("form") ? el : null;
      let body = form ? addPicked(form, Object.fromEntries(new FormData(form)))
        : el.dataset.body ? JSON.parse(el.dataset.body) : undefined;
      // the faces of the card's video ticked under it are answered along with its face (data-alone: this one isn't)
      const together = el.hasAttribute("data-alone") ? []
        : [...root.querySelectorAll('.naming-more input[name="together"]:checked')].map((box) => Number(box.value));
      if (together.length) body = { ...(body ?? {}), together };
      result = await post(el.dataset.url, body);
      everyone = null;  // a name typed may be someone new: the name boxes suggest them from now on
      const typed = form?.elements.name?.value.trim();
      const said = result.message || el.dataset.said || (typed ? t("Named {name}.", { name: typed }) : "");
      if (said || result.undo) namingSay(said || t("Done."), { undo: result.undo });
    }
    if (answer === "skip") {
      namingPass(root, "skip", el.dataset.skipFace);
      namingPass(root, "skipGroups", el.dataset.skipGroup);
    }
    if (answer === "no" && el.dataset.again) await namingLoad(root, el.dataset.again);
    else if (root.dataset.face) {
      root.dispatchEvent(new CustomEvent("naming:done", { bubbles: true,
        detail: { face: Number(root.dataset.face), answer, result } }));
    } else await namingLoad(root, "/people/name/next");
  } catch (err) {
    failed(err);
  } finally {
    namingBusy = false;
    root.classList.remove("busy");
  }
}

document.addEventListener("click", (e) => {
  const el = e.target.closest("[data-naming] [data-answer]");
  if (!el || el.matches("form")) return;  // a form's answer is its submit
  e.preventDefault();  // Skip is also a link to the next card, for when this script can't run
  namingAnswer(el);
});
document.addEventListener("submit", (e) => {
  const form = e.target.closest("[data-naming] form[data-answer]");
  if (!form) return;
  e.preventDefault();
  namingAnswer(form);
});
document.addEventListener("keydown", (e) => {
  if (e.key !== "ArrowRight" || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.defaultPrevented) return;
  if (e.target.closest("input, textarea, select, [contenteditable], dialog")) return;
  const skip = document.querySelector('main [data-naming] [data-answer="skip"][data-key="s"]');
  if (!skip) return;
  e.preventDefault();
  skip.click();
});

// Check faces: the Yes button says how many are ticked, as boxes are ticked, faces taken off (× or ✓) or all ticked.
function yesFacesCount(form) {
  const n = form.querySelectorAll('input[name="face"]:checked').length;
  form.querySelectorAll('button[type="submit"][data-label]').forEach((button) => {
    const text = countLabel(button, n);
    if (button.textContent !== text) button.textContent = text;  // else the observer below would see it change again
    button.disabled = n === 0;
  });
}
document.querySelectorAll("form[data-yes-faces]").forEach((form) => {
  yesFacesCount(form);
  new MutationObserver(() => yesFacesCount(form)).observe(form, { childList: true, subtree: true });
});
document.addEventListener("change", (e) => {
  const form = e.target.closest?.("form[data-yes-faces]");
  if (form) yesFacesCount(form);
});
document.addEventListener("click", (e) => {
  const form = e.target.closest("form[data-yes-faces]");
  if (form && e.target.closest("button[data-tick]")) yesFacesCount(form);
});
document.addEventListener("submit", (e) => {
  const form = e.target.closest("form[data-yes-faces]");
  if (!form) return;
  e.preventDefault();
  const yes = [...form.querySelectorAll('input[name="face"]:checked')].map((box) => Number(box.value));
  run(form, form.dataset.yesFaces, { yes });
});

// ---- An app on the phone, and New for you --------------------------------------------------------------------------
// The service worker (/sw.js, routes/phone.py) lets a phone keep LineageBox on its home screen and share photos to it.
// Browsers run one only over HTTPS (or on the machine itself): over plain http at home nothing is registered, and every
// page works as it always has.
if ("serviceWorker" in navigator && window.isSecureContext) {
  addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
}
// Upload page: photos and videos shared to LineageBox from the phone's share sheet, which the service worker kept, are
// sent like files picked here (the upload zone's own picker takes them), and then forgotten on the phone.
(async () => {
  const shared = new URLSearchParams(location.search).get("shared");
  if (shared !== null) history.replaceState(null, "", location.pathname);
  const zone = document.querySelector("[data-upload]");
  if (shared === "lost") {
    notice(t("The photos you shared didn't come through: pick them here instead."), { error: true });
  }
  if (!zone || !("caches" in window)) return;
  let files = [];
  try {
    const cache = await caches.open("lineagebox-shared");
    for (const key of await cache.keys()) {
      const kept = await cache.match(key);
      if (kept) {
        const name = decodeURIComponent(kept.headers.get("X-File-Name") || "shared");
        const blob = await kept.blob();
        files.push(new File([blob], name, { type: blob.type }));
      }
      await cache.delete(key);
    }
  } catch {
    files = [];
  }
  const picker = zone.querySelector("input[data-pick]:not([webkitdirectory])");
  if (!files.length || !picker || typeof DataTransfer === "undefined") return;
  // asked first: on a phone more than one person signs in to, what someone shared goes up only if it is meant to
  const who = document.querySelector(".profile-menu .who strong")?.textContent.trim();
  if (!confirm(who ? tn("Upload the {n} photo or video shared from this phone as {who}?",
                      "Upload the {n} photos or videos shared from this phone as {who}?", files.length, { who })
                : tn("Upload the {n} photo or video shared from this phone?",
                     "Upload the {n} photos or videos shared from this phone?", files.length))) return;
  const picked = new DataTransfer();
  files.forEach((f) => picked.items.add(f));
  picker.files = picked.files;
  picker.dispatchEvent(new Event("change"));
  notice(t("{n} shared from your phone: uploading…", { n: files.length }));
})();
// Signing out forgets photos shared to LineageBox that weren't sent yet: the next person on this phone isn't sent them.
// Browsers also keep the last pages whole in memory, and Back shows them without asking the site: one from before this
// browser was last signed out (the sign-in page was shown, whatever led to it) is asked for again instead, so that
// whoever comes next has to sign in. Signed out from another device, there was no sign-in page here yet: asked too.
// (Not SIGNED_OUT, which forgets what was being typed: a session that ran out shows the sign-in page too, and whoever
// signs in again has their words back.)
const SIGN_IN_SHOWN = "lineagebox-sign-in-shown", SIGN_OUT = '[data-api^="/auth/signout"]';
const markSignedOut = () => { try { localStorage.setItem(SIGN_IN_SHOWN, Date.now()); } catch {} };
document.addEventListener("click", (e) => {
  if (!e.target.closest(SIGN_OUT)) return;
  markSignedOut();
  if ("caches" in window) caches.delete("lineagebox-shared").catch(() => {});
});
if (document.querySelector("main .signin")) markSignedOut();
addEventListener("pageshow", (e) => {
  if (!e.persisted || !document.querySelector(SIGN_OUT)) return;
  let out = 0;
  try { out = Number(localStorage.getItem(SIGN_IN_SHOWN)); } catch {}
  if (out > performance.timeOrigin) {
    document.documentElement.style.display = "none";
    location.reload();
  } else {
    fetch("/api/albums/names").then((r) => r.status === 401 && location.reload()).catch(() => {});
  }
});

// ---- Recorded stories and long tapes (stories.py, _stories.html, chapters.py) --------------------------------------
// A form with data-story-form="url" records a story with the microphone, or takes a recording picked with its file
// box (a phone opens its own recorder there), lets it be listened to, then sends the sound as the request's body, its
// title, life event and length in the address. Recording here (MediaRecorder) needs a secure address: https, or the
// machine itself; on plain http at home only the file box shows. A person's stories load after the page
// (data-later), so the forms are set up as they arrive.
const STORY_TYPES = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg;codecs=opus", "audio/webm"];
const canRecord = !!(window.isSecureContext && window.MediaRecorder && navigator.mediaDevices?.getUserMedia);
let storyRecording = null;  // { recorder, stream, chunks, started, timer, form } while the microphone is on
let storyGivenUp = false;  // asked, and lost with the page: not asked again
// A story being recorded, or recorded (or picked) and not kept yet: it is in this page only.
function storyUnsent() {
  return !storyGivenUp && (!!storyRecording
    || [...document.querySelectorAll("form[data-story-form]")].some((form) => form.storySound));
}
// The browser asks before a page with one is left (beforeunload, below), but Safari on iPhones and iPads, and every
// other browser there, never does: there this asks.
const NEVER_ASKS = /iP(hone|ad|od)/.test(navigator.userAgent)
  || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
function mayLeave() {
  if (!NEVER_ASKS || !storyUnsent()) return true;
  storyGivenUp = confirm(t("The recording on this page hasn't been kept yet. Leave the page without it?"));
  return storyGivenUp;
}
if (NEVER_ASKS) {
  document.addEventListener("click", (e) => {
    const link = e.target.closest("a[href]:not([data-swap])");  // data-swap: it only changes a part of the page
    if (!link || link.target === "_blank" || "download" in link.attributes || onThisPage(link.href) || mayLeave()) return;
    e.preventDefault();
    e.stopImmediatePropagation();
  }, true);
  addEventListener("pageshow", (e) => e.persisted && (storyGivenUp = false));  // Back, and the recording is there still
}

function storyClock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
function storySetUp(root) {
  root.querySelectorAll?.("form[data-story-form]:not([data-ready])").forEach((form) => {
    form.dataset.ready = "";
    form.querySelector("[data-recorder]").hidden = !canRecord;
    form.querySelector("[data-recorder-away]").hidden = canRecord;
  });
}
storySetUp(document);
document.querySelectorAll('[data-later*="/stories"]').forEach((part) => {
  new MutationObserver(() => storySetUp(part)).observe(part, { childList: true });
});
function storyReady(form, sound, seconds) {  // sound: the Blob recorded or the File picked; null: none yet
  form.storySound = sound;
  form.storySeconds = seconds;
  const player = form.querySelector("[data-recorded]");
  if (player.dataset.url) URL.revokeObjectURL(player.dataset.url);
  player.dataset.url = sound ? URL.createObjectURL(sound) : "";
  if (sound) player.src = player.dataset.url;
  else player.removeAttribute("src");
  player.hidden = !sound;
  form.querySelector("[data-recorded-actions]").hidden = !sound;
}
async function storyStart(form) {
  if (storyRecording) return;
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (err) {
    notice(err.name === "NotAllowedError"
      ? t("The microphone wasn't allowed. Allow it for this site in the browser, or pick a recording instead.")
      : t("The microphone can't be used: {why}", { why: err.message }), { error: true });
    return;
  }
  const type = STORY_TYPES.find((t) => MediaRecorder.isTypeSupported?.(t));
  const recorder = new MediaRecorder(stream, type ? { mimeType: type } : undefined);
  const most = Number(form.dataset.mostSeconds) || 1800;
  const rec = { recorder, stream, chunks: [], started: Date.now(), form };
  const time = form.querySelector("[data-record-time]");
  storyRecording = rec;
  recorder.addEventListener("dataavailable", (e) => { if (e.data.size) rec.chunks.push(e.data); });
  recorder.addEventListener("stop", () => {
    clearInterval(rec.timer);
    stream.getTracks().forEach((t) => t.stop());
    const seconds = (Date.now() - rec.started) / 1000;
    storyReady(form, new Blob(rec.chunks, { type: (recorder.mimeType || type || "audio/webm").split(";")[0] }), seconds);
    form.querySelector("[data-record]").hidden = false;
    form.querySelector("[data-record-stop]").hidden = true;
    time.textContent = t("{time} recorded: listen to it, then keep it.", { time: storyClock(seconds) });
    storyRecording = null;
  });
  storyReady(form, null, null);
  const file = form.querySelector('input[type="file"]');
  if (file) file.value = "";
  recorder.start(1000);
  form.querySelector("[data-record]").hidden = true;
  const stop = form.querySelector("[data-record-stop]");
  stop.hidden = false;
  stop.focus();
  const tick = () => {
    const seconds = (Date.now() - rec.started) / 1000;
    time.textContent = t("Recording… {time} of {most}", { time: storyClock(seconds), most: storyClock(most) });
    if (seconds >= most && recorder.state !== "inactive") recorder.stop();
  };
  tick();
  rec.timer = setInterval(tick, 500);
}
document.addEventListener("click", (e) => {
  const form = e.target.closest("form[data-story-form]");
  if (!form) return;
  if (e.target.closest("[data-record]")) storyStart(form);
  else if (e.target.closest("[data-record-stop]") && storyRecording?.recorder.state !== "inactive") {
    storyRecording?.recorder.stop();
  } else if (e.target.closest("[data-record-again]")) {
    storyReady(form, null, null);
    if (awaitingPage.size && !storyUnsent()) return location.reload();  // to show what was saved meanwhile (run())
    form.querySelector("[data-record-time]").textContent = "";
    const file = form.querySelector('input[type="file"]');
    if (file) file.value = "";
  }
});
document.addEventListener("change", (e) => {
  const input = e.target.closest?.('form[data-story-form] input[type="file"]');
  if (input) storyReady(input.closest("form"), input.files[0] || null, null);
});
document.addEventListener("submit", async (e) => {
  const form = e.target.closest("form[data-story-form]");
  if (!form) return;
  e.preventDefault();
  if (!form.storySound) {
    notice(t("Record something first, or pick a recording."), { error: true });
    return;
  }
  const url = new URL(form.dataset.storyForm, location.href);
  const title = form.elements.title?.value.trim();
  if (title) url.searchParams.set("title", title);
  if (form.elements.event?.value) url.searchParams.set("event", form.elements.event.value);
  if (form.storySeconds) url.searchParams.set("seconds", form.storySeconds.toFixed(1));
  const button = form.querySelector('button[type="submit"]');
  const label = button.textContent;
  const place = keysPlace();
  button.disabled = true;
  button.textContent = t("Keeping it…");
  try {
    const r = await request(url, { method: "POST", body: form.storySound,
                                   headers: { "Content-Type": form.storySound.type || "application/octet-stream" } });
    const answer = await r.json();
    form.storySound = null;  // kept: the page can be left
    draftSent(form, boxesHeld(form));
    later(answer.message || t("Kept."), { undo: answer.undo });
    keepKeysPlace(place);
    location.reload();
  } catch (err) {
    failed(err);
    button.disabled = false;
    button.textContent = label;
    keysBack(place);
  }
});
addEventListener("beforeunload", (e) => {  // a story being told, or not kept yet, isn't lost to a click elsewhere
  if (storyUnsent()) e.preventDefault();
});

// ---- Albums, favorites, tours with stories and the family book (albums.py, favorites.py, slideshow.py, book.py) ----

// A slideshow's title card (tours.title_card): the tour's or album's name, the time its photos span, its words, and
// how many photos it has. playTour shows it in place of a photo.
function titleCard(s) {
  const card = Object.assign(document.createElement("div"), { className: "title-card" });
  card.append(Object.assign(document.createElement("h2"), { textContent: s.title }));
  for (const text of [s.span, s.about, s.count]) {
    if (text) card.append(Object.assign(document.createElement("p"), { textContent: text }));
  }
  return card;
}

// ♡ on a photo's page (data-heart="url"): the viewer's own heart on it, given or taken off at once.
document.addEventListener("click", async (e) => {
  const button = e.target.closest("button[data-heart]");
  if (!button) return;
  const on = button.getAttribute("aria-pressed") !== "true", place = keysPlace();
  button.disabled = true;
  try {
    await post(button.dataset.heart, { on });
    button.setAttribute("aria-pressed", String(on));
    button.textContent = on ? "♥" : "♡";
    button.title = on ? t("One of your favorites: press to take the heart off (h)")
      : t("A favorite of yours? Tours and memories show favorites first (h)");
    notice(on ? t("One of your favorites now.") : t("No longer one of your favorites."));
  } catch (err) {
    failed(err);
  } finally {
    button.disabled = false;
    keysBack(place);
  }
});

// An album's photos in order (ol[data-album], album.html): a photo is picked up and put in its place, with a mouse
// at once, and on a touch screen once a finger has rested on it a moment, so a quick swipe still scrolls the page
// (phones don't start the browser's own drag and drop from a touch, and open a menu of their own on a held link). Or
// moved with ↑ ↓ (data-move, also for the keyboard). Held near the top or foot of the window, the page scrolls; Esc
// puts it back. Each new order is sent at once, but never two at a time: the server could keep the one before last.
// Moved again while one is on its way, the order then shown goes once that one is answered (or as the page is left).
// The page stays as it is.
const ordersSaving = new Map();  // an album's list whose order is on its way -> moved again since
const albumOrderNow = (list) => ({
  image_ids: [...list.querySelectorAll("li[data-image]")].map((li) => Number(li.dataset.image)) });
async function albumOrder(list) {
  markEarly(list);
  if (ordersSaving.has(list)) return void ordersSaving.set(list, true);
  let trouble;
  do {
    ordersSaving.set(list, false);
    trouble = null;
    await post(`/api/albums/${list.dataset.album}/order`, albumOrderNow(list)).catch((err) => (trouble = err));
  } while (ordersSaving.get(list));
  ordersSaving.delete(list);
  if (trouble) failed(trouble, t("The new order wasn't kept: {why}", { why: trouble.message }));
}
addEventListener("pagehide", () => ordersSaving.forEach((again, list) => {
  if (again) fetch(`/api/albums/${list.dataset.album}/order`, { method: "POST", keepalive: true,
    headers: { "X-Requested-With": "lineagebox", "Content-Type": "application/json" },
    body: JSON.stringify(albumOrderNow(list)) }).catch(() => {});
}));
// With Show places and dates (album.html), the photos dated before the photo ahead of them, marked ⚠ (class early),
// as albums.out_of_order marks them: worked out again in the new order, and their count above the photos said again.
// data-first and data-last are the earliest and latest each could have been taken; a photo with no date has none.
function markEarly(list) {
  let ahead = null, n = 0;
  list.querySelectorAll("li[data-image]").forEach((li) => {
    if (!li.dataset.first) return;
    const early = ahead !== null && li.dataset.last < ahead;
    li.classList.toggle("early", early);
    const when = li.querySelector(".photo-facts .when");
    if (when) when.title = early ? when.dataset.earlyTitle : "";
    n += early;
    ahead = li.dataset.first;
  });
  const count = document.querySelector("[data-early-count]");
  if (!count) return;  // not shown
  count.hidden = n === 0;
  count.querySelector("[data-early-text]").textContent = tn(
    "⚠ {n} photo is dated before the photo ahead of it: out of order, or its date is wrong.",
    "⚠ {n} photos are dated before the photo ahead of them: out of order, or their dates are wrong.", n);
  const well = document.querySelector("[data-all-well]");
  if (well) well.hidden = n > 0 || !!document.querySelector(".album-facts [data-flag]");
}
const HOLD_TO_PICK_UP = 350;  // ms a finger rests on a photo to pick it up (phones open their own menu at about 500)
const STILL = 8;  // px a press may wander and still be one: further, a mouse drags and a finger scrolls the page
document.querySelectorAll("ol[data-album]").forEach((list) => {
  // The photo pressed: li, mouse (its pointer id) or finger (its touch id), from and at ([x, y]); once picked up (up),
  // grip (where on the photo it was taken), home (what was after it), before (the order), ghost, top, frame; put once
  // put down, until the press ends.
  let held = null;
  let swallow = false;  // the click that ends a drag opens nothing
  const order = () => [...list.querySelectorAll("li[data-image]")].map((li) => li.dataset.image).join();
  const grip = (target) => !target.closest("button, input, textarea, form") && target.closest("li[data-image]");
  const moved = () => Math.hypot(held.at[0] - held.from[0], held.at[1] - held.from[1]) > STILL;
  const place = () => {  // the picture under the pointer, and the photo moved to where it points
    const [x, y] = held.at;
    held.ghost.style.transform = `translate(${x - held.grip[0]}px, ${y - held.grip[1]}px)`;
    const hit = document.elementFromPoint(x, y);
    const over = hit?.closest("li[data-image]");
    if (over && over !== held.li && over.parentElement === list) {
      const box = over.getBoundingClientRect();
      const after = x > box.left + box.width / 2;  // the photos wrap in rows: the side of the photo pointed at
      list.insertBefore(held.li, after ? over.nextSibling : over);
    } else if (hit === list) {  // the empty end of the last row: last
      const box = list.lastElementChild.getBoundingClientRect();
      if (y >= box.top && y <= box.bottom && x > box.right) list.append(held.li);
    }
  };
  const scroll = () => {  // near the top or foot of the window, the page scrolls on, faster nearer the edge
    if (!held?.up) return;
    const edge = Math.min(80, innerHeight / 5);
    const y = held.at[1];
    const by = y < held.top + edge ? (y - held.top - edge) / edge
      : y > innerHeight - edge ? (y - innerHeight + edge) / edge : 0;
    if (by) {
      scrollBy(0, Math.round(Math.max(-1, Math.min(1, by)) * 16) || Math.sign(by));
      place();
    }
    held.frame = requestAnimationFrame(scroll);
  };
  const pickUp = () => {
    const tile = held.li.querySelector(".tile");
    const box = tile.getBoundingClientRect();
    held.grip = [held.from[0] - box.left, held.from[1] - box.top];
    held.home = held.li.nextSibling;
    held.before = order();
    held.top = document.querySelector(".top")?.getBoundingClientRect().bottom || 0;  // under the page's header
    held.ghost = Object.assign(document.createElement("div"), { className: "album-ghost" });
    held.ghost.style.width = `${box.width}px`;
    held.ghost.style.height = `${box.height}px`;
    held.ghost.append(tile.querySelector("img").cloneNode());
    document.body.append(held.ghost);
    held.li.classList.add("dragging");
    document.body.classList.add("album-dragging");
    held.up = true;
    place();
    held.frame = requestAnimationFrame(scroll);
  };
  const putDown = (keep) => {  // where it is now, or (Esc, the touch cut off) back where it was
    clearTimeout(held.timer);
    if (!held.up) return;
    held.up = false;
    held.put = true;
    cancelAnimationFrame(held.frame);
    held.ghost.remove();
    held.li.classList.remove("dragging");
    document.body.classList.remove("album-dragging");
    if (!keep) list.insertBefore(held.li, held.home);
    if (order() !== held.before) albumOrder(list);
  };

  // A mouse: the photo goes with it once it has moved a little; a click that hasn't opens the photo as before.
  list.addEventListener("pointerdown", (e) => {
    if (e.pointerType !== "mouse" || e.button !== 0 || held) return;
    const li = grip(e.target);
    if (!li) return;
    e.preventDefault();  // no words selected as the mouse moves
    held = { li, mouse: e.pointerId, from: [e.clientX, e.clientY], at: [e.clientX, e.clientY] };
  });
  document.addEventListener("pointermove", (e) => {
    if (held?.mouse !== e.pointerId || held.put) return;
    held.at = [e.clientX, e.clientY];
    if (held.up) place();
    else if (moved()) pickUp();
  });
  const mouseUp = (e, keep) => {
    if (held?.mouse !== e.pointerId) return;
    putDown(keep);
    if (held.put) {
      swallow = true;
      setTimeout(() => (swallow = false));
    }
    held = null;
  };
  document.addEventListener("pointerup", (e) => mouseUp(e, true));
  document.addEventListener("pointercancel", (e) => mouseUp(e, false));
  document.addEventListener("click", (e) => {
    if (!swallow) return;
    e.preventDefault();
    e.stopPropagation();
    swallow = false;
  }, true);

  // A finger: held still a moment, the photo is picked up and the page stops scrolling under it. Touch events, not
  // pointer events: only a touchmove can still stop the page scrolling once the finger moves.
  const finger = (e) => held?.finger !== undefined && [...e.changedTouches].find((f) => f.identifier === held.finger);
  list.addEventListener("touchstart", (e) => {
    if (held) {  // a second finger: a pinch, not a photo picked up
      if (!held.up) {
        clearTimeout(held.timer);
        held = null;
      }
      return;
    }
    const li = e.touches.length === 1 && grip(e.target);
    if (!li) return;
    const [f] = e.changedTouches;
    held = { li, finger: f.identifier, from: [f.clientX, f.clientY], at: [f.clientX, f.clientY] };
    held.timer = setTimeout(pickUp, HOLD_TO_PICK_UP);
  }, { passive: true });
  list.addEventListener("touchmove", (e) => {
    const f = finger(e);
    if (!f) return;
    held.at = [f.clientX, f.clientY];
    if (held.up) {
      if (e.cancelable) e.preventDefault();
      place();
    } else if (!held.put && moved()) {  // a swipe: the page scrolls
      clearTimeout(held.timer);
      held = null;
    }
  }, { passive: false });
  const lifted = (e, keep) => {
    if (!finger(e)) return;
    putDown(keep);
    if (held.put && e.cancelable) e.preventDefault();  // a photo put down isn't opened as well
    held = null;
  };
  list.addEventListener("touchend", (e) => lifted(e, true));
  list.addEventListener("touchcancel", (e) => lifted(e, false));
  list.addEventListener("contextmenu", (e) => {  // a long press on a phone: the photo, not the phone's menu
    if (held?.finger !== undefined) e.preventDefault();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !held?.up) return;
    e.preventDefault();
    e.stopPropagation();  // only the photo goes back: no panel closes as well
    putDown(false);
  }, true);
});
document.addEventListener("click", (e) => {
  const button = e.target.closest("ol[data-album] button[data-move]");
  if (!button) return;
  const li = button.closest("li[data-image]");
  const other = button.dataset.move === "-1" ? li.previousElementSibling : li.nextElementSibling;
  if (!other) return;
  li.parentElement.insertBefore(li, button.dataset.move === "-1" ? other : other.nextSibling);
  button.focus();  // moved again with another press, or Enter
  albumOrder(li.parentElement);
});

// The family book (book.html): Print or save as a PDF opens the browser's print window.
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-print]")) window.print();
});

// ---- A shorter menu, first steps, plain words, light or dark, printing (base.html, home.html) ----------------------
// The round button's panel (who is signed in, how the site looks): it closes when the keyboard moves on out of it,
// so it never stays open over what has the focus next.
document.querySelector(".top .profile")?.addEventListener("focusout", (e) => {
  const profile = e.currentTarget;
  if (e.relatedTarget && !profile.contains(e.relatedTarget) && profile.querySelector(".profile-menu.open")) {
    openPanel(null);
  }
});

// Colors, in the round button's panel at the top: Automatic (as the computer or phone is set), Light or Dark, kept
// in this browser. theme.js puts the choice on every page before it is drawn; a press changes this page at once, and
// the panel stays open to try the other. Another tab of the site changing it changes this one too.
const THEME_KEY = "lineagebox-theme";
function showTheme(theme) {
  if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  else delete document.documentElement.dataset.theme;
  document.querySelectorAll("[data-theme-choice]").forEach((b) => {
    b.setAttribute("aria-pressed", String(b.dataset.themeChoice === (document.documentElement.dataset.theme || "")));
  });
}
showTheme(document.documentElement.dataset.theme);
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-theme-choice]");
  if (!button) return;
  e.stopPropagation();  // before the top bar's own click, which would close the menu
  const theme = button.dataset.themeChoice;
  try {
    if (theme) localStorage.setItem(THEME_KEY, theme);
    else localStorage.removeItem(THEME_KEY);
  } catch {}  // a browser that keeps nothing: this page only
  showTheme(theme);
}, true);
addEventListener("storage", (e) => {
  if (e.key === THEME_KEY) showTheme(e.newValue);
});

// Photo tiles, under Colors: Squares or Whole photos, and Small, Medium or Large, kept in this browser the same way
// (theme.js puts them on each page before it is drawn; app.css lays the grids out by them). "" is the usual one, kept
// as nothing. A change keeps the photo at the top of the screen where it was, as the rows move around it.
const LOOKS = { tiles: { key: "lineagebox-tiles", values: ["whole"] },
                tileSize: { key: "lineagebox-tile-size", values: ["s", "l"], steps: ["s", "", "l"] } };
function showLook(name, value) {
  const look = LOOKS[name];
  if (!look) return;
  value = look.values.includes(value) ? value : "";
  if ((document.documentElement.dataset[name] || "") === value) return;
  const tile = [...document.querySelectorAll(".grid > .tile")]
    .find((t) => t.getBoundingClientRect().bottom > (parseFloat(getComputedStyle(document.documentElement)
      .getPropertyValue("--header-h")) || 0));
  const was = tile?.getBoundingClientRect().top;
  if (value) document.documentElement.dataset[name] = value;
  else delete document.documentElement.dataset[name];
  if (tile && was !== undefined) scrollBy(0, tile.getBoundingClientRect().top - was);
  markLooks();
}
function markLooks() {
  document.querySelectorAll("[data-look]").forEach((b) => {
    b.setAttribute("aria-pressed", String((document.documentElement.dataset[b.dataset.look] || "") === b.dataset.lookValue));
  });
}
function chooseLook(name, value) {
  try {
    if (value) localStorage.setItem(LOOKS[name].key, value);
    else localStorage.removeItem(LOOKS[name].key);
  } catch {}  // a browser that keeps nothing: this page only
  showLook(name, value);
}
markLooks();
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-look]");
  if (!button) return;
  e.stopPropagation();  // the menu stays open, to try the others
  chooseLook(button.dataset.look, button.dataset.lookValue);
}, true);
addEventListener("storage", (e) => {
  for (const [name, look] of Object.entries(LOOKS)) if (e.key === look.key) showLook(name, e.newValue || "");
});
// Two fingers over a grid of photos (or Home's photos by the day): pinched apart, larger tiles; together, smaller (a
// step each time the fingers are a third further apart or closer). The grids don't let the page itself zoom
// (touch-action in app.css).
let pinch = null;
const fingersApart = (touches) => Math.hypot(touches[0].clientX - touches[1].clientX,
                                             touches[0].clientY - touches[1].clientY);
document.addEventListener("touchstart", (e) => {
  pinch = e.touches.length === 2 && e.target.closest?.(".grid, .day-tiles") ? fingersApart(e.touches) : null;
}, { passive: true });
document.addEventListener("touchmove", (e) => {
  if (!pinch || e.touches.length !== 2) return;
  const apart = fingersApart(e.touches), by = apart / pinch;
  if (by > 0.75 && by < 1.33) return;
  const steps = LOOKS.tileSize.steps;
  const at = steps.indexOf(document.documentElement.dataset.tileSize || "");
  const to = Math.min(steps.length - 1, Math.max(0, at + (by > 1 ? 1 : -1)));
  if (to !== at) chooseLook("tileSize", steps[to]);
  pinch = apart;
}, { passive: true });
document.addEventListener("touchend", () => { pinch = null; }, { passive: true });

// Through the years (person_years.html): someone's face a year at a time, lined up on the eyes (face_years.py), each
// fading into the next. ▶ plays on from the year shown (from the first, at the end), ‹ › and ← → step, a swipe on the
// face steps, the years under it pick one, and Another from this year shows the year's next best face, remembered in
// this browser for this person and this way of picking. Each picture is asked for as it is needed, and the next one
// just before, so the router makes them a few at a time; a late one never covers a newer one.
document.querySelectorAll("[data-years-player]").forEach((box) => {
  const strip = [...box.querySelectorAll("[data-years-go]")];
  const years = strip.map((b) => ({ year: b.dataset.year, alt: b.dataset.alt, faces: JSON.parse(b.dataset.faces) }));
  const stage = box.querySelector("[data-years-stage]");
  const playButton = box.querySelector("[data-years-play]");
  const speed = box.querySelector("[data-years-speed]");
  const other = box.querySelector("[data-years-other]");
  const keep = `lineagebox-years-${box.dataset.person}-${box.dataset.mode}`;
  let picks = {};
  try { picks = JSON.parse(localStorage.getItem(keep) || "{}") || {}; } catch {}
  let at = 0, asked = 0, playing = false, timer = null;
  const face = (i) => years[i].faces[(picks[years[i].year] || 0) % years[i].faces.length];
  const picture = (i) => `/face/${face(i).id}/eyes`;
  const seconds = () => parseFloat(speed.value) || 1.3;
  const setFade = () => box.style.setProperty("--fade", `${Math.min(1.1, seconds() * 0.7).toFixed(2)}s`);
  strip.forEach((b, i) => { if (picks[years[i].year]) b.querySelector("img").src = `/face/${face(i).id}`; });

  function label(i) {
    const f = face(i);
    box.querySelector("[data-years-year]").textContent = years[i].year;
    box.querySelector("[data-years-age]").textContent = f.age || "";
    box.querySelector("[data-years-date]").textContent = f.when;
    box.querySelector("[data-years-open]").href = `/image/${f.image}?ctx=${encodeURIComponent(box.dataset.ctx)}`;
    other.hidden = years[i].faces.length < 2;
  }
  function show(i) {
    at = Math.max(0, Math.min(years.length - 1, i));
    const mine = ++asked;
    strip.forEach((b, n) => (n === at ? b.setAttribute("aria-current", "true") : b.removeAttribute("aria-current")));
    const img = new Image();
    img.className = "years-face";
    img.alt = years[at].alt;
    img.width = 400;
    img.height = 500;
    const done = () => {
      if (mine !== asked) return;
      if (playing) {
        clearTimeout(timer);
        timer = setTimeout(next, seconds() * 1000);
      }
      if (at + 1 < years.length) new Image().src = picture(at + 1);  // ready for its turn
    };
    img.onload = () => {
      if (mine !== asked) return;
      label(at);
      stage.append(img);
      requestAnimationFrame(() => requestAnimationFrame(() => img.classList.add("on")));
      setTimeout(() => {  // the faces under it, once it has faded in
        while (img.isConnected && img.previousElementSibling) img.previousElementSibling.remove();
      }, parseFloat(getComputedStyle(box).getPropertyValue("--fade") || "1") * 1000 + 100);
      done();
    };
    img.onerror = done;  // its picture couldn't be made: the year stays marked, and playing goes on
    img.src = picture(at);
  }
  function next() {
    timer = null;
    if (!playing) return;
    if (at >= years.length - 1) stop();
    else show(at + 1);
  }
  function play() {
    playing = true;
    playButton.textContent = playButton.dataset.pauseLabel;
    music?.play();
    if (at >= years.length - 1) show(0);
    else timer = setTimeout(next, 250);
  }
  function stop() {
    playing = false;
    clearTimeout(timer);
    timer = null;
    playButton.textContent = playButton.dataset.playLabel;
    music?.pause();
  }
  const music = slideshowMusic(), muteButton = box.querySelector("[data-music-mute]");
  if (music && muteButton) {
    muteButton.hidden = false;
    const mute = musicButton(muteButton, music);
    muteButton.addEventListener("click", mute);
    document.addEventListener("keydown", (e) => {
      if (e.key === "m" && !e.altKey && !e.ctrlKey && !e.metaKey && !e.target.closest?.("input, select, textarea")) mute();
    });
  }
  setFade();
  speed.addEventListener("change", setFade);
  playButton.addEventListener("click", () => (playing ? stop() : play()));
  box.querySelectorAll("[data-years-step]").forEach((b) => b.addEventListener("click", () => {
    stop();
    show(at + Number(b.dataset.yearsStep));
  }));
  strip.forEach((b, i) => b.addEventListener("click", () => { stop(); show(i); }));
  other.addEventListener("click", () => {
    const y = years[at];
    picks[y.year] = ((picks[y.year] || 0) + 1) % y.faces.length;
    try { localStorage.setItem(keep, JSON.stringify(picks)); } catch {}
    strip[at].querySelector("img").src = `/face/${face(at).id}`;
    stop();
    show(at);
  });
  document.addEventListener("keydown", (e) => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.target.closest?.("input, select, textarea, [contenteditable]")) return;
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      stop();
      show(at + (e.key === "ArrowRight" ? 1 : -1));
    }
  });
  let swipe = null;
  stage.addEventListener("touchstart", (e) => { swipe = e.touches.length === 1 ? e.touches[0].clientX : null; },
                         { passive: true });
  stage.addEventListener("touchend", (e) => {
    const dx = swipe === null ? 0 : e.changedTouches[0].clientX - swipe;
    swipe = null;
    if (Math.abs(dx) < 40) return;
    stop();
    show(at + (dx < 0 ? 1 : -1));
  }, { passive: true });
  if (picks[years[0].year]) show(0);  // another face chosen for the first year: it, not the page's
});

// Through the years as a panel on someone's Home (_years_panel.html, loaded after the page): their face a year, each
// fading into the next on its own while the panel is on the screen, then from the first again; a click opens the
// whole of it. The faces chosen there (Every photo, Another from this year) are the ones shown. Those who ask their
// computer for less motion see the first year, still. Each picture is asked for just before its turn.
function yearsPanel(panel) {
  if (panel.dataset.ready !== undefined) return;
  panel.dataset.ready = "";
  const frames = JSON.parse(panel.dataset.frames);
  const stage = panel.querySelector(".years-panel-stage");
  const label = panel.querySelector("[data-years-year]");
  let picks = {};
  try { picks = JSON.parse(localStorage.getItem(`lineagebox-years-${panel.dataset.person}-all`) || "{}") || {}; } catch {}
  const picture = (i) => `/face/${frames[i].faces[(picks[frames[i].year] || 0) % frames[i].faces.length]}/eyes`;
  if (picks[frames[0].year]) stage.querySelector("img").src = picture(0);
  if (frames.length < 2 || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  let at = 0, timer = null, seen = false;
  const later = () => { if (!timer && seen && !document.hidden) timer = setTimeout(step, 1500); };
  function step() {
    timer = null;
    if (!seen || document.hidden || !panel.isConnected) return;
    const next = (at + 1) % frames.length;
    const img = new Image();
    img.className = "years-face";
    img.alt = "";
    img.width = 400;
    img.height = 500;
    img.onload = () => {
      at = next;
      stage.append(img);
      requestAnimationFrame(() => requestAnimationFrame(() => img.classList.add("on")));
      label.textContent = frames[at].year;
      setTimeout(() => { while (img.isConnected && img.previousElementSibling) img.previousElementSibling.remove(); },
                 1100);
      new Image().src = picture((at + 1) % frames.length);  // ready for its turn
      later();
    };
    img.onerror = () => { at = next; later(); };  // a picture that couldn't be made: the next year
    img.src = picture(next);
  }
  new IntersectionObserver(([e]) => { seen = e.isIntersecting; later(); }).observe(panel);
  document.addEventListener("visibilitychange", later);
  new Image().src = picture(1);
}
document.querySelectorAll("[data-years-panel]").forEach(yearsPanel);
document.querySelectorAll('[data-later*="/years"]').forEach((part) => {
  new MutationObserver(() => part.querySelectorAll("[data-years-panel]").forEach(yearsPanel))
    .observe(part, { childList: true });
});

// Printing a person's page or the Family page: the panels folded away print unfolded (a person's files another
// family tree names; the family by relationship), and fold again after. Reading into the tree, family tree programs
// and the ways to add to a person's page are left out of the print by the stylesheet.
let printUnfolded = [];
addEventListener("beforeprint", () => {
  if (!document.body.matches(".person-page, .family-page")) return;
  printUnfolded = [...document.querySelectorAll(
    "main details:is(.panel, .glance, .info-panel):not([open]):not(.read-panel):not(#gedcom)")];
  printUnfolded.forEach((d) => { d.open = true; });
});
addEventListener("afterprint", () => {
  printUnfolded.forEach((d) => { d.open = false; });
  printUnfolded = [];
});

// ---- Big pages in pieces, ticking photos, and keyboard and screen readers ------------------------------------------
// Keys of one letter or sign (?, /, g then a letter, and every data-key) can be turned off in the help panel: then a
// screen reader's or speech software's own keys reach it, and nothing happens when one is pressed by mistake. The
// arrow keys, Esc, Tab and Enter still work. Kept in this browser. (The key handlers above ask lettersOff().)
function lettersOff() {
  try { return localStorage.getItem("lineagebox-letter-keys") === "off"; } catch { return false; }
}
document.querySelectorAll("[data-letter-keys]").forEach((box) => {
  box.checked = !lettersOff();
  box.addEventListener("change", () => {
    try { localStorage.setItem("lineagebox-letter-keys", box.checked ? "on" : "off"); } catch {}
  });
});

// Put the ticked photos on the map (places.py): the map page says where, so the ids go with them in this tab and
// the map's placing panel reads them (PLACING, map.js). The ticks stay as they are: the photos don't leave the list.
const PLACING = "lineagebox-placing";
document.addEventListener("click", (e) => {
  const button = e.target.closest("[data-place-ticked]");
  if (!button) return;
  const form = button.closest("form.select-form");
  const ids = form ? tickedIds(form) : [];
  if (!ids.length) return;
  const first = form.querySelector(`input[name="image"][value="${ids[0]}"]`)?.closest("li, .tile, label");
  try {
    sessionStorage.setItem(PLACING, JSON.stringify({
      ids, back: location.pathname + location.search, thumb: first?.querySelector("img")?.getAttribute("src") || null,
      title: tn("this photo", "these {n} photos", ids.length),
    }));
  } catch {
    notice(t("That didn't work."), { error: true });
    return;
  }
  location.href = "/map?place=ticked";
});

// Ticks kept. A list with the tick-photos bar (form.select-form with .select-bar.bulk) keeps the photos ticked in it
// in this tab, under the list's address without its page or part: they stay ticked as more of the list loads, on its
// other pages and when the list is opened again, until they are moved away or Clear is pressed. Select all ticks the
// whole list where the page has it (script[data-everything]), loaded or not. Shift and a click (or Shift and Space)
// ticks, or unticks, every photo from the one last ticked.
function ticksKey() {
  const url = new URL(location.href);
  for (const name of ["page", "per", "select", "skip", "upto", "piece"]) url.searchParams.delete(name);
  return `lineagebox-ticks:${url.pathname}?${url.searchParams}`;
}
function ticksKept(form) {  // the ticked photos' ids, or null for a list whose ticks aren't kept
  if (!form?.matches?.("form.select-form") || !form.querySelector(".select-bar.bulk")) return null;
  try {
    const kept = JSON.parse(sessionStorage.getItem(ticksKey()) || "null");
    if (Array.isArray(kept)) return new Set(kept);
  } catch {}
  return new Set([...form.querySelectorAll('input[name="image"]:checked')].map((b) => Number(b.value)));
}
function keepTicks(set) {
  try { sessionStorage.setItem(ticksKey(), JSON.stringify([...set])); } catch {}
}
function forgetTicks() {
  try { sessionStorage.removeItem(ticksKey()); } catch {}
}
function tickedIds(form) {
  const kept = ticksKept(form);
  return kept ? [...kept] : [...form.querySelectorAll('input[name="image"]:checked')].map((b) => Number(b.value));
}
function tickEverything(form, on) {
  if (!on) return forgetTicks();
  let all = null;
  try { all = JSON.parse(form.querySelector("script[data-everything]")?.textContent || "null"); } catch {}
  const here = [...form.querySelectorAll('input[name="image"]')].map((b) => Number(b.value));
  keepTicks(new Set([...(ticksKept(form) ?? []), ...(all ?? here)]));
}
function sayTicked(form, n) {
  const said = form.querySelector("[data-ticked]");
  if (!said) return;
  const here = form.querySelectorAll('input[name="image"]:checked').length;
  said.textContent = !n ? "" : t("{n} ticked", { n: num(n) })
    + (n > here ? t(" ({n} not shown here)", { n: num(n - here) }) : "");
}
function showTicks(form) {
  const kept = ticksKept(form);
  if (!kept) return;
  form.querySelectorAll('input[name="image"]').forEach((b) => (b.checked = kept.has(Number(b.value))));
  updateSelection(form);
}
let shiftTick = false;
let lastTick = null;
document.addEventListener("pointerdown", (e) => {  // not the click a photo's label passes on to its box
  if (e.target.closest?.(".grid.selectable .pick")) shiftTick = e.shiftKey;
}, true);
document.addEventListener("keydown", (e) => {
  if (e.key === " " && e.target.matches?.('.pick input[name="image"]')) shiftTick = e.shiftKey;
}, true);
document.addEventListener("change", (e) => {
  const box = e.target;
  const form = box.matches?.('input[type="checkbox"][name="image"]') && box.closest("form.select-form");
  if (!form) return;
  let changed = [box];
  const boxes = [...form.querySelectorAll('input[name="image"]')];
  if (shiftTick && lastTick && lastTick !== box && boxes.includes(lastTick)) {  // the photos between the two
    const [a, b] = [boxes.indexOf(lastTick), boxes.indexOf(box)].sort((x, y) => x - y);
    changed = boxes.slice(a, b + 1);
    changed.forEach((other) => (other.checked = box.checked));
  }
  shiftTick = false;
  lastTick = box;
  const kept = ticksKept(form);
  if (kept) {
    changed.forEach((b) => (b.checked ? kept.add(Number(b.value)) : kept.delete(Number(b.value))));
    keepTicks(kept);
  }
  updateSelection(form);
});
document.querySelectorAll("form.select-form").forEach((form) => {
  showTicks(form);
  // photos loaded into the list later (its next piece, a person's age group opened) are ticked as they were left
  new MutationObserver((records) => {
    const added = records.some((r) => [...r.addedNodes].some((n) => n.nodeType === 1
      && (n.matches('input[name="image"]') || n.querySelector('input[name="image"]'))));
    if (added) showTicks(form);
  }).observe(form, { childList: true, subtree: true });
});

// Pieces (pieces.py, _pieces.html). The next piece of a long page loads as the page is scrolled near its end (and on
// a press of Show more); Show earlier photos loads the piece before, keeping the photos in view where they are. A
// month the page already has gets the piece's photos of it, without a second heading. The address follows what is
// loaded (?skip= ?upto=), so Back from a photo, or loading the page again, shows the same photos in the same places.
function pieceAddress(href) {
  const url = new URL(href, location.href);
  url.searchParams.set("piece", "1");
  return url;
}
function keepPlace(holder) {
  const url = new URL(location.href);
  const start = Number(holder.dataset.start);
  if (start) url.searchParams.set("skip", start);
  else url.searchParams.delete("skip");
  url.searchParams.set("upto", holder.dataset.end);
  history.replaceState(history.state, "", url);
}
async function loadPiece(link, before) {
  if (link.dataset.loading) return;
  link.dataset.loading = "1";
  const holder = link.closest("[data-pieces]");
  const label = link.innerHTML;
  link.textContent = t("Loading…");
  try {
    const r = await request(pieceAddress(before ? link.dataset.earlier : link.href));
    const part = document.createElement("template");
    part.innerHTML = await r.text();
    const pressed = document.activeElement === link;
    const first = part.content.querySelector("[data-piece] .tile")?.id;
    addPiece(holder, part.content.querySelector("[data-piece]"), before);
    if (pressed && first) {  // pressed from the keyboard: it goes on from the first photo loaded
      const tile = document.getElementById(first);
      (tile?.matches("a") ? tile : tile?.querySelector("input"))?.focus();
    }
  } catch (err) {
    delete link.dataset.loading;
    link.innerHTML = label;
    failed(err, t("More photos didn't load: {why}", { why: err.message }));
  }
}
function addPiece(holder, piece, before) {
  const anchor = before ? holder.querySelector(".tile") : null;  // what is in view stays where it is
  const top = anchor?.getBoundingClientRect().top;
  const mark = holder.querySelector(before ? ".pieces-earlier" : ".pieces-more");
  const at = before ? mark?.nextElementSibling ?? null : mark;  // after Show earlier, or before Show more
  for (const node of [...piece.children]) {
    if (node.matches(".pieces-earlier, .pieces-more")) continue;
    const { gridPart, gridHead, once } = node.dataset;  // (not data-part: the Settings page's)
    if ((gridHead && holder.querySelector(`[data-grid-head="${gridHead}"]`))
        || (once && holder.querySelector(`[data-once="${once}"]`))) continue;
    const same = gridPart && holder.querySelector(`.grid[data-grid-part="${gridPart}"]`);
    if (same) before ? same.prepend(...node.children) : same.append(...node.children);
    else holder.insertBefore(node, at);
  }
  const link = piece.querySelector(before ? ".pieces-earlier" : ".pieces-more");
  if (mark && link) mark.replaceWith(link);
  else mark?.remove();
  if (before) holder.dataset.start = piece.dataset.start;
  else holder.dataset.end = piece.dataset.end;
  if (anchor) scrollBy(0, anchor.getBoundingClientRect().top - top);
  keepPlace(holder);
  watchMore(holder);
  markScrubber(holder.closest(".pieced"));
}
const moreSeen = "IntersectionObserver" in window ? new IntersectionObserver((seen) => {
  seen.forEach((s) => s.isIntersecting && loadPiece(s.target, false));
}, { rootMargin: "0px 0px 1200px 0px" }) : null;
function watchMore(holder) {
  const more = holder.querySelector(".pieces-more a[data-more]");
  if (more && moreSeen) moreSeen.observe(more);
}
document.querySelectorAll("[data-pieces]").forEach(watchMore);
document.addEventListener("click", (e) => {
  const link = e.target.closest("[data-pieces] a[data-more], [data-pieces] a[data-earlier]");
  if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button > 0) return;
  e.preventDefault();
  loadPiece(link, "earlier" in link.dataset);
});

// The scrubber: a year or month already loaded is scrolled to (and its first photo has the focus, for the keyboard);
// one further away loads the page from there. The one in view is marked as the page scrolls.
document.addEventListener("click", (e) => {
  const a = e.target.closest("[data-scrubber] a[data-at]");
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button > 0) return;
  const holder = a.closest(".pieced")?.querySelector("[data-pieces]");
  const at = Number(a.dataset.at);
  const target = document.getElementById(new URL(a.href).hash.slice(1));
  if (!holder || !target || at < Number(holder.dataset.start) || at >= Number(holder.dataset.end)) return;
  e.preventDefault();
  target.scrollIntoView({ block: "start" });
  const first = target.matches("a, input") ? target
    : target.querySelector("a, input") ?? target.nextElementSibling?.querySelector("a.tile, .tile input");
  first?.focus({ preventScroll: true });
});
function markScrubber(pieced) {
  const nav = pieced?.querySelector("[data-scrubber]");
  if (!nav) return;
  const tiles = pieced.querySelectorAll(".pieces .tile[data-ym]");
  const strip = nav.getBoundingClientRect();  // on a phone a strip at the top, which the photos pass under
  const line = strip.height < innerHeight / 3 && strip.top < innerHeight / 3 ? strip.bottom : 60;
  let lo = 0, hi = tiles.length - 1, found = -1;
  while (lo <= hi) {  // the first photo not yet scrolled past
    const mid = (lo + hi) >> 1;
    if (tiles[mid].getBoundingClientRect().bottom > line) [found, hi] = [mid, mid - 1];
    else lo = mid + 1;
  }
  if (found < 0) return;
  const ym = tiles[found].dataset.ym;
  let shown = null;
  nav.querySelectorAll("a[data-ym]").forEach((a) => {
    const on = a.dataset.ym === (a.dataset.ym.length === 4 ? ym.slice(0, 4) : ym);
    if (on) a.setAttribute("aria-current", "true");
    else a.removeAttribute("aria-current");
    if (a.parentElement.matches(".scrub-year")) a.parentElement.classList.toggle("on", on);
    if (on) shown = a;
  });
  if (!shown) return;
  const r = shown.getBoundingClientRect(), n = nav.getBoundingClientRect();
  if (r.top < n.top) nav.scrollTop -= n.top - r.top + 8;
  else if (r.bottom > n.bottom) nav.scrollTop += r.bottom - n.bottom + 8;
  if (r.left < n.left) nav.scrollLeft -= n.left - r.left + 16;
  else if (r.right > n.right) nav.scrollLeft += r.right - n.right + 16;
}
let scrubbing = false;
addEventListener("scroll", () => {
  if (scrubbing || !document.querySelector("[data-scrubber]")) return;
  scrubbing = true;
  requestAnimationFrame(() => {
    scrubbing = false;
    document.querySelectorAll(".pieced").forEach(markScrubber);
  });
}, { passive: true });

// A person's age groups: Show more opens by itself as it is scrolled near, as a long page's pieces do.
const groupMore = "IntersectionObserver" in window ? new IntersectionObserver((seen) => {
  seen.forEach((s) => {
    if (s.isIntersecting && s.target.isConnected) {
      s.target.open = true;
      groupMore.unobserve(s.target);
    }
  });
}, { rootMargin: "0px 0px 800px 0px" }) : null;
document.querySelectorAll(".life-story").forEach((life) => {
  if (!groupMore) return;
  const watch = () => life.querySelectorAll("details.period-photos.more:not([open])")
    .forEach((d) => groupMore.observe(d));
  watch();
  new MutationObserver(watch).observe(life, { childList: true, subtree: true });
});

// ---- Other languages (i18n.py, docs/translating.md) -----------------------------------------------------------------
// Every message a script shows goes through t("English text", { name: value }), and one that counts something through
// tn("{n} photo", "{n} photos", n). A page in another language carries its translations (#lineagebox-text, from
// i18n.script_catalog); an English page carries none, and each text is shown as it is written. {name} in a text is
// filled from the values; tn fills {n} with the number as num() writes it. Function declarations, so the parts above
// can use them however early they run.
function scriptText() {
  if (scriptText.kept === undefined) {
    try {
      scriptText.kept = JSON.parse(document.getElementById("lineagebox-text")?.textContent || "{}");
    } catch {
      scriptText.kept = {};
    }
  }
  return scriptText.kept;
}

function fillIn(text, values) {
  return values ? text.replace(/\{(\w+)\}/g, (all, name) => (name in values ? String(values[name]) : all)) : text;
}

function t(text, values) {
  const said = scriptText().text?.[text];
  return fillIn(typeof said === "string" && said ? said : text, values);
}

// the plural form a translation's rule picks (a table for 0-199, as i18n.PLURAL_TABLE), else English's one or many
function tn(one, many, n, values) {
  const forms = scriptText().text?.[one], table = scriptText().plural;
  let said = n === 1 ? one : many;
  if (Array.isArray(forms) && Array.isArray(table)) said = forms[table[n < table.length ? n : 100 + (n % 100)]] || said;
  return fillIn(said, { n: num(n), ...values });
}

// a number as the page's language writes it (in English, as this browser does, as before)
function num(n) {
  return Number(n).toLocaleString(scriptText().text ? document.documentElement.lang : undefined);
}

// text put into an attribute of HTML made here (a translation may hold quotes)
// What the server asks to choose from (result.choose: a title, words, items to tick and the answers yes and no), as a
// dialog: resolves to the ids ticked (yes), [] (no), or null when it is closed without an answer (Esc, Cancel). One
// with a value asks for a text instead, in a box holding it (a birth name with first names to check): it resolves
// to the text (yes, or Enter) or to ask.keep (no).
function choose(ask) {
  return new Promise((resolve) => {
    const make = (tag, props = {}, ...kids) => {
      const el = Object.assign(document.createElement(tag), props);
      el.append(...kids);
      return el;
    };
    const box = make("dialog", { className: "choose" });
    const form = make("form", { method: "dialog" });
    const list = make("ul");
    for (const item of ask.items ?? []) {
      const tick = make("input", { type: "checkbox", value: String(item.id), checked: item.checked !== false });
      const label = make("label", {}, tick, " ", item.label);
      if (item.detail) label.append(" ", make("span", { className: "hint inline", textContent: item.detail }));
      list.append(make("li", {}, label));
    }
    const yes = make("button", { type: "submit", value: "yes", className: "primary", textContent: ask.yes });
    const no = make("button", { type: "submit", value: "no", textContent: ask.no });
    const cancel = make("button", { type: "submit", value: "cancel", className: "quiet", textContent: t("Cancel") });
    const field = ask.value === undefined ? null : make("input", { type: "text", value: ask.value, maxLength: 120 });
    field?.setAttribute("aria-label", ask.title);
    field?.addEventListener("input", () => (yes.disabled = !field.value.trim()));
    const text = () => field.value.split(/\s+/).filter(Boolean).join(" ");
    form.append(make("h2", { textContent: ask.title }));
    if (ask.text) form.append(make("p", { className: "hint", textContent: ask.text }));
    form.append(field ? make("p", {}, field) : list, make("p", { className: "choose-answers" }, yes, no, cancel));
    box.append(form);
    document.body.append(box);
    const ticked = () => [...list.querySelectorAll("input:checked")].map((b) => Number(b.value));
    list.addEventListener("change", () => (yes.disabled = ticked().length === 0));
    box.addEventListener("close", () => {
      const answer = box.returnValue;
      const got = field ? (answer === "yes" ? text() : ask.keep) : (answer === "yes" ? ticked() : []);
      box.remove();
      resolve(answer === "yes" || answer === "no" ? got : null);
    });
    box.showModal();
    if (field) {
      field.focus();
      field.setSelectionRange(field.value.length, field.value.length);  // at the end, to change any of it
    } else yes.focus();
  });
}

function attrText(text) {
  return String(text).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

// A journey's stops as [lat, lng] points to draw the way through (map.js, journey.js): each is reached the short way
// round the world from the one before, so the longitude runs on past 180 over the Pacific (Sydney at 151 to Los Angeles
// at 242, not back over Africa to -118).
function wayRound(stops) {
  let last = null;
  return stops.map((s) => {
    last = last === null ? s.lon : s.lon + 360 * Math.round((last - s.lon) / 360);
    return [s.lat, last];
  });
}

// An arc between two places, bowed to one side as travel maps draw it, as [lat, lng] points for a line to follow
// (map.js, journey.js). The bow is worked out in the map's own projection, so it looks the same wherever it is and
// whatever way it goes; the points are evenly spaced along it, which is what the drawing and the light go by.
function arcThrough(map, from, to, bend = 0.2, steps = 40) {
  const ZOOM = 18;
  const a = map.project(from, ZOOM), b = map.project(to, ZOOM);
  const over = { x: (a.x + b.x) / 2 + (b.y - a.y) * bend,     // left of the way traveled: the arc bows north
                 y: (a.y + b.y) / 2 - (b.x - a.x) * bend };
  const out = [];
  for (let i = 0; i <= steps; i++) {
    const k = i / steps, j = 1 - k;
    const point = map.unproject([j * j * a.x + 2 * j * k * over.x + k * k * b.x,
                                 j * j * a.y + 2 * j * k * over.y + k * k * b.y], ZOOM);
    out.push([point.lat, point.lng]);
  }
  return out;
}

// Which way a leg of a journey goes where its arrow sits, in degrees from east, for rotating the arrow glyph.
function arcTurn(points, at) {
  const a = points[Math.max(0, at - 1)], b = points[Math.min(points.length - 1, at + 1)];
  const east = (b[1] - a[1]) * Math.cos(((a[0] + b[0]) / 2) * Math.PI / 180);
  return Math.round(Math.atan2(-(b[0] - a[0]), east) * 180 / Math.PI);
}

// Whether this computer or phone was asked to show less movement: an animation then goes straight to its end.
function stillPlease() {
  return window.matchMedia?.("(prefers-reduced-motion: reduce)").matches === true;
}

// The credit under a map ([map] attribution in config.toml), which Leaflet shows as HTML: its words and its links
// to http(s) addresses, nothing else, whoever wrote it. Read in a document of its own, where nothing in it runs.
function credit(html) {
  const out = document.createElement("span");
  const add = (node, into) => {
    for (const n of node.childNodes) {
      if (n.nodeType === Node.TEXT_NODE) into.append(n.textContent);
      else if (n.nodeName === "A" && /^https?:\/\//i.test(n.getAttribute("href") || "")) {
        into.append(Object.assign(document.createElement("a"),
                                  { href: n.getAttribute("href"), textContent: n.textContent }));
      } else if (n.nodeType === Node.ELEMENT_NODE) add(n, into);
    }
  };
  add(new DOMParser().parseFromString(html || "", "text/html").body, out);
  return out.innerHTML;
}
