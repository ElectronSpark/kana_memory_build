"""Construct a blind technical packet. This module never imports project code.

snapshot(repo) is a *technical allowlist* inventory, not a whole worktree
write monitor. Keep that inventory on the controller and only send pack(...).
Snapshots are trusted controller records. Relative paths use / on all systems.
"""
from __future__ import annotations

import ast
import copy
from functools import wraps
import hashlib
import os
from pathlib import Path
import re
import stat
import warnings


_APP = "app/src/kanamemory/"
_WORD = _APP + "app.py"
_ANSWER = _APP + "kana_practice/answering.py"
_PROOF = _APP + "kana_practice/evidence.py"
_META = "tools/check_metadata.py"
_WT, _KT, _MT = ("tests/test_" + s + ".py" for s in ("word_pitch", "kana_rating", "metadata"))
# The three receipts predate per-unit snapshots. Only the exact original
# group, bytes and selected units qualify. Never fall back to a whole file.
_ORIGINAL = (
    {_WORD: "12e1c8408623d386954dce448ff8782a6e7f26ba0bbd4accded8b410ee47ec39",
     _WT: "59a5ffdae17fc4901981bfa44de73d42e95d8a7a7da0b94d393a349b9a5c61a4"},
    {_ANSWER: "899cb984bb9211e06bf4b7d1297b59484913ac5f69033f7e5deea08244975468",
     _PROOF: "a5c56af9082b37ca00fe7cab5f51599ad859604f7f7eb5134c6028bcb571e5e4",
     _KT: "e10247f2f02b5c06cf901c66f3618e14c5ff78d321f2cf21eecd9d691fe1a906"},
    {_META: "520b73fec84f94013ec15c02a6b9945d45d7f81578cd25c4131106165bf4cd6d",
     _MT: "109cc29d981d9c3478625ab5348f406675f66c2b17fcca0aa10fc3c1bb0d027d"},
)
_FOCUS = {
    _WORD: {"show_word_question"},
    _WT: {"Box", "walk", "label", "WordPitchTests"},
    _ANSWER: {"KanaAnswering.grade", "KanaAnswering.rate"},
    _PROOF: {"AttemptEvidence", "AttemptFacts"},
    _KT: {"KanaRatingTests"},
    _META: {"require", "safe_child", "connect", "verify_source", "collect"},
    _MT: {"SourcePiecesTest"},
}
# Short synthetic test literals already present in the pinned fixtures.
# A revision may retain them, but may not introduce Japanese material.
_FIXTURES = {
    _WT: {"10c477b2569aa9d276ae5eb3fb76f426", "40ac7d0fd10288ae706b120e1160d203",
          "4cef96814184d968c6441958f7ec2d8d", "614459aa75868bbff3754bfc82631373",
          "98187bec4e05aab3f71ce4bc6f76ec23", "ad566980b87a5d5d9c9a32af534e2264"},
    _KT: {"cd2c97c04b7c0ce6f5226d064b7debb0", "f500b3b07ce5e1c78cea612abb66d358"},
}
_BLOCK = re.compile(
    r"(?:^|_)(?:ai|auth|backup|cache|conversation|credential[s]?|drafts?|example[s]?|"
    r"fixture[s]?|generated|history|key[s]?|lessons?|licenses?|logs?|materials?|"
    r"curriculum|translations|media|password[s]?|personal|private|profiles?|prompts?|sample[s]?|secret[s]?|"
    r"signing|tokens?|users?|archive[s]?|datasets?|corpus|raw|records?|textbook[s]?|seeds?|dumps?)(?:_|$)"
)
_TOOL = re.compile(r"(?:check|verify|validate|audit|build|inspect|test|parse|lint)_[a-z0-9_]+")
_PART = re.compile(r"[a-z_][a-z0-9_]{0,79}")
_SHA = re.compile(r"[a-f0-9]{64}")
_MAX_FILE = 384 * 1024
_MAX_PACKET = 48 * 1024
_MAX_FILES = 10
_SCHEMA = "technical-units-v1"


