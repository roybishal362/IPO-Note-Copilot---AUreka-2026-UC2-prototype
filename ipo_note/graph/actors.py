"""People and roles: who may answer which gate, and who may not sign off what they decided.

The engine never takes a name from a request body. The caller (the API after a login, a test, the command line) hands
over an `Actor` it has already authenticated; this module only says what that actor may do.
"""

from __future__ import annotations

from enum import Enum

from pydantic import Field, field_validator

from ipo_note.records import Frozen


class Role(str, Enum):
    OPERATOR = "operator"  # starts runs and uploads the pack
    REVIEWER = "reviewer"  # gates G0 and G1
    PREPARER = "preparer"  # G1, and submits at G2
    CHECKER = "checker"  # G2: checks what the preparer submitted
    APPROVER = "approver"  # G2: approves or returns
    AUDITOR = "auditor"  # reads everything, changes nothing


class Step(str, Enum):
    """One thing a person can do to a run."""

    START = "start"
    G0 = "g0"
    G1 = "g1"
    SUBMIT = "g2.submit"
    CHECK = "g2.check"
    APPROVE = "g2.approve"


ALLOWED: dict[Step, frozenset[Role]] = {
    Step.START: frozenset({Role.OPERATOR, Role.PREPARER, Role.REVIEWER}),
    Step.G0: frozenset({Role.REVIEWER}),
    Step.G1: frozenset({Role.REVIEWER, Role.PREPARER}),
    Step.SUBMIT: frozenset({Role.PREPARER}),
    Step.CHECK: frozenset({Role.CHECKER}),
    Step.APPROVE: frozenset({Role.APPROVER}),
}


class Actor(Frozen):
    """A signed-in person. `user_id` is what every record and every audit entry carries; the name is for screens."""

    user_id: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{1,63}$")
    name: str = Field(min_length=2, max_length=100)
    roles: tuple[Role, ...] = Field(min_length=1)

    @field_validator("user_id", mode="before")
    @classmethod
    def _normal(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("name")
    @classmethod
    def _one_line(cls, value: str) -> str:
        if any(ch in value for ch in "\r\n\t"):
            raise ValueError("a name is one line of text")
        return value.strip()

    @field_validator("roles")
    @classmethod
    def _sorted(cls, value: tuple[Role, ...]) -> tuple[Role, ...]:
        return tuple(sorted(set(value), key=lambda r: r.value))

    def has(self, role: Role) -> bool:
        return role in self.roles

    def may(self, step: Step) -> bool:
        return any(role in ALLOWED[step] for role in self.roles)

    @property
    def role_label(self) -> str:
        return ", ".join(r.value for r in self.roles)


def role_names(step: Step) -> tuple[str, ...]:
    return tuple(sorted(r.value for r in ALLOWED[step]))
