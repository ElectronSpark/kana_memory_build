// Scoped cold-start repair for the pinned local Paperclip server. This runs in
// the new host before publishing online.json. It never invokes a new run.
import fs from 'node:fs';
import os from 'node:os';
import {createHash} from 'node:crypto';
const roles={app:'程序负责人',corelib:'内容负责人'};
const check=value=>{if(!value) throw Error('unconfirmed');};
const uuid=x=>typeof x==='string' && /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(x);
const pending=r=>['running','queued','scheduled_retry'].includes(r.status);
const digest=data=>createHash('sha256').update(data).digest('hex');

async function localGet(path) {
  const resp=await fetch('http://127.0.0.1:3100/api'+path,
    {redirect:'error',signal:AbortSignal.timeout(10000)});
  check(resp.ok);
  return resp.json();
}

// Read-only check beyond the paginated API. Do not allow implicit queue
// promotion on settlement. Never update Paperclip tables directly.
export async function onlyWake(sql,r,stage) {
  if (!uuid(r.wakeupRequestId)) return false;
  const [row]=await sql`
    select exists (
      select 1 from agent_wakeup_requests w
      where w.id=${r.wakeupRequestId} and w.run_id=${r.id} and w.agent_id=${r.agentId}
        and w.company_id=${r.companyId} and w.source='on_demand'
        and w.reason=${'km-stage-'+stage} and w.coalesced_count=0
        and coalesce(w.payload->>'issueId',w.payload->>'kmStageId')=${stage}
    ) and not exists (
      select 1 from agent_wakeup_requests w
      where w.company_id=${r.companyId} and w.id<>${r.wakeupRequestId}
        and (w.agent_id=${r.agentId} or w.payload->>'issueId'=${stage} or w.payload->>'taskId'=${stage})
        and w.status in ('queued','pending','running','deferred_issue_execution','claimed','scheduled_retry')
    ) and not exists (
      select 1 from heartbeat_runs h where h.agent_id=${r.agentId} and h.id<>${r.id}
        and h.status in ('queued','running','scheduled_retry')
    ) and not exists (
      select 1 from issues i where (i.execution_run_id=${r.id} or i.checkout_run_id=${r.id})
        and i.id is distinct from ${r.issueId??null}::uuid
    ) as ok`;
  return row?.ok===true;
}

async function emptyStage(sql,c,a,stage) {
  const [row]=await sql`
    select not exists (select 1 from agent_wakeup_requests where company_id=${c}
      and agent_id=${a} and (reason=${'km-stage-'+stage} or idempotency_key=${'km-stage-'+stage}
      or status in ('queued','pending','running','deferred_issue_execution','claimed','scheduled_retry')))
      and not exists (select 1 from heartbeat_runs where agent_id=${a}
      and (context_snapshot->>'wakeReason'=${'km-stage-'+stage}
         or status in ('running','queued','scheduled_retry'))) as ok`;
  return row?.ok===true;
}

