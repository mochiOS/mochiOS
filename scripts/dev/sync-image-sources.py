#!/usr/bin/env python3
"""Materialize the exact project commits recorded by this OS checkout."""
import concurrent.futures
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET


def git(path, *args):
    return subprocess.check_output(["git", "-C", path, *args])


def sync(root, entry):
    relative, url, revision = entry
    path = root / relative
    path.mkdir(parents=True, exist_ok=True)
    if (path / ".git").exists():
        if Path(git(path, "rev-parse", "--show-toplevel").decode().strip()).resolve() != path:
            raise ValueError(f"{relative}: unexpected repository")
        head = subprocess.run(["git", "-C", path, "rev-parse", "--verify", "-q", "HEAD"],
                              stdout=subprocess.PIPE, check=False)
        if head.returncode == 0:
            if head.stdout.decode().strip() != revision:
                raise ValueError(f"{relative}: checkout differs from the pinned revision; use a fresh checkout")
            return
    else:
        if any(path.iterdir()):
            raise ValueError(f"{relative}: existing directory is not an empty checkout")
        git(path, "init", "-q")
        git(path, "remote", "add", "origin", url)
    if git(path, "remote", "get-url", "origin").decode().strip() != url:
        raise ValueError(f"{relative}: unexpected origin")
    git(path, "fetch", "--quiet", "--no-tags", "--depth=1", "origin", revision)
    git(path, "checkout", "--quiet", "--detach", revision)


def main():
    root = Path(__file__).resolve().parents[2]
    projects = ET.parse(root / "default.xml").getroot()
    remotes = {r.attrib["name"]: r.attrib["fetch"] for r in projects.findall("remote")}
    default = projects.find("default").attrib["remote"]
    links = {}
    for record in git(root, "ls-tree", "-rz", "HEAD").split(b"\0"):
        if record.startswith(b"160000 commit "):
            metadata, path = record.split(b"\t", 1)
            links[path.decode()] = metadata.split()[2].decode()
    entries = []
    for project in projects.findall("project"):
        path = project.attrib.get("path", project.attrib["name"])
        base = remotes[project.attrib.get("remote", default)]
        entries.append((path, base.rstrip("/") + "/" + project.attrib["name"] + ".git", links.pop(path)))
    if links:
        raise ValueError(f"Git projects missing from default.xml: {sorted(links)}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda entry: sync(root, entry), entries))
    print(f"Verified {len(entries)} pinned source repositories.")


if __name__ == "__main__":
    main()
