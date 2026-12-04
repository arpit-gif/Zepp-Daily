"""Keep the Android signing key in the repo, encrypted with DATA_PASSPHRASE.

The same key must sign every APK, or Android refuses to install an update over the
old app. GitHub Actions cannot save new secrets by itself, so the first build creates
a key and commits it encrypted (data/signing.enc); later builds decrypt it.

  python -m pipeline.signing load  <out.jks>   -> prints the keystore password
  python -m pipeline.signing save  <in.jks> <password>
"""

from __future__ import annotations

import base64
import os
import sys
from pathlib import Path

from . import crypto

STATE = Path(__file__).resolve().parent.parent / "data" / "signing.enc"


def main() -> int:
    passphrase = os.environ["DATA_PASSPHRASE"]
    cmd = sys.argv[1]
    if cmd == "load":
        if not STATE.exists():
            return 3
        obj = crypto.decrypt_json(STATE.read_text(), passphrase)
        Path(sys.argv[2]).write_bytes(base64.b64decode(obj["jks"]))
        print(obj["password"])
        return 0
    if cmd == "save":
        obj = {"jks": base64.b64encode(Path(sys.argv[2]).read_bytes()).decode(), "password": sys.argv[3]}
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(crypto.encrypt_json(obj, passphrase))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
