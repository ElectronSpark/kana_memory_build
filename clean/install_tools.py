"""Extract only the six locked public tool distributions into a new Linux sandbox."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import stat
import sys
import zipfile

HERE = Path(__file__).resolve().parent

def extract(src, target, prefix):
    target.mkdir(parents=True, exist_ok=False)
    with zipfile.ZipFile(src) as ar:
        for entry in ar.infolist():
            name=entry.filename
            if not name.startswith(prefix) or '..' in name.split('/') or '\\' in name:
                raise ValueError(name)
            if entry.is_dir():
                continue
            dst=target / name[len(prefix):]
            mode=entry.external_attr >> 16
            if stat.S_ISLNK(mode) or not dst.resolve().is_relative_to(target.resolve()):
                raise ValueError(name)
            dst.parent.mkdir(parents=True, exist_ok=True)
            with ar.open(entry) as f, dst.open('xb') as out:
                shutil.copyfileobj(f, out, length=1024*1024)
            if mode & 0o111:
                dst.chmod(0o700)

def main(root, public):
    if sys.version_info[:3]!=(3,13,16) or sys.platform!='linux' or os.uname().machine!='x86_64':
        raise RuntimeError('Linux x86-64 / Python 3.13.16 required')
    lock=json.loads((HERE/'public.lock.json').read_bytes())['archives']
    for name,data in lock.items():
        with (public/name).open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=data['sha256']:
                raise ValueError(name)
    config=json.loads((root/'src/app/config/build_environment.json').read_bytes())['android']
    extract(public/'gradle.zip', root/'gradle', 'gradle-'+config['gradle']+'/')
    extract(public/'bt.zip', root/'sdk/build-tools/36.0.0','android-16/')
    extract(public/'pt.zip', root/'sdk/platform-tools','platform-tools/')
    extract(public/'platform.zip', root/'sdk/platforms/android-36','android-36/')
    extract(public/'template.zip', root/'template', 'briefcase-android-gradle-template-'+config['template_commit']+'/')
    for name in ['gradle/bin/gradle','sdk/platform-tools/adb',*('sdk/build-tools/36.0.0/'+s for s in ('apksigner','aapt','aapt2','d8','aidl','zipalign'))]:
        (root/name).chmod(0o700)
    print('SDK, Gradle and template extracted from locked public distributions',flush=True)

if __name__=='__main__':
    main(Path.cwd(),Path(sys.argv[1]))
