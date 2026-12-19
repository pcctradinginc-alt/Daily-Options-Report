"""Authenticated append-only observations. No unencrypted market files on disk."""

import base64
import hashlib
import json
import os
import zlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from study import VERSION, advance, empty


def vault():
    keys = []
    for name in ("RESEARCH_KEY", "PREVIOUS_RESEARCH_KEY", "TRADIER_TOKEN"):
        secret = os.environ.get(name, "")
        if len(secret) < 20:
            continue
        key = HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=None,
            info=b"Daily-Options-Report/research-only-v2",
        ).derive(secret.encode())
        keys.append(Fernet(base64.urlsafe_b64encode(key)))
    if not keys:
        raise RuntimeError("Missing encryption secret")
    return MultiFernet(keys)


def decisions(state):
    # Seal actual trades as well as inputs, so future edits cannot silently rewrite P&L.
    return dict(
        open=[dict(t) for t in state["active"]],
        closed=state["last_closed"],
        nav=state["curve"][-1],
    )


def load(root, keys):
    state = empty()
    prev = "initial"
    for path in sorted(root.glob("*.sealed")):
        data = path.read_bytes()
        try:
            event = json.loads(zlib.decompress(keys.decrypt(data)))
        except InvalidToken:
            raise RuntimeError(
                "Journal key changed or invalid data. Restore previous secret."
            ) from None
        snap = event["observation"]
        if (
            event["version"] != VERSION
            or event["parent"] != prev
            or path.stem != snap["slot"]
        ):
            raise ValueError("Invalid snapshot history")
        advance(state, snap)
        if decisions(state) != event["decisions"]:
            raise ValueError("Rule drift detected. Replay with original study version.")
        prev = hashlib.sha256(data).hexdigest()
    if (root / "HEAD").read_text().strip() != prev:
        raise ValueError("Missing journal tail")
    return state, prev


def append(root, keys, prev, snap):
    state, head = load(root, keys)
    if head != prev:
        raise ValueError("Concurrent writer")
    advance(state, snap)
    encoded = json.dumps(
        dict(
            version=VERSION, parent=prev, observation=snap, decisions=decisions(state)
        ),
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    data = keys.encrypt(zlib.compress(encoded))
    if (root / "HEAD").read_text().strip() != prev:
        raise ValueError("Conflicting journal update")
    with (root / (snap["slot"] + ".sealed")).open("xb") as f:
        f.write(data)
    (root / "HEAD").write_text(hashlib.sha256(data).hexdigest() + "\n")