def _need(ok, reason="scope"):
    if not ok:
        raise ValueError("HOLD:" + reason)


def _sha(b):
    return hashlib.sha256(b).hexdigest()


def _permitted(project, name):
    if not isinstance(name, str) or not name.endswith(".py") or len(name) > 260:
        return False
    parts = name[:-3].split("/")
    if not all(_PART.fullmatch(s) and not _BLOCK.search(s) for s in parts):
        return False
    if name.startswith("tests/"):
        return len(parts) <= 4 and parts[-1].startswith("test_")
    if project == "app":
        return name.startswith(_APP) and len(parts) <= 7
    return project == "corelib" and len(parts) == 2 and parts[0] == "tools" and bool(_TOOL.fullmatch(parts[1]))


def _real(path, directory):
    info = path.lstat()
    _need(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT), "link")
    if directory:
        _need(stat.S_ISDIR(info.st_mode), "directory")
    else:
        _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, "link")
        _need(0 <= info.st_size <= _MAX_FILE, "file-size")
    return info


def _base(root):
    root = Path(root).absolute()
    _need(root.name in ("app", "corelib") and ".." not in root.parts and not root.as_posix().startswith("//"))
    _real(root, True)
    _need(root.resolve(strict=True) == root, "redirect")
    return root


def _targets(root):
    def walk(directory, depth):
        _real(directory, True)
        for p in sorted(directory.iterdir()):
            if not _PART.fullmatch(p.stem) or _BLOCK.search(p.stem):
                continue
            if p.suffix == ".py":
                rel = p.relative_to(root).as_posix()
                if _permitted(root.name, rel):
                    yield rel
            elif not p.suffix and depth > 0:
                info = p.lstat()
                if stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode):
                    yield from walk(p, depth - 1)
    for rel, depth in (("tests", 2), (_APP, 3) if root.name == "app" else ("tools", 0)):
        directory = root
        for piece in Path(rel).parts:
            directory /= piece
            try:
                _real(directory, True)
            except FileNotFoundError:
                break
        else:
            yield from walk(directory, depth)


def _read(root, name):
    _need(_permitted(root.name, name))
    p = root
    for part in name.split("/")[:-1]:
        p /= part
        _real(p, True)
    p /= name.split("/")[-1]
    info = _real(p, False)
    _need(p.resolve(strict=True) == p, "redirect")
    with p.open("rb") as f:
        _need(os.path.samestat(info, os.fstat(f.fileno())), "changed")
        data = f.read(_MAX_FILE + 1)
    end = _real(p, False)
    _need(os.path.samestat(info, end) and info.st_mtime_ns == end.st_mtime_ns
          and info.st_size == len(data) == end.st_size, "changed")
    return data


def _parsed(data):
    # UTF-8 only. Never process coding cookies, project imports or annotations.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return _trim_docs(ast.parse(data.decode("utf-8-sig")))


_FUNC = (ast.FunctionDef, ast.AsyncFunctionDef)


def _units(tree):
    """Class headers and direct methods are independent comparison units."""
    seen = {}
    for top in tree.body:
        if isinstance(top, ast.ClassDef):
            header = copy.copy(top)
            header.body = []
            pieces = [header, *top.body]
        else:
            pieces = [top]
        for node in pieces:
            in_class = isinstance(top, ast.ClassDef) and node is not pieces[0]
            parent = top.name if in_class else ""
            symbol = getattr(node, "name", "")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                symbol = (getattr(node, "module", ""), tuple(v.name for v in node.names))
            if isinstance(node, (ast.AnnAssign, ast.Assign)):
                t = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
                symbol = getattr(t, "id", "")
            label = (parent, type(node).__name__, symbol)
            seen[label] = seen.get(label, 0) + 1
            uid = _sha(repr((label, seen[label])).encode())
            digest = _sha(ast.dump(node, include_attributes=False).encode())
            yield uid, digest, top, node, parent, symbol


def _stamp(data):
    return dict(sha256=_sha(data), units={a: b for a, b, *_ in _units(_parsed(data))})


