// No sockets, no database, no real providers. Exercise the same gates as the host.
import test from 'node:test';
import assert from 'node:assert/strict';
import {randomUUID as uuid} from 'node:crypto';
import {inspectJob} from './cold_start.mjs';
function fixture(qa=false,queued=false){
  const company=uuid(), uid=uuid(),pid=uuid(),main=uuid(),review=uuid(),name='程序负责人';
  const j={key:'app/TEST',number:'KAN-901',lane:'app',revision:1,id:main,stage:uuid(),name,uid,
    version:1,run:uuid(),state:qa?'reviewing':'author',qa:'独验甲',review,grant:uuid(),candidate:'sha'};
  if(qa)j.reviewRun=uuid();
  const team={[name]:{id:uid},'独验甲':{id:uuid()}};
  const agent=qa?team['独验甲'].id:uid,stage=qa?review:j.stage;
  const r={id:qa?j.reviewRun:j.run,agentId:agent,companyId:company,
    createdAt:new Date(100),startedAt:queued?null:new Date(101),scopeKind:qa?'issue':'company',
    runtimeMode:'legacy',controllerBootId:queued?null:uuid(),issueId:qa?review:null,status:queued?'queued':'running',
    invocationSource:'on_demand',contextSnapshot:{wakeReason:'km-stage-'+stage,...(qa?{issueId:review}:{})}};
  const user={id:agent,companyId:company,adapterType:qa?'process':'codex_local',status:queued?'idle':'running',
    runtimeConfig:{heartbeat:{enabled:false,wakeOnDemand:true,maxConcurrentRuns:1}}};
  const calls=[],rows=[r],ticket={id:main,companyId:company,projectId:pid,assigneeAgentId:uid,
    status:qa?'in_review':'in_progress',identifier:j.number,updatedAt:'a'};
  const project={id:pid,companyId:company,status:'backlog'},tree={activePauseHold:null};
  const grant={issueId:review,grantId:j.grant,sourceId:main,author:uid,authorRun:j.run,reviewer:agent,candidateVersion:1,
    companyId:company,candidateSha256:j.candidate,approved:true,excluded:[],sourceUpdatedAt:'a',
    stopCheckedAt:Date.now()/1000-5,expires:Date.now()/1000+90};
  const ctx={company,team,register:{projects:{app:pid},issues:{[j.key]:j.number}},
    baseline:{cards:{[j.key]:{project:'app',revision:1,state:'open'}}},before:10000,
    get:async p=>{
      if(p.includes('/heartbeat-runs?'))return rows;
      if(p.endsWith('tree-control/state'))return tree;
      if(p==='/issues/'+main)return ticket;
      if(p.startsWith('/projects/'))return project;
      if(p==='/agents/'+agent)return user;
      if(p.includes('instructions-bundle'))return {content:'## 活动阶段 '+j.key+' '+j.stage};
      if(p==='/issues/'+review)return {...ticket,id:review,status:'todo',assigneeAgentId:agent,
          title:'REVIEW · '+j.number+' · '+j.grant};
      throw Error('unexpected request');
    },permitted:()=>true,unchanged:()=>true,exclusive:()=>true,exists:()=>false,read:()=>grant,
    hb:{getRun:async id=>{assert.equal(id,r.id);return r;},
      cancelRun:async(id,reason,opts)=>{
        assert.equal(opts.expectedStatus,r.status);assert.equal(opts.suppressImmediateRecovery,true);
        assert.equal(opts.errorCode,'km_previous_boot');calls.push(['settle',id]);r.status='cancelled';return r;},
      resumeQueuedRunsForAgent:async(c,a)=>{
        assert.equal(c,company);assert.equal(a,agent);calls.push(['resume',r.id]);r.status='running';r.startedAt=new Date();return [r];}}};
  return {j,ctx,r,user,project,ticket,tree,grant,calls,rows,go:()=>inspectJob(j,ctx)};
}
for(const qa of [false,true])for(const queued of [false,true]){
  test((qa?'reviewer':'author')+(queued?' cold queue':' previous OS running'),async()=>{
    const f=fixture(qa,queued);
    assert.equal(await f.go(),queued?'original_queue':'interrupted_retained');
    if(queued)await assert.rejects(f.go());else assert.equal(await f.go(),'read_original');
    assert.deepEqual(f.calls,[[queued?'resume':'settle',f.r.id]]);
  });
}
for(const [label,change] of Object.entries({
  sameBoot:f=>f.r.startedAt=new Date(),wrongCompany:f=>f.r.companyId=uuid(),moved:f=>f.j.run=uuid(),
  stop:f=>f.ctx.permitted=()=>false,project:f=>f.project.pausedAt='now',role:f=>f.user.status='paused',
  tree:f=>f.tree.activePauseHold={},newOwner:f=>f.ticket.assigneeAgentId=uuid(),
  retry:f=>f.r.retryOfRunId=uuid(),cancel:f=>f.r.resultJson={cancelledByActorType:'user'},
  journalChanged:f=>f.ctx.unchanged=()=>false,delayedWake:f=>f.ctx.exclusive=()=>false,
  competing:f=>f.rows.push({...f.r,id:uuid()}),pid:f=>f.r.processStartedAt=new Date(),
  priorProvider:f=>f.r.runtimeMode='native',partial:f=>f.r.startedAt=null,
})){
  test('stand down on '+label,async()=>{
    const f=fixture();change(f);
    try{assert.equal(await f.go(),'no_receipt');}catch(e){assert.equal(e.message,'unconfirmed');}
    assert.deepEqual(f.calls,[]);
  });
}
test('expired review grant does not dispatch',async()=>{
  const f=fixture(true,true);f.grant.expires=0;
  assert.equal(await f.go(),'interrupted_retained');
  assert.deepEqual(f.calls,[['settle',f.r.id]]);
});
test('already consumed review retained',async()=>{
  const f=fixture(true,true);f.ctx.exists=()=>true;await assert.rejects(f.go());assert.deepEqual(f.calls,[]);
});
test('lost invocation acknowledgement uses old id',async()=>{
  const f=fixture();delete f.j.run;f.j.state='sent';
  assert.equal(await f.go(),'interrupted_retained');assert.deepEqual(f.calls,[['settle',f.r.id]]);
});
test('no receipt and later completion never reinvoke',async()=>{
  const f=fixture();f.rows.length=0;assert.equal(await f.go(),'no_receipt');
  f.r.status='succeeded';f.rows.push(f.r);assert.equal(await f.go(),'read_original');
  assert.deepEqual(f.calls,[]);
});
