"""The wire format of the live endpoint: encode/decode of messages with optional arrays."""

import json
import math
import struct
from pathlib import Path

import numpy as np
import pytest

from orchid.endpoint.protocol import (
    CLIENT_TYPES, PROTOCOL_VERSION, SERVER_TYPES, Message, ProtocolError,
    axis_key, data_key, decode, encode, encode_message, split_key, trailing_key,
)

# the smallest valid fields of every message type
MINIMAL = {
    "hello": dict(token="t", role="viewer"),
    "stop": {},
    "resync": {},
    "hello_ok": dict(orchid_version="0.1.0", run_state="idle"),
    "error": dict(code="bad_token", message="wrong token"),
    "run_started": dict(
        run_id="r1", kind="sweep", name="gate", tags=[], data_dir=None, started=1.0,
        estimated_duration=None, write_mode="pointwise", snake=False, shape=[3, 4],
        axes=[], readouts=[], controllers_in_use=[],
    ),
    "snapshot": dict(run_id="r1", final=False, seq=0, done=0),
    "points": dict(run_id="r1", seq=1, done=1),
    "monitor_samples": dict(run_id="r1", seq=1, done=1),
    "event": dict(run_id="r1", time=1.0, param="g", value=0.5),
    "run_finished": dict(run_id="r1", status="completed", finished=2.0),
}


def points(n=2, ndim=2):
    return dict(index=np.zeros((n, ndim), np.int32), **{data_key("s"): np.zeros(n, np.float32)})


class TestFrames:
    def test_message_without_arrays_is_a_json_text_frame(self):
        frame = encode("stop")

        assert isinstance(frame, str)
        assert json.loads(frame) == {"type": "stop", "v": PROTOCOL_VERSION}

    def test_empty_arrays_still_give_a_text_frame(self):
        assert isinstance(encode("stop", arrays={}), str)

    def test_message_with_arrays_is_one_binary_frame(self):
        assert isinstance(encode("points", points(), run_id="r", seq=1, done=2), bytes)

    def test_binary_layout_is_header_length_header_then_raw_array_bytes(self):
        values = np.arange(6, dtype="<f4").reshape(2, 3)
        frame = encode("snapshot", {data_key("s"): values}, run_id="r", final=False, seq=0, done=6)

        (header_length,) = struct.unpack(">I", frame[:4])
        header = json.loads(frame[4:4 + header_length])
        assert header["type"] == "snapshot" and header["v"] == PROTOCOL_VERSION
        assert header["arrays"] == {"data/s": {"dtype": "<f4", "shape": [2, 3]}}
        assert frame[4 + header_length:] == values.tobytes()

    def test_decode_returns_type_fields_and_arrays(self):
        frame = encode("event", run_id="r1", time=1.5, param="g", value=0.25)

        message = decode(frame)

        assert isinstance(message, Message)
        assert message.type == "event"
        assert message.fields == dict(run_id="r1", time=1.5, param="g", value=0.25)
        assert message.arrays == {}


