"""Fetch the six pinned Linux archives. Usage: python -I -B download.py DIR"""

import argparse
import concurrent.futures
import hashlib
import http.client
import json
import os
from pathlib import Path
import tempfile
import time
import urllib.request

LOCK = Path(__file__).with_name("public.lock.json")
NAMES = ("python.tgz", "gradle.zip", "bt.zip", "pt.zip", "platform.zip", "template.zip")


class HTTPSRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise ValueError("Refusing a non-HTTPS redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def verify(stream, spec, output=None):
    digests = {"sha256": hashlib.sha256()}
    if "sha1" in spec:
        digests["sha1"] = hashlib.sha1(usedforsecurity=False)
    total = 0
    while block := stream.read(1024 * 1024):
        total += len(block)
        if total > spec["size"]:
            raise ValueError("archive too large")
        for digest in digests.values():
            digest.update(block)
        if output is not None:
            output.write(block)
    if total != spec["size"]:
        raise ValueError(f"received {total} bytes, expected {spec['size']}")
    for algorithm, digest in digests.items():
        if digest.hexdigest() != spec[algorithm]:
            raise ValueError(f"{algorithm} mismatch")


def fetch(path, spec):
    if not spec["url"].startswith("https://"):
        raise ValueError("HTTPS is required")
    request = urllib.request.Request(spec["url"], headers={
        "User-Agent": "KanaMemory-Clean/1.0", "Cache-Control": "no-cache",
    })
    for attempt in range(3):
        try:
            opener = urllib.request.build_opener(HTTPSRedirects)
            with opener.open(request, timeout=120) as source, path.open("wb") as out:
                if source.status != 200:
                    raise ValueError(f"unexpected HTTP status {source.status}")
                verify(source, spec, out)
            return
        except (OSError, http.client.HTTPException, ValueError) as error:
            if attempt == 2:
                raise RuntimeError(f"{path.name} failed verification or download") from error
            time.sleep(2 ** attempt)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true", help="audit only, no download or changes")
    args = parser.parse_args()
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if lock["version"] != 1 or set(lock["archives"]) != set(NAMES):
        parser.error("unexpected archive lock")
    specs = lock["archives"]
    dest = args.directory
    if args.verify:
        for name in NAMES:
            with (dest / name).open("rb") as source:
                verify(source, specs[name])
            print(name, specs[name]["sha256"], flush=True)
        return

    dest.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        if os.path.lexists(dest / name):
            parser.error(f"{name} already exists. Use a fresh destination.")
    with tempfile.TemporaryDirectory(prefix=".fresh-", dir=dest) as tmp:
        staging = Path(tmp)
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(fetch, staging / name, specs[name]) for name in NAMES]
            for job in jobs:
                job.result()
        for name in NAMES:
            # Publish only complete downloads, without ever replacing an existing file.
            os.link(staging / name, dest / name)
            print(name, specs[name]["sha256"], flush=True)


if __name__ == "__main__":
    main()
