"""Guards that keep the interface in one language (spec S2, requirement 6)."""
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))

import i18n_scan  # noqa: E402

ALLOWLIST = ROOT / 'tests' / 'i18n_allowlist.txt'


def _load_allowlist(section):
    """Entries are `section|path|needle  # reason`. A hit is allowed when path matches and needle is in the line."""
    entries = []
    if ALLOWLIST.exists():
        for raw in ALLOWLIST.read_text(encoding='utf-8').splitlines():
            line = raw.strip()
            if not line or line.startswith('#'):
                continue
            body, _, reason = line.partition('  #')
            assert reason.strip(), f'allow-list entry without a reason: {raw}'
            sec, path, needle = [p.strip() for p in body.split('|', 2)]
            if sec == section:
                entries.append((path, needle))
    return entries


def _unallowed(hits, section):
    allowed = _load_allowlist(section)
    out = []
    for path, no, line in hits:
        if any(path == p and n in line for p, n in allowed):
            continue
        out.append(f'{path}:{no}: {line[:120]}')
    return out


def test_all_templates_compile(app):
    env = app.jinja_env
    for name in env.list_templates(extensions=['html']):
        env.get_template(name)


def test_no_nested_template_expressions():
    """`{{ ... "{{ _('x') }}" ... }}` renders the inner braces literally."""
    nested = re.compile(r'\{\{[^}]*\{\{')
    problems = []
    for path in (i18n_scan.APP / 'templates').rglob('*.html'):
        for no, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if nested.search(line):
                problems.append(f'{path.relative_to(ROOT).as_posix()}:{no}: {line.strip()[:120]}')
    assert not problems, 'Nested {{ }}:\n' + '\n'.join(problems)


def test_no_german_text_left():
    problems = _unallowed(i18n_scan.find_german(), 'german')
    assert not problems, 'German text found:\n' + '\n'.join(problems)


def test_no_stray_date_formats():
    problems = _unallowed(i18n_scan.find_date_formats(), 'date')
    assert not problems, 'Date format outside app/formatting.py:\n' + '\n'.join(problems)


def test_no_bare_template_text():
    problems = _unallowed(i18n_scan.find_bare_template_text(), 'bare')
    assert not problems, 'Template text outside _():\n' + '\n'.join(problems)


def test_no_bare_js_text():
    problems = _unallowed(i18n_scan.find_bare_js_text(), 'js')
    assert not problems, "Script text outside t(...):\n" + '\n'.join(problems)


def test_js_message_ids_are_declared():
    """Every t('...') literal in scripts and templates must be listed in JS_MESSAGES."""
    from app.i18n import JS_MESSAGES
    pattern = re.compile(r"""\bt\(\s*(['"])((?:(?!\1)[^\\\n]|\\.)*)\1""")
    used = set()
    for path in list(i18n_scan.APP.rglob('*.js')) + list((i18n_scan.APP / 'templates').rglob('*.html')):
        if path.name == 'i18n.js':
            continue
        for m in pattern.finditer(path.read_text(encoding='utf-8', errors='replace')):
            literal = m.group(2).replace("\\'", "'").replace('\\"', '"')
            literal = re.sub(r'\\u([0-9a-fA-F]{4})', lambda u: chr(int(u.group(1), 16)), literal)
            used.add(literal)
    missing = sorted(used - set(JS_MESSAGES))
    assert not missing, f'add to JS_MESSAGES in app/i18n.py: {missing}'
