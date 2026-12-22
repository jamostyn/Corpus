"""Person names: one parsed form and one "could these be the same person" test.

A name is its family words plus its given parts (see names.given_parts).
Records whose family/given split differs ("van der Berg, Anna" from one
source, "Berg, Anna van der" or the single string "Anna van der Berg" from
another) still compare equal through their full word list.
"""
from __future__ import annotations

from dataclasses import dataclass

from .names import given_compatible, given_parts, is_initials_only, words


@dataclass(frozen=True)
class Name:
    family: tuple
    given: tuple

    @property
    def full(self) -> tuple:
        return self.given + self.family

    @property
    def initials_only(self) -> bool:
        return is_initials_only(list(self.given))

    @property
    def first(self) -> str:
        return self.given[0] if self.given else ""

    def completeness(self) -> tuple:
        """Sort key: more full given words first, then more parts."""
        return (sum(1 for g in self.given if len(g) > 1), len(self.given))


def parse(family, given) -> Name:
    return Name(tuple(words(family)), tuple(given_parts(given)))


def parse_single(full) -> list[str]:
    """Folded words of a one-string name ("Anna van der Berg")."""
    return words(full)


def fits_words(name: Name, other_words: list[str]) -> bool:
    """Does a one-string name (as words) fit `name`?

    The family words must appear together in it; what is left is the
    other's given name and must fit by initials.
    """
    fam = list(name.family)
    if not fam:
        return False
    n = len(fam)
    for i in range(len(other_words) - n + 1):
        if other_words[i:i + n] == fam:
            rest = other_words[:i] + other_words[i + n:]
            if given_compatible(list(name.given), rest):
                return True
    return False


def same_person_name(a: Name, b: Name) -> bool:
    """Could two parsed names be one person, by name alone?"""
    if not a.family or not b.family:
        return False
    if a.full == b.full:
        return True
    if a.family == b.family:
        return given_compatible(list(a.given), list(b.given))
    return fits_words(a, list(b.full)) and fits_words(b, list(a.full))


def strong_name_match(a: Name, b: Name) -> bool:
    """Same family and the same written-out first name ("John" = "John")."""
    return (a.family == b.family and len(a.first) > 1 and a.first == b.first
            and given_compatible(list(a.given), list(b.given)))
