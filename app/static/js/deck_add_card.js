/* "Add a card" box in the board bar of the cards page (owner, deck not linked).
 *
 * Suggestions come from /decks/<id>/cards/suggest and forgive typos. Clicking a suggestion (or choosing it with
 * the arrow keys and Enter) adds the card at once with the count next to the box, to the board tab that is
 * open (Main: the main board). The page then refreshes its cards in place. Without this script the form adds a
 * card by its exact name. All text is inserted with textContent.
 */
(function () {
    'use strict';
    var form = document.getElementById('dv-add-card');
    var input = document.getElementById('dv-add-name');
    var list = document.getElementById('dv-add-list');
    if (!form || !input || !list) { return; }
    var qty = document.getElementById('dv-add-qty');
    var suggestUrl = form.getAttribute('data-suggest-url');
    var addUrl = form.getAttribute('data-add-url');
    var boardField = form.querySelector('input[name="board_id"]');

    var names = [];          // current suggestions
    var active = -1;         // highlighted suggestion
    var seq = 0;             // answers to older requests are ignored
    var timer = null;
    var busy = false;

    function csrf() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }
    function fold(s) {
        return (s || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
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

    function close() {
        list.hidden = true;
        list.replaceChildren();
        input.setAttribute('aria-expanded', 'false');
        input.removeAttribute('aria-activedescendant');
        active = -1;
    }

    // The typed letters are shown in gold inside the name, when they appear in it as typed.
    function label(name, typed) {
        var frag = document.createDocumentFragment();
        var at = typed ? fold(name).indexOf(fold(typed)) : -1;
        if (at < 0) { frag.appendChild(document.createTextNode(name)); return frag; }
        frag.appendChild(document.createTextNode(name.slice(0, at)));
        var mark = document.createElement('mark');
        mark.textContent = name.slice(at, at + typed.length);
        frag.appendChild(mark);
        frag.appendChild(document.createTextNode(name.slice(at + typed.length)));
        return frag;
    }

    function show(typed) {
        list.replaceChildren();
        active = -1;
        if (!names.length) {
            var none = document.createElement('li');
            none.className = 'dv-ac-empty';
            none.textContent = t('No cards found');
            list.appendChild(none);
        }
        names.forEach(function (name, i) {
            var li = document.createElement('li');
            li.className = 'dv-ac-option';
            li.id = 'dv-add-opt-' + i;
            li.setAttribute('role', 'option');
            li.setAttribute('aria-selected', 'false');
            li.setAttribute('data-index', String(i));
            li.title = name;
            li.appendChild(label(name, typed));
            list.appendChild(li);
        });
        list.hidden = false;
        input.setAttribute('aria-expanded', 'true');
    }

    function highlight(i) {
        var items = list.querySelectorAll('.dv-ac-option');
        if (!items.length) { return; }
        active = (i + items.length) % items.length;
        items.forEach(function (li, n) { li.setAttribute('aria-selected', n === active ? 'true' : 'false'); });
        input.setAttribute('aria-activedescendant', items[active].id);
        items[active].scrollIntoView({ block: 'nearest' });
    }

    function fetchSuggestions() {
        var typed = input.value.trim();
        if (typed.length < 2) { names = []; close(); return; }
        var mine = ++seq;
        fetch(suggestUrl + '?q=' + encodeURIComponent(typed), { headers: { 'Accept': 'application/json' } })
            .then(function (r) { return r.ok ? r.json() : { names: [] }; })
            .then(function (d) {
                if (mine !== seq || input.value.trim() !== typed) { return; }
                names = d.names || [];
                show(typed);
            })
            .catch(function () { /* no suggestions; the form still works */ });
    }

    function add(name) {
        if (busy || !name) { return; }
        busy = true;
        // The package page: the picked name goes into the form, which is sent as it is (one page load).
        if (form.getAttribute('data-submit-on-pick')) {
            input.value = name;
            close();
            form.submit();
            return;
        }
        var body = { candidates: [name], quantity: (qty && qty.value) || '1' };
        if (boardField && boardField.value) { body.board_id = parseInt(boardField.value, 10); }
        fetch(addUrl, {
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
            input.value = '';
            if (qty) { qty.value = '1'; }
            names = [];
            close();
            input.focus();
            // The cards refresh in place; a deck that had no cards yet loads the page again to show its stacks.
            if (window.deckView && window.deckView.reload) { return window.deckView.reload(); }
            window.location.reload();
        }).catch(function (err) {
            say(err.message, true);
        }).then(function () { busy = false; });
    }

    input.addEventListener('input', function () {
        clearTimeout(timer);
        timer = setTimeout(fetchSuggestions, 120);
    });
    input.addEventListener('keydown', function (e) {
        var open = !list.hidden && names.length;
        if (e.key === 'ArrowDown') {
            e.preventDefault();
            if (open) { highlight(active + 1); } else { fetchSuggestions(); }
        } else if (e.key === 'ArrowUp') {
            if (open) { e.preventDefault(); highlight(active - 1); }
        } else if (e.key === 'Enter') {
            if (!open) { return; }                       // the form adds the exact name
            e.preventDefault();
            if (active >= 0) { add(names[active]); return; }
            // Enter on an exact match adds it; otherwise the best guess is highlighted first.
            if (fold(names[0]) === fold(input.value.trim())) { add(names[0]); } else { highlight(0); }
        } else if (e.key === 'Escape') {
            if (!list.hidden) { e.preventDefault(); close(); }
        }
    });
    // mousedown, not click: the box keeps its focus and the list does not close before the pick.
    list.addEventListener('mousedown', function (e) {
        var li = e.target.closest ? e.target.closest('.dv-ac-option') : null;
        if (!li) { return; }
        e.preventDefault();
        add(names[parseInt(li.getAttribute('data-index'), 10)]);
    });
    input.addEventListener('blur', function () { setTimeout(close, 150); });
    input.addEventListener('focus', function () { if (input.value.trim().length >= 2 && names.length) { show(input.value.trim()); } });
})();
