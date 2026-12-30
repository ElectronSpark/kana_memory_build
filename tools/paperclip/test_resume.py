"""Offline journal replay. Run with python -I -B -S -X utf8 test_resume.py."""
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import Mock, patch
import uuid

SOURCE = Path(__file__).resolve().parent
KEYS = {'app': 'app/APP-901', 'corelib': 'corelib/LIB-902'}


def uid():
    return str(uuid.uuid4())


class Resume(unittest.TestCase):
    def setUp(self):
        # Import-time reads must resolve inside the fixture, even before mocks load.
        # Windows sandbox temp roots can exceed MAX_PATH with two nested UUIDs.
        temp = str(Path(tempfile.gettempdir()).resolve())
        if sys.platform == 'win32' and temp[1:3] == ':\\':
            temp = '\\\\?\\' + temp
        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=temp))).resolve()
        tools = base/'fixture/builder/tools/paperclip'
        tools.mkdir(parents=True)
        modules = ('continuous', 'manage', 'order', 'seed', 'codex_link','boot','workspaces')
        self.enterContext(patch.dict(sys.modules, board=ModuleType('board')))
        for name in modules:
            sys.modules.pop(name, None)
            shutil.copyfile(SOURCE/(name+'.py'), tools/(name+'.py'))
        self.enterContext(patch.object(sys, 'path', [str(tools), *sys.path]))
        blocked = Mock(side_effect=AssertionError('unexpected external operation'))
        self.enterContext(patch('subprocess.Popen', blocked))
        self.enterContext(patch('http.client.HTTPConnection', blocked))
        self.addCleanup(blocked.assert_not_called)

        host = importlib.import_module('manage')
        self.assertTrue(host.CONTROL.is_relative_to(base))
        self.assertEqual(host.ROOT, base/'fixture')
        host.start = blocked
        self.board = {}
        self.writes = []
        self.runs = {}
        host.api = self.api
        host.check = Mock(return_value={'admission': 'open'})
        control = host.CONTROL
        (control/'continuous').mkdir(parents=True)
        self.cid = uid()
        self.prefix = '/companies/'+self.cid
        self.stops = dict(emergencyStopped=False, admissionBlocked=False, companyStatus='active')
        self.board[self.prefix+'/stop-status'] = self.stops
        team = {name: dict(id=uid()) for name in ('程序负责人', '内容负责人', '独验甲', '独验乙')}
        extra = dict(id=uid(), companyId=self.cid, name='独验丙', adapter='process')
        links = {}
        cards = {}
        projects = {}
        for i, (lane, key) in enumerate(KEYS.items(), 901):
            (host.ROOT/lane).mkdir()
            links[key] = 'KAN-'+str(i)
            projects[lane] = uid()
            cards[key] = dict(key=key, project=lane, revision=1, state='open', kind='order',
                              title='synthetic', owner='程序' if lane == 'app' else '内容',
                              priority='P1', now='test', target='test', first='test',
                              checks=['sample'], depends=[], refs=[], docs=[])
        for filename, data in [('team', team), ('extra-reviewer', extra),
                               ('company', dict(id=self.cid, issuePrefix='KAN')),
                               ('baseline', dict(cards=cards)),
                               ('register', dict(issues=links, projects=projects))]:
            (control/(filename+'.json')).write_text(json.dumps(data), encoding='utf-8')

        self.f = importlib.import_module('continuous')
        f = self.f
        f.launch = blocked
        f.put(f.FLOW/'enabled.json', dict(company=self.cid,scope=list(f.LANES)))
        self.boot=importlib.import_module('boot')
        self.host=host
        for pid in projects.values():
            self.board['/projects/'+pid]=dict(id=pid,companyId=self.cid,status='backlog')
        f.START = {lane: [] for lane in KEYS}  # synthetic queue only
        for agent in f.TEAM.values():
            aid = agent['id']
            self.board['/agents/'+aid] = dict(id=aid, status='idle', companyId=self.cid,
                lifecycleState='ready', runtimeConfig=dict(heartbeat=dict(wakeOnDemand=False)))
            self.runs[aid] = []
            self.board[self.prefix+'/heartbeat-runs?agentId='+aid+'&limit=100&offset=0'] = self.runs[aid]
        self.pool = []
        self.board[self.prefix+'/issues?limit=100&offset=0'] = self.pool
        self.board[self.prefix+'/issues?limit=100&offset=2'] = []
        for key, card in cards.items():
            x = dict(id=uid(), companyId=self.cid, identifier=links[key], status='todo',
                     projectId=projects[card['project']], title=key+' · '+card['title'],
                     description=f.description(card, f.BACK, links, 'KAN'), priority='high')
            self.pool.append(x)
            self.board['/issues/'+x['id']] = self.board['/issues/'+links[key]] = x
            self.board['/issues/'+x['id']+'/comments'] = []
            self.board['/issues/'+x['id']+'/tree-control/state']=dict(activePauseHold=None)
        self.unexpected = []
        self.addCleanup(self.assertEqual, self.unexpected, [])

    def api(self, path, data=None, method=None):
        if data is None and method is None and path in self.board:
            return self.board[path]
        if (path in self.board and path.endswith('/comments') and method is None
                and isinstance(data, dict) and set(data) == {'body', 'clientRequestId'}):
            self.writes.append(path)
            self.board[path].append(data)
            return data
        self.unexpected.append(path)
        raise AssertionError(path)

    def job(self, state='sent', lane='app'):
        f = self.f
        j = f.new(KEYS[lane])
        self.board['/issues/'+j['id']].update(status='in_progress', assigneeAgentId=j['uid'])
        if state in ('review_sent', 'reviewing'):
            j.update(review=uid(), grant=uid(), run=uid(), qa='独验甲', qid='KAN-999')
        f.save(j, state)
        return j

    def receive(self, j, status='queued'):
        review = j['state'] in ('review_sent', 'reviewing') or j.get('interrupted') == 'review_sent'
        aid = self.f.TEAM[j['qa']]['id'] if review else j['uid']
        stage = j['review'] if review else j['stage']
        run = dict(id=uid(), agentId=aid, companyId=self.cid, status=status, exitCode=0,
                   issueId=stage if review else None, contextSnapshot={'wakeReason': 'km-stage-'+stage})
        self.runs[aid].append(run)
        self.board['/heartbeat-runs/'+run['id']] = run
        return run

    def reload_job(self, j):
        return self.f.jobs()[j['key']]

    def test_lost_ack_both_lanes_escalate_then_adopt_late_original(self):
        f = self.f
        a = self.job()
        b = self.job('review_sent', 'corelib')
        # Advance the retry clock only, always reading fresh state from the journal.
        with patch.object(f, 'time') as clock:
            for n, now in enumerate((100, 116, 147), 1):
                clock.time.return_value = now
                f.tick()
                for j in (a, b):
                    row = self.reload_job(j)
                    self.assertEqual(row['errors'], n)
                    self.assertEqual(row['state'], j['state'] if n < 3 else 'escalated')
                if n == 1:
                    self.assertEqual(f.lane_tick('app'), 'reconciling')
            first, second = self.receive(a), self.receive(b)
            clock.time.return_value = 448
            for _ in range(2):
                out = f.tick()['lanes']
                self.assertEqual(out, {'app': 'KAN-901 author', 'corelib': 'KAN-902 reviewing'})
                self.assertEqual(self.reload_job(a)['run'], first['id'])
                self.assertEqual(self.reload_job(b)['reviewRun'], second['id'])
        self.assertEqual(self.writes, [])

    def test_ambiguous_or_misbound_run_never_attached(self):
        for lane, state in [('app', 'sent'), ('corelib', 'review_sent')]:
            j = self.job(state, lane)
            r = self.receive(j)
            rows = self.runs[r['agentId']]
            rows.append(dict(r, id=uid()))
            with self.assertRaisesRegex(ValueError, 'no unique'):
                self.f.advance(j)
            rows.pop()
            self.board['/heartbeat-runs/'+r['id']] = dict(r, issueId=uid())
            with self.assertRaisesRegex(ValueError, 'unbound'):
                self.f.advance(j)
            self.assertEqual(self.reload_job(j)['state'], state)
        self.assertEqual(self.writes, [])

    def test_one_unknown_dispatch_does_not_block_other_lane(self):
        a = self.job()
        # Stop exactly at the other lane's author boundary, after real choose/new.
        with patch.object(self.f, 'author') as author:
            out = self.f.tick()['lanes']
            author.assert_called_once()
            self.assertEqual(author.call_args.args[0]['key'], KEYS['corelib'])
            self.assertEqual(out['corelib'], 'KAN-902 prepare')
        self.assertEqual(self.reload_job(a)['state'], 'sent')
        self.assertEqual(self.reload_job(a)['errors'], 1)
        self.assertEqual(self.f.jobs()[KEYS['corelib']]['state'], 'prepare')

    def test_stop_gates_precede_reconciliation(self):
        f = self.f
        a = self.job()
        self.receive(a)
        f.put(f.FLOW/'enabled.json', dict(company=self.cid,scope=list(f.LANES)))
        self.assertTrue(f.enabled())
        self.stops['emergencyStopped'] = True
        with self.assertRaisesRegex(ValueError, 'company stopped'):
            f.tick()
        self.stops['emergencyStopped'] = False
        f.put(f.FLOW/'STOP', {})
        self.assertFalse(f.enabled())
        with self.assertRaisesRegex(ValueError, 'continuous stopped'):
            f.tick()
        f.worker()
        f.guard()
        self.assertEqual(self.reload_job(a), a)
        self.assertEqual(self.writes, [])

    def review(self, verdict='PASS', version=1):
        f = self.f
        j = self.job('reviewing')
        x = self.board['/issues/'+j['id']]
        x.update(status='in_review', updatedAt='before')
        run = self.receive(j, 'succeeded')
        candidate = f.ROOT/j['lane']/'fixture.txt'
        candidate.write_bytes(b'fixture')
        digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
        f.save(j, version=version, candidate=digest, files={candidate.name: digest},
               reviewRun=run['id'], attempts=[] if version==1 else [dict(qa='独验乙',decision={'result':'HOLD'})])
        folder = f.REVIEW/j['review']/j['grant']
        folder.mkdir(parents=True)
        grant = dict(authorRun=j['run'], sourceId=j['id'], sourceUpdatedAt=x['updatedAt'],
                     reviewer=run['agentId'], author=j['uid'], candidateVersion=version, candidateSha256=digest,
                     grantId=j['grant'], revision=j['revision'], excluded=[] if version==1 else [f.TEAM['独验乙']['id']],
                     checksSha256=f.link.digest('sample'))
        f.put(folder.parent/'release.json', grant)
        f.put(folder/'binding.json', dict(grant=grant, ids=[self.cid, run['agentId'], run['id'], j['review']]))
        f.put(folder/'preflight.json', dict(answer='NNNNNN'))
        f.put(folder/'exit.json', dict(code=0))
        thread = uid()
        decision = dict(result=verdict, reason='Synthetic check')
        f.put(folder/'start.json', dict(thread=thread))
        f.put(folder/'reply.json', dict(thread=thread, answer=json.dumps(decision)))
        rec = dict(decision, scope='increment-only', issue=j['qid'], candidateSha256=digest,
                   grant=j['grant'], thread=thread, checksSha256=grant['checksSha256'],
                   sha256=hashlib.sha256((folder/'reply.json').read_bytes()).hexdigest())
        f.put(folder/'pending.json', rec)
        path = '/issues/'+j['review']
        self.board[path] = dict(status='done', companyId=self.cid, identifier=j['qid'])
        self.board[path+'/comments'] = [dict(id=uid(), authorAgentId=run['agentId'], createdByRunId=run['id'],
            companyId=self.cid, issueId=j['review'], body='Technical receipt '+json.dumps(rec))]
        return j, folder

    def test_incomplete_preflight_or_missing_receipt_cannot_promote(self):
        f = self.f
        j, folder = self.review()
        (folder/'preflight.json').unlink()
        with self.assertRaises(FileNotFoundError):
            f.advance(j)
        f.put(folder/'preflight.json', {'answer': 'HOLD'})
        with self.assertRaisesRegex(ValueError, 'review evidence'):
            f.advance(j)
        f.put(folder/'preflight.json', {'answer': 'NNNNNN'})
        receipts = self.board['/issues/'+j['review']+'/comments']
        original = receipts.pop()
        with self.assertRaisesRegex(ValueError, 'ambiguous receipt'):
            f.advance(j)
        receipts.append(dict(original, createdByRunId=uid()))
        with self.assertRaisesRegex(ValueError, 'receipt mismatch'):
            f.advance(j)
        self.assertFalse((folder/'delivered.json').exists())
        self.assertEqual(self.reload_job(j)['state'], 'reviewing')
        self.assertEqual(self.writes, [])

    def test_replay_after_receipt_then_after_comment_no_duplicate(self):
        f = self.f
        j, folder = self.review()
        # Simulate process death at each durable boundary before the journal commit.
        for state in ('reviewing', 'decision'):
            with patch.object(f, 'save', side_effect=InterruptedError), self.assertRaises(InterruptedError):
                f.advance(j)
            self.assertEqual(self.reload_job(j)['state'], state)
            self.assertEqual(f.read(folder/'delivered.json'), f.read(folder/'pending.json'))
            if state == 'decision':
                self.board['/issues/'+j['id']]['updatedAt'] = 'after-comment'
            j = self.reload_job(j)
            f.advance(j)
            j = self.reload_job(j)
        self.assertEqual(j['state'], 'verified')
        self.assertEqual(self.writes, ['/issues/'+j['id']+'/comments'])
        self.assertEqual(f.lane_tick('app'), 'idle')
        self.assertEqual(len(self.writes), 1)

    def test_decision_rechecks_native_receipt(self):
        j, _ = self.review()
        self.f.advance(j)
        self.board['/issues/'+j['review']+'/comments'].clear()
        with self.assertRaisesRegex(ValueError, 'ambiguous receipt'):
            self.f.advance(self.reload_job(j))
        self.assertEqual(self.reload_job(j)['state'], 'decision')
        self.assertEqual(self.writes, [])

    def test_decision_rejects_later_changes_to_reviewed_bytes(self):
        j, _ = self.review()
        self.f.advance(j)
        (self.f.ROOT/j['lane']/'fixture.txt').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'candidate changed'):
            self.f.advance(self.reload_job(j))
        self.assertEqual(self.reload_job(j)['state'], 'decision')
        self.assertEqual(self.writes, [])

    def test_return_preserves_evidence_and_prepares_distinct_revision(self):
        j, folder = self.review('RETURN')
        stage = j['stage']
        self.f.advance(j)
        self.f.advance(self.reload_job(j))
        repair = self.reload_job(j)
        self.assertEqual((repair['state'], repair['version']), ('prepare', 2))
        self.assertNotEqual(repair['stage'], stage)
        self.assertFalse({'reviewRun', 'run', 'qa', 'grant', 'decision'}.intersection(repair))
        self.assertEqual(repair['attempts'][0]['reviewRun'], j['reviewRun'])
        self.assertEqual(repair['attempts'][0]['decision']['result'], 'RETURN')
        self.assertEqual(repair['repair'], self.f.read(folder/'delivered.json')['reason'])

    def test_second_return_without_extension_evidence_stays_held(self):
        j, _ = self.review('RETURN', version=2)
        self.assertEqual(self.f.lane_tick('app'), 'KAN-901 held')
        self.assertEqual(self.f.lane_tick('app'), 'idle')
        self.assertEqual(self.reload_job(j)['reason'], 'second RETURN')
        self.assertEqual(len(self.writes), 1)



    def live(self):
        db=self.host.HOME/'home/instances/kanamemory/db'
        db.mkdir(parents=True)
        (db/'PG_VERSION').write_bytes(b'16')
        meta=dict(scheduler=False,host='127.0.0.1',port=3100,admission='open',pid=5,started='2026-01-01')
        self.f.put(self.host.LIVE,meta)
        self.host.check.return_value=meta
        self.enterContext(patch.object(self.boot,'owner'))
        self.enterContext(patch.object(self.boot,'runtime'))
        return meta

    def test_login_does_not_clear_any_stop(self):
        meta=self.live()
        f=self.f
        for path in [self.host.HOST_STOP,self.host.CONTROL/'action-5', f.FLOW/'STOP']:
            path.write_bytes(b'stop')
            self.assertEqual(self.boot.run(self.cid),'stopped')
            self.assertEqual(path.read_bytes(),b'stop')
            path.unlink()
        for key,val in [('emergencyStopped',True),('admissionBlocked',True),('companyStatus','paused')]:
            with patch.dict(self.stops,{key:val}):
                self.assertEqual(self.boot.run(self.cid),'company_stopped')
        f.put(self.host.LIVE,dict(meta,admission='closed'))
        self.assertEqual(self.boot.run(self.cid),'admin_only')
        self.host.LIVE.unlink()
        self.assertEqual(self.boot.run(self.cid),'no_previous_host')

    def test_login_scope_and_missing_cluster_do_not_seed(self):
        self.live()
        with self.assertRaises(ValueError):
            self.boot.run(uid())
        (self.host.HOME/'home/instances/kanamemory/db/PG_VERSION').unlink()
        with self.assertRaisesRegex(ValueError,'cluster'):
            self.boot.run(self.cid)
        self.f.put(self.f.FLOW/'enabled.json',dict(company=self.cid,scope=['app']))
        with self.assertRaisesRegex(ValueError,'scope'):
            self.boot.run(self.cid)

    def test_cold_start_one_guard_one_worker_and_duplicate_logon(self):
        meta=self.live()
        self.host.check.side_effect=[ConnectionRefusedError(),meta,meta]
        self.host.start=Mock(return_value=meta)
        def guard(mode):
            self.enterContext(self.f.one('guard'))
            self.enterContext(self.f.one('worker'))
        self.f.launch=Mock(side_effect=guard)
        self.assertEqual(self.boot.run(self.cid),'supervised')
        self.assertEqual(self.boot.run(self.cid),'already_running')
        self.host.start.assert_called_once_with(development=True,automatic=True)
        self.f.launch.assert_called_once_with('guard')
        self.assertEqual(self.writes,[])

    def test_pause_while_starting(self):
        meta=self.live()
        self.host.check.side_effect=ConnectionRefusedError()
        def start(**kw):
            self.f.put(self.f.FLOW/'STOP',{})
            return meta
        self.host.start=start
        with self.assertRaisesRegex(ValueError,'continuous stopped'):
            self.boot.run(self.cid)
        self.assertTrue((self.f.FLOW/'STOP').exists())

    def test_worker_survives_without_second_launch(self):
        self.live()
        with self.f.one('guard'),self.f.one('worker'):
            self.assertEqual(self.boot.run(self.cid),'already_running')
        with self.f.one('launch'),self.assertRaises(OSError):
            self.boot.run(self.cid)

    def test_scoped_stop(self):
        f=self.f
        self.live()
        self.board['/projects/'+f.REGISTER['projects']['app']]['pausedAt']='now'
        k='/issues/'+self.pool[1]['id']+'/tree-control/state'
        self.board[k]['activePauseHold']={'pause':True}
        self.assertEqual(f.tick()['lanes'],dict(app='project paused',corelib='idle'))
        self.assertEqual(f.jobs(),{})
        self.board[k]['activePauseHold']=None
        with patch.object(f,'author') as author:
            self.assertEqual(f.tick()['lanes']['corelib'],'KAN-902 prepare')
            author.assert_called_once()

    def test_no_decision_replay_if_preflight_changed(self):
        j,folder=self.review()
        self.f.advance(j)
        self.f.put(folder/'preflight.json',dict(answer='HOLD'))
        with self.assertRaisesRegex(ValueError,'review evidence'):
            self.f.advance(self.reload_job(j))
        self.assertEqual(self.writes,[])


    def test_old_os_confirmed_empty_stage_isolated_no_replay(self):
        f=self.f
        meta=self.live()
        j=self.job()
        j['sent']=10
        f.put(self.host.LIVE,dict(meta,recovery={j['number']:'no_wake'}))
        role=f.role(j['name'])
        self.board[role]['runtimeConfig']['heartbeat']['wakeOnDemand']=True
        self.board[role+'/instructions-bundle/file?path=AGENTS.md']={'content':j['stage']+j['key']}
        with patch.object(f,'standby') as park:
            self.assertTrue(f.safely_free(j))
            park.assert_called_once()
            self.receive(j)
            self.assertFalse(f.safely_free(j))
            park.assert_called_once()

    def test_independent_hold_kept_when_clearing_empty_slot(self):
        f=self.f
        j,folder=self.review('HOLD')
        f.save(j,'held',interrupted='reviewing')
        rid=j['reviewRun']
        self.board['/heartbeat-runs/'+rid].update(status='failed',errorCode='adapter_failed',exitCode=1)
        role=f.role(j['qa'])
        agent=self.board[role]
        agent.update(status='error',adapterType='process',role='qa')
        agent['runtimeConfig']['heartbeat'].update(enabled=False,maxConcurrentRuns=1)
        (folder/'pending.json').unlink()
        f.put(folder/'preflight.json',dict(answer='NNNNNN',thread=f.read(folder/'start.json')['thread'],id=uid()))
        f.put(folder/'reply.json',dict(f.read(folder/'reply.json'),id=uid()))
        def api(path,data=None,method=None):
            if path==role+'/clear-error' and data=={}:
                self.writes.append(path)
                agent['status']='idle'
                return agent
            return self.api(path,data,method)
        with patch.object(f,'api',api):
            with patch.dict(agent,status='paused'):
                with self.assertRaises(ValueError):
                    f.release_held_reviewer(f,j['qa'])
            with patch.dict(agent,pausedAt='now'):
                with self.assertRaises(ValueError):
                    f.release_held_reviewer(f,j['qa'])
            self.assertEqual(f.release_held_reviewer(f,j['qa']),j['number'])
            with self.assertRaises(ValueError):
                f.release_held_reviewer(f,j['qa'])
            self.assertEqual(self.writes,[role+'/clear-error'])
        self.assertEqual(self.reload_job(j),j)

if __name__ == '__main__':
    unittest.main()
