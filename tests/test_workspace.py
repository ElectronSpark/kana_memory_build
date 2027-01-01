"""Exercise the workspace tool on throwaway repositories with a local origin."""
import json
import os
import subprocess
import time
from datetime import datetime, timedelta

import pytest

import workspace as w


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(repo), *args],
                          check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def base(tmp_path):
    base = tmp_path / "KanaMemory"
    for name in w.REPOS:
        origin, repo = tmp_path / "origin" / name, base / name
        origin.mkdir(parents=True)
        git(origin, "init", "-q", "--bare", "-b", "main")
        repo.mkdir(parents=True)
        git(repo, "init", "-q", "-b", "main")
        (repo / ".gitignore").write_text("out/\n__pycache__/\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "base")
        git(repo, "remote", "add", "origin", str(origin))
        git(repo, "push", "-q", "-u", "origin", "main")
    return base


@pytest.fixture
def task(base):
    return w.new(base, "12-demo", ["app"], "Codex", "演示")


def test_one_folder_holds_the_whole_task(base, task):
    assert task == base.parent / "KanaMemory-Work" / "12-demo"
    assert git(task / "src/app", "branch", "--show-current") == "task/12-demo"
    assert git(task / "src/corelib", "branch", "--list", "--format=%(refname:short)") in ("", "(HEAD detached at origin/main)")
    assert json.loads((task / "task.json").read_text(encoding="utf-8"))["purpose"] == "演示"


def trashed(base):
    return sorted((base.parent / "KanaMemory-Work" / "_trash").iterdir())


def test_clean_task_moves_to_trash_and_main_checkout_is_untouched(base, task):
    cache = task / "src/app/__pycache__"
    cache.mkdir()
    (cache / "x.pyc").write_bytes(b"x")
    before = git(base / "app", "for-each-ref")
    (task / "KanaMemory-Build/verify-20270101-000000-x").mkdir(parents=True)
    w.finish(base, "12-demo")
    assert not task.exists()
    assert len(trashed(base)) == 1 and (trashed(base)[0] / "src/app/.git").is_dir()
    assert git(base / "app", "for-each-ref") == before


@pytest.mark.parametrize("path", [
    "src/app/new.txt", "src/app/中文 名.txt", "src/corelib/out/candidate.json", "src/app/__pycache__/only.txt",
    "src/extra/a.txt", "src/note.txt", "KanaMemory-Build/result.json", "keep/report.md", "mystery.zip"])
def test_anything_unsaved_blocks_cleanup(base, task, path):
    target = task / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("only copy")
    with pytest.raises(w.Refused):
        w.finish(base, "12-demo")
    assert target.read_text() == "only copy"


def test_modified_file_blocks_cleanup(base, task):
    (task / "src/app/.gitignore").write_text("changed\n")
    with pytest.raises(w.Refused, match="未提交"):
        w.finish(base, "12-demo")


def test_commits_must_be_on_origin(base, task):
    app = task / "src/app"
    (app / "a.txt").write_text("a")
    git(app, "add", "-A")
    git(app, "commit", "-qm", "work")
    with pytest.raises(w.Refused, match="没推送"):
        w.finish(base, "12-demo")
    # Like a pull request whose squash merge left these commits out of main.
    git(app, "push", "-q", "origin", "HEAD:refs/pull/1/head")
    assert w.problems(task) == []
    w.finish(base, "12-demo")
    assert not task.exists()


def test_detached_commits_are_noticed(base, task):
    core = task / "src/corelib"
    (core / "a.txt").write_text("a")
    git(core, "add", "-A")
    git(core, "commit", "-qm", "work")
    with pytest.raises(w.Refused, match="没推送"):
        w.finish(base, "12-demo")


def test_foreign_folders_are_reported_and_never_removed(base, task):
    foreign = task.parent / "13-foreign"
    foreign.mkdir()
    with pytest.raises(w.Refused):
        w.finish(base, "13-foreign")
    assert foreign.exists()
    assert any("来历不明" in line for line in w.listing(base))


@pytest.mark.parametrize("name", ["final-v2", "../12-x", "12", "12-结果"])
def test_unclear_names_are_refused(base, name):
    with pytest.raises(w.Refused):
        w.new(base, name, ["app"], "Codex", "x")


def commit(repo):
    (repo / "b.txt").write_text("b")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "work")


@pytest.mark.parametrize("leave", [("checkout", "-q", "--detach", "origin/main"), ("checkout", "-q", "-b", "other", "origin/main")])
def test_leaving_the_task_branch_does_not_hide_its_commits(base, task, leave):
    commit(task / "src/app")
    git(task / "src/app", *leave)
    with pytest.raises(w.Refused, match="task/12-demo 有 1 个提交没推送"):
        w.finish(base, "12-demo")


