"""The signal definitions of a MAT signals or Simulink Dataset export, and their text formats.

One file describes the interfaces: Excel, CSV, YAML, JSON or TXT. Every format is read into
:class:`Definitions` through one builder, so the same rules apply to all of them. The text formats are
here; the Excel and CSV tables are in ``definition_tables``. YAML and JSON hold one document::

    version: 3                      # optional
    interfaces:
      - name: VehicleInputs
        side: input                 # input | output
        elements:
          - element: VehicleSpeed
            dtype: single
            can_signal: VehicleSpeedCAN
            message: VehicleState   # optional: which message the CAN signal is decoded from
            formula: "/10"
          - element: Gear
            dtype: uint8
            can_signal: GearCAN
            value_map: "0=1, 4=2"    # CAN value = model value, applied before the formula
          - element: Enable
            dtype: boolean
            constant: true          # never decoded from CAN

TXT holds the same under ``[input]`` / ``[output]`` sections, one ``Interface.Element: dtype`` line per
element with indented ``key = value`` options. Writing gives every key, empty where it says nothing, so
there is a place to type into; an entry left entirely blank is ignored. Importing this module loads nothing
heavy.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 3
SIDES = ("input", "output")
TABLE_SUFFIXES = (".xlsx", ".xlsm", ".csv")
DEFINITION_SUFFIXES = (*TABLE_SUFFIXES, ".yaml", ".yml", ".json", ".txt")
DEFAULT_DTYPE = "double"
DTYPES = ("double", "single", "int8", "uint8", "int16", "uint16", "int32", "uint32",
          "int64", "uint64", "boolean")
_DTYPE_ALIASES = {
    "bool": "boolean",
    "logical": "boolean",
    "boolean_t": "boolean",
    "real32_t": "single",
    "float32": "single",
    "float": "single",
    "real64_t": "double",
    "float64": "double",
    **{f"{name}_t": name for name in DTYPES if "int" in name},
}
INTERFACE_KEYS = ("name", "side", "elements")
ELEMENT_KEYS = ("element", "dtype", "can_signal", "message", "formula", "value_map", "constant", "enabled")

# The keys that make an entry say something; all blank (and no interface) is an unused template entry.
_FILLED_KEYS = ("element", "can_signal", "message", "formula", "value_map", "constant")

_IDENTIFIER_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}")
_TARGET_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]*)\.([A-Za-z][A-Za-z0-9_]*)\s*:\s*(.*)$")
_OPTION_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")
_SECTION_RE = re.compile(r"^\[\s*(input|output)\s*\]$", re.IGNORECASE)


class ConfigError(ValueError):
    """A definitions file the user has to correct, with the place that is wrong."""


@dataclass(frozen=True)
class Element:
    """One signal of an interface: decoded from CAN, a constant, or (neither) the datatype default."""

    name: str
    dtype: str = DEFAULT_DTYPE
    can_signal: str = ""
    message: str = ""
    formula: str = ""
    # (CAN value, model value) pairs; a CAN value that is not listed is kept.
    value_map: tuple[tuple[float, float], ...] = ()
    constant: float | None = None


@dataclass(frozen=True)
class Interface:
    name: str
    side: str
    elements: tuple[Element, ...]


@dataclass(frozen=True)
class Definitions:
    interfaces: tuple[Interface, ...] = ()
    source: Path | None = None

    def side(self, side: str) -> tuple[Interface, ...]:
        return tuple(interface for interface in self.interfaces if interface.side == side)


def norm(value: Any) -> str:
    """Compare names the way the converter does: letters and digits, lower case."""
    return re.sub(r"[^a-z0-9]", "", str(value or "").strip().lower())


def safe_name(name: str, used: set[str]) -> str:
    """``name`` as a MATLAB identifier that is not in ``used`` (compared by :func:`norm`); records it there."""
    name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    if not name or not name[0].isalpha():
        name = "Signal_" + name
    base = name[:63]
    result, index = base, 2
    while norm(result) in used:
        suffix = f"_{index}"
        result = base[: 63 - len(suffix)] + suffix
        index += 1
    used.add(norm(result))
    return result


def is_disabled(value: Any) -> bool:
    return value is False or str(value).strip().casefold() in {"false", "0", "no"}


class Builder:
    """Collects elements from any format into :class:`Definitions`, checking each one as it comes."""

    def __init__(self) -> None:
        # (side, normalized name) -> (name, elements), in the order first seen.
        self._interfaces: dict[tuple[str, str], tuple[str, list[Element]]] = {}
        self._targets: dict[tuple[str, str], str] = {}

    def add(self, side: str, interface: str, raw: Mapping[str, Any], where: str) -> None:
        """Add one element of ``interface``; ``raw`` uses the keys of :data:`ELEMENT_KEYS`."""
        unknown = [key for key in raw if key not in ELEMENT_KEYS]
        if unknown:
            raise ConfigError(f"{where}: unknown key {str(unknown[0])!r}; the keys are {', '.join(ELEMENT_KEYS)}.")
        interface = _text(interface)
        # The blank entry a written file offers for a side it has nothing for.
        blank = not interface and all(raw.get(key) in (None, "", {}) for key in _FILLED_KEYS)
        if blank or is_disabled(raw.get("enabled", True)):
            return
        name = _text(raw.get("element"))
        for label, value in (("interface name", interface), ("element name", name)):
            if not _IDENTIFIER_RE.fullmatch(value):
                raise ConfigError(f"{where}: the {label} must be a MATLAB identifier, got {value!r}.")
        dtype = _text(raw.get("dtype")).lower() or DEFAULT_DTYPE
        dtype = _DTYPE_ALIASES.get(dtype, dtype)
        if dtype not in DTYPES:
            raise ConfigError(f"{where}: unknown datatype {dtype!r}; use one of {', '.join(DTYPES)}.")
        can_signal = _text(raw.get("can_signal"))
        message = _text(raw.get("message"))
        formula = _text(raw.get("formula"))
        value_map = _value_map(raw.get("value_map"), where)
        constant = None if _text(raw.get("constant")) == "" else _constant(raw.get("constant"), where)
        if can_signal and constant is not None:
            raise ConfigError(f"{where}: give either 'can_signal' or 'constant', not both.")
        for key, value in (("message", message), ("formula", formula), ("value_map", value_map)):
            if value and not can_signal:
                raise ConfigError(f"{where}: '{key}' needs a 'can_signal'.")
        _check_formula(formula, where)
        target = (norm(interface), norm(name))
        if target in self._targets:
            raise ConfigError(f"{where}: {interface}.{name} is already defined in {self._targets[target]}.")
        self._targets[target] = where
        _, elements = self._interfaces.setdefault((side, norm(interface)), (interface, []))
        elements.append(Element(name, dtype, can_signal, message, formula, value_map, constant))

    def build(self, source: Path | None) -> Definitions:
        interfaces = tuple(Interface(name, side, tuple(elements))
                           for (side, _key), (name, elements) in self._interfaces.items())
        if not interfaces:
            where = source.name if source is not None else "definitions"
            raise ConfigError(f"{where}: no signal definitions; give at least one enabled element.")
        return Definitions(interfaces, source)


def parse_document(document: Any, source: Path | None = None) -> Definitions:
    """Validate a YAML or JSON document."""
    where = source.name if source is not None else "definitions"
    if document is None:
        document = {}
    if not isinstance(document, Mapping):
        raise ConfigError(f"{where}: the document must be a mapping with 'interfaces'.")
    unknown = [key for key in document if key not in ("version", "interfaces")]
    if unknown:
        raise ConfigError(f"{where}: unknown key {str(unknown[0])!r}; the keys are version and interfaces.")
    if document.get("version", SCHEMA_VERSION) != SCHEMA_VERSION:
        raise ConfigError(f"{where}: unsupported version {document['version']!r}; this build reads {SCHEMA_VERSION}.")
    entries = document.get("interfaces") or []
    if not isinstance(entries, list):
        raise ConfigError(f"{where}: 'interfaces' must be a list.")
    builder = Builder()
    for position, entry in enumerate(entries, start=1):
        label = f"{where}: interfaces[{position}]"
        if not isinstance(entry, Mapping) or any(key not in INTERFACE_KEYS for key in entry):
            raise ConfigError(f"{label} takes {', '.join(INTERFACE_KEYS)} only.")
        side = _text(entry.get("side")).lower() or "input"
        if side not in SIDES:
            raise ConfigError(f"{label}: side must be 'input' or 'output', not {side!r}.")
        elements = entry.get("elements") or []
        if not isinstance(elements, list) or not elements:
            raise ConfigError(f"{label} needs a non-empty 'elements' list.")
        for index, element in enumerate(elements, start=1):
            if not isinstance(element, Mapping):
                raise ConfigError(f"{label}.elements[{index}] must be a mapping.")
            builder.add(side, entry.get("name"), element, f"{label}.elements[{index}]")
    return builder.build(source)


def parse_txt(text: str, source: Path | None = None) -> Definitions:
    """The TXT syntax of the same definitions."""
    where = source.name if source is not None else "definitions"
    entries: list[tuple[str, str, dict[str, Any], str]] = []
    side = ""
    current: dict[str, Any] | None = None
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.split("#", 1)[0].rstrip()
        if not line.strip():
            continue
        section = _SECTION_RE.match(line.strip())
        if section:
            side, current = section.group(1).lower(), None
            continue
        option = _OPTION_RE.match(line.strip()) if line[:1].isspace() else None
        if option:
            key, value = option.group(1).lower(), option.group(2).strip()
            if current is None:
                raise ConfigError(f"{where}:{number}: '{line.strip()}' does not belong to an element.")
            if key not in ELEMENT_KEYS or key in ("element", "dtype"):
                raise ConfigError(f"{where}:{number}: unknown option {key!r}.")
            current[key] = value
            continue
        target = _TARGET_RE.match(line.strip())
        if not target:
            raise ConfigError(f"{where}:{number}: expected 'Interface.Element: datatype', got {line.strip()!r}.")
        if not side:
            raise ConfigError(f"{where}:{number}: put [input] or [output] before the first element.")
        interface, element, dtype = target.groups()
        current = {"element": element, "dtype": dtype.strip()}
        entries.append((side, interface, current, f"{where}:{number}"))
    builder = Builder()
    for entry_side, interface, element, place in entries:
        builder.add(entry_side, interface, element, place)
    return builder.build(source)


def load_definitions(path: Path | str) -> Definitions:
    """Read a definitions file in any supported format."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in DEFINITION_SUFFIXES:
        raise ConfigError(f"{path.name}: signal definitions are {', '.join(DEFINITION_SUFFIXES)} files.")
    if not path.is_file():
        raise ConfigError(f"{path}: the definitions file does not exist.")
    try:
        if suffix in TABLE_SUFFIXES:
            from can_toolbox.blf_mat import definition_tables

            return definition_tables.read_csv(path) if suffix == ".csv" else definition_tables.read_xlsx(path)
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError(f"{path.name}: the file is not UTF-8 text.") from exc
    except OSError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    if suffix == ".txt":
        return parse_txt(text, path)
    if suffix == ".json":
        try:
            document = json.loads(text) if text.strip() else {}
        except ValueError as exc:
            raise ConfigError(f"{path.name}: invalid JSON: {exc}") from exc
    else:
        import yaml

        try:
            document = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path.name}: invalid YAML: {exc}") from exc
    return parse_document(document, path)


