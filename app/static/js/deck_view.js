/* Deck overview renderer (spec S4a).
 *
 * The page embeds the deck's lines as JSON (#deck-data). This script groups,
 * sorts and filters them in the browser and renders stacks, a table or a
 * compact list. Settings are saved per user and deck (debounced PUT).
 *
 * The stack markup matches the old server boards (.stack-card-btn,
 * .cc-marker ...) so card_modal.js and collection_marker.js keep working by
 * delegation. All card data is inserted with textContent, never innerHTML.
 *
 * After a collection or printing change, window.deckView.reload() fetches the
 * fresh lines from /decks/<id>/entries and renders again.
 */
(function () {
    'use strict';

    var dataEl = document.getElementById('deck-data');
    var board = document.getElementById('dv-board');
    if (!dataEl || !board) { return; }

    var data = JSON.parse(dataEl.textContent);
    var entries = data.entries || [];
    var settings = data.settings;
    var deckId = data.deck_id;
    var isOwner = !!data.is_owner;
    var hasViewer = !!data.has_viewer;
    var TYPE_ORDER = data.type_order || [];
    var COMMANDER = 'Commander';
    var highlight = null;      // category being highlighted, or null

    var STATUS_ORDER = ['in_deck_ok', 'in_deck_faulty', 'available', 'owned_no_copy',
                        'owned_other', 'proxy', 'not_owned'];
    var STATUS_GROUP = {
        in_deck_ok: t('In deck'), in_deck_faulty: t('In deck (not enough copies)'), proxy: t('Proxy'),
        available: t('Available'), owned_no_copy: t('Owned (no free copy)'),
        owned_other: t('Owned (other printing)'), not_owned: t('Not owned')
    };
    var STATUS_TITLE = {
        in_deck_ok: t('In deck — a real copy is allocated'),
        in_deck_faulty: t('In deck — not enough matching copies in your collection'),
        proxy: t('Proxy'),
        available: t('Available — you own a free matching copy'),
        owned_no_copy: t('Owned, but every matching copy is used in a deck'),
        owned_other: t('Owned in a different printing'),
        not_owned: t('Not owned')
    };
    var COLOR_NAME = { W: t('White'), U: t('Blue'), B: t('Black'), R: t('Red'), G: t('Green') };
    var RARITY_ORDER = ['mythic', 'rare', 'uncommon', 'common', 'special', 'bonus'];
    var RARITY_NAME = { mythic: t('Mythic'), rare: t('Rare'), uncommon: t('Uncommon'), common: t('Common'),
                        special: t('Special'), bonus: t('Bonus') };
    var PRICE_BANDS = [
        { max: 1, label: t('Under 1 €') }, { max: 5, label: t('1 to 5 €') },
        { max: 20, label: t('5 to 20 €') }, { max: Infinity, label: t('Over 20 €') }
    ];
    var COLUMN_LABEL = {
        count: t('Count'), name: t('Name'), mana_cost: t('Mana cost'), type: t('Type'), set: t('Set'),
        finish: t('Finish'), price: t('Price'), collection: t('Collection')
    };

    /* ── helpers ─────────────────────────────────────────────────────────── */
    function el(tag, cls, text) {
        var e = document.createElement(tag);
        if (cls) { e.className = cls; }
        if (text !== undefined && text !== null) { e.textContent = text; }
        return e;
    }
    function eur(v) {
        if (v === null || v === undefined) { return t('no price'); }
        return v.toFixed(2).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '.') + '\u00a0€';
    }
    function fold(s) { return (s || '').toLocaleLowerCase(); }
    function byName(a, b) { return a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }); }
    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }
    function colorRank(c) {
        if (!c) { return 6; }            // colorless last
        if (c.length > 1) { return 5; }  // multicolor before colorless
        return 'WUBRG'.indexOf(c);
    }

    /* ── grouping ────────────────────────────────────────────────────────── */
    // Each grouper returns [{key, label, rank}] for an entry (several for
    // "all categories"). rank orders the groups; ties go by label.
    var GROUPERS = {
        type: function (e) {
            var i = TYPE_ORDER.indexOf(e.type_group);
            return [{ key: e.type_group, label: e.type_group === COMMANDER ? t('Commander') :
                     (e.type_group === 'Other' ? t('Other') : e.type_group), rank: i < 0 ? 99 : i }];
        },
        category: function (e) {
            if (e.is_commander) { return [commanderGroup()]; }
            // An imported category called "Commander" is the same stack as the commander group, not a second one.
            var cats = (settings.category_mode === 'all' ? e.categories : e.categories.slice(0, 1));
            if (cats.some(isCommanderCategory)) { return [commanderGroup()]; }
            if (!cats.length) { return [{ key: '\uffff', label: t('Uncategorized'), rank: 2, category: null }]; }
            return cats.map(function (c) { return { key: 'c:' + c, label: c, rank: 1, category: c }; });
        },
        // Card tags (S6e): a card with several tags shows under each of them.
        tag: function (e) {
            var tags = e.tags || [];
            if (!tags.length) { return [{ key: '\uffff', label: t('No tag'), rank: 2 }]; }
            return tags.map(function (g) { return { key: 'g:' + g, label: g, rank: 1 }; });
        },
        color: function (e) {
            var c = e.colors || '';
            if (!c) { return [{ key: 'C', label: t('Colorless'), rank: 6 }]; }
            if (c.length > 1) { return [{ key: 'M', label: t('Multicolor'), rank: 5 }]; }
            return [{ key: c, label: COLOR_NAME[c] || c, rank: 'WUBRG'.indexOf(c) }];
        },
        color_identity: function (e) {
            var c = e.color_identity || '';
            return [{ key: 'ci:' + c, label: c || t('Colorless'), rank: c ? c.length * 10 + 'WUBRG'.indexOf(c[0]) : 99 }];
        },
        cmc: function (e) {
            if (e.type_group === 'Land') { return [{ key: 'land', label: t('Lands'), rank: 100 }]; }
            var v = Math.floor(e.cmc || 0);
            if (v >= 7) { return [{ key: '7+', label: '7+', rank: 7 }]; }
            return [{ key: String(v), label: String(v), rank: v }];
        },
        rarity: function (e) {
            var r = e.rarity || '';
            var i = RARITY_ORDER.indexOf(r);
            return [{ key: 'r:' + r, label: RARITY_NAME[r] || r || t('Other'), rank: i < 0 ? 50 : i }];
        },
        set: function (e) {
            return [{ key: 's:' + (e.set_code || ''), label: e.set_name ? (e.set_name + ' (' + (e.set_code || '').toUpperCase() + ')') : t('Other'), rank: 1 }];
        },
        collection: function (e) {
            var s = e.collection_status || 'not_owned';
            return [{ key: 'st:' + s, label: STATUS_GROUP[s], rank: STATUS_ORDER.indexOf(s) }];
        },
        price: function (e) {
            if (e.price_each === null || e.price_each === undefined) {
                return [{ key: 'p:none', label: t('No price'), rank: 9 }];
            }
            for (var i = 0; i < PRICE_BANDS.length; i++) {
                if (e.price_each < PRICE_BANDS[i].max) { return [{ key: 'p:' + i, label: PRICE_BANDS[i].label, rank: i }]; }
            }
            return [];
        },
        none: function () { return [{ key: 'all', label: t('All cards'), rank: 0 }]; }
    };
    function commanderGroup() { return { key: '\u0000cmd', label: t('Commander'), rank: -1 }; }
    function isCommanderCategory(c) { var n = String(c || '').trim().toLowerCase(); return n === 'commander' || n === 'commanders'; }

    // The companion is its own group in every grouping and sits fully on the right of the stacks.
    var COMPANION_KEY = '\u0001companion';
    function companionGroup() { return { key: COMPANION_KEY, label: t('Companion'), rank: 9999 }; }

    function groupsOf(e) {
        var key = settings.group;
        if (e.is_companion) { return [companionGroup()]; }
        if (key === 'collection' && !hasViewer) { key = 'type'; }
        if (key !== 'none' && key !== 'type' && e.is_commander) { return [commanderGroup()]; }
        return GROUPERS[key](e);
    }

    /* ── sorting ─────────────────────────────────────────────────────────── */
    var SORT_VALUE = {
        name: function (e) { return null; },
        cmc: function (e) { return e.cmc || 0; },
        type: function (e) { var i = TYPE_ORDER.indexOf(e.type_group); return i < 0 ? 99 : i; },
        color: function (e) { return colorRank(e.colors); },
        rarity: function (e) { var i = RARITY_ORDER.indexOf(e.rarity); return i < 0 ? 50 : i; },
        set: function (e) { return fold(e.set_name); },
        price: function (e) { return e.price_each; },
        count: function (e) { return e.count; },
        collection: function (e) { return STATUS_ORDER.indexOf(e.collection_status || 'not_owned'); }
    };
    function compareBy(key, dir) {
        var sign = dir === 'desc' ? -1 : 1;
        if (key === 'name') { return function (a, b) { return sign * byName(a, b); }; }
        var val = SORT_VALUE[key];
        return function (a, b) {
            var x = val(a), y = val(b);
            // Missing values (no price) always go last, whatever the direction.
            if (x === null || x === undefined) { return (y === null || y === undefined) ? 0 : 1; }
            if (y === null || y === undefined) { return -1; }
            if (typeof x === 'string') { return sign * x.localeCompare(y); }
            return sign * (x - y);
        };
    }
    function sorter() {
        var cmps = (settings.sort || []).map(function (s) { return compareBy(s.key, s.dir); });
        cmps.push(function (a, b) { return byName(a, b) || a.component_id - b.component_id; });
        return function (a, b) {
            for (var i = 0; i < cmps.length; i++) {
                var r = cmps[i](a, b);
                if (r) { return r; }
            }
            return 0;
        };
    }

    /* ── filtering ───────────────────────────────────────────────────────── */
    function matches(e) {
        var f = settings.filter || {};
        if (f.name && fold(e.name).indexOf(fold(f.name)) === -1) { return false; }
        if (f.text && fold(e.oracle_text).indexOf(fold(f.text)) === -1) { return false; }
        if (f.type && fold(e.type_line).indexOf(fold(f.type)) === -1) { return false; }
        if (f.category && !e.categories.some(function (c) { return fold(c).indexOf(fold(f.category)) !== -1; })) { return false; }
        if (f.tag && !(e.tags || []).some(function (g) { return fold(g).indexOf(fold(f.tag)) !== -1; })) { return false; }
        if (f.colors && f.colors.length) {
            var c = e.colors || '';
            var ok = f.colors.some(function (k) {
                if (k === 'C') { return c === ''; }
                if (k === 'M') { return c.length > 1; }
                return c.indexOf(k) !== -1;
            });
            if (!ok) { return false; }
        }
        if (f.cmc_min !== undefined && (e.cmc || 0) < f.cmc_min) { return false; }
        if (f.cmc_max !== undefined && (e.cmc || 0) > f.cmc_max) { return false; }
        if (f.price_min !== undefined || f.price_max !== undefined) {
            if (e.price_each === null || e.price_each === undefined) { return false; }
            if (f.price_min !== undefined && e.price_each < f.price_min) { return false; }
            if (f.price_max !== undefined && e.price_each > f.price_max) { return false; }
        }
        if (f.collection && f.collection.length && f.collection.indexOf(e.collection_status || 'not_owned') === -1) { return false; }
        return true;
    }

    function buildGroups(visible) {
        var map = {};
        visible.forEach(function (e) {
            groupsOf(e).forEach(function (g) {
                if (!map[g.key]) { map[g.key] = { key: g.key, label: g.label, rank: g.rank, category: g.category, cards: [] }; }
                map[g.key].cards.push(e);
            });
        });
        var cmp = sorter();
        return Object.keys(map).map(function (k) { return map[k]; })
            .sort(function (a, b) { return (a.rank - b.rank) || a.label.localeCompare(b.label); })
            .map(function (g) {
                g.cards.sort(cmp);
                g.count = g.cards.reduce(function (s, e) { return s + e.count; }, 0);
                g.price = g.cards.reduce(function (s, e) { return s + (e.price_total || 0); }, 0);
                return g;
            });
    }

    /* ── rendering ───────────────────────────────────────────────────────── */
    function marker(e) {
        if (!e.collection_status) { return null; }
        var m = el('span', 'cc-marker cc-' + e.collection_status + (isOwner ? ' cc-editable' : ''));
        if (isOwner) { m.setAttribute('role', 'button'); m.tabIndex = 0; }
        m.setAttribute('data-component-id', e.component_id);
        m.setAttribute('data-card-id', e.card_id || '');
        m.setAttribute('data-status', e.collection_status);
        m.setAttribute('data-physical-status', e.physical_status || 'unset');
        m.setAttribute('data-finish', e.finish || '');
        m.setAttribute('data-language', e.language || '');
        m.title = STATUS_TITLE[e.collection_status] || '';
        m.setAttribute('aria-label', t('Collection: %(status)s', { status: m.title }));
        var dot = el('span', 'cc-dot');
        dot.setAttribute('aria-hidden', 'true');
        m.appendChild(dot);
        return m;
    }

    // Warning (never a block) for a card outside the deck's colour identity (S6c).
    // Format rule findings (S9) are listed in the tooltip as well.
    function warnMark(e) {
        var notes = e.rule_notes || [];
        if (!e.outside_identity && !notes.length) { return null; }
        var w = el('span', 'dv-warn', '\u26A0');
        w.title = notes.length ? notes.join('\n') : t("Outside the commander's colors");
        w.setAttribute('role', 'img');
        w.setAttribute('aria-label', w.title);
        return w;
    }

    function cardButton(e, cls) {
        var b = el('button', cls);
        b.type = 'button';
        b.setAttribute('data-card-id', e.card_id || '');
        b.setAttribute('data-component-id', e.component_id);
        if (e.image) { b.setAttribute('data-preview', e.image); }
        if (e.image_back) { b.setAttribute('data-preview-back', e.image_back); }
        return b;
    }

    function hlClass(e) {
        if (!highlight) { return ''; }
        return e.categories.indexOf(highlight) !== -1 ? ' is-hl' : ' is-dim';
    }

    function heading(g, tag) {
        var h = el(tag || 'h2', 'stack-heading');
        // The name sits in its own element so a long name is cut with "…" instead of breaking the line.
        var name = el('span', 'stack-heading-name');
        name.title = g.label;
        if (g.category) {
            var link = el('button', 'dv-cat-link', g.label);
            link.type = 'button';
            link.setAttribute('data-highlight', g.category);
            link.title = t('Highlight this category');
            name.appendChild(link);
        } else {
            name.appendChild(document.createTextNode(g.label));
        }
        h.appendChild(name);
        // Second line: how many cards and what they are worth.
        var meta = el('span', 'stack-heading-meta');
        meta.appendChild(el('span', 'stack-count', g.count === 1 ? t('%(num)s card', { num: g.count }) : t('%(num)s cards', { num: g.count })));
        if (g.price) { meta.appendChild(el('span', 'dv-group-price', eur(g.price))); }
        h.appendChild(meta);
        return h;
    }

    /* Stacks sit in lanes, as on Archidekt: as many lanes as fit the width, and each stack goes into the
       lane that is shortest so far, so a short stack never leaves a gap and stacks below each other start
       right under the one above. Hovering a card only changes the height of its own lane. */
    var lastLanes = 0;
    function cssNumber(name, fallback) {
        var raw = getComputedStyle(document.documentElement).getPropertyValue(name);
        var n = parseFloat(raw);
        return isNaN(n) ? fallback : n;
    }
    function laneCount() {
        var width = board.clientWidth || (board.parentNode && board.parentNode.clientWidth) || 1000;
        var card = cssNumber('--card-width', 168), gap = cssNumber('--stack-gap', 14);
        return Math.max(1, Math.floor((width + gap) / (card + gap)));
    }

    function renderStacks(groups) {
        var wrap = el('div', 'stack-board');
        var laneTotal = laneCount();
        lastLanes = laneTotal;
        // A companion takes a lane of its own, far right; the other stacks share the lanes that are left.
        var hasCompanion = groups.some(function (g) { return g.key === COMPANION_KEY; });
        var companionLane = hasCompanion ? el('div', 'stack-lane stack-lane-companion') : null;
        var usable = Math.max(1, laneTotal - (hasCompanion ? 1 : 0));
        var lanes = [], heights = [];
        for (var i = 0; i < usable; i++) { lanes.push(el('div', 'stack-lane')); heights.push(0); }
        var card = cssNumber('--card-width', 168), peek = cssNumber('--stack-peek', 30);
        groups.forEach(function (g) {
            var col = el('section', 'stack-column' + (g.key === '\u0000cmd' || g.key === COMMANDER ? ' stack-column-commander' : ''));
            col.setAttribute('aria-label', g.label);
            col.appendChild(heading(g));
            var ul = el('ul', 'card-stack');
            ul.setAttribute('role', 'list');
            g.cards.forEach(function (e) {
                // With "all categories", a card in a stack that is not its first category is greyed out there.
                var secondary = g.category && settings.category_mode === 'all' && e.categories.length > 1
                    && e.categories[0] !== g.category;
                var li = el('li', 'stack-card' + hlClass(e) + (secondary ? ' is-secondary' : ''));
                if (secondary) { li.title = t('Main category: %(category)s', { category: e.categories[0] }); }
                var b = cardButton(e, 'stack-card-btn');
                b.setAttribute('aria-label', e.count > 1 ? t('View %(name)s (x%(count)s)', { name: e.name, count: e.count })
                                                         : t('View %(name)s', { name: e.name }));
                if (e.image) {
                    var img = el('img', 'stack-card-img');
                    img.src = e.image; img.alt = e.name; img.loading = 'lazy';
                    b.appendChild(img);
                } else {
                    var ph = el('div', 'stack-card-img stack-card-placeholder');
                    ph.appendChild(el('span', null, e.name));
                    b.appendChild(ph);
                }
                if (e.count > 1) {
                    var q = el('span', 'stack-card-qty', String(e.count));
                    q.setAttribute('aria-hidden', 'true');
                    b.appendChild(q);
                }
                li.appendChild(b);
                var m = marker(e);
                if (m) { li.appendChild(m); }
                var w = warnMark(e);
                if (w) { li.appendChild(w); }
                ul.appendChild(li);
            });
            col.appendChild(ul);
            if (g.key === COMPANION_KEY) { companionLane.appendChild(col); return; }
            var shortest = 0;
            for (var k = 1; k < heights.length; k++) { if (heights[k] < heights[shortest]) { shortest = k; } }
            lanes[shortest].appendChild(col);
            // heading + the first card in full + the peek of every other card + the gap below
            heights[shortest] += 44 + card * 88 / 63 + Math.max(0, g.cards.length - 1) * peek + 18;
        });
        lanes.forEach(function (lane) { if (lane.childNodes.length) { wrap.appendChild(lane); } });
        if (companionLane) { wrap.appendChild(companionLane); }
        return wrap;
    }

    // Lay the stacks out again when the width changes enough to change the number of lanes
    // (window resize, or the search panel opening and closing).
    if (typeof ResizeObserver === 'function') {
        var relayoutTimer = null;
        new ResizeObserver(function () {
            clearTimeout(relayoutTimer);
            relayoutTimer = setTimeout(function () {
                if (settings.mode !== 'table' && settings.mode !== 'list' && lastLanes && laneCount() !== lastLanes) { render(); }
            }, 120);
        }).observe(board);
    }

    function cell(col, e) {
        var td = el('td', 'dv-col-' + col);
        switch (col) {
            case 'count': td.textContent = String(e.count); break;
            case 'name':
                var b = cardButton(e, 'stack-card-btn dv-name-btn');
                b.textContent = e.name;
                td.appendChild(b);
                var warn = warnMark(e);
                if (warn) { td.appendChild(warn); }
                (e.tags || []).forEach(function (g) { td.appendChild(el('span', 'dv-tag-chip', '#' + g)); });
                e.categories.forEach(function (c) {
                    var chip = el('button', 'dv-cat-chip' + (highlight === c ? ' is-active' : ''), c);
                    chip.type = 'button';
                    chip.setAttribute('data-highlight', c);
                    td.appendChild(chip);
                });
                break;
            case 'mana_cost': td.textContent = e.mana_cost || ''; break;
            case 'type': td.textContent = e.type_line || ''; break;
            case 'set': td.textContent = (e.set_code || '').toUpperCase(); td.title = e.set_name || ''; break;
            case 'finish': td.textContent = e.finish || ''; break;
            case 'price':
                td.textContent = eur(e.price_total);
                if (e.price_each === null || e.price_each === undefined) { td.classList.add('dv-muted'); }
                break;
            case 'collection':
                var m = marker(e);
                if (m) { td.appendChild(m); }
                break;
        }
        return td;
    }

    function renderTable(groups) {
        var cols = settings.columns;
        var wrap = el('div', 'dv-table-wrap');
        var table = el('table', 'dv-table');
        var thead = el('thead');
        var tr = el('tr');
        cols.forEach(function (c) {
            var th = el('th', 'dv-col-' + c);
            var sortKey = { count: 'count', name: 'name', mana_cost: 'cmc', type: 'type', set: 'set',
                            price: 'price', collection: 'collection' }[c];
            if (sortKey && (sortKey !== 'collection' || hasViewer)) {
                var b = el('button', 'dv-th-btn', COLUMN_LABEL[c]);
                b.type = 'button';
                b.setAttribute('data-sort', sortKey);
                var first = settings.sort[0];
                if (first && first.key === sortKey) {
                    b.appendChild(el('span', 'dv-th-dir', first.dir === 'desc' ? ' \u25bc' : ' \u25b2'));
                    th.setAttribute('aria-sort', first.dir === 'desc' ? 'descending' : 'ascending');
                }
                th.appendChild(b);
            } else {
                th.textContent = COLUMN_LABEL[c];
            }
            tr.appendChild(th);
        });
        thead.appendChild(tr);
        table.appendChild(thead);
        groups.forEach(function (g) {
            var body = el('tbody');
            var hr = el('tr', 'dv-group-row');
            var th = el('th');
            th.colSpan = cols.length;
            th.setAttribute('scope', 'rowgroup');
            th.appendChild(heading(g, 'span'));
            hr.appendChild(th);
            body.appendChild(hr);
            g.cards.forEach(function (e) {
                var row = el('tr', 'dv-row' + hlClass(e));
                cols.forEach(function (c) { row.appendChild(cell(c, e)); });
                body.appendChild(row);
            });
            table.appendChild(body);
        });
        wrap.appendChild(table);
        wrap.appendChild(columnPicker());
        return wrap;
    }

    function columnPicker() {
        var d = el('details', 'dv-columns');
        d.appendChild(el('summary', null, t('Columns')));
        Object.keys(COLUMN_LABEL).forEach(function (c) {
            if (c === 'collection' && !hasViewer) { return; }
            var lab = el('label', 'dv-chip');
            var cb = el('input');
            cb.type = 'checkbox';
            cb.checked = settings.columns.indexOf(c) !== -1;
            cb.setAttribute('data-column', c);
            lab.appendChild(cb);
            lab.appendChild(document.createTextNode(' ' + COLUMN_LABEL[c]));
            d.appendChild(lab);
        });
        return d;
    }

    function renderList(groups) {
        var wrap = el('div', 'dv-list');
        groups.forEach(function (g) {
            var sec = el('section', 'dv-list-group');
            sec.appendChild(heading(g, 'h2'));
            var ul = el('ul', 'dv-list-items');
            g.cards.forEach(function (e) {
                var li = el('li', 'dv-list-item' + hlClass(e));
                li.appendChild(el('span', 'dv-list-count', e.count + '\u00d7'));
                var b = cardButton(e, 'stack-card-btn dv-name-btn');
                b.textContent = e.name;
                li.appendChild(b);
                li.appendChild(el('span', 'dv-list-cost', e.mana_cost || ''));
                li.appendChild(el('span', 'dv-list-price' + (e.price_total === null ? ' dv-muted' : ''), eur(e.price_total)));
                var m = marker(e);
                if (m) { li.appendChild(m); }
                ul.appendChild(li);
            });
            sec.appendChild(ul);
            wrap.appendChild(sec);
        });
        return wrap;
    }

    function updateHeader(visible) {
        // The companion is shown with the deck but is not one of its cards.
        var total = entries.reduce(function (s, e) { return s + (e.is_companion ? 0 : e.count); }, 0);
        var shown = visible.reduce(function (s, e) { return s + (e.is_companion ? 0 : e.count); }, 0);
        var count = document.getElementById('dv-count');
        if (count) {
            count.textContent = shown === total
                ? (total === 1 ? t('%(num)s card', { num: total }) : t('%(num)s cards', { num: total }))
                : t('%(shown)s of %(total)s cards', { shown: shown, total: total });
        }
        // Only lines on boards that count toward price are part of the price (S6b).
        var pricedLines = visible.filter(function (e) { return e.counts_price !== false; });
        var priced = pricedLines.filter(function (e) { return e.price_total !== null && e.price_total !== undefined; });
        var missing = pricedLines.length - priced.length;
        var price = document.getElementById('dv-price');
        if (price) { price.textContent = eur(priced.reduce(function (s, e) { return s + e.price_total; }, 0)); }
        var miss = document.getElementById('dv-price-missing');
        if (miss) {
            miss.hidden = !missing;
            miss.textContent = '(' + (missing === 1 ? t('%(num)s card without a price', { num: missing })
                                                    : t('%(num)s cards without a price', { num: missing })) + ')';
        }
    }

    /* ── sideboard and maybeboard: side-scrolling lists above the stacks ─────────────────────────────── */
    var strips = data.strips || [];
    var STRIP_KEY = 'mtgstats.deck.' + deckId + '.strips';
    var openStrips = {};
    try {
        (JSON.parse(localStorage.getItem(STRIP_KEY) || '[]') || []).forEach(function (id) { openStrips[id] = true; });
    } catch (err) { /* storage blocked or damaged: start closed */ }

    function saveStrips() {
        try { localStorage.setItem(STRIP_KEY, JSON.stringify(Object.keys(openStrips).filter(function (k) { return openStrips[k]; }))); }
        catch (err) { /* ignore */ }
    }

    function renderStrips() {
        var host = document.getElementById('dv-strips');
        if (!host) { return; }
        host.replaceChildren();
        strips.forEach(function (s) {
            if (!openStrips[s.id]) { return; }
            var sec = el('section', 'dv-board-strip');
            sec.setAttribute('aria-label', s.name);
            var head = el('div', 'dv-board-strip-head');
            var total = s.entries.reduce(function (n, e) { return n + e.count; }, 0);
            head.appendChild(el('h2', null, s.name));
            head.appendChild(el('span', 'stack-count', total === 1 ? t('%(num)s card', { num: total }) : t('%(num)s cards', { num: total })));
            var close = el('button', 'dv-btn dv-board-strip-close', '\u00d7');
            close.type = 'button';
            close.setAttribute('data-strip-close', s.id);
            close.setAttribute('aria-label', t('Close'));
            head.appendChild(close);
            sec.appendChild(head);
            var ul = el('ul', 'dv-board-strip-list');
            ul.setAttribute('role', 'list');
            s.entries.forEach(function (e) {
                var li = el('li', 'dv-board-strip-card');
                var b = cardButton(e, 'stack-card-btn');
                b.setAttribute('aria-label', t('View %(name)s', { name: e.name }));
                if (e.image) {
                    var img = el('img', 'stack-card-img');
                    img.src = e.image; img.alt = e.name; img.loading = 'lazy';
                    b.appendChild(img);
                } else {
                    var ph = el('div', 'stack-card-img stack-card-placeholder');
                    ph.appendChild(el('span', null, e.name));
                    b.appendChild(ph);
                }
                if (e.count > 1) { b.appendChild(el('span', 'stack-card-qty', String(e.count))); }
                li.appendChild(b);
                ul.appendChild(li);
            });
            if (!s.entries.length) { ul.appendChild(el('li', 'dv-muted', t('No cards'))); }
            sec.appendChild(ul);
            host.appendChild(sec);
        });
        document.querySelectorAll('.dv-board-toggle').forEach(function (btn) {
            btn.setAttribute('aria-pressed', openStrips[btn.getAttribute('data-strip')] ? 'true' : 'false');
        });
    }

    document.querySelectorAll('.dv-board-toggle').forEach(function (btn) {
        btn.addEventListener('click', function () {
            var id = btn.getAttribute('data-strip');
            openStrips[id] = !openStrips[id];
            saveStrips();
            renderStrips();
        });
    });
    document.addEventListener('click', function (e) {
        var close = e.target.closest ? e.target.closest('[data-strip-close]') : null;
        if (!close) { return; }
        openStrips[close.getAttribute('data-strip-close')] = false;
        saveStrips();
        renderStrips();
    });

    function render() {
        renderStrips();
        var visible = entries.filter(matches);
        var groups = buildGroups(visible);
        var node;
        if (settings.mode === 'table') { node = renderTable(groups); }
        else if (settings.mode === 'list') { node = renderList(groups); }
        else { node = renderStacks(groups); }
        board.replaceChildren(node);
        var none = document.getElementById('dv-no-match');
        if (none) { none.hidden = visible.length > 0; }
        var note = document.getElementById('dv-highlight-note');
        if (note) {
            note.hidden = !highlight;
            note.textContent = highlight ? t('Highlighting "%(category)s". Press Escape to clear.', { category: highlight }) : '';
        }
        updateHeader(visible);
        syncControls();
        document.dispatchEvent(new CustomEvent('deckview:rendered'));
    }

    /* ── controls ────────────────────────────────────────────────────────── */
    var $ = function (id) { return document.getElementById(id); };

    function syncControls() {
        document.querySelectorAll('.dv-seg-btn').forEach(function (b) {
            var on = b.getAttribute('data-mode') === settings.mode;
            b.classList.toggle('is-active', on);
            b.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
        if ($('dv-group')) { $('dv-group').value = settings.group; }
        if ($('dv-catmode')) { $('dv-catmode').value = settings.category_mode; }
        if ($('dv-catmode-wrap')) { $('dv-catmode-wrap').hidden = settings.group !== 'category'; }
        [1, 2].forEach(function (n) {
            var s = settings.sort[n - 1];
            var sel = $('dv-sort' + n), dir = $('dv-dir' + n);
            if (sel) { sel.value = s ? s.key : ''; }
            if (dir) {
                var d = s ? s.dir : 'asc';
                dir.setAttribute('data-dir', d);
                dir.innerHTML = d === 'desc' ? '&#9660;' : '&#9650;';
                dir.title = d === 'desc' ? t('Descending') : t('Ascending');
                dir.disabled = !s;
            }
        });
    }

    function readSort() {
        var out = [];
        [1, 2].forEach(function (n) {
            var key = $('dv-sort' + n) ? $('dv-sort' + n).value : '';
            if (key && !out.some(function (s) { return s.key === key; })) {
                out.push({ key: key, dir: $('dv-dir' + n).getAttribute('data-dir') || 'asc' });
            }
        });
        return out.length ? out : [{ key: 'name', dir: 'asc' }];
    }

    function readFilter() {
        var f = {};
        document.querySelectorAll('[data-filter]').forEach(function (inp) {
            var k = inp.getAttribute('data-filter');
            var v = inp.value.trim();
            if (!v) { return; }
            if (inp.type === 'number') {
                var n = parseFloat(v.replace(',', '.'));
                if (!isNaN(n)) { f[k] = n; }
            } else { f[k] = v; }
        });
        var colors = Array.prototype.filter.call(document.querySelectorAll('[data-filter-color]'), function (c) { return c.checked; })
            .map(function (c) { return c.getAttribute('data-filter-color'); });
        if (colors.length) { f.colors = colors; }
        var st = Array.prototype.filter.call(document.querySelectorAll('[data-filter-status]'), function (c) { return c.checked; })
            .map(function (c) { return c.getAttribute('data-filter-status'); });
        if (st.length) { f.collection = st; }
        return f;
    }

    function writeFilter() {
        var f = settings.filter || {};
        document.querySelectorAll('[data-filter]').forEach(function (inp) {
            var v = f[inp.getAttribute('data-filter')];
            inp.value = v === undefined ? '' : String(v);
        });
        document.querySelectorAll('[data-filter-color]').forEach(function (c) {
            c.checked = !!(f.colors && f.colors.indexOf(c.getAttribute('data-filter-color')) !== -1);
        });
        document.querySelectorAll('[data-filter-status]').forEach(function (c) {
            c.checked = !!(f.collection && f.collection.indexOf(c.getAttribute('data-filter-status')) !== -1);
        });
        document.querySelectorAll('[data-status-label]').forEach(function (s) {
            s.textContent = STATUS_GROUP[s.getAttribute('data-status-label')] || '';
        });
        var active = Object.keys(f).length > 0;
        var tog = $('dv-filter-toggle');
        if (tog) { tog.classList.toggle('is-active', active); }
    }

    var saveTimer = null;
    function put(url, body) {
        return fetch(url, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrfToken() },
            body: JSON.stringify(body)
        });
    }
    function changed(persist) {
        render();
        if (persist === false) { return; }
        clearTimeout(saveTimer);
        saveTimer = setTimeout(function () {
            put('/decks/' + encodeURIComponent(deckId) + '/view-settings', settings)
                .catch(function (err) { console.error('Saving view settings failed:', err); });
        }, 600);
    }

    document.querySelectorAll('.dv-seg-btn').forEach(function (b) {
        b.addEventListener('click', function () { settings.mode = b.getAttribute('data-mode'); changed(); });
    });
    if ($('dv-group')) { $('dv-group').addEventListener('change', function () { settings.group = this.value; changed(); }); }
    if ($('dv-catmode')) { $('dv-catmode').addEventListener('change', function () { settings.category_mode = this.value; changed(); }); }
    [1, 2].forEach(function (n) {
        var sel = $('dv-sort' + n), dir = $('dv-dir' + n);
        if (sel) { sel.addEventListener('change', function () { settings.sort = readSort(); changed(); }); }
        if (dir) {
            dir.addEventListener('click', function () {
                dir.setAttribute('data-dir', dir.getAttribute('data-dir') === 'desc' ? 'asc' : 'desc');
                settings.sort = readSort();
                changed();
            });
        }
    });

    var filterBox = $('dv-filter');
    if ($('dv-filter-toggle') && filterBox) {
        $('dv-filter-toggle').addEventListener('click', function () {
            filterBox.hidden = !filterBox.hidden;
            this.setAttribute('aria-expanded', filterBox.hidden ? 'false' : 'true');
        });
        var filterTimer = null;
        filterBox.addEventListener('input', function () {
            clearTimeout(filterTimer);
            filterTimer = setTimeout(function () { settings.filter = readFilter(); writeFilter(); changed(); }, 150);
        });
        filterBox.addEventListener('change', function () { settings.filter = readFilter(); writeFilter(); changed(); });
    }
    if ($('dv-filter-clear')) {
        $('dv-filter-clear').addEventListener('click', function () { settings.filter = {}; writeFilter(); changed(); });
    }
    if ($('dv-save-default')) {
        $('dv-save-default').addEventListener('click', function () {
            var btn = this;
            put('/decks/view-settings/default', settings).then(function (r) {
                if (!r.ok) { throw new Error('HTTP ' + r.status); }
                var prev = btn.textContent;
                btn.textContent = t('Saved');
                setTimeout(function () { btn.textContent = prev; }, 1500);
            }).catch(function () { alert(t('Saving failed.')); });
        });
    }

    // Tokens section: open/closed is saved with the view settings (Requirement 9.2).
    if ($('dv-tokens')) {
        $('dv-tokens').addEventListener('toggle', function () {
            if (settings.tokens_open === this.open) { return; }
            settings.tokens_open = this.open;
            changed();
        });
    }

    board.addEventListener('click', function (e) {
        var hl = e.target.closest ? e.target.closest('[data-highlight]') : null;
        if (hl) {
            var c = hl.getAttribute('data-highlight');
            highlight = highlight === c ? null : c;
            render();
            return;
        }
        var th = e.target.closest ? e.target.closest('.dv-th-btn') : null;
        if (th) {
            var key = th.getAttribute('data-sort');
            var first = settings.sort[0];
            var dir = first && first.key === key && first.dir === 'asc' ? 'desc' : 'asc';
            settings.sort = [{ key: key, dir: dir }].concat(settings.sort.filter(function (s) { return s.key !== key; })).slice(0, 2);
            changed();
        }
    });
    board.addEventListener('change', function (e) {
        var cb = e.target.closest ? e.target.closest('[data-column]') : null;
        if (!cb) { return; }
        var picked = Array.prototype.filter.call(board.querySelectorAll('[data-column]'), function (c) { return c.checked; })
            .map(function (c) { return c.getAttribute('data-column'); });
        if (!picked.length) { cb.checked = true; return; }   // keep at least one column
        settings.columns = Object.keys(COLUMN_LABEL).filter(function (c) { return picked.indexOf(c) !== -1; });
        changed();
    });
    document.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && highlight && !document.querySelector('.card-modal:not([hidden])')) {
            highlight = null;
            render();
        }
    });

    /* ── public API for card_modal.js and collection_marker.js ───────────── */
    window.deckView = {
        // The deck line behind a card button (by data-component-id), or null.
        entry: function (componentId) {
            var id = String(componentId);
            for (var i = 0; i < entries.length; i++) {
                if (String(entries[i].component_id) === id) { return entries[i]; }
            }
            return null;
        },
        formatPrice: eur,
        reload: function () {
            // Keep the selected board tab (?board=) when the lines are fetched again.
            return fetch('/decks/' + encodeURIComponent(deckId) + '/entries' + (window.location.search || ''), { headers: { 'Accept': 'application/json' } })
                .then(function (r) { if (!r.ok) { throw new Error('HTTP ' + r.status); } return r.json(); })
                .then(function (d) { entries = d.entries || []; render(); });
        }
    };

    // First visit from a phone: start in the compact list (not saved until changed).
    if (data.settings_source === 'builtin' && window.matchMedia && window.matchMedia('(max-width: 640px)').matches) {
        settings.mode = 'list';
    }
    writeFilter();
    render();
})();
