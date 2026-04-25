"""attributedBody decoder unit tests."""

from __future__ import annotations

from meeple.ingest.imessage import _decode_attributed_body


def test_decoder_short_form() -> None:
    text = b"hello world"
    blob = b"NSString\x01\x95\x84\x01+" + bytes([len(text)]) + text + b"\x00"
    assert _decode_attributed_body(blob) == "hello world"


def test_decoder_handles_empty_blob() -> None:
    assert _decode_attributed_body(None) is None
    assert _decode_attributed_body(b"") is None


def test_decoder_long_form_2byte() -> None:
    text = ("x" * 200).encode("utf-8")
    blob = b"NSString\x01\x95\x84\x01+\x81" + len(text).to_bytes(2, "little") + text
    assert _decode_attributed_body(blob) == "x" * 200
