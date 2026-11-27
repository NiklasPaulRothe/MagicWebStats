"""Read-only scanner for German user-visible text and bare date formats (spec S2).

Used by `tests/test_i18n_guard.py` and runnable as a script:

    python scripts/i18n_scan.py            # German hits
    python scripts/i18n_scan.py --dates    # date-format hits
    python scripts/i18n_scan.py --bare     # template text outside _()
    python scripts/i18n_scan.py --js       # script text outside t()

Comments and docstrings are skipped. The scan is line based and approximate on
purpose; `tests/i18n_allowlist.txt` lists the lines that are allowed.
"""
from __future__ import annotations

import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / 'app'

UMLAUT = re.compile('[äöüÄÖÜß]')
# Whole German words that do not occur in English UI text. Case sensitive.
GERMAN_WORDS = re.compile(
    r'\b(?:Spiele|Spiel|Siege|Sieg|Niederlage|Niederlagen|Fehler|nicht|Nicht|noch|Noch|keine|Keine|'
    r'Mitglied|seit|Gegner|Züge|Zug|Schnellster|Spätester|Häufigster|Lieblingsfarbe|Letzte|Letzter|'
    r'erforderlich|berechtigt|konnten|konnte|gibt|schon|diesem|dieses|dieser|wurde|archiviert|'
    r'Karten|für|Daten|geladen|Spieler|ändern|Bild|löschen|Löschen|Abbrechen|Speichern|Zurück|'
    r'Genug|Möglichkeiten|oder|und|ist|mit|ähnliches|Nichts|gespeichert|aktiviert|Unbekanntes|'
    r'verfügbar|erfasst|Gespielt|Abgeschlossen|Bearbeiten|Hinzufügen|Entfernen|Suchen|Alle|Neu|'
    r'Beschreibung|Titel|Anzahl|Erreicht|Passwort|Benutzername|Anmelden|Abmelden)\b'
)

DATE_FORMATS = re.compile(r'strftime\(|%d\.%m\.%Y|%Y-%m-%d|%b %d|%d\.%m\.')

SUFFIXES = {'.py', '.html', '.js'}


def iter_files(root: Path = APP):
    for path in sorted(root.rglob('*')):
        if path.suffix in SUFFIXES and path.is_file() and '__pycache__' not in path.parts:
            yield path


def _python_code_lines(text: str) -> dict[int, str]:
    """Return {line number: line} for code lines, with comments and docstrings blanked."""
    lines = text.splitlines()
    blank: set[int] = set()
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError):
        tokens = []
    prev_significant = None
    for tok in tokens:
        if tok.type == tokenize.COMMENT:
            row, col = tok.start
            lines[row - 1] = lines[row - 1][:col]
        elif tok.type == tokenize.STRING:
            # A string that starts a statement is a docstring or a bare expression.
            if prev_significant in (None, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT):
                for r in range(tok.start[0], tok.end[0] + 1):
                    blank.add(r)
        if tok.type not in (tokenize.NL, tokenize.COMMENT):
            prev_significant = tok.type
    return {i + 1: ('' if (i + 1) in blank else line) for i, line in enumerate(lines)}


_JINJA_COMMENT = re.compile(r'\{#.*?#\}', re.S)
_HTML_COMMENT = re.compile(r'<!--.*?-->', re.S)
_BLOCK_COMMENT = re.compile(r'/\*.*?\*/', re.S)
_LINE_COMMENT = re.compile(r'(^|\s)//(?!/).*$')


def _blank_keep_lines(match: re.Match) -> str:
    return re.sub(r'[^\n]', ' ', match.group(0))


def code_lines(path: Path) -> dict[int, str]:
    text = path.read_text(encoding='utf-8', errors='replace')
    if path.suffix == '.py':
        return _python_code_lines(text)
    if path.suffix == '.html':
        text = _JINJA_COMMENT.sub(_blank_keep_lines, text)
        text = _HTML_COMMENT.sub(_blank_keep_lines, text)
    if path.suffix in ('.js', '.html'):
        text = _BLOCK_COMMENT.sub(_blank_keep_lines, text)
    out = {}
    for i, line in enumerate(text.splitlines(), 1):
        if path.suffix in ('.js', '.html'):
            line = _LINE_COMMENT.sub('', line) if path.suffix == '.js' else line
        out[i] = line
    return out


def find_german(root: Path = APP):
    hits = []
    for path in iter_files(root):
        for no, line in code_lines(path).items():
            if not line.strip():
                continue
            if UMLAUT.search(line) or GERMAN_WORDS.search(line):
                hits.append((path.relative_to(ROOT).as_posix(), no, line.strip()))
    return hits


