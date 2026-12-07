// Card popup for the deck overview. Clicking a card fetches its detail from
// /decks/card/<id> and renders image + readable text + the decks that contain
// the card (with per-deck collection status) in a modal.
(function () {
    'use strict';

    var modal = document.getElementById('card-modal');
    if (!modal) {
        return;
    }

    var imageEl = document.getElementById('card-modal-image');
    var titleEl = document.getElementById('card-modal-title');
    var typeEl = document.getElementById('card-modal-type');
    var textEl = document.getElementById('card-modal-text');
    var decksBody = document.getElementById('card-modal-decks-body');
    var printingBtn = document.getElementById('card-modal-printing-btn');
    var printingPicker = document.getElementById('card-printing-picker');
    var printingList = document.getElementById('card-printing-list');
    var printingTitle = document.getElementById('card-printing-title');
    var printingBack = document.getElementById('card-printing-back');
    var modalBody = document.getElementById('card-modal-body');
    var priceEl = document.getElementById('card-modal-price');
    var tagsSection = document.getElementById('card-modal-tags');
    var tagsBody = document.getElementById('card-modal-tags-body');
    var rulingsBody = document.getElementById('card-modal-rulings-body');
    var RULINGS_SHOWN = 3;
    var FINISH_NAME = { normal: t('Normal'), foil: t('Foil'), etched: t('Etched') };

    var lastFocused = null;
    var deckId = modal.getAttribute('data-deck-id') || '';
    // The card currently shown, and the stack button it was opened from, so we
    // can update that button's image in place after a printing change.
    var currentCardId = null;
    var currentTriggerBtn = null;

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    function deckBase() {
        // /decks/ prefix, shared by the card/printing endpoints.
        var marker = '/decks/';
        var idx = window.location.pathname.indexOf(marker);
        if (idx !== -1) {
            return window.location.pathname.slice(0, idx + marker.length);
        }
        return '/decks/';
    }

    function buildBase() {
        // Prefer the data endpoint path relative to the decks blueprint. The
        // overview lives at /decks/overview/<id>, so /decks/card/<id> is a
        // sibling; build it from the current path's /decks prefix.
        var marker = '/decks/';
        var idx = window.location.pathname.indexOf(marker);
        if (idx !== -1) {
            return window.location.pathname.slice(0, idx + marker.length) + 'card/';
        }
        return '/decks/card/';
    }

    var cardBase = buildBase();

    function clearText(el) {
        while (el.firstChild) {
            el.removeChild(el.firstChild);
        }
    }

    // Render oracle text with paragraph breaks preserved. Text is inserted as
    // textContent (never innerHTML) so card text can't inject markup.
    function renderOracleText(container, text) {
        clearText(container);
        if (!text) {
            return;
        }
        text.split('\n').forEach(function (line) {
            var p = document.createElement('p');
            p.textContent = line;
            container.appendChild(p);
        });
    }

    function renderFaces(faces, fallbackText) {
        clearText(textEl);
        // Single-face (or missing faces): just show the card-level oracle text.
        if (!faces || faces.length <= 1) {
            renderOracleText(textEl, (faces && faces[0] && faces[0].oracle_text) || fallbackText);
            return;
        }
        // Multi-face: show each face's name, type and text in sequence.
        faces.forEach(function (face) {
            var block = document.createElement('div');
            block.className = 'card-face-block';

            var h = document.createElement('h4');
            h.className = 'card-face-name';
            h.textContent = face.mana_cost ? (face.name + '  ' + face.mana_cost) : face.name;
            block.appendChild(h);

            if (face.type_line) {
                var typeEl = document.createElement('div');
                typeEl.className = 'card-face-type';
                typeEl.textContent = face.type_line;
                block.appendChild(typeEl);
            }

            var body = document.createElement('div');
            renderOracleText(body, face.oracle_text);
            block.appendChild(body);

            textEl.appendChild(block);
        });
    }

    // Render the decks that contain this card, with per-deck collection status
    // — the same list (and styling) as the collection-page card popup.
    function renderDecks(decks) {
        if (!decksBody) { return; }
        clearText(decksBody);
        if (!decks || decks.length === 0) {
            var none = document.createElement('p');
            none.className = 'cc-modal-decks-empty';
            none.textContent = t('This card is not in any of your decks.');
            decksBody.appendChild(none);
            return;
        }
        var list = document.createElement('ul');
        list.className = 'cc-deck-list';
        decks.forEach(function (d) {
            var li = document.createElement('li');
            li.className = 'cc-deck-row';

            var name = document.createElement('a');
            name.className = 'cc-deck-name';
            name.href = '/decks/overview/' + encodeURIComponent(d.deck_id);
            name.textContent = d.deck_name + (d.count > 1 ? ' (x' + d.count + ')' : '');
            li.appendChild(name);

            var meta = document.createElement('span');
            meta.className = 'cc-deck-meta';
            var setText = (d.set_code || '').toUpperCase();
            if (!d.same_printing && setText) {
                setText += ' \u2260';  // different printing than the clicked one
            }
            meta.textContent = setText;
            if (!d.same_printing) {
                meta.classList.add('is-other-printing');
                meta.title = t('This deck uses a different printing');
            }
            li.appendChild(meta);

            var badge = document.createElement('span');
            badge.className = 'cc-deck-status cc-coll-' + (d.status || 'not_owned');
            badge.textContent = d.status_label || d.status;
            li.appendChild(badge);

            list.appendChild(li);
        });
        decksBody.appendChild(list);
    }

    // Oracle tags as chips; the section is hidden when the card has none.
    function renderTags(tags) {
        if (!tagsBody || !tagsSection) { return; }
        clearText(tagsBody);
        tags = tags || [];
        tagsSection.hidden = tags.length === 0;
        tags.forEach(function (tag) {
            var chip = document.createElement('span');
            chip.className = 'card-tag-chip';
            chip.textContent = tag;
            tagsBody.appendChild(chip);
        });
    }

    // Rulings, newest first (the server sorts and formats the date). Only the
    // first three are shown until "Show all" is pressed.
    function renderRulings(rulings) {
        if (!rulingsBody) { return; }
        clearText(rulingsBody);
        rulings = rulings || [];
        if (rulings.length === 0) {
            var none = document.createElement('p');
            none.className = 'card-modal-rulings-empty';
            none.textContent = t('No rulings for this card.');
            rulingsBody.appendChild(none);
            return;
        }
        var list = document.createElement('ul');
        rulings.forEach(function (r, i) {
            var li = document.createElement('li');
            if (i >= RULINGS_SHOWN) { li.hidden = true; li.className = 'is-extra'; }
            if (r.date) {
                var d = document.createElement('span');
                d.className = 'card-ruling-date';
                d.textContent = r.date;
                li.appendChild(d);
            }
            li.appendChild(document.createTextNode(r.text || ''));
            list.appendChild(li);
        });
        rulingsBody.appendChild(list);
        if (rulings.length > RULINGS_SHOWN) {
            var more = document.createElement('button');
            more.type = 'button';
            more.className = 'card-rulings-more';
            more.textContent = t('Show all %(num)s rulings', { num: rulings.length });
            more.addEventListener('click', function () {
                list.querySelectorAll('li.is-extra').forEach(function (li) { li.hidden = false; });
                more.remove();
            });
            rulingsBody.appendChild(more);
        }
    }

    function openModal() {
        lastFocused = document.activeElement;
        modal.hidden = false;
        document.body.classList.add('modal-open');
        document.addEventListener('keydown', onKeydown);
        var closeBtn = modal.querySelector('.card-modal-close');
        if (closeBtn) {
            closeBtn.focus();
        }
    }

    function closeModal() {
        modal.hidden = true;
        document.body.classList.remove('modal-open');
        document.removeEventListener('keydown', onKeydown);
        if (lastFocused && typeof lastFocused.focus === 'function') {
            lastFocused.focus();
        }
    }

    function onKeydown(e) {
        if (e.key === 'Escape') {
            closeModal();
        }
    }

    function showLoading() {
        titleEl.textContent = 'Loading\u2026';
        typeEl.textContent = '';
        clearText(textEl);
        if (decksBody) { clearText(decksBody); }
        if (rulingsBody) { clearText(rulingsBody); }
        if (tagsSection) { tagsSection.hidden = true; }
        imageEl.src = '';
        imageEl.alt = '';
    }

    // Picker mode replaces the whole dialog content with the printing grid;
    // card mode shows the normal image + text + decks view.
    function enterPickerMode() {
        modalBody.hidden = true;
        printingPicker.hidden = false;
        loadPrintings();
    }

    function exitPickerMode() {
        printingPicker.hidden = true;
        clearText(printingList);
        modalBody.hidden = false;
    }

    function populate(data) {
        currentCardId = data.id || null;
        titleEl.textContent = data.name || '';
        typeEl.textContent = data.type_line || '';

        // Use the front face image when available, else nothing.
        var frontImage = (data.faces && data.faces[0] && data.faces[0].image) || null;
        if (frontImage) {
            imageEl.src = frontImage;
            imageEl.alt = data.name || '';
            imageEl.style.display = '';
        } else {
            imageEl.removeAttribute('src');
            imageEl.alt = '';
            imageEl.style.display = 'none';
        }

        renderFaces(data.faces, data.oracle_text);
        renderDecks(data.decks);
        renderTags(data.oracle_tags);
        renderRulings(data.rulings);
        renderPrice();
        catsSay('');
        renderCategories();

        // The printing button only makes sense when we know the deck and the
        // card is actually in it (opened from a stack card).
        var canChange = !!(deckId && currentTriggerBtn && currentCardId);
        printingBtn.hidden = !canChange;
        commanderSay('');
        renderCommanderButton();
    }

    /* Display price of the deck line the popup was opened from: Cardmarket EUR
       for that line's finish (spec S4a, Requirement 10.3). The data comes from
       the deck page (window.deckView), so it matches the board and the totals. */
    function renderPrice() {
        if (!priceEl) { return; }
        var view = window.deckView;
        var componentId = currentTriggerBtn ? currentTriggerBtn.getAttribute('data-component-id') : null;
        var entry = (view && componentId) ? view.entry(componentId) : null;
        if (!entry) {
            priceEl.hidden = true;
            priceEl.textContent = '';
            return;
        }
        var finishKey = String(entry.finish || 'normal').toLowerCase();
        var finish = FINISH_NAME[finishKey] || entry.finish;
        var text;
        if (entry.price_each === null || entry.price_each === undefined) {
            text = t('Cardmarket (%(finish)s): no price', { finish: finish });
        } else {
            text = t('Cardmarket (%(finish)s): %(price)s', { finish: finish, price: view.formatPrice(entry.price_each) });
            if (entry.count > 1) {
                text += ' \u00b7 ' + t('%(count)s copies: %(total)s',
                                       { count: entry.count, total: view.formatPrice(entry.price_total) });
            }
        }
        priceEl.textContent = text;
        priceEl.hidden = false;
    }

    /* Categories of the deck line (design pass): the main one first. The owner of a deck that is not linked
       removes one (the next becomes the main), renames one in place, or adds one at the end. All text of this
       section is in the page (overview.html); the script only fills in names. */
    var catsSection = document.getElementById('card-modal-cats');
    var catsList = document.getElementById('card-modal-cats-list');
    var catsEmpty = document.getElementById('card-modal-cats-empty');
    var catsAdd = document.getElementById('card-modal-cats-add');
    var catsKnown = document.getElementById('card-modal-cats-known');
    var catsMsg = document.getElementById('card-modal-cats-msg');
    var catTpl = document.getElementById('card-modal-cat-tpl');
    var catsEditable = modal.getAttribute('data-can-edit') === '1';
    var catsBusy = false;

    function currentEntry() {
        var view = window.deckView;
        var componentId = currentTriggerBtn ? currentTriggerBtn.getAttribute('data-component-id') : null;
        return (view && componentId) ? view.entry(componentId) : null;
    }

    function catsSay(text) {
        if (!catsMsg) { return; }
        catsMsg.textContent = text || '';
        catsMsg.hidden = !text;
    }

    function renderCategories() {
        if (!catsSection || !catsList || !catTpl) { return; }
        var entry = currentEntry();
        if (!entry) { catsSection.hidden = true; return; }
        catsSection.hidden = false;
        var cats = (entry.categories || []).slice();
        clearText(catsList);
        cats.forEach(function (name, index) {
            var li = catTpl.content.firstElementChild.cloneNode(true);
            var input = li.querySelector('.card-modal-cat-name');
            var main = li.querySelector('.card-modal-cat-main');
            var remove = li.querySelector('.card-modal-cat-remove');
            input.value = name;
            input.setAttribute('data-old', name);
            main.hidden = index !== 0;
            if (!catsEditable) {
                input.readOnly = true;
                remove.hidden = true;
            } else {
                remove.addEventListener('click', function () {
                    saveCategories(cats.filter(function (_c, i) { return i !== index; }));
                });
                input.addEventListener('keydown', function (e) {
                    if (e.key === 'Enter') { e.preventDefault(); input.blur(); }
                    if (e.key === 'Escape') { input.value = name; input.blur(); e.stopPropagation(); }
                });
                input.addEventListener('change', function () {
                    var value = input.value.trim();
                    if (!value) { input.value = name; return; }        // an empty name changes nothing
                    if (value === name) { return; }
                    var next = cats.slice();
                    next[index] = value;
                    saveCategories(next);
                });
            }
            catsList.appendChild(li);
        });
        if (catsEmpty) { catsEmpty.hidden = cats.length > 0; }
        if (catsAdd) { catsAdd.hidden = !catsEditable; }
        if (catsKnown && window.deckView && window.deckView.categories) {
            clearText(catsKnown);
            window.deckView.categories().forEach(function (c) {
                if (cats.indexOf(c) !== -1) { return; }
                var opt = document.createElement('option');
                opt.value = c;
                catsKnown.appendChild(opt);
            });
        }
    }

    function saveCategories(next) {
        var entry = currentEntry();
        if (!entry || catsBusy || !deckId) { return; }
        catsBusy = true;
        catsSay('');
        fetch(deckBase() + encodeURIComponent(deckId) + '/cards/' + encodeURIComponent(entry.component_id) + '/categories', {
            method: 'POST',
            headers: { 'Accept': 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
            body: JSON.stringify({ categories: next })
        })
            .then(function (resp) {
                return resp.json().catch(function () { return null; }).then(function (data) {
                    if (!resp.ok || !data || !data.ok) {
                        throw new Error((data && data.message) || t('Could not save the change.'));
                    }
                    return window.deckView ? window.deckView.reload() : null;
                });
            })
            .catch(function (err) {
                catsSay(String(err.message || err));
                renderCategories();                    // back to what the deck has
            })
            .then(function () { catsBusy = false; });
    }

    /* "Set as commander": the card goes to the Commander board and becomes the deck's commander. Shown to the
       owner of a deck that is not linked, in a format with a commander zone, for every card but the commander. */
    var commanderBtn = document.getElementById('card-modal-commander-btn');
    var commanderMsg = document.getElementById('card-modal-commander-msg');
    var hasCommanderZone = modal.getAttribute('data-commander-zone') === '1';
    var commanderBusy = false;

    function commanderSay(text) {
        if (!commanderMsg) { return; }
        commanderMsg.textContent = text || '';
        commanderMsg.hidden = !text;
    }

    function renderCommanderButton() {
        if (!commanderBtn) { return; }
        var entry = currentEntry();
        commanderBtn.hidden = !(entry && catsEditable && hasCommanderZone && deckId && !entry.is_deck_commander);
    }

    if (commanderBtn) {
        commanderBtn.addEventListener('click', function () {
            var entry = currentEntry();
            if (!entry || commanderBusy || !deckId) { return; }
            commanderBusy = true;
            commanderSay('');
            fetch(deckBase() + encodeURIComponent(deckId) + '/cards/' + encodeURIComponent(entry.component_id) + '/set-commander', {
                method: 'POST',
                headers: { 'Accept': 'application/json', 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
                body: JSON.stringify({})
            })
                .then(function (resp) {
                    return resp.json().catch(function () { return null; }).then(function (data) {
                        if (!resp.ok || !data || !data.ok) {
                            throw new Error((data && data.message) || t('Could not save the change.'));
                        }
                        // The header shows the commander and the colour identity: load the page again.
                        window.location.reload();
                    });
                })
                .catch(function (err) {
                    commanderSay(String(err.message || err));
                    commanderBusy = false;
                });
        });
    }

    if (catsAdd) {
        catsAdd.addEventListener('submit', function (e) {
            e.preventDefault();
            var field = catsAdd.querySelector('input[name="category"]');
            var value = field ? field.value.trim() : '';
            var entry = currentEntry();
            if (!value || !entry) { return; }
            var cats = (entry.categories || []).slice();
            var exists = cats.some(function (c) { return c.toLocaleLowerCase() === value.toLocaleLowerCase(); });
            field.value = '';
            if (!exists) { saveCategories(cats.concat([value])); }
        });
    }

    // After a printing, status or category change the deck lines are re-fetched; show the
    // new price and categories if the popup is still open.
    document.addEventListener('deckview:rendered', function () {
        if (!modal.hidden) { renderPrice(); renderCategories(); renderCommanderButton(); }
    });

    function loadCard(cardId, triggerBtn) {
        currentTriggerBtn = triggerBtn || null;
        showLoading();
        if (priceEl) { priceEl.hidden = true; }
        if (catsSection) { catsSection.hidden = true; }
        printingBtn.hidden = true;
        if (commanderBtn) { commanderBtn.hidden = true; }
        exitPickerMode();
        openModal();
        fetch(cardBase + encodeURIComponent(cardId), {
            headers: { 'Accept': 'application/json' }
        })
            .then(function (resp) {
                if (!resp.ok) {
                    throw new Error('HTTP ' + resp.status);
                }
                return resp.json();
            })
            .then(function (data) {
                if (!data || !data.ok) {
                    throw new Error(t('Card not found'));
                }
                populate(data);
            })
            .catch(function (err) {
                titleEl.textContent = t('Could not load card');
                clearText(textEl);
                var p = document.createElement('p');
                p.textContent = String(err.message || err);
                textEl.appendChild(p);
                if (decksBody) { clearText(decksBody); }
            });
    }

    function renderPrintings(printings) {
        clearText(printingList);
        if (!printings || printings.length === 0) {
            var none = document.createElement('p');
            none.className = 'card-printing-empty';
            none.textContent = t('No printings available.');
            printingList.appendChild(none);
            return;
        }
        printings.forEach(function (p) {
            var item = document.createElement('button');
            item.type = 'button';
            item.className = 'card-printing-option' + (p.current ? ' is-current' : '');
            item.setAttribute('data-printing-id', p.id);
            item.title = p.set_name || p.set_code || '';

            if (p.image) {
                var img = document.createElement('img');
                img.src = p.image;
                img.alt = p.set_name || p.set_code || '';
                img.loading = 'lazy';
                item.appendChild(img);
            }
            var label = document.createElement('span');
            label.className = 'card-printing-set';
            label.textContent = (p.set_code || '').toUpperCase();
            item.appendChild(label);

            printingList.appendChild(item);
        });
    }

    function loadPrintings() {
        if (!deckId || !currentCardId) {
            return;
        }
        if (printingTitle) {
            printingTitle.textContent = titleEl.textContent
                ? ('Choose a printing \u2014 ' + titleEl.textContent)
                : 'Choose a printing';
        }
        clearText(printingList);
        var loading = document.createElement('p');
        loading.className = 'card-printing-empty';
        loading.textContent = t('Loading printings\u2026');
        printingList.appendChild(loading);

        var url = deckBase() + encodeURIComponent(deckId) + '/card/' +
            encodeURIComponent(currentCardId) + '/printings';
        fetch(url, { headers: { 'Accept': 'application/json' } })
            .then(function (resp) {
                if (!resp.ok) { throw new Error('HTTP ' + resp.status); }
                return resp.json();
            })
            .then(function (data) {
                if (!data || !data.ok) { throw new Error(t('Could not load printings')); }
                renderPrintings(data.printings);
            })
            .catch(function (err) {
                clearText(printingList);
                var p = document.createElement('p');
                p.className = 'card-printing-empty';
                p.textContent = String(err.message || err);
                printingList.appendChild(p);
            });
    }

    function selectPrinting(printingId) {
        if (!deckId || !currentCardId || !printingId) {
            return;
        }
        var url = deckBase() + encodeURIComponent(deckId) + '/card/' +
            encodeURIComponent(currentCardId) + '/printing';
        fetch(url, {
            method: 'POST',
            headers: {
                'Accept': 'application/json',
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken()
            },
            body: JSON.stringify({ printing_id: printingId })
        })
            .then(function (resp) {
                // Show the server's reason (e.g. a linked deck is locked) instead of a bare status code.
                return resp.json().catch(function () { return null; }).then(function (data) {
                    if (!resp.ok) {
                        throw new Error((data && data.message) || ('HTTP ' + resp.status));
                    }
                    return data;
                });
            })
            .then(function (data) {
                if (!data || !data.ok) { throw new Error(t('Could not change printing')); }
                // Update the originating stack card image + id to the new
                // printing, re-point state, then return to the card view.
                if (data.image && currentTriggerBtn) {
                    var stackImg = currentTriggerBtn.querySelector('.stack-card-img');
                    if (stackImg && stackImg.tagName === 'IMG') {
                        stackImg.src = data.image;
                    }
                }
                if (currentTriggerBtn) {
                    currentTriggerBtn.setAttribute('data-card-id', data.card_id);
                }
                currentCardId = data.card_id;
                loadCard(data.card_id, currentTriggerBtn);

                // A new printing changes image, set, price and collection
                // status: re-fetch the deck's lines and render again.
                if (window.deckView) {
                    window.deckView.reload();
                }
            })
            .catch(function (err) {
                // Keep the printings visible and show the reason above them (e.g. a linked deck is locked).
                var old = printingList.querySelector('.card-printing-error');
                if (old) { old.remove(); }
                var p = document.createElement('p');
                p.className = 'card-printing-empty card-printing-error';
                p.setAttribute('role', 'alert');
                p.textContent = String(err.message || err);
                printingList.insertBefore(p, printingList.firstChild);
            });
    }

    printingBtn.addEventListener('click', function () {
        enterPickerMode();
    });

    if (printingBack) {
        printingBack.addEventListener('click', function () {
            exitPickerMode();
        });
    }

    // Delegate clicks from any card button in the stacks.
    document.addEventListener('click', function (e) {
        var btn = e.target.closest ? e.target.closest('.stack-card-btn') : null;
        if (btn) {
            if (btn.tagName === 'A') { e.preventDefault(); }     // a card link in the primer
            var cardId = btn.getAttribute('data-card-id');
            if (cardId) {
                loadCard(cardId, btn);
            }
            return;
        }
        // Printing option chosen.
        var opt = e.target.closest ? e.target.closest('.card-printing-option') : null;
        if (opt) {
            selectPrinting(opt.getAttribute('data-printing-id'));
            return;
        }
        // Close when clicking the backdrop or an element marked data-close.
        var closer = e.target.closest ? e.target.closest('[data-close]') : null;
        if (closer && !modal.hidden) {
            closeModal();
        }
    });
})();
