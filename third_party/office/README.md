# Free AI Office package

This offline bundle targets the Windows AMD64 CPython 3.11 runtime shipped with Free AI.
It contains the unmodified contents of eight pinned wheels. The existing
`typing_extensions.py` module is reused after verifying it against its pinned wheel.
The runtime extracts the package to a versioned directory under `runtime/office/`
when first needed.

`wheel-lock.json` records download URLs and SHA-256 digests for wheels and release
archives. `THIRD_PARTY_NOTICES.txt` contains their license notices and credits.

The lxml wheel incorporates native libraries including GNU libiconv 1.19.
The [lxml release source](https://github.com/lxml/lxml/tree/lxml-6.2.0) contains the
[Windows wheel build workflow](https://github.com/lxml/lxml/blob/lxml-6.2.0/.github/workflows/wheels.yml)
and build instructions. The [lxml Windows native library build](https://github.com/lxml/libxml2-win-binaries)
provides the build scripts and Windows patches used by that workflow. The exact
libiconv source archive and its SHA-256 are recorded in the lock.

Build maintainers can reproduce the bundle with
`runtime\python\python.exe -B third_party\prepare_office_bundle.py` from the repository
root. This development command retrieves and verifies the locked source files.
Update `ARCHIVE_SHA256` in `office_runtime.py` when changing bundle contents.
