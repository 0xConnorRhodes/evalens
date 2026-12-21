(function () {
  var dz = document.getElementById('drop-zone');
  if (dz) { dz.addEventListener('dragover', function (e) { e.preventDefault(); dz.classList.add('dragover'); }); dz.addEventListener('dragleave', function () { dz.classList.remove('dragover'); }); dz.addEventListener('drop', function (e) { e.preventDefault(); dz.classList.remove('dragover'); var input = dz.querySelector('input[type=file]'); if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; } }); }

  var dsZoom = 100, dsPage = 1, dsCount = null;
  function viewer() { return document.getElementById('datasheet-viewer'); }
  function showPage(page, quote) {
    var v = viewer(); if (!v || !page) return;
    dsPage = Math.max(1, parseInt(page, 10) || 1);
    if (dsCount) dsPage = Math.min(dsPage, dsCount);
    v.dataset.page = dsPage;
    document.getElementById('ds-page-input').value = dsPage;
    document.getElementById('ds-page-img').src = '/datasheets/' + v.dataset.datasheetId + '/page/' + dsPage;
    var box = document.getElementById('ds-highlights'); box.innerHTML = '';
    document.getElementById('ds-not-found').classList.add('d-none');
    var url = '/datasheets/' + v.dataset.datasheetId + '/highlight?page=' + dsPage + '&quote=' + encodeURIComponent(quote || '');
    fetch(url).then(function (r) { return r.json(); }).then(function (data) {
      dsCount = data.page_count;
      document.getElementById('ds-page-count').textContent = dsCount;
      if (quote && !data.found) document.getElementById('ds-not-found').classList.remove('d-none');
      data.rects.forEach(function (r) {
        var d = document.createElement('div');
        d.className = 'ds-highlight';
        d.style.cssText = 'position:absolute;background:rgba(255,213,0,.45);outline:2px solid #d39e00;left:' + (r.x*100) + '%;top:' + (r.y*100) + '%;width:' + (r.w*100) + '%;height:' + (r.h*100) + '%';
        box.appendChild(d);
      });
      var first = box.firstChild;
      if (first) first.scrollIntoView({block: 'center'});
    });
  }
  function selectRow(row) {
    document.querySelectorAll('tr.review-field.selected').forEach(function (r) { r.classList.remove('selected', 'table-primary'); });
    if (row) { row.classList.add('selected', 'table-primary'); if (row.dataset.page) showPage(row.dataset.page, row.dataset.quote); }
  }
  window.evalensSetPdfPage = function (page) { showPage(page, ''); };
  document.addEventListener('click', function (e) {
    var a = e.target.closest('.page-link-inline');
    var row = e.target.closest('tr.review-field');
    if (a) { e.preventDefault(); if (row) selectRow(row); else showPage(a.dataset.page, ''); return; }
    if (row) selectRow(row);
    if (e.target.id === 'ds-prev') showPage(dsPage - 1, '');
    if (e.target.id === 'ds-next') showPage(dsPage + 1, '');
    if (e.target.id === 'ds-zoom-in' || e.target.id === 'ds-zoom-out') {
      dsZoom = Math.max(50, Math.min(400, dsZoom + (e.target.id === 'ds-zoom-in' ? 25 : -25)));
      document.getElementById('ds-page-wrap').style.width = dsZoom + '%';
    }
  });
  document.addEventListener('change', function (e) { if (e.target.id === 'ds-page-input') showPage(e.target.value, ''); });
  document.body.addEventListener('htmx:afterSwap', function () {
    var d = document.getElementById('review-data');
    var pane = document.getElementById('pdf-pane');
    var v = viewer();
    var none = document.getElementById('ds-none');
    if (!d || !d.dataset.datasheetId) {
      if (pane) pane.classList.remove('d-none');
      if (v) v.classList.add('d-none');
      if (none) none.classList.remove('d-none');
      return;
    }
    if (pane) pane.classList.remove('d-none');
    if (v) v.classList.remove('d-none');
    if (none) none.classList.add('d-none');
    if (v && v.dataset.datasheetId !== d.dataset.datasheetId) {
      v.dataset.datasheetId = d.dataset.datasheetId;
      document.getElementById('ds-raw').href = '/datasheets/' + d.dataset.datasheetId;
      dsCount = null;
    }
    var first = document.querySelector('tr.review-field[data-page]:not([data-page=""])');
    if (first) selectRow(first); else showPage(d.dataset.firstPage || 1, '');
  });
  if (viewer() && viewer().dataset.datasheetId) {
    var firstRow = document.querySelector('tr.review-field[data-page]:not([data-page=""])');
    if (firstRow) selectRow(firstRow); else showPage(viewer().dataset.page || 1, '');
  }
  var idx = 0;
  function rows() { return Array.prototype.slice.call(document.querySelectorAll('tr.review-field')); }
  function focusRow(i) { var r = rows(); if (!r.length) return; idx = Math.max(0, Math.min(i, r.length - 1)); r[idx].focus(); selectRow(r[idx]); }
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
