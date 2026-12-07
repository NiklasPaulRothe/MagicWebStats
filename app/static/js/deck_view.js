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
    // Drag and drop of cards (owner of a deck that is not linked); boards of the deck and the selected tab.
    var canDrop = !!data.can_drop;
    var dropLocked = !!data.drop_locked;     // owner of a linked deck: a drag is answered with a warning
    var LOCKED_TEXT = t('This deck is linked to its source. Detach it to edit its cards.');
    var BOARDS = data.boards || [];
    var boardSelected = data.board_selected;

    var STATUS_ORDER = ['in_deck_ok', 'in_deck_faulty', 'available', 'owned_no_copy',
                        'owned_other', 'proxy', 'paper_proxy', 'not_owned'];
    var STATUS_GROUP = {
        in_deck_ok: t('In deck'), in_deck_faulty: t('In deck (not enough copies)'), proxy: t('Proxy'),
        paper_proxy: t('Paper proxy'),
        available: t('Available'), owned_no_copy: t('Owned (no free copy)'),
        owned_other: t('Owned (other printing)'), not_owned: t('Not owned')
    };
    var STATUS_TITLE = {
        in_deck_ok: t('In deck — a real copy is allocated'),
        in_deck_faulty: t('In deck — not enough matching copies in your collection'),
        proxy: t('Proxy'),
        paper_proxy: t('Paper proxy'),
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

    /* A mana cost such as "{2}{W}{U/B}" as Scryfall's symbol images; generic mana is shown as its number.
       The faces of a double-faced card ("{1}{U} // {3}") keep the separator. A symbol whose image does not load
       shows its letters instead. */
    var SYMBOL_BASE = 'https://svgs.scryfall.io/card-symbols/';
    function manaCost(cost) {
        var wrap = el('span', 'dv-mana');
        (cost || '').split(' // ').forEach(function (face, i) {
            if (i > 0) { wrap.appendChild(el('span', 'dv-mana-sep', '//')); }
            (face.match(/\{[^}]+\}/g) || []).forEach(function (token) {
                var sym = token.slice(1, -1);
                if (/^\d+$/.test(sym)) { wrap.appendChild(el('span', 'dv-mana-num', sym)); return; }
                var img = el('img', 'dv-mana-sym');
                img.src = SYMBOL_BASE + encodeURIComponent(sym.replace(/\//g, '').toUpperCase()) + '.svg';
                img.alt = token;
                img.loading = 'lazy';
                img.draggable = false;
                img.addEventListener('error', function () {
                    img.replaceWith(el('span', 'dv-mana-num', sym));
                });
                wrap.appendChild(img);
            });
        });
        return wrap;
    }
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
    // ``spec`` (optional): the sort of a sideboard or maybeboard list; else the sort of the page.
    function sorter(spec) {
        var cmps = (spec || settings.sort || []).map(function (s) { return compareBy(s.key, s.dir); });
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
    function matches(e) { return passes(e, settings.filter || {}); }
    // ``f``: a filter as saved in the view settings (the page's, or that of a sideboard or maybeboard list).
    function passes(e, f) {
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

    // − count + for one line (owner, deck not linked). On a card it shows on hover or focus, in the corner that
    // stays visible in a stack; in the table and the list it sits where the count is.
    function stepper(e, cls) {
        var box = el('span', 'dv-step ' + cls);
        box.setAttribute('role', 'group');
        box.setAttribute('aria-label', t('Copies of %(name)s', { name: e.name }));
        var minus = el('button', 'dv-step-btn', '\u2212');
        minus.type = 'button';
        minus.setAttribute('data-step', '-1');
        minus.setAttribute('data-line', e.component_id);
        minus.title = e.count > 1 ? t('One copy less') : t('Remove from the deck');
        minus.setAttribute('aria-label', minus.title);
        if (e.count <= 1) { minus.classList.add('is-remove'); }
        var plus = el('button', 'dv-step-btn', '+');
        plus.type = 'button';
        plus.setAttribute('data-step', '1');
        plus.setAttribute('data-line', e.component_id);
        plus.title = t('One copy more');
        plus.setAttribute('aria-label', plus.title);
        box.appendChild(minus);
        box.appendChild(el('span', 'dv-step-n', String(e.count)));
        box.appendChild(plus);
        return box;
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
    // A phone keeps the full card size and puts every stack below the other (owner decision): one lane.
    function narrowScreen() { return !!(window.matchMedia && window.matchMedia('(max-width: 640px)').matches); }
    function laneCount() {
        if (narrowScreen()) { return 1; }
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
        var arranged = layoutOn();
        // A saved arrangement (category stacks only): stacks go where they were put; a lane that does not fit
        // the screen any more joins the last lane. Stacks without a place fill the shortest lane, as before.
        var placed = {};
        if (arranged) {
            (settings.layout || []).forEach(function (keys, i) {
                keys.forEach(function (k, order) { placed[fromLayoutKey(k)] = { lane: Math.min(i, usable - 1), order: i * 1000 + order }; });
            });
            groups = groups.slice().sort(function (a, b) {
                var pa = placed[a.key], pb = placed[b.key];
                if (pa && pb) { return pa.order - pb.order; }
                return pa ? -1 : (pb ? 1 : 0);
            });
        }
        groups.forEach(function (g) {
            var col = el('section', 'stack-column' + (g.key === '\u0000cmd' || g.key === COMMANDER ? ' stack-column-commander' : ''));
            col.setAttribute('aria-label', g.label);
            col.setAttribute('data-group-key', g.key);
            var head = heading(g);
            if (arranged && g.key !== COMPANION_KEY) {
                head.draggable = true;
                head.classList.add('is-draggable');
                head.setAttribute('data-drag-stack', g.key);
                head.title = t('Drag to move this stack');
            }
            col.appendChild(head);
            var ul = el('ul', 'card-stack');
            ul.setAttribute('role', 'list');
            g.cards.forEach(function (e) {
                // With "all categories", a card in a stack that is not its first category is greyed out there.
                var secondary = g.category && settings.category_mode === 'all' && e.categories.length > 1
                    && e.categories[0] !== g.category;
                var li = el('li', 'stack-card' + hlClass(e) + (secondary ? ' is-secondary' : ''));
                if (secondary) { li.title = t('Main category: %(category)s', { category: e.categories[0] }); }
                if (canDrop || dropLocked) { li.draggable = true; li.setAttribute('data-line-id', e.component_id); }
                var b = cardButton(e, 'stack-card-btn');
                b.setAttribute('aria-label', e.count > 1 ? t('View %(name)s (x%(count)s)', { name: e.name, count: e.count })
                                                         : t('View %(name)s', { name: e.name }));
                if (e.image) {
                    var img = el('img', 'stack-card-img');
                    img.src = e.image; img.alt = e.name; img.loading = 'lazy'; img.draggable = false;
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
                if (canDrop) { li.appendChild(stepper(e, 'dv-step-card')); }
                var m = marker(e);
                if (m) { li.appendChild(m); }
                var w = warnMark(e);
                if (w) { li.appendChild(w); }
                ul.appendChild(li);
            });
            col.appendChild(ul);
            if (g.key === COMPANION_KEY) { companionLane.appendChild(col); return; }
            var target = 0;
            if (placed[g.key]) { target = placed[g.key].lane; }
            else { for (var k = 1; k < heights.length; k++) { if (heights[k] < heights[target]) { target = k; } } }
            lanes[target].appendChild(col);
            // heading + the first card in full + the peek of every other card + the gap below
            heights[target] += 44 + card * 88 / 63 + Math.max(0, g.cards.length - 1) * peek + 18;
        });
        // With category stacks every lane is shown, also an empty one, so a stack can be moved into it.
        lanes.forEach(function (lane) {
            if (lane.childNodes.length) { wrap.appendChild(lane); }
            else if (arranged) { lane.classList.add('is-empty'); wrap.appendChild(lane); }
        });
        if (companionLane && narrowScreen() && wrap.firstChild) {
            // One lane on a phone: the companion goes at the end of it, not into a second lane beside it.
            while (companionLane.firstChild) { wrap.firstChild.appendChild(companionLane.firstChild); }
        } else if (companionLane) {
            wrap.appendChild(companionLane);
        }
        return wrap;
    }

    // Stacks can be arranged by hand when they are category stacks (any viewer, saved per user and deck).
    function layoutOn() { return settings.group === 'category' && settings.mode !== 'table' && settings.mode !== 'list'; }
    // The saved layout uses readable keys for the commander and "uncategorized" stacks (the database's JSON
    // cannot hold the control characters of the internal keys).
    function toLayoutKey(k) { return k === '\u0000cmd' ? '*commander' : (k === '\uffff' ? '*uncategorized' : k); }
    function fromLayoutKey(k) { return k === '*commander' ? '\u0000cmd' : (k === '*uncategorized' ? '\uffff' : k); }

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
            case 'count':
                if (canDrop) { td.appendChild(stepper(e, 'dv-step-inline')); }
                else { td.textContent = String(e.count); }
                break;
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
            case 'mana_cost': td.appendChild(manaCost(e.mana_cost)); break;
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
                if (canDrop) { li.appendChild(stepper(e, 'dv-step-inline dv-list-count')); }
                else { li.appendChild(el('span', 'dv-list-count', e.count + '\u00d7')); }
                var b = cardButton(e, 'stack-card-btn dv-name-btn');
                b.textContent = e.name;
                li.appendChild(b);
                var cost = el('span', 'dv-list-cost');
                cost.appendChild(manaCost(e.mana_cost));
                li.appendChild(cost);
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
    // A board that was just created (?open=<id>) opens at once.
    var justMade = new URLSearchParams(location.search).get('open');
    if (justMade && strips.some(function (s) { return String(s.id) === justMade; })) {
        openStrips[justMade] = true;
        try { localStorage.setItem(STRIP_KEY, JSON.stringify(Object.keys(openStrips).filter(function (k) { return openStrips[k]; }))); }
        catch (err) { /* ignore */ }
    }

    // The settings key of a list: sideboard and maybeboard by kind, a custom board by its id.
    function stripKey(s) { return s.kind === 'custom' ? String(s.id) : (s.kind || 'side'); }

    // Rename and delete for a custom board (owner only; the server sends the addresses).
    function stripManage(s) {
        var tpl = document.getElementById('dv-strip-custom-tpl');
        if (!s.rename_url || !tpl || !tpl.content) { return null; }
        var node = tpl.content.firstElementChild.cloneNode(true);
        var rename = node.querySelector('.dv-strip-rename'), del = node.querySelector('.dv-strip-delete');
        rename.action = s.rename_url;
        rename.querySelector('input[name="name"]').value = s.name;
        del.action = s.delete_url;
        del.addEventListener('submit', function (ev) {
            if (!window.confirm(del.getAttribute('data-confirm'))) { ev.preventDefault(); }
        });
        return node;
    }

    function saveStrips() {
        try { localStorage.setItem(STRIP_KEY, JSON.stringify(Object.keys(openStrips).filter(function (k) { return openStrips[k]; }))); }
        catch (err) { /* ignore */ }
    }

    // The own sort and filter of a list, kept in settings.boards[key] (saved with the view; see stripKey).
    function boardView(kind) {
        if (!settings.boards || typeof settings.boards !== 'object') { settings.boards = {}; }
        var v = settings.boards[kind];
        if (!v) { v = settings.boards[kind] = {}; }
        if (!v.sort || !v.sort.length) { v.sort = [{ key: 'name', dir: 'asc' }]; }
        if (!v.filter) { v.filter = {}; }
        return v;
    }

    // One section per open list. A section is built once and kept, so its search box keeps the focus while typing;
    // a render only refreshes its count and its cards.
    var stripNodes = {};
    function stripTools(s) {
        var tpl = document.getElementById('dv-strip-tools-tpl');
        if (!tpl || !tpl.content) { return null; }
        var tools = tpl.content.firstElementChild.cloneNode(true);
        var kind = stripKey(s);
        var search = tools.querySelector('[data-strip-filter="name"]');
        var sort = tools.querySelector('.dv-strip-sort');
        var dir = tools.querySelector('.dv-strip-dir');
        var clear = tools.querySelector('.dv-strip-clear');
        var timer = null;
        function sync() {
            var v = boardView(kind);
            if (document.activeElement !== search) { search.value = v.filter.name || ''; }
            sort.value = v.sort[0].key;
            var d = v.sort[0].dir;
            dir.setAttribute('data-dir', d);
            dir.innerHTML = d === 'desc' ? '&#9660;' : '&#9650;';
            dir.title = d === 'desc' ? t('Descending') : t('Ascending');
            tools.querySelectorAll('[data-strip-color]').forEach(function (b) {
                var on = (v.filter.colors || []).indexOf(b.getAttribute('data-strip-color')) !== -1;
                b.classList.toggle('is-on', on);
                b.setAttribute('aria-pressed', on ? 'true' : 'false');
            });
            clear.hidden = !Object.keys(v.filter).length;
        }
        search.addEventListener('input', function () {
            clearTimeout(timer);
            timer = setTimeout(function () {
                var v = boardView(kind), text = search.value.trim();
                if (text) { v.filter.name = text; } else { delete v.filter.name; }
                changed();
            }, 150);
        });
        sort.addEventListener('change', function () { boardView(kind).sort = [{ key: sort.value, dir: 'asc' }]; changed(); });
        dir.addEventListener('click', function () {
            var v = boardView(kind);
            v.sort = [{ key: v.sort[0].key, dir: v.sort[0].dir === 'desc' ? 'asc' : 'desc' }];
            changed();
        });
        tools.addEventListener('click', function (ev) {
            var b = ev.target.closest ? ev.target.closest('[data-strip-color]') : null;
            if (!b) { return; }
            var v = boardView(kind), c = b.getAttribute('data-strip-color');
            var colors = (v.filter.colors || []).slice(), at = colors.indexOf(c);
            if (at === -1) { colors.push(c); } else { colors.splice(at, 1); }
            if (colors.length) { v.filter.colors = colors; } else { delete v.filter.colors; }
            changed();
        });
        clear.addEventListener('click', function () { boardView(kind).filter = {}; search.value = ''; changed(); });
        tools._sync = sync;
        return tools;
    }

    function stripNode(s) {
        var node = stripNodes[s.id];
        if (node) { return node; }
        var sec = el('section', 'dv-board-strip');
        sec.setAttribute('aria-label', s.name);
        sec.setAttribute('data-board-id', s.id);
        var head = el('div', 'dv-board-strip-head');
        var title = el('h2', null, s.name);
        var count = el('span', 'stack-count');
        head.appendChild(title);
        head.appendChild(count);
        var tools = stripTools(s);
        if (tools) { head.appendChild(tools); }
        var manage = stripManage(s);
        if (manage) { head.appendChild(manage); }
        var close = el('button', 'dv-btn dv-board-strip-close', '\u00d7');
        close.type = 'button';
        close.setAttribute('data-strip-close', s.id);
        close.setAttribute('aria-label', t('Close'));
        head.appendChild(close);
        sec.appendChild(head);
        var ul = el('ul', 'dv-board-strip-list');
        ul.setAttribute('role', 'list');
        sec.appendChild(ul);
        node = stripNodes[s.id] = { sec: sec, title: title, count: count, tools: tools, list: ul };
        return node;
    }

    function renderStrips() {
        var host = document.getElementById('dv-strips');
        if (!host) { return; }
        var shown = {};
        strips.forEach(function (s) {
            if (!openStrips[s.id]) { return; }
            shown[s.id] = true;
            var node = stripNode(s);
            var v = boardView(stripKey(s));
            var visible = s.entries.filter(function (e) { return passes(e, v.filter); }).sort(sorter(v.sort));
            var total = visible.reduce(function (n, e) { return n + e.count; }, 0);
            node.title.textContent = s.name;
            node.count.textContent = total === 1 ? t('%(num)s card', { num: total }) : t('%(num)s cards', { num: total });
            if (node.tools && node.tools._sync) { node.tools._sync(); }
            var ul = node.list;
            ul.replaceChildren();
            visible.forEach(function (e) {
                var li = el('li', 'dv-board-strip-card');
                if (canDrop || dropLocked) { li.draggable = true; li.setAttribute('data-line-id', e.component_id); }
                var b = cardButton(e, 'stack-card-btn');
                b.setAttribute('aria-label', t('View %(name)s', { name: e.name }));
                if (e.image) {
                    var img = el('img', 'stack-card-img');
                    img.src = e.image; img.alt = e.name; img.loading = 'lazy'; img.draggable = false;
                    b.appendChild(img);
                } else {
                    var ph = el('div', 'stack-card-img stack-card-placeholder');
                    ph.appendChild(el('span', null, e.name));
                    b.appendChild(ph);
                }
                if (e.count > 1) { b.appendChild(el('span', 'stack-card-qty', String(e.count))); }
                li.appendChild(b);
                if (canDrop) { li.appendChild(stepper(e, 'dv-step-card')); }
                // The sideboard, the maybeboard and the other boards show the collection marker too.
                var m = marker(e);
                if (m) { li.appendChild(m); }
                ul.appendChild(li);
            });
            if (!visible.length) { ul.appendChild(el('li', 'dv-muted', t('No cards'))); }
            // Added once; moving it again would take the focus out of its search box.
            if (node.sec.parentNode !== host) { host.appendChild(node.sec); }
        });
        Object.keys(stripNodes).forEach(function (id) {
            if (!shown[id] && stripNodes[id].sec.parentNode) { stripNodes[id].sec.parentNode.removeChild(stripNodes[id].sec); }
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
        if (none) { none.hidden = visible.length > 0 || !entries.length; }   // an empty deck is no filter miss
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
        if ($('dv-layout-reset')) { $('dv-layout-reset').hidden = !(layoutOn() && (settings.layout || []).length); }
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

    // The format rules summary in the deck header (server-rendered, escaped HTML from our own template).
    function replaceRules(html) {
        var old = document.getElementById('dv-rules');
        if (!old || typeof html !== 'string') { return; }
        var tpl = document.createElement('template');
        tpl.innerHTML = html.trim();
        var fresh = tpl.content.querySelector('#dv-rules');
        if (!fresh) { return; }
        // Keep it open if the owner had opened it.
        var wasOpen = old.querySelector('details') && old.querySelector('details').open;
        if (wasOpen && fresh.querySelector('details')) { fresh.querySelector('details').open = true; }
        old.replaceWith(fresh);
    }

    // Fetch the lines again (and the sideboard / maybeboard lists, the board counts and the rules summary),
    // keeping the selected board tab (?board=).
    function reload() {
        return fetch('/decks/' + encodeURIComponent(deckId) + '/entries' + (window.location.search || ''), { headers: { 'Accept': 'application/json' } })
            .then(function (r) { if (!r.ok) { throw new Error('HTTP ' + r.status); } return r.json(); })
            .then(function (d) {
                entries = d.entries || [];
                if (d.strips) { strips = d.strips; }
                (d.tabs || []).forEach(function (tab) {
                    var small = document.querySelector('#dv-boards [data-board-key="' + tab.key + '"] small, #dv-boards [data-strip="' + tab.key + '"] small');
                    if (small) { small.textContent = String(tab.count); }
                });
                strips.forEach(function (s) {
                    var small = document.querySelector('#dv-boards [data-strip="' + s.id + '"] small');
                    if (small) { small.textContent = String(s.count); }
                });
                replaceRules(d.rules_html);
                render();
            });
    }

    /* ── drag and drop ───────────────────────────────────────────────────────────────────────────────
       1. A card line onto another stack, a sideboard/maybeboard list or button, or a board tab: it moves
          there with all its copies. On category stacks the category changes as on Archidekt: the card leaves
          the stack it came from for the one it is dropped on; with Ctrl it keeps its categories and gets the
          new one as well.
       2. A card from the search panel, Scryfall or EDHREC: one copy is added where it is dropped.
       3. A category stack by its header: to another place in any lane, also an empty one (saved per user).
       Cards: the owner of a deck that is not linked. Stacks: every viewer. */
    var dragging = null;          // {type: 'line'|'new'|'stack', ...} while a drag from this page runs
    var dropTarget = null;
    var stackMarker = null;
    var UNCATEGORIZED_KEY = '\uffff';

    function boardOf(kind) {
        for (var i = 0; i < BOARDS.length; i++) { if (BOARDS[i].kind === kind) { return BOARDS[i]; } }
        return null;
    }
    function boardById(id) {
        for (var i = 0; i < BOARDS.length; i++) { if (String(BOARDS[i].id) === String(id)) { return BOARDS[i]; } }
        return null;
    }
    function lineEntry(id) {
        var all = entries.slice();
        strips.forEach(function (s) { all = all.concat(s.entries); });
        for (var i = 0; i < all.length; i++) { if (String(all[i].component_id) === String(id)) { return all[i]; } }
        return null;
    }

    // The board a card goes to when it is dropped on a stack.
    function boardForStack(key, entry) {
        if (key === '\u0000cmd') { return boardOf('commander'); }
        if (key === COMPANION_KEY) { return boardOf('companion'); }
        if (boardSelected !== 'counted' && boardSelected !== undefined && boardSelected !== null) {
            return boardById(boardSelected);
        }
        // "Main": a card already on a board that counts toward the deck stays there; others come to the main board.
        var current = entry ? boardById(entry.board_id) : null;
        if (current && current.counts_deck && current.kind !== 'commander' && current.kind !== 'companion') { return current; }
        return boardOf('main');
    }

    // The categories after a drop on stack ``key`` (null: unchanged). Only for category stacks.
    function categoriesAfter(entry, fromCategory, key, add) {
        if (settings.group !== 'category' || key === '\u0000cmd' || key === COMPANION_KEY) { return null; }
        var cur = (entry.categories || []).slice();
        if (key === UNCATEGORIZED_KEY) {
            if (add || !fromCategory) { return null; }
            return cur.filter(function (c) { return c !== fromCategory; });
        }
        if (key.indexOf('c:') !== 0) { return null; }
        var target = key.slice(2);
        if (add) { return cur.indexOf(target) === -1 ? cur.concat([target]) : null; }
        if (fromCategory && cur.indexOf(fromCategory) !== -1) {
            var out = [];
            cur.forEach(function (c) {
                var name = c === fromCategory ? target : c;
                if (out.indexOf(name) === -1) { out.push(name); }
            });
            return out;
        }
        // From a list without a category stack (sideboard, commander, uncategorized): it becomes the first category.
        return [target].concat(cur.filter(function (c) { return c !== target; }));
    }
    function sameList(a, b) {
        if (!a || !b || a.length !== b.length) { return false; }
        for (var i = 0; i < a.length; i++) { if (a[i] !== b[i]) { return false; } }
        return true;
    }

    // Where a drag over ``node`` would land: {kind: 'stack'|'board'|'deck', key?, boardId?, node}.
    function zoneAt(node) {
        if (!node || !node.closest) { return null; }
        var col = node.closest('#dv-board .stack-column[data-group-key]');
        if (col) { return { kind: 'stack', key: col.getAttribute('data-group-key'), node: col }; }
        var strip = node.closest('.dv-board-strip[data-board-id]');
        if (strip) { return { kind: 'board', boardId: strip.getAttribute('data-board-id'), node: strip }; }
        var toggle = node.closest('#dv-boards [data-strip]');
        if (toggle) { return { kind: 'board', boardId: toggle.getAttribute('data-strip'), node: toggle }; }
        var tab = node.closest('#dv-boards [data-board-key]');
        if (tab) {
            var k = tab.getAttribute('data-board-key');
            var b = k === 'counted' ? boardOf('main') : boardById(k);
            return b ? { kind: 'board', boardId: String(b.id), node: tab } : null;
        }
        var area = node.closest('#dv-board');
        if (area) { return { kind: 'deck', node: area }; }
        return null;
    }

    function setTarget(zone) {
        var node = zone ? zone.node : null;
        if (dropTarget === node) { return; }
        if (dropTarget) { dropTarget.classList.remove('is-drop-target'); }
        dropTarget = node;
        if (dropTarget) { dropTarget.classList.add('is-drop-target'); }
    }

    function isExternal(dt) {
        if (!dt || !dt.types) { return false; }
        var types = Array.prototype.slice.call(dt.types);
        return types.indexOf('text/uri-list') !== -1 || types.indexOf('text/plain') !== -1 || types.indexOf('text/html') !== -1;
    }

    // Everything the browser handed over that may name a card: links, image addresses, text.
    function candidates(dt) {
        var out = [];
        function push(v) { if (v && out.indexOf(v) === -1) { out.push(v); } }
        try {
            var html = dt.getData('text/html');
            if (html) {
                var doc = new DOMParser().parseFromString(html, 'text/html');   // read only, nothing is inserted
                doc.querySelectorAll('img[src]').forEach(function (i) { push(i.getAttribute('src')); });
                doc.querySelectorAll('a[href]').forEach(function (a) { push(a.getAttribute('href')); });
                doc.querySelectorAll('img[alt]').forEach(function (i) { push(i.getAttribute('alt')); });
            }
        } catch (err) { /* no html */ }
        try { push(dt.getData('text/uri-list')); } catch (err) { /* ignore */ }
        try { push(dt.getData('text/plain')); } catch (err) { /* ignore */ }
        return out.slice(0, 20);
    }

    var statusBox = null;
    function say(text, isError) {
        if (!statusBox) {
            statusBox = el('div', 'dv-drop-status');
            statusBox.setAttribute('role', 'status');
            statusBox.setAttribute('aria-live', 'polite');
            document.body.appendChild(statusBox);
        }
        statusBox.textContent = text;
        statusBox.classList.toggle('is-error', !!isError);
        statusBox.hidden = false;
        clearTimeout(say.timer);
        say.timer = setTimeout(function () { statusBox.hidden = true; }, isError ? 6000 : 2500);
    }

    function post(url, body) {
        return fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Accept': 'application/json', 'X-CSRFToken': csrfToken() },
            body: JSON.stringify(body)
        }).then(function (r) {
            return r.json().catch(function () { return { ok: false }; }).then(function (d) {
                if (!r.ok || !d.ok) { throw new Error(d.message || t('Could not save the change.')); }
                return d;
            });
        });
    }

    function dropLine(zone, add) {
        var entry = lineEntry(dragging.lineId);
        if (!entry) { return; }
        var body = { line_id: entry.component_id };
        if (zone.kind === 'board') {
            body.board_id = parseInt(zone.boardId, 10);
        } else if (zone.kind === 'stack') {
            if (zone.key === dragging.fromKey && !add) { return; }
            var b = boardForStack(zone.key, entry);
            if (b) { body.board_id = b.id; }
            var cats = categoriesAfter(entry, dragging.fromCategory, zone.key, add);
            if (cats && !sameList(cats, entry.categories || [])) { body.categories = cats; }
        } else { return; }
        if (String(body.board_id) === String(entry.board_id)) { delete body.board_id; }
        if (body.board_id === undefined && body.categories === undefined) { return; }
        post('/decks/' + encodeURIComponent(deckId) + '/cards/drop', body)
            .then(function () { return reload(); })
            .catch(function (err) { say(err.message, true); });
    }

    function dropNew(zone, dt) {
        var body = {};
        if (dragging && dragging.type === 'new') {
            if (dragging.exact) { body.card_id = dragging.cardId; }
            body.candidates = [dragging.name];
        } else {
            body.candidates = candidates(dt);
            if (!body.candidates.length) { return; }
        }
        if (zone.kind === 'board') { body.board_id = parseInt(zone.boardId, 10); }
        else if (zone.kind === 'stack') {
            var b = boardForStack(zone.key, null);
            if (b) { body.board_id = b.id; }
            if (settings.group === 'category' && zone.key.indexOf('c:') === 0) { body.category = zone.key.slice(2); }
        } else if (boardSelected !== 'counted' && boardById(boardSelected)) {
            body.board_id = boardById(boardSelected).id;
        }
        post('/decks/' + encodeURIComponent(deckId) + '/cards/drop-new', body)
            .then(function (d) { say(d.message || ''); return reload(); })
            .catch(function (err) { say(err.message, true); });
    }

    // Stacks: the place a dragged stack would take in the lane under the pointer.
    function laneAt(e) {
        var lane = e.target.closest ? e.target.closest('#dv-board .stack-lane') : null;
        if (lane && !lane.classList.contains('stack-lane-companion')) { return lane; }
        // Between two lanes or below them: the lane whose column is nearest.
        var best = null, dist = Infinity;
        board.querySelectorAll('.stack-lane:not(.stack-lane-companion)').forEach(function (l) {
            var r = l.getBoundingClientRect();
            if (e.clientY < r.top - 40) { return; }
            var d = e.clientX < r.left ? r.left - e.clientX : (e.clientX > r.right ? e.clientX - r.right : 0);
            if (d < dist) { dist = d; best = l; }
        });
        return dist < 60 ? best : null;
    }
    function stackIndex(lane, y) {
        var cols = Array.prototype.filter.call(lane.children, function (c) {
            return c.classList.contains('stack-column') && c.getAttribute('data-group-key') !== dragging.key;
        });
        for (var i = 0; i < cols.length; i++) {
            var r = cols[i].getBoundingClientRect();
            if (y < r.top + Math.min(r.height / 2, 60)) { return { index: i, before: cols[i] }; }
        }
        return { index: cols.length, before: null };
    }
    function showMarker(lane, spot) {
        if (!stackMarker) { stackMarker = el('div', 'stack-drop-marker'); stackMarker.setAttribute('aria-hidden', 'true'); }
        if (spot.before) { lane.insertBefore(stackMarker, spot.before); } else { lane.appendChild(stackMarker); }
    }
    function hideMarker() { if (stackMarker && stackMarker.parentNode) { stackMarker.parentNode.removeChild(stackMarker); } }

    function dropStack(lane, spot) {
        var lanes = [];
        board.querySelectorAll('.stack-lane:not(.stack-lane-companion)').forEach(function (l) {
            var keys = [];
            Array.prototype.forEach.call(l.children, function (c) {
                var k = c.getAttribute && c.getAttribute('data-group-key');
                if (k && k !== dragging.key) { keys.push(toLayoutKey(k)); }
            });
            if (l === lane) { keys.splice(spot.index, 0, toLayoutKey(dragging.key)); }
            lanes.push(keys);
        });
        // Stacks that are hidden by the filter keep their place.
        var shown = {};
        lanes.forEach(function (keys) { keys.forEach(function (k) { shown[k] = true; }); });
        (settings.layout || []).forEach(function (keys, i) {
            keys.forEach(function (k) {
                if (!shown[k] && i < lanes.length) { lanes[i].push(k); shown[k] = true; }
            });
        });
        settings.layout = lanes;
        changed();
    }

    function endDrag() {
        dragging = null;
        setTarget(null);
        hideMarker();
        document.body.classList.remove('is-dragging-stack', 'is-dragging-card');
    }

    document.addEventListener('dragstart', function (e) {
        var node = e.target;
        if (!node || !node.closest) { return; }
        var head = node.closest('#dv-board [data-drag-stack]');
        if (head) {
            dragging = { type: 'stack', key: head.getAttribute('data-drag-stack') };
            e.dataTransfer.effectAllowed = 'move';
            e.dataTransfer.setData('application/x-mtgstats-stack', dragging.key);
            document.body.classList.add('is-dragging-stack');
            return;
        }
        if (dropLocked && node.closest('[data-line-id]')) {
            e.preventDefault();                  // a linked deck: the cards stay where they are, and why
            say(LOCKED_TEXT, true);
            return;
        }
        if (!canDrop) { return; }
        var card = node.closest('[data-line-id]');
        if (card) {
            var col = card.closest('.stack-column[data-group-key]');
            var key = col ? col.getAttribute('data-group-key') : null;
            dragging = { type: 'line', lineId: card.getAttribute('data-line-id'), fromKey: key,
                         fromCategory: key && key.indexOf('c:') === 0 ? key.slice(2) : null };
            e.dataTransfer.effectAllowed = 'copyMove';
            e.dataTransfer.setData('application/x-mtgstats-line', dragging.lineId);
            document.body.classList.add('is-dragging-card');
            return;
        }
        var result = node.closest('#dv-search .cs-result[data-card-id]');
        if (result) {
            dragging = { type: 'new', cardId: result.getAttribute('data-card-id'),
                         name: result.getAttribute('data-card-name') || '', exact: result.getAttribute('data-exact') === '1' };
            e.dataTransfer.effectAllowed = 'copy';
            e.dataTransfer.setData('application/x-mtgstats-new', dragging.cardId);
            document.body.classList.add('is-dragging-card');
            return;
        }
        // Anything else dragged on this page (the header art, a token picture, a link) is not a card to add.
        dragging = { type: 'other' };
    });
    document.addEventListener('dragend', endDrag);

    document.addEventListener('dragover', function (e) {
        if (dragging && dragging.type === 'stack') {
            var lane = laneAt(e);
            if (!lane) { hideMarker(); return; }
            e.preventDefault();
            e.dataTransfer.dropEffect = 'move';
            showMarker(lane, stackIndex(lane, e.clientY));
            return;
        }
        if (dropLocked && !dragging && isExternal(e.dataTransfer) && zoneAt(e.target)) {
            // A card from Scryfall or EDHREC over a linked deck: "not allowed" cursor and the reason.
            e.preventDefault();
            e.dataTransfer.dropEffect = 'none';
            say(LOCKED_TEXT, true);
            return;
        }
        if (!canDrop || (dragging && dragging.type === 'other') || !(dragging || isExternal(e.dataTransfer))) { return; }
        var zone = zoneAt(e.target);
        if (!zone || (zone.kind === 'deck' && dragging && dragging.type === 'line')) { setTarget(null); return; }
        e.preventDefault();
        var add = e.ctrlKey || e.metaKey;
        e.dataTransfer.dropEffect = (dragging && dragging.type === 'line' && !add) ? 'move' : 'copy';
        setTarget(zone);
    });
    document.addEventListener('dragleave', function (e) {
        if (!e.relatedTarget) { setTarget(null); }
    });

    document.addEventListener('drop', function (e) {
        if (dragging && dragging.type === 'stack') {
            var lane = laneAt(e);
            if (lane) { e.preventDefault(); dropStack(lane, stackIndex(lane, e.clientY)); }
            endDrag();
            return;
        }
        if (dropLocked && !dragging && isExternal(e.dataTransfer) && zoneAt(e.target)) {
            e.preventDefault();                  // never let the browser open the dropped link instead
            say(LOCKED_TEXT, true);
            endDrag();
            return;
        }
        if (!canDrop || (dragging && dragging.type === 'other') || !(dragging || isExternal(e.dataTransfer))) { endDrag(); return; }
        var zone = zoneAt(e.target);
        if (!zone) { endDrag(); return; }
        e.preventDefault();
        var add = e.ctrlKey || e.metaKey;
        if (dragging && dragging.type === 'line') { dropLine(zone, add); }
        else { dropNew(zone, e.dataTransfer); }
        endDrag();
    });

    /* ── − / + on a card, in the table and in the list ─────────────────────────────────────────────── */
    var stepping = {};            // line id -> a change is on its way (one at a time per line)
    document.addEventListener('click', function (ev) {
        var btn = ev.target.closest ? ev.target.closest('.dv-step-btn[data-step]') : null;
        if (!btn || !canDrop) { return; }
        ev.preventDefault();
        ev.stopPropagation();
        var line = btn.getAttribute('data-line');
        if (stepping[line]) { return; }
        stepping[line] = true;
        var delta = parseInt(btn.getAttribute('data-step'), 10);
        var n = btn.parentNode.querySelector('.dv-step-n');
        if (n) { n.textContent = String(Math.max(0, (parseInt(n.textContent, 10) || 0) + delta)); }   // shown at once
        btn.parentNode.classList.add('is-busy');
        post('/decks/' + encodeURIComponent(deckId) + '/cards/' + encodeURIComponent(line) + '/step', { delta: delta })
            .then(function (d) { if (d.removed) { say(d.message || ''); } })
            .catch(function (err) { say(err.message, true); })
            .then(function () { return reload(); })
            .then(function () { delete stepping[line]; }, function () { delete stepping[line]; });
    }, true);

    if ($('dv-layout-reset')) {
        $('dv-layout-reset').addEventListener('click', function () { settings.layout = []; changed(); });
    }

    /* ── public API for card_modal.js and collection_marker.js ───────────── */
    window.deckView = {
        // The deck line behind a card button (by data-component-id), or null.
        // Also lines of the sideboard, maybeboard and custom boards (their lists above the stacks).
        entry: function (componentId) { return lineEntry(componentId); },
        // Every category used in the deck (for the card popup's suggestions), sorted.
        categories: function () {
            var seen = {}, out = [];
            var all = entries.slice();
            strips.forEach(function (s) { all = all.concat(s.entries); });
            all.forEach(function (e) {
                (e.categories || []).forEach(function (c) {
                    if (!seen[c.toLowerCase()]) { seen[c.toLowerCase()] = true; out.push(c); }
                });
            });
            return out.sort(function (a, b) { return a.localeCompare(b, undefined, { sensitivity: 'base' }); });
        },
        formatPrice: eur,
        reload: reload
    };

    // First visit from a phone: start in the compact list (not saved until changed).
    if (data.settings_source === 'builtin' && window.matchMedia && window.matchMedia('(max-width: 640px)').matches) {
        settings.mode = 'list';
    }
    writeFilter();
    render();
})();
