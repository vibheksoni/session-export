from session_sdk.jsonl import record_type


def test_truncated_type_does_not_abort_listing() -> None:
    assert record_type(b'{"type":"mess') is None
    assert record_type(b'{"id":1,"type":"') is None
    assert record_type(b'{"type":"message"}') == "message"


def test_escaped_type_is_decoded() -> None:
    assert record_type(br'{"type":"mess\u0061ge"}') == "message"
    assert record_type(br'{"payload":{},"type":"say\"hi"}') == 'say"hi'
