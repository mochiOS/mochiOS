#!/usr/bin/env python3
"""Minimal GitHub Releases-compatible HTTP source for package tests.

The guest ``pkg`` client discovers releases through
``<base-url>/<owner>/<repo>/releases.atom`` and downloads
``<base-url>/<owner>/<repo>/releases/download/<tag>/<asset>``.  This server
answers exactly those routes (plus repository-less aliases for host tooling)
from a directory of releases:

    <release-dir>/v1.0.0/org.mochios.hello-1.0.0-x86_64.mpkg
    <release-dir>/v1.0.0/org.mochios.hello-1.0.0-x86_64.mpkg.sha256
    <release-dir>/v1.0.0/release.json
    <release-dir>/v2.0.0/...

Every ``<asset>.sha256`` sidecar is checked against the served bytes at
startup, so the mock cannot silently serve a mismatched checksum.

Important: plain HTTP is for host-side tooling and download tests only.  The
guest ``pkg`` path only accepts HTTPS, and the image must be built with the
test Web PKI trust root and a matching server certificate for that.  See
``docs/testing/package-distribution.md``.
"""

import argparse
from dataclasses import dataclass, field
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import signal
import ssl
import sys
import threading
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

ATOM = "http://www.w3.org/2005/Atom"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

CONTENT_TYPES = {
    ".atom": "application/atom+xml; charset=utf-8",
    ".mpkg": "application/octet-stream",
    ".sha256": "text/plain; charset=utf-8",
    ".json": "application/json",
}

DEFAULT_UPDATED = "2026-01-01T00:00:00Z"
_SAFE_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def version_key(tag):
    """Order ``v1.10.0`` after ``v1.9.0`` instead of lexicographically."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part)
        for part in re.findall(r"\d+|[A-Za-z]+", tag)
    )


def digest(data):
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Release:
    tag: str
    assets: dict = field(default_factory=dict)
    updated: str = DEFAULT_UPDATED
    body: str = ""


class ReleaseSite:
    """Route releases by URL path; independent of sockets so it is testable."""

    def __init__(self, releases, owner="mochiOS", repo="app-distribution-test",
                 base_url="https://github.com"):
        for name, value in (("owner", owner), ("repo", repo)):
            if not isinstance(value, str) or not _SAFE_TOKEN.fullmatch(value):
                raise ValueError(f"invalid {name}: {value!r}")
        if not releases:
            raise ValueError("at least one release is required")
        tags = [release.tag for release in releases]
        if len(tags) != len(set(tags)):
            raise ValueError("duplicate release tag")
        for release in releases:
            if not _SAFE_TOKEN.fullmatch(release.tag):
                raise ValueError(f"invalid release tag: {release.tag!r}")
            for asset in release.assets:
                if not _SAFE_TOKEN.fullmatch(asset):
                    raise ValueError(f"invalid asset name: {asset!r}")
        self.owner = owner
        self.repo = repo
        self.base_url = base_url.rstrip("/")
        self.releases = sorted(releases, key=lambda release: version_key(release.tag), reverse=True)

    def prefix(self):
        return f"/{self.owner}/{self.repo}"

    def atom(self):
        ET.register_namespace("", ATOM)
        feed = ET.Element(f"{{{ATOM}}}feed", {XML_LANG: "en-US"})
        ET.SubElement(feed, f"{{{ATOM}}}id").text = (
            f"tag:github.com,2008:{self.prefix()}/releases"
        )
        ET.SubElement(
            feed, f"{{{ATOM}}}link",
            {"type": "text/html", "rel": "alternate", "href": f"{self.base_url}{self.prefix()}/releases"},
        )
        ET.SubElement(
            feed, f"{{{ATOM}}}link",
            {"type": "application/atom+xml", "rel": "self", "href": f"{self.base_url}{self.prefix()}/releases.atom"},
        )
        ET.SubElement(feed, f"{{{ATOM}}}title").text = f"Release notes from {self.repo}"
        ET.SubElement(feed, f"{{{ATOM}}}updated").text = max(
            (release.updated for release in self.releases), default=DEFAULT_UPDATED
        )
        for release in self.releases:
            entry = ET.SubElement(feed, f"{{{ATOM}}}entry")
            ET.SubElement(entry, f"{{{ATOM}}}id").text = (
                f"tag:github.com,2008:Repository/{self.repo}/{release.tag}"
            )
            ET.SubElement(entry, f"{{{ATOM}}}updated").text = release.updated
            ET.SubElement(
                entry, f"{{{ATOM}}}link",
                {"rel": "alternate", "type": "text/html",
                 "href": f"{self.base_url}{self.prefix()}/releases/tag/{release.tag}"},
            )
            ET.SubElement(entry, f"{{{ATOM}}}title").text = release.tag
            ET.SubElement(entry, f"{{{ATOM}}}content", {"type": "html"}).text = (
                release.body or f"<p>{release.tag}</p>"
            )
            author = ET.SubElement(entry, f"{{{ATOM}}}author")
            ET.SubElement(author, f"{{{ATOM}}}name").text = self.owner
        return ET.tostring(feed, encoding="utf-8", xml_declaration=True)

    def lookup(self, path):
        """Return ``(status, content_type, body)`` for one request path."""
        if not isinstance(path, str):
            return 400, "text/plain; charset=utf-8", b"invalid path\n"
        path = path.split("?", 1)[0].split("#", 1)[0]
        if len(path) > 2048 or "\\" in path or "\0" in path:
            return 400, "text/plain; charset=utf-8", b"invalid path\n"
        segments = path.split("/")
        if any(segment in (".", "..") for segment in segments):
            return 400, "text/plain; charset=utf-8", b"invalid path\n"
        if any(seg.lower().startswith(("http:", "https:")) for seg in segments):
            return 400, "text/plain; charset=utf-8", b"invalid path\n"
        prefix = self.prefix()
        stripped = path[len(prefix):] if path == prefix or path.startswith(prefix + "/") else path
        if stripped == "/releases.atom":
            return 200, CONTENT_TYPES[".atom"], self.atom()
        match = re.fullmatch(r"/releases/download/([^/]+)/([^/]+)", stripped)
        if match:
            tag, asset = match.groups()
            for release in self.releases:
                if release.tag == tag and asset in release.assets:
                    data = release.assets[asset]
                    suffix = Path(asset).suffix.lower()
                    return 200, CONTENT_TYPES.get(suffix, "application/octet-stream"), data
            return 404, "text/plain; charset=utf-8", b"release asset not found\n"
        return 404, "text/plain; charset=utf-8", b"not found\n"


def load_release_directory(root, owner="mochiOS", repo="app-distribution-test",
                           base_url="https://github.com"):
    """Load ``<root>/<tag>/`` directories and verify every ``.sha256`` sidecar."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"release directory does not exist: {root}")
    releases = []
    for directory in sorted(path for path in root.iterdir() if path.is_dir()):
        if directory.name.startswith("."):
            continue
        assets = {}
        for file in sorted(path for path in directory.iterdir() if path.is_file()):
            if file.name.startswith("."):
                continue
            assets[file.name] = file.read_bytes()
        if not any(name.endswith(".mpkg") for name in assets):
            continue
        for name, data in assets.items():
            if not name.endswith(".sha256"):
                continue
            target = name[: -len(".sha256")]
            if target not in assets:
                raise ValueError(f"{directory.name}: checksum without asset: {name}")
            expected = data.decode("ascii", errors="replace").split()[0].lower()
            actual = digest(assets[target])
            if expected != actual:
                raise ValueError(
                    f"{directory.name}/{target}: checksum mismatch "
                    f"(expected {expected}, actual {actual})"
                )
        releases.append(Release(directory.name, assets))
    if not releases:
        raise ValueError(f"no releases with an .mpkg found under {root}")
    return ReleaseSite(releases, owner, repo, base_url)