def _names(project, files):
    _need(isinstance(files, (list, tuple)) and 1 <= len(files) <= _MAX_FILES, "file-count")
    _need(all(_permitted(project, f) for f in files) and len(set(files)) == len(files))
    return sorted(files)


def _guard(func):
    # Do not relay a parser exception's source line, absolute path or OS text.
    @wraps(func)
    def run(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            if type(exc) is ValueError and re.fullmatch(r"HOLD:[a-z-]+", str(exc)):
                raise
            raise ValueError("HOLD:unreadable") from None
    return run


@_guard
def snapshot(root: Path, files=None) -> dict:
    """Return a JSON inventory containing file and statement digests, never old text."""
    root = _base(root)
    names = _targets(root) if files is None else _names(root.name, files)
    info = {}
    total = 0
    for name in names:
        _need(len(info) < 1200, "tree-size")
        data = _read(root, name)
        total += len(data)
        _need(total <= 20 * 1024 * 1024, "tree-size")
        info[name] = _stamp(data)
    return dict(schema=_SCHEMA, project=root.name, root_id=_sha(os.fsencode(root)),
                scope="all" if files is None else "listed", files=info)


def _valid(s):
    _need(s["schema"] == _SCHEMA and s["project"] in ("app", "corelib") and s["scope"] in ("all", "listed"), "snapshot")
    _need(_SHA.fullmatch(s["root_id"]), "snapshot")
    for k, v in s["files"].items():
        _need(_permitted(s["project"], k) and _SHA.fullmatch(v["sha256"]), "snapshot")
        _need(all(_SHA.fullmatch(a) and _SHA.fullmatch(b) for a, b in v["units"].items()), "snapshot")


@_guard
def changes(before, after) -> list[str]:
    _valid(before)
    _valid(after)
    _need(before["root_id"] == after["root_id"], "snapshot")
    _need((before["project"], before["scope"]) == (after["project"], after["scope"]), "snapshot")
    old, new = before["files"], after["files"]
    _need(old.keys() <= new.keys(), "deletion")
    _need(before["scope"] == "all" or old.keys() == new.keys(), "snapshot")
    return sorted(k for k, v in new.items() if k not in old or old[k]["sha256"] != v["sha256"])


@_guard
def changed(root: Path, before) -> list[str]:
    return changes(before, snapshot(root, None if before["scope"] == "all" else list(before["files"])))


def _trim_docs(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, *_FUNC)) and ast.get_docstring(node, clean=False) is not None:
            doc = node.body.pop(0)
            if not node.body and not isinstance(node, ast.Module):
                node.body.append(ast.copy_location(ast.Pass(), doc))
    return tree


_RESTRICT = re.compile(
    r"(?:[a-z]:[/\\]|\\\\|(?:^|[\s'\"(=])/(?:[\w.-]+/)+|[/\\]\.git[/\\]|"
    r"(?:https?|file|ssh)://|[\w.+-]{1,80}@\w+\.[a-z]+|(?:api[_-]?key|password|passwd|"
    r"credential|secret|private[_-]?key|access[_-]?token|bearer\s+|sk-[\w-]{12,}|"
    r"__author__|\b(?:author|reviewer|verdict)\b|(?:token|authorization)\s*[:=]|旧评|作者|独验|评语|个资|凭据|密码|"
    r"(?-i:\b(?:HOLD|PASS|RETURN)\b)|\bKAN-\d+\b|"
    r"[a-f0-9]{8}-[a-f0-9-]{27}|[\u202a-\u202e\u2066-\u2069]))", re.I)


