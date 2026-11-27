# Relate WebAssembly build

These files are the browser build of the Relate graph database, used by the
report's explorer page. They are copied unchanged.

- Package: `@relate/relate-wasm`, version 1.3.0, licence Apache-2.0 (as
  declared in its `package.json`).
- Repository: https://github.com/relatedb/relate, tag `v1.3.0`.

## Where each file came from

| File | Source | SHA-256 |
|---|---|---|
| `relate.js` | package tarball `relate-relate-wasm-1.3.0.tgz` (npm, and the same file as the v1.3.0 release asset) | `62e03b57a35d1f8587e646b3e7244d91f30041a6d4b3af51e96198a0c2de130c` |
| `relate_bg.wasm` | package tarball | `137545504c37f4bbee0e899689682691dcb2f873f79114767ac477499062905c` |
| `trap.js` | package tarball | `b2f6ff97766abf4c40de821569d7c6bb3397d15ce63b371744d1ba67f76b9e45` |
| `snippets/relate-wasm-19215b5d5f97ddd6/js/opfs.js` | package tarball | `493a1c8d8a761ead191addd9701a2dd15276db250cda2323ad3659c1c9c7474e` |
| `LICENSE` | `LICENSE` in the repository at tag `v1.3.0` (the package ships no licence file) | `ac87d12e27d69f09130a7b4178e48e995ab131e4b476aa188e58ffac7ed7fab3` |
| `THIRDPARTY-NOTICES.md` | `THIRDPARTY-NOTICES.md` asset of the v1.3.0 release (the package ships no notices file) | `d81c94a78eeb4b2bba3052cb3740bdd2f234b377f8063ad4ae59816af1718172` |

The package tarball has SHA-256
`e80b83cb34bd973a0f83dcc73e0ffbe5d68d54a9af868aee5fda083c6c6b2093`.

The files were placed with `python -m tracehound.report.wasm <package dir>`,
which checks the licence and notices before copying. That command replaces
this folder, so this file is added again after it runs.
