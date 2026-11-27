"""Read-only counts about the card data (spec S1, Requirement 12).

Used by the run report at the end of the card import and by
scripts/verify_card_data.py. Every function here only runs SELECT statements.
"""
from __future__ import annotations

S = 'magic_stats_owner'


def _one(cur, sql: str, params=None):
    cur.execute(sql, params)
    row = cur.fetchone()
    return row[0] if row else None


def collect_counts(cur) -> dict:
    """Counts that describe the state of the card tables."""
    c = {}
    c['cards_total'] = _one(cur, f"SELECT count(*) FROM {S}.cards")
    c['distinct_oracles'] = _one(cur, f"SELECT count(DISTINCT oracle_id) FROM {S}.cards")
    c['first_print_rows'] = _one(cur, f"SELECT count(*) FROM {S}.cards WHERE first_print")
    c['first_print_null'] = _one(cur, f"SELECT count(*) FROM {S}.cards WHERE first_print IS NULL")
    c['oracles_without_first_print'] = _one(cur, f"""
        SELECT count(*) FROM (SELECT oracle_id FROM {S}.cards GROUP BY oracle_id
                              HAVING NOT bool_or(coalesce(first_print, false))) x""")
    c['oracles_with_several_first_prints'] = _one(cur, f"""
        SELECT count(*) FROM (SELECT oracle_id FROM {S}.cards WHERE first_print
                              GROUP BY oracle_id HAVING count(*) > 1) x""")
    c['non_english_printings'] = _one(cur, f"SELECT count(*) FROM {S}.cards WHERE lang IS NOT NULL AND lang <> 'en'")
    cur.execute(f"""SELECT lang, count(*) FROM {S}.cards WHERE lang IS NOT NULL AND lang <> 'en'
                    GROUP BY lang ORDER BY count(*) DESC""")
    c['non_english_by_lang'] = cur.fetchall()
    for col in ('collector_number', 'lang', 'set_type', 'frame', 'border_color', 'edhrec_rank',
                'is_universes_beyond', 'reprint'):
        c[f'null_{col}'] = _one(cur, f"SELECT count(*) FROM {S}.cards WHERE {col} IS NULL")
    c['creatures_without_power'] = _one(cur, f"""
        SELECT count(*) FROM {S}.cards WHERE type_line LIKE '%%Creature%%'
          AND layout NOT IN ('transform','modal_dfc','double_faced_token','reversible_card','meld','flip')
          AND power IS NULL""")
    c['ub_printings'] = _one(cur, f"SELECT count(*) FROM {S}.cards WHERE is_universes_beyond")
    c['token_rows'] = _one(cur, f"SELECT count(*) FROM {S}.cards WHERE layout IN ('token','double_faced_token')")
    c['emblem_rows'] = _one(cur, f"SELECT count(*) FROM {S}.cards WHERE layout = 'emblem'")
    c['tokens_without_identity'] = _one(cur, f"""
        SELECT count(*) FROM {S}.cards WHERE layout IN ('token','double_faced_token','emblem')
          AND token_identity IS NULL""")
    c['distinct_token_identities'] = _one(cur, f"SELECT count(DISTINCT token_identity) FROM {S}.cards")
    c['token_links_total'] = _one(cur, f"SELECT count(*) FROM {S}.card_token_links")
    c['token_links_resolved_by_id'] = _one(cur, f"""
        SELECT count(*) FROM {S}.card_token_links WHERE resolved_token_card_id = token_card_id""")
    c['token_links_resolved_by_name'] = _one(cur, f"""
        SELECT count(*) FROM {S}.card_token_links
        WHERE resolved_token_card_id IS NOT NULL AND resolved_token_card_id <> token_card_id""")
    c['token_links_unresolved'] = _one(cur, f"""
        SELECT count(*) FROM {S}.card_token_links WHERE resolved_token_card_id IS NULL""")
    cur.execute(f"""SELECT token_name, token_type_line, count(*) FROM {S}.card_token_links
                    WHERE resolved_token_card_id IS NULL
                    GROUP BY 1, 2 ORDER BY count(*) DESC, 1 LIMIT 20""")
    c['token_links_unresolved_examples'] = cur.fetchall()
    c['sets_loaded'] = _one(cur, f"SELECT count(*) FROM {S}.sets")
    c['printings_with_unknown_set'] = _one(cur, f"""
        SELECT count(*) FROM {S}.cards c WHERE NOT EXISTS (SELECT 1 FROM {S}.sets s WHERE s.code = c.set_code)""")
    cur.execute(f"""SELECT DISTINCT c.set_code FROM {S}.cards c
                    WHERE NOT EXISTS (SELECT 1 FROM {S}.sets s WHERE s.code = c.set_code)
                    ORDER BY 1 LIMIT 20""")
    c['unknown_set_examples'] = [r[0] for r in cur.fetchall()]
    c['etched_without_eur_etched'] = _one(cur, f"""
        SELECT count(*) FROM {S}.cards WHERE has_etched AND price_eur_etched IS NULL""")
    c['promo_type_rows'] = _one(cur, f"SELECT count(*) FROM {S}.card_promo_types")
    c['frame_effect_rows'] = _one(cur, f"SELECT count(*) FROM {S}.card_frame_effects")
    c['produced_mana_rows'] = _one(cur, f"SELECT count(*) FROM {S}.card_produced_mana")
    c['deck_lines_without_card'] = _one(cur, f"SELECT count(*) FROM {S}.deck_component WHERE card_id IS NULL")
    c['deck_lines_with_missing_card'] = _one(cur, f"""
        SELECT count(*) FROM {S}.deck_component d WHERE d.card_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM {S}.cards c WHERE c.id = d.card_id)""")
    c['collection_entries_without_card'] = _one(cur, f"SELECT count(*) FROM {S}.player_collection WHERE card_id IS NULL")
    return c


