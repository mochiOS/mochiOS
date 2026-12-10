# Application distribution

`build/application-sets.toml` defines which application bundles are built into
an image. After changing it, regenerate the committed mmake targets with:

```sh
python3 scripts/mmake/image-applications.py --root . --makefile > build/mmake/application-sets.mk
mmake image-applications-test
```

The normal `mmake image` / `mmake run` image includes Binder, Settings, Files,
Terminal, AppStore, DiskUtility, Viewer, Fonts, SystemMonitor and Keychain.
Only this set is a native application prerequisite of normal image staging.

Terra, Edit, Calendar, Mail and Calculator are designated for AppStore delivery.
Neither their application bundles nor their built-in package verification records
are added to normal or installer images. This change does not implement downloads,
change package signatures, or build Terra's vendored browser engine.

`mmake installer-image` builds the System set plus Installer.app into
`out/installer-artifacts/disk.img`. Its staging, partition images, ESP and disk
image use a separate `out/mmake/installer/` tree. The image uses the existing boot
and partition formats. It omits `/system/.installed`, so the existing first-boot
service-manager flow starts Installer after Binder. Normal OS staging retains
that marker and contains no Installer bundle or Installer verification record.

This application split does not enable Installer's disabled native write backend
or add an authenticated installation payload. Building installation media is not
a claim that disk installation has been enabled. Shared legal documents remain
available under `/system/resources/legal` in both image variants.

`test.app` is a development application, excluded from both distribution images.
Explicit application build targets and the Linux UI preview remain available;
`mmake apps` continues to build the existing all-application developer set.

## Application package projects (`mochios-package.toml`)

`docs/development/app-distribution.md` defines the shared project format used by
`mpack project` and `mochipkg.py`. A project directory contains the project
configuration, the payload sources and, optionally, the build inputs:

```toml
format = 1

[package]
id = "org.mochios.hello"
name = "hello"
version = "1.0.0"
vendor = "mochiOS Project"
kind = "binary"              # "binary" or "application"
architecture = "x86_64"
abi = "mochios-1"

[build]
source = "hello.c"
output = "hello"
command = ["clang", "-O2", "-o", "{output}", "{source}"]

[[payload]]
source = "hello"
path = "/bin/hello"
mode = "0755"
binary = true
requires = ["process.basic"]

[release]
repository = "mochiOS/app-distribution-test"
tag = "v{version}"
asset = "{id}-{version}-{architecture}.mpkg"
```

The project format is validated strictly. Unknown keys, a missing or duplicate
payload path, a payload source that is not an existing regular file, a mode
outside `0o001`-`0o777`, a relative payload path, a path outside the install
roots, a path that is both a file and a directory, and `requires` without
`binary = true` are all rejected.

Payload mapping follows the signed manifest rules in `docs/mpkg.md`:

| Project kind | `[[payload]].path` | MPKG entry | `[[file]].path` |
| --- | --- | --- | --- |
| `binary` | `/bin/hello` | `payload/root/bin/hello` | `$/hello` |
| `binary` | `/libraries/libfoo.so` | `payload/root/libraries/libfoo.so` | `/libraries/libfoo.so` |
| `application` | `/applications/Hello.app/entry.elf` | `payload/bundle/entry.elf` | `$/entry.elf` |

`application` payloads must live under `/applications/<package.name>.app/`.
The first payload with `binary = true` becomes `[application].entry`; an
`appicon.png` payload is also recorded as `[application].icon`. Every payload
with `binary = true` is emitted as a `[[binary]]` entry carrying its `requires`
list.

### Local CLI

```sh
mpack project --config mochios-package.toml --output dist/hello-unsigned.mpkg

python3 scripts/distribution/mochipkg.py build  --config mochios-package.toml --sdk /path/to/sdk
python3 scripts/distribution/mochipkg.py pack   --config mochios-package.toml \
  --elf hello --output dist/hello-unsigned.mpkg
python3 scripts/distribution/mochipkg.py sign   --input dist/hello-unsigned.mpkg \
  --certificate developer.cert --key developer.key --output dist/hello-signed.mpkg
python3 scripts/distribution/mochipkg.py verify --package dist/hello-signed.mpkg \
  --root-public-key root.pub
python3 scripts/distribution/mochipkg.py release --config mochios-package.toml \
  --package dist/hello-signed.mpkg --output dist/release
```

`build` requires `--sdk` (or `MOCHIOS_SDK`) and prepends `<sdk>/bin` and
`<sdk>/usr/bin` to `PATH`. `pack` requires `--elf` to be one of the declared
payload sources. `MOCHIOS_MPACK` and `MOCHIOS_MSIGN` select non-default tool
paths. `verify` uses `SOURCE_DATE_EPOCH` or the current time when `--unix-time`
is omitted, because `msign` requires an explicit verification time.

`release` writes the deterministic asset set:

```text
<package.id>-<version>-<architecture>.mpkg
<package.id>-<version>-<architecture>.mpkg.sha256
release.json
```

`release.json` uses `format = 1` and records the package metadata, SHA-256,
size, tag, asset name, required capabilities and `min_os_version`
(`MOCHIOS_MIN_OS_VERSION`, default `0.0.0`). When `--base-url` is given, the
download and checksum URLs are included.

### CI workflow

`.github/workflows/package-distribution.yml` runs on `workflow_dispatch` and on
`package-test-v*` tags. It builds `mpack` and `msign` from `tools/devkit`, runs
the `mpack` tests, compiles the small host smoke payload in
`scripts/distribution/ci/`, and then packs, signs, verifies and prepares the
release asset set with `mochipkg.py`. The asset set is uploaded as a workflow
artifact.

Signing material defaults to the public development fixture in
`tools/devkit/fixtures/development/`. `MOCHIOS_TEST_CERTIFICATE`,
`MOCHIOS_TEST_SIGNING_KEY` and `MOCHIOS_TEST_ROOT_PUBLIC_KEY` override it and may
be either an existing file path or the literal file contents. These are test
identities only; the workflow never requests or uses a production key.

Publishing uses the GitHub Release API with `GITHUB_TOKEN` and the workflow's
explicit `contents: write` permission. It targets `mochiOS/app-distribution-test`
by default and can be overridden with the `DISTRIBUTION_REPOSITORY` repository
variable. Publishing runs on tag pushes or when the `publish` dispatch input is
enabled. If the repository does not exist or the token cannot access it, the
publish step fails explicitly; a successful signature verification is never
reported as a successful publication.

### Not provided yet

- The real `mochiOS/app-distribution-test` repository and any production
  distribution repository. The workflow's publish step fails until one exists
  and is accessible.
- Production signing keys or production Root trust. Only the public development
  fixture is wired in.
- A mochiOS SDK in CI. The workflow compiles its smoke payload with the host C
  compiler and exercises packaging/signing/verification, not guest execution.
  The guest-side build and QEMU tests remain separate work.
