"use strict";
/* Runs before the web page's own scripts, only in the example: stops the clock at the day the example
   data was made, says that it is an example, and takes away what cannot work without a backend. */

(() => {
  sessionStorage.removeItem("tries");

  // Five in the afternoon of that day, in the visitor's own time zone; it goes on from there.
  const RealDate = Date;
  const shift = new RealDate(`${document.currentScript.dataset.today}T17:00:00`).getTime() - RealDate.now();
  window.Date = class extends RealDate {
    constructor(...a) {
      if (a.length) super(...a);
      else super(RealDate.now() + shift);
    }
    static now() { return RealDate.now() + shift; }
  };

  document.addEventListener("DOMContentLoaded", () => {
    const p = document.createElement("p");
    p.className = "message ok";
    p.innerHTML = `This is an example with made-up workouts. You can look around, but nothing is saved.
      <a href="https://github.com/Johboh/workout-tracker-backend">About Workout Tracker</a>`;
    document.querySelector("header.top").after(p);
    document.querySelector("#range option[value=custom]").remove();
  });

  // A file to save is not asked for through the service worker.
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#export-save")) return;
    e.preventDefault();
    e.stopPropagation();
    document.querySelector("#export-count").textContent = "Not in this example.";
  }, true);
})();
