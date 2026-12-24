// The Timeline page (timeline.html): pointing at a year shows its events for a moment, as pointing at Events beside it
// does (app.js, data-glance). The year is a link of its own rather than part of what folds the events out, so app.js
// is told when the pointer comes to it and leaves it.
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".year-row > a.year").forEach((year) => {
    const events = year.nextElementSibling, heading = events.querySelector("summary");
    for (const what of ["mouseenter", "mouseleave"]) {
      year.addEventListener(what, () => [events, heading].forEach((el) => el.dispatchEvent(new MouseEvent(what))));
    }
  });
});
