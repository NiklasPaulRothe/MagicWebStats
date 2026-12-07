/* The card search beside the deck's cards (owner, deck not linked).
 *
 * - "+" on a result adds one copy to the open board tab, the ▾ menu to another board; in the "View all" popup a
 *   tile adds its count to the chosen board. All of these post to /decks/<id>/cards/drop-new and refresh the
 *   cards in place (window.deckView.reload). "Add to wishlist" stays a normal form post.
 * - "View all" loads the full result list of the same search (server-rendered fragment of our own template)
 *   into a popup, with its own paging.
 * Without this script every form still works by a normal post.
 */
(function () {
    'use strict';
    var panel = document.getElementById('dv-search');
    if (!panel) { return; }
    var dataEl = document.getElementById('deck-data');
    var deckId = dataEl ? JSON.parse(dataEl.textContent).deck_id : null;
    var modal = document.getElementById('sp-all-modal');
    var body = document.getElementById('sp-all-body');
    var viewAll = document.getElementById('sp-view-all');

    function csrf() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    var statusBox = null, statusTimer = null;
    function say(text, isError) {
        if (!statusBox) {
            statusBox = document.createElement('div');
            statusBox.className = 'dv-add-status';
            statusBox.setAttribute('role', 'status');
            statusBox.setAttribute('aria-live', 'polite');
            document.body.appendChild(statusBox);
        }
        statusBox.textContent = text;
        statusBox.classList.toggle('is-error', !!isError);
        statusBox.hidden = false;
        clearTimeout(statusTimer);
        statusTimer = setTimeout(function () { statusBox.hidden = true; }, isError ? 6000 : 2500);
    }

    function add(form, submitter) {
        var body = { quantity: '1', candidates: [] };
        var cardId = form.querySelector('input[name="card_id"]');
        var name = form.querySelector('input[name="name"]');
        var qty = form.querySelector('[name="quantity"]');
        var board = submitter && submitter.name === 'board_id' ? submitter.value
            : (form.querySelector('select[name="board_id"]') || {}).value;
        if (cardId && cardId.value) { body.card_id = cardId.value; }
        if (name && name.value) { body.candidates = [name.value]; }
        if (qty && qty.value) { body.quantity = qty.value; }
        if (board) { body.board_id = parseInt(board, 10); }
        return fetch('/decks/' + encodeURIComponent(deckId) + '/cards/drop-new', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrf() },
            body: JSON.stringify(body)
        }).then(function (r) {
            return r.json().catch(function () { return { ok: false }; }).then(function (d) {
                if (!r.ok || !d.ok) { throw new Error(d.message || t('Could not save the change.')); }
                return d;
            });
        }).then(function (d) {
            say(d.message || '');
            var menu = form.querySelector('details[open]');
            if (menu) { menu.open = false; }
            if (window.deckView && window.deckView.reload) { return window.deckView.reload(); }
            if (!modal || modal.hidden) { window.location.reload(); }
        }).catch(function (err) { say(err.message, true); });
    }

    document.addEventListener('submit', function (e) {
        var form = e.target;
        if (!form.classList || !form.classList.contains('cs-quick-add')) { return; }
        var submitter = e.submitter || null;
        if (submitter && submitter.getAttribute('data-wishlist')) { return; }     // the wishlist: a normal post
        if (!deckId) { return; }
        e.preventDefault();
        add(form, submitter);
    });

    // − / + next to the count of a tile.
    document.addEventListener('click', function (e) {
        var step = e.target.closest ? e.target.closest('.sa-step') : null;
        if (!step) { return; }
        var input = step.parentNode.querySelector('input[name="quantity"]');
        var n = (parseInt(input.value, 10) || 1) + parseInt(step.getAttribute('data-step'), 10);
        input.value = String(Math.max(1, Math.min(999, n)));
    });

    // Close an open ▾ menu when clicking elsewhere.
    document.addEventListener('click', function (e) {
        panel.querySelectorAll('details.sp-more[open], details.sp-presets[open], details.sp-help[open]').forEach(function (d) {
            if (!d.contains(e.target)) { d.open = false; }
        });
    });

    /* ── "View all": the same search, more per page, as tiles ───────────────────────────────────── */
    if (!viewAll || !modal || !body) { return; }
    var baseArgs = (window.location.search || '').replace(/^\?/, '').split('&').filter(function (p) {
        return p && p.indexOf('page=') !== 0;
    });

    function load(page) {
        var url = viewAll.getAttribute('data-url') + '?' + baseArgs.concat(['page=' + page]).join('&');
        body.setAttribute('aria-busy', 'true');
        fetch(url, { headers: { 'Accept': 'text/html' } })
            .then(function (r) { if (!r.ok) { throw new Error('HTTP ' + r.status); } return r.text(); })
            .then(function (html) {
                body.innerHTML = html;          // our own server-rendered, escaped template
                body.scrollTop = 0;
                var dialog = modal.querySelector('.ch-dialog');
                if (dialog) { dialog.scrollTop = 0; }
            })
            .catch(function () { body.textContent = t('Could not load data.'); })
            .then(function () { body.removeAttribute('aria-busy'); });
    }
    // While the popup is open the page behind it does not scroll (search_panel.css), so a swipe scrolls the popup.
    function open() {
        modal.hidden = false;
        document.documentElement.classList.add('has-modal');
        document.body.classList.add('has-modal');
        load(1);
    }
    function close() {
        modal.hidden = true;
        document.documentElement.classList.remove('has-modal');
        document.body.classList.remove('has-modal');
    }

    viewAll.addEventListener('click', open);
    modal.addEventListener('click', function (e) {
        if (e.target.getAttribute && e.target.getAttribute('data-sp-close')) { close(); return; }
        var pager = e.target.closest ? e.target.closest('[data-sa-page]') : null;
        if (pager && !pager.disabled) { load(parseInt(pager.getAttribute('data-sa-page'), 10)); }
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && !modal.hidden) { close(); } });
})();
