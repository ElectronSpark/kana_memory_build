"""Native Paperclip <-> Codex bindings. No activation, dispatch, user approval or source closure."""
import hashlib
import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path


def require(value, reason):
    if not value:
        raise ValueError(reason)


def ident(value):
    require(str(uuid.UUID(value)) == value, "noncanonical id")
    return value


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


DEVELOPMENT = "development-v1"
INCREMENT = "increment-only"
THIRD_BASIS = "call_13983b9e73bb48648aa168c18e952d40"


def _unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "ambiguous JSON")
    return result


def verdict(answer):
    """No default, inferred verdict, repaired JSON or board-authored justification."""
    result = json.loads(answer, object_pairs_hook=_unique)
    require(type(result) is dict and set(result) == {"result", "reason"}
            and result["result"] in ("PASS", "RETURN", "HOLD"), "invalid decision")
    reason = result["reason"]
    require(isinstance(reason, str) and 4 <= len(reason) <= 800
            and reason == reason.strip() and reason.isprintable()
            and re.search(r"[^\W\d_]", reason) and "@" not in reason,
            "missing or unsafe reason")
    return result


def invocation(stage_id, *, review=False):
    """An advisory run has no issue-disposition contract. A REVIEW may close only itself."""
    sid = ident(stage_id)
    body = {"issueId": sid, "taskId": sid} if review else {"kmStageId": sid}
    return dict(forceFreshSession=True, reason="km-stage-" + sid, payload=body,
                idempotencyKey="km-stage-" + sid)


def check_run(run, company, role, stage, *, child=False):
    """Require native events from exactly one fresh successful run, never a parent assertion."""
    require(run["companyId"] == ident(company) and run["agentId"] == ident(role), "wrong role")
    require(run["invocationSource"] == "on_demand" and run["status"] == "succeeded"
            and run["exitCode"] == 0 and not run.get("issueId"), "not a completed advisory run")
    require(run["contextSnapshot"]["wakeReason"] == "km-stage-" + ident(stage)
            and not run.get("sessionIdBefore"), "unbound or resumed")
    result = run["resultJson"]
    events = [json.loads(line) for line in result["stdout"].splitlines() if line.strip()]
    threads = [ident(e["thread_id"]) for e in events if e["type"] == "thread.started"]
    require(len(threads) == 1 and threads[0] == run["sessionIdAfter"], "thread mismatch")
    require(sum(e["type"] == "turn.completed" for e in events) == 1
            and not any(e["type"] in ("turn.failed", "error") for e in events), "unclear turn")
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    text = result["summary"].strip()
    require(text and text.upper() != "HOLD" and items and items[-1]["type"] == "agent_message"
            and items[-1]["text"].strip() == text, "no matching reply")
    spawned = None
    if child:
        require(all(i["type"] in ("agent_message", "collab_tool_call", "sub_agent_activity")
                    for i in items), "unexpected tool")
        calls = [i for i in items if i["type"] == "collab_tool_call"]
        require(all(i["tool"] in ("spawn_agent", "wait", "wait_agent", "close_agent")
                    and i["status"] == "completed" and i["sender_thread_id"] == threads[0]
                    for i in calls), "uncertain child")
        one = [i for i in calls if i["tool"] == "spawn_agent"]
        require(len(one) == 1 and len(one[0]["receiver_thread_ids"]) == 1, "not a single author")
        spawned = ident(one[0]["receiver_thread_ids"][0])
        require(spawned != threads[0] and all(set(i["receiver_thread_ids"]) <= {spawned} for i in calls)
                and any(i["tool"] in ("wait", "wait_agent") for i in calls), "wrong child")
        completed = [i for i in items if i["type"] == "sub_agent_activity" and i["kind"] == "completed"]
        require(len(completed) == 1 and items.index(completed[0]) > items.index(one[0]), "missing child end")
    else:
        require(all(i["type"] == "agent_message" for i in items), "unexpected tool")
    return dict(agent=role, run=ident(run["id"]), envelope=stage, thread=threads[0],
                child=spawned, candidateSha256=digest(text))


