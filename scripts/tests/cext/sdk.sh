#!/usr/bin/env bash
# Exercise the exported files outside the source tree and its Cargo patches.
set -euo pipefail
cd "$(dirname "$0")/../../.."
tmp=$(mktemp -d)
trap 'rm -rf -- "$tmp"' EXIT
bash cexts/cext export "$tmp/sdk"
jq -r '.exports[] | select(.area=="sdk") | .destination | ltrimstr("cexts/")' \
    cexts/mdp.recipe.json | LC_ALL=C sort > "$tmp/expected"
find "$tmp/sdk" -type f -printf '%P\n' | LC_ALL=C sort > "$tmp/actual"
diff -u "$tmp/expected" "$tmp/actual"
test -x "$tmp/sdk/cext"
cd "$tmp"
export CARGO_NET_OFFLINE=true
cargo test --manifest-path sdk/Cargo.toml -p cext --features host-test --lib --tests
cargo test --manifest-path sdk/Cargo.toml -p protected
if sdk/cext new cext 2>/dev/null || test -e cext; then
    echo "project name collides with the SDK" >&2
    exit 1
fi
sdk/cext new sensor
grep -Fq '[dependencies.cext]' sensor/Cargo.toml
grep -Fq 'use cext::{' sensor/src/main.rs
test ! -e sensor/manifest.toml
sed -i 's/version = 1)/version = 1, init = Echo(77))/;s/struct Echo;/struct Echo(u64);/;s/ECHO => {/ECHO if self.0 == ECHO.code() => {/' sensor/src/main.rs
sdk/cext test sensor
(cd sensor && ../sdk/cext test --filter echo)
sdk/cext test sdk/examples/echo
sdk/cext test sdk/examples/readonly
if sdk/cext test sensor --filter missing >missing.log 2>&1; then
    echo "empty test selection accepted" >&2
    exit 1
fi
grep -Fq 'no tests ran' missing.log
sdk/cext build sensor output
grep -Fq 'org.mochios.transport.named.org.example.sensor.v1' output/sensor.cext/manifest.toml
for slot in 4 63; do
    sdk/cext new "fixed$slot" --slot "$slot"
    sdk/cext build "fixed$slot" output
    grep -Fq "org.mochios.transport.device$slot.v1" "output/fixed$slot.cext/manifest.toml"
done
sdk/cext build sdk/examples/echo output
sdk/cext build sdk/examples/readonly output
sdk/cext check output
sdk/cext index output > boot.index
test -s boot.index
sdk/cext index output -o from-file.index
cmp boot.index from-file.index
if sdk/cext new invalid-slot --slot 64 2>/dev/null; then
    echo "invalid slot accepted" >&2
    exit 1
fi
if sdk/cext new sensor --slot 1 2>/dev/null; then
    echo "existing project was overwritten" >&2
    exit 1
fi
mkdir invalid
cp -r output/echo.cext output/readonly.cext invalid/
sed -i 's/stage = "boot"/stage = "runtime"/' invalid/echo.cext/manifest.toml
if sdk/cext check invalid 2>/dev/null; then
    echo "required service omitted from mixed boot index" >&2
    exit 1
fi
if sdk/cext index invalid >/dev/null 2>&1; then
    echo "changed stage indexed" >&2
    exit 1
fi
sed -i 's/stage = "runtime"/stage = "boot"/;s/required = true/required = false/' invalid/echo.cext/manifest.toml
if sdk/cext check invalid 2>/dev/null; then
    echo "changed service declaration accepted" >&2
    exit 1
fi
if sdk/cext package invalid/echo.cext/manifest.toml output/target/x86_64-unknown-none/release/echo invalid.mcx 2>/dev/null; then
    echo "changed service declaration packaged" >&2
    exit 1
fi
cat >> sensor/src/main.rs <<'RS'

#[cext::test]
fn deliberate_failure(_: &mut cext::TestHost<Echo>) {
    panic!("host failure reached");
}
RS
if sdk/cext test sensor >failed.log 2>&1; then
    echo "failing host test accepted" >&2
    exit 1
fi
grep -Fq 'host failure reached' failed.log
sdk/cext build sensor output
# Both host and target require a const service initializer.
sed -i 's/init = Echo(77)/init = create_echo()/' sensor/src/main.rs
echo 'fn create_echo() -> Echo { Echo(77) }' >> sensor/src/main.rs
if sdk/cext test sensor --filter echo >initializer.log 2>&1; then
    echo "non-const service initializer accepted" >&2
    exit 1
fi
grep -Fq 'non-const function' initializer.log
sed -i 's/^fn create_echo()/const fn create_echo()/' sensor/src/main.rs
sdk/cext test sensor --filter echo
cp output/sensor.cext/manifest.toml sensor/
if sdk/cext build sensor output 2>/dev/null; then
    echo "duplicate declaration accepted" >&2
    exit 1
fi
cp -r output/echo.cext output/repeated.cext
if sdk/cext check output 2>/dev/null; then
    echo "duplicate provider accepted" >&2
    exit 1
fi
echo "PASS CEXT SDK export, project generation, build and boot index"
