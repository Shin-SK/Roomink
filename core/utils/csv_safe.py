"""Helpers for neutralizing CSV formula injection (Excel/Sheets DDE)."""

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value):
    """Prefix spreadsheet formula triggers on string cells with a single quote."""
    if value is None:
        return ""
    if isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def sanitize_csv_row(row):
    return [sanitize_csv_cell(cell) for cell in row]