def create_server(site, host="127.0.0.1", port=0, tls=None):
    """Create a :class:`ThreadingHTTPServer` bound to ``site``."""
    class Handler(_ReleaseHandler):
        pass

    Handler.site = site
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    if tls is not None:
        certificate, key = tls
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def parse_range(value, size):
    """Parse one ``bytes=`` range; return the inclusive ``(start, end)``.

    Only a single range is supported.  Multiple ranges are rejected so the
    mock never silently serves something different from what was requested.
    """
    if size <= 0:
        raise ValueError("empty body has no ranges")
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", (value or "").strip())
    if not match:
        raise ValueError("unsupported range")
    first, last = match.groups()
    if first == "" and last == "":
        raise ValueError("empty range")
    if first == "":
        suffix = int(last)
        if suffix <= 0:
            raise ValueError("invalid suffix range")
        return max(0, size - suffix), size - 1
    start = int(first)
    if start >= size:
        raise ValueError("range starts past the end")
    end = int(last) if last else size - 1
    if end < start:
        raise ValueError("range ends before it starts")
    return start, min(end, size - 1)


class _ReleaseHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    site = None

    def do_GET(self):
        self._respond(head=False)

    def do_HEAD(self):
        self._respond(head=True)

    def _respond(self, head):
        status, content_type, body = self.site.lookup(self.path)
        total = len(body)
        headers = {
            "Content-Type": content_type,
            "Connection": "close",
            "Accept-Ranges": "bytes",
        }
        range_header = self.headers.get("Range")
        if status == 200 and range_header:
            try:
                start, end = parse_range(range_header, total)
            except ValueError:
                # 416 carries the full extent so a client can restart.
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.send_header("Connection", "close")
                self.end_headers()
                return
            body = body[start:end + 1]
            headers["Content-Range"] = f"bytes {start}-{end}/{total}"
            status = 206
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def log_message(self, format, *args):
        print(f"mock-release-server: {self.address_string()} {format % args}", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--release-dir", type=Path, required=True)
    parser.add_argument("--owner", default="mochiOS")
    parser.add_argument("--repo", default="app-distribution-test")
    parser.add_argument("--base-url", default="https://github.com")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    args = parser.parse_args(argv)
    tls = None
    if args.tls_cert or args.tls_key:
        if not (args.tls_cert and args.tls_key):
            parser.error("--tls-cert and --tls-key must be given together")
        tls = (args.tls_cert, args.tls_key)
    site = load_release_directory(args.release_dir, args.owner, args.repo, args.base_url)
    server = create_server(site, args.host, args.port, tls)
    scheme = "https" if tls else "http"
    url = f"{scheme}://{args.host}:{server.server_address[1]}"
    print(f"mock-release-server: listening on {url}", flush=True)
    if args.ready_file:
        args.ready_file.write_text(url + "\n", encoding="ascii")
    stop = threading.Event()

    def interrupted(_signum, _frame):
        stop.set()

    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    server.timeout = 0.2
    try:
        while not stop.is_set():
            server.handle_request()
    finally:
        server.server_close()
    return 0


class SiteTests(unittest.TestCase):
    def site(self):
        return ReleaseSite(
            [
                Release("v1.0.0", {"hello-1.0.0.mpkg": b"one", "hello-1.0.0.mpkg.sha256": b"x"}),
                Release("v1.10.0", {"hello-1.10.0.mpkg": b"two", "release.json": b"{}"}),
            ]
        )

    def test_atom_parses_and_lists_newest_first(self):
        site = self.site()
        feed = ET.fromstring(site.atom())
        entries = feed.findall(f"{{{ATOM}}}entry")
        self.assertEqual([entry.find(f"{{{ATOM}}}title").text for entry in entries], ["v1.10.0", "v1.0.0"])
        links = [entry.find(f"{{{ATOM}}}link").get("href") for entry in entries]
        self.assertEqual(links[0], "https://github.com/mochiOS/app-distribution-test/releases/tag/v1.10.0")

    def test_lookup_serves_assets_and_aliases(self):
        site = self.site()
        prefix = "/mochiOS/app-distribution-test"
        for path in (
            f"{prefix}/releases.atom",
            "/releases.atom",
        ):
            status, content_type, body = site.lookup(path)
            self.assertEqual(status, 200)
            self.assertIn("atom", content_type)
            self.assertIn(b"v1.10.0", body)
        for path in (
            f"{prefix}/releases/download/v1.0.0/hello-1.0.0.mpkg",
            "/releases/download/v1.0.0/hello-1.0.0.mpkg",
        ):
            self.assertEqual(site.lookup(path), (200, "application/octet-stream", b"one"))
        self.assertEqual(
            site.lookup(f"{prefix}/releases/download/v1.10.0/release.json")[1],
            "application/json",
        )

    def test_lookup_rejects_unknown_and_unsafe_paths(self):
        site = self.site()
        for path, expected in (
            ("/releases/download/v9.9.9/hello-1.0.0.mpkg", 404),
            ("/releases/download/v1.0.0/other.mpkg", 404),
            ("/other/repo/releases.atom/extra", 404),
            # Not percent-decoded: it stays an unknown asset name.
            ("/releases/download/v1.0.0/..%2Fx", 404),
            ("/releases/download/../x", 400),
            ("/releases\\download\\v1.0.0\\x", 400),
            ("/" + "a" * 3000, 400),
        ):
            with self.subTest(path=path):
                self.assertEqual(site.lookup(path)[0], expected)
        self.assertEqual(site.lookup(None)[0], 400)

    def test_version_ordering_is_numeric(self):
        self.assertGreater(version_key("v1.10.0"), version_key("v1.9.0"))
        self.assertGreater(version_key("v2.0.0"), version_key("v1.99.0"))

    def test_invalid_sites_are_rejected(self):
        release = Release("v1", {"a.mpkg": b"x"})
        for kwargs in (
            {"owner": "bad/owner"},
            {"repo": ""},
            {"releases": [release, release]},
            {"releases": [Release("bad tag", {})]},
            {"releases": [Release("v1", {"../evil": b"x"})]},
        ):
            arguments = {"releases": [release], **kwargs}
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                ReleaseSite(**arguments)


class DirectoryTests(unittest.TestCase):
    def write_release(self, root, tag, payload=b"mpkg", checksum=None):
        directory = root / tag
        directory.mkdir(parents=True)
        (directory / "hello.mpkg").write_bytes(payload)
        (directory / "hello.mpkg.sha256").write_text(
            (checksum or digest(payload)) + "  hello.mpkg\n", encoding="ascii"
        )
        (directory / "release.json").write_text("{}", encoding="ascii")

    def test_loads_and_verifies_checksums(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.write_release(root, "v1.0.0")
            self.write_release(root, "v2.0.0")
            (root / "notes").mkdir()
            site = load_release_directory(root)
            self.assertEqual([release.tag for release in site.releases], ["v2.0.0", "v1.0.0"])

    def test_rejects_bad_checksum_and_empty_directory(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(ValueError):
                load_release_directory(root)
            self.write_release(root, "v1.0.0", checksum="0" * 64)
            with self.assertRaisesRegex(ValueError, "checksum mismatch"):
                load_release_directory(root)

    def test_rejects_checksum_without_asset(self):
        import tempfile

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "v1.0.0"
            root.mkdir(parents=True)
            (root / "hello.mpkg").write_bytes(b"x")
            (root / "orphan.mpkg.sha256").write_text(digest(b"y") + "\n", encoding="ascii")
            with self.assertRaisesRegex(ValueError, "checksum without asset"):
                load_release_directory(Path(temporary))


class RangeTests(unittest.TestCase):
    def test_single_ranges(self):
        self.assertEqual(parse_range("bytes=0-9", 100), (0, 9))
        self.assertEqual(parse_range("bytes=10-", 100), (10, 99))
        self.assertEqual(parse_range("bytes=-10", 100), (90, 99))
        self.assertEqual(parse_range("bytes=90-200", 100), (90, 99))
        self.assertEqual(parse_range("bytes=-200", 100), (0, 99))

    def test_invalid_ranges(self):
        for value in ("", "bytes=", "bytes=100-", "bytes=9-1", "items=0-1", "bytes=0-1,4-5"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_range(value, 100)
        with self.assertRaises(ValueError):
            parse_range("bytes=0-1", 0)


class HttpTests(unittest.TestCase):
    def start(self, site):
        server = create_server(site, "127.0.0.1", 0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_serves_atom_asset_and_missing(self):
        site = ReleaseSite([Release("v1.0.0", {"hello.mpkg": b"package-bytes"})])
        base = self.start(site)
        with urllib.request.urlopen(base + "/mochiOS/app-distribution-test/releases.atom", timeout=5) as response:
            self.assertEqual(response.status, 200)
            self.assertIn(b"v1.0.0", response.read())
        with urllib.request.urlopen(base + "/releases/download/v1.0.0/hello.mpkg", timeout=5) as response:
            self.assertEqual(response.read(), b"package-bytes")
        request = urllib.request.Request(base + "/releases/download/v1.0.0/hello.mpkg", method="HEAD")
        with urllib.request.urlopen(request, timeout=5) as response:
            self.assertEqual(response.headers["Content-Length"], str(len(b"package-bytes")))
            self.assertEqual(response.headers["Accept-Ranges"], "bytes")
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(base + "/missing", timeout=5)
        self.assertEqual(error.exception.code, 404)

    def test_range_download_of_a_large_asset(self):
        chunk = 1024 * 1024
        payload = bytes(range(256)) * (3 * chunk // 256)  # 3 MiB
        site = ReleaseSite([Release("v1.0.0", {"large.mpkg": payload})])
        base = self.start(site)
        url = base + "/releases/download/v1.0.0/large.mpkg"

        def fetch(value=None):
            headers = {"Range": value} if value else {}
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.headers, response.read()

        status, _headers, body = fetch()
        self.assertEqual(status, 200)
        self.assertEqual(body, payload)
        assembled = b""
        for start in range(0, len(payload), chunk):
            end = min(start + chunk - 1, len(payload) - 1)
            status, headers, part = fetch(f"bytes={start}-{end}")
            self.assertEqual(status, 206)
            self.assertEqual(headers["Content-Range"], f"bytes {start}-{end}/{len(payload)}")
            assembled += part
        self.assertEqual(assembled, payload)
        status, headers, suffix = fetch("bytes=-1024")
        self.assertEqual(status, 206)
        self.assertEqual(headers["Content-Range"], f"bytes {len(payload) - 1024}-{len(payload) - 1}/{len(payload)}")
        self.assertEqual(suffix, payload[-1024:])
        for invalid in ("bytes=99999999-", "bytes=0-1,4-5"):
            with self.subTest(value=invalid), self.assertRaises(urllib.error.HTTPError) as error:
                fetch(invalid)
            self.assertEqual(error.exception.code, 416)
            self.assertEqual(error.exception.headers["Content-Range"], f"bytes */{len(payload)}")


if __name__ == "__main__":
    if sys.argv[1:]:
        raise SystemExit(main())
    unittest.main()
