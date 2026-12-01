/* Bulk edit on the collection page (spec S10b): select all on the page, and show the value input that
   belongs to the chosen action. */
(function () {
    'use strict';
    var form = document.getElementById('collection-bulk') || document.getElementById('acquire-selected');
    if (!form) { return; }
    var all = document.getElementById('cb-all');
    var action = document.getElementById('cb-action');

    if (all) {
        all.addEventListener('change', function () {
            form.querySelectorAll('.cb-entry').forEach(function (box) { box.checked = all.checked; });
        });
    }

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
})();
