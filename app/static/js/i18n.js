/* Translation lookup for scripts (spec S2).
 * window.I18N is filled by the server (base.html) from app/i18n.py JS_MESSAGES.
 * t('Message id', {name: value}) returns the translated text, or the id itself
 * when there is no entry, and replaces %(name)s placeholders.
 */
(function () {
  'use strict';
  window.t = function (id, params) {
    var catalog = window.I18N || {};
    var text = Object.prototype.hasOwnProperty.call(catalog, id) ? catalog[id] : id;
    return String(text).replace(/%\((\w+)\)s/g, function (_, key) {
      return params && Object.prototype.hasOwnProperty.call(params, key) ? params[key] : '';
    });
  };

  /* "2024-03-05" (ISO) -> "5.3.2024", the site-wide display format. Other values pass through. */
  window.formatDate = function (iso) {
    var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
    return m ? (+m[3]) + '.' + (+m[2]) + '.' + m[1] : (iso || '');
  };
})();
