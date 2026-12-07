/* Edit one collection entry: the picture follows the chosen printing, and a click on one of your tags adds it to
 * the tag field (or takes it out again). Without this script the form works as it is. No visible text is built.
 */
(function () {
    'use strict';
    var printing = document.getElementById('ce2-printing');
    var image = document.getElementById('ce2-image');
    if (printing && image) {
        printing.addEventListener('change', function () {
            var option = printing.options[printing.selectedIndex];
            var src = option ? option.getAttribute('data-image') : '';
            if (src) { image.src = src; }
        });
    }

    var field = document.getElementById('ce2-tags');
    var pick = document.getElementById('ce2-tagpick');
    if (!field || !pick) { return; }
    function current() {
        return field.value.split(',').map(function (s) { return s.trim(); }).filter(Boolean);
    }
    function mark() {
        var have = current().map(function (s) { return s.toLowerCase(); });
        pick.querySelectorAll('[data-tag]').forEach(function (b) {
            var on = have.indexOf(b.getAttribute('data-tag').toLowerCase()) !== -1;
            b.classList.toggle('is-on', on);
            b.setAttribute('aria-pressed', on ? 'true' : 'false');
        });
    }
    pick.addEventListener('click', function (e) {
        var b = e.target.closest ? e.target.closest('[data-tag]') : null;
        if (!b) { return; }
        var name = b.getAttribute('data-tag');
        var tags = current();
        var at = tags.map(function (s) { return s.toLowerCase(); }).indexOf(name.toLowerCase());
        if (at === -1) { tags.push(name); } else { tags.splice(at, 1); }
        field.value = tags.join(', ');
        mark();
    });
    field.addEventListener('input', mark);
    mark();
})();
