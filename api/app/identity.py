"""Database-backed users, roles, tenants, and team service scopes."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from . import db

ROLES = {"viewer": 0, "operator": 1, "admin": 2}
DEFAULT_TENANT = "default"


@dataclass(frozen=True)
class Identity:
    email: str
    role: str
    teams: tuple[dict[str, Any], ...] = ()

    @property
    def restricted(self) -> bool:
        return self.role != "admin" and bool(self.teams)

    @property
    def services(self) -> list[str]:
        return sorted({service for team in self.teams for service in team["services"]})

    @property
    def tenant_scoped(self) -> bool:
        return self.role != "admin"

    @property
    def tenants(self) -> list[str]:
        return sorted({team["tenant_id"] for team in self.teams}) if self.teams else [DEFAULT_TENANT]

    def can(self, role: str) -> bool:
        return ROLES[self.role] >= ROLES[role]


def for_email(email: str) -> Identity:
    email = email.lower()
    user = db.row("SELECT email, role FROM users WHERE email = %s", (email,))
    if user is None:
        role = os.environ.get("TRACEMELT_OIDC_DEFAULT_ROLE", "viewer")
        if role not in ("viewer", "operator"):
            role = "viewer"
        db.execute("INSERT INTO users(email, role) VALUES (%s, %s) ON CONFLICT (email) DO NOTHING", (email, role))
        user = {"email": email, "role": role}
    teams = db.rows("""
        SELECT t.id, t.name, t.tenant_id, m.role FROM teams t
        JOIN team_members m ON m.team_id = t.id WHERE m.email = %s ORDER BY t.name
    """, (email,))
    for team in teams:
        team["services"] = [item["service"] for item in db.rows(
            "SELECT service FROM team_services WHERE team_id = %s ORDER BY service", (team["id"],))]
    return Identity(email=user["email"], role=user["role"], teams=tuple(teams))


def local_admin() -> Identity:
    return Identity(email="local-admin", role="admin")
