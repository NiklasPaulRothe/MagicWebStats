/* Bulk edit on the collection page (spec S10b): select all on the page, show the value input that belongs to the
   chosen action, and (collection toolbar) the strip with pills: it shows only while something is ticked, counts the
   ticked cards, and a pill chooses the action. Remove submits at once; the server asks before it removes anything. */
(function () {
    'use strict';
    var form = document.getElementById('collection-bulk') || document.getElementById('acquire-selected');
    if (!form) { return; }
    var all = document.getElementById('cb-all');
    var action = document.getElementById('cb-action');
    var strip = document.getElementById('cb-strip');
    var counter = document.getElementById('cb-count');
    var pills = document.getElementById('cb-pills');
    var apply = document.getElementById('cb-apply');

    function ticked() { return form.querySelectorAll('.cb-entry:checked').length; }

    function refresh() {
        var n = ticked();
        if (counter) { counter.textContent = String(n); }
        if (strip) { strip.classList.toggle('is-open', n > 0); }
        form.querySelectorAll('.collection-card').forEach(function (card) {
            var box = card.querySelector('.cb-entry');
            card.classList.toggle('is-selected', !!(box && box.checked));
        });
    }

    if (all) {
        all.addEventListener('change', function () {
            form.querySelectorAll('.cb-entry').forEach(function (box) { box.checked = all.checked; });
            refresh();
        });
    }
    form.addEventListener('change', function (e) {
        if (e.target && e.target.classList && e.target.classList.contains('cb-entry')) { refresh(); }
    });

    function showValue() {
        form.querySelectorAll('[data-for]').forEach(function (input) {
            var wanted = input.getAttribute('data-for').split(' ');
            input.hidden = wanted.indexOf(action.value) === -1;
        });
    }
    if (action) {
        action.addEventListener('change', showValue);
        showValue();
    }

    // The strip with pills: needs the script, so without it the plain select and the button stay.
    if (strip && pills && action) {
        form.classList.add('cb-js');
        pills.hidden = false;
        // Only the Apply button is hidden until a pill with a value was chosen; Remove has no value.
        if (apply) { apply.hidden = true; }
        form.querySelectorAll('[data-for]').forEach(function (input) { input.hidden = true; });
        pills.addEventListener('click', function (e) {
            var button = e.target.closest ? e.target.closest('[data-cb-action]') : null;
            if (!button) { return; }
            action.value = button.getAttribute('data-cb-action');
            pills.querySelectorAll('.is-chosen').forEach(function (b) { b.classList.remove('is-chosen'); });
            button.classList.add('is-chosen');
            var more = button.closest('details');
            if (more) { more.open = false; }
            if (button.getAttribute('data-cb-submit')) {
                if (typeof form.requestSubmit === 'function') { form.requestSubmit(); } else { form.submit(); }
                return;
            }
            showValue();
            if (apply) { apply.hidden = false; }
            var field = form.querySelector('[data-for]:not([hidden])');
            if (field) { field.focus(); }
        });
    }
    refresh();
})();
