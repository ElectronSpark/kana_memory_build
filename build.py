"""Assemble Kana_memory (app engine) + kana_memory_corelib (core content) for packs and full apps."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
import os
import tempfile
import re
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_IDENTITY_FILE = ROOT / "config/build_identity.json"
DEFAULT_RELEASE_FILE = ROOT / "config/release.json"
EKHO_SOURCE_BUNDLE = "chinese-audio-cantonese-ekho-source.zip"

# Source IDs that were stripped from the open corelib due to non-open redistribution licenses.
DISALLOWED_SOURCE_PREFIXES = (
    "E-CUHK",
    "D-HK-EDU",
    "E-BAXTER",
    "H-BS",
    "E-OJ-",
    "qieyun_personal",
)

# Repository hygiene patterns: wrapper files must never embed machine-specific paths or secrets.
HYGIENE_FORBIDDEN_PATTERNS = (
    re.compile(r"[A-Za-z]:\\Users\\[^\\\s\"']+"),
    re.compile(r"OneDrive", re.IGNORECASE),
    re.compile(r"[A-Za-z0-9._%+-]+@gmail\.com", re.IGNORECASE),
    re.compile(r"personal_identity\.json"),
    re.compile(r"^\s*\[private\]\s*$", re.MULTILINE),
)
FORBIDDEN_TRACKED_EXTENSIONS = (".sqlite3", ".apk", ".aab", ".jks", ".keystore", ".kmlib")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_release_defaults(path: Path = DEFAULT_RELEASE_FILE) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Invalid release config: {path}")
    version = data.get("library_version")
    edition = data.get("edition")
    if not isinstance(version, str) or not re.fullmatch(r"\d{8}\.\d+", version):
        raise ValueError(f"Invalid library_version in {path}: {version!r}")
    if type(edition) is not int or edition < 1:
        raise ValueError(f"Invalid edition in {path}: {edition!r}")
    return {"library_version": version, "edition": edition}


def resolve_repos(app_repo: Path | None = None, corelib_repo: Path | None = None) -> tuple[Path, Path]:
    repos = []
    for name, explicit, marker in (
        ("app", app_repo, "clean-source-manifest.json"),
        ("corelib", corelib_repo, "tools/build_public_pack.py"),
    ):
        expected = ROOT.parent / name
        path = (explicit or expected).absolute()
        if path != expected or path.resolve() != expected or not (path / marker).is_file():
            raise ValueError(f"Expected the sibling {name} repository with {marker}")
        repos.append(path)
    return tuple(repos)


def outputs(resources: Path | None, dist: Path | None) -> tuple[Path, Path]:
    workspace = ROOT.parent
    base = Path(os.environ.get("KM_BUILD_ROOT") or workspace.parent / "KanaMemory-Build").absolute()
    if (base.resolve() != base or base == workspace or workspace in base.parents or base in workspace.parents):
        raise ValueError("KM_BUILD_ROOT must be independent of the source workspace")
    if any((parent / ".git").exists() for parent in (base, *base.parents)):
        raise ValueError("KM_BUILD_ROOT must be outside Git checkouts")
    for candidate in (resources, dist):
        if candidate is None:
            continue
        path = candidate.absolute()
        if (path.resolve() != path or base not in path.parents or path.exists() or path.is_symlink()
                or path.is_junction() or any((parent / ".git").exists() for parent in path.parents)):
            raise ValueError(f"Use a fresh output below {base}: {path}")
    if resources is None or dist is None:
        base.mkdir(parents=True, exist_ok=True)
        run = Path(tempfile.mkdtemp(prefix="run-", dir=base))
        resources = resources or run / "resources"
        dist = dist or run / "dist"
    resources, dist = resources.absolute(), dist.absolute()
    if resources == dist or resources in dist.parents or dist in resources.parents:
        raise ValueError("Output trees must be disjoint")
    return resources, dist


def parse_edition(value: str) -> int:
    default = load_release_defaults()["edition"]
    try:
        edition = int(value) if re.fullmatch(r"[0-9]+", value) else 0
    except ValueError:
        edition = 0
    if edition < 1:
        raise argparse.ArgumentTypeError(f"版次必须是正整数。填入值 {value!r}，可用默认值 {default}。请更正后再构建。")
    return edition


def _ensure_outside_app_repo(path: Path, app_repo: Path, label: str) -> None:
    resolved = path.resolve()
    app_resolved = app_repo.resolve()
    if resolved == app_resolved or app_resolved in resolved.parents:
        raise ValueError(f"{label} must stay outside the Kana_memory checkout: {resolved}")


def _load_app_identity(app_repo: Path, identity_file: Path) -> dict:
    tools_dir = str(app_repo / "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import app_build_identity

    # Verify the upstream engine checkout remains cleanly in its public demo edition.
    app_build_identity.require_demo_edition((app_repo / "app/pyproject.toml").read_text(encoding="utf-8"))
    return app_build_identity.load_identity(app_repo / "app", identity_file=identity_file)


def _verify_sha256_sidecar(target: Path) -> str:
    sidecar = target.parent / f"{target.name}.sha256.txt"
    if not sidecar.is_file():
        raise RuntimeError(f"Missing SHA-256 sidecar file: {sidecar}")
    line = sidecar.read_text(encoding="utf-8").strip()
    expected = line.split()[0].lower() if line else ""
    actual = sha256_file(target)
    if expected != actual:
        raise RuntimeError(f"SHA-256 mismatch for {target.name}: sidecar={expected}, actual={actual}")
    return actual


def prepare(
    *,
    app_repo: Path | None = None,
    corelib_repo: Path | None = None,
    identity_file: Path | None = None,
    resources_out: Path | None = None,
    dist_out: Path | None = None,
    library_version: str | None = None,
    edition: int | None = None,
) -> dict:
    defaults = load_release_defaults()
    version = library_version or defaults["library_version"]
    pack_edition = defaults["edition"] if edition is None else edition
    if not re.fullmatch(r"\d{8}\.\d+", version):
        raise ValueError(f"library_version must follow YYYYMMDD.N format: {version!r}")
    if type(pack_edition) is not int or pack_edition < 1:
        raise ValueError(f"版次必须是正整数。填入值 {pack_edition!r}，可用默认值 {defaults['edition']}。请更正后再构建。")

    app, corelib = resolve_repos(app_repo, corelib_repo)
    resolved_identity = (identity_file or DEFAULT_IDENTITY_FILE).resolve()
    if resolved_identity != DEFAULT_IDENTITY_FILE or resolved_identity.is_symlink():
        raise ValueError("Only the full debug build identity is configured")
    resolved_resources, resolved_dist = outputs(resources_out, dist_out)

    _ensure_outside_app_repo(resolved_identity, app, "IdentityFile")
    _ensure_outside_app_repo(resolved_resources, app, "ContentRoot")
    ident = _load_app_identity(app, resolved_identity)

    cmd = [
        sys.executable,
        "-B",
        "-X",
        "utf8",
        str(corelib / "tools/build_public_pack.py"),
        "--app-repo",
        str(app),
        "--output",
        str(resolved_dist),
        "--resources-out",
        str(resolved_resources),
        "--stamp-resources",
        "--library-version",
        version,
        "--edition",
        str(pack_edition),
    ]
    env = dict(os.environ, PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1")
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", env=env)
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip()[-2000:]
        raise RuntimeError(f"build_public_pack.py failed (exit {res.returncode}): {detail}")
    pack_info = json.loads(res.stdout)

    # Keep NOTICE.txt right next to dist artifacts so every release/artifact carries full attribution.
    notice_src = resolved_resources / "NOTICE.txt"
    notice_dst = resolved_dist / "NOTICE.txt"
    shutil.copy2(notice_src, notice_dst)

    return {
        "app_repo": str(app),
        "corelib_repo": str(corelib),
        "identity": ident,
        "identity_file": str(resolved_identity),
        "content_root": str(resolved_resources),
        "dist_out": str(resolved_dist),
        "notice_file": str(notice_dst),
        "pack": pack_info,
    }


def verify(
    *,
    app_repo: Path | None = None,
    corelib_repo: Path | None = None,
    identity_file: Path | None = None,
    resources_out: Path | None = None,
    dist_out: Path | None = None,
    library_version: str | None = None,
    edition: int | None = None,
) -> dict:
    info = prepare(
        app_repo=app_repo,
        corelib_repo=corelib_repo,
        identity_file=identity_file,
        resources_out=resources_out,
        dist_out=dist_out,
        library_version=library_version,
        edition=edition,
    )
    app = Path(info["app_repo"])
    corelib = Path(info["corelib_repo"])
    content_root = Path(info["content_root"])
    dist = Path(info["dist_out"])
    pack_path = Path(info["pack"]["path"])

    app_src = str(app / "app/src")
    if app_src not in sys.path:
        sys.path.insert(0, app_src)
    from kanamemory import content_library_rules as rules
    from kanamemory.content import ContentRepository
    from kanamemory.content_pack import bundled_stamp, validate_pack

    # 1. Deep-validate materialized teaching database and bundled_library.json stamp.
    teaching_meta = validate_pack(content_root / "teaching_content.sqlite3", deep=True)
    if teaching_meta.get("profile") != "personal":
        raise RuntimeError(f"Expected full teaching pack profile='personal', got {teaching_meta!r}")
    stamp = bundled_stamp(content_root)
    if not stamp or stamp.get("library_version") != info["pack"]["library_version"]:
        raise RuntimeError(f"Invalid bundled_library.json stamp: {stamp!r}")

    # 2. Validate packaged .kmlib archive and its SHA-256 sidecar.
    pack_report = rules.validate_library_pack(pack_path)
    pack_sha = _verify_sha256_sidecar(pack_path)

    # 3. Validate lexicon database integrity, open audio policy, and zero disallowed sources.
    content_db = content_root / "content.sqlite3"
    with ContentRepository(content_db) as repo:
        kana_count = len(repo.kana_list())
        word_count = len(repo.practice_word_candidates(include_research=True))
    if kana_count != 165 or word_count < 3000:
        raise RuntimeError(f"Unexpected lexicon counts: kana={kana_count}, words={word_count}")

    with closing(sqlite3.connect(f"{content_db.as_uri()}?mode=ro", uri=True)) as conn:
        audio_row = conn.execute("SELECT value FROM metadata WHERE key='audio_policy'").fetchone()
        audio_policy = json.loads(audio_row[0]) if audio_row else {}
        if audio_policy.get("personal_audio_included") is not False:
            raise RuntimeError(f"Public corelib must not enable personal_audio_included: {audio_policy!r}")
        if audio_policy.get("contains_audio_without_public_redistribution_clearance") is not False:
            raise RuntimeError(f"Public corelib carries unapproved audio: {audio_policy!r}")
        bad_sources = [
            row[0]
            for row in conn.execute("SELECT id FROM source")
            if any(str(row[0]).startswith(prefix) for prefix in DISALLOWED_SOURCE_PREFIXES)
        ]
        if bad_sources:
            raise RuntimeError(f"Found disallowed non-open source IDs in content.sqlite3: {bad_sources[:5]}")

    # 4. Verify NOTICE.txt and GPL-2.0 Ekho corresponding source bundle in dist/.
    notice_dist = dist / "NOTICE.txt"
    notice_content = content_root / "NOTICE.txt"
    if not notice_dist.is_file() or notice_dist.read_bytes() != notice_content.read_bytes():
        raise RuntimeError("dist/NOTICE.txt is missing or differs from ContentRoot/NOTICE.txt")
    notice_text = notice_dist.read_text(encoding="utf-8")
    for required_token in ("CC BY-SA 4.0", "GPL-2.0"):
        if required_token not in notice_text:
            raise RuntimeError(f"NOTICE.txt missing required license notice token: {required_token}")

    ekho_dist = dist / EKHO_SOURCE_BUNDLE
    ekho_corelib = corelib / "source_bundles" / EKHO_SOURCE_BUNDLE
    if not ekho_dist.is_file():
        raise RuntimeError(f"Missing GPL-2.0 Ekho source bundle in dist/: {ekho_dist}")
    ekho_sha = _verify_sha256_sidecar(ekho_dist)
    if ekho_sha != sha256_file(ekho_corelib):
        raise RuntimeError("dist Ekho source bundle differs from kana_memory_corelib/source_bundles")

    # Check runtime counts independently from the historical lexical snapshot.
    meta = json.loads(subprocess.check_output(
        [sys.executable, "-I", "-B", "-X", "utf8", str(corelib / "tools/check_metadata.py"),
         "--resources", str(content_root)]))
    subprocess.run([sys.executable, "-I", "-B", "-X", "utf8",
                    str(corelib / "tools/build_origin_diagrams.py"), "--check"],
                   check=True, stdout=subprocess.PIPE)

    # 5. Re-confirm upstream Kana_memory checkout was not mutated.
    _load_app_identity(app, Path(info["identity_file"]))

    return {
        "status": "VERIFIED",
        "scope": "offline core only",
        "distribution_authorized": False,
        "content_root": str(content_root),
        "dist_out": str(dist),
        "apk_target_name": info["identity"]["apk_name"],
        "package_id": info["identity"]["package_id"],
        "version": info["identity"]["version"],
        "build_number": info["identity"]["build_number"],
        "library_version": stamp["library_version"],
        "bundled_stamp": stamp,
        "pack_path": str(pack_path),
        "pack_sha256": pack_sha,
        "pack_unpacked_bytes": pack_report.total_bytes,
        "ekho_source_bundle_sha256": ekho_sha,
        "kana_count": kana_count,
        "word_count": word_count,
        "metadata_check": meta,
    }


def check_repo(app_repo: Path | None = None) -> dict:
    """Run fast static hygiene checks on kana_memory_build wrapper files."""
    # 1. Syntax-compile all top-level and test Python files in this wrapper repo.
    py_files = [ROOT / "build.py", *sorted((ROOT / "tests").glob("*.py"))]
    for py_file in py_files:
        compile(py_file.read_bytes(), str(py_file), "exec")

    # 2. Validate release defaults and default build identity JSON.
    release = load_release_defaults()
    identity_data = json.loads(DEFAULT_IDENTITY_FILE.read_text(encoding="utf-8"))
    app, core = resolve_repos(app_repo)
    loaded_identity = _load_app_identity(app, DEFAULT_IDENTITY_FILE)

    # 3. Check the tracked build entry points for local paths or private material.
    scan_paths: list[Path] = []
    for name in (
        ".gitattributes",
        ".gitignore",
        "west.yml",
        "LICENSE",
        "README.md",
        "BOARD.md",
        "BUILD.md",
        "build.py",
        "build_android.ps1",
        "assemble_cached.ps1",
    ):
        candidate = ROOT / name
        if candidate.is_file():
            scan_paths.append(candidate)
    for folder in ("config", "tests", "tools"):
        base = ROOT / folder
        if base.is_dir():
            scan_paths.extend(p for p in sorted(base.rglob("*")) if p.is_file() and "__pycache__" not in p.parts)

    hits: list[str] = []
    for path in scan_paths:
        rel = path.relative_to(ROOT).as_posix()
        if rel.lower().endswith(FORBIDDEN_TRACKED_EXTENSIONS):
            hits.append(f"forbidden extension: {rel}")
            continue
        if rel in {"build.py", "tests/test_wrapper.py"}:
            # Skip self-definition of hygiene regex patterns in build.py / its unit test.
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pattern in HYGIENE_FORBIDDEN_PATTERNS:
            if pattern.search(text):
                hits.append(f"pattern {pattern.pattern!r} matched in {rel}")
    if hits:
        raise RuntimeError("Repository hygiene check failed:\n  - " + "\n  - ".join(hits))

    return {
        "status": "OK",
        "checked_files": len(scan_paths),
        "release": release,
        "identity": loaded_identity,
        "identity_bundle": identity_data["bundle"],
    }


def _add_common_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--app-repo", type=Path, default=None, help="Path to sibling app checkout")
    parser.add_argument("--corelib-repo", type=Path, default=None, help="Path to sibling corelib checkout")
    parser.add_argument("--identity-file", type=Path, default=None, help="Path to kanamemory-build-identity-v1 JSON")
    parser.add_argument("--resources-out", type=Path, default=None, help="Output directory for runtime ContentRoot")
    parser.add_argument("--dist-out", type=Path, default=None, help="Output directory for .kmlib, NOTICE, and source bundle")
    parser.add_argument("--library-version", default=None, help="Library version (YYYYMMDD.N; defaults to config/release.json)")
    parser.add_argument("--edition", type=parse_edition, default=None, help="Edition number (positive integer; defaults to config/release.json)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_prepare = sub.add_parser(
        "prepare",
        help="Materialize full ContentRoot resources, stamp bundled_library.json, and package .kmlib into dist/",
    )
    _add_common_args(p_prepare)

    p_verify = sub.add_parser(
        "verify",
        help="Prepare ContentRoot + .kmlib and run deep engine compatibility, license, and stamp checks",
    )
    _add_common_args(p_verify)

    p_check = sub.add_parser(
        "check-repo",
        help="Run fast static syntax, build-identity, release-config, and privacy hygiene checks",
    )
    p_check.add_argument("--app-repo", type=Path, default=None, help="Path to sibling app checkout")

    args = parser.parse_args()
    if args.command == "check-repo":
        print(json.dumps(check_repo(app_repo=args.app_repo), ensure_ascii=False, indent=2))
        return 0
    if args.command == "prepare":
        result = prepare(
            app_repo=args.app_repo,
            corelib_repo=args.corelib_repo,
            identity_file=args.identity_file,
            resources_out=args.resources_out,
            dist_out=args.dist_out,
            library_version=args.library_version,
            edition=args.edition,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    result = verify(
        app_repo=args.app_repo,
        corelib_repo=args.corelib_repo,
        identity_file=args.identity_file,
        resources_out=args.resources_out,
        dist_out=args.dist_out,
        library_version=args.library_version,
        edition=args.edition,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
