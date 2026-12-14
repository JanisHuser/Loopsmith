from app.core import jsonl


def test_reads_one_record_per_line():
    assert jsonl.parse(b'{"a": 1}\n\n{"a": "\xc3\xa9"}\n') == [{"a": 1}, {"a": "é"}]
    assert jsonl.parse(b"") == []


def test_damaged_lines_are_skipped_and_the_rest_is_kept():
    data = b'{"a": 1}\n' + b"\0" * 50 + b'{"a": 2}\n{"a": 3, "b\n\xff\xfe\n[1]\n{"a": 4}\n' + b"\0" * 9
    assert jsonl.parse(data) == [{"a": 1}, {"a": 2}, {"a": 4}]
