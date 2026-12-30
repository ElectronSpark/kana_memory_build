"""Export only approved blobs from the committed builder and pinned sibling repositories."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile

ALLOW = {
    "builder": ["build.py", "config/build_identity.json", "config/release.json", "west.yml", "clean", "LICENSE"],
    "app": ["app", "clean-source-manifest.json", "tools", "config/build_environment.json",
            "environment/windows-py313.lock.txt", "environment/requirements-public.txt", "environment/requirements-quality.txt", "environment/android-runtime.lock.txt", "environment/inspect_app_apk.py", "environment/inspect_apk.py",
            "environment/verify_distribution_apk.py", "tests/check_apk_zones.py", "LICENSE", "LICENSE-SCOPE.txt"],
    "corelib": ["annotation_sources", "content_sources", "glyph_origins", "lexicon_sources", "media",
                "reference-only/learning.json", "references/teaching-attribution.md", "source_bundles", "tools",
                "NOTICE.txt", "LICENSE"],
}
DENY = {".db", ".sqlite3", ".sqlite", ".idx", ".apk", ".aab", ".kmlib", ".class", ".jks", ".pem",
        ".key", ".keystore", ".pyc", ".tgz", ".pfx", ".p12", ".exe", ".log", ".der", ".pyd", ".aar", ".jar"}

def git(repo, *args):
    return subprocess.check_output(["git", "--no-replace-objects", "--no-optional-locks", "-C", str(repo), *args])

def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()

def rows(repo, name, rev):
    if not re.fullmatch(r"[a-f0-9]{40}", rev):
        raise ValueError("must pin a commit")
    if git(repo, "cat-file", "-t", rev).strip() != b"commit":
        raise ValueError("pin must name a commit")
    files = []
    listing = git(repo, "ls-tree", "-rz", rev, "--", *ALLOW[name])
    seen = set()
    for item in listing.split(b"\0")[:-1]:
        desc, raw = item.split(b"\t", 1)
        mode, typ, oid = desc.decode().split()
        p = PurePosixPath(raw.decode())
        if (typ != "blob" or mode not in ("100644","100755") or p.is_absolute() or ".." in p.parts
                or "\\" in str(p) or any(x.lower() in (".git",".gradle","__pycache__",".env","node_modules") for x in p.parts)
                or p.suffix.lower() in DENY or str(p).casefold() in seen):
            raise ValueError(f"unexpected source input: {name}/{p}")
        seen.add(str(p).casefold())
        files.append((oid,p,mode))
    for rule in ALLOW[name]:
        if not any(str(path)==rule or rule in [str(a) for a in path.parents] for _,path,_ in files):
            raise ValueError("absent pinned input: "+rule)
    return files

def export(repo, name, rev, dest):
    files = rows(repo, name, rev)
    dest.mkdir(parents=True,exist_ok=True)
    archive = dest/(name+".tgz")
    with tempfile.TemporaryFile() as ids:
        for oid,_,_ in files:
            ids.write(oid.encode()+b"\n")
        ids.seek(0)
        with tarfile.open(archive, "x:gz", compresslevel=4) as tar, subprocess.Popen(
                ["git","--no-replace-objects","--no-optional-locks","-C",str(repo),"cat-file","--batch"],
                stdin=ids, stdout=subprocess.PIPE) as proc:
            for oid, path, mode in files:
                order, typ, count = proc.stdout.readline().decode("ascii").split()
                size = int(count)
                data = proc.stdout.read(size)
                if ((order,typ)!=(oid,"blob") or len(data)!=size or proc.stdout.read(1)!=b"\n"
                        or data.startswith(b"version https://git-lfs.github.com/spec/")):
                    raise ValueError(f"missing Git material: {path}")
                member = tarfile.TarInfo(f"src/{name}/{path}")
                member.size = size
                member.mode = int(mode[-3:],8)
                tar.addfile(member,io.BytesIO(data))
            if proc.wait():
                raise RuntimeError("git cat-file")
    return dict(commit=rev, count=len(files), bytes=archive.stat().st_size, sha256=digest(archive))

def main():
    p=argparse.ArgumentParser()
    p.add_argument("destination",type=Path)
    p.add_argument("--siblings",type=Path,default=Path(__file__).resolve().parents[2])
    opts=p.parse_args()
    builder=Path(__file__).resolve().parents[1]
    pin=git(builder,"rev-parse","HEAD").decode().strip()
    lock=json.loads(git(builder,"show",pin+":west.yml"))
    revs={v["name"]:v["revision"] for v in lock["manifest"]["projects"]}
    if set(revs)!={"app","corelib"}:
        raise ValueError("Unexpected projects")
    revs["builder"]=pin
    d=opts.destination.absolute()
    if d.exists() or any((i/".git").exists() for i in d.parents):
        raise ValueError("New destination outside all worktrees required")
    record={}
    for name,rev in revs.items():
        record[name]=export(builder if name=="builder" else opts.siblings/name,name,rev,d)
        print(name,record[name],flush=True)
    (d/"commits.json").write_text(json.dumps(record,indent=2)+"\n",encoding="utf-8")
if __name__=="__main__":
    main()