class TestFields:
    def test_numpy_scalars_tuples_and_paths_become_plain_json_values(self):
        frame = encode(
            "run_started", **{**MINIMAL["run_started"], "shape": (np.int64(3), 4),
                              "snake": np.bool_(True), "started": np.float32(0.5),
                              "data_dir": Path("/data/0001"), "name": np.str_("gate")},
        )

        fields = decode(frame).fields

        assert fields["shape"] == [3, 4] and all(type(v) is int for v in fields["shape"])
        assert fields["snake"] is True
        assert fields["started"] == 0.5 and type(fields["started"]) is float
        assert fields["data_dir"] == str(Path("/data/0001"))
        assert type(fields["name"]) is str

    def test_nested_structures_round_trip(self):
        readouts = [{"name": "S21", "shape": [3, 1601], "trailing_dims": [{"name": "freq", "unit": "Hz"}]}]

        fields = decode(encode("run_started", **{**MINIMAL["run_started"], "readouts": readouts})).fields

        assert fields["readouts"] == readouts

    def test_bool_and_big_int_keep_their_type(self):
        fields = decode(encode("snapshot", run_id="r", final=True, seq=0, done=2**60)).fields

        assert fields["final"] is True and fields["done"] == 2**60

    @pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, np.float32("nan")])
    def test_non_finite_floats_survive_and_the_json_stays_strict(self, value):
        frame = encode("event", run_id="r", time=1.0, param="g", value=value)

        def refuse(constant):  # a strict JSON parser, like a browser's, rejects NaN and Infinity
            raise AssertionError(f"bare {constant} in JSON")

        json.loads(frame, parse_constant=refuse)
        result = decode(frame).fields["value"]
        assert (math.isnan(result) and math.isnan(value)) or result == value

    def test_non_finite_floats_inside_lists_survive(self):
        values = [1.0, math.nan, math.inf]

        result = decode(encode("event", run_id="r", time=1.0, param="g", value=values)).fields["value"]

        assert result[0] == 1.0 and math.isnan(result[1]) and result[2] == math.inf

    def test_reserved_field_names_are_rejected(self):
        for name in ("type", "v", "arrays"):
            with pytest.raises(ProtocolError, match=name):
                encode("stop", **{name: 1})

    def test_arrays_in_fields_are_rejected_with_a_hint(self):
        with pytest.raises(ProtocolError, match="arrays="):
            encode("event", run_id="r", time=1.0, param="g", value=np.zeros(3))

    @pytest.mark.parametrize("value", [{1, 2}, b"bytes", object(), {1: "x"}])
    def test_unsupported_values_are_rejected(self, value):
        with pytest.raises(ProtocolError):
            encode("event", run_id="r", time=1.0, param="g", value=value)


class TestArrays:
    @pytest.mark.parametrize("dtype", ["<f4", "<f8", "<i4", "<i8", "|u1", "<u4", "|b1", "|i1", "<i2", "<u2", "<u8"])
    def test_supported_dtypes_round_trip(self, dtype):
        values = (np.arange(12) % 2 == 0) if dtype == "|b1" else np.arange(12).astype(dtype)
        values = values.reshape(3, 4)

        result = decode(encode("snapshot", {data_key("a"): values}, run_id="r", final=False, seq=0, done=1)).arrays["data/a"]

        assert result.dtype == np.dtype(dtype) and result.shape == (3, 4)
        np.testing.assert_array_equal(result, values)

    def test_shapes_from_zero_dimensional_to_empty(self):
        arrays = {
            data_key("scalar"): np.float64(2.5) * np.ones(()),
            data_key("empty"): np.zeros((0, 3), np.float32),
            data_key("image"): np.arange(2 * 3 * 4, dtype=np.float32).reshape(2, 3, 4),
        }

        result = decode(encode("snapshot", arrays, run_id="r", final=False, seq=0, done=1)).arrays

        for name, values in arrays.items():
            assert result[name].shape == values.shape
            np.testing.assert_array_equal(result[name], values)

    def test_non_contiguous_and_big_endian_input_is_normalised(self):
        arrays = {
            data_key("t"): np.arange(6, dtype=np.float32).reshape(2, 3).T,  # not C-contiguous
            data_key("be"): np.arange(4, dtype=">f8"),                      # big-endian
        }

        result = decode(encode("snapshot", arrays, run_id="r", final=False, seq=0, done=1)).arrays

        np.testing.assert_array_equal(result["data/t"], arrays["data/t"])
        np.testing.assert_array_equal(result["data/be"], np.arange(4.0))
        assert result["data/be"].dtype == np.dtype("<f8")

    def test_arrays_keep_their_order_and_a_large_one_is_exact(self):
        trace = np.random.default_rng(0).random((200, 1601), dtype=np.float32)
        arrays = {data_key("first"): np.ones(2, np.float32), data_key("S21"): trace}

        result = decode(encode("snapshot", arrays, run_id="r", final=False, seq=0, done=1)).arrays

        assert list(result) == ["data/first", "data/S21"]
        np.testing.assert_array_equal(result["data/S21"], trace)

    def test_decoded_arrays_are_read_only_views_unless_copy_is_requested(self):
        frame = encode("snapshot", {data_key("a"): np.ones(3, np.float32)}, run_id="r", final=False, seq=0, done=1)

        assert not decode(frame).arrays["data/a"].flags.writeable
        copied = decode(frame, copy=True).arrays["data/a"]
        copied[0] = 5.0
        assert copied[0] == 5.0

    @pytest.mark.parametrize("values", [np.array(["a"]), np.array([1j]), np.array([None], dtype=object), np.zeros(3, np.float16)])
    def test_unsupported_dtypes_are_rejected_on_encode(self, values):
        with pytest.raises(ProtocolError, match="dtype"):
            encode("snapshot", {data_key("a"): values}, run_id="r", final=False, seq=0, done=1)


