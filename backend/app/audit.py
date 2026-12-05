"""Admin audit log: who did what to other people's content, in the admin_audit table and the log."""

import json
import logging

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.auth import User

log = logging.getLogger("app.audit")


def record(db: Connection, user: User, action: str, target: str, **details) -> None:
    """Saved in the same transaction as the action itself, so it is kept only if the action is."""
    db.execute(
        text(
            "INSERT INTO admin_audit (actor_sub, actor_name, action, target, details)"
            " VALUES (:sub, :name, :action, :target, CAST(:details AS jsonb))"
        ),
        {"sub": user.sub, "name": user.name, "action": action, "target": target,
         "details": json.dumps(details, default=str)},
    )
    log.info("%s by %s: %s", action, user.name, target)
