"""Allow a second ingress key only during a coordinated cutover."""

from secrets import compare_digest


def matches_ingress_key(supplied, current, pending):
    # Never let a pending key enable a disabled integration.
    if not current.strip() or not current.isascii() or not supplied or not supplied.isascii():
        return False
    matches = compare_digest(supplied, current)
    if pending.strip() and pending.isascii():
        matches |= compare_digest(supplied, pending)
    return matches
