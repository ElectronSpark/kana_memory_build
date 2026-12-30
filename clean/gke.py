"""Single disposable GKE Job for the locked Linux build. No retry of a build or of a create."""
import argparse
import concurrent.futures as cf
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
from export import digest, git
from public_inputs import bundle, prepare

IMAGE="docker.io/library/eclipse-temurin:17.0.17_10-jdk-jammy@sha256:1a81c5a86757bc34a0caa6d9e2431da55a5130c25d1ec601b514a817fab7d490"
BLOCK=8*1024*1024
INPUTS=("app.tgz","builder.tgz","corelib.tgz","public.tgz")

def manifest(name, namespace, hashes):
    if set(hashes)!=set(INPUTS) or not all(re.fullmatch("[a-f0-9]{64}",h) for h in hashes.values()):
        raise ValueError("expected three committed source archives and one public dependency archive")
    command="""set -euo pipefail
umask 077
mkdir /tmp/build
cd /tmp/build
touch ready
while ! test -f go; do sleep 2; done
unpack(){
    local got
    got=$(cat "$1".part* | sha256sum)
    test "$got" = "$2  -"
    echo "verified $1 $2"
    cat "$1".part* | tar -xzf -
}
set +e
(
set -euo pipefail
""" + "\n".join(f"unpack {key} {hashes[key]}" for key in INPUTS) + """
bash src/builder/clean/clean.sh
) >build.log 2>&1
code=$?
set -e
echo "$code" >exit.tmp
mv exit.tmp exit
echo "build exit $code"
while ! test -f collected;do sleep 3;done
exit "$code"
"""
    res={"cpu":"3","memory":"10Gi","ephemeral-storage":"10Gi"}
    container=dict(name="builder",image=IMAGE,command=["/bin/bash","-c",command],
        securityContext=dict(allowPrivilegeEscalation=False,readOnlyRootFilesystem=True,capabilities=dict(drop=["ALL"])),
        resources=dict(requests=res,limits=res),volumeMounts=[dict(name="scratch",mountPath="/tmp")])
    pod=dict(restartPolicy="Never",automountServiceAccountToken=False,enableServiceLinks=False,
        terminationGracePeriodSeconds=4,securityContext=dict(runAsNonRoot=True,runAsUser=1000,runAsGroup=1000,
        fsGroup=1000,seccompProfile=dict(type="RuntimeDefault")),containers=[container],
        volumes=[dict(name="scratch",emptyDir=dict(sizeLimit="10Gi"))])
    return dict(apiVersion="batch/v1",kind="Job",metadata=dict(name=name,namespace=namespace),
        spec=dict(activeDeadlineSeconds=1710,backoffLimit=0,parallelism=1,completions=1,ttlSecondsAfterFinished=90,
                  podReplacementPolicy="Failed",template=dict(metadata=dict(annotations={
                      "cluster-autoscaler.kubernetes.io/safe-to-evict":"false"}),spec=pod)))


