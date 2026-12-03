/* New deck page: card-name suggestions for the commander and the partner (typo tolerant, from
 * /decks/new/suggest) and the colour identity that follows from the two (from /decks/new/identity).
 * Without this script the form still works: the server computes the identity itself. All text is inserted with
 * textContent.
 */
(function () {
    'use strict';
    var form = document.getElementById('dn-form');
    if (!form) { return; }
    var suggestUrl = form.getAttribute('data-suggest-url');
    var identityUrl = form.getAttribute('data-identity-url');
    var commander = document.getElementById('dn-commander');
    var partner = document.getElementById('dn-partner');
    var imgs = document.getElementById('dn-identity-imgs');
    var nameBox = document.getElementById('dn-identity-name');
    var identitySeq = 0, identityTimer = null;

    function fold(s) { return (s || '').normalize('NFKD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); }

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

    function refreshIdentity() {
        clearTimeout(identityTimer);
        identityTimer = setTimeout(function () {
            var mine = ++identitySeq;
            var url = identityUrl + '?commander=' + encodeURIComponent(commander.value.trim()) +
                '&partner=' + encodeURIComponent(partner ? partner.value.trim() : '');
            fetch(url, { headers: { 'Accept': 'application/json' } })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (d) {
                    if (mine !== identitySeq || !d) { return; }
                    imgs.replaceChildren();
                    (d.imgs || []).forEach(function (src) {
                        var img = document.createElement('img');
                        img.src = src;
                        img.alt = '';
                        imgs.appendChild(img);
                    });
                    nameBox.textContent = d.name || '\u2014';
                    [['commander', commander], ['partner', partner]].forEach(function (pair) {
                        var hint = document.getElementById('dn-' + pair[0] + '-hint');
                        if (!hint || !pair[1]) { return; }
                        var unknown = (d.unknown || []).indexOf(pair[0]) >= 0;
                        hint.hidden = !unknown;
                        hint.textContent = unknown ? t('No cards found') : '';
                    });
                })
                .catch(function () { /* the server still works the identity out when the form is sent */ });
        }, 150);
    }

    // One suggestion list per input.
    function attach(input) {
        if (!input) { return; }
        var list = document.getElementById(input.getAttribute('aria-controls'));
        var names = [], active = -1, seq = 0, timer = null;

        function close() {
            list.hidden = true;
            list.replaceChildren();
            input.setAttribute('aria-expanded', 'false');
            input.removeAttribute('aria-activedescendant');
            active = -1;
        }
        function show(typed) {
            list.replaceChildren();
            active = -1;
            if (!names.length) {
                var none = document.createElement('li');
                none.className = 'dn-ac-empty';
                none.textContent = t('No cards found');
                list.appendChild(none);
            }
            names.forEach(function (name, i) {
                var li = document.createElement('li');
                li.className = 'dn-ac-option';
                li.id = list.id + '-opt-' + i;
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
            var items = list.querySelectorAll('.dn-ac-option');
            if (!items.length) { return; }
            active = (i + items.length) % items.length;
            items.forEach(function (li, n) { li.setAttribute('aria-selected', n === active ? 'true' : 'false'); });
            input.setAttribute('aria-activedescendant', items[active].id);
            items[active].scrollIntoView({ block: 'nearest' });
        }
        function pick(name) {
            input.value = name;
            close();
            refreshIdentity();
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
                .catch(function () { /* no suggestions; the field still takes the exact name */ });
        }

        input.addEventListener('input', function () {
            clearTimeout(timer);
            timer = setTimeout(fetchSuggestions, 120);
            refreshIdentity();
        });
        input.addEventListener('keydown', function (e) {
            var open = !list.hidden && names.length;
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                if (open) { highlight(active + 1); } else { fetchSuggestions(); }
            } else if (e.key === 'ArrowUp') {
                if (open) { e.preventDefault(); highlight(active - 1); }
            } else if (e.key === 'Enter') {
                if (!open || active < 0) { return; }          // the form is sent with what is typed
                e.preventDefault();
                pick(names[active]);
            } else if (e.key === 'Escape') {
                if (!list.hidden) { e.preventDefault(); close(); }
            }
        });
        // mousedown, not click: the box keeps its focus and the list does not close before the pick.
        list.addEventListener('mousedown', function (e) {
            var li = e.target.closest ? e.target.closest('.dn-ac-option') : null;
            if (!li) { return; }
            e.preventDefault();
            pick(names[parseInt(li.getAttribute('data-index'), 10)]);
        });
        input.addEventListener('blur', function () { setTimeout(close, 150); });
    }

    attach(commander);
    attach(partner);
    if (commander && commander.value.trim()) { refreshIdentity(); }      // the page came back with a value
})();