_SCRIPT_STYLE = re.compile(r'<(script|style)\b.*?</\1>', re.S | re.I)
_JINJA_BLOCK = re.compile(r'\{%.*?%\}', re.S)
_JINJA_EXPR = re.compile(r'\{\{.*?\}\}', re.S)
_TEXT_NODE = re.compile(r'>([^<>]*[A-Za-z]{2,}[^<>]*)<')
_ATTR = re.compile(r'\b(?:title|placeholder|aria-label|alt)="([^"]*[A-Za-z]{2,}[^"]*)"')
_ENTITY = re.compile(r'&[a-z]+;|&#\d+;')


def find_bare_template_text(root: Path = APP):
    """Visible template text that is not inside ``{{ _(...) }}`` (approximate).

    Returns (path, line, text). Text made only of Jinja expressions is ignored.
    """
    hits = []
    for path in sorted((root / 'templates').rglob('*.html')):
        text = path.read_text(encoding='utf-8', errors='replace')
        text = _JINJA_COMMENT.sub(_blank_keep_lines, text)
        text = _HTML_COMMENT.sub(_blank_keep_lines, text)
        text = _SCRIPT_STYLE.sub(_blank_keep_lines, text)
        text = _JINJA_BLOCK.sub(_blank_keep_lines, text)
        rel = path.relative_to(ROOT).as_posix()

        def clean(s: str) -> str:
            s = _JINJA_EXPR.sub(' ', s)
            return _ENTITY.sub(' ', s).strip()

        for rx in (_TEXT_NODE, _ATTR):
            for m in rx.finditer(text):
                body = clean(m.group(1))
                if re.search(r'[A-Za-z]{2,}', body):
                    line = text.count('\n', 0, m.start(1)) + 1
                    hits.append((rel, line, body))
    return sorted(hits)


# Key names and HTTP header names compared in code, not shown to users.
_JS_NON_TEXT = {'Enter', 'Escape', 'Accept', 'Spacebar', 'Tab', 'Backspace'}
_JS_LITERAL = re.compile(r"""(['"`])((?:(?!\1)[^\\\n]|\\.)*)\1""")


def find_bare_js_text(root: Path = APP):
    """JavaScript string literals that look like English UI text but are not inside t(...).

    Approximate: a literal counts when it has two words, or is one capitalised
    word. Literals in console calls and lines with only selectors are skipped.
    Covers ``app/static/js/*.js`` and inline ``<script>`` blocks in templates.
    """
    sources = []
    for path in sorted((root / 'static' / 'js').glob('*.js')):
        if path.name != 'i18n.js':
            sources.append((path.relative_to(ROOT).as_posix(), code_lines(path).items()))
    for path in sorted((root / 'templates').rglob('*.html')):
        text = path.read_text(encoding='utf-8', errors='replace')
        lines = []
        for m in re.finditer(r'<script\b([^>]*)>(.*?)</script>', text, re.S):
            if 'application/json' in m.group(1):
                continue
            base = text.count('\n', 0, m.start(2))
            body = _BLOCK_COMMENT.sub(_blank_keep_lines, m.group(2))
            for i, line in enumerate(body.splitlines()):
                lines.append((base + i + 1, _LINE_COMMENT.sub('', line)))
        sources.append((path.relative_to(ROOT).as_posix(), lines))

    hits = []
    for rel, numbered in sources:
        for no, line in numbered:
            if 'console.' in line:
                continue
            for m in _JS_LITERAL.finditer(line):
                s = m.group(2)
                before = line[:m.start()]
                call = max((x.start() for x in re.finditer(r'\bt\(', before)), default=-1)
                if call >= 0 and before[call:].count('(') > before[call:].count(')'):
                    continue  # an argument of t(...)
                if '{{' in s or s in _JS_NON_TEXT or s.startswith(('#', '.')) or 'sans-serif' in s:
                    continue
                plain = re.sub(r'<[^>]*>', ' ', re.sub(r'\$\{[^}]*\}', ' ', s))
                if not (re.search(r'[A-Za-z]{2,}\s+[A-Za-z]{2,}', plain) or re.match(r'^\s*[A-Z][a-z]+[.!?]?\s*$', plain)):
                    continue
                if not re.search(r'[A-Z]', s) and re.match(r'^[\w\-\s.#\[\]=:"\'>]*$', s):
                    continue
                hits.append((rel, no, s))
    return hits


def find_date_formats(root: Path = APP):
    hits = []
    for path in iter_files(root):
        for no, line in code_lines(path).items():
            if DATE_FORMATS.search(line):
                hits.append((path.relative_to(ROOT).as_posix(), no, line.strip()))
    return hits


def main(argv: list[str]) -> int:
    if '--dates' in argv:
        hits = find_date_formats()
    elif '--bare' in argv:
        hits = find_bare_template_text()
    elif '--js' in argv:
        hits = find_bare_js_text()
    else:
        hits = find_german()
    out = open(argv[argv.index('--out') + 1], 'w', encoding='utf-8') if '--out' in argv else sys.stdout
    for path, no, line in hits:
        print(f'{path}:{no}: {line[:150]}', file=out)
    print(f'{len(hits)} hits', file=out)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
