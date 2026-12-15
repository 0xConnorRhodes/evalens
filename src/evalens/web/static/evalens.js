(function () {
  var dz = document.getElementById('drop-zone');
  if (dz) { dz.addEventListener('dragover', function (e) { e.preventDefault(); dz.classList.add('dragover'); }); dz.addEventListener('dragleave', function () { dz.classList.remove('dragover'); }); dz.addEventListener('drop', function (e) { e.preventDefault(); dz.classList.remove('dragover'); var input = dz.querySelector('input[type=file]'); if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; } }); }
  var pdfTimer = null;
  function setPdfPage(page) {
    var f = document.getElementById('pdf-frame');
    if (!f || !page) return;
    var base = f.dataset.pdfBase || f.src.split('#')[0];
    if (!base || base === 'about:blank') return;
    f.dataset.pdfBase = base;
    var target = base + '#page=' + page;
    if (f.src === target && !pdfTimer) return;
    // Chrome's embedded PDF viewer ignores fragment-only src changes once
    // the document has loaded, so a page change must force a fresh load of
    // the iframe document at the new fragment: blank the frame, then set
    // the target on the next tick. The PDF is local, so the reload is cheap.
    f.dataset.pdfTarget = target;
    if (pdfTimer) return;
    f.src = 'about:blank';
    pdfTimer = setTimeout(function () { pdfTimer = null; f.src = f.dataset.pdfTarget; }, 30);
  }
  window.evalensSetPdfPage = setPdfPage;
  document.addEventListener('click', function (e) { var a = e.target.closest('.page-link-inline'); if (a) { e.preventDefault(); setPdfPage(a.dataset.page); } var row = e.target.closest('tr.review-field'); if (row && row.dataset.page) { setPdfPage(row.dataset.page); } });
  document.body.addEventListener('htmx:afterSwap', function () {
    var d = document.getElementById('review-data');
    var f = document.getElementById('pdf-frame');
    var pane = document.getElementById('pdf-pane');
    if (!d || !d.dataset.datasheetId) {
      // No current review item, or none with a datasheet: clear the frame
      // so a departed camera's PDF does not stay on screen.
      if (f) { f.dataset.pdfBase = ''; f.src = 'about:blank'; }
      if (pane) pane.classList.add('d-none');
      return;
    }
    if (pane) pane.classList.remove('d-none');
    if (!f) return;
    if (f.src.indexOf('/datasheets/' + d.dataset.datasheetId) === -1) { f.dataset.pdfBase = '/datasheets/' + d.dataset.datasheetId; f.src = f.dataset.pdfBase + '#page=' + (d.dataset.firstPage || 1); } else { setPdfPage(d.dataset.firstPage); }
  });
  var idx = 0;
  function rows() { return Array.prototype.slice.call(document.querySelectorAll('tr.review-field')); }
  function focusRow(i) { var r = rows(); if (!r.length) return; idx = Math.max(0, Math.min(i, r.length - 1)); r[idx].focus(); if (r[idx].dataset.page) setPdfPage(r[idx].dataset.page); }
  document.addEventListener('keydown', function (e) {
    var tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
    if (!document.getElementById('review-data')) return;
    var k = e.key;
    if (k === 'a') { var f = document.getElementById('approve-form'); if (f) { e.preventDefault(); f.requestSubmit(); } }
    else if (k === 'j') { e.preventDefault(); focusRow(idx + 1); }
    else if (k === 'k') { e.preventDefault(); focusRow(idx - 1); }
    else if (k === 'e') { var r = rows()[idx]; if (r) { var form = r.querySelector('.edit-form'); if (form) { form.classList.remove('d-none'); var inp = form.querySelector('input[name=value]'); if (inp) inp.focus(); } } }
    else if (k === 'x') { var r2 = rows()[idx]; if (r2) { var b = r2.querySelector('.reject-btn'); if (b) b.click(); } }
    else if (k === 'v') { var v = document.getElementById('verify-btn'); if (v) v.click(); }
    else if (k === 'r') { var n = document.getElementById('requeue-note'); if (n) n.focus(); }
    else if (k === 'd') { var d = document.getElementById('wrong-ds-btn'); if (d) d.click(); }
    else if (k === 's') { var s = document.getElementById('skip-btn'); if (s) window.location = s.href; }
    else if (k === '?') { var h = document.getElementById('key-help'); if (h) h.classList.toggle('d-none'); }
  });
})();