def _native_stdout(get, run):
    """Recover the complete Codex stream from this run's own paged log, never a summary."""
    rid = ident(run["id"])
    ref = run["logRef"]
    store = run["logStore"]
    size = run["logBytes"]
    require(ref and store and type(size) is int and 0 < size <= 32000000, "missing log binding")
    offset, pages = 0, []
    # Refuse an unexpectedly large or cycling log. Join before splitting JSONL:
    # pages may split a log record, chunks may split a Codex event.
    for _ in range(260):
        page = get(f"/heartbeat-runs/{rid}/log?offset={offset}&limitBytes=250000")
        require(page["runId"] == rid and page["store"] == store and page["logRef"] == ref,
                "unbound native log")
        chunk = page["content"]
        require(isinstance(chunk, str), "invalid log page")
        following = page.get("nextOffset")
        if following is None:
            pages.append(chunk)
            break
        require(type(following) is int and offset < following <= size and chunk, "missing log page")
        # The HTTP reader decodes each byte range independently. Resume at a
        # complete line, not at a partial UTF-8 code point. A single long
        # record may fill a page. Verify the reconstructed byte stream below.
        end = chunk.rfind("\n") + 1
        part = chunk[:end] if end else chunk.rstrip("\ufffd")
        offset += len(part.encode("utf-8"))
        require(part and offset <= following, "invalid page boundary")
        pages.append(part)
    else:
        raise ValueError("incomplete native log")
    raw = "".join(pages)
    require(len(raw.encode("utf-8")) == size and digest(raw) == run["logSha256"],
            "incomplete or changed log")
    stdout, attempt, seq = [], None, 0
    for line in raw.split("\n"):
        if not line.strip():
            continue
        row = json.loads(line, object_pairs_hook=_unique)
        require(type(row["seq"]) is int and row["seq"] == seq + 1,
                "native log gap or replay")
        seq = row["seq"]
        require(row["attemptId"] and (attempt is None or attempt == row["attemptId"]),
                "ambiguous attempt")
        attempt = row["attemptId"]
        if row["stream"] == "stdout":
            stdout.append(row["chunk"])
    text = "".join(stdout)
    require(text.strip(), "missing native output")
    return text


