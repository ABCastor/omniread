from pathlib import Path

import certifi

from omniread import _tls


def test_bundle_without_whitespace_is_used_as_is(monkeypatch, tmp_path):
    src = tmp_path / "cacert.pem"
    src.write_bytes(b"CERTS")
    monkeypatch.setattr(certifi, "where", lambda: str(src))
    assert _tls.ca_bundle() == str(src)


def test_bundle_under_a_spaced_folder_is_copied_to_a_space_free_path(monkeypatch, tmp_path):
    spaced = tmp_path / "Second Brain"
    spaced.mkdir()
    src = spaced / "cacert.pem"
    src.write_bytes(b"CERTS-1")
    monkeypatch.setattr(certifi, "where", lambda: str(src))
    monkeypatch.setattr(_tls.tempfile, "gettempdir", lambda: str(tmp_path))
    out = _tls.ca_bundle()
    assert not any(ch.isspace() for ch in out)
    assert Path(out).read_bytes() == b"CERTS-1"
    src.write_bytes(b"CERTS-2")
    assert Path(_tls.ca_bundle()).read_bytes() == b"CERTS-2"
