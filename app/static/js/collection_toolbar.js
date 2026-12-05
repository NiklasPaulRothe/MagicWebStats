/* Collection toolbar: the filter rail can be hidden (the choice is remembered), a changed filter is applied at
 * once, the search applies after a short pause, and open pop-overs close on a click outside. Without this script the
 * rail is always there and the Apply button sends the filters. No visible text is built here; the labels of the
 * rail button come from data attributes of the template.
 */
(function () {
    'use strict';
    var form = document.getElementById('collection-filters');
    var layout = document.getElementById('cl-layout');
    if (!form || !layout) { return; }
    layout.classList.add('cl-js');

    // ── The rail ───────────────────────────────────────────────────────────────────────────────
    var KEY = 'collection.rail.hidden';
    var toggle = document.getElementById('cl-rail-toggle');
    function setRail(hidden) {
        layout.classList.toggle('rail-hidden', hidden);
        if (toggle) {
            toggle.setAttribute('aria-expanded', hidden ? 'false' : 'true');
            toggle.textContent = toggle.getAttribute(hidden ? 'data-show-label' : 'data-hide-label');
        }
    }
    var stored = false;
    try { stored = window.localStorage.getItem(KEY) === '1'; } catch (e) { /* private mode: not remembered */ }
    if (toggle) {
        toggle.hidden = false;
        setRail(stored);
        toggle.addEventListener('click', function () {
            var hidden = !layout.classList.contains('rail-hidden');
            setRail(hidden);
            try { window.localStorage.setItem(KEY, hidden ? '1' : '0'); } catch (e) { /* not remembered */ }
        });
    }

    // ── Apply at once ──────────────────────────────────────────────────────────────────────────
    function send() {
        if (typeof form.requestSubmit === 'function') { form.requestSubmit(); } else { form.submit(); }
    }
    var timer = null;
    function later(ms) { clearTimeout(timer); timer = setTimeout(send, ms); }

    // Fields of the form are spread over the page (attribute form="collection-filters").
    function mine(el) { return el && el.form === form; }
    document.addEventListener('change', function (e) {
        var el = e.target;
        if (!mine(el)) { return; }
        if (el.type === 'search' || el.type === 'text' || el.type === 'number') { later(150); return; }
        later(60);
    });
    var search = form.elements.namedItem('name');
    if (search && search.addEventListener) {
        search.addEventListener('input', function () { later(700); });
    }
    // Number fields: a typed value is applied when the field is left (change), not on each key.

    // Empty fields are left out of the address.
    form.addEventListener('submit', function () {
        Array.prototype.forEach.call(form.elements, function (el) {
            if (el.type === 'submit' || el.type === 'button' || !el.name) { return; }
            if ((el.type === 'search' || el.type === 'text' || el.type === 'number' || el.tagName === 'SELECT') &&
                el.value === '') {
                el.disabled = true;
            }
        });
    });
    window.addEventListener('pageshow', function () {         // back button: undo the disabling
        Array.prototype.forEach.call(form.elements, function (el) { el.disabled = false; });
    });

    // ── Pop-overs close on an outside click or Escape ──────────────────────────────────────────
    var pops = '.cl-then, .cl-import, .cl-vis, .cb-more';
    document.addEventListener('click', function (e) {
        document.querySelectorAll(pops).forEach(function (d) {
            if (d.open && !d.contains(e.target)) { d.open = false; }
        });
    });
    document.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') { return; }
        document.querySelectorAll(pops).forEach(function (d) { d.open = false; });
    });
})();
