// Administrative launch stays closed. Development requires a deliberate local start.
import {randomBytes} from 'node:crypto';
const restore=process.argv.length===4 && process.argv[3]==='--restore';
const development=(restore||process.argv.length===3) && process.argv[2]==='--development';
const profile=process.env.USERPROFILE;
import fs from 'node:fs';
import {spawnSync} from 'node:child_process';
import net from 'node:net';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
const root = fs.realpathSync('.');
const at = (...n) => path.join(root, ...n);
const mod = name => import(pathToFileURL(at('node_modules', '@paperclipai', name)));
if (path.basename(root)!=='paperclip' || path.basename(path.dirname(root))!=='KanaMemory'
    || Number(process.versions.node.split('.')[0])<24) throw Error('Check directory and Node 24');
for (const k of Object.keys(process.env)) {
  if (!/^(SystemRoot|WINDIR|ComSpec|PathExt|Path|SystemDrive|USERNAME|PROCESSOR_ARCHITECTURE|NUMBER_OF_PROCESSORS|ProgramFiles|ProgramData|OS)$/i.test(k)) delete process.env[k];
}
for (const dir of ['home','tmp','control','backups']) {
  fs.mkdirSync(at(dir),{recursive:true});
  if (fs.realpathSync(at(dir))!==at(dir)) throw Error('Redirected service directory');
}
Object.assign(process.env, {
  HOME:at('home'),USERPROFILE:at('home'),APPDATA:at('home'),LOCALAPPDATA:at('home'),TEMP:at('tmp'),TMP:at('tmp'),
  PAPERCLIP_CONFIG:at('home','config.json'),PAPERCLIP_HOME:at('home'),PAPERCLIP_INSTANCE_ID:'kanamemory',
  HOST:'127.0.0.1',PORT:'3100',PAPERCLIP_DEPLOYMENT_MODE:'local_trusted',SERVE_UI:'true',
  PAPERCLIP_MIGRATION_AUTO_APPLY:'true',PAPERCLIP_DISABLE_CWD_ENV_FILE:'true',PAPERCLIP_TELEMETRY_DISABLED:'1',
  PAPERCLIP_ANNOUNCEMENTS_ENABLED:'false',DO_NOT_TRACK:'1',NODE_ENV:'production',PAPERCLIP_LOG_LEVEL:'warn',
  PAPERCLIP_OPEN_ON_LISTEN:'false',PAPERCLIP_RUNNER_NETWORK_ACCESS:'disabled',PAPERCLIP_CODEX_AUTH_CACHE:'false',
  HEARTBEAT_SCHEDULER_ENABLED:'false',PAPERCLIP_DB_BACKUP_ENABLED:'false'
});
if (development) {
  if (!profile || !path.isAbsolute(profile) || !fs.existsSync(at('control','company.json')) ||
      !fs.existsSync(at('control','team.json'))) throw Error('Missing local development prerequisites');
  // Use the signed-in local Codex client. Paperclip creates isolated, per-agent homes.
  process.env.CODEX_HOME=path.join(profile,'.codex');
  process.env.PAPERCLIP_CODEX_HOME_STRATEGY='managed';
  process.env.PAPERCLIP_AGENT_JWT_SECRET=randomBytes(48).toString('hex');
  process.env.PAPERCLIP_AGENT_JWT_TTL_SECONDS='600';
}
// This server accepts only local traffic. No timer or external integrations.
const connect=net.Socket.prototype.connect;
net.Socket.prototype.connect=function(...args) {
  const o=Array.isArray(args[0])?args[0][0]:args[0];
  const name=typeof o==='object'?o.host:args[1];
  if (typeof o==='string'||o.path||!['localhost','127.0.0.1','::1'].includes(name||'localhost'))
    throw Error('Local administrative instance only');
  return connect.apply(this,args);
};
// The bundled Windows wrapper stops postgres via taskkill. On existing clusters
// let pg_ctl own the database instead and let Paperclip verify the server's data directory.
const db=at('home','instances','kanamemory','db');
const pidFile=path.join(db,'postmaster.pid');
const pgCtl=at('node_modules','@embedded-postgres','windows-x64','native','bin','pg_ctl.exe');
const initialized=fs.existsSync(path.join(db,'PG_VERSION'));
if (fs.existsSync(at('control','company.json'))&&!initialized) throw Error('Missing registered database');
function pg(...args) {
  return spawnSync(pgCtl,['-D',db,...args],{windowsHide:true,stdio:'ignore',timeout:90000}).status;
}
function dbIdentity(){
  const [pid,dir,,port]=fs.readFileSync(pidFile,'utf8').split(/\r?\n/);
  if (!/^\d+$/.test(pid)||path.resolve(dir)!==db||port!=='54329') throw Error('Unexpected database identity');
  return pid;
}
let managedPid;
if(initialized){
  if (fs.realpathSync(db)!==db) throw Error('Redirected database');
  const status=pg('status');
  if(status===3){
    if (pg('-l',at('postgres.log'),'-o','-h 127.0.0.1 -p 54329','-w','start')!==0) throw Error('Database not ready');
  } else if (status!==0) throw Error('Database status unknown');
  managedPid=dbIdentity();
}
const gate=await mod('server/dist/services/heartbeat/run-admission.js');
if (!development) gate.closeProcessRunAdmission();
const {startServer}=await mod('server/dist/index.js');
const service=await startServer();
const addr=service.server.address();
if (addr?.address!=='127.0.0.1'||addr?.port!==3100||gate.isProcessRunAdmissionClosed()===development) {
  await service.shutdown(); throw Error('Unexpected listener or run policy');
}
const live=at('control','online.json');
const meta={pid:process.pid,port:addr.port,host:addr.address,admission:development?'open':'closed',scheduler:false,started:new Date().toISOString()};
let busy=false;
const events=fs.watch(at('control'),async()=>{
  if (busy) return;
  busy=true;
  try {
    const cmd=at('control','action-'+process.pid);
    if (!fs.existsSync(cmd)) return;
    const act=fs.readFileSync(cmd,'ascii').trim();
    if (!['stop','backup'].includes(act)) return;
    fs.unlinkSync(cmd);
    if (act==='stop') {
      events.close();
      await service.shutdown();
      if (managedPid && (dbIdentity()!==managedPid || pg('-m','fast','-w','stop')!==0)) throw Error('Database shutdown unconfirmed');
      fs.unlinkSync(live);
      process.exit(0);
    }
    const {runDatabaseBackup}=await mod('db/dist/index.js');
    const b=await runDatabaseBackup({connectionString:service.databaseUrl,backupDir:at('backups'),backupEngine:'javascript',
      retention:{dailyDays:14,weeklyWeeks:4,monthlyMonths:3}});
    fs.writeFileSync(at('control','backup.json'),JSON.stringify({at:new Date().toISOString(),file:path.basename(b.backupFile),size:b.sizeBytes}));
  } catch(err) {console.error('Control action failed',err.name,err.code);}
  finally {busy=false;}
});
// Reconcile only a documented previous OS boot, before handing control to the worker.
if (development && restore) {
  const {coldStart}=await import('./cold_start.mjs');
  try {
    meta.recovery=await coldStart({at,mod,service});
  } catch (e) { meta.recovery={attention:e.name}; }
}
const tmp=live+'.'+process.pid+'.tmp';
fs.writeFileSync(tmp,JSON.stringify(meta),{flush:true});
fs.renameSync(tmp,live);
