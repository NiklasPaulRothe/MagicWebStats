/*
 * Large card preview for any element with data-preview (and optional
 * data-preview-back for double-faced cards).
 *
 * Pointer devices: hover 300 ms shows it, leaving hides it.
 * Touch: press 500 ms shows it, releasing hides it, and the click that would
 * follow the long press is swallowed so the popup does not open. A short tap
 * still opens the popup. Keyboard focus never opens the preview.
 */
(function () {
    'use strict';

    var HOVER_DELAY = 300;
    var PRESS_DELAY = 500;
    var GAP = 18;          // distance between pointer and preview
    var MARGIN = 8;        // distance to the viewport edge
    var MOVE_TOLERANCE = 10;

    var box = null;
    var timer = null;
    var current = null;
    var lastX = 0;
    var lastY = 0;
    var pressStart = null;
    var swallowClick = false;

    function ensureBox() {
        if (box) { return box; }
        box = document.createElement('div');
        box.className = 'card-preview';
        box.setAttribute('aria-hidden', 'true');
        box.hidden = true;
        document.body.appendChild(box);
        return box;
    }

    function addFace(src) {
        var img = document.createElement('img');
        img.src = src;
        img.alt = '';
        img.decoding = 'async';
        img.addEventListener('load', function () { place(lastX, lastY); });
        box.appendChild(img);
    }

    function show(target) {
        var front = target.getAttribute('data-preview');
        if (!front) { return; }
        ensureBox();
        box.textContent = '';
        addFace(front);
        var back = target.getAttribute('data-preview-back');
        if (back) { addFace(back); }
        box.classList.toggle('is-double', !!back);
        box.hidden = false;
        place(lastX, lastY);
    }

    function hide() {
        clearTimeout(timer);
        timer = null;
        current = null;
        if (box) { box.hidden = true; }
    }

    /* Right of the pointer if it fits, else left; vertically centred on the
       pointer and clamped. If neither side fits (narrow phone), go above or
       below the pointer instead, so the preview never covers it. */
    function place(x, y) {
        if (!box || box.hidden) { return; }
        var vw = document.documentElement.clientWidth;
        var vh = document.documentElement.clientHeight;
        var w = box.offsetWidth;
        var h = box.offsetHeight;
        var left;
        var top;

        if (x + GAP + w + MARGIN <= vw) {
            left = x + GAP;
            top = y - h / 2;
        } else if (x - GAP - w >= MARGIN) {
            left = x - GAP - w;
            top = y - h / 2;
        } else {
            left = x - w / 2;
            top = (y - GAP - h >= MARGIN) ? y - GAP - h : y + GAP;
        }
        left = Math.max(MARGIN, Math.min(left, vw - w - MARGIN));
        top = Math.max(MARGIN, Math.min(top, vh - h - MARGIN));
        box.style.left = left + 'px';
        box.style.top = top + 'px';
    }

    function previewTarget(node) {
        return node && node.closest ? node.closest('[data-preview]') : null;
    }

    // ---- pointer devices -------------------------------------------------
    document.addEventListener('pointerover', function (e) {
        if (e.pointerType === 'touch') { return; }
        var t = previewTarget(e.target);
        if (!t || t === current) { return; }
        hide();
        current = t;
        lastX = e.clientX;
        lastY = e.clientY;
        timer = setTimeout(function () { if (current === t) { show(t); } }, HOVER_DELAY);
    });

    document.addEventListener('pointerout', function (e) {
        if (e.pointerType === 'touch' || !current) { return; }
        var to = previewTarget(e.relatedTarget);
        if (to === current) { return; }
        hide();
    });

    document.addEventListener('pointermove', function (e) {
        if (e.pointerType === 'touch') {
            if (pressStart && (Math.abs(e.clientX - pressStart.x) > MOVE_TOLERANCE ||
                               Math.abs(e.clientY - pressStart.y) > MOVE_TOLERANCE) &&
                (!box || box.hidden)) {
                // finger moved before the preview appeared: it is a scroll
                pressStart = null;
                hide();
            }
            return;
        }
        if (!current) { return; }
        lastX = e.clientX;
        lastY = e.clientY;
        place(lastX, lastY);
    });

    // ---- touch: long press -----------------------------------------------
    document.addEventListener('pointerdown', function (e) {
        if (e.pointerType !== 'touch') { hide(); return; }
        var t = previewTarget(e.target);
        hide();
        swallowClick = false;
        if (!t) { pressStart = null; return; }
        // A card search row can be dragged into the deck with a mouse. On touch a long press is the preview:
        // Safari would also lift the row for a native drag and draw it over the preview, so touch does not drag.
        var row = t.closest('.cs-result[draggable="true"]');
        if (row) { row.setAttribute('draggable', 'false'); }
        pressStart = { x: e.clientX, y: e.clientY };
        current = t;
        lastX = e.clientX;
        lastY = e.clientY;
        timer = setTimeout(function () {
            if (current !== t) { return; }
            swallowClick = true;
            show(t);
        }, PRESS_DELAY);
    });

    function endPress() {
        pressStart = null;
        hide();
    }
    document.addEventListener('pointerup', function (e) { if (e.pointerType === 'touch') { endPress(); } });
    document.addEventListener('pointercancel', function (e) { if (e.pointerType === 'touch') { endPress(); } });

    // The click after a long press must not open the popup.
    document.addEventListener('click', function (e) {
        if (!swallowClick) { return; }
        swallowClick = false;
        e.preventDefault();
        e.stopPropagation();
    }, true);

    // Long press would otherwise open the browser's image/link menu.
    document.addEventListener('contextmenu', function (e) {
        if (previewTarget(e.target) && (swallowClick || timer)) { e.preventDefault(); }
    });

    // Hide on scroll, re-render, or when the popup opens.
    window.addEventListener('scroll', hide, true);
    window.addEventListener('blur', hide);
    document.addEventListener('deckview:rendered', hide);
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { hide(); } });
})();
