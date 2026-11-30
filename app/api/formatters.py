"""Formatting helpers for API route handlers.

Each function transforms a typed query result into the JSON-serializable dict
format expected by the frontend. All formatters return flat dicts with snake_case
keys. None values serialize to JSON null (no dash substitution).
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from app.formatting import format_date
from app.api.queries import (
    DeckDataResult,
    PlayerStatsResult,
    UserDeckArchiveResult,
    UserDeckResult,
)


def format_date_german(d: date | None) -> str:
    """Format a date as non-zero-padded "D.M.YYYY", or return "-" if None.

    Examples:
        date(2024, 3, 5) -> "5.3.2024"
        date(2024, 12, 25) -> "25.12.2024"
        None -> "-"
    """
    return format_date(d)


def format_player_stats(r: PlayerStatsResult) -> dict:
    """Format a PlayerStatsResult into the /api/data JSON structure.

    Returns a flat dict with snake_case keys. No list wrapping.
    """
    return {
        "name": r["name"],
        "games": r["games"],
        "early_sol_ring": r["early_sol_ring"],
        "sol_ring_pct": r["sol_ring_pct"],
        "wins": r["wins"],
        "winrate_pct": r["winrate_pct"],
        "first": r["first"],
        "first_pct": r["first_pct"],
        # None when <5 games have tracked removal; serializes to JSON null and
        # the player-stats table renders it as "-".
        "avg_removal_played": r["avg_removal_played"],
        "avg_removal_targeted": r["avg_removal_targeted"],
    }


def format_deck_data(r: DeckDataResult) -> dict:
    """Format a DeckDataResult into the /api/deck-data JSON structure.

    Returns a flat dict with snake_case keys. No list wrapping.
    None winrate is preserved as None (serializes to JSON null).
    """
    return {
        "deck_id": r.get("deck_id"),
        "deck_name": r["deck_name"],
        "player_name": r["player_name"],
        "commander": r["commander"],
        "color_identity": r["color_identity"],
        "games": r["games"],
        "wins": r["wins"],
        "winrate_pct": r["winrate_pct"],
        "avg_win_turns": r["avg_win_turns"],
        "win_turns_count": r["win_turns_count"],
        "decklist": r["decklist"],
        "elo": r["elo"],
        "color_imgs": r["color_imgs"],
        "tags": r["tags"],
    }


def format_user_deck(r: UserDeckResult) -> dict:
    """Format a UserDeckResult into the /api/userdecks/<spieler> JSON structure.

    Returns a flat dict with snake_case keys. No list wrapping.
    None winrate and None last_played are preserved as None (JSON null).
    last_played uses German date format (D.M.YYYY) when a date exists.
    """
    last_played_raw: str = format_date_german(r["last_played"])
    last_played: str | None = None if last_played_raw == "-" else last_played_raw

    return {
        "name": r["name"],
        "commander": r["commander"],
        "color_identity": r["color_identity"],
        "games": r["games"],
        "last_played": last_played,
        "wins": r["wins"],
        "winrate_pct": r["winrate_pct"],
        "decklist": r["decklist"],
        "color_imgs": r["color_imgs"],
        "tags": r["tags"],
        **_deck_card_fields(r, r.get("deck_id")),
    }


def _deck_card_fields(r: dict, deck_id) -> dict:
    """Extra fields the My Deck Stats cards need (shared by active + archive).

    Read with ``.get`` so callers that build partial result dicts (older code
    paths, tests) keep working; absent values come out as JSON null / 0.
    ``last_played_iso`` (YYYY-MM-DD) is for display and sorting; the legacy
    German-format ``last_played`` is kept unchanged for existing consumers.
    """
    lp = r.get("last_played")
    return {
        "id": deck_id,
        "image_uri": r.get("image_uri"),
        # Current deck Elo, rounded like the deck page; null while unrated.
        "elo": round(r["elo"]) if r.get("elo") is not None else None,
        "avg_win_turns": r.get("avg_win_turns"),
        "win_turns_count": r.get("win_turns_count") or 0,
        "last_played_iso": lp.isoformat() if lp is not None and hasattr(lp, "isoformat") else None,
    }


def format_user_deck_archive(r: UserDeckArchiveResult) -> dict:
    """Format a UserDeckArchiveResult into the /api/userdecks/archive/<spieler> JSON structure.

    Returns a flat dict with snake_case keys.
    """
    winrate: Optional[float] = float(r["winrate_pct"]) if r["winrate_pct"] is not None else None

    return {
        "id": r["id"],
        "name": r["name"],
        "commander": r["commander"],
        "color_imgs": r["color_imgs"],
        "games": r["games"],
        "wins": r["wins"],
        "winrate_pct": winrate,
        "decklist": r["decklist"],
        "tags": r.get("tags") or [],
        **_deck_card_fields(r, r["id"]),
    }
