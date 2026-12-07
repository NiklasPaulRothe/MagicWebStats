/* History tab of a deck: Undo and Redo in "Recent changes" (the page reloads afterwards with the list open, so the
 * cards and the list show the new state), and "pick two versions to compare". Without this script the compare links
 * of each version still work. No visible text is built here (messages come from the server).
 */
(function () {
    'use strict';

    // ── Recent changes ─────────────────────────────────────────────────────────────────────────
    var box = document.getElementById('hp-changes');
    if (box) {
        if (window.location.hash === '#hp-changes') { box.open = true; }
        var status = document.getElementById('hp-changes-status');
        var meta = document.querySelector('meta[name="csrf-token"]');
        var busy = false;
        function act(url, id) {
            if (busy) { return; }
            busy = true;
            var form = new FormData();
            form.append('event_id', id);
            fetch(url, { method: 'POST', body: form, credentials: 'same-origin',
                         headers: { 'X-CSRFToken': meta ? meta.getAttribute('content') : '' } })
                .then(function (r) { return r.json(); })
                .then(function (d) {
                    if (d.ok) {
                        window.location.hash = 'hp-changes';
                        window.location.reload();
                        return;
                    }
                    if (status) { status.textContent = d.message || ''; }
                    busy = false;
                })
                .catch(function (err) { if (status) { status.textContent = String(err.message || err); } busy = false; });
        }
        box.addEventListener('click', function (e) {
            var u = e.target.closest ? e.target.closest('[data-change-undo]') : null;
            if (u) { act(box.getAttribute('data-undo-url'), u.getAttribute('data-change-undo')); return; }
            var r = e.target.closest ? e.target.closest('[data-change-redo]') : null;
            if (r) { act(box.getAttribute('data-redo-url'), r.getAttribute('data-change-redo')); }
        });
    }

    // ── Pick two versions to compare ───────────────────────────────────────────────────────────
    var versions = document.getElementById('hp-versions');
    var picks = versions ? Array.prototype.slice.call(versions.querySelectorAll('.hp-pick-box')) : [];
    var hint = document.getElementById('hp-pick');
    var go = document.getElementById('hp-pick-go');
    if (picks.length < 2 || !hint || !go) { return; }
    hint.hidden = false;
    picks.forEach(function (b) { b.hidden = false; });
    function chosen() { return picks.filter(function (b) { return b.checked; }); }
    versions.addEventListener('change', function (e) {
        if (!e.target.classList || !e.target.classList.contains('hp-pick-box')) { return; }
        var on = chosen();
        if (on.length > 2) { e.target.checked = false; on = chosen(); }
        go.disabled = on.length !== 2;
    });
    go.addEventListener('click', function () {
        var on = chosen();
        if (on.length !== 2) { return; }
        // The list is newest first: the lower one is the older version, side A.
        var older = on[1].value, newer = on[0].value, deck = versions.getAttribute('data-deck');
        window.location.href = versions.getAttribute('data-compare-url') + '?a_deck=' + encodeURIComponent(deck) +
            '&a_version=' + encodeURIComponent(older) + '&b_deck=' + encodeURIComponent(deck) +
            '&b_version=' + encodeURIComponent(newer);
    });
})();
