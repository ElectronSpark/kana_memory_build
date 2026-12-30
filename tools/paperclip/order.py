"""One explicit original Paperclip development order. No timer, review or completion."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parent))
from manage import CONTROL, ROOT, api, check, read, require
from seed import description, exclusive
import codex_link
HERE = CONTROL / 'development'

def agent(name):
    return '/agents/' + roles[name]['id']

def issue(key):
    return api('/issues/' + links[key])

def write_once(path, v):
    with path.open('x', encoding='utf8') as f:
        json.dump(v, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())

def running():
    require(check()['admission'] == 'open', 'host stopped')
    status = api(c + '/stop-status')
    require(not status['emergencyStopped'] and (not status['admissionBlocked']) and (status['companyStatus'] == 'active'), 'company stopped')

def ready(a):
    for _ in range(55):
        u = api(a)
        if u['status'] == 'idle' and u.get('lifecycleState') == 'ready':
            return u
        if u['status'] == 'running':
            raise ValueError('active')
        time.sleep(1)
    raise ValueError('agent not ready')

def give(a, new):
    f = api(a + '/instructions-bundle/file?path=AGENTS.md')
    require('## 活动阶段' not in f['content'], 'pending instructions')
    base = f['content'].split('\n## 活动阶段\n', 1)[0].rstrip()
    body = {'path': 'AGENTS.md', 'content': base + '\n\n## 活动阶段\n' + new + '\n'}
    if f.get('revisionId'):
        body['baseRevisionId'] = f['revisionId']
    else:
        body['baseHash'] = f.get('contentHash') or f.get('hash') or hashlib.sha256(f['content'].encode()).hexdigest()
    api(a + '/instructions-bundle/file', body, 'PUT')
    require(api(a + '/instructions-bundle/file?path=AGENTS.md')['content'].strip() == body['content'].strip(), 'instructions differ')

def prepare(key, name, focus):
    t = cards[key]
    x = issue(key)
    number = x['identifier']
    a = agent(name)
    uid = roles[name]['id']
    require(x['companyId'] == c.split('/')[-1] and x['title'].startswith(key + ' ') and (x['identifier'] == links[key]) and (not x.get('assigneeUserId')) and (not x.get('executionRunId')) and (not x.get('checkoutRunId')) and (not x.get('blockedByIssueIds')), 'issue mismatch')
    require(x['status'] in ['backlog', 'todo'] and x.get('assigneeAgentId') in (None, uid), 'assigned')
    require(not (HERE / (number + '.reserved')).exists(), 'already reserved')
    running()
    u = ready(a)
    rt = u['runtimeConfig']['heartbeat']
    conf = u['adapterConfig']
    import workspaces
    require(not workspaces.config(t['project']), 'legacy writer disabled for linked workspace')
    require(u['adapterType'] == 'codex_local' and Path(conf['cwd']) == ROOT / t['project'], 'unexpected adapter')
    require(conf.get('dangerouslyBypassApprovalsAndSandbox') is False and '--approve-for-me' in conf['extraArgs'] and ('--ephemeral' in conf['extraArgs']), 'review role configuration')
    require(not rt['enabled'] and (not rt['wakeOnDemand']) and (rt['maxConcurrentRuns'] == 1), 'role not on standby')
    back = {key: [k for k, row in cards.items() if key in row['depends']]}
    require(x['description'] == description(t, back, links, company['issuePrefix']), 'board differs from source')
    require(not (HERE / (number + '.run')).exists(), 'run already exists')
    msg = f'Paperclip 开发阶段，限定 {number} / {key} 修订 {t['revision']}。主控已实时核对公司停令已解除，当前为本条原单的授权开发。若无本轮明确开发指令则停。本次只执行下面这一项。看板状态和评论由外层主控统一办理，本次不自行调用 Paperclip API、操作账号、派新票、发布、部署或联系旧会话。\n现状：{t['now']}\n目标：{t['target']}\n要求：{'；'.join(t['checks'])}\n本次优先实际交付：{focus}\n你是{name}，工程目录为 {ROOT / t['project']}。请马上在工作区实施，而非仅给建议。优先使用内建 spawn_agent 分给一名全新作者完成代码，并用另一名子代理独立负责配套回归用例，限定各自写入范围不交叠。你整合、审查、修复直接相关问题并运行最少的针对性回归；无需重复验证协作框架。该开发回归不作为无历史独验或正式签收。工具若不能委派，在同样范围自行落地并说明原因。保留已有未提交工作，读取当前原件后做最小改动，不重置、不清库、不提交、不推送、不修改其他仓或教材、Skill、文档、看板或版本号。不读用户资料、凭据、旧档及冻结材料，不使用 Gemini 或外部工具，不依赖外部网络。只使用独立测试数据，避免临时产物进仓。遇到写入/平台限制保留现场并给出确切限制和可应用的小修订，不绕开审批。若功能已实现，找真实遗漏并补齐覆盖，禁止制造无意义变更。\n完成时用中文简短报告原号、实改相对路径、针对性检查及未覆盖项；不得称已获独验。一次交还即结束。'
    body = codex_link.invocation(x['id'])
    claim = dict(key=key, version=t['revision'], issue=x['id'], role=name, agent=uid, command=body['reason'], scope=focus)
    write_once(HERE / (number + '.reserved'), claim)
    give(a, msg)
    running()
    link = '/issues/' + x['id']
    if x['status'] == 'backlog':
        require(x.get('assigneeAgentId') is None, 'owner changed')
        api(link, {'status': 'todo', 'expectedStatusVersion': x['statusVersion']}, 'PATCH')
    x = issue(key)
    require(x['status'] == 'todo' and (not x.get('executionRunId')), 'unexpected issue state')
    if x.get('assigneeAgentId') is None:
        api(link, {'assigneeAgentId': uid, 'deferWakeForGoal': True}, 'PATCH')
    x = issue(key)
    require(x['status'] == 'todo' and x['assigneeAgentId'] == uid and (not x.get('executionRunId')) and (ready(a)['id'] == uid), 'assignment')
    running()
    cfg = api(a + '/configuration')
    rt = ready(a)['runtimeConfig']
    require(not rt['heartbeat']['enabled'] and (not rt['heartbeat']['wakeOnDemand']), 'role changed')
    rt['heartbeat']['wakeOnDemand'] = True
    patch = {'runtimeConfig': rt}
    if cfg.get('configurationRevision'):
        patch['expectedConfigurationRevision'] = cfg['configurationRevision']
    api(a, patch, 'PATCH')
    require(ready(a)['runtimeConfig']['heartbeat']['wakeOnDemand'], 'role unavailable')
    running()
    current = issue(key)
    require(current['status'] == 'todo' and current['assigneeAgentId'] == uid and (not current.get('executionRunId')) and (not current.get('checkoutRunId')) and (current['description'] == x['description']) and (not current.get('blockedByIssueIds')), 'order changed')
    result = api(a + '/heartbeat/invoke', body)
    print(number, 'on-demand', result.get('id'), result.get('status'), flush=True)
    require(result.get('id') and result['agentId'] == uid and (not result.get('issueId')) and ((result.get('contextSnapshot') or {}).get('wakeReason') == claim['command']), 'check original')
    write_once(HERE / (number + '.run'), {**claim, 'run': result['id']})
    for _ in range(30):
        r = api('/heartbeat-runs/' + result['id'])
        if r['status'] != 'queued':
            break
        time.sleep(1)
    if r['status'] in ('running', 'succeeded') and r.get('startedAt'):
        running()
        x = issue(key)
        require(x['status'] == 'todo' and x['assigneeAgentId'] == uid and (not x.get('executionRunId')), 'claim changed')
        api(link, {'status': 'in_progress', 'expectedStatusVersion': x['statusVersion']}, 'PATCH')
    print(number, issue(key)['status'], r['status'], r['id'], flush=True)

def disable_wake(n, rec):
    a = agent(n)
    r = api(a)
    require(r['status'] == 'idle' and r['id'] == rec['agent'], 'busy')
    if r['runtimeConfig']['heartbeat']['wakeOnDemand']:
        cfg = api(a + '/configuration')
        rt = r['runtimeConfig']
        rt['heartbeat']['wakeOnDemand'] = False
        update = dict(runtimeConfig=rt)
        if cfg.get('configurationRevision'):
            update['expectedConfigurationRevision'] = cfg['configurationRevision']
        api(a, update, 'PATCH')
    for _ in range(20):
        if not api(a)['runtimeConfig']['heartbeat']['wakeOnDemand']:
            break
        time.sleep(1)
    require(not api(a)['runtimeConfig']['heartbeat']['wakeOnDemand'], 'automatic wake pending')
    f = api(a + '/instructions-bundle/file?path=AGENTS.md')
    if '## 活动阶段' not in f['content']:
        return
    require('## 活动阶段\nPaperclip 开发阶段，限定 ' + links[rec['key']] + ' / ' + rec['key'] + ' ' in f['content'], 'scope drift')
    data = dict(path='AGENTS.md', content=f['content'].split('\n## 活动阶段\n')[0].rstrip() + '\n')
    if f.get('revisionId'):
        data['baseRevisionId'] = f['revisionId']
    else:
        data['baseHash'] = f.get('contentHash') or f.get('hash') or hashlib.sha256(f['content'].encode()).hexdigest()
    api(a + '/instructions-bundle/file', data, 'PUT')

def main():
    global company, c, roles, cards, links
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('show', 'start', 'standby'))
    parser.add_argument('key', help='original repository key, e.g. app/APP-09')
    parser.add_argument('--scope', help='authorized development scope for one new order')
    args = parser.parse_args()
    check()
    company = read(CONTROL / 'company.json')
    c = '/companies/' + company['id']
    roles = read(CONTROL / 'team.json')
    links = read(CONTROL / 'register.json')['issues']
    cards = read(CONTROL / 'baseline.json')['cards']
    key = args.key
    require(key in links and key in cards, 'not an original key')
    t = cards[key]
    name = {'app': '程序负责人', 'corelib': '内容负责人'}.get(t['project'])
    require(name and t['owner'] + '负责人' == name, 'not a development order')
    require(HERE.resolve() == HERE, 'redirected directory')
    x = issue(key)
    number = links[key]
    require(x['identifier'] == number and number.startswith('KAN-') and number[4:].isdigit() and (x['companyId'] == company['id']), 'id mismatch')
    receipt = HERE / (number + '.run')
    if args.operation == 'show':
        print(number, key, x['status'], name, 'reserved', (HERE / (number + '.reserved')).exists())
        if receipt.exists():
            rec = read(receipt)
            print(rec['run'], api('/heartbeat-runs/' + rec['run'])['status'])
        return
    with exclusive():
        require(not (CONTROL/'continuous/enabled.json').exists() or (CONTROL/'continuous/STOP').exists(), 'continuous dispatcher owns both lanes')
        if args.operation == 'start':
            scope = (args.scope or '').strip()
            require(5 <= len(scope) <= 1500 and scope.isprintable(), 'give one concrete scope')
            running()
            HERE.mkdir(exist_ok=True)
            prepare(key, name, scope)
            return
        rec = read(receipt)
        run = api('/heartbeat-runs/' + rec['run'])
        require(rec['key'] == key and rec['issue'] == x['id'] and (rec['role'] == name) and (run['agentId'] == rec['agent'] == roles[name]['id']) and (run['companyId'] == company['id']) and (run['id'] == rec['run']) and (run['contextSnapshot']['wakeReason'] == rec['command'] == 'km-stage-' + x['id']) and (run['status'] in ('succeeded', 'failed', 'cancelled', 'timed_out')) and (not x.get('checkoutRunId')) and (not x.get('executionRunId')), 'reconcile original')
        disable_wake(name, rec)
        print(number, 'standby', x['status'])
if __name__ == '__main__':
    main()