# -- writing ------------------------------------------------------------------------


def plain_number(value: float) -> float | int:
    """Write 2.0 as 2, so a round trip through a file stays readable."""
    return int(value) if float(value).is_integer() else float(value)


def element_fields(element: Element) -> dict[str, Any]:
    """Every key of :data:`ELEMENT_KEYS` for ``element``; "" where it says nothing, to be filled in."""
    return {
        "element": element.name,
        "dtype": element.dtype,
        "can_signal": element.can_signal,
        "message": element.message,
        "formula": element.formula,
        "value_map": value_map_text(element.value_map),
        "constant": "" if element.constant is None else plain_number(element.constant),
        "enabled": True,
    }


def value_map_text(value_map) -> str:
    """``0=1, 4=2``. ``=`` because Excel reads ``4:2`` as a time of day."""
    return ", ".join(f"{plain_number(can)}={plain_number(model)}" for can, model in value_map)


def document(definitions: Definitions) -> dict[str, Any]:
    """The YAML/JSON document of ``definitions``, with a blank entry for a side that has no interface."""
    interfaces = [
        {"name": interface.name, "side": interface.side,
         "elements": [element_fields(element) for element in interface.elements]}
        for interface in definitions.interfaces
    ]
    interfaces.extend(
        {"name": "", "side": side, "elements": [element_fields(Element(""))]}
        for side in SIDES if not definitions.side(side)
    )
    return {"version": SCHEMA_VERSION, "interfaces": interfaces}