export async function inspectJob(j,ctx) {
  const {company,team,register,baseline,before,get,permitted,hb,read,unchanged,exists}=ctx;
  const phase=j.state==='escalated'?j.interrupted:j.state;
  const qa=phase==='reviewing'||phase==='review_sent';
  const who=team[qa?j.qa:j.name], uid=who.id;
  const stage=qa?j.review:j.stage, rid=qa?j.reviewRun:j.run;
  const card=baseline.cards[j.key], pid=register.projects[j.lane];
  check(uuid(company)&&uuid(uid)&&uuid(stage)&&uuid(j.id)&&uuid(pid)&&
    j.name===roles[j.lane]&&j.uid===team[j.name].id&&register.issues[j.key]===j.number&&
    card.project===j.lane&&card.revision===j.revision&&card.state==='open'&&
    Number.isInteger(j.version)&&j.version>=1&&j.version<=3&&
    (!qa||(['独验甲','独验乙','独验丙'].includes(j.qa)&&uid!==j.uid&&uuid(j.grant))));
  const same=r=>r.agentId===uid && r.companyId===company &&
    r.contextSnapshot?.wakeReason==='km-stage-'+stage && (qa?r.issueId===stage:!r.issueId);
  const endpoint='/companies/'+company+'/heartbeat-runs?agentId='+uid+'&limit=100&offset=0';
  const matches=(await get(endpoint)).filter(same);
  if (!matches.length) {
    if (rid || !['sent','review_sent'].includes(phase) || !ctx.empty) return 'no_receipt';
    if (qa && exists('reviews',stage,j.grant)) return 'no_receipt';
    return await ctx.empty(company,uid,stage) && await permitted() && unchanged()?'no_wake':'no_receipt';
  }
  check(matches.length===1 && uuid(matches[0].id) &&
    (rid?matches[0].id===rid:['sent','review_sent'].includes(phase)));
  const id=matches[0].id;
  if (!pending(matches[0])) return 'read_original';
  const r=await hb.getRun(id);
  check(r && r.id===id && same(r) && r.invocationSource==='on_demand' &&
    ['running','queued'].includes(r.status)&&r.status===matches[0].status &&
    new Date(r.createdAt).getTime()<before && r.createdAt &&
    (!r.startedAt||new Date(r.startedAt).getTime()<before)&&!r.finishedAt &&
    !r.retryOfRunId&&!r.processLossRetryCount&&!r.continuationAttempt&&!r.scheduledRetryAt &&
    r.scopeKind===(qa?'issue':'company') && (qa?
      r.contextSnapshot.issueId===stage&&(!r.contextSnapshot.taskId||r.contextSnapshot.taskId===stage):
      !r.contextSnapshot.issueId&&!r.contextSnapshot.taskId) &&
    !r.externalRunId&&!r.nativeSessionId&&!r.nativeIssueId&&
    !r.resultJson?.cancelledByActorType&&!r.resultJson?.cancellation&&!r.resultJson?.startupCancellation);
  const agent=await get('/agents/'+uid), beat=agent.runtimeConfig.heartbeat;
  check(agent.id===uid&&agent.companyId===company&&agent.adapterType===(qa?'process':'codex_local')
    && ['idle','running'].includes(agent.status)&&beat.enabled===false&&beat.wakeOnDemand===true&&beat.maxConcurrentRuns===1);
  const project=await get('/projects/'+pid);
  check(project.id===pid&&project.companyId===company&&!project.pausedAt&&!project.archivedAt&&
    !['paused','cancelled','completed'].includes(project.status));
  async function ticket(id,assigned) {
    const x=await get('/issues/'+id);
    check(x.id===id&&x.companyId===company&&x.projectId===pid&&x.assigneeAgentId===assigned&&
      !x.assigneeUserId&&!x.cancelledAt&&!x.archivedAt&&!x.hiddenAt&&!x.deletedAt&&!x.snoozedUntil&&
      !x.blockedByIssueIds?.length&&!x.scheduledRetry&&
      (await get('/issues/'+id+'/tree-control/state')).activePauseHold===null);
    return x;
  }
  const main=await ticket(j.id,j.uid);
  check(main.identifier===j.number&&!main.executionRunId&&!main.checkoutRunId&&
    (qa?main.status==='in_review':['todo','in_progress','in_review'].includes(main.status)));
  let expired=false;
  if (qa) {
    const x=await ticket(stage,uid);
    check(x.title==='REVIEW · '+j.number+' · '+j.grant&&
      (!x.executionRunId||x.executionRunId===id)&&(!x.checkoutRunId||x.checkoutRunId===id));
    const g=read('reviews',stage,'release.json');
    check(g.issueId===stage&&g.grantId===j.grant&&g.sourceId===j.id&&g.author===j.uid&&
      g.authorRun===j.run&&g.reviewer===uid&&g.candidateVersion===j.version&&g.companyId===company&&
      g.candidateSha256===j.candidate&&g.approved===true&&!g.excluded.includes(uid));
    if (r.status==='queued') {
      check(x.status==='todo'&&!exists('reviews',stage,j.grant)&&g.sourceUpdatedAt===main.updatedAt);
      expired=!(Date.now()/1000>=g.stopCheckedAt&&Date.now()/1000<g.expires&&g.expires<=g.stopCheckedAt+450);
    } else check(['todo','in_progress','in_review'].includes(x.status));
  } else if (r.status==='queued') {
    const file=await get('/agents/'+uid+'/instructions-bundle/file?path=AGENTS.md');
    check(file.content.includes('## 活动阶段')&&file.content.includes(stage)&&file.content.includes(j.key));
  }
  // Only the recorded single agent slot can be recovered. Never start a
  // replacement. A manual stop / competing wake / newer receipt wins the race.
  const active=(await get(endpoint)).filter(pending);
  check(active.length===1&&active[0].id===id&&active[0].status===r.status&&same(active[0]));
  check(await ctx.exclusive(r,stage) && await permitted() && unchanged());
  if (r.status==='queued') {
    check(!r.startedAt&&!r.processPid&&!r.processGroupId&&r.runtimeMode!=='native'&&agent.status==='idle');
    if (!expired) {
      const started=await hb.resumeQueuedRunsForAgent(company,uid);
      check(started.length===1&&started[0].id===id);
      const current=await hb.getRun(id);
      check(current.id===id&&same(current)&&current.status!=='queued');
      return 'original_queue';
    }
  } else check(r.runtimeMode==='legacy' && r.startedAt && uuid(r.controllerBootId) &&
      (!r.processStartedAt||new Date(r.processStartedAt).getTime()<before));
  // The old Windows kernel is gone. Close the *old execution* through the
  // server service, without a user-stop attribution, OS signal or re-invocation.
  // The ordinary controller will retain the incomplete stage, never pass it.
  const result=await hb.cancelRun(id,'KanaMemory: incomplete run from previous Windows boot',
    {expectedStatus:r.status,errorCode:'km_previous_boot',suppressImmediateRecovery:true});
  check(result?.id===id&&result.status==='cancelled');
  return 'interrupted_retained';
}

