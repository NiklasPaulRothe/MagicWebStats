/**
 * Pod Builder (Tools > Pod Builder).
 *
 * Seats: 3 to 5 player dropdowns. Each player may optionally get one specific
 * deck (their own or borrowed from anyone). Everyone else is balanced by Elo
 * from their own pool. Results are drawn on one shared Elo scale.
 *
 * All text goes through textContent, never innerHTML.
 */
(function () {
    'use strict';

    var root = document.getElementById('pb');
    if (!root) return;

    var cfg = { min: 3, max: 5, maxPods: 6, maxSpread: 100, warnSpread: 75 };
    var players = [];          // [{id, name, decks: [{id, name, commander, rating}]}]
    var deckById = {};         // deck id -> deck (+ ownerId, ownerName)
    var seats = [];            // player id or null, one per dropdown
    var fixed = {};            // player id -> deck id
    var lastPods = [];
    var preference = 'balanced';   // 'low' | 'balanced' | 'high'

    var $ = function (id) { return document.getElementById(id); };

    function el(tag, props) {
        var e = document.createElement(tag);
        if (props) Object.keys(props).forEach(function (k) {
            if (k.indexOf('-') !== -1) e.setAttribute(k, props[k]);
            else e[k] = props[k];
        });
        for (var i = 2; i < arguments.length; i++) {
            if (arguments[i] != null) e.append(arguments[i]);
        }
        return e;
    }

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    function playerById(id) {
        return players.find(function (p) { return p.id === id; });
    }

    /* ── Loading ─────────────────────────────────────────────────────────── */
    fetch(root.dataset.dataUrl, { headers: { 'Accept': 'application/json' } })
        .then(function (r) { if (!r.ok) throw new Error(); return r.json(); })
        .then(function (d) {
            cfg.min = d.min_players; cfg.max = d.max_players; cfg.maxPods = d.max_pods;
            cfg.maxSpread = d.max_spread; cfg.warnSpread = d.warn_spread;
            players = d.players;
            players.forEach(function (p) {
                p.decks.forEach(function (deck) {
                    deck.ownerId = p.id;
                    deck.ownerName = p.name;
                    deckById[deck.id] = deck;
                });
            });
            seats = new Array(cfg.min).fill(null);
            $('pb-max-spread').textContent = cfg.maxSpread;
            var count = $('pb-count');
            for (var i = 1; i <= cfg.maxPods; i++) {
                count.append(el('option', { value: i, textContent: i === 1 ? t('%(num)s pod', {num: i}) : t('%(num)s pods', {num: i}), selected: i === 3 }));
            }
            renderSeats();
        })
        .catch(function () {
            showError(t('Could not load the players. Reload the page to try again.'));
        });

    /* ── Seats ───────────────────────────────────────────────────────────── */
    function setPlayer(i, id) {
        if (seats[i] != null) delete fixed[seats[i]];
        seats[i] = id;
        renderSeats();
    }

    function removeSeat(i) {
        if (seats[i] != null) delete fixed[seats[i]];
        seats.splice(i, 1);
        renderSeats();
    }

    function deckLabel(d) { return d.name + ' (' + d.rating + ')'; }

    function renderSeats() {
        var host = $('pb-seats');
        host.replaceChildren();
        var taken = {};
        Object.keys(fixed).forEach(function (k) { taken[fixed[k]] = true; });

        seats.forEach(function (pid, i) {
            var seat = el('div', { className: 'pb-seat' + (pid != null && fixed[pid] ? ' is-pinned' : '') });

            // Player dropdown, minus players seated elsewhere.
            var ps = el('select', { 'aria-label': t('Player %(num)s', {num: i + 1}) });
            ps.append(el('option', { value: '', textContent: t('Player %(num)s…', {num: i + 1}) }));
            players.forEach(function (p) {
                if (p.id !== pid && seats.indexOf(p.id) !== -1) return;
                ps.append(el('option', { value: p.id, textContent: p.name, selected: p.id === pid }));
            });
            ps.onchange = function () { setPlayer(i, ps.value === '' ? null : Number(ps.value)); };
            var top = el('div', { className: 'pb-seat__top' }, el('label', { className: 'pb-select' }, ps));
            if (seats.length > cfg.min) {
                var rm = el('button', { type: 'button', className: 'pb-remove', textContent: '✕', title: t('Remove this player') });
                rm.setAttribute('aria-label', t('Remove player %(num)s', {num: i + 1}));
                rm.onclick = function () { removeSeat(i); };
                top.append(rm);
            }
            seat.append(top);

            if (pid != null) {
                seat.append(el('span', { className: 'pb-seat__label', textContent: t('Deck (optional)') }));
                seat.append(deckPicker(pid, taken));
            }
            host.append(seat);
        });

        $('pb-seat-count').textContent = seats.length + ' / ' + cfg.max;
        var add = $('pb-add');
        var left = cfg.max - seats.length;
        add.disabled = left <= 0;
        add.textContent = left > 0
            ? (left === 1 ? t('+ Add player (%(num)s seat left)', {num: left}) : t('+ Add player (%(num)s seats left)', {num: left}))
            : t('All seats taken');
        updateWarning();
        $('pb-create').disabled = !seats.every(function (s) { return s != null; });
    }

    function deckPicker(pid, taken) {
        var current = fixed[pid] != null ? deckById[fixed[pid]] : null;
        var row = el('div', { className: 'pb-deck' + (current ? ' is-pinned' : '') });

        var sel = el('select', { 'aria-label': t('Specific deck for %(name)s', {name: playerById(pid).name}) });
        sel.append(el('option', { value: '', textContent: t('Auto: best fit from their pool') }));
        function group(title, decks) {
            var free = decks.filter(function (d) { return d.id === fixed[pid] || !taken[d.id]; });
            if (!free.length) return;
            var g = el('optgroup', { label: title });
            free.forEach(function (d) {
                g.append(el('option', {
                    value: d.id, selected: d.id === fixed[pid],
                    textContent: deckLabel(d) + ' - ' + d.commander
                }));
            });
            sel.append(g);
        }
        group(t('Own decks'), playerById(pid).decks);
        players.forEach(function (p) { if (p.id !== pid) group(t('Borrow from %(name)s', {name: p.name}), p.decks); });
        sel.onchange = function () {
            if (sel.value) fixed[pid] = Number(sel.value); else delete fixed[pid];
            renderSeats();
        };

        if (current) {
            row.append(el('span', { className: 'pb-deck__name', textContent: '📌 ' + current.name }));
            if (current.ownerId !== pid) {
                row.append(el('span', { className: 'pb-tag', textContent: t('Borrowed · %(name)s', {name: current.ownerName}) }));
            }
            row.append(el('span', { className: 'pb-deck__rating', textContent: String(current.rating) }));
            var clear = el('button', { type: 'button', className: 'pb-deck__clear', textContent: '✕', title: t('Back to auto') });
            clear.setAttribute('aria-label', t('Clear chosen deck'));
            clear.onclick = function (ev) { ev.stopPropagation(); delete fixed[pid]; renderSeats(); };
            row.append(clear);
        } else {
            row.append(el('span', { className: 'pb-deck__name', textContent: t('Auto: best fit from their pool') }));
            row.append(el('span', { textContent: '▾' }));
        }
        row.append(sel);   // transparent native select on top: click opens it
        return row;
    }

    $('pb-add').onclick = function () {
        if (seats.length < cfg.max) { seats.push(null); renderSeats(); }
    };

    /* Heads-up when two or more chosen decks are far apart in rating. */
    function updateWarning() {
        var box = $('pb-warn');
        var chosen = Object.keys(fixed).map(function (k) { return deckById[fixed[k]]; });
        if (chosen.length < 2) { box.hidden = true; return; }
        var lo = chosen.reduce(function (a, d) { return d.rating < a.rating ? d : a; });
        var hi = chosen.reduce(function (a, d) { return d.rating > a.rating ? d : a; });
        var diff = hi.rating - lo.rating;
        if (diff <= cfg.warnSpread) { box.hidden = true; return; }
        box.replaceChildren(
            t('⚠ Chosen decks differ by %(diff)s Elo.', {diff: diff}),
            el('small', { textContent: t('%(high)s %(highRating)s vs %(low)s %(lowRating)s', {high: hi.name, highRating: hi.rating, low: lo.name, lowRating: lo.rating}) })
        );
        box.hidden = false;
    }

    /* ── Create ──────────────────────────────────────────────────────────── */
    function showError(msg) {
        var box = $('pb-error');
        box.textContent = msg || '';
        box.hidden = !msg;
    }

    /* Power preference: changing it re-runs the search when pods are shown. */
    Array.prototype.forEach.call(document.querySelectorAll('#pb-pref .pb-seg__btn'), function (b) {
        b.onclick = function () {
            if (b.dataset.pref === preference) return;
            preference = b.dataset.pref;
            document.querySelectorAll('#pb-pref .pb-seg__btn').forEach(function (o) {
                var on = o === b;
                o.classList.toggle('is-active', on);
                o.setAttribute('aria-pressed', String(on));
            });
            if (lastPods.length && !$('pb-create').disabled) createPods();
        };
    });

    $('pb-create').onclick = function () { createPods(); };

    function createPods() {
        showError('');
        var btn = $('pb-create');
        btn.disabled = true;
        fetch(root.dataset.suggestUrl, {
            method: 'POST',
            headers: {
                'Accept': 'application/json',
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken()
            },
            body: JSON.stringify({
                players: seats, fixed: fixed,
                top_n: Number($('pb-count').value) || 3,
                preference: preference
            })
        })
            .then(function (r) { return r.json().then(function (j) { return { ok: r.ok, body: j }; }); })
            .then(function (res) {
                if (!res.ok) { showError(res.body.error || t('Something went wrong.')); return; }
                lastPods = res.body.pods;
                renderPods(lastPods);
            })
            .catch(function () { showError(t('Could not reach the server.')); })
            .then(function () { btn.disabled = !seats.every(function (s) { return s != null; }); });
    }

    /* ── Results: one shared Elo scale ───────────────────────────────────── */
    function scale(pods) {
        var all = [];
        pods.forEach(function (p) { p.picks.forEach(function (k) { all.push(k.rating); }); });
        var lo = Math.floor((Math.min.apply(null, all) - 20) / 20) * 20;
        var hi = Math.ceil((Math.max.apply(null, all) + 20) / 20) * 20;
        if (hi - lo < 100) { var mid = (hi + lo) / 2; lo = Math.floor((mid - 50) / 20) * 20; hi = lo + 100; }
        // Five ticks, rounded to whole Elo.
        var ticks = [];
        for (var i = 0; i < 5; i++) ticks.push(Math.round(lo + (hi - lo) * i / 4));
        return { lo: lo, hi: hi, ticks: ticks, pct: function (v) { return (v - lo) / (hi - lo) * 100; } };
    }

    function renderPods(pods) {
        var host = $('pb-pods');
        host.replaceChildren();
        $('pb-empty').hidden = true;
        $('pb-foot').hidden = !pods.length;
        if (!pods.length) { showError(t('No pods could be built from these choices.')); return; }

        var sc = scale(pods);

        var axis = el('div', { className: 'pb-axis' }, el('span'));
        var track = el('div', { className: 'pb-axis__track' });
        sc.ticks.forEach(function (t) {
            track.append(el('span', { className: 'pb-axis__tick', textContent: String(t), style: 'left:' + sc.pct(t) + '%' }));
        });
        axis.append(track);
        host.append(axis);

        pods.forEach(function (pod, n) {
            var wrap = el('div', { className: 'pb-pod' + (pod.out_of_range ? ' is-out' : '') });
            var pill = pod.out_of_range ? t('Spread %(spread)s · out of range', {spread: pod.spread}) : t('Spread %(spread)s', {spread: pod.spread});
            wrap.append(el('div', { className: 'pb-pod__head' },
                el('span', { className: 'pb-pod__title', textContent: t('Pod %(num)s', {num: n + 1}) }),
                el('span', { className: 'pb-pill', textContent: pill }),
                el('span', { className: 'pb-pod__mean', textContent: t('mean %(mean)s', {mean: pod.mean}) })));

            var body = el('div', { className: 'pb-pod__body' });
            var layer = el('div', { className: 'pb-pod__layer', 'aria-hidden': 'true' });
            sc.ticks.forEach(function (t) {
                layer.append(el('span', { className: 'pb-grid', style: 'left:' + sc.pct(t) + '%' }));
            });
            var ratings = pod.picks.map(function (k) { return k.rating; });
            var a = Math.min.apply(null, ratings), b = Math.max.apply(null, ratings);
            layer.append(el('span', { className: 'pb-band', style: 'left:' + sc.pct(a) + '%;width:' + (sc.pct(b) - sc.pct(a)) + '%' }));
            body.append(layer);

            pod.picks.forEach(function (k) {
                var deckLine = el('div', { className: 'pb-lane__deck', title: k.deck + ' - ' + k.commander },
                    (k.pinned ? '📌 ' : '') + k.deck);
                if (k.borrowed_from) deckLine.append(el('span', { className: 'pb-tag', textContent: t('· borrowed') }));
                var x = sc.pct(k.rating);
                var lane = el('div', { className: 'pb-lane' },
                    el('div', { className: 'pb-lane__label' },
                        el('div', { className: 'pb-lane__player', textContent: k.player }), deckLine),
                    el('div', { className: 'pb-lane__track' },
                        el('span', { className: 'pb-dot', style: 'left:' + x + '%' }),
                        el('span', { className: 'pb-val' + (x > 88 ? ' is-left' : ''), textContent: String(k.rating), style: 'left:' + x + '%' })));
                body.append(lane);
            });
            wrap.append(body);
            host.append(wrap);
        });
    }

    /* ── Copy as text ────────────────────────────────────────────────────── */
    $('pb-copy').onclick = function () {
        var text = lastPods.map(function (pod, n) {
            var lines = [t('Pod %(num)s (spread %(spread)s, mean %(mean)s)', {num: n + 1, spread: pod.spread, mean: pod.mean})];
            pod.picks.forEach(function (k) {
                lines.push('  ' + k.player + ': ' + k.deck + ' - ' + k.commander + ' (' + k.rating + ')' +
                    (k.borrowed_from ? ' ' + t('[borrowed from %(name)s]', {name: k.borrowed_from}) : ''));
            });
            return lines.join('\n');
        }).join('\n\n');
        var btn = $('pb-copy');
        var done = function () {
            btn.textContent = t('Copied');
            setTimeout(function () { btn.textContent = t('Copy as text'); }, 1500);
        };
        if (navigator.clipboard && window.isSecureContext) {
            navigator.clipboard.writeText(text).then(done);
        } else {
            var ta = el('textarea', { value: text });
            document.body.append(ta);
            ta.select();
            try { document.execCommand('copy'); done(); } catch (e) { /* ignore */ }
            ta.remove();
        }
    };
})();
