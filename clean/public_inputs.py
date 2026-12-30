"""Download originals into a fresh directory and reject any extra or mismatched file."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import download
import fetch_maven


def inventory():
    public = json.loads((HERE/"public.lock.json").read_bytes())["archives"]
    files = {k: v["sha256"] for k,v in public.items()}
    for path, url, sha in wheels():
        files[path] = sha
    for path, row in fetch_maven.load_lock().items():
        files["maven/"+path] = row["sha256"]
    return files


def wheels():
    for path,url,sha in json.loads((HERE/"wheels.json").read_bytes()):
        if (not url.startswith("https://files.pythonhosted.org/packages/") or
                path != "wheels/"+url.split("/")[-1] or not path.endswith(".whl") or "\\" in path):
            raise ValueError(path)
        yield path,url,sha


def verify(root):
    expected = inventory()
    if root.resolve()!=root.absolute():
        raise ValueError("links are not allowed")
    actual = set()
    for file in root.rglob("*"):
        if file.resolve()!=file.absolute() or file.is_symlink():
            raise ValueError(file)
        if file.is_dir():
            continue
        name=file.relative_to(root).as_posix()
        if name not in expected or not file.is_file():
            raise ValueError("Unexpected file: "+name)
        with file.open("rb") as src:
            if hashlib.file_digest(src,"sha256").hexdigest()!=expected[name]:
                raise ValueError("Hash mismatch: "+name)
        actual.add(name)
    if actual!=expected.keys():
        raise ValueError("Missing public files: "+str(sorted(expected.keys()-actual)[:5]))
    print(f"Public inputs verified: {len(actual)} original files", flush=True)
    return sorted(actual)


def prepare(root):
    root.mkdir(parents=True,exist_ok=False)
    (root/"wheels").mkdir()
    def wheel(row):
        path,url,sha=row
        opener=urllib.request.build_opener(download.HTTPSRedirects)
        request=urllib.request.Request(url,headers={"Cache-Control":"no-cache"})
        with opener.open(request,timeout=100) as resp:
            data=resp.read()
        if hashlib.sha256(data).hexdigest()!=sha:
            raise ValueError(path)
        with (root/path).open("xb") as out:
            out.write(data)
    def script(name, dest):
        subprocess.run([sys.executable,"-I","-B",str(HERE/name),str(dest)],check=True)
    with ThreadPoolExecutor(7) as pool:
        tasks=[pool.submit(script,"download.py",root),pool.submit(script,"fetch_maven.py",root/"maven")]
        tasks += [pool.submit(wheel,row) for row in wheels()]
        for task in tasks:
            task.result()


def bundle(root,archive):
    files=verify(root)
    # No Gradle work directories or package-manager metadata. The original downloads are already compressed.
    with tarfile.open(archive,"x:gz",compresslevel=1) as out:
        for name in files:
            f=root/name
            item=tarfile.TarInfo("public/"+name)
            item.size=f.stat().st_size
            with f.open("rb") as fd:
                out.addfile(item,fd)


if __name__=="__main__":
    if len(sys.argv)==3 and sys.argv[1]=="--verify":
        verify(Path(sys.argv[2]))
    elif len(sys.argv)==2:
        d=Path(sys.argv[1]).absolute()
        if any((p/".git").exists() for p in [d,*d.parents]) or (d/"public.tgz").exists():
            raise SystemExit("Use a new packet directory outside the repositories")
        prepare(d/"public")
        bundle(d/"public",d/"public.tgz")
    else:
        raise SystemExit("public_inputs.py PACKET_DIR | --verify PUBLIC_DIR")