class TestRejectedFrames:
    def good_binary(self):
        return encode("snapshot", {data_key("a"): np.arange(4, dtype=np.float32)}, run_id="r", final=False, seq=0, done=4)

    def rewrite_header(self, frame, **changes):
        (n,) = struct.unpack(">I", frame[:4])
        header = json.loads(frame[4:4 + n])
        header.update(changes)
        body = json.dumps(header).encode()
        return struct.pack(">I", len(body)) + body + frame[4 + n:]

    def test_wrong_protocol_version(self):
        for other in (PROTOCOL_VERSION + 1, PROTOCOL_VERSION - 1):
            with pytest.raises(ProtocolError, match=f"protocol version {other}"):
                decode(json.dumps({"type": "stop", "v": other}))

    def test_the_version_is_two_since_trailing_dims_carry_data_units(self):
        assert PROTOCOL_VERSION == 2

    def test_missing_version(self):
        with pytest.raises(ProtocolError, match="version"):
            decode(json.dumps({"type": "stop"}))

    def test_unknown_type(self):
        with pytest.raises(ProtocolError, match="unknown message type 'teleport'"):
            decode(json.dumps({"type": "teleport", "v": PROTOCOL_VERSION}))
        with pytest.raises(ProtocolError, match="teleport"):
            encode("teleport")

    def test_missing_required_fields_are_named(self):
        with pytest.raises(ProtocolError, match="token"):
            encode("hello", role="viewer")
        with pytest.raises(ProtocolError, match="role"):
            decode(json.dumps({"type": "hello", "v": PROTOCOL_VERSION, "token": "t"}))

    @pytest.mark.parametrize(
        "kind, fields",
        [
            ("run_started", {"kind": "cube"}),
            ("run_finished", {"status": "exploded"}),
            ("hello_ok", {"run_state": "napping"}),
            ("hello", {"role": "admin"}),
        ],
    )
    def test_enumerated_fields_are_checked(self, kind, fields):
        with pytest.raises(ProtocolError, match=next(iter(fields))):
            encode(kind, **{**MINIMAL[kind], **fields})

    def test_not_json(self):
        with pytest.raises(ProtocolError, match="JSON"):
            decode("{not json")

    def test_json_that_is_not_an_object(self):
        with pytest.raises(ProtocolError):
            decode("[1, 2]")

    def test_truncated_binary_frame(self):
        with pytest.raises(ProtocolError, match="size"):
            decode(self.good_binary()[:-1])

    def test_binary_frame_with_extra_bytes(self):
        with pytest.raises(ProtocolError, match="size"):
            decode(self.good_binary() + b"\x00")

    def test_header_longer_than_the_frame(self):
        with pytest.raises(ProtocolError, match="header"):
            decode(struct.pack(">I", 10_000) + b"{}")

    def test_binary_frame_too_short_for_a_header_length(self):
        with pytest.raises(ProtocolError, match="header"):
            decode(b"\x00\x01")

    def test_header_that_is_not_utf8_json(self):
        with pytest.raises(ProtocolError, match="header"):
            decode(struct.pack(">I", 3) + b"\xff\xfe\xfd")

    @pytest.mark.parametrize(
        "spec",
        [
            {"dtype": "<c16", "shape": [1]},
            {"dtype": "|O", "shape": [1]},
            {"dtype": "<U3", "shape": [1]},
            {"dtype": "<f4"},
            {"dtype": "<f4", "shape": [-1]},
            {"dtype": "<f4", "shape": ["x"]},
            {"dtype": "<f4", "shape": [1] * 9},
            {"dtype": "nonsense", "shape": [1]},
            {"shape": [1]},
            "not a dict",
        ],
    )
    def test_bad_array_descriptions(self, spec):
        frame = self.rewrite_header(self.good_binary(), arrays={"data/a": spec})

        with pytest.raises(ProtocolError):
            decode(frame)

    def test_arrays_entry_that_is_not_a_mapping(self):
        with pytest.raises(ProtocolError, match="arrays"):
            decode(self.rewrite_header(self.good_binary(), arrays=[1]))

    def test_huge_declared_shape_does_not_allocate(self):
        frame = self.rewrite_header(self.good_binary(), arrays={"data/a": {"dtype": "<f8", "shape": [10**9, 10**9]}})

        with pytest.raises(ProtocolError, match="size"):
            decode(frame)


