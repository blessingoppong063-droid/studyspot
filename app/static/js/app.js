// Room page: tapping an hour on the strip picks it in the form; the summary updates live.
(function () {
  var form = document.getElementById("book-form");
  if (!form) return;
  var start = form.elements["start_hour"], dur = form.elements["duration"], seats = form.elements["seats"];
  var out = document.getElementById("summary");
  function pad(n) { return (n < 10 ? "0" : "") + n; }
  function update() {
    if (!start.value) { out.textContent = "Pick a start time from the strip above."; return; }
    var s = parseInt(start.value, 10), d = parseInt(dur.value, 10), n = parseInt(seats.value, 10) || 1;
    out.textContent = n + (n === 1 ? " seat" : " seats") + ", " + pad(s) + ":00 to " + pad(s + d) + ":00";
    document.querySelectorAll(".cell").forEach(function (c) {
      c.classList.toggle("sel", c.dataset.hour === start.value);
    });
  }
  document.querySelectorAll(".cell[data-hour]").forEach(function (c) {
    c.addEventListener("click", function () {
      if (c.classList.contains("full") || c.classList.contains("past")) return;
      start.value = c.dataset.hour; update(); form.scrollIntoView({ behavior: "smooth", block: "center" });
    });
  });
  [start, dur, seats].forEach(function (el) { el.addEventListener("input", update); });
  update();
})();
