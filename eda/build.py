"""Generate a paired extension outside the source checkout."""
import os
from pathlib import Path
import secrets
import zipfile

HOME = Path.home() / "PartsDesk-Community"
SOURCE = Path(__file__).resolve().parent


def build(home=HOME):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / ".local-key"
    if not path.exists():
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as stream:
            stream.write(secrets.token_hex(24))
    key = path.read_text(encoding="ascii").strip()
    if len(key) != 48 or any(c not in "0123456789abcdef" for c in key):
        raise ValueError("本机配对文件格式有误")
    js = (SOURCE / "editor.js").read_text(encoding="utf-8").replace("__LOCAL_KEY__", key)
    package = home / "PartsDesk.eext"
    with zipfile.ZipFile(package, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(SOURCE / "extension/extension.json", "extension.json")
        archive.writestr("dist/index.js", js)
    package.chmod(0o600)
    return key
