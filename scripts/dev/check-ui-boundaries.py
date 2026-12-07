#!/usr/bin/env python3
"""Check UI framework dependency boundaries without building or running a GUI."""

from pathlib import Path
import re
import sys
import tomllib


def source_issues(project: Path) -> list[str]:
    """Reject Rust module imports that reach outside the owning project."""
    issues = []
    for source in (project / "src").rglob("*.rs"):
        text = source.read_text()
        targets = re.findall(r'#\[path\s*=\s*"([^"]+)"\]', text)
        targets += re.findall(r'include(?:_str|_bytes)?!\(\s*"([^"]+\.rs)"', text)
        for target in targets:
            if not (source.parent / target).resolve().is_relative_to(project.resolve()):
                issues.append(f"{source}: external Rust source import: {target}")
    return issues


def dependency_issues(project: Path, root: Path, *, viewkit: bool = False) -> list[str]:
    """Reject framework dependencies on application implementations or services."""
    issues = []

    def visit(table):
        for key, value in table.items():
            if not isinstance(value, dict):
                continue
            if key in ("dependencies", "dev-dependencies", "build-dependencies"):
                for name, dependency in value.items():
                    if viewkit and name == "mochios-appcore":
                        issues.append(f"{project}: ViewKit depends on AppCore")
                    if not isinstance(dependency, dict):
                        continue
                    package = dependency.get("package", name)
                    if viewkit and name != "mochios-appcore" and package == "mochios-appcore":
                        issues.append(f"{project}: ViewKit depends on AppCore")
                    if "path" in dependency:
                        target = (project / dependency["path"]).resolve()
                        if any(target.is_relative_to((root / area).resolve())
                               for area in ("applications", "services")):
                            issues.append(f"{project}: framework depends on {target}")
            else:
                visit(value)

    manifest = (project / "Cargo.toml").read_text()
    # Cargo accepts TOML 1.1 multiline inline tables; Python 3.12's tomllib
    # supports 1.0. Normalize only those tables for this read-only check.
    manifest = re.sub(
        r"\{[^{}]*\}",
        lambda match: re.sub(r",\s*\}$", " }", match[0].replace("\n", " ")),
        manifest,
    )
    visit(tomllib.loads(manifest))
    return issues



# Match literals as units so strings, examples, and their braces cannot change
# the scope of a test item. Rust block comments can nest.
RUST_TOKEN = re.compile(
    r'//[^\n]*|/\*|[bc]?r(?P<hashes>\#*)".*?"(?P=hashes)'
    r'|[bc]?"(?:\\.|[^"\\])*"|[b]?\'(?:\\.|[^\\\'])\'|::|\w+|\S',
    re.DOTALL,
)
COMMENT_BOUNDARY = re.compile(r"/\*|\*/")
TEST_ATTRIBUTE = ("#", "[", "cfg", "(", "test", ")", "]")
TEST_FILE_ATTRIBUTE = ("#", "!", *TEST_ATTRIBUTE[1:])
TEST_FUNCTION_ATTRIBUTE = ("#", "[", "test", "]")
FIXED_THEMES = {"LIGHT", "DARK", "MATERIAL_LIGHT", "MATERIAL_DARK"}


def rust_tokens(source: str):
    """Yield source tokens and offsets outside comments and literals."""
    position = 0
    while (match := RUST_TOKEN.search(source, position)) is not None:
        token = match[0]
        position = match.end()
        if token == "/*":
            depth = 1
            while depth and (edge := COMMENT_BOUNDARY.search(source, position)) is not None:
                depth += 1 if edge[0] == "/*" else -1
                position = edge.end()
            if depth:
                return
        elif not token.startswith("//"):
            if '"' not in token and "'" not in token:
                yield token, match.start()


def test_item_end(tokens: tuple[str, ...], index: int) -> int:
    """Return the end of one item marked with #[cfg(test)]."""
    stack = []
    for index in range(index, len(tokens)):
        token = tokens[index]
        if token in ("(", "{", "["):
            stack.append(token)
        elif token in (")", "}", "]") and stack:
            opening = stack.pop()
            if not stack and opening == "{":
                return index + 1
        elif token == ";" and not stack:
            return index + 1
    return len(tokens)


def fixed_theme_issues(project: Path) -> list[str]:
    """Require normal application views to use the configured theme."""
    issues = []
    for path in sorted((project / "src").rglob("*.rs")):
        source = path.read_text()
        entries = tuple(rust_tokens(source))
        tokens = tuple(token for token, _ in entries)
        if tokens[:len(TEST_FILE_ATTRIBUTE)] == TEST_FILE_ATTRIBUTE:
            continue
        index = 0
        while index < len(tokens):
            if tokens[index:index + len(TEST_ATTRIBUTE)] == TEST_ATTRIBUTE:
                index = test_item_end(tokens, index + len(TEST_ATTRIBUTE))
                continue
            if tokens[index:index + len(TEST_FUNCTION_ATTRIBUTE)] == TEST_FUNCTION_ATTRIBUTE:
                index = test_item_end(tokens, index + len(TEST_FUNCTION_ATTRIBUTE))
                continue
            if tokens[index:index + 2] == ("Theme", "::"):
                match = tokens[index + 2:index + 3]
                if match and match[0] in FIXED_THEMES:
                    line = source.count("\n", 0, entries[index][1]) + 1
                    issues.append(f"{path}:{line}: fixed theme {match[0]} in application source; use the current theme")
            index += 1
    return issues


def application_theme_issues(root: Path) -> list[str]:
    manifest = root / "mdp.workspace.toml"
    if not manifest.is_file():
        return []
    issues = []
    seen = set()
    for project in tomllib.loads(manifest.read_text()).get("projects", ()):
        relative = Path(project["path"])
        if relative.parts[:1] == ("applications",) and relative not in seen:
            issues += fixed_theme_issues(root / relative)
            seen.add(relative)
    return issues


def audit(root: Path) -> list[str]:
    """Check framework direction, source isolation and mirrored elevation data."""
    issues = []
    for relative in ("libraries/viewkit", "tools/devkit/crates/appcore"):
        project = root / relative
        issues += dependency_issues(project, root, viewkit=relative == "libraries/viewkit")
        issues += source_issues(project)
    issues += source_issues(root / "services/compositor")
    issues += application_theme_issues(root)
    elevation = "src/theme/window_elevation.rs"
    if ((root / "libraries/viewkit" / elevation).read_bytes()
            != (root / "services/compositor/src/window_elevation.rs").read_bytes()):
        issues.append("ViewKit/compositor window elevation copies differ")
    return issues


if __name__ == "__main__":
    failures = audit(Path(__file__).resolve().parents[2])
    if failures:
        print("\n".join(failures), file=sys.stderr)
        sys.exit(1)
    print("UI dependency boundaries, application theme selection, and window elevation: OK")
