from app.models import AuditLog
from app import db
from flask_login import current_user


# Audit actions that must not create a deck event: a version is its own row with
# the card list, a reload is recorded by the loader as an 'import' event.
DECK_EVENT_SKIP_ACTIONS = frozenset({
    'deck_version', 'deck_reload', 'deck_add',
    # Recorded by the edit service itself (S6a), or the deck is gone with its events.
    'deck_create', 'deck_clone', 'deck_detach', 'deck_details', 'deck_delete',
})


# Card and board edits (S6b, S6c) record their own events with the data an undo needs.
DECK_EVENT_SKIP_PREFIXES = ('deck_card_', 'deck_cards_', 'deck_printing_', 'deck_board_',
                            'deck_undo', 'deck_redo', 'deck_restore_', 'deck_snapshot_')


def write_audit_log(
    action: str,
    entity_type: str,
    entity_id: str | int | None = None,
    details: str | None = None,
) -> None:
    """Write an entry to the audit_log table.

    Populates user_id and username from the currently authenticated user.
    The caller is responsible for committing the session (or this function
    participates in the caller's transaction).
    """
    entry = AuditLog(
        user_id=current_user.id,
        username=current_user.username,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id) if entity_id is not None else None,
        details=details,
    )
    db.session.add(entry)

    # Every audited change to a deck also goes into that deck's own history
    # (S5c). Versions and imports record their own, richer events.
    if (entity_type == 'Deck' and entity_id is not None
            and action not in DECK_EVENT_SKIP_ACTIONS
            and not action.startswith(DECK_EVENT_SKIP_PREFIXES)):
        from app.services.deck_history import record_event
        record_event(int(entity_id), action[:40], {'details': details})
