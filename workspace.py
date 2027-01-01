"""Create, list and retire task workspaces, so that no file ends up anywhere else.
  python workspace.py new 12-short-name --edit app --by Codex --purpose "one sentence"
  python workspace.py list
  python workspace.py finish 12-short-name   moves it to _trash, unless something is visibly unsaved
  python workspace.py tidy                   moves old build output to _trash, empties _trash after 7 days
Nothing is deleted except by tidy, inside _trash, seven days after it was put there.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

REPOS = ("app", "builder", "corelib")
NAME = re.compile(r"(\d+|prep)-[a-z0-9][a-z0-9-]{1,40}")
OUTPUT = re.compile(r"(run|verify)-[\w-]+")
TRASHED = re.compile(r".+--(\d{8}-\d{6})")
CACHES = re.compile(r"(^|/)(__pycache__/([^/]+\.pyc)?|\.pytest_cache/.*|\.ruff_cache/.*)$")
OWN = {"task.json", "src", "tmp", "keep", "KanaMemory-Build"}
KEEP_DAYS = 7


class Refused(Exception):
    """Nothing was lost; the message says what to do."""


def git(repo, *args):
    done = subprocess.run(["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode or (args[0] == "status" and done.stderr.strip()):
        raise Refused(f"{repo}: git {args[0]} 失败：{done.stderr.strip()[-300:]}")
    return done.stdout.rstrip("\n")


def home():
    """The folder holding the main checkouts, even when this file runs from a task workspace."""
    here = Path(__file__).resolve().parent.parent
    record = here.parent / "task.json"
    return Path(json.loads(record.read_text(encoding="utf-8"))["home"]) if record.is_file() else here


work_root = lambda base: base.parent / "KanaMemory-Work"


def to_trash(base, item):
    """One rename on the same drive: it happens completely or not at all."""
    target = work_root(base) / "_trash" / f"{item.name}--{datetime.now():%Y%m%d-%H%M%S}"
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        item.rename(target)
    except OSError as error:
        raise Refused(f"移不动，可能有程序正在使用，关掉后再试：{item}（{error}）") from error
    return target


def unsaved(repo, online):
    """What is visibly missing from origin. _trash covers whatever this cannot see."""
    lines = git(repo, "status", "--porcelain", "--ignored", "--untracked-files=all").splitlines()
    found = [("被忽略的文件 " if line.startswith("!!") else "未提交 ") + line[3:] for line in lines if not CACHES.search(line[3:])]
    found += ["有 stash"] if git(repo, "stash", "list") else []
    if online:
        git(repo, "fetch", "--quiet", "--prune", "origin")
    tips = {"HEAD": git(repo, "rev-parse", "HEAD")}
    tips |= dict(line.split() for line in git(repo, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads").splitlines())
    # A squash merge leaves the branch commits out of main, but GitHub keeps them under the pull request.
    remote = git(repo, "ls-remote", "origin") if online else ""
    for name, tip in tips.items():
        count = git(repo, "rev-list", "--count", tip, "--not", "--remotes=origin")
        if count != "0" and tip not in remote:
            found.append(f"{name} 有 {count} 个提交没推送")
    return found


def problems(folder, online=True):
    src, keep, build = folder / "src", folder / "keep", folder / "KanaMemory-Build"
    known = {folder: OWN.__contains__, src: REPOS.__contains__, build: OUTPUT.fullmatch}
    found = [f"来历不明：{p.relative_to(folder).as_posix()}" for place, ok in known.items() if place.is_dir()
             for p in sorted(place.iterdir()) if not ok(p.name)]
    if keep.is_file() or (keep.is_dir() and any(keep.iterdir())):
        found.append("keep 里还有东西，请先移到该去的地方")
    for repo in REPOS:
        whole = (src / repo / ".git").is_dir()
        found += [f"{repo}: {item}" for item in (unsaved(src / repo, online) if whole else ["不是完整的仓库"])]
    return found


def new(base, name, edit, by, purpose):
    folder = work_root(base) / name
    if not NAME.fullmatch(name) or folder.exists():
        raise Refused(f"已存在，或名称不是“任务编号-英文简称”（筹备阶段用 prep-简称）：{folder}")
    folder.mkdir(parents=True)   # outside the try: if another session wins this race, its workspace stays untouched
    try:
        return build(base, folder, edit, by, purpose)
    except (Refused, OSError) as error:
        raise Refused(f"创建失败，半成品已移进回收区：{to_trash(base, folder).name}\n{error}") from error


def build(base, folder, edit, by, purpose):
    for part in ("src", "tmp", "keep"):
        (folder / part).mkdir(parents=True)
    record = {"purpose": purpose, "by": by, "edit": edit, "home": str(base), "created": f"{datetime.now():%Y-%m-%d %H:%M}"}
    (folder / "task.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    for repo in REPOS:
        # A local clone shares disk space for history but has its own branches, so it cannot harm the main checkout.
        target = folder / "src" / repo
        git(base, "clone", "--quiet", "--local", "--no-checkout", "--no-tags", str(base / repo), str(target))
        git(target, "config", "core.longpaths", "true")
        for key in ("user.name", "user.email"):
            if value := git(base / repo, "config", "--default", "", "--get", key):
                git(target, "config", key, value)
        git(target, "remote", "set-url", "origin", git(base / repo, "remote", "get-url", "origin"))
        git(target, "fetch", "--quiet", "--prune", "--no-tags", "origin")
        git(target, "checkout", "--quiet", *(["-B", f"task/{folder.name}", "--no-track"] if repo in edit else ["--detach"]), "origin/main")
        for branch in git(target, "for-each-ref", "--format=%(refname:short)", "refs/heads").splitlines():
            if branch != f"task/{folder.name}":
                git(target, "branch", "--quiet", "-D", branch)   # the clone's copy of a local branch
    return folder


def finish(base, name, abandon=False):
    folder = work_root(base) / name
    if not NAME.fullmatch(name) or not folder.is_dir() or not (abandon or (folder / "task.json").is_file()):
        raise Refused(f"不是本工具创建的工作区：{folder}")
    found = [] if abandon else problems(folder)
    if found:
        raise Refused("\n  - ".join(["这些内容还没保存，先处理：", *found]))
    return to_trash(base, folder)


def listing(base):
    root, lines = work_root(base), []
    for folder in sorted(set(root.iterdir()) - {root / "_trash"}) if root.is_dir() else []:
        try:
            record = json.loads((folder / "task.json").read_text(encoding="utf-8"))
            age = datetime.now() - datetime.strptime(record["created"], "%Y-%m-%d %H:%M")
            found = problems(folder, online=False)
            state = (f"{len(found)} 项未保存" if found else "看起来可以清理") + ("  超过 7 天，请处理" if age.days > 7 else "")
            lines.append(f"{folder.name}  {record['by']}  {age.days} 天  {state}\n     {record['purpose']}")
        except Refused as error:
            lines.append(f"{folder.name}  检查失败：{error}")
        except (OSError, ValueError, KeyError):
            lines.append(f"?? {folder.name}  来历不明，不是本工具创建的。问用户，不要自行处理")
    return lines or ["没有工作区"]


def tidy(base):
    """Only the fixed build folder and _trash; environment variables cannot point this anywhere else."""
    lines, build, trash = [], base.parent / "KanaMemory-Build", work_root(base) / "_trash"
    for item in sorted(build.iterdir()) if build.is_dir() else []:
        if not (item.is_dir() and not item.is_symlink() and OUTPUT.fullmatch(item.name)):
            continue
        age = (datetime.now().timestamp() - item.stat().st_mtime) / 86400
        packaged = any(item.rglob("*.apk")) or any(item.rglob("*.aab"))
        if age < (KEEP_DAYS if packaged else 1):
            lines.append(f"留下（{'含安装包，要留就移到成品，7 天后清理' if packaged else '不到一天，可能还在用'}）：{item.name}")
        else:
            lines.append(f"移进回收区：{to_trash(base, item).name}")
    for item in sorted(trash.iterdir()) if trash.is_dir() else []:
        stamp = TRASHED.fullmatch(item.name)
        try:
            if stamp and datetime.now() - datetime.strptime(stamp[1], "%Y%m%d-%H%M%S") > timedelta(days=KEEP_DAYS):
                # Git marks its objects read-only, which stops Windows from deleting them.
                shutil.rmtree(item, onexc=lambda function, path, _: (os.chmod(path, 0o600), function(path)))
                lines.append(f"已删除（超过 {KEEP_DAYS} 天）：{item.name}")
        except (OSError, ValueError) as error:
            lines.append(f"没删掉，下次再试：{item.name}（{error}）")
    return lines or ["没有要清理的"]


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        getattr(stream, "reconfigure", lambda **_: None)(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("new")
    create.add_argument("name")
    create.add_argument("--edit", nargs="+", choices=REPOS, required=True)
    create.add_argument("--by", required=True), create.add_argument("--purpose", required=True)
    end = sub.add_parser("finish")
    end.add_argument("name")
    end.add_argument("--abandon", action="store_true", help="skip the checks; only for a damaged workspace")
    sub.add_parser("list"), sub.add_parser("tidy")
    args = parser.parse_args(argv)
    try:
        base = home()
        if args.command == "new":
            print(f"已创建：{new(base, args.name, args.edit, args.by, args.purpose)}")
        elif args.command == "finish":
            print(f"已移进回收区，{KEEP_DAYS} 天内可以移回来：{finish(base, args.name, args.abandon)}")
        else:
            print("\n".join(listing(base) if args.command == "list" else tidy(base)))
    except (Refused, FileExistsError) as error:
        sys.exit(f"拒绝：{error}")


if __name__ == "__main__":
    main()