def referenced_printings(cur) -> dict[str, str]:
    """{card_id: oracle_id} for every printing used by a deck line or collection entry."""
    cur.execute(f"""
        SELECT c.id, c.oracle_id FROM {S}.cards c
        WHERE c.id IN (SELECT card_id FROM {S}.deck_component WHERE card_id IS NOT NULL
                       UNION
                       SELECT card_id FROM {S}.player_collection WHERE card_id IS NOT NULL)""")
    return dict(cur.fetchall())


def usage_of(cur, card_ids: list[str]) -> list[tuple]:
    """(card_id, name, deck lines, collection entries) for the given printings."""
    if not card_ids:
        return []
    cur.execute(f"""
        SELECT c.id, c.name,
               (SELECT count(*) FROM {S}.deck_component d WHERE d.card_id = c.id),
               (SELECT count(*) FROM {S}.player_collection p WHERE p.card_id = c.id)
        FROM {S}.cards c WHERE c.id = ANY(%s) ORDER BY c.name""", (list(card_ids),))
    return cur.fetchall()


def format_counts(c: dict) -> list[str]:
    """Human-readable lines, one value per line, stable order for comparing runs."""
    lines = [
        f"cards stored (total)                 {c['cards_total']}",
        f"distinct oracle ids                  {c['distinct_oracles']}",
        f"first_print rows                     {c['first_print_rows']}   (should equal distinct oracle ids)",
        f"  oracles without a first print      {c['oracles_without_first_print']}",
        f"  oracles with several first prints  {c['oracles_with_several_first_prints']}",
        f"  rows with first_print NULL         {c['first_print_null']}",
        f"non-English printings (pass 2)       {c['non_english_printings']}",
    ]
    if c['non_english_by_lang']:
        lines.append("  by language                        " +
                     ", ".join(f"{lang} {n}" for lang, n in c['non_english_by_lang']))
    lines += [
        "NULL counts:",
        f"  collector_number {c['null_collector_number']}, lang {c['null_lang']}, set_type {c['null_set_type']}, "
        f"frame {c['null_frame']}, border_color {c['null_border_color']}, edhrec_rank {c['null_edhrec_rank']}, "
        f"is_universes_beyond {c['null_is_universes_beyond']}, reprint {c['null_reprint']}",
        f"  single-faced creatures without power {c['creatures_without_power']}",
        f"UB printings                         {c['ub_printings']}",
        f"token rows / emblem rows             {c['token_rows']} / {c['emblem_rows']}",
        f"  tokens/emblems without identity    {c['tokens_without_identity']}",
        f"  distinct token identities          {c['distinct_token_identities']}",
        f"token links total                    {c['token_links_total']}",
        f"  resolved by id                     {c['token_links_resolved_by_id']}",
        f"  resolved by name and type line     {c['token_links_resolved_by_name']}",
        f"  unresolved                         {c['token_links_unresolved']}",
    ]
    for name, type_line, n in c['token_links_unresolved_examples']:
        lines.append(f"    unresolved: {name} ({type_line}) x{n}")
    lines += [
        f"sets loaded                          {c['sets_loaded']}",
        f"printings whose set is not in sets   {c['printings_with_unknown_set']}"
        + (f"   e.g. {', '.join(c['unknown_set_examples'])}" if c['unknown_set_examples'] else ''),
        f"etched printings without eur_etched  {c['etched_without_eur_etched']}",
        f"child rows: promo types {c['promo_type_rows']}, frame effects {c['frame_effect_rows']}, "
        f"produced mana {c['produced_mana_rows']}",
        f"deck lines without card / with a card id not in cards   "
        f"{c['deck_lines_without_card']} / {c['deck_lines_with_missing_card']}",
        f"collection entries without card      {c['collection_entries_without_card']}",
    ]
    return lines