class TestStructureOfDataMessages:
    def test_points_batch_is_accepted(self):
        message = decode(encode("points", points(3), run_id="r", seq=1, done=3))

        assert message.arrays["index"].shape == (3, 2)

    def test_points_need_an_index_array(self):
        with pytest.raises(ProtocolError, match="index"):
            encode("points", {data_key("s"): np.zeros(2, np.float32)}, run_id="r", seq=1, done=1)

    def test_points_index_must_be_a_2d_integer_array(self):
        for bad in (np.zeros(3, np.int32), np.zeros((3, 2), np.float32)):
            with pytest.raises(ProtocolError, match="index"):
                encode("points", {"index": bad, data_key("s"): np.zeros(3, np.float32)}, run_id="r", seq=1, done=1)

    def test_points_data_must_have_one_row_per_index(self):
        arrays = {"index": np.zeros((3, 2), np.int32), data_key("s"): np.zeros(2, np.float32)}

        with pytest.raises(ProtocolError, match="rows"):
            encode("points", arrays, run_id="r", seq=1, done=3)

    def test_points_may_not_carry_unknown_arrays(self):
        arrays = {**points(2), "junk": np.zeros(2, np.float32)}

        with pytest.raises(ProtocolError, match="junk"):
            encode("points", arrays, run_id="r", seq=1, done=2)

    def test_monitor_samples_need_time_and_matching_rows(self):
        good = {"time": np.zeros(2), data_key("s"): np.zeros(2, np.float32), data_key("S21"): np.zeros((2, 5), np.float32)}
        decode(encode("monitor_samples", good, run_id="r", seq=1, done=2))

        with pytest.raises(ProtocolError, match="time"):
            encode("monitor_samples", {data_key("s"): np.zeros(2)}, run_id="r", seq=1, done=2)
        with pytest.raises(ProtocolError, match="rows"):
            encode("monitor_samples", {"time": np.zeros(2), data_key("s"): np.zeros(3)}, run_id="r", seq=1, done=2)

    def test_decode_applies_the_same_checks(self):
        frame = encode("points", points(3), run_id="r", seq=1, done=3)
        (n,) = struct.unpack(">I", frame[:4])
        header = json.loads(frame[4:4 + n])
        header["arrays"]["data/s"]["shape"] = [2]
        body = json.dumps(header).encode()
        broken = struct.pack(">I", len(body)) + body + frame[4 + n:]

        with pytest.raises(ProtocolError):
            decode(broken)

    def test_messages_that_do_not_carry_arrays_refuse_them(self):
        with pytest.raises(ProtocolError, match="arrays"):
            encode("stop", {"x": np.zeros(1)})


class TestKeys:
    def test_key_helpers_round_trip(self):
        assert data_key("S21") == "data/S21"
        assert axis_key("g") == "axis/g"
        assert trailing_key("S21", "freq") == "trailing/S21/freq"
        assert split_key("data/S21") == ("data", ("S21",))
        assert split_key("axis/g") == ("axis", ("g",))
        assert split_key("trailing/S21/freq") == ("trailing", ("S21", "freq"))
        assert split_key("index") == ("index", ())
        assert split_key("time") == ("time", ())
        assert split_key("written") == ("written", ())

    def test_names_with_a_slash_are_rejected(self):
        for call in (lambda: data_key("a/b"), lambda: axis_key("a/b"), lambda: trailing_key("a", "b/c")):
            with pytest.raises(ProtocolError, match="/"):
                call()


