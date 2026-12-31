"""Plugin file validator — reads config/plugin_schema.yaml and checks operator-provided
pattern files before the scan engine loads them.

Usage (library)
---------------
    from config.plugin_validator import validate_plugin_file, PluginValidationResult

    result = validate_plugin_file("/path/to/my_patterns.yaml", plugin_type="regex_patterns")
    if not result.valid:
        for issue in result.issues:
            warnings.warn(issue, PluginValidationWarning)

Design constraints (ADR-0052)
------------------------------
- Zero third-party runtime dependencies (no jsonschema, no pydantic).
- ``config/plugin_schema.yaml`` is the single source of truth; this module reads it.
- Returns structured results so callers decide whether to warn or raise.
- All existing example files in the repo must pass validation.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

_SCHEMA_PATH = Path(__file__).parent / "plugin_schema.yaml"

_VALID_PLUGIN_TYPES = frozenset(
    (
        "regex_patterns",
        "ml_patterns",
        "dl_patterns",
        "unified_plugin_file",
        "compliance",
    )
)

# Field types understood by the lightweight validator.
_TYPE_CHECK: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "string_or_int": (str, int),
    "list": list,
}

# Top-level keys that a unified plugin file may have.
_UNIFIED_SECTION_KEYS = frozenset(("regex_patterns", "ml_patterns", "dl_patterns"))


def _is_unbounded_brace(body: str) -> bool:
    """Return True for a ``{m,}`` repetition body (no upper bound), e.g. ``2,``."""
    return body.endswith(",") and body[:-1].isdigit()


def _has_nested_quantifier(pattern: str) -> bool:
    """ReDoS guard (#829): return True when *pattern* nests an unbounded
    quantifier inside a group that is itself unbounded-quantified.

    This is the classic catastrophic-backtracking shape ("star height > 1",
    same criterion as the ``safe-regex`` linter): ``(a+)+``, ``(\\w*)*``,
    ``([a-z]+)*``, ``(x{2,})+``.

    The scanner walks the pattern character by character so that:

    - escaped metacharacters (``\\+``, ``\\(``, ``\\)``) are treated as
      literals — Brazilian phone patterns like ``(\\+55\\s?)?`` stay valid;
    - quantifier characters inside character classes (``[+*]``) are literals;
    - the bounded ``?`` quantifier never triggers the guard (0-or-1 repetition
      cannot blow up on its own);
    - unbounded content propagates to enclosing groups, so ``((a+)b)+`` is
      flagged like ``safe-regex`` would flag it (conservative by design).
    """
    i = 0
    n = len(pattern)
    in_class = False
    # One flag per currently-open group: "contains an unbounded quantifier".
    group_stack: list[bool] = []

    while i < n:
        ch = pattern[i]

        if ch == "\\":
            i += 2  # skip escaped char (literal, never a quantifier/group)
            continue

        if in_class:
            if ch == "]":
                in_class = False
            i += 1
            continue

        if ch == "[":
            in_class = True
            # "[]" and "[^]" treat the first ] as a literal member.
            if i + 1 < n and pattern[i + 1] == "]":
                i += 1
            elif i + 2 < n and pattern[i + 1] == "^" and pattern[i + 2] == "]":
                i += 2
            i += 1
            continue

        if ch == "(":
            group_stack.append(False)
            i += 1
            continue

        if ch == ")":
            had_unbounded = group_stack.pop() if group_stack else False
            j = i + 1
            if had_unbounded and j < n:
                nxt = pattern[j]
                if nxt in "*+":
                    return True
                if nxt == "{":
                    close = pattern.find("}", j)
                    if close != -1 and _is_unbounded_brace(pattern[j + 1 : close]):
                        return True
            if had_unbounded and group_stack:
                group_stack[-1] = True  # propagate to enclosing group
            i += 1
            continue

        if ch in "*+":
            if group_stack:
                group_stack = [True] * len(group_stack)
            i += 1
            continue

        if ch == "{":
            close = pattern.find("}", i)
            if close != -1:
                if _is_unbounded_brace(pattern[i + 1 : close]) and group_stack:
                    group_stack = [True] * len(group_stack)
                i = close + 1
                continue

        i += 1

    return False


class PluginValidationWarning(UserWarning):
    """Raised (via warnings.warn) when a plugin file contains items that do not
    conform to the canonical schema in config/plugin_schema.yaml.
    """


@dataclass(frozen=True)
class PluginValidationResult:
    """Result of a plugin file validation pass.

    ``valid`` is True only when no issues were found (not even warnings).
    ``issues`` is a list of human-readable strings describing each problem found.
    Items that fail validation are *skipped* by the loader; the scan continues.
    """

    valid: bool
    issues: list[str] = field(default_factory=list)


def _load_schema() -> dict[str, Any]:
    """Load the canonical plugin schema from config/plugin_schema.yaml.

    Returns an empty dict and emits a warning when the file is missing so
    downstream callers degrade gracefully.
    """
    if not _SCHEMA_PATH.exists():
        warnings.warn(
            f"Plugin schema file not found: {_SCHEMA_PATH}. Validation skipped.",
            PluginValidationWarning,
            stacklevel=3,
        )
        return {}
    with _SCHEMA_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def validate_plugin_file(
    path: str | None,
    plugin_type: str,
) -> PluginValidationResult:
    """Validate *path* against the canonical schema for *plugin_type*.

    Parameters
    ----------
    path:
        Filesystem path to the operator-provided YAML (or JSON) plugin file.
        Returns a passing result immediately when ``None`` or when the file
        does not exist (the loaders handle missing-file logic separately).
    plugin_type:
        One of ``regex_patterns``, ``ml_patterns``, ``dl_patterns``,
        ``unified_plugin_file``, or ``compliance``.  ``compliance`` validates
        legacy sample files that mix ``regex`` / ``terms`` with extra keys
        (e.g. ``recommendation_overrides``).

    Returns
    -------
    PluginValidationResult
        ``valid=True`` when every item in the file conforms to the schema.
    """
    if not path:
        return PluginValidationResult(valid=True)

    plugin_path = Path(path)
    if not plugin_path.exists():
        return PluginValidationResult(valid=True)

    if plugin_type not in _VALID_PLUGIN_TYPES:
        return PluginValidationResult(
            valid=False,
            issues=[
                f"Unknown plugin_type '{plugin_type}'. "
                f"Must be one of: {sorted(_VALID_PLUGIN_TYPES)}."
            ],
        )

    schema = _load_schema()
    if not schema:
        return PluginValidationResult(valid=True)

    try:
        raw_text = plugin_path.read_text(encoding="utf-8")
        if plugin_path.suffix.lower() in (".yaml", ".yml"):
            data = yaml.safe_load(raw_text)
        else:
            import json

            data = json.loads(raw_text)
    except Exception as exc:  # noqa: BLE001
        return PluginValidationResult(
            valid=False, issues=[f"Failed to parse plugin file: {exc}"]
        )

    if plugin_type == "unified_plugin_file":
        return _validate_unified(data, schema)

    if plugin_type == "compliance":
        return _validate_compliance(data, schema)

    return _validate_typed_list(data, plugin_type, schema)


def _validate_typed_list(
    data: Any,
    plugin_type: str,
    schema: dict[str, Any],
) -> PluginValidationResult:
    """Validate a flat list plugin file (regex_patterns, ml_patterns, or dl_patterns)."""
    type_schema = schema.get(plugin_type, {})
    item_fields: dict[str, Any] = type_schema.get("item_fields", {})

    # Accept top-level list or dict. Legacy compliance files use ``regex`` for regex
    # overrides and ``terms`` for ML terms in the *same* file; pick the list that matches
    # ``plugin_type`` (do not read ``terms`` when validating ``regex_patterns``).
    if isinstance(data, dict):
        if plugin_type == "regex_patterns":
            items = data.get(
                "patterns", data.get("regex", data.get("regex_patterns", []))
            )
        elif plugin_type in ("ml_patterns", "dl_patterns"):
            items = data.get("patterns", data.get("terms", data.get(plugin_type, [])))
        else:
            items = []
    elif isinstance(data, list):
        items = data
    else:
        return PluginValidationResult(
            valid=False,
            issues=[
                f"Plugin file root must be a list or mapping; got {type(data).__name__}."
            ],
        )

    if items is None:  # the key is present but empty
        items = []
    if not isinstance(items, list):
        return PluginValidationResult(
            valid=False,
            issues=[f"Pattern items must be a list; got {type(items).__name__}."],
        )

    issues: list[str] = []
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            issues.append(
                f"Item #{idx}: expected a mapping (dict), got {type(item).__name__}."
            )
            continue
        item_issues = _validate_item(item, idx, item_fields)
        issues.extend(item_issues)

    return PluginValidationResult(valid=len(issues) == 0, issues=issues)


def _validate_compliance(
    data: Any,
    schema: dict[str, Any],
) -> PluginValidationResult:
    """Validate a docs/compliance-samples file against regex + ML item schemas.

    Samples are operator-facing packs (not ``patterns_plugin_file``): they use
    ``regex`` / ``terms`` and extra top-level keys such as
    ``recommendation_overrides``. Unknown extra keys are ignored.
    """
    if isinstance(data, list):
        return _validate_typed_list(data, "regex_patterns", schema)
    if not isinstance(data, dict):
        return PluginValidationResult(
            valid=False,
            issues=[
                "Compliance sample root must be a mapping or list; "
                f"got {type(data).__name__}."
            ],
        )

    issues: list[str] = []
    regex_result = _validate_typed_list(data, "regex_patterns", schema)
    issues.extend(regex_result.issues)
    ml_result = _validate_typed_list(data, "ml_patterns", schema)
    issues.extend(ml_result.issues)
    if "dl_patterns" in data:
        dl_result = _validate_typed_list(
            {"dl_patterns": data["dl_patterns"]},
            "dl_patterns",
            schema,
        )
        issues.extend(dl_result.issues)

    return PluginValidationResult(valid=len(issues) == 0, issues=issues)


def _validate_unified(
    data: Any,
    schema: dict[str, Any],
) -> PluginValidationResult:
    """Validate a unified plugin file that may have multiple sections."""
    if not isinstance(data, dict):
        return PluginValidationResult(
            valid=False,
            issues=[
                f"Unified plugin file root must be a mapping; got {type(data).__name__}."
            ],
        )

    unknown_keys = set(data.keys()) - _UNIFIED_SECTION_KEYS
    issues: list[str] = []
    for k in sorted(unknown_keys):
        issues.append(
            f"Unknown top-level key '{k}' in unified plugin file. "
            f"Allowed keys: {sorted(_UNIFIED_SECTION_KEYS)}."
        )

    for section_key in _UNIFIED_SECTION_KEYS:
        if section_key not in data:
            continue
        section_data = data[section_key]
        if not isinstance(section_data, list):
            issues.append(
                f"Section '{section_key}' must be a list; got {type(section_data).__name__}."
            )
            continue
        type_schema = schema.get(section_key, {})
        item_fields: dict[str, Any] = type_schema.get("item_fields", {})
        for idx, item in enumerate(section_data):
            if not isinstance(item, dict):
                issues.append(
                    f"Section '{section_key}', item #{idx}: "
                    f"expected mapping, got {type(item).__name__}."
                )
                continue
            section_issues = _validate_item(item, idx, item_fields, prefix=section_key)
            issues.extend(section_issues)

    return PluginValidationResult(valid=len(issues) == 0, issues=issues)


def _validate_item(
    item: dict[str, Any],
    idx: int,
    item_fields: dict[str, Any],
    prefix: str = "",
) -> list[str]:
    """Validate a single item dict against field definitions from the schema."""
    issues: list[str] = []
    location = f"{'Section ' + prefix + ', i' if prefix else 'I'}tem #{idx}"

    for field_name, field_def in item_fields.items():
        required: bool = field_def.get("required", False)
        value = item.get(field_name)

        if value is None:
            if required:
                issues.append(f"{location}: missing required field '{field_name}'.")
            continue

        field_type = field_def.get("type", "string")
        expected_type = _TYPE_CHECK.get(field_type, str)
        if not isinstance(value, expected_type):
            issues.append(
                f"{location}, field '{field_name}': expected {field_type}, "
                f"got {type(value).__name__} (value={value!r})."
            )
            continue

        if field_type == "list" and field_def.get("item_type") == "string":
            for el_idx, el in enumerate(value):
                if not isinstance(el, str):
                    issues.append(
                        f"{location}, field '{field_name}[{el_idx}]': expected string, "
                        f"got {type(el).__name__} (value={el!r})."
                    )

        allowed: list[Any] | None = field_def.get("allowed_values")
        if allowed is not None and value not in allowed:
            issues.append(
                f"{location}, field '{field_name}': value {value!r} not in "
                f"allowed values {allowed}."
            )

        # ReDoS guard (#829): reject regex patterns with nested quantifiers.
        if (
            field_name == "pattern"
            and isinstance(value, str)
            and _has_nested_quantifier(value)
        ):
            issues.append(
                f"{location}, field 'pattern': potential ReDoS — nested quantifiers "
                f"detected in {value!r}. Simplify or use atomic grouping."
            )

    return issues


_VOLATILITY_CLASSES = frozenset(("HIGH", "MEDIUM", "LOW", "STATIC"))
_SECTION_ID_FIELDS: dict[str, str] = {
    "regex_patterns": "name",
    "ml_patterns": "text",
    "dl_patterns": "text",
}


def _plugin_path_entries_from_config(
    config: dict[str, Any],
) -> list[tuple[str, str | None]]:
    """Return deduplicated (path, default_section) pairs from a normalized config.

    ``default_section`` is ``None`` for unified ``patterns_plugin_file`` (sections
    are read from the file body). Legacy list-only ML/DL files use their loader key.
    """
    entries: list[tuple[str, str | None]] = []

    def _add(raw: Any, section: str | None) -> None:
        if isinstance(raw, str) and raw.strip():
            entries.append((raw.strip(), section))

    _add(config.get("patterns_plugin_file"), None)
    _add(config.get("regex_overrides_file"), "regex_patterns")
    for path in _as_path_list(config.get("regex_overrides_files")):
        _add(path, "regex_patterns")
    _add(config.get("ml_patterns_file"), "ml_patterns")
    for path in _as_path_list(config.get("ml_patterns_files")):
        _add(path, "ml_patterns")
    _add(config.get("dl_patterns_file"), "dl_patterns")

    # Same file under two spellings (relative vs absolute) is one entry, but the
    # same file under two default sections stays: a list-only legacy load and a
    # unified file read different shapes. First occurrence wins; the returned
    # path is the original string, not the resolved key (#1868).
    seen: set[tuple[str, str | None]] = set()
    ordered: list[tuple[str, str | None]] = []
    for path, section in entries:
        key = (_plugin_path_dedup_key(path), section)
        if key in seen:
            continue
        seen.add(key)
        ordered.append((path, section))
    return ordered


def _plugin_path_dedup_key(path: str) -> str:
    """Resolved path for dedup. A missing path still yields a stable string."""
    try:
        return str(Path(path).resolve(strict=False))
    except (OSError, ValueError):
        return path


def _as_path_list(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [
        str(entry).strip() for entry in raw if isinstance(entry, str) and entry.strip()
    ]


def _sections_from_plugin_data(
    data: Any,
    *,
    default_section: str | None = None,
) -> dict[str, list[Any]]:
    """Map plugin YAML root to section lists for volatility extraction."""
    if isinstance(data, dict) and any(k in data for k in _UNIFIED_SECTION_KEYS):
        out: dict[str, list[Any]] = {}
        for key in _UNIFIED_SECTION_KEYS:
            section = data.get(key)
            if isinstance(section, list):
                out[key] = section
        return out
    if isinstance(data, list):
        section = default_section or "regex_patterns"
        return {section: data}
    if isinstance(data, dict):
        for key in _UNIFIED_SECTION_KEYS:
            section_items = data.get(key)
            if isinstance(section_items, list):
                return {key: section_items}
        section = default_section or "regex_patterns"
        if section not in _SECTION_ID_FIELDS:
            section = "ml_patterns"
        for alias in ("terms", "patterns"):
            items = data.get(alias)
            if isinstance(items, list):
                return {section: items}
        regex_items = data.get("regex", [])
        if isinstance(regex_items, list):
            return {"regex_patterns": regex_items}
    return {}


def collect_plugin_volatility_metadata(
    config: dict[str, Any] | None,
) -> list[dict[str, str]] | None:
    """Collect volatility_class annotations from configured plugin files.

    Returns a list suitable for ``scan_manifest`` → ``plugin_metadata`` when at
    least one pattern item declares ``volatility_class``; otherwise ``None``.
    """
    if not isinstance(config, dict):
        return None

    from utils.file_encoding import read_text_with_encoding

    encoding = str(config.get("pattern_files_encoding") or "utf-8")
    entries: list[dict[str, str]] = []
    for path, default_section in _plugin_path_entries_from_config(config):
        plugin_path = Path(path)
        if not plugin_path.is_file():
            continue
        try:
            raw = read_text_with_encoding(
                str(plugin_path),
                encoding=encoding,
                errors="replace",
            )
            data = yaml.safe_load(raw)
        except (OSError, yaml.YAMLError):
            continue

        for section_key, items in _sections_from_plugin_data(
            data,
            default_section=default_section,
        ).items():
            id_field = _SECTION_ID_FIELDS[section_key]
            for item in items:
                if not isinstance(item, dict):
                    continue
                volatility = item.get("volatility_class")
                if volatility is None:
                    continue
                if volatility not in _VOLATILITY_CLASSES:
                    continue
                pattern_id = str(item.get(id_field) or "").strip()
                if not pattern_id:
                    continue
                entries.append(
                    {
                        "source_file": str(plugin_path),
                        "section": section_key,
                        "pattern_id": pattern_id,
                        "volatility_class": str(volatility),
                    }
                )

    return entries or None
