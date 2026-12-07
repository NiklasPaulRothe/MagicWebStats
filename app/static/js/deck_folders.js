/* My Decks (spec S4b): folders, sorting, filtering, select mode, bulk actions,
 * deck tags, pins, folder summary, drag and drop and keyboard navigation.
 *
 * Every active deck of the player is in the page; decks of other folders are
 * hidden, so sorting, filtering and "search all folders" need no request.
 * Server calls use the project's X-CSRFToken fetch convention. All text from
 * the server or the user is inserted with textContent, never innerHTML.
 */
(function () {
    'use strict';

    var main = document.querySelector('.my-decks');
    if (!main) {
        return;
    }

    var dataEl = document.getElementById('my-decks-data');
    var pageData = dataEl ? JSON.parse(dataEl.textContent) : {};
    var settings = pageData.settings || { sort: 'name', dir: 'asc', all_folders: false, filter: {} };
    settings.filter = settings.filter || {};
    var hereRaw = main.getAttribute('data-current-folder-id') || '';
    var grid = document.getElementById('md-deck-grid');
    var $ = function (id) { return document.getElementById(id); };

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    function sendJSON(method, url, body) {
        return fetch(url, {
            method: method,
            headers: {
                'Accept': 'application/json',
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken()
            },
            body: body === undefined ? undefined : JSON.stringify(body)
        }).then(function (resp) {
            return resp.json().catch(function () { return {}; }).then(function (data) {
                if (!resp.ok || !data || !data.ok) {
                    throw new Error((data && data.message) || ('HTTP ' + resp.status));
                }
                return data;
            });
        });
    }
    function postJSON(url, body) { return sendJSON('POST', url, body || {}); }
    function getJSON(url) {
        return fetch(url, { headers: { 'Accept': 'application/json' } }).then(function (resp) {
            return resp.json().then(function (data) {
                if (!resp.ok || !data || !data.ok) { throw new Error((data && data.message) || ('HTTP ' + resp.status)); }
                return data;
            });
        });
    }

    function deckCards() {
        return grid ? Array.prototype.slice.call(grid.querySelectorAll('.deck-card')) : [];
    }
    function deckCard(id) {
        return grid ? grid.querySelector('.deck-card[data-deck-id="' + id + '"]') : null;
    }
    function formatEur(v) {
        return v.toFixed(2).replace('.', ',').replace(/\B(?=(\d{3})+(?!\d))/g, '.') + '\u00a0\u20ac';
    }

    /* ------------------------------------------------ sort, filter, show */

    function cardTags(card) {
        try { return JSON.parse(card.getAttribute('data-tags') || '[]'); } catch (e) { return []; }
    }

    function matches(card) {
        var f = settings.filter;
        if (!settings.all_folders && card.getAttribute('data-folder-id') !== hereRaw) { return false; }
        if (f.name && card.getAttribute('data-name').toLowerCase().indexOf(f.name.toLowerCase()) === -1) { return false; }
        if (f.color_identity && card.getAttribute('data-color-identity') !== f.color_identity) { return false; }
        if (f.tag && cardTags(card).indexOf(f.tag) === -1) { return false; }
        if (f.pinned && !card.getAttribute('data-pinned')) { return false; }
        return true;
    }

    function sortValue(card, key) {
        switch (key) {
            case 'updated': return card.getAttribute('data-updated') || null;
            case 'color_identity':
                return [parseInt(card.getAttribute('data-color-count') || '0', 10),
                        card.getAttribute('data-color-identity') || ''];
            case 'price': return parseFloat(card.getAttribute('data-price') || '0');
            case 'games': return parseInt(card.getAttribute('data-games') || '0', 10);
            case 'elo': { var e = card.getAttribute('data-elo'); return e === '' ? null : parseFloat(e); }
            default: return null;
        }
    }

    function compareValues(a, b) {
        if (Array.isArray(a)) {
            return (a[0] - b[0]) || a[1].localeCompare(b[1]);
        }
        if (typeof a === 'string') { return a.localeCompare(b); }
        return a - b;
    }

    function sortCards(cards) {
        var key = settings.sort, desc = settings.dir === 'desc';
        return cards.slice().sort(function (x, y) {
            // Pinned decks first (Requirement 17.1), then the chosen sort.
            var px = x.getAttribute('data-pinned') ? 0 : 1, py = y.getAttribute('data-pinned') ? 0 : 1;
            if (px !== py) { return px - py; }
            if (key !== 'name') {
                var a = sortValue(x, key), b = sortValue(y, key);
                // Missing values (unrated Elo, no update date) always go last.
                if (a === null && b !== null) { return 1; }
                if (b === null && a !== null) { return -1; }
                if (a !== null && b !== null) {
                    var c = compareValues(a, b);
                    if (c) { return desc ? -c : c; }
                }
            }
            var n = x.getAttribute('data-name').localeCompare(y.getAttribute('data-name'));
            return key === 'name' && desc ? -n : n;
        });
    }

    function render() {
        if (!grid) { updateEmpty(0); return; }
        var cards = sortCards(deckCards());
        var visible = 0;
        cards.forEach(function (card) {
            grid.appendChild(card);                 // reorder in place
            var show = matches(card);
            card.hidden = !show;
            if (show) { visible++; }
            var path = card.querySelector('.deck-card-path');
            if (path) { path.hidden = !settings.all_folders; }
            if (!show) { setSelected(card, false); }
        });
        var newCard = document.getElementById('md-new-deck-card');
        if (newCard) { grid.appendChild(newCard); }   // the "New deck" card stays after the last deck
        updateEmpty(visible);
        updateCount(visible);
        updateBulkCount();
    }

    function filterActive() {
        return Object.keys(settings.filter).length > 0;
    }

    function updateEmpty(visible) {
        var empty = $('md-empty');
        if (!empty) { return; }
        empty.hidden = visible > 0;
        if (!visible) {
            empty.textContent = filterActive() || settings.all_folders
                ? empty.getAttribute('data-no-match')
                : empty.getAttribute(hereRaw ? 'data-empty-folder' : 'data-empty-root');
        }
    }

    function updateCount(visible) {
        var sub = $('md-count');
        if (!sub) { return; }
        var folders = main.querySelectorAll('.folder-grid .folder-item').length;
        var text = visible === 1 ? t('%(num)s deck', { num: visible }) : t('%(num)s decks', { num: visible });
        if (folders) {
            text += ' \u00b7 ' + (folders === 1 ? t('%(num)s folder', { num: folders }) : t('%(num)s folders', { num: folders }));
        }
        sub.textContent = text;
    }

    function syncControls() {
        if ($('md-sort')) { $('md-sort').value = settings.sort; }
        var dir = $('md-dir');
        if (dir) {
            dir.setAttribute('data-dir', settings.dir);
            dir.innerHTML = settings.dir === 'desc' ? '&#9660;' : '&#9650;';
            dir.title = settings.dir === 'desc' ? t('Descending') : t('Ascending');
        }
        var f = settings.filter;
        if ($('md-f-name')) { $('md-f-name').value = f.name || ''; }
        if ($('md-f-identity')) { $('md-f-identity').value = f.color_identity || ''; }
        if ($('md-f-tag')) { $('md-f-tag').value = f.tag || ''; }
        if ($('md-f-pinned')) { $('md-f-pinned').checked = !!f.pinned; }
        if ($('md-all-folders')) { $('md-all-folders').checked = !!settings.all_folders; }
    }

    function readFilter() {
        var f = {};
        var name = $('md-f-name') ? $('md-f-name').value.trim() : '';
        if (name) { f.name = name; }
        if ($('md-f-identity') && $('md-f-identity').value) { f.color_identity = $('md-f-identity').value; }
        if ($('md-f-tag') && $('md-f-tag').value) { f.tag = $('md-f-tag').value; }
        if ($('md-f-pinned') && $('md-f-pinned').checked) { f.pinned = true; }
        return f;
    }

    var saveTimer = null;
    function changed() {
        render();
        clearTimeout(saveTimer);
        saveTimer = setTimeout(function () {
            sendJSON('PUT', '/decks/mine/settings', settings)
                .catch(function (err) { console.error('Saving My Decks settings failed:', err.message); });
        }, 600);
    }

    if ($('md-sort')) { $('md-sort').addEventListener('change', function () { settings.sort = this.value; changed(); }); }
    if ($('md-dir')) {
        $('md-dir').addEventListener('click', function () {
            settings.dir = settings.dir === 'desc' ? 'asc' : 'desc';
            syncControls();
            changed();
        });
    }
    var filterTimer = null;
    ['md-f-name', 'md-f-identity', 'md-f-tag', 'md-f-pinned'].forEach(function (id) {
        var el = $(id);
        if (!el) { return; }
        el.addEventListener(el.tagName === 'INPUT' && el.type === 'search' ? 'input' : 'change', function () {
            clearTimeout(filterTimer);
            filterTimer = setTimeout(function () { settings.filter = readFilter(); changed(); }, 120);
        });
    });
    if ($('md-all-folders')) {
        $('md-all-folders').addEventListener('change', function () { settings.all_folders = this.checked; changed(); });
    }
    if ($('md-f-clear')) {
        $('md-f-clear').addEventListener('click', function () {
            settings.filter = {};
            settings.all_folders = false;
            syncControls();
            changed();
        });
    }

    /* ------------------------------------------------ select and bulk */

    var selectMode = false;

    function setSelected(card, on) {
        var box = card.querySelector('.md-select-input');
        if (box) { box.checked = on; }
        card.classList.toggle('is-selected', on);
    }

    function selectedIds() {
        return deckCards().filter(function (c) { return c.classList.contains('is-selected') && !c.hidden; })
            .map(function (c) { return parseInt(c.getAttribute('data-deck-id'), 10); });
    }

    function updateBulkCount() {
        var el = $('md-bulk-count');
        if (!el) { return; }
        var n = selectedIds().length;
        el.textContent = n === 1 ? t('%(num)s deck selected', { num: n }) : t('%(num)s decks selected', { num: n });
        document.querySelectorAll('[data-bulk]').forEach(function (b) { b.disabled = n === 0; });
    }

    function setSelectMode(on) {
        selectMode = on;
        main.classList.toggle('is-selecting', on);
        var toggle = $('md-select-toggle');
        if (toggle) {
            toggle.setAttribute('aria-pressed', on ? 'true' : 'false');
            toggle.textContent = on ? t('Done') : t('Select');
        }
        if ($('md-bulk')) { $('md-bulk').hidden = !on; }
        deckCards().forEach(function (card) {
            var box = card.querySelector('.md-select-box');
            if (box) { box.hidden = !on; }
            if (!on) { setSelected(card, false); }
            card.setAttribute('draggable', on ? 'false' : 'true');
        });
        updateBulkCount();
    }

    if ($('md-select-toggle')) {
        $('md-select-toggle').addEventListener('click', function () { setSelectMode(!selectMode); });
    }
    if (grid) {
        grid.addEventListener('change', function (e) {
            var box = e.target.closest ? e.target.closest('.md-select-input') : null;
            if (!box) { return; }
            setSelected(box.closest('.deck-card'), box.checked);
            updateBulkCount();
        });
        // In select mode a click on the card toggles it instead of opening the deck.
        grid.addEventListener('click', function (e) {
            if (!selectMode) { return; }
            var link = e.target.closest ? e.target.closest('.deck-card-link') : null;
            if (!link) { return; }
            e.preventDefault();
            var card = link.closest('.deck-card');
            setSelected(card, !card.classList.contains('is-selected'));
            updateBulkCount();
        });
    }
    if ($('md-select-all')) {
        $('md-select-all').addEventListener('click', function () {
            deckCards().forEach(function (c) { if (!c.hidden) { setSelected(c, true); } });
            updateBulkCount();
        });
    }

    function runBulk(action) {
        var ids = selectedIds();
        if (!ids.length) { return; }
        var body = { action: action, deck_ids: ids };
        if (action === 'move') {
            var raw = $('md-bulk-folder').value;
            body.folder_id = raw === '' ? null : parseInt(raw, 10);
        }
        if (action === 'add_tag' || action === 'remove_tag') {
            body.tag = ($('md-bulk-tag').value || '').trim();
            if (!body.tag) { $('md-bulk-tag').focus(); return; }
        }
        if (action === 'archive') {
            var msg = ids.length === 1 ? t('Archive %(num)s deck? It leaves My Decks and can be reactivated from the archive.', { num: ids.length })
                                       : t('Archive %(num)s decks? They leave My Decks and can be reactivated from the archive.', { num: ids.length });
            if (!window.confirm(msg)) { return; }
        }
        postJSON('/decks/bulk', body).then(function () {
            // Tags, counts and pins are rendered by the server: reload keeps
            // every part of the page consistent after a bulk change.
            window.location.reload();
        }).catch(function (err) {
            window.alert(t('The bulk action failed: %(message)s', { message: err.message }));
        });
    }
    document.querySelectorAll('[data-bulk]').forEach(function (b) {
        b.addEventListener('click', function () { runBulk(b.getAttribute('data-bulk')); });
    });

    /* ------------------------------------------------ moving */

    function folderCount(tile, delta) {
        var countEl = tile ? tile.querySelector('.folder-card-count') : null;
        if (!countEl) { return; }
        var n = parseInt(countEl.getAttribute('data-count') || '0', 10) + delta;
        countEl.setAttribute('data-count', String(n));
        countEl.textContent = n === 1 ? t('%(num)s deck', { num: n }) : t('%(num)s decks', { num: n });
    }

    function moveDeck(deckId, targetRaw) {
        var card = deckCard(deckId);
        var from = card ? card.getAttribute('data-folder-id') : null;
        if (from === targetRaw) { return Promise.resolve(); }
        return postJSON('/decks/' + encodeURIComponent(deckId) + '/folder',
                        { folder_id: targetRaw === '' ? null : parseInt(targetRaw, 10) })
            .then(function () {
                if (card) { card.setAttribute('data-folder-id', targetRaw); }
                folderCount(main.querySelector('.folder-grid .folder-item[data-folder-id="' + targetRaw + '"]'), 1);
                folderCount(main.querySelector('.folder-grid .folder-item[data-folder-id="' + from + '"]'), -1);
                render();
            })
            .catch(function (err) { flashError(card, err.message); });
    }

    function moveFolder(folderId, targetRaw) {
        var tile = main.querySelector('.folder-grid .folder-item[data-folder-id="' + folderId + '"]');
        return postJSON('/decks/folders/' + encodeURIComponent(folderId) + '/parent',
                        { parent_id: targetRaw === '' ? null : parseInt(targetRaw, 10) })
            .then(function () {
                // Folder paths, counts and the move targets all change: reload.
                window.location.reload();
            })
            .catch(function (err) {
                if (tile) {
                    tile.classList.add('folder-card-error');
                    setTimeout(function () { tile.classList.remove('folder-card-error'); }, 1200);
                }
                window.alert(err.message);
            });
    }

    function flashError(card, message) {
        if (card) {
            card.classList.add('deck-card-error');
            setTimeout(function () { card.classList.remove('deck-card-error'); }, 1200);
        }
        console.error('Move failed:', message);
    }

    /* ------------------------------------------------ drag and drop
     * Decks onto folder tiles, the up tile and breadcrumb items; folders onto
     * other folder tiles, the up tile and breadcrumb items (Requirement 12). */

    var drag = null;          // {kind: 'deck'|'folder', id: '12'}
    var suppressClick = false;
    var DROP_SELECTOR = '.folder-grid .folder-up, .folder-grid .folder-item, .crumb-drop';

    main.addEventListener('dragstart', function (e) {
        var deck = e.target.closest ? e.target.closest('.deck-card[draggable="true"]') : null;
        var folder = !deck && e.target.closest ? e.target.closest('.folder-item[draggable="true"]') : null;
        if (!deck && !folder) { return; }
        drag = deck ? { kind: 'deck', id: deck.getAttribute('data-deck-id'), el: deck }
                    : { kind: 'folder', id: folder.getAttribute('data-folder-id'), el: folder };
        drag.el.classList.add(deck ? 'deck-card-dragging' : 'folder-card-dragging');
        if (e.dataTransfer) {
            e.dataTransfer.effectAllowed = 'move';
            try { e.dataTransfer.setData('text/plain', drag.kind + ':' + drag.id); } catch (err) { /* noop */ }
        }
    });

    main.addEventListener('dragend', function () {
        if (drag) { drag.el.classList.remove('deck-card-dragging', 'folder-card-dragging'); }
        drag = null;
        // A click fires right after a drag on some browsers; swallow it.
        suppressClick = true;
        setTimeout(function () { suppressClick = false; }, 50);
        main.querySelectorAll('.is-dragover').forEach(function (el) { el.classList.remove('is-dragover'); });
    });

    function dropTarget(e) {
        var el = e.target.closest ? e.target.closest(DROP_SELECTOR) : null;
        if (!el || !drag) { return null; }
        if (drag.kind === 'folder' && el.getAttribute('data-folder-id') === drag.id) { return null; }
        return el;
    }

    main.addEventListener('dragover', function (e) {
        var el = dropTarget(e);
        if (!el) { return; }
        e.preventDefault();
        if (e.dataTransfer) { e.dataTransfer.dropEffect = 'move'; }
        el.classList.add('is-dragover');
    });
    main.addEventListener('dragleave', function (e) {
        var el = e.target.closest ? e.target.closest(DROP_SELECTOR) : null;
        if (el) { el.classList.remove('is-dragover'); }
    });
    main.addEventListener('drop', function (e) {
        var el = dropTarget(e);
        if (!el) { return; }
        e.preventDefault();
        el.classList.remove('is-dragover');
        var target = el.getAttribute('data-folder-id') || '';
        if (drag.kind === 'deck') { moveDeck(drag.id, target); }
        else { moveFolder(drag.id, target); }
    });

    main.addEventListener('click', function (e) {
        if (!suppressClick) { return; }
        var link = e.target.closest ? e.target.closest('.deck-card-link, .folder-card-link, .crumb') : null;
        if (link) { e.preventDefault(); e.stopPropagation(); }
    }, true);

    /* ------------------------------------------------ dialogs */

    var backdrop = $('folder-dialog-backdrop');
    var nameInput = $('folder-name-input');
    var errorEl = $('folder-dialog-error');

    function openCreate() {
        if (!backdrop) { return; }
        if (errorEl) { errorEl.hidden = true; errorEl.textContent = ''; }
        if (nameInput) { nameInput.value = ''; }
        backdrop.hidden = false;
        if (nameInput) { nameInput.focus(); }
    }
    function closeCreate() { if (backdrop) { backdrop.hidden = true; } }
    function submitCreate() {
        var name = (nameInput && nameInput.value || '').trim();
        if (!name) { showError(errorEl, t('Please enter a folder name.')); return; }
        var url = main.getAttribute('data-create-folder-url') || '/decks/folders';
        postJSON(url, { name: name, parent_id: hereRaw === '' ? null : parseInt(hereRaw, 10) })
            .then(function () { window.location.reload(); })
            .catch(function (err) { showError(errorEl, err.message || t('Could not create folder.')); });
    }
    function showError(el, msg) { if (el) { el.textContent = msg; el.hidden = false; } }

    if ($('new-folder-btn')) { $('new-folder-btn').addEventListener('click', openCreate); }
    if ($('folder-cancel-btn')) { $('folder-cancel-btn').addEventListener('click', closeCreate); }
    if ($('folder-create-btn')) { $('folder-create-btn').addEventListener('click', submitCreate); }
    if (backdrop) { backdrop.addEventListener('click', function (e) { if (e.target === backdrop) { closeCreate(); } }); }
    if (nameInput) {
        nameInput.addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); submitCreate(); }
            if (e.key === 'Escape') { closeCreate(); }
        });
    }

    // Shared dialog: open(title, okLabel, build(body), onOk) where onOk returns a promise.
    var dlg = $('md-dialog-backdrop');
    var dlgBody = $('md-dialog-body');
    var dlgError = $('md-dialog-error');
    var dlgOk = $('md-dialog-ok');
    var dlgOnOk = null;
    var dlgReturn = null;

    function openDialog(title, okLabel, build, onOk) {
        if (!dlg) { return; }
        dlgReturn = document.activeElement;
        $('md-dialog-title').textContent = title;
        dlgBody.textContent = '';
        dlgError.hidden = true;
        build(dlgBody);
        dlgOk.textContent = okLabel;
        dlgOk.hidden = !onOk;
        dlgOnOk = onOk;
        dlg.hidden = false;
        var first = dlgBody.querySelector('input, button') || dlgOk;
        if (first) { first.focus(); }
    }
    function closeDialog() {
        if (!dlg) { return; }
        dlg.hidden = true;
        dlgOnOk = null;
        if (dlgReturn && dlgReturn.focus) { dlgReturn.focus(); }
    }
    function submitDialog() {
        if (!dlgOnOk) { closeDialog(); return; }
        dlgOk.disabled = true;
        dlgOnOk().then(function (keepOpen) {
            dlgOk.disabled = false;
            if (!keepOpen) { closeDialog(); }
        }).catch(function (err) {
            dlgOk.disabled = false;
            showError(dlgError, err.message);
        });
    }
    if (dlg) {
        $('md-dialog-cancel').addEventListener('click', closeDialog);
        dlgOk.addEventListener('click', submitDialog);
        dlg.addEventListener('click', function (e) { if (e.target === dlg) { closeDialog(); } });
        dlg.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { e.preventDefault(); closeDialog(); }
            if (e.key === 'Enter' && e.target.tagName === 'INPUT' && e.target.type === 'text' && !e.target.hasAttribute('data-no-submit')) {
                e.preventDefault();
                submitDialog();
            }
        });
    }

    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) { n.className = cls; }
        if (text !== undefined && text !== null) { n.textContent = text; }
        return n;
    }

    function renameFolder(tile) {
        var id = tile.getAttribute('data-folder-id');
        var input;
        openDialog(t('Rename folder'), t('Rename'), function (body) {
            var label = el('label', 'folder-dialog-label', t('Folder name'));
            input = el('input', 'folder-dialog-input');
            input.type = 'text';
            input.maxLength = 255;
            input.value = tile.getAttribute('data-folder-name') || '';
            label.appendChild(input);
            body.appendChild(label);
        }, function () {
            var name = input.value.trim();
            if (!name) { return Promise.reject(new Error(t('Please enter a folder name.'))); }
            return postJSON('/decks/folders/' + encodeURIComponent(id) + '/name', { name: name })
                .then(function () { window.location.reload(); return true; });
        });
    }

    function deleteFolder(tile) {
        var id = tile.getAttribute('data-folder-id');
        getJSON('/decks/folders/' + encodeURIComponent(id) + '/contents').then(function (info) {
            openDialog(t('Delete folder'), t('Delete'), function (body) {
                body.appendChild(el('p', null, t('Delete the folder "%(name)s"?', { name: info.name })));
                var decks = info.decks === 1 ? t('%(num)s deck', { num: info.decks }) : t('%(num)s decks', { num: info.decks });
                var folders = info.folders === 1 ? t('%(num)s folder', { num: info.folders }) : t('%(num)s folders', { num: info.folders });
                var note;
                if (info.decks && info.folders) {
                    note = t('%(decks)s and %(folders)s will move up one level. No deck is deleted.', { decks: decks, folders: folders });
                } else if (info.decks || info.folders) {
                    note = t('%(content)s will move up one level. No deck is deleted.', { content: info.decks ? decks : folders });
                } else {
                    note = t('The folder is empty.');
                }
                body.appendChild(el('p', 'md-dialog-note', note));
            }, function () {
                return postJSON('/decks/folders/' + encodeURIComponent(id) + '/delete')
                    .then(function () { window.location.reload(); return true; });
            });
        }).catch(function (err) { window.alert(err.message); });
    }

    function editTags(card) {
        var id = card.getAttribute('data-deck-id');
        var name = card.getAttribute('data-name');
        var changedTags = false;
        var list, input;

        function fill(tags, linked) {
            list.textContent = '';
            if (!tags.length) { list.appendChild(el('li', 'md-tag-empty', t('No tags yet.'))); }
            tags.forEach(function (tg) {
                var li = el('li', 'md-tag-row');
                li.appendChild(el('span', 'md-tag-name', tg.tag));
                if (tg.source === 'import') {
                    li.appendChild(el('span', 'md-tag-source', linked ? t('from the linked deck') : t('imported')));
                }
                if (tg.deletable) {
                    var del = el('button', 'md-tag-del', '\u00d7');
                    del.type = 'button';
                    del.setAttribute('aria-label', t('Remove tag %(tag)s', { tag: tg.tag }));
                    del.addEventListener('click', function () {
                        postJSON('/decks/' + encodeURIComponent(id) + '/tags/delete', { tag: tg.tag })
                            .then(function (d) { changedTags = true; fill(d.tags, linked); })
                            .catch(function (err) { showError(dlgError, err.message); });
                    });
                    li.appendChild(del);
                }
                list.appendChild(li);
            });
        }

        getJSON('/decks/' + encodeURIComponent(id) + '/tags').then(function (data) {
            openDialog(t('Tags of %(name)s', { name: name }), t('Done'), function (body) {
                list = el('ul', 'md-tag-list');
                body.appendChild(list);
                if (data.linked) {
                    body.appendChild(el('p', 'md-dialog-note',
                        t('Tags from the linked deck are replaced by every import and cannot be removed here. Your own tags stay.')));
                }
                var row = el('div', 'md-tag-add');
                input = el('input', 'folder-dialog-input');
                input.type = 'text';
                input.maxLength = 255;
                input.setAttribute('data-no-submit', '1');
                input.setAttribute('aria-label', t('New tag'));
                input.placeholder = t('New tag');
                var add = el('button', 'btn btn-secondary', t('Add'));
                add.type = 'button';
                function addTag() {
                    var tag = input.value.trim();
                    if (!tag) { input.focus(); return; }
                    postJSON('/decks/' + encodeURIComponent(id) + '/tags', { tag: tag })
                        .then(function (d) { changedTags = true; input.value = ''; dlgError.hidden = true; fill(d.tags, data.linked); input.focus(); })
                        .catch(function (err) { showError(dlgError, err.message); });
                }
                add.addEventListener('click', addTag);
                input.addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); addTag(); } });
                row.appendChild(input);
                row.appendChild(add);
                body.appendChild(row);
                fill(data.tags, data.linked);
            }, function () {
                if (changedTags) { window.location.reload(); }
                return Promise.resolve(false);
            });
        }).catch(function (err) { window.alert(err.message); });
    }

    function setPinned(card, pinned) {
        var id = card.getAttribute('data-deck-id');
        postJSON('/decks/' + encodeURIComponent(id) + '/pin', { pinned: pinned })
            .then(function () { window.location.reload(); })
            .catch(function (err) { window.alert(err.message); });
    }

    /* ------------------------------------------------ ⋮ action menu
     * The keyboard and touch path for every drag action (Requirement 12.3). */

    var menu = $('item-menu');
    var actionsPanel = menu ? menu.querySelector('[data-panel="actions"]') : null;
    var movePanel = menu ? menu.querySelector('[data-panel="move"]') : null;
    var targetsBox = menu ? menu.querySelector('[data-role="targets"]') : null;
    var targetsTpl = $('md-folder-targets');
    var menuBtn = null;
    var menuItem = null;

    function menuItems() {
        var panel = movePanel && !movePanel.hidden ? movePanel : actionsPanel;
        return panel ? Array.prototype.slice.call(panel.querySelectorAll('.item-menu-item'))
            .filter(function (b) { return !b.hidden; }) : [];
    }

    function showPanel(name) {
        actionsPanel.hidden = name !== 'actions';
        movePanel.hidden = name !== 'move';
        var items = menuItems();
        if (items.length) { items[0].focus(); }
        positionMenu();
    }

    function buildTargets() {
        targetsBox.textContent = '';
        var isFolder = menuItem.classList.contains('folder-item');
        var selfId = isFolder ? menuItem.getAttribute('data-folder-id') : null;
        var current = isFolder ? (main.getAttribute('data-current-folder-id') || '')
                               : menuItem.getAttribute('data-folder-id');
        var nodes = targetsTpl ? targetsTpl.content.querySelectorAll('[data-target-id]') : [];
        Array.prototype.forEach.call(nodes, function (node) {
            var id = node.getAttribute('data-target-id');
            var path = (node.getAttribute('data-path') || '').split(',');
            if (id === current) { return; }                                    // already there
            if (selfId !== null && path.indexOf(selfId) !== -1) { return; }    // itself or below it
            targetsBox.appendChild(node.cloneNode(true));
        });
        if (!targetsBox.children.length) {
            targetsBox.appendChild(el('p', 'item-menu-empty', t('No other folders.')));
        }
    }

    function positionMenu() {
        if (!menuBtn || menu.hidden) { return; }
        var r = menuBtn.getBoundingClientRect();
        var w = menu.offsetWidth, h = menu.offsetHeight;
        var vw = document.documentElement.clientWidth, vh = window.innerHeight;
        var left = Math.min(Math.max(8, r.right - w), vw - w - 8);
        var top = r.bottom + 4;
        if (top + h > vh - 8 && r.top - h - 4 > 8) { top = r.top - h - 4; }
        menu.style.left = left + 'px';
        menu.style.top = Math.max(8, top) + 'px';
    }

    function openMenu(btn) {
        if (menuBtn === btn) { closeMenu(); return; }
        closeMenu();
        menuBtn = btn;
        menuItem = btn.closest('.deck-card, .folder-item');
        var kind = btn.getAttribute('data-menu-kind');
        var pinned = !!menuItem.getAttribute('data-pinned');
        var shared = !!menuItem.getAttribute('data-shared');
        actionsPanel.querySelectorAll('.item-menu-item').forEach(function (b) {
            var forKind = b.getAttribute('data-for');
            var action = b.getAttribute('data-action');
            b.hidden = (forKind && forKind !== kind) || (action === 'pin' && pinned) || (action === 'unpin' && !pinned)
                || (action === 'share' && shared) || ((action === 'unshare' || action === 'view_shared') && !shared);
        });
        btn.setAttribute('aria-expanded', 'true');
        menu.hidden = false;
        showPanel('actions');
    }

    function closeMenu(restoreFocus) {
        if (!menu || menu.hidden) { menuBtn = null; menuItem = null; return; }
        menu.hidden = true;
        if (menuBtn) {
            menuBtn.setAttribute('aria-expanded', 'false');
            if (restoreFocus) { menuBtn.focus(); }
        }
        menuBtn = null;
        menuItem = null;
    }

    if (menu && actionsPanel && movePanel && targetsBox) {
        main.addEventListener('click', function (e) {
            var btn = e.target.closest ? e.target.closest('.item-menu-btn') : null;
            if (!btn) { return; }
            e.preventDefault();
            e.stopPropagation();
            openMenu(btn);
        });

        menu.addEventListener('click', function (e) {
            var item = e.target.closest ? e.target.closest('.item-menu-item') : null;
            if (!item) { return; }
            var action = item.getAttribute('data-action');
            var target = menuItem;
            if (action === 'move') { buildTargets(); showPanel('move'); return; }
            if (action === 'back') { showPanel('actions'); return; }
            closeMenu();
            if (!target) { return; }
            if (item.hasAttribute('data-target-id')) {
                var dest = item.getAttribute('data-target-id');
                if (target.classList.contains('deck-card')) { moveDeck(target.getAttribute('data-deck-id'), dest); }
                else { moveFolder(target.getAttribute('data-folder-id'), dest); }
            } else if (action === 'pin' || action === 'unpin') { setPinned(target, action === 'pin'); }
            else if (action === 'tags') { editTags(target); }
            else if (action === 'rename') { renameFolder(target); }
            else if (action === 'share' || action === 'unshare') {
                postJSON('/decks/folders/' + encodeURIComponent(target.getAttribute('data-folder-id')) + '/shared',
                         { shared: action === 'share' })
                    .then(function () { window.location.reload(); })
                    .catch(function (err) { window.alert(err.message); });
            }
            else if (action === 'view_shared') {
                window.location.href = '/decks/folders/' + encodeURIComponent(target.getAttribute('data-folder-id'));
            }
            else if (action === 'delete') { deleteFolder(target); }
        });

        document.addEventListener('click', function (e) {
            if (menu.hidden) { return; }
            if (menu.contains(e.target) || (menuBtn && menuBtn.contains(e.target))) { return; }
            closeMenu();
        });

        document.addEventListener('keydown', function (e) {
            if (menu.hidden) { return; }
            if (e.key === 'Escape') { e.preventDefault(); closeMenu(true); return; }
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                var items = menuItems();
                if (!items.length) { return; }
                var i = items.indexOf(document.activeElement);
                i = e.key === 'ArrowDown' ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
                items[i].focus();
                e.preventDefault();
            }
        });

        window.addEventListener('resize', function () { closeMenu(); });
        document.addEventListener('scroll', function (e) {
            if (!menu.hidden && !menu.contains(e.target)) { positionMenu(); }
        }, { capture: true, passive: true });
    }

    /* ------------------------------------------------ keyboard (Requirement 18.2)
     * Arrow keys move focus between tiles in reading order, Enter opens (the
     * tiles are links), Shift+F10 or the context-menu key opens the tile's ⋮
     * menu, Backspace goes up one level outside text fields. */

    function tiles() {
        return Array.prototype.slice.call(main.querySelectorAll('.md-tile')).filter(function (t2) {
            var li = t2.closest('li');
            return t2.offsetParent !== null && !(li && li.hidden);
        });
    }

    function inField(target) {
        var tag = target && target.tagName;
        return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (target && target.isContentEditable);
    }

    document.addEventListener('keydown', function (e) {
        if ((menu && !menu.hidden) || (dlg && !dlg.hidden) || (backdrop && !backdrop.hidden)) { return; }
        if (e.key === 'Backspace' && !inField(e.target) && !e.altKey && !e.ctrlKey && !e.metaKey) {
            var up = main.querySelector('[data-up-link]');
            if (up) { e.preventDefault(); window.location.href = up.href; }
            return;
        }
        var current = e.target.closest ? e.target.closest('.md-tile') : null;
        if (!current) { return; }
        if (e.key === 'ContextMenu' || (e.key === 'F10' && e.shiftKey)) {
            var li = current.closest('li');
            var btn = li ? li.querySelector('.item-menu-btn') : null;
            if (btn) { e.preventDefault(); openMenu(btn); }
            return;
        }
        if (['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].indexOf(e.key) === -1) { return; }
        var list = tiles();
        var i = list.indexOf(current);
        if (i === -1) { return; }
        var next = null;
        if (e.key === 'ArrowRight') { next = list[i + 1]; }
        else if (e.key === 'ArrowLeft') { next = list[i - 1]; }
        else {
            // Up/Down: the nearest tile in the next row above/below, by position.
            var r = current.getBoundingClientRect();
            var cx = r.left + r.width / 2;
            var best = null, bestScore = Infinity;
            list.forEach(function (cand) {
                if (cand === current) { return; }
                var c = cand.getBoundingClientRect();
                var dy = e.key === 'ArrowDown' ? c.top - r.top : r.top - c.top;
                if (dy <= 4) { return; }
                var score = dy * 1000 + Math.abs(c.left + c.width / 2 - cx);
                if (score < bestScore) { bestScore = score; best = cand; }
            });
            next = best;
        }
        if (next) { e.preventDefault(); next.focus(); }
    });

    /* ------------------------------------------------ folder summary */

    var summary = $('md-summary');
    function loadSummary() {
        var body = $('md-summary-body');
        if (!body) { return; }
        var lineEl = $('md-summary-line') || body;       // the one-line summary has its own place when the page has it
        var params = new URLSearchParams();
        if (hereRaw) { params.set('folder_id', hereRaw); }
        params.set('sub', $('md-sum-sub') && $('md-sum-sub').checked ? '1' : '0');
        params.set('archived', $('md-sum-archived') && $('md-sum-archived').checked ? '1' : '0');
        lineEl.textContent = t('Loading\u2026');
        getJSON('/decks/mine/summary?' + params.toString()).then(function (s) {
            body.textContent = '';
            var line = (s.deck_count === 1 ? t('%(num)s deck', { num: s.deck_count }) : t('%(num)s decks', { num: s.deck_count }))
                + ' \u00b7 ' + formatEur(s.price);
            if (lineEl === body) { body.appendChild(el('p', 'md-summary-line', line)); } else { lineEl.textContent = line; }
            if (s.price_missing) {
                body.appendChild(el('p', 'md-dialog-note', s.price_missing === 1
                    ? t('%(num)s card without a price is not counted.', { num: s.price_missing })
                    : t('%(num)s cards without a price are not counted.', { num: s.price_missing })));
            }
            [['tokens', s.tokens], ['emblems', s.emblems]].forEach(function (pair) {
                var items = pair[1] || [];
                if (pair[0] === 'emblems' && !items.length) { return; }
                var det = el('details', 'md-summary-tokens');
                det.appendChild(el('summary', null, pair[0] === 'tokens'
                    ? (items.length === 1 ? t('%(num)s token', { num: items.length }) : t('%(num)s tokens', { num: items.length }))
                    : (items.length === 1 ? t('%(num)s emblem', { num: items.length }) : t('%(num)s emblems', { num: items.length }))));
                var ul = el('ul', 'dv-token-list');
                items.forEach(function (tk) {
                    var li = el('li', 'dv-token');
                    if (tk.image_front) {
                        li.setAttribute('data-preview', tk.image_front);
                        if (tk.image_back) { li.setAttribute('data-preview-back', tk.image_back); }
                        var img = el('img', 'dv-token-img');
                        img.src = tk.image_front; img.alt = tk.name; img.loading = 'lazy';
                        li.appendChild(img);
                    }
                    var info = el('div', 'dv-token-info');
                    var nm = el('span', 'dv-token-name', tk.name);
                    if (tk.power !== null && tk.toughness !== null && tk.power !== undefined) {
                        nm.appendChild(document.createTextNode(' '));
                        nm.appendChild(el('span', 'dv-token-pt', tk.power + '/' + tk.toughness));
                    }
                    info.appendChild(nm);
                    info.appendChild(el('span', 'dv-token-type', tk.type_line || ''));
                    info.appendChild(el('span', 'dv-token-sources', t('Needed by: %(decks)s', { decks: tk.decks.join(', ') })));
                    li.appendChild(info);
                    ul.appendChild(li);
                });
                if (!items.length) { det.appendChild(el('p', 'dv-muted', t('These decks make no tokens.'))); }
                det.appendChild(ul);
                body.appendChild(det);
            });
        }).catch(function (err) { lineEl.textContent = err.message; });
    }
    if (summary) {
        loadSummary();                                 // the one-line summary is always visible
        ['md-sum-sub', 'md-sum-archived'].forEach(function (id) {
            if ($(id)) { $(id).addEventListener('change', loadSummary); }
        });
    }

    syncControls();
    render();
})();