def development_run(run, company, role, stage, *, get=None):
    """Evidence of participation, not authorship of every byte or technical acceptance.

    A development stage is an on-demand Codex run, not an upstream REVIEW issue.
    Its returned text is a report. The candidate is separately selected and hashed
    by the issuer from the allowed source files at the recorded revision.
    """
    rid = ident(run["id"])
    require(run["companyId"] == ident(company) and run["agentId"] == ident(role)
            and run["invocationSource"] == "on_demand" and not run.get("issueId")
            and run["status"] == "succeeded" and type(run["exitCode"]) is int
            and run["exitCode"] == 0, "not a successful development run")
    context = run["contextSnapshot"]
    require(context["wakeReason"] == "km-stage-" + ident(stage)
            and not context.get("issueId") and not context.get("taskId")
            and not run.get("sessionIdBefore"), "unbound or resumed development run")
    result = run["resultJson"]
    stdout = result["stdout"]
    if (get is not None and run.get("logRef")) or result.get("truncated") or result.get("stdoutTruncated"):
        require(get is not None, "native log required")
        stdout = _native_stdout(get, run)
    events = []
    for line in stdout.split("\n"):
        if not line.strip():
            continue
        # The launcher prints a short non-JSON banner before thread.started.
        if not events and not line.lstrip().startswith("{"):
            continue
        event = json.loads(line, object_pairs_hook=_unique)
        require(isinstance(event, dict) and event.get("type"), "invalid native event")
        events.append(event)
    require(events and events[0]["type"] == "thread.started"
            and events[-1]["type"] == "turn.completed", "incomplete native events")
    thread = ident(events[0]["thread_id"])
    kinds = [e["type"] for e in events]
    require(thread == run["sessionIdAfter"] and kinds.count("thread.started") == 1
            and kinds.count("turn.started") == kinds.count("turn.completed") == 1
            and not {"error", "turn.failed", "turn.interrupted"}.intersection(kinds),
            "ambiguous development turn")
    items = [e["item"] for e in events if e["type"] == "item.completed"]
    require(items and items[-1]["type"] == "agent_message", "no final report")
    text = items[-1]["text"].strip()
    summary = result["summary"].strip()
    # Only accept a matching complete report or the adapter's 500-character
    # preview. In both cases bind the entire original report, never the preview.
    require(text and not re.match(r"^HOLD\b", text, re.I) and
            (text == summary or (len(text) > 500 and summary in
             (text[:500].rstrip(), text[:500] + "…", text[:499] + "…"))),
            "no matching author report")
    children, ended, seen = [], 0, set()
    recontact = False
    for item in items:
        if item["type"] not in ("collab_tool_call", "sub_agent_activity"):
            continue  # Development may use ordinary tools. Tool output is never a child event.
        require(item["id"] and item["id"] not in seen, "duplicate child event")
        seen.add(item["id"])
        if item["type"] == "collab_tool_call":
            targets = [ident(t) for t in item["receiver_thread_ids"]]
            require(item["sender_thread_id"] == thread and item["status"] == "completed",
                    "unconfirmed collaboration")
            if item["tool"] == "spawn_agent":
                require(len(targets) == 1 and targets[0] != thread and targets[0] not in children,
                        "ambiguous development child")
                children.extend(targets)
            else:
                require(set(targets) <= set(children), "unbound collaborator")
        elif item["kind"] == "completed":
            # This CLI emits no child id on sub_agent_activity. Check the number
            # of distinct end events, without attributing an answer to a child.
            # A completed single child may be consulted again during the same
            # parent turn. Count only the single identity, never an extra author.
            if ended == len(children):
                require(len(children)==1 and recontact, "unexpected child end")
            else:
                ended += 1
            recontact = False
        else:
            recontact = item["kind"]=="interacted" and ended==len(children)==1
            require(item["kind"] not in ("failed", "interrupted", "errored"), "child failure")
    require(children and ended == len(children), "missing native child or child end")
    return dict(agent=role, run=rid, envelope=stage, thread=thread, child=children[0],
                children=children, summarySha256=digest(text), stdoutSha256=digest(stdout))


def development_evidence(get, g):
    """Reconstruct the exact author binding for the issuer and the QA process."""
    company, role, stage = (ident(g[k]) for k in ("companyId", "author", "authorEnvelope"))
    rid = ident(g["authorRun"])
    proof = development_run(get("/heartbeat-runs/" + rid), company, role, stage, get=get)
    require(proof["run"] == rid, "run changed")
    return dict(authorThread=proof["thread"], authorChild=proof["child"],
                authorChildren=proof["children"], authorSummarySha256=proof["summarySha256"],
                authorStdoutSha256=proof["stdoutSha256"])


def increment_checks(g):
    checks = g["checks"]
    require(isinstance(checks, list) and checks and all(isinstance(c, str) and c.strip()
            for c in checks), "missing increment checks")
    require(g["checksSha256"] == digest(json.dumps(checks, ensure_ascii=False, separators=(",", ":")))
            and re.fullmatch("[0-9a-f]{64}", g["candidateSha256"]), "bad increment binding")
    return checks


