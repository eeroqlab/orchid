"""Wire format of the live endpoint: messages with optional numpy arrays.

A message is a ``type``, some JSON ``fields`` and optionally named arrays. On the wire it is
one WebSocket frame:

- no arrays: a text frame holding the JSON header
  ``{"type": ..., "v": 2, <fields>}``;
- with arrays: a binary frame ``[4-byte big-endian header length][JSON header][array bytes]``.
  The header has an extra ``"arrays": {name: {"dtype": "<f4", "shape": [...]}}`` entry and the
  array bytes follow in that order, C-contiguous and little-endian.

Non-finite floats are sent as ``{"$float": "nan" | "inf" | "-inf"}`` so the JSON stays strict
(a browser's ``JSON.parse`` rejects bare ``NaN``). That one-key dict is therefore reserved.

Only plain data crosses the wire: no pickle, so a received message cannot run code.
"""

from __future__ import annotations

import json
import math
import os
import struct
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import numpy as np

__all__ = [
    "CLIENT_TYPES", "PROTOCOL_VERSION", "SERVER_TYPES", "Message", "ProtocolError",
    "axis_key", "data_key", "decode", "encode", "encode_message", "split_key", "trailing_key",
]

PROTOCOL_VERSION = 2       # 2: trailing dims carry data_units, readouts no contains (zarro TrailingDim)

CLIENT_TYPES = frozenset({"hello", "stop", "resync"})
SERVER_TYPES = frozenset({
    "hello_ok", "error", "run_started", "snapshot", "points", "monitor_samples", "event", "run_finished",
})

ROLES = ("viewer", "panel")
RUN_KINDS = ("sweep", "monitor")
RUN_STATES = ("idle", "running", "finished")
STATUSES = ("completed", "stopped", "error", "interrupted")

# fields every message of a type must carry
_REQUIRED: dict[str, tuple[str, ...]] = {
    "hello": ("token", "role"),
    "stop": (),
    "resync": (),
    "hello_ok": ("orchid_version", "run_state"),
    "error": ("code", "message"),
    "run_started": (
        "run_id", "kind", "name", "tags", "data_dir", "started", "estimated_duration", "write_mode",
        "snake", "shape", "axes", "readouts", "controllers_in_use",
    ),
    "snapshot": ("run_id", "final", "done", "seq"),
    "points": ("run_id", "seq", "done"),
    "monitor_samples": ("run_id", "seq", "done"),
    "event": ("run_id", "time", "param", "value"),
    "run_finished": ("run_id", "status", "finished"),
}
# fields that may only take certain values
_CHOICES: dict[tuple[str, str], tuple[str, ...]] = {
    ("hello", "role"): ROLES,
    ("hello_ok", "run_state"): RUN_STATES,
    ("run_started", "kind"): RUN_KINDS,
    ("run_finished", "status"): STATUSES,
}
# the kinds of array each message type may carry (see split_key)
_ARRAY_KINDS: dict[str, frozenset[str]] = {
    "run_started": frozenset({"axis", "trailing"}),
    "snapshot": frozenset({"data", "time", "written"}),
    "points": frozenset({"index", "data"}),
    "monitor_samples": frozenset({"time", "data"}),
}

_RESERVED = frozenset({"type", "v", "arrays"})
_DTYPES = frozenset({"<f4", "<f8", "|i1", "<i2", "<i4", "<i8", "|u1", "<u2", "<u4", "<u8", "|b1"})
_MAX_NDIM = 8


class ProtocolError(ValueError):
    """A message is malformed, from an incompatible version, or cannot be encoded."""


@dataclass(frozen=True)
class Message:
    """A decoded message: its ``type``, JSON ``fields`` and named ``arrays``."""

    type: str
    fields: dict[str, Any] = field(default_factory=dict)
    arrays: dict[str, np.ndarray] = field(default_factory=dict)


# ── array names ───────────────────────────────────────────────────────

def _name(name: str) -> str:
    if not isinstance(name, str) or not name or "/" in name:
        raise ProtocolError(f"name {name!r} must be a non-empty string without '/'")
    return name


def data_key(readout: str) -> str:
    """Name of the array holding a readout's values."""
    return f"data/{_name(readout)}"


def axis_key(control: str) -> str:
    """Name of the array holding a control variable's coordinates."""
    return f"axis/{_name(control)}"


def trailing_key(readout: str, dim: str) -> str:
    """Name of the array holding a trailing dimension's coordinates."""
    return f"trailing/{_name(readout)}/{_name(dim)}"


