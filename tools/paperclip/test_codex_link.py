"""Offline checks only. Does not need a service, worktree, model or account."""
import json
from pathlib import Path
import sys
import time
import unittest
import uuid
from datetime import datetime, timezone
sys.path.insert(0, str(Path(__file__).resolve().parent))
import codex_link as link

class TestLink(unittest.TestCase):
    def setUp(self):
        co, agent, task, run, parent, child, qa, source, ticket, receipt = map(str, [uuid.uuid4() for _ in range(10)])
        self.company, self.task, self.agent = co, task, agent
        self.run = dict(id=run, agentId=agent, companyId=co, status="succeeded", exitCode=0,
                        invocationSource="on_demand", sessionIdAfter=parent,
                        contextSnapshot={"wakeReason":"km-stage-"+task})
        def item(kind_, **params):
            return dict(type="item.completed",item=dict(type=kind_, **params))
        def tool(name):
            return item("collab_tool_call", sender_thread_id=parent, receiver_thread_ids=[child],
                        status="completed",tool=name)
        self.events = [{"type":"thread.started","thread_id":parent}, tool("spawn_agent"),
                       item("sub_agent_activity",kind="completed"), tool("wait"),
                       item("agent_message",text="TEST"), {"type":"turn.completed"}]
        self.g = dict(companyId=co, issueId=ticket, kind="technical", author=agent, reviewer=qa,
                      approval="synthetic-only",approved=True,authorRun=run,authorEnvelope=task,
                      sourceId=source,sourceIdentifier=source,candidateVersion=1,epoch=1,
                      candidateSha256=link.digest("TEST"),expires=int(time.time())+180,excluded=[])
        self.row = dict(companyId=co,id=source,status="in_progress",claimEpoch=1,
                        claimLeaseExpiresAt=datetime.fromtimestamp(time.time()+80,timezone.utc).isoformat())
        self.stop = {"admissionBlocked":False,"emergencyStopped":False}
        self.comment = dict(id=receipt,authorAgentId=qa,createdByRunId=run,companyId=co,issueId=ticket,
                            body='Technical receipt {"issue":"T-9","result":"PASS"}')
        self.comments = [self.comment]
        self.data = {"/companies/"+co:dict(id=co,status="active",name="TEST-KM-UNIT"),
                     "/companies/"+co+"/stop-status":self.stop,
                     "/heartbeat-runs/"+run:self.run, "/issues/"+source:{"kind":"thread","issue":self.row},
                     "/issues/"+ticket:dict(status="done",companyId=co,identifier="T-9"),
                     "/issues/"+ticket+"/comments":self.comments}

    def bind(self):
        self.run["resultJson"] = dict(stdout="\n".join(map(json.dumps,self.events)),summary="TEST")
        return link.bind_release(self.data.__getitem__,self.g,synthetic=True)

    def receipt(self):
        return link.receipt(self.data.__getitem__,self.company,self.g["reviewer"],self.run["id"],
                            self.g["issueId"],dict(issue="T-9",result="PASS"))

    def test_valid(self):
        g = self.bind()
        self.assertNotEqual(g["authorThread"],g["authorChild"])
        self.assertEqual(self.receipt(),self.comment["id"])

    def test_reject_stale_or_untrusted(self):
        for name, change in (
            ("agent matches reviewer",lambda: self.g.update(reviewer=self.agent)),
            ("same reviewer",lambda: self.g.update(excluded=[self.g["reviewer"]])),
            ("missing previous",lambda: self.g.update(candidateVersion=2)),
            ("incorrect grant",lambda: self.g.update(approval="authorized-technical-review")),
            ("limit exceeded",lambda: self.g.update(candidateVersion=3)),
            ("changed hash",lambda: self.g.update(candidateSha256="0"*64)),
            ("expired",lambda: self.g.update(expires=time.time()-1)),
            ("stop",lambda: self.stop.update(emergencyStopped=True)),
            ("admission",lambda: self.stop.update(admissionBlocked=True)),
            ("lease",lambda: self.row.update(claimEpoch=2)),
            ("expired lease",lambda: self.row.update(claimLeaseExpiresAt="2023-01-01T00:00:00Z")),
            ("completed",lambda: self.row.update(status="done")),
            ("wrong parent",lambda: self.events[1]["item"].update(sender_thread_id=self.agent)),
            ("different child",lambda: self.events[3]["item"].update(receiver_thread_ids=[self.agent])),
            ("child missing",lambda: self.events.pop(1)),
            ("extra child",lambda: self.events.insert(1,self.events[1])),
            ("missing finish",lambda: self.events.pop(2)),
            ("another tool",lambda: self.events[3]["item"].update(tool="exec")),
            ("unsafe reply",lambda: self.events[-2]["item"].update(text="HOLD")),
            ("missing turn",lambda: self.events.pop()),
            ("reused",lambda: self.run.update(sessionIdBefore=self.agent)),
            ("unsolicited",lambda: self.run.update(invocationSource="timer")),
            ("wrong stage",lambda: self.run.update(contextSnapshot={"wakeReason":"other"})),
            ("not advisory",lambda: self.run.update(issueId=self.task))):
            with self.subTest(name=name):
                self.setUp()
                change()
                self.assertRaises(ValueError, self.bind)

    def test_comments(self):
        for change in (dict(createdByRunId=self.task),dict(authorAgentId=self.agent),dict(deletedAt="then"),
                       dict(body='Technical receipt {"issue":"T-9","result":"RETURN"}')):
            self.setUp()
            self.comment.update(change)
            self.assertRaises(ValueError,self.receipt)
        self.setUp()
        self.comments.append(self.comment)
        self.assertRaises(ValueError,self.receipt)

    def test_on_demand(self):
        self.assertEqual(link.invocation(self.task),link.invocation(self.task))
        self.assertNotIn("issueId",link.invocation(self.task)["payload"])
        self.assertEqual(link.invocation(self.task,review=True)["payload"]["issueId"], self.task)

if __name__ == "__main__":
    unittest.main()

