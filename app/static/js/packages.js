/* Card packages (design pass).
 * Overview: tabs (mine / public), search over names and the cards inside, format chips, color pips (the
 * package must contain every chosen color), sorting; "+ New package" opens a small dialog.
 * Package page: "Add to a deck…" opens a dialog that loads the deck's boards and a preview (new cards, cards
 * already in the deck, cards outside the deck's colors). All text comes from the page; inserted with textContent.
 */
(function () {
    'use strict';

    function openModal(m) { if (m) { m.hidden = false; var f = m.querySelector('input, select, button'); if (f) { f.focus(); } } }
    function closeModal(m) { if (m) { m.hidden = true; } }
    document.addEventListener('click', function (e) {
        var c = e.target.closest ? e.target.closest('[data-pk-close]') : null;
        if (c) { closeModal(c.closest('.ch-modal')); }
    });
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') { return; }
        document.querySelectorAll('.ch-modal:not([hidden])').forEach(closeModal);
    });

    /* ── overview ───────────────────────────────────────────────────────────────────────────────── */
    var grid = document.querySelector('.pk-grid');
    if (grid) {
        var state = { tab: 'own', q: '', format: '', colors: [], sort: 'name' };
        var tiles = Array.prototype.slice.call(grid.querySelectorAll('.pk-tile:not(.pk-tile-new)'));
        var newTile = grid.querySelector('.pk-tile-new');

        function apply() {
            var shown = 0;
            tiles.forEach(function (t) {
                var ok = t.getAttribute('data-tab') === state.tab;
                if (ok && state.q) { ok = t.getAttribute('data-search').indexOf(state.q) !== -1; }
                if (ok && state.format) {
                    var f = t.getAttribute('data-format');
                    ok = state.format === '-' ? f === '' : f === state.format;
                }
                if (ok && state.colors.length) {
                    var id = t.getAttribute('data-identity');
                    ok = state.colors.every(function (c) { return id.indexOf(c) !== -1; });
                }
                t.hidden = !ok;
                if (ok) { shown++; }
            });
            var key = state.sort;
            tiles.slice().sort(function (a, b) {
                if (key === 'name') { return a.getAttribute('data-name').localeCompare(b.getAttribute('data-name')); }
                if (key === 'updated') { return b.getAttribute('data-updated').localeCompare(a.getAttribute('data-updated')); }
                return parseFloat(b.getAttribute('data-' + key)) - parseFloat(a.getAttribute('data-' + key));
            }).forEach(function (t) { grid.insertBefore(t, newTile); });
            if (newTile) { newTile.hidden = state.tab !== 'own'; }
            var any = tiles.some(function (t) { return t.getAttribute('data-tab') === state.tab; });
            document.querySelectorAll('[data-empty-for]').forEach(function (p) {
                p.hidden = p.getAttribute('data-empty-for') !== state.tab || any;
            });
            var none = document.getElementById('packages-nomatch');
            if (none) { none.hidden = !(any && shown === 0); }
        }

        document.querySelectorAll('[data-pk-tab]').forEach(function (b) {
            b.addEventListener('click', function () {
                state.tab = b.getAttribute('data-pk-tab');
                document.querySelectorAll('[data-pk-tab]').forEach(function (x) {
                    var on = x === b;
                    x.classList.toggle('is-active', on);
                    x.setAttribute('aria-selected', on ? 'true' : 'false');
                });
                apply();
            });
        });
        var search = document.getElementById('pk-search');
        if (search) { search.addEventListener('input', function () { state.q = search.value.trim().toLowerCase(); apply(); }); }
        document.querySelectorAll('[data-pk-format]').forEach(function (b) {
            b.addEventListener('click', function () {
                state.format = b.getAttribute('data-pk-format');
                document.querySelectorAll('[data-pk-format]').forEach(function (x) { x.classList.toggle('is-active', x === b); });
                apply();
            });
        });
        document.querySelectorAll('[data-pk-color]').forEach(function (b) {
            b.addEventListener('click', function () {
                var c = b.getAttribute('data-pk-color');
                var i = state.colors.indexOf(c);
                if (i === -1) { state.colors.push(c); } else { state.colors.splice(i, 1); }
                b.setAttribute('aria-pressed', i === -1 ? 'true' : 'false');
                apply();
            });
        });
        var sort = document.getElementById('pk-sort');
        if (sort) { sort.addEventListener('change', function () { state.sort = sort.value; apply(); }); }
        document.querySelectorAll('[data-pk-new]').forEach(function (b) {
            b.addEventListener('click', function () { openModal(document.getElementById('pk-new-modal')); });
        });
        apply();
    }

    /* ── package page: add to a deck ───────────────────────────────────────────────────────────── */
    var modal = document.getElementById('pk-add-modal');
    if (!modal) { return; }
    var deckSel = document.getElementById('pk-add-deck');
    var boardSel = document.getElementById('pk-add-board');
    var preview = document.getElementById('pk-add-preview');
    var go = document.getElementById('pk-add-go');
    var texts = {};
    var tpl = document.getElementById('pk-add-texts');
    if (tpl) {
        tpl.content.querySelectorAll('[data-k]').forEach(function (s) { texts[s.getAttribute('data-k')] = s.textContent; });
    }

    function line(cls, mark, n, label, names) {
        var p = document.createElement('p');
        p.className = cls;
        p.textContent = mark + ' ' + n + ' ' + label + (names.length ? ': ' + names.join(', ') : '');
        return p;
    }

    function load() {
        var url = modal.getAttribute('data-preview-url') + '?deck_id=' + encodeURIComponent(deckSel.value);
        go.disabled = true;
        fetch(url, { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.json(); })
            .then(function (d) {
                preview.replaceChildren();
                boardSel.replaceChildren();
                if (!d.ok) { preview.appendChild(line('pk-warn', '\u26A0', '', d.message || '', [])); return; }
                (d.boards || []).forEach(function (b) {
                    var o = document.createElement('option');
                    o.value = b.id; o.textContent = b.name;
                    if (b.kind === 'main') { o.selected = true; }
                    boardSel.appendChild(o);
                });
                if (d.linked) { preview.appendChild(line('pk-warn', '\u26A0', '', texts.linked || '', [])); return; }
                preview.appendChild(line('pk-ok', '+', d.new.length, texts['new'] || '', d.new.slice(0, 12)));
                if (d.already.length) { preview.appendChild(line('pk-muted', '\u21BA', d.already.length, texts.already || '', d.already.slice(0, 12))); }
                if (d.outside.length) { preview.appendChild(line('pk-warn', '\u26A0', d.outside.length, texts.outside || '', d.outside.slice(0, 12))); }
                preview.appendChild(line('pk-muted pk-hint', '', '', texts.hint || '', []));
                go.disabled = false;
            })
            .catch(function () { preview.replaceChildren(); });
    }

    var opener = document.getElementById('pk-add-open');
    if (opener) { opener.addEventListener('click', function () { openModal(modal); load(); }); }
    deckSel.addEventListener('change', load);
    if (modal.getAttribute('data-open') === '1') { openModal(modal); load(); }
})();