def _neutral(code, tree, name):
    _need(len(code.encode()) <= _MAX_PACKET, "packet-size")
    # ast.unparse escapes a single regex backslash. The decoded literals are checked below.
    scan=code.replace(chr(92)*2,chr(92))
    # The local prepared-card selection and intake tuples share a generic
    # variable name. Only their exact, nonliteral expressions qualify.
    if name in (_APP+"continue_runtime.py",_APP+"course_runtime.py"):
        scan=re.sub(r"\btoken(?=\s*=\s*(?:PreparedKana\.capture\(|token\)|\(current_intake_override\(app\.store\)|\(local, mode, history\.last_rated_word))",
                    "pending_card",scan)
        scan=re.sub(r"\btoken(?=\)\s*:)","pending_card",scan)
    _need(not _RESTRICT.search(scan), "restricted")
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, (str, bytes)):
            s = n.value.decode() if isinstance(n.value, bytes) else n.value
            _need(len(s) <= 512 and not _RESTRICT.search(s), "literal")
            if re.search(r"[ぁ-ヿｦ-ﾟ]", s):
                _need(_sha(s.encode())[:32] in _FIXTURES.get(name, ()) or (name.startswith("tests/test_") and re.fullmatch(r"[ぁ-ヿ]",s)), "language")
            _need(not re.search(r"[一-鿿]{40}", s), "language")


def _select(data, name, old, *, original):
    tree = _parsed(data)
    parts = list(_units(tree))
    if old is not None:
        present={p[0] for p in parts}
        missing=old.keys()-present
        # The original review of the complete AttemptFacts class reported
        # cross-session overwrite. A single field was replaced by a collection.
        # Only the pinned class, its entire current body and this exact rename
        # qualify. Missing methods or any unrelated deletion are still refused.
        # A top-level import moved to a test method remains present in the
        # delivered code. Match its exact symbol and unmodified AST.
        if missing and name.startswith("tests/"):
            for element in ast.walk(tree):
                if isinstance(element, (ast.Import, ast.ImportFrom)):
                    sy=(getattr(element,"module",""),tuple(v.name for v in element.names))
                    uid=_sha(repr((("",type(element).__name__,sy),1)).encode())
                    if old.get(uid)==_sha(ast.dump(element,include_attributes=False).encode()):
                        missing.discard(uid)
        if missing:
            # Adding an imported dependency changes the group's symbol.
            # Prove the exact earlier import (including aliases) remains a
            # subsequence. The current declaration is included in the packet.
            for stmt in tree.body:
                if not isinstance(stmt, (ast.Import,ast.ImportFrom)):
                    continue
                if len(stmt.names)>40:
                    continue
                for index in range(len(stmt.names)):
                    prior=copy.copy(stmt)
                    prior.names=stmt.names[:index]+stmt.names[index+1:]
                    sy=(getattr(prior,"module",""),tuple(v.name for v in prior.names))
                    uid=_sha(repr((("",type(prior).__name__,sy),1)).encode())
                    if uid in missing and _sha(ast.dump(prior,include_attributes=False).encode())==old[uid]:
                        missing.discard(uid)
        if missing:
            field=lambda n:_sha(repr((("AttemptFacts","AnnAssign",n),1)).encode())
            _need(original and name==_PROOF and missing=={field("submission")}
                  and field("submissions") in present and field("submissions") not in old,
                  "unit-deletion")
    focus = _FOCUS[name] if original else set()
    matched = set()
    chosen, classes = [], {}
    for uid, digest, top, node, parent, symbol in parts:
        selected = set()
        if focus and isinstance(symbol, str):
            selected = focus & {parent, symbol if not parent or name == _WORD else parent + "." + symbol}
            matched.update(selected)
        include = selected or (old is not None and old.get(uid) != digest)
        if not include:
            continue
        _need(node.end_lineno - node.lineno < 240 or (name==_APP+"learning_store.py" and symbol=="_current" and node.end_lineno-node.lineno<400) or (isinstance(node, ast.ClassDef) and not node.body), "unit-size")
        if isinstance(top, ast.ClassDef):
            if top not in classes:
                cls = copy.copy(top)
                cls.body = []
                classes[top] = cls
                chosen.append(cls)
            if parent:
                classes[top].body.append(node)
        else:
            chosen.append(node)
    _need(matched == focus, "missing-focus")
    for cls in classes.values():
        if not cls.body:
            cls.body = [ast.Pass()]
    sliced = ast.Module(body=chosen, type_ignores=[])
    _need(chosen and any(isinstance(x, _FUNC + (ast.Assign, ast.AnnAssign, ast.AugAssign))
                         for x in ast.walk(sliced)), "no-code")
    code = ast.unparse(sliced)
    _neutral(code, sliced, name)
    _need(ast.dump(_parsed(code.encode())) == ast.dump(sliced), "roundtrip")
    return code


