"""Loading ``tidydir.toml`` configuration files."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .rules import Rule, RuleError, parse_globs

CONFIG_FILENAME = "tidydir.toml"
CONFLICT_POLICIES = ("rename", "skip")

DEFAULT_CONFIG = """\
# tidydir configuration
# Rules are checked top to bottom and the first match wins.
# Files that match no rule stay where they are.
#
# Conditions (all optional, every one given must match):
#   extensions = ["jpg", "png"]   glob = "invoice*"   regex = "\\\\d{4}"
#   min_size = "10MB"   max_size = "1GB"   older_than = "30d"   newer_than = "12h"
#   exclude = ["*.tmp"]   (skip these names for this rule only)
# Destination placeholders: {ext} {year} {month} {day} {rule}

[settings]
include_hidden = false   # also sort files whose name starts with "."
on_conflict = "rename"   # "rename" -> "photo (1).jpg", or "skip"
# Never move these, whatever the rules say (unfinished downloads, temp files):
exclude = ["*.part", "*.crdownload", "*.download", "*.tmp", "~$*"]

[[rule]]
name = "Images"
extensions = ["jpg", "jpeg", "png", "gif", "webp", "heic", "svg", "bmp"]
destination = "Images/{year}"

[[rule]]
name = "Documents"
extensions = ["pdf", "doc", "docx", "odt", "txt", "md", "rtf", "xls", "xlsx", "csv", "ppt", "pptx"]
destination = "Documents/{ext}"

[[rule]]
name = "Audio"
extensions = ["mp3", "wav", "flac", "ogg", "m4a"]
destination = "Audio"

[[rule]]
name = "Video"
extensions = ["mp4", "mkv", "mov", "avi", "webm"]
destination = "Video"

[[rule]]
name = "Archives"
extensions = ["zip", "rar", "7z", "tar", "gz", "bz2", "xz"]
destination = "Archives"

[[rule]]
name = "Installers"
extensions = ["exe", "msi", "dmg", "pkg", "deb", "rpm", "appimage"]
destination = "Installers"
"""


class ConfigError(ValueError):
    """Raised when a configuration file cannot be used."""


@dataclass(frozen=True)
class Settings:
    include_hidden: bool = False
    on_conflict: str = "rename"
    exclude: tuple[str, ...] = ()


@dataclass(frozen=True)
class Config:
    rules: tuple[Rule, ...]
    settings: Settings = field(default_factory=Settings)
    source: Path | None = None  # None means the built-in defaults


def _location(text: str, where: str, key: str, *, setting: bool = False, rule: int = 0) -> str:
    """Find a setting or table in already valid TOML, only on the error path.

    tomllib doesn't retain positions. Read one complete statement at a time
    so a header inside a multiline value can't count as another rule.
    """
    start = 1
    statement = ""
    table = None
    for number, line in enumerate(text.split("\n"), 1):
        statement += line + "\n"
        try:
            item = tomllib.loads(statement)
        except tomllib.TOMLDecodeError:
            continue  # More lines needed to finish this value.
        header = statement.lstrip().startswith("[")
        if header:
            table = next(iter(item))
        if setting:
            settings = item.get("settings") if header or table is None else None
            found = (isinstance(settings, dict) and key in settings) or (
                not header and table == "settings" and key in item
            )
        elif rule and statement.lstrip().startswith("[[") and key in item:
            rule -= 1
            found = rule == 0
        else:
            found = (header or table is None) and key in item
        if found:
            return f"{where}:{start}"
        statement = ""
        start = number + 1
    return where


def parse_config(text: str, source: Path | None = None) -> Config:
    where = str(source) if source else "built-in config"
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{where}: {exc}") from exc

    unknown = set(data) - {"settings", "rule"}
    if unknown:
        at = _location(text, where, min(unknown))
        raise ConfigError(f"{at}: unknown section(s) {', '.join(sorted(unknown))}")

    raw_settings = data.get("settings", {})
    if not isinstance(raw_settings, dict):
        at = _location(text, where, "settings")
        raise ConfigError(f"{at}: [settings] must be a table")
    unknown = set(raw_settings) - {"include_hidden", "on_conflict", "exclude"}
    if unknown:
        at = _location(text, where, min(unknown), setting=True)
        raise ConfigError(f"{at}: unknown setting(s) {', '.join(sorted(unknown))}")
    include_hidden = raw_settings.get("include_hidden", False)
    if not isinstance(include_hidden, bool):
        at = _location(text, where, "include_hidden", setting=True)
        raise ConfigError(f"{at}: include_hidden must be true or false")
    on_conflict = raw_settings.get("on_conflict", "rename")
    if on_conflict not in CONFLICT_POLICIES:
        at = _location(text, where, "on_conflict", setting=True)
        raise ConfigError(f"{at}: on_conflict must be one of {', '.join(CONFLICT_POLICIES)}")

    try:
        exclude = parse_globs(raw_settings["exclude"]) if "exclude" in raw_settings else ()
    except RuleError as exc:
        at = _location(text, where, "exclude", setting=True)
        raise ConfigError(f"{at}: [settings] {exc}") from exc

    raw_rules = data.get("rule", [])
    if not isinstance(raw_rules, list):
        at = _location(text, where, "rule")
        raise ConfigError(f"{at}: rules must be written as [[rule]] tables")
    if not raw_rules:
        raise ConfigError(f"{where}: no rules defined (add a [[rule]] table)")
    rules = []
    for i, raw in enumerate(raw_rules, 1):
        try:
            rules.append(Rule.from_dict(raw, i))
        except RuleError as exc:
            at = _location(text, where, "rule", rule=i)
            raise ConfigError(f"{at}: {exc}") from exc

    return Config(tuple(rules), Settings(include_hidden, on_conflict, exclude), source)


def load_config(path: Path) -> Config:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from exc
    return parse_config(text, path)


def find_config(directory: Path, explicit: Path | None = None) -> Config:
    """Use ``explicit`` if given, else ``DIR/tidydir.toml``, else the built-in rules."""
    if explicit is not None:
        return load_config(explicit)
    candidate = Path(directory) / CONFIG_FILENAME
    if candidate.is_file():
        return load_config(candidate)
    return parse_config(DEFAULT_CONFIG)