class Job:
    def __init__(self, args):
        self.root=args.run.absolute()
        self.name=args.name
        self.ns=args.namespace
        self.cli=[args.kubectl,"--context",args.context,"--namespace",self.ns]
        self.pod=self.uid=None
        self.start=time.monotonic()

    def log(self, event, **fields):
        item=dict(t=datetime.now(timezone.utc).isoformat(),s=int(time.monotonic()-self.start),event=event,**fields)
        with (self.root/"timeline.jsonl").open("a",encoding="utf-8") as f:
            f.write(json.dumps(item)+"\n")
        print(item["s"],event,json.dumps(fields)[:300],flush=True)

    def api(self,*args,stdin=None,timeout=75):
        r=subprocess.run([*self.cli,*args],input=stdin,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
        if r.returncode:
            raise RuntimeError(args[0]+": "+r.stderr.decode("utf-8","replace")[:750])
        return r.stdout

    def get(self,*args):
        named = len(args)==2 and args[0] in ("job","pod")
        data=self.api("get",*args,*(["--ignore-not-found"] if named else []),"-o","json",timeout=30)
        if not named and not data.strip():
            raise RuntimeError("no list response")
        return json.loads(data) if data.strip() else None

    def remote(self,cmd,data=None):
        return self.api("exec",*(["-i"] if data is not None else []),self.pod,"-c","builder","--",
                        "/bin/bash","-c","set -euo pipefail; cd /tmp/build; "+cmd,stdin=data,timeout=110)

    def guard(self):
        policies=self.get("networkpolicy")["items"]
        if (len(policies)!=1 or policies[0]["spec"].get("podSelector")
            or set(policies[0]["spec"]["policyTypes"])!={"Ingress","Egress"}
            or policies[0]["spec"].get("ingress") or policies[0]["spec"].get("egress")):
            raise RuntimeError("dedicated isolated namespace required")
        if self.get("jobs")["items"] or self.get("pods")["items"]:
            raise RuntimeError("namespace is in use")

    def before_deadline(self):
        if time.monotonic()-self.start>1650:
            raise TimeoutError("time reserved for cleanup")

    def create(self,path):
        self.guard()
        self.start=time.monotonic()
        self.log("creating once",job=self.name)
        r=json.loads(self.api("create","-f",path,"-o","json"))
        self.uid=r["metadata"]["uid"]
        self.log("created",uid=self.uid)
        while time.monotonic()-self.start<420:
            pods=self.get("pods","-l","batch.kubernetes.io/job-name="+self.name)["items"]
            if len(pods)>1:
                raise RuntimeError("unexpected pod count")
            if pods:
                pod=pods[0]
                if pod["metadata"]["ownerReferences"][0]["uid"]!=self.uid:
                    raise RuntimeError("unexpected owner")
                self.pod=pod["metadata"]["name"]
                state=pod["status"]
                if state["phase"] in ("Failed","Succeeded"):
                    raise RuntimeError("pod terminated before input")
                status=state.get("containerStatuses") or [{}]
                if state["phase"]=="Running" and status[0].get("ready"):
                    if (status[0]["restartCount"] or len(status)!=1 or
                        IMAGE.split("@")[1] not in status[0]["imageID"]):
                        raise RuntimeError("unexpected container")
                    ready=self.api("exec",self.pod,"--","bash","-c","if test -e /tmp/build/ready;then echo ready;fi")
                    if ready.strip()==b"ready":
                        self.log("ready",pod=self.pod,uid=pod["metadata"]["uid"],image=status[0]["imageID"],
                                 resources=pod["spec"]["containers"][0]["resources"])
                        return
            time.sleep(6)
        raise TimeoutError("provisioning")


    def push(self, name, sha):
        file=self.root/name
        def block(offset):
            self.before_deadline()
            with file.open("rb") as f:
                f.seek(offset)
                data=f.read(BLOCK)
            chk=hashlib.sha256(data).hexdigest()
            fn=f"{name}.part{offset//BLOCK:04d}"
            cmd=f"test ! -e go; cat > {fn}.tmp; echo '{chk}  {fn}.tmp' | sha256sum -c -; mv {fn}.tmp {fn}"
            self.remote(cmd,data)
            return len(data)
        total=0
        with cf.ThreadPoolExecutor(5) as pool:
            for n in pool.map(block,range(0,file.stat().st_size,BLOCK)):
                total+=n
                if total%(BLOCK*12)==0:
                    self.log("sending",file=name,bytes=total)
        if self.remote(f"cat {name}.part* | sha256sum").split()[0].decode()!=sha:
            raise ValueError("transfer checksum")
        self.log("matched",file=name,bytes=total,sha256=sha)

    def run(self):
        self.before_deadline()
        self.log("one start")
        self.remote("test ! -f go && touch go")
        prev=None
        while True:
            self.before_deadline()
            time.sleep(12)
            try:
                msg=self.remote("if test -f exit;then echo exit=$(cat exit);else tail -n 1 build.log | cut -c1-210; du -sk .;fi").decode("utf-8","replace").strip()
            except (RuntimeError,subprocess.TimeoutExpired):
                if self.get("pod",self.pod)["status"]["phase"]!="Running":
                    raise RuntimeError("execution ended without a result")
                continue
            if msg.startswith("exit="):
                self.log("exit",code=msg)
                break
            if msg!=prev:
                self.log("progress",message=msg)
                prev=msg
        data=self.remote("cat build.log")
        (self.root/"build.log").write_bytes(data)
        if msg!="exit=0" or b"BUILD SUCCESSFUL" not in data or b"clean build and offline verification complete" not in data:
            raise RuntimeError("see build.log")
        status=self.get("pod",self.pod)["status"]["containerStatuses"][0]
        if status["restartCount"]:
            raise ValueError("restarted")
        self.log("verified build",restarts=status["restartCount"])

    def receive(self):
        out=self.root/"result"
        out.mkdir()
        checks=self.remote("cd result && sha256sum --check --status SHA256SUMS && cat SHA256SUMS")
        files={}
        fixed={"NOTICE.txt","chinese-audio-cantonese-ekho-source.zip","audit.json","verified.json","pair.json","resources.json"}
        for line in checks.decode("ascii").splitlines():
            sha,name=line.split("  ",1)
            if (name in files or not re.fullmatch("[a-f0-9]{64}",sha) or
                (name not in fixed and not re.fullmatch(r"KanaMemory-[0-9.]+(?:\.debug\.apk|-core\.kmlib)",name))):
                raise ValueError("unexpected result")
            files[name]=sha
        if not fixed.issubset(files) or len(files)!=8 or not all(any(n.endswith(ext) for n in files) for ext in (".apk",".kmlib")):
            raise ValueError("missing result")
        for name,sha in files.items():
            size=int(self.remote(f"wc -c < result/{name}"))
            if not 0<size<800_000_000:
                raise ValueError("size")
            def block(i):
                self.before_deadline()
                return self.remote(f"dd if=result/{name} bs={BLOCK} count=1 skip={i} status=none")
            tmp=out/(name+".partial")
            with tmp.open("xb") as dest,cf.ThreadPoolExecutor(4) as pool:
                for chunk in pool.map(block,range((size+BLOCK-1)//BLOCK)):
                    dest.write(chunk)
            if tmp.stat().st_size!=size or digest(tmp)!=sha:
                raise ValueError(name)
            tmp.rename(out/name)
            self.log("downloaded",file=name,bytes=size,sha256=sha)
        (out/"SHA256SUMS").write_bytes(checks)
        self.remote("touch collected")

    def incident(self):
        if self.pod:
            try:
                events=self.get("events","--field-selector","involvedObject.name="+self.pod)
                self.log("pod events",reasons=[e["reason"] for e in events["items"]])
            except (OSError, RuntimeError, subprocess.TimeoutExpired):
                self.log("events unavailable")

    def cleanup(self):
        if not self.uid:
            return
        current=self.get("job",self.name)
        if current:
            if current["metadata"]["uid"]!=self.uid:
                raise RuntimeError("different job, refusing cleanup")
            self.api("delete","job",self.name,"--cascade=foreground","--wait=true","--timeout=105s",timeout=125)
        if self.get("job",self.name) or self.get("pods","-l","batch.kubernetes.io/job-name="+self.name)["items"]:
            raise RuntimeError("cleanup not confirmed")
        self.log("job and pod absent",uid=self.uid)



def local_packet(root,siblings):
    if root.exists() or any((p/".git").exists() for p in root.parents):
        raise ValueError("new external packet directory required")
    if git(HERE.parent,"status","--porcelain","--untracked-files=all").strip():
        raise RuntimeError("commit the builder recipe first")
    subprocess.run([sys.executable,"-I","-B",str(HERE/"export.py"),str(root),"--siblings",str(siblings)],check=True)
    # No path for pre-existing downloads or pre-rendered projects.
    prepare(root/"public")
    bundle(root/"public",root/"public.tgz")
    rows=json.loads((root/"commits.json").read_bytes())
    hashes={name:digest(root/name) for name in INPUTS}
    for name in ("app","builder","corelib"):
        if hashes[name+".tgz"]!=rows[name]["sha256"]:
            raise RuntimeError("archive changed")
    (root/"hashes.json").write_text(json.dumps(hashes,indent=2)+"\n",encoding="utf-8")
    return hashes


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("run",type=Path,help="brand-new external output directory")
    p.add_argument("--siblings",type=Path,default=HERE.parents[1])
    p.add_argument("--context",required=True)
    p.add_argument("--namespace",required=True)
    p.add_argument("--name",required=True)
    p.add_argument("--kubectl",default="kubectl")
    p.add_argument("--execute",action="store_true",help="create one paid job after server dry-run")
    opts=p.parse_args()
    if not re.fullmatch("km-[a-z0-9-]{1,40}[a-z0-9]",opts.name):
        p.error("expected a unique job name starting with km-")
    job=Job(opts)
    job.guard()
    hashes=local_packet(job.root,opts.siblings)
    path=job.root/"job.json"
    path.write_text(json.dumps(manifest(opts.name,opts.namespace,hashes),indent=2)+"\n",encoding="utf-8")
    admission=json.loads(job.api("create","-f",path,"--dry-run=server","-o","json"))
    spec=admission["spec"]
    templ=spec["template"]["spec"]
    if (spec["activeDeadlineSeconds"]!=1710 or spec["backoffLimit"] or spec["parallelism"]!=1 or
            spec["completions"]!=1 or templ["restartPolicy"]!="Never" or templ["automountServiceAccountToken"]
            or len(templ["containers"])!=1 or templ["containers"][0]["image"]!=IMAGE
            or templ["containers"][0]["resources"]["requests"] != {"cpu":"3","memory":"10Gi","ephemeral-storage":"10Gi"}):
        raise RuntimeError("unexpected admitted resources")
    print("Admission passed",flush=True)
    if opts.execute:
        try:
            job.create(path)
            for name in INPUTS:
                job.push(name,hashes[name])
            job.run()
            job.receive()
        except Exception:
            job.incident()
            raise
        finally:
            job.cleanup()

if __name__=="__main__":
    main()