def _build(root, before, files, original_files, after):
    root = _base(root)
    names = _names(root.name, files)
    pinned = {}
    if original_files is not None:
        expected = _names(root.name, original_files)
        pinned = next((g for g in _ORIGINAL if set(g) == set(expected)), None)
        _need(pinned is not None, "unknown-original")
    if before is not None:
        _valid(before)
        for name, sha in pinned.items():
            _need(before["files"].get(name, {}).get("sha256") == sha, "original-drift")
        current = snapshot(root, None if before["scope"] == "all" else list(before["files"]))
        _need(after is None or after == current, "stale")
        _need(changes(before, current) == names, "coverage")
        for name in names:
            _need(before["files"].get(name, {}).get("units") != current["files"][name]["units"], "no-code")
        names = _names(root.name, list(set(names) | set(pinned)))
    out = []
    for name in sorted(names, key=lambda f: (f.startswith("tests/"), f)):
        data = _read(root, name)
        if before is None:
            _need(_sha(data) == pinned[name], "original-drift")
            if after is not None:
                _need(after["project"] == root.name and _stamp(data) == after["files"][name], "stale")
            old = None
        else:
            _need(_sha(data) == current["files"][name]["sha256"], "stale")
            old = before["files"].get(name, {}).get("units", {})
        label = "针对性测试" if name.startswith("tests/") else "候选实现"
        out.append("### " + label + "\n" + _select(data, name, old, original=name in pinned))
    text = "\n\n".join(out) + "\n"
    _need(len(text.encode()) <= _MAX_PACKET, "packet-size")
    return text


@_guard
def pack(root: Path, before, files: list[str], *, after=None) -> str:
    """Current code only. None requires the exact approved pre-snapshot group."""
    return _build(root, before, files, files if before is None else None, after)


@_guard
def repack(root: Path, before, files: list[str], original_files: list[str], *, after=None) -> str:
    """One revision of an original group. Verify the trusted full pre-revision
    inventory against the pinned group, then show current focus plus all edits.
    No prior candidate, identity or verdict is consumed or included.
    """
    _need(before is not None and before["scope"] == "all" and original_files is not None, "snapshot")
    return _build(root, before, files, original_files, after)

def checkpoint(root, before, end, files):
    """Capture an existing pinned revision at its signed-off workspace boundary.
    No later job's changes are mixed in, even when other units have progressed.
    """
    _need(before["scope"]==end["scope"]=="all","checkpoint")
    _need(changes(before,end)==sorted(files),"overlapping-changes")
    actual=snapshot(root,files)
    _need(actual["files"]=={k:end["files"][k] for k in files},"changed")
    initial={**before,"scope":"listed","files":{k:before["files"][k] for k in files}}
    return _build(root,initial,files,files,actual)



@_guard
def captured(root, before, names, end, *, legacy=False):
    """Read only exact technical files bound before the following order started."""
    root=_base(root)
    _valid(before)
    _valid(end)
    names=_names(root.name,names)
    _need(end==snapshot(root,names) and end["root_id"]==before["root_id"],"stale")
    if legacy:
        return checkpoint(root,before,{**before,"files":{**before["files"],**end["files"]}},names)
    slices=[]
    for name in sorted(names,key=lambda f:(f.startswith("tests/"),f)):
        data=_read(root,name)
        _need(_sha(data)==end["files"][name]["sha256"],"changed")
        old=before["files"].get(name,{}).get("units",{})
        _need(old!=end["files"][name]["units"],"unchanged")
        heading="针对性测试" if name.startswith("tests/") else "候选实现"
        slices.append("### "+heading+chr(10)+_select(data,name,old,original=False))
    text=(chr(10)*2).join(slices)+chr(10)
    _need(len(text.encode())<=_MAX_PACKET,"packet-size")
    return text