class TestMessageCatalogue:
    def test_every_message_type_can_be_encoded_and_decoded_with_its_minimal_fields(self):
        assert set(MINIMAL) == CLIENT_TYPES | SERVER_TYPES

        for message_type, fields in MINIMAL.items():
            arrays = None
            if message_type == "points":
                arrays = points()
            elif message_type == "monitor_samples":
                arrays = {"time": np.zeros(1), data_key("s"): np.zeros(1)}
            result = decode(encode(message_type, arrays, **fields))
            assert result.type == message_type
            assert result.fields == json.loads(json.dumps(fields))

    def test_client_and_server_message_sets_do_not_overlap(self):
        assert not CLIENT_TYPES & SERVER_TYPES
        assert {"hello", "stop", "resync"} == CLIENT_TYPES
        assert "run_started" in SERVER_TYPES


class TestHostileInput:
    """Whatever arrives, decode answers with a Message or a ProtocolError, nothing else."""

    @pytest.mark.parametrize("header", [
        {"type": [], "v": 1},
        {"type": {"a": 1}, "v": 1},
        {"type": 5, "v": 1},
        {"type": "stop", "v": [1]},
        {"type": "hello", "v": 1, "token": "t", "role": ["viewer"]},
        {"type": "run_finished", "v": 1, "run_id": "r", "status": {}, "finished": 1},
        {"type": "snapshot", "v": 1, "run_id": "r", "final": False, "done": 0, "arrays": {"data/a": {"dtype": ["<f4"], "shape": [1]}}},
        {"type": "snapshot", "v": 1, "run_id": "r", "final": False, "done": 0, "arrays": {"data/a": {"dtype": "<f4", "shape": [1.5]}}},
        {"type": "snapshot", "v": 1, "run_id": "r", "final": False, "done": 0, "arrays": {"data/a": {"dtype": "<f4", "shape": True}}},
        {"type": "event", "v": 1, "run_id": "r", "time": 1, "param": "g", "value": {"$float": "banana"}},
        {"type": "event", "v": 1, "run_id": "r", "time": 1, "param": "g", "value": {"$float": ["nan"]}},
    ])
    def test_odd_headers_raise_protocol_error(self, header):
        with pytest.raises(ProtocolError):
            decode(json.dumps(header))

    def test_mutated_frames_never_raise_anything_else(self):
        rng = np.random.default_rng(1)
        seeds = [
            encode("points", points(3), run_id="r", seq=1, done=3),
            encode("snapshot", {data_key("a"): np.arange(6, dtype=np.float32).reshape(2, 3)}, run_id="r", final=True, seq=0, done=6),
            encode("event", run_id="r", time=1.0, param="g", value=math.nan),
            encode("hello", token="t", role="viewer"),
        ]
        for _ in range(600):
            raw = seeds[int(rng.integers(len(seeds)))]
            frame = bytearray(raw if isinstance(raw, bytes) else raw.encode())
            for _ in range(int(rng.integers(1, 4))):
                frame[int(rng.integers(len(frame)))] = int(rng.integers(256))
            if rng.random() < 0.3:
                frame = frame[: int(rng.integers(len(frame) + 1))]
            try:
                decode(bytes(frame))
            except ProtocolError:
                pass


class TestEncodeMessageAndWrittenMask:
    def test_encode_message_encodes_what_decode_returned(self):
        original = decode(encode("points", points(3), run_id="r", seq=4, done=3))

        again = decode(encode_message(original))

        assert again.type == "points" and again.fields == original.fields
        np.testing.assert_array_equal(again.arrays["index"], original.arrays["index"])

    def test_snapshot_may_carry_a_boolean_written_mask(self):
        arrays = {data_key("s"): np.zeros((2, 3), np.float32), "written": np.ones((2, 3), bool)}

        result = decode(encode("snapshot", arrays, run_id="r", final=False, seq=0, done=6)).arrays

        assert result["written"].dtype == np.bool_ and result["written"].all()

    def test_other_messages_may_not_carry_a_written_mask(self):
        with pytest.raises(ProtocolError, match="written"):
            encode("points", {**points(), "written": np.ones(2, bool)}, run_id="r", seq=1, done=1)
