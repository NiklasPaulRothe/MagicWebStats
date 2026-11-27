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
})();