def test_branch_deleted_on_origin_counts_as_unsaved(base, task):
    commit(task / "src/app")
    git(task / "src/app", "push", "-q", "origin", "HEAD:refs/heads/task/12-demo")
    git(base.parent / "origin/app", "update-ref", "-d", "refs/heads/task/12-demo")
    with pytest.raises(w.Refused, match="没推送"):
        w.finish(base, "12-demo")


def test_stash_blocks_cleanup(base, task):
    (task / "src/app/.gitignore").write_text("out/\n__pycache__/\nx\n")
    git(task / "src/app", "stash")
    with pytest.raises(w.Refused, match="stash"):
        w.finish(base, "12-demo")


def test_same_branch_in_main_checkout_survives(base):
    commit(base / "app")
    git(base / "app", "branch", "task/12-demo")
    w.new(base, "12-demo", ["app"], "Codex", "x")
    w.finish(base, "12-demo")
    assert git(base / "app", "rev-parse", "task/12-demo") == git(base / "app", "rev-parse", "main")


def test_unreachable_origin_or_broken_clone_refuses_but_list_still_works(base, task):
    (base.parent / "origin/app").rename(base.parent / "origin/gone")
    with pytest.raises(w.Refused):
        w.finish(base, "12-demo")
    (task / "src/builder/.git").rename(base.parent / "builder-git")
    with pytest.raises(w.Refused):
        w.finish(base, "12-demo")
    assert task.exists() and "12-demo" in w.listing(base)[0]


def age(path, days):
    old = time.time() - days * 86400
    os.utime(path, (old, old))


def test_tidy_moves_old_output_and_ignores_the_environment(base, monkeypatch):
    monkeypatch.setenv("KM_BUILD_ROOT", str(base))
    (base / "run-mine").mkdir()
    age(base / "run-mine", 9)
    root = base.parent / "KanaMemory-Build"
    for name in ("run-old", "run-new", "run-apk", "run-apk-old", ".venv", "toolchain"):
        (root / name).mkdir(parents=True)
    (root / "run-apk/a.apk").write_text("apk")
    (root / "run-apk-old/a.aab").write_text("aab")
    age(root / "run-apk-old", 9)
    for name in ("run-old", "run-apk", ".venv", "toolchain"):
        age(root / name, 2)
    w.tidy(base)
    assert sorted(p.name for p in root.iterdir()) == [".venv", "run-apk", "run-new", "toolchain"]
    assert (base / "run-mine").is_dir() and [p.name.split("--")[0] for p in trashed(base)] == ["run-apk-old", "run-old"]


def test_only_trash_older_than_seven_days_is_deleted(base):
    trash = base.parent / "KanaMemory-Work" / "_trash"
    for days, name in ((8, "old"), (6, "recent")):
        item = trash / f"{name}--{datetime.now() - timedelta(days=days):%Y%m%d-%H%M%S}"
        item.mkdir(parents=True)
        (item / "f").write_text("x")
        (item / "f").chmod(0o444)
    (trash / "put-here-by-hand").mkdir()
    (trash / "a-file--20200101-000000").write_text("x")
    (trash / "bad-stamp--20201399-000000").mkdir()
    assert sum("没删掉" in line for line in w.tidy(base)) == 2
    assert [p.name.split("--")[0] for p in trashed(base)] == ["a-file", "bad-stamp", "put-here-by-hand", "recent"]


def test_failed_creation_can_be_retried(base):
    origin = base.parent / "origin/builder"
    origin.rename(origin.with_name("offline"))
    with pytest.raises(w.Refused, match="半成品"):
        w.new(base, "12-demo", ["app"], "Codex", "x")
    origin.with_name("offline").rename(origin)
    assert w.new(base, "12-demo", ["app"], "Codex", "x").is_dir()


def test_damaged_workspace_can_be_abandoned_into_trash(base, task):
    (task / "src/app/.git").rename(base.parent / "app-git")
    (task / "task.json").unlink()
    with pytest.raises(w.Refused):
        w.finish(base, "12-demo")
    w.finish(base, "12-demo", abandon=True)
    assert len(trashed(base)) == 1


def test_losing_a_race_for_the_same_name_leaves_the_winner_alone(base, task, monkeypatch):
    monkeypatch.setattr(w.Path, "exists", lambda self: False)
    with pytest.raises(FileExistsError):
        w.new(base, "12-demo", ["app"], "Claude", "x")
    monkeypatch.undo()
    assert (task / "src/app/.git").is_dir() and not (task.parent / "_trash").exists()
