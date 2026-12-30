"""Fetch a locked, static file:// Maven repository, or audit one without networking.

    python -I -B fetch_maven.py /path/to/empty/maven
    python -I -B fetch_maven.py /path/to/maven --verify-only

Python 3.10+, standard library only. The lock sits beside this script. Download
requires a new/empty destination. A failed partial tree is never a reuse source.
No Gradle installation, Gradle home, Android project, or user config is read.
"""
import argparse
import concurrent.futures
import hashlib
import http.client
import json
from pathlib import Path
import re
import ssl
import sys
import threading
import time

LOCK = Path(__file__).with_name("maven.lock.json")
REPOS = {
    "google": ("dl.google.com", "/dl/android/maven2/"),
    "central": ("repo.maven.apache.org", "/maven2/"),
}
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")
SUFFIXES = {".jar", ".aar", ".module", ".pom", ".zip", ".imy", ".so"}
CHUNK = 1024 * 1024


def load_lock():
    data = json.loads(LOCK.read_bytes())
    if data.get("format") != "kanamemory-public-maven-v1" or not data.get("artifacts"):
        raise ValueError("Missing or incompatible Maven lock")
    entries, paths = {}, set()
    for row in data["artifacts"]:
        group, name, version = row["gav"].split(":")
        filename = row["file"]
        parts = [*group.split("."), name, version, filename]
        if not all(SEGMENT.fullmatch(s) and ".." not in s and not s.endswith(".") for s in parts):
            raise ValueError(f"Bad Maven coordinate or filename: {row['gav']}")
        if (row["repo"] not in REPOS or Path(filename).suffix not in SUFFIXES
                or not filename.startswith((f"{name}-{version}.", f"{name}-{version}-"))
                or type(row["bytes"]) is not int or row["bytes"] <= 0
                or not re.fullmatch("[a-f0-9]{64}", row["sha256"])):
            raise ValueError(f"Bad locked artifact: {filename}")
        path = "/".join(parts)
        if path.casefold() in paths:
            raise ValueError(f"Duplicate path: {path}")
        paths.add(path.casefold())
        entries[path] = row
    return entries


def check_stream(stream, row, output=None):
    digest = hashlib.sha256()
    size = 0
    while block := stream.read(CHUNK):
        size += len(block)
        if size > row["bytes"]:
            raise ValueError(f"Overlong file: {row['file']}")
        digest.update(block)
        if output is not None:
            output.write(block)
    if size != row["bytes"] or digest.hexdigest() != row["sha256"]:
        raise ValueError(f"Size or SHA-256 mismatch: {row['file']}")


def downloader(root):
    context = ssl.create_default_context()
    local = threading.local()

    def download(item):
        path, row = item
        dest = root / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        repo = row["repo"]
        host, base = REPOS[repo]
        for attempt in range(4):
            conn = getattr(local, repo, None)
            if conn is None:
                conn = http.client.HTTPSConnection(host, context=context, timeout=90)
                setattr(local, repo, conn)
            try:
                conn.request("GET", base + path, headers={
                    "User-Agent": "KanaMemory-public-maven/1.0",
                    "Accept-Encoding": "identity",
                })
                response = conn.getresponse()
                if response.status in (408, 429, 500, 502, 503, 504):
                    raise ConnectionError(f"HTTP {response.status} fetching {host}{base}{path}")
                if response.status != 200:
                    raise ValueError(f"HTTP {response.status} fetching {host}{base}{path}")
                with tmp.open("xb") as output:
                    try:
                        check_stream(response, row, output)
                    except Exception:
                        output.close()
                        tmp.unlink()
                        raise
                tmp.rename(dest)
                return
            except (OSError, http.client.HTTPException):
                conn.close()
                if attempt == 3:
                    raise
                time.sleep(2 ** attempt)
    return download


def verify(root, entries):
    if not root.is_dir():
        raise ValueError(f"No Maven directory: {root}")
    found = set()
    for path in root.rglob("*"):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError(f"Link in Maven tree: {path}")
        if not path.is_dir():
            name = path.relative_to(root).as_posix()
            if name not in entries or not path.is_file():
                raise ValueError(f"Unexpected entry in Maven tree: {name}")
            found.add(name)
    if missing := entries.keys() - found:
        raise ValueError(f"{len(missing)} files absent, first: {min(missing)}")
    for path, row in entries.items():
        with (root / path).open("rb") as f:
            check_stream(f, row)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("maven", type=Path, help="repository root (not its parent)")
    parser.add_argument("--verify-only", action="store_true", help="strict offline check")
    parser.add_argument("--jobs", type=int, default=8, choices=range(1, 17))
    args = parser.parse_args()
    root, entries = args.maven, load_lock()
    if not args.verify_only:
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise ValueError("Download requires an empty directory. Use --verify-only for an existing repository.")
        downloader_fn = downloader(root)
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
            futures = [pool.submit(downloader_fn, item) for item in entries.items()]
            for completed, future in enumerate(concurrent.futures.as_completed(futures), 1):
                future.result()
                if completed % 50 == 0:
                    print(f"Downloaded {completed}/{len(entries)}", flush=True)
    verify(root, entries)
    print(f"Verified {len(entries)} Maven files, {sum(r['bytes'] for r in entries.values())} bytes")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, http.client.HTTPException) as exc:
        sys.exit(f"Maven: {exc}")