def split_key(key: str) -> tuple[str, tuple[str, ...]]:
    """Split an array name into its kind and the names in it: ``"data/S21"`` -> ``("data", ("S21",))``."""
    parts = key.split("/")
    head = parts[0]
    if head in ("index", "time", "written") and len(parts) == 1:
        return head, ()
    if head in ("data", "axis") and len(parts) == 2 and parts[1]:
        return head, (parts[1],)
    if head == "trailing" and len(parts) == 3 and all(parts[1:]):
        return head, tuple(parts[1:])
    raise ProtocolError(f"unknown array key {key!r}")


# ── JSON values ───────────────────────────────────────────────────────

def _to_json(value: Any, where: str) -> Any:
    if value is None or isinstance(value, (bool, np.bool_)):
        return None if value is None else bool(value)
    if isinstance(value, str):
        return str(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        return number if math.isfinite(number) else {"$float": repr(number)}
    if isinstance(value, os.PathLike):
        return str(os.fspath(value))
    if isinstance(value, np.ndarray):
        raise ProtocolError(f"field {where!r} is an array: pass arrays with arrays=, not as fields")
    if isinstance(value, Mapping):
        if not all(isinstance(k, str) for k in value):
            raise ProtocolError(f"field {where!r} has a dict with non-string keys")
        return {k: _to_json(v, where) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_to_json(v, where) for v in value]
    raise ProtocolError(f"field {where!r} holds a {type(value).__name__}, which cannot be sent")


def _from_json(value: Any) -> Any:
    if isinstance(value, dict):
        if set(value) == {"$float"}:
            text = value["$float"]
            if text not in ("nan", "inf", "-inf"):
                raise ProtocolError(f"bad non-finite float {text!r}")
            return float(text)
        return {k: _from_json(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_json(v) for v in value]
    return value


# ── checks shared by encode and decode ────────────────────────────────

def _check_type(message_type: str) -> None:
    if not isinstance(message_type, str) or message_type not in _REQUIRED:
        raise ProtocolError(f"unknown message type {message_type!r}")


def _check_fields(message_type: str, fields: Mapping[str, Any]) -> None:
    for name in _REQUIRED[message_type]:
        if name not in fields:
            raise ProtocolError(f"message {message_type!r} needs the field {name!r}")
    for (kind, name), choices in _CHOICES.items():
        if kind == message_type and fields[name] not in choices:
            raise ProtocolError(f"field {name!r} of {message_type!r} must be one of {list(choices)}, got {fields[name]!r}")


def _check_arrays(message_type: str, arrays: Mapping[str, np.ndarray]) -> None:
    if not arrays:
        if message_type == "points":
            raise ProtocolError("message 'points' needs an 'index' array")
        if message_type == "monitor_samples":
            raise ProtocolError("message 'monitor_samples' needs a 'time' array")
        return
    if message_type not in _ARRAY_KINDS:
        raise ProtocolError(f"message type {message_type!r} cannot carry arrays")
    kinds = {key: split_key(key)[0] for key in arrays}
    for key, kind in kinds.items():
        if kind not in _ARRAY_KINDS[message_type]:
            raise ProtocolError(f"array {key!r} is not allowed in a {message_type!r} message")

    if message_type == "points":
        index = arrays.get("index")
        if index is None:
            raise ProtocolError("message 'points' needs an 'index' array")
        if index.ndim != 2 or index.dtype.kind not in "iu":
            raise ProtocolError("the 'index' array must be a 2-D integer array (one row per point)")
        rows, owner = index.shape[0], "index"
    elif message_type == "monitor_samples" or "time" in arrays:
        time = arrays.get("time")
        if time is None:
            raise ProtocolError("message 'monitor_samples' needs a 'time' array")
        if time.ndim != 1:
            raise ProtocolError("the 'time' array must be 1-D")
        rows, owner = time.shape[0], "time"
    else:
        return
    for key, kind in kinds.items():
        if kind == "data" and (arrays[key].ndim < 1 or arrays[key].shape[0] != rows):
            raise ProtocolError(f"array {key!r} must have one of its rows per entry of {owner!r} ({rows} rows)")


def _wire_dtype(dtype: np.dtype) -> str:
    text = ("|" if dtype.itemsize == 1 else "<") + dtype.kind + str(dtype.itemsize)
    if dtype.kind not in "fiub" or text not in _DTYPES:
        raise ProtocolError(f"unsupported array dtype {dtype}")
    return text


# ── encode / decode ───────────────────────────────────────────────────

def encode(message_type: str, arrays: Mapping[str, Any] | None = None, **fields: Any) -> str | bytes:
    """Encode a message as a WebSocket frame: ``str`` without arrays, ``bytes`` with them."""
    _check_type(message_type)
    if arrays is not None and not isinstance(arrays, Mapping):
        raise ProtocolError("arrays must be a mapping of name to numpy array")
    reserved = _RESERVED & set(fields)
    if reserved:
        raise ProtocolError(f"field name {sorted(reserved)[0]!r} is reserved")
    _check_fields(message_type, fields)
    header: dict[str, Any] = {"type": message_type, "v": PROTOCOL_VERSION}
    header.update({name: _to_json(value, name) for name, value in fields.items()})
    _check_fields(message_type, header)

    wire: dict[str, np.ndarray] = {}
    for key, values in (arrays or {}).items():
        array = np.asarray(values)
        wire[key] = np.asarray(array, dtype=_wire_dtype(array.dtype), order="C")
    _check_arrays(message_type, wire)

    if not wire:
        return json.dumps(header, allow_nan=False, separators=(",", ":"))
    header["arrays"] = {
        key: {"dtype": _wire_dtype(a.dtype), "shape": list(a.shape)} for key, a in wire.items()
    }
    body = json.dumps(header, allow_nan=False, separators=(",", ":")).encode("utf-8")
    return b"".join([struct.pack(">I", len(body)), body, *(a.tobytes() for a in wire.values())])


def encode_message(message: Message) -> str | bytes:
    """Encode a :class:`Message` (as produced by the state model) as a frame."""
    return encode(message.type, message.arrays, **message.fields)


def _parse_array_specs(specs: Any) -> list[tuple[str, np.dtype, tuple[int, ...], int]]:
    if not isinstance(specs, dict):
        raise ProtocolError("the 'arrays' entry of the header must be a mapping")
    parsed = []
    for key, spec in specs.items():
        if not isinstance(spec, dict):
            raise ProtocolError(f"array {key!r}: description must be a mapping")
        dtype, shape = spec.get("dtype"), spec.get("shape")
        if not isinstance(dtype, str) or dtype not in _DTYPES:
            raise ProtocolError(f"array {key!r}: unsupported dtype {dtype!r}")
        if (not isinstance(shape, list) or len(shape) > _MAX_NDIM
                or not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in shape)):
            raise ProtocolError(f"array {key!r}: bad shape {shape!r}")
        dtype = np.dtype(dtype)
        parsed.append((key, dtype, tuple(shape), math.prod(shape) * dtype.itemsize))
    return parsed


def decode(frame: str | bytes | bytearray | memoryview, *, copy: bool = False) -> Message:
    """Decode a frame. Arrays are read-only views onto the frame unless ``copy=True``."""
    if isinstance(frame, str):
        text, view = frame, None
    else:
        view = memoryview(frame)
        if len(view) < 4:
            raise ProtocolError("binary frame too short to hold a header length")
        (length,) = struct.unpack(">I", view[:4])
        if 4 + length > len(view):
            raise ProtocolError(f"header length {length} exceeds the frame")
        try:
            text = bytes(view[4:4 + length]).decode("utf-8")
        except UnicodeDecodeError:
            raise ProtocolError("invalid frame header: not UTF-8") from None
        view = view[4 + length:]
    try:
        header = json.loads(text)
    except ValueError:
        raise ProtocolError("frame header is not valid JSON") from None
    if not isinstance(header, dict):
        raise ProtocolError("frame header must be a JSON object")

    version = header.get("v")
    if version is None:
        raise ProtocolError("missing protocol version")
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"unsupported protocol version {version} (this side speaks {PROTOCOL_VERSION})")
    message_type = header.get("type")
    _check_type(message_type)

    specs = _parse_array_specs(header.get("arrays", {}))
    if view is None and specs:
        raise ProtocolError("a text frame cannot carry arrays")
    total = sum(size for *_, size in specs)
    if total != (len(view) if view is not None else 0):
        raise ProtocolError("binary frame size does not match the array descriptions")
    arrays: dict[str, np.ndarray] = {}
    offset = 0
    for key, dtype, shape, size in specs:
        count = math.prod(shape)
        array = np.frombuffer(view, dtype=dtype, count=count, offset=offset).reshape(shape)
        arrays[key] = array.copy() if copy else array
        arrays[key].flags.writeable = copy
        offset += size

    fields = {k: _from_json(v) for k, v in header.items() if k not in _RESERVED}
    _check_fields(message_type, fields)
    _check_arrays(message_type, arrays)
    return Message(message_type, fields, arrays)
