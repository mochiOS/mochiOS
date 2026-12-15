#!/usr/bin/env python3
"""Add capabilities to one binary entry of a package manifest.

Development autorun images need a few extra grants for the test chain. This
rewrites a copy of the manifest text without changing any other entry, so the
normal manifest binding and verification still run on the result.
"""

import argparse
from pathlib import Path
import re

CAPABILITY = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")
BLOCK = "[[binary]]"


def extend(text, binary, capabilities, clear_profile=False):
    lines = text.splitlines()
    try:
        start = next(
            index
            for index, line in enumerate(lines)
            if line.strip() == f'path = "{binary}"'
        )
    except StopIteration:
        raise ValueError(f"binary not found in manifest: {binary}") from None
    # The entry may declare requires or capability_profile before path, so
    # operate on the whole [[binary]] block, not from the path line onward.
    block_start = 0
    for index in range(start - 1, -1, -1):
        if lines[index].strip() == BLOCK:
            block_start = index + 1
            break
    block_end = len(lines)
    for index in range(start + 1, len(lines)):
        if lines[index].strip() == BLOCK:
            block_end = index
            break
    block = lines[block_start:block_end]
    wanted = []
    for capability in capabilities:
        if CAPABILITY.fullmatch(capability) is None:
            raise ValueError(f"invalid capability: {capability!r}")
        if capability not in wanted:
            wanted.append(capability)

    requires = next(
        (index for index, line in enumerate(block) if line.strip().startswith("requires =")),
        None,
    )
    if requires is None:
        block.insert(1, "requires = [" + ", ".join(f'"{c}"' for c in wanted) + "]")
    else:
        first = requires
        end = first
        while end < len(block) and "]" not in block[end]:
            end += 1
        if end == len(block):
            raise ValueError(f"unterminated requires array for {binary}")
        existing = re.findall(r'"([^"]+)"', "\n".join(block[first:end + 1]))
        merged = existing + [c for c in wanted if c not in existing]
        joined = ", ".join(f'"{c}"' for c in merged)
        if first == end:
            prefix = block[first][: block[first].index("requires =")]
            block[first:end + 1] = [f"{prefix}requires = [{joined}]"]
        else:
            indent = "    "
            block[first:end + 1] = (
                ["requires = ["]
                + [f'{indent}"{c}",' for c in merged]
                + ["]"]
            )
    if clear_profile:
        # An unresolved profile is rejected by installed_image::select. The
        # development image resolves it to "no additional grants" by keeping
        # only the explicit requires list.
        block = [line for line in block if not line.strip().startswith("capability_profile =")]
    lines[block_start:block_end] = block
    return "\n".join(lines) + ("\n" if text.endswith("\n") else "")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--capability", action="append", default=[])
    parser.add_argument(
        "--clear-profile",
        action="store_true",
        help="drop the unresolved capability_profile of this binary",
    )
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    if not arguments.capability and not arguments.clear_profile:
        parser.error("at least one --capability or --clear-profile is required")
    text = arguments.manifest.read_text(encoding="utf-8")
    result = extend(text, arguments.binary, arguments.capability, arguments.clear_profile)
    arguments.output.write_text(result, encoding="utf-8")
    print(arguments.output)


if __name__ == "__main__":
    main()