def extension_proof(g):
    """Bind the issuer's two findings to the exact revision. This is not an approval."""
    claim = {k: g[k] for k in ("companyId", "sourceId", "sourceIdentifier", "key",
             "revision", "candidateVersion", "authorRun", "candidateSha256", "checksSha256")}
    claim["extension"] = {k: g["extension"][k] for k in
                          ("basis", "rootCause", "newCounterexample", "distinct")}
    return digest(json.dumps(claim, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def third_requested(g, *, synthetic):
    v = g["candidateVersion"]
    require(type(v) is int and v in (1, 2, 3), "revision")
    if v != 3:
        require("extension" not in g, "extension outside third review")
        return False
    require(not synthetic and g.get("mode") == DEVELOPMENT and g["kind"] == "technical"
            and g["approved"] is True and g["approval"] == "authorized-technical-review",
            "third review outside development")
    ext = g["extension"]
    require(type(ext) is dict and set(ext) == {"basis", "rootCause", "newCounterexample", "distinct", "proof"}
            and ext["basis"] == THIRD_BASIS and ext["distinct"] is True,
            "conditional extension required")
    cause, example = ext["rootCause"], ext["newCounterexample"]
    require(all(type(s) is str and s.strip() and re.search(r"[\u3400-\u9fff]", s)
                for s in (cause, example)) and cause.strip() != example.strip()
            and ext["proof"] == extension_proof(g), "unbound cause or counterexample")
    return True


def _original(path):
    require(path.resolve() == path and path.is_file() and path.stat().st_nlink == 1
            and path.stat().st_size <= 1024 * 1024, "invalid original")
    return path.read_bytes()


def _record(path):
    return json.loads(_original(path), object_pairs_hook=_unique)


def _prior_return(get, root, g, version):
    """Read a previous exclusive claim and its original, attributable RETURN."""
    co, source = g["companyId"], g["sourceIdentifier"]
    lock = digest(json.dumps([co, source, g["revision"], version]))
    ref = _record(root / ("claim-" + lock + ".json"))
    task, grant, rid = (ident(ref[k]) for k in ("task", "grant", "run"))
    ticket = root / task
    folder = ticket / grant
    old = _record(ticket / "release.json")
    binding = _record(folder / "binding.json")
    agent = ident(old["reviewer"])
    result = _record(folder / "delivered.json")
    require(binding["grant"] == old and binding["ids"] == [co, agent, rid, task, result["issue"]]
            and old["issueId"] == task and old["grantId"] == grant == result["grant"]
            and old["candidateVersion"] == version and not third_requested(old, synthetic=False)
            and old["approved"] is True and old["reviewer"] not in old["excluded"],
            "wrong prior return binding")
    require(all(old[k] == g[k] for k in ("companyId", "sourceId", "sourceIdentifier", "key",
                "revision", "mode", "kind", "approval", "author", "checks", "checksSha256"))
            and (old.get("material") == "bilingual-original-v1") ==
                (g.get("material") == "bilingual-original-v1"), "changed review scope")
    candidate = _original(ticket / "candidate.txt")
    require(hashlib.sha256(candidate).hexdigest() == old["candidateSha256"] == result["candidateSha256"]
            and result["checksSha256"] == g["checksSha256"] and result["scope"] == INCREMENT,
            "prior candidate or checks mismatch")
    # The local release must still agree with the native author run and all of its child ids.
    require(all(old[k] == value for k, value in development_evidence(get, old).items()),
            "prior author mismatch")
    start = _record(folder / "start.json")
    pre = _record(folder / "preflight.json")
    raw = _original(folder / "reply.json")
    reply = json.loads(raw, object_pairs_hook=_unique)
    thread = ident(result["thread"])
    require(thread == reply["thread"] == pre["thread"] == start["thread"]
            and start["ephemeral"] is True and start["reportedIsolated"] is True
            and start["sandbox"] == "readOnly" and start["sourceList"] == start["workspaceRoots"]
            == start["preexistingTurns"] == [] and pre["answer"].strip() == "NNNNNN"
            and pre["id"] != reply["id"] and _record(folder / "exit.json") == {"code": 0},
            "unverified prior seat")
    if old.get("material") == "bilingual-original-v1":
        blind = _record(folder / "blind-answer.json")
        require(blind["thread"] == thread and blind["id"] not in (pre["id"], reply["id"])
                and blind["answer"].strip() and not blind["answer"].strip().upper().startswith("HOLD"),
                "missing blind answer")
    sent = _record(folder / "input.json")
    material = json.dumps(dict(checks=g["checks"], candidate=candidate.decode()), ensure_ascii=False)
    require(sent["prompt"].endswith(material) and pre["at"] <= sent["at"] <= reply["at"],
            "wrong prior input")
    decision = verdict(reply["answer"])
    require(result["result"] == decision["result"] == "RETURN"
            and decision["reason"] == result["reason"] and result["sha256"] == hashlib.sha256(raw).hexdigest()
            and _record(folder / "pending.json") == result, "missing original RETURN")
    run = get("/heartbeat-runs/" + rid)
    require(run["id"] == rid and run["companyId"] == co and run["agentId"] == agent
            and run["status"] == "succeeded" and run["exitCode"] == 0
            and run["invocationSource"] == "on_demand"
            and run["issueId"] == run["contextSnapshot"]["taskId"] == task,
            "prior QA run mismatch")
    receipt(get, co, agent, rid, task, result)
    return old, result, rid


def third_evidence(get, g, control):
    """Issuer and process use the same checks, before any third-review material is sent."""
    require(control is not None and third_requested(g, synthetic=False), "third review not granted")
    control = Path(control).absolute()
    roster = _record(control / "team.json")
    agents = {ident(r["id"]) for r in roster.values()}
    third = ident(g["reviewer"])
    extra = _record(control / "extra-reviewer.json")
    require(len(agents) == len(roster) == 8 and third not in agents
            and extra == dict(id=third, companyId=g["companyId"], name="独验丙", adapter="process"),
            "wrong additional reviewer")
    qa = {roster[n]["id"] for n in ("独验甲", "独验乙") if roster[n]["adapter"] == "process"}
    owner = roster[{"app": "程序负责人", "corelib": "内容负责人"}[g["key"].split("/", 1)[0]]]
    require(owner["adapter"] == "codex_local" and g["author"] == owner["id"]
            and type(g["excluded"]) is list and len(qa) == 2 and qa <= set(g["excluded"])
            and third not in g["excluded"], "expected both prior reviewers excluded")
    prior = [_prior_return(get, control.parent / "reviews", g, n) for n in (1, 2)]
    first, second = (row[0] for row in prior)
    require({first["reviewer"], second["reviewer"]} == qa
            and first["reviewer"] in second["excluded"] and prior[0][2] != prior[1][2],
            "prior independent identities required")
    require(all(len({first[k], second[k], g[k]}) == 3 for k in ("issueId", "grantId",
                "candidateSha256", "authorRun", "authorEnvelope")), "review or candidate replay")
    threads = [t for stage in (first, second, g)
               for t in (stage["authorThread"], *stage["authorChildren"])]
    threads.extend(result["thread"] for _, result, _ in prior)
    require(len(set(threads)) == len(threads), "reused thread")
    require(all(g["extension"]["newCounterexample"].strip() != result["reason"].strip()
                for _, result, _ in prior), "copied prior reason")
    return set(threads)


def current(get, grant, *, synthetic):
    """Recheck admission and the primary, not just a local grant or the REVIEW ticket."""
    company = ident(grant["companyId"])
    # stop-status is a board-only endpoint. The issuer checks it before issuing
    # a short-lived release. The agent checks its own live company, run and lease.
    company_info = get("/companies/" + company)
    require(company_info["id"] == company and company_info["status"] == "active", "company stopped")
    require(grant["stopCheckedAt"] <= time.time() < grant["expires"] <= grant["stopCheckedAt"] + 450,
            "expired release")
    uid = ident(grant["sourceId"])
    raw = get("/issues/" + uid)
    obj = raw["issue"] if raw.get("kind") == "thread" else raw
    dev = grant.get("mode") == DEVELOPMENT
    require(obj["id"] == uid and obj["companyId"] == company and uid != grant["issueId"]
            and (dev or uid != grant["authorEnvelope"]), "wrong source")
    if dev:
        require(not synthetic and ident(grant["authorEnvelope"]) != ident(grant["issueId"])
                and obj["assigneeAgentId"] == grant["author"]
                and not any(obj.get(k) for k in ("assigneeUserId", "executionRunId", "checkoutRunId",
                                                  "blockedByIssueIds")), "inactive development owner")
    if synthetic:
        require(raw.get("kind") == "thread" and grant["sourceIdentifier"] == uid
                and obj["status"] == "in_progress" and obj["claimEpoch"] == grant["epoch"]
                and datetime.fromisoformat(obj["claimLeaseExpiresAt"]).timestamp() > time.time(),
                "expired test claim")
    else:
        require(obj["identifier"] == grant["sourceIdentifier"] and obj["status"] == "in_review"
                and obj["updatedAt"] == grant["sourceUpdatedAt"], "source changed")
    return obj


def receipt(get, company, reviewer, run_id, review_id, result):
    """Read back the actual comment, including its author run. No mutation on ambiguity."""
    obj = get("/issues/" + ident(review_id))
    require(obj["status"] == "done" and obj["companyId"] == company
            and obj["identifier"] == result["issue"], "wrong review envelope")
    entries = get("/issues/" + review_id + "/comments")
    candidates = [e for e in entries if e["body"].startswith("Technical receipt ")]
    require(len(candidates) == 1, "ambiguous receipt")
    event = candidates[0]
    require(event["authorAgentId"] == ident(reviewer) and event["createdByRunId"] == ident(run_id)
            and event["companyId"] == company and event["issueId"] == review_id
            and not event.get("deletedAt") and json.loads(event["body"].split(" ", 2)[2]) == result,
            "receipt mismatch")
    return event["id"]

def third_claim(control, g):
    # Source-scoped entitlement: a different revision must not refresh the allowance.
    key = digest(json.dumps([ident(g["companyId"]), ident(g["sourceId"]), THIRD_BASIS]))
    return Path(control).parent / "reviews" / ("third-" + key + ".json")


def bind_release(get, grant, *, synthetic, control=None):
    """Board-side verification of an already authorized review. This does not grant authority.

    The trusted issuer provides the exact revision, reviewer, excludes, and expected digests.
    No writes. Fail before creating the material directory if a role or revision is stale.
    """
    g = dict(grant)
    require(g["approved"] is True and g["kind"] == "technical" and
            g["approval"] == ("synthetic-only" if synthetic else "authorized-technical-review"),
            "authority")
    company = ident(g["companyId"])
    name = get("/companies/" + company)["name"]
    require(name.startswith("TEST-") if synthetic else name == "KanaMemory", "wrong host")
    state = get("/companies/" + company + "/stop-status")
    require(state["emergencyStopped"] is False and state["admissionBlocked"] is False, "stopped")
    g["stopCheckedAt"] = time.time()
    require(ident(g["author"]) != ident(g["reviewer"]) and g["reviewer"] not in g["excluded"],
            "role conflict")
    third = third_requested(g, synthetic=synthetic)
    require(g["candidateVersion"] == 1 or g["excluded"], "revision")
    if not synthetic and control is not None and not third:
        roster = _record(Path(control).absolute() / "team.json")
        require(g["reviewer"] in {roster[n]["id"] for n in ("独验甲", "独验乙")
                                   if roster[n]["adapter"] == "process"}, "ordinary QA only")
    if g.get("mode") == DEVELOPMENT:
        require(not synthetic and type(g["candidateVersion"]) is int, "not development")
        increment_checks(g)
        g.update(development_evidence(get, g))
        if third:
            third_evidence(get, g, control)
            require(not third_claim(control, g).exists(), "third review already reserved")
    else:
        check = get("/heartbeat-runs/" + ident(g["authorRun"]))
        proof = check_run(check, company, g["author"], g["authorEnvelope"], child=True)
        require(proof["run"] == g["authorRun"] and proof["candidateSha256"] == g["candidateSha256"],
                "not this candidate")
        g.update(authorThread=proof["thread"], authorChild=proof["child"])
    current(get, g, synthetic=synthetic)
    return g