export async function coldStart({at,mod,service}) {
  const file=(...s)=>at('control','continuous',...s);
  const exists=(...s)=>fs.existsSync(at(...s));
  function bytes(...s) {
    const path=at(...s);
    check(fs.realpathSync(path)===path);
    return fs.readFileSync(path);
  }
  const read=(...s)=>JSON.parse(bytes(...s));
  const control=name=>read('control',name+'.json');
  const before=Date.now()-os.uptime()*1000-5000, old=control('online');
  if (!(Date.parse(old.started)<before)) return {status:'same_boot_or_unknown'};
  const company=control('company').id;
  check(old.admission==='open'&&old.scheduler===false&&old.host==='127.0.0.1'&&old.port===3100&&uuid(company));
  async function permitted(){
    const status=await localGet('/companies/'+company+'/stop-status');
    const permit=read('control','continuous','enabled.json');
    return status.companyStatus==='active'&&status.emergencyStopped===false&&status.admissionBlocked===false&&
      permit.company===company&&JSON.stringify(permit.scope)==='["app","corelib"]'&&
      !fs.existsSync(file('STOP'))&&!exists('control','HOST-STOP')&&!exists('control','action-'+old.pid);
  }
  if (!await permitted()) return {status:'stopped'};
  const team={...control('team'),'独验丙':control('extra-reviewer')};
  const register=control('register'),baseline=control('baseline'),results={};
  const jobs=fs.readdirSync(file()).filter(n=>/^KAN-[0-9]+\.json$/.test(n)).map(n=>{
    const raw=bytes('control','continuous',n),j=JSON.parse(raw);
    check(j.number+'.json'===n&&Object.hasOwn(roles,j.lane));
    return {j,unchanged:()=>digest(bytes('control','continuous',n))===digest(raw)};
  });
  let hb, db;
  for (const lane of Object.keys(roles)) {
    const rows=jobs.filter(({j})=>j.lane===lane&&!['verified','held'].includes(j.state));
    for (const {j,unchanged} of rows) {
      if(!['sent','author','review_sent','reviewing'].includes(j.state==='escalated'?j.interrupted:j.state)) continue;
      try {
        check(rows.filter(r=>r.j.state!=='escalated').length<=1);
        if (!hb) {
          const {createDb}=await mod('db/dist/index.js');
          const {heartbeatService}=await mod('server/dist/services/heartbeat.js');
          db=createDb(service.databaseUrl);
          hb=heartbeatService(db);
        }
        results[j.number]=await inspectJob(j,{company,team,register,baseline,before,get:localGet,
          permitted,hb,read,unchanged,exists,empty:(...args)=>emptyStage(db.$client,...args),exclusive:(r,stage)=>onlyWake(db.$client,r,stage)});
      } catch(e) {results[j.number]='check_'+e.name;}
    }
  }
  return results;
}
