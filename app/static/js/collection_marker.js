/* Owner-only editor for a deck card's collection marker (deck overview).
 *
 * Clicking a card's corner marker opens a small popover to set the physical
 * status (unset / in deck / proxy / paper proxy) and the finish + language the "in deck"
 * claim is matched against. Saving posts to the component collection endpoint
 * and updates the marker in place. Printing editing reuses the card modal's
 * existing "change printing" flow, so it isn't duplicated here.
 */
(function () {
    'use strict';

    var main = document.querySelector('.deck-overview');
    if (!main || !main.getAttribute('data-is-owner')) {
        return; // not the owner; markers are static badges
    }
    var deckId = main.getAttribute('data-deck-id');
    var editor = document.getElementById('cc-editor');
    if (!editor) {
        return;
    }

    var finishSel = document.getElementById('cc-finish');
    var languageInput = document.getElementById('cc-language');
    var noteEl = document.getElementById('cc-editor-note');
    var statusBtns = editor.querySelectorAll('.cc-status-btn');
    var saveBtn = document.getElementById('cc-editor-save');
    var cancelBtn = document.getElementById('cc-editor-cancel');

    var activeMarker = null;      // the .cc-marker being edited
    var chosenStatus = 'unset';

    function csrfToken() {
        var meta = document.querySelector('meta[name="csrf-token"]');
        return meta ? meta.getAttribute('content') : '';
    }

    function setChosenStatus(value) {
        chosenStatus = value;
        statusBtns.forEach(function (b) {
            b.classList.toggle('is-active', b.getAttribute('data-value') === value);
        });
        // Finish/language only matter for an "in deck" claim; keep them enabled
        // for proxy/unset too (so the owner can pre-set them), just hint it.
    }

    // Select a value in a <select>, adding it as an option first if it isn't
    // already one (so a card's current finish/language is always pre-selected
    // even if it's not among the collection-derived options).
    function selectWithFallback(sel, value) {
        if (!value) {
            if (sel.options.length) { sel.selectedIndex = 0; }
            return;
        }
        var found = Array.prototype.some.call(sel.options, function (o) {
            return o.value === value;
        });
        if (!found) {
            var opt = document.createElement('option');
            opt.value = value;
            opt.textContent = value;
            sel.appendChild(opt);
        }
        sel.value = value;
    }

    function openEditor(marker) {
        activeMarker = marker;
        setChosenStatus(marker.getAttribute('data-physical-status') || 'unset');
        // Pre-populate finish and language with the card's current values.
        selectWithFallback(finishSel, marker.getAttribute('data-finish') || '');
        selectWithFallback(languageInput, marker.getAttribute('data-language') || '');
        noteEl.hidden = true;
        noteEl.textContent = '';

        // Position the popover near the marker, kept within the viewport.
        var r = marker.getBoundingClientRect();
        editor.hidden = false;
        var top = window.scrollY + r.bottom + 6;
        var left = window.scrollX + r.left;
        var maxLeft = window.scrollX + document.documentElement.clientWidth - editor.offsetWidth - 8;
        if (left > maxLeft) { left = maxLeft; }
        if (left < 8) { left = 8; }
        editor.style.top = top + 'px';
        editor.style.left = left + 'px';
    }

    function closeEditor() {
        editor.hidden = true;
        activeMarker = null;
    }

    // After a status or printing change the card may move to another group and
    // its marker changes colour. deck_view.js re-fetches the deck's lines from
    // the server and renders again, so grouping and counts always match a fresh
    // page load.
    function refreshBoard() {
        return window.deckView ? window.deckView.reload() : Promise.resolve();
    }

    function save() {
        if (!activeMarker) { return; }
        var componentId = activeMarker.getAttribute('data-component-id');
        var body = {
            physical_status: chosenStatus,
            finish: finishSel.value,
            language: languageInput.value.trim()
        };
        saveBtn.disabled = true;
        fetch('/decks/' + encodeURIComponent(deckId) + '/component/' +
              encodeURIComponent(componentId) + '/collection', {
            method: 'POST',
            headers: {
                'Accept': 'application/json',
                'Content-Type': 'application/json',
                'X-CSRFToken': csrfToken()
            },
            body: JSON.stringify(body)
        }).then(function (resp) {
            return resp.json().then(function (data) {
                if (!resp.ok || !data.ok) {
                    throw new Error((data && data.message) || ('HTTP ' + resp.status));
                }
                return data;
            });
        }).then(function (data) {
            closeEditor();
            return refreshBoard();
        }).catch(function (err) {
            noteEl.textContent = String(err.message || err);
            noteEl.hidden = false;
        }).finally(function () {
            saveBtn.disabled = false;
        });
    }

    // Open on marker click (markers are rendered in every grouping board).
    document.addEventListener('click', function (e) {
        var marker = e.target.closest ? e.target.closest('.cc-marker.cc-editable') : null;
        if (marker) {
            e.preventDefault();
            e.stopPropagation();
            if (activeMarker === marker && !editor.hidden) {
                closeEditor();
            } else {
                openEditor(marker);
            }
            return;
        }
        // Click outside the editor closes it.
        if (!editor.hidden && !editor.contains(e.target)) {
            closeEditor();
        }
    });

    // Keyboard open (Enter/Space) on a focused marker.
    document.addEventListener('keydown', function (e) {
        var marker = e.target.closest ? e.target.closest('.cc-marker.cc-editable') : null;
        if (marker && (e.key === 'Enter' || e.key === ' ')) {
            e.preventDefault();
            openEditor(marker);
        }
        if (e.key === 'Escape' && !editor.hidden) {
            closeEditor();
        }
    });

    statusBtns.forEach(function (b) {
        b.addEventListener('click', function () {
            setChosenStatus(b.getAttribute('data-value'));
        });
    });
    saveBtn.addEventListener('click', save);
    cancelBtn.addEventListener('click', closeEditor);
})();
