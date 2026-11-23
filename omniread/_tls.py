"""CA bundle path that curl_cffi can open.

curl_cffi 0.17 fails certificate verification (curl error 60) when the CA bundle path
contains whitespace, which happens whenever the environment lives under a folder such as
"Second Brain". The bundle is then copied, unchanged, to a whitespace-free cache path.
"""

from __future__ import annotations

import hashlib
import os
import tempfile
from pathlib import Path

import certifi


def ca_bundle() -> str:
    source = certifi.where()
    if not any(ch.isspace() for ch in source):
        return source
    data = Path(source).read_bytes()
    digest = hashlib.sha256(data).hexdigest()[:16]
    base = Path(tempfile.gettempdir())
    if any(ch.isspace() for ch in str(base)):
        base = Path("/tmp")
    target = base / f"omniread-ca-{digest}.pem"
    if not target.is_file() or target.read_bytes() != data:
        fd, tmp = tempfile.mkstemp(dir=base, prefix="omniread-ca-", suffix=".tmp")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, target)
    return str(target)
