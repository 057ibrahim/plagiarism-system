(function () {
  // confirm dialogs for destructive forms
  document.addEventListener("submit", function (e) {
    var msg = e.target.getAttribute && e.target.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) e.preventDefault();
  });

  // search box filters the rows of every table on the page
  var box = document.getElementById("table-search");
  if (box) box.addEventListener("input", function () {
    var q = box.value.trim().toLowerCase();
    document.querySelectorAll("table.data tbody tr").forEach(function (tr) {
      if (tr.querySelector(".empty")) return;
      tr.style.display = !q || tr.textContent.toLowerCase().indexOf(q) !== -1 ? "" : "none";
    });
  });

  // live status: while a submission is queued/scanning, poll until the background worker finishes
  var pending = {};
  document.querySelectorAll("[data-sub][data-state]").forEach(function (b) {
    var s = b.getAttribute("data-state");
    if (s.indexOf("queued") === 0 || s.indexOf("processing") === 0) pending[b.getAttribute("data-sub")] = s;
  });
  var ids = Object.keys(pending);
  if (!ids.length) return;
  var timer = setInterval(function () {
    fetch("/api/submissions/status?ids=" + ids.join(","), { credentials: "same-origin" })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        for (var i = 0; i < ids.length; i++) {
          var now = data[ids[i]];
          if (now && now !== pending[ids[i]] && !/^(queued|processing)/.test(now)) {
            clearInterval(timer);
            window.location.reload();
            return;
          }
        }
      }).catch(function () {});
  }, 2500);
})();
