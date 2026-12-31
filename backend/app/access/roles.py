"""Who may read what. Every rule about roles starts here."""

import enum

PUBLIC = frozenset({"public"})
STAFF_ONLY = frozenset({"restricted"})


class Role(enum.StrEnum):
    PUBLIC = "public"
    PHARMACIST = "pharmacist"

    @property
    def access(self) -> frozenset[str]:
        """The access levels of the text this role may read. A new role starts with the least."""
        return PUBLIC | STAFF_ONLY if self is Role.PHARMACIST else PUBLIC
