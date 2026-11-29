"""Rebuild the Windows Office archive and notices from SHA-256-pinned sources."""

import hashlib
import io
import json
from pathlib import Path
import tarfile
from urllib.request import urlopen
import zipfile

OFFICE = Path(__file__).resolve().parent / "office"
REPO = OFFICE.parents[1]
ARCHIVE = OFFICE / "office-win-amd64-cp311.tar.xz"
NOTICES = OFFICE / "THIRD_PARTY_NOTICES.txt"


def read_source(source):
    with urlopen(source["url"], timeout=60) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != source["sha256"]:
        raise ValueError(f"Unexpected SHA-256 for {source['filename']}")
    return io.BytesIO(content)


def add_notices(out, label, source, read):
    for name in source["license_files"]:
        out.write(f"\n=== {label} ({name}) ===\n\n".encode("utf-8"))
        out.write(read(name))
        out.write(b"\n")


def normalized(source):
    return source.replace(b"\r\n", b"\n")


def main():
    lock = json.loads((OFFICE / "wheel-lock.json").read_text(encoding="utf-8"))
    members = {}
    with io.BytesIO() as notices:
        notices.write(b"Free AI Office runtime third-party notices\n")
        for wheel in lock["wheels"]:
            label = f'{wheel["name"]} {wheel["version"]}'
            with zipfile.ZipFile(read_source(wheel)) as package:
                add_notices(notices, label, wheel, package.read)
                if "vendored_source" in wheel:
                    for path, member in (
                        (wheel["vendored_source"], "typing_extensions.py"),
                        (wheel["vendored_license"], wheel["license_files"][0]),
                    ):
                        if normalized((REPO / path).read_bytes()) != normalized(package.read(member)):
                            raise ValueError(f"{path} does not match the pinned {label}")
                    continue
                for member in package.infolist():
                    if member.is_dir():
                        continue
                    if member.filename in members:
                        raise ValueError(f"Duplicate bundle path: {member.filename}")
                    members[member.filename] = package.read(member)
        for name, source in lock["license_sources"].items():
            with tarfile.open(fileobj=read_source(source), mode="r:gz") as release:
                def read_license(member):
                    with release.extractfile(member) as license_file:
                        return license_file.read()

                add_notices(notices, name, source, read_license)
        NOTICES.write_bytes(notices.getvalue())

    with tarfile.open(ARCHIVE, "w:xz", preset=6) as out:
        for path, content in sorted(members.items()):
            member = tarfile.TarInfo(path)
            member.size = len(content)
            member.mode = 0o644
            out.addfile(member, io.BytesIO(content))
    with ARCHIVE.open("rb") as archive:
        digest = hashlib.file_digest(archive, "sha256").hexdigest()
    print(f"{ARCHIVE.name}: {ARCHIVE.stat().st_size:,} bytes, SHA-256 {digest}")
    print(f"Expanded package size: {sum(map(len, members.values())):,} bytes")


if __name__ == "__main__":
    main()
