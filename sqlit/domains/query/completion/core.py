"""Core SQL completion utilities.

Shared logic for fuzzy matching, table extraction, keywords, and helper functions.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from typing import NamedTuple

from .keywords import SQL_FUNCTIONS, SQL_KEYWORDS, SQL_OPERATORS  # noqa: F401


class SuggestionType(Enum):
    """Types of SQL completion suggestions."""

    TABLE = auto()
    COLUMN = auto()
    KEYWORD = auto()
    FUNCTION = auto()
    SCHEMA = auto()
    DATABASE = auto()
    PROCEDURE = auto()
    PARAMETER = auto()
    ALIAS_COLUMN = auto()  # Column for a specific table/alias
    OPERATOR = auto()  # Comparison operators (=, <, >, etc.)


class Suggestion(NamedTuple):
    """A completion suggestion with type and optional scope."""

    type: SuggestionType
    table_scope: str | None = None  # For ALIAS_COLUMN, which table


@dataclass
class TableRef:
    """A table reference with optional alias."""

    name: str
    alias: str | None = None
    schema: str | None = None
    database: str | None = None

    @property
    def lookup_key(self) -> str:
        """Key for this table in the column and metadata maps.

        Database-qualified references use the full path, so same-named tables
        in different databases stay distinct.
        """
        if self.database:
            return f"{self.database}.{self.schema}.{self.name}".lower()
        return self.name.lower()


# Reserved words that cannot be aliases
RESERVED_WORDS = {
    "select",
    "from",
    "where",
    "join",
    "inner",
    "outer",
    "left",
    "right",
    "cross",
    "full",
    "on",
    "and",
    "or",
    "not",
    "in",
    "as",
    "order",
    "by",
    "group",
    "having",
    "union",
    "intersect",
    "except",
    "limit",
    "offset",
    "insert",
    "into",
    "values",
    "update",
    "set",
    "delete",
    "create",
    "alter",
    "drop",
    "table",
    "index",
    "view",
    "case",
    "when",
    "then",
    "else",
    "end",
    "null",
    "is",
    "like",
    "between",
    "exists",
    "distinct",
    "all",
    "top",
    "with",
    "asc",
    "desc",
    "natural",
    "using",
}


def get_all_keywords() -> list[str]:
    """Get all SQL keywords as a flat list."""
    keywords = []
    for category in SQL_KEYWORDS.values():
        keywords.extend(category)
    return list(set(keywords))


def get_all_functions() -> list[str]:
    """Get all SQL functions as a flat list."""
    functions = []
    for category in SQL_FUNCTIONS.values():
        functions.extend(category)
    return sorted(set(functions))


def fuzzy_match(text: str, candidates: list[str], max_results: int = 50) -> list[str]:
    """Fuzzy match text against candidates.

    Matches if all characters in text appear in candidate in order.
    E.g., 'djmi' matches 'django_migrations'

    Args:
        text: The text to match
        candidates: List of candidate strings
        max_results: Maximum number of results to return

    Returns:
        List of matching candidates, sorted by match quality
    """
    if not text:
        return candidates[:max_results]

    text_lower = text.lower()
    results: list[tuple[int, int, str]] = []

    for candidate in candidates:
        c_lower = candidate.lower()

        # First check prefix match (higher priority)
        if c_lower.startswith(text_lower):
            # Score: 0 for exact prefix, length for sorting
            results.append((0, len(candidate), candidate))
            continue

        # Fuzzy match: all chars must appear in order
        idx = 0
        matched = True
        first_match_pos = -1

        for char in text_lower:
            idx = c_lower.find(char, idx)
            if idx == -1:
                matched = False
                break
            if first_match_pos == -1:
                first_match_pos = idx
            idx += 1

        if matched:
            # Score: 1 for fuzzy, then by first match position, then length
            results.append((1, first_match_pos * 100 + len(candidate), candidate))

    # Sort by score tuple and return candidates
    results.sort(key=lambda x: (x[0], x[1]))
    return [r[2] for r in results[:max_results]]


def split_identifier_parts(identifier: str) -> list[str]:
    """Split a possibly quoted qualified identifier into unquoted parts."""
    parts: list[str] = []
    current: list[str] = []
    quote: str | None = None
    bracketed = False

    for char in identifier:
        if bracketed:
            if char == "]":
                bracketed = False
            else:
                current.append(char)
            continue

        if quote:
            if char == quote:
                quote = None
            else:
                current.append(char)
            continue

        if char == "[":
            bracketed = True
            continue
        if char in {'"', "`"}:
            quote = char
            continue
        if char == ".":
            part = "".join(current).strip()
            if part:
                parts.append(part)
            current = []
            continue

        current.append(char)

    part = "".join(current).strip()
    if part:
        parts.append(part)
    return parts


def get_identifier_namespaces(identifiers: list[str]) -> list[str]:
    """Return first qualifier parts from schema/database-qualified names."""
    namespaces: list[str] = []
    seen: set[str] = set()
    for identifier in identifiers:
        parts = split_identifier_parts(identifier)
        if len(parts) < 2:
            continue
        namespace = parts[0]
        key = namespace.lower()
        if key not in seen:
            seen.add(key)
            namespaces.append(namespace)
    return namespaces


def get_names_for_namespace(namespace: str, identifiers: list[str]) -> list[str]:
    """Return final identifier parts that belong to the requested namespace."""
    namespace_lower = namespace.lower()
    names: list[str] = []
    seen: set[str] = set()

    for identifier in identifiers:
        parts = split_identifier_parts(identifier)
        if len(parts) < 2 or parts[0].lower() != namespace_lower:
            continue
        name = parts[-1]
        key = name.lower()
        if key not in seen:
            seen.add(key)
            names.append(name)

    return names


_IDENTIFIER = r'(?:"[^"]+"|`[^`]+`|\[[^\]]+\]|\w+)'
# Up to database.schema.table, followed by an optional alias
TABLE_REF_PATTERN = rf"({_IDENTIFIER}(?:\.{_IDENTIFIER}){{0,2}})(?:\s+(?:AS\s+)?(\w+))?"


def build_table_ref(identifier: str, alias: str | None) -> TableRef | None:
    """Build a TableRef from a possibly qualified identifier."""
    parts = split_identifier_parts(identifier)
    if not parts:
        return None
    if alias and alias.lower() in RESERVED_WORDS:
        alias = None
    return TableRef(
        name=parts[-1],
        alias=alias,
        schema=parts[-2] if len(parts) > 1 else None,
        database=parts[-3] if len(parts) > 2 else None,
    )


def get_table_path_qualifiers(before_cursor: str) -> list[str]:
    """Return the qualifiers already typed before the cursor in a table position.

    ``FROM db.schema.ta`` gives ``["db", "schema"]``; an unqualified name gives ``[]``.
    """
    match = re.search(
        r"\b(?:FROM|JOIN|APPLY)\s+((?:(?:\[[^\]]+\]|\w+)\.){1,2})\[?\w*$",
        before_cursor,
        re.IGNORECASE,
    )
    return split_identifier_parts(match.group(1)) if match else []


def extract_leading_qualifiers(sql: str) -> list[str]:
    """Return the first qualifier of each qualified table name, complete or not.

    The dot is required, so a name still being typed is never returned.
    """
    pattern = rf"\b(?:FROM|JOIN|UPDATE|INTO)\s+({_IDENTIFIER})\."
    return [part for match in re.finditer(pattern, sql, re.IGNORECASE) for part in split_identifier_parts(match.group(1))]


def get_names_in_database(
    qualifiers: list[str],
    databases: Mapping[str, Sequence[tuple[str, str]]],
) -> list[str] | None:
    """Return what can follow ``database.`` or ``database.schema.``.

    Returns None when the first qualifier is not a known database.
    """
    wanted = qualifiers[0].lower()
    objects = next((objs for name, objs in databases.items() if name.lower() == wanted), None)
    if objects is None:
        return None
    if len(qualifiers) == 1:
        schemas = list(dict.fromkeys(schema for schema, _ in objects if schema))
        return schemas or [name for _, name in objects]
    return [name for schema, name in objects if schema.lower() == qualifiers[1].lower()]


def extract_table_refs(sql: str) -> list[TableRef]:
    """Extract table references and aliases from SQL.

    Handles patterns like:
    - FROM users
    - FROM users u
    - FROM users AS u
    - JOIN orders o ON ...
    - FROM schema.users u
    - FROM database.schema.users u
    - FROM "quoted_table" (PostgreSQL)
    - FROM [bracketed_table] (SQL Server)
    - FROM `backtick_table` (MySQL)
    - UPDATE users u SET ...
    - DELETE FROM users u WHERE ...

    Args:
        sql: The SQL text to parse

    Returns:
        List of TableRef objects with name, alias, and optional schema and database
    """

    patterns = (
        r"(?:FROM|JOIN)\s+" + TABLE_REF_PATTERN,
        r"\bUPDATE\s+" + TABLE_REF_PATTERN + r"(?=\s+SET\b)",
    )
    refs = [
        build_table_ref(match.group(1), match.group(2))
        for pattern in patterns
        for match in re.finditer(pattern, sql, re.IGNORECASE)
    ]
    return [ref for ref in refs if ref is not None]


def extract_cte_names(sql: str) -> list[str]:
    """Extract CTE (Common Table Expression) names from WITH clause.

    Args:
        sql: The SQL text to parse

    Returns:
        List of CTE names
    """
    ctes: list[str] = []

    pattern = r"\bWITH\s+(.+?)(?=\s+SELECT\b)"

    match = re.search(pattern, sql, re.IGNORECASE | re.DOTALL)
    if match:
        with_clause = match.group(1)
        cte_pattern = r"(\w+)\s+AS\s*\("
        for cte_match in re.finditer(cte_pattern, with_clause, re.IGNORECASE):
            ctes.append(cte_match.group(1))

    return ctes


def is_inside_string(sql: str) -> bool:
    """Check if the cursor position is inside an unclosed string literal.

    Args:
        sql: The SQL text up to cursor position

    Returns:
        True if inside a string literal, False otherwise
    """
    in_single_quote = False
    in_double_quote = False
    i = 0

    while i < len(sql):
        char = sql[i]

        if char == "'" and not in_double_quote:
            if i + 1 < len(sql) and sql[i + 1] == "'":
                i += 2
                continue
            in_single_quote = not in_single_quote
        elif char == '"' and not in_single_quote:
            if i + 1 < len(sql) and sql[i + 1] == '"':
                i += 2
                continue
            in_double_quote = not in_double_quote

        i += 1

    return in_single_quote or in_double_quote


def get_last_token_info(sql: str) -> tuple[str | None, str | None]:
    """Get the last meaningful token and its type using sqlparse.

    Args:
        sql: The SQL text to analyze

    Returns:
        Tuple of (token_value, token_type_string)
    """
    try:
        import sqlparse

        parsed = sqlparse.parse(sql)
        if not parsed:
            return None, None

        tokens = [t for t in parsed[0].flatten() if not t.is_whitespace]
        if not tokens:
            return None, None

        last = tokens[-1]
        ttype = str(last.ttype) if last.ttype else None
        return last.value, ttype
    except Exception:
        return None, None


def remove_string_literals(sql: str) -> str:
    """Remove string literals from SQL to avoid false matches."""
    result = re.sub(r"'[^']*'", "''", sql)
    result = re.sub(r'"[^"]*"', '""', result)
    return result


def remove_comments(sql: str) -> str:
    """Remove SQL comments."""
    result = re.sub(r"--[^\n]*", "", sql)
    result = re.sub(r"/\*.*?\*/", "", result, flags=re.DOTALL)
    return result


def find_context_keyword(sql: str) -> str:
    """Find the SQL keyword that provides context for completion.

    This looks for the keyword BEFORE the current partial word being typed.
    """
    original_sql = sql
    sql = sql.rstrip()

    if sql.endswith(","):
        return ","

    ends_with_space = len(original_sql) > len(sql) or (sql and sql[-1] in ",()")

    tokens = re.findall(r"\w+|,", sql)

    if not tokens:
        return ""

    if ends_with_space or len(tokens) == 1:
        return str(tokens[-1]).lower()
    if len(tokens) >= 2:
        return str(tokens[-2]).lower()
    return str(tokens[-1]).lower()


def find_last_keyword(sql: str) -> str:
    """Find the last significant SQL keyword or punctuation."""
    sql = sql.rstrip()

    if sql.endswith(","):
        return ","

    match = re.search(r"(\w+|\,)\s*$", sql)
    if match:
        word = match.group(1).lower()
        return word

    return ""


def find_current_clause(sql: str) -> str:
    """Determine which clause the cursor is in.

    Looks for the most recent main SQL clause keyword.
    """
    sql_upper = sql.upper()

    clauses = ["SELECT", "FROM", "WHERE", "GROUP BY", "HAVING", "ORDER BY", "ON", "SET"]
    join_pattern = r"\b(INNER\s+JOIN|LEFT\s+JOIN|RIGHT\s+JOIN|FULL\s+JOIN|CROSS\s+JOIN|JOIN)\b"

    last_clause = ""
    last_pos = -1

    for clause in clauses:
        pattern = r"\b" + clause + r"\b"
        for match in re.finditer(pattern, sql_upper):
            if match.start() > last_pos:
                last_pos = match.start()
                last_clause = clause.split()[0].lower()

    for match in re.finditer(join_pattern, sql_upper):
        if match.start() > last_pos:
            last_pos = match.start()
            last_clause = "join"

    return last_clause


def get_current_word(sql: str, cursor_pos: int) -> str:
    """Get the word currently being typed at cursor position."""
    before_cursor = sql[:cursor_pos]

    if "." in before_cursor:
        dot_match = re.search(r"\.(\w*)$", before_cursor)
        if dot_match:
            return dot_match.group(1)

    match = re.search(r"(\w*)$", before_cursor)
    if match:
        return match.group(1)
    return ""


def build_alias_map(refs: list[TableRef], known_tables: list[str]) -> dict[str, str]:
    """Build a map of alias -> table name.

    Only includes aliases for tables that exist in known_tables.
    """
    known_lower = {t.lower() for t in known_tables}

    def strip_identifier(value: str) -> str:
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"`", '"'}:
            return value[1:-1]
        if value.startswith("[") and value.endswith("]") and len(value) >= 2:
            return value[1:-1]
        return value

    # Add unqualified table names for qualified entries (db.schema.table, schema.table, etc.).
    for table in known_tables:
        parts = [strip_identifier(part) for part in table.split(".")]
        # Take the last non-empty component as the unqualified table name.
        for part in reversed(parts):
            if part:
                known_lower.add(part.lower())
                break
    alias_map: dict[str, str] = {}

    for ref in refs:
        if ref.database:
            alias_map[(ref.alias or ref.name).lower()] = ref.lookup_key
        elif ref.alias and ref.name.lower() in known_lower:
            alias_map[ref.alias.lower()] = ref.name

    return alias_map