def _txt_element(target: str, element: Element) -> list[str]:
    fields = element_fields(element)
    lines = [f"{target}: {element.dtype}"]
    for key, value in fields.items():
        if key not in ("element", "dtype"):
            lines.append(f"    {key} = {'true' if value is True else value}".rstrip())
    return lines


def _txt_text(definitions: Definitions) -> str:
    lines = [f"# CAN Toolbox signal definitions, version {SCHEMA_VERSION}",
             "# message: blank = the message with the most samples of the CAN signal in the export",
             "# value_map: CAN=model pairs, for example 0=1, 4=2"]
    for side in SIDES:
        interfaces = definitions.side(side)
        lines.append(f"[{side}]")
        for interface in interfaces:
            for element in interface.elements:
                lines.extend(_txt_element(f"{interface.name}.{element.name}", element))
        if not interfaces:
            lines.append("# Remove the '# ' of these lines and name the element to add one:")
            lines.extend(f"# {line}" for line in _txt_element("Interface.Element", Element("")))
    return "\n".join(lines) + "\n"


def write_definitions(path: Path, definitions: Definitions) -> Path:
    """Write ``definitions`` in the format the file name asks for."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in DEFINITION_SUFFIXES:
        raise ConfigError(f"{path.name}: signal definitions are {', '.join(DEFINITION_SUFFIXES)} files.")
    if suffix in TABLE_SUFFIXES:
        from can_toolbox.blf_mat import definition_tables

        writer = definition_tables.write_csv if suffix == ".csv" else definition_tables.write_xlsx
        return writer(path, definitions)
    if suffix == ".json":
        text = json.dumps(document(definitions), indent=2, ensure_ascii=False) + "\n"
    elif suffix == ".txt":
        text = _txt_text(definitions)
    else:
        import yaml

        text = yaml.safe_dump(document(definitions), sort_keys=False, allow_unicode=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# -- helpers ------------------------------------------------------------------------


def _text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def _number(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} must be a number, got {value!r}.") from exc
    if not math.isfinite(number):
        raise ConfigError(f"{label} must be finite, got {value!r}.")
    return number


def _constant(value: Any, where: str) -> float:
    text = _text(value).casefold()
    if text in ("true", "false"):
        return 1.0 if text == "true" else 0.0
    return _number(value, f"{where}: constant")


def _value_map(value: Any, where: str) -> tuple[tuple[float, float], ...]:
    """The text ``can=model, can=model`` (``;`` works too) or a mapping ``{can: model}``."""
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        pairs = []
        for part in value.replace(";", ",").split(","):
            if not part.strip():
                continue
            if part.count("=") != 1:
                raise ConfigError(f"{where}: value_map needs 'CAN=model' pairs, got {part.strip()!r}.")
            pairs.append(tuple(side.strip() for side in part.split("=")))
    elif isinstance(value, Mapping):
        pairs = list(value.items())
    else:
        raise ConfigError(f"{where}: value_map must map CAN values to model values.")
    result: dict[float, float] = {}
    for can_value, model_value in pairs:
        key = _number(can_value, f"{where}: value_map CAN value")
        if key in result:
            raise ConfigError(f"{where}: value_map lists CAN value {key:g} twice.")
        result[key] = _number(model_value, f"{where}: value_map model value")
    return tuple(result.items())


def _check_formula(formula: str, where: str) -> None:
    if not formula:
        return
    from can_toolbox.blf_mat.formula import uses_signal, validate_signal_formula

    try:
        validate_signal_formula(formula)
    except Exception as exc:  # the formula module raises RuntimeError with its own wording
        raise ConfigError(f"{where}: {exc}") from exc
    if not uses_signal(formula):
        # A CSV opened and saved in Excel turns "+5" into "5", which would replace every sample with 5.
        raise ConfigError(f"{where}: the formula {formula!r} must use the signal (x+5, *2); "
                          "use 'constant' for a fixed value.")
