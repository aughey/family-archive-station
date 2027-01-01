"""Bounded local supervisor: checkpointed Sprite work, quota resets and final research."""
import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time
import zipfile

from botocore.exceptions import ClientError
from hackmas.batch import digest, save
from hackmas.cloud import storage
from hackmas.corpus_collect import collect, build_index, IndexVisibilityPending
from hackmas.corpus_research import prepare
from hackmas.corpus_upload import put_verified

REMOTE='/home/sprite/archive-corpus-v2'


def fly_args(command,files=(),timeout=None):
    args=['fly','sprites','exec','-o','personal','-s','archive-analyst','--no-port-forward','--no-stdin','--dir',REMOTE]
    if timeout:args+=['--timeout',timeout]
    for local,remote in files:args+=['--file',str(local)+':'+remote]
    return args+['--']+command


def short(command,files=()):
    result=subprocess.run(fly_args(command,files),capture_output=True,text=True,encoding='utf-8',timeout=120)
    if result.returncode:raise RuntimeError('Fly control request failed: '+result.stderr[-500:])
    return result.stdout


def collect_visible(run):
    for attempt in range(4):
        try:return collect(run)
        except IndexVisibilityPending:
            if attempt==3:raise
            save(Path(run)/'index-visibility-status.json',{'phase':'waiting','attempt':attempt+1,
                'note':'Waiting for acknowledged metadata visibility; no recognition or repeated upserts'})
            time.sleep(30)


def control():
    script="import json,subprocess; from pathlib import Path; p=Path('results/corpus-status.json'); print(json.dumps({'control':json.loads(p.read_text()) if p.exists() else {},'service':json.loads(subprocess.run(['sprite-env','services','get','corpus-enrichment-v2'],capture_output=True,text=True).stdout)}))"
    return json.loads(short(['python3','-c',script]))


def reset_time(message,error_epoch):
    """CLI formats local time; this Sprite was verified to use UTC."""
    match=re.search(r'try again at (\d{1,2}:\d{2}\s*[AP]M)\.?\s*$',message,re.I)
    if not match:raise ValueError('Quota reset has no supported time-only format; inspect the recorded message')
    error=datetime.fromtimestamp(error_epoch,timezone.utc)
    clock=datetime.strptime(match.group(1).upper(),'%I:%M %p').time()
    reset=datetime.combine(error.date(),clock,tzinfo=timezone.utc)
    if reset+timedelta(minutes=2)<=error:reset+=timedelta(days=1)
    return reset+timedelta(minutes=2)


def quota_record():
    script="from pathlib import Path; import json; files=list(Path('results').rglob('*.error.txt'))+list(Path('research').rglob('*.error.txt')); records=[{'message':line,'mtime':p.stat().st_mtime} for p in files for line in p.read_text(encoding='utf-8').splitlines() if line.startswith('ERROR:') and 'usage limit' in line.lower()]; print(json.dumps(max(records,key=lambda r:r['mtime']) if records else {}))"
    return json.loads(short(['python3','-c',script]))


def long_command(run,name,command,files=(),timeout='2h',minutes=125,collect_results=True):
    """Keep the local controller responsive while the bounded active exec runs."""
    log=Path(run)/(name+'.private.log')
    deadline=time.monotonic()+minutes*60
    with log.open('a',encoding='utf-8') as stream:
        process=subprocess.Popen(fly_args(command,files,timeout),stdout=stream,stderr=stream,
                                 creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        visibility_waits=0
        while process.poll() is None:
            if time.monotonic()>deadline:
                process.terminate();raise TimeoutError('Bounded active exec deadline exceeded; saved results remain recoverable')
            if collect_results:
                try:
                    collect(run);visibility_waits=0
                except IndexVisibilityPending:
                    visibility_waits+=1
                    if visibility_waits>3:raise
                    save(Path(run)/'index-visibility-status.json',{'phase':'waiting','attempt':visibility_waits,
                        'note':'Evidence preserved; retrying search visibility without recognition or repeated upserts'})
            time.sleep(30)
        return process.returncode


def wait_for_allowance(run,deadline):
    record=quota_record()
    if not record:raise ValueError('No reliable quota-reset message was saved')
    resume=reset_time(record['message'],record['mtime'])
    save(Path(run)/'supervisor-status.json',{'phase':'waiting-for-allowance-reset','next_check_at':resume.isoformat(),
        'note':'Local wait only; no Sprite polling or failed model request loop'})
    print(json.dumps({'event':'waiting-for-allowance-reset','next_check_at':resume.isoformat()}),flush=True)
    while datetime.now(timezone.utc)<resume:
        if time.monotonic()>deadline:return False
        time.sleep(30)
    probe=subprocess.run(fly_args(['codex','exec','--skip-git-repo-check','--ephemeral','--sandbox','read-only',
        'Return READY only. Do not use tools.'],timeout='2m'),capture_output=True,text=True,encoding='utf-8',timeout=150)
    if probe.returncode:
        save(Path(run)/'allowance-probe.private.json',{'returncode':probe.returncode,'stderr':probe.stderr[-3000:]})
        raise RuntimeError('Fresh post-reset allowance check failed; stopped without retrying paid recognition')
    return True


def narration(run):
    phase=short(['python3','-c',
        "import json; from pathlib import Path; p=Path('results/narration-status.json'); print(json.loads(p.read_text(encoding='utf-8')).get('phase','') if p.exists() else '')"]).strip()
    if phase=='complete':return
    result=long_command(run,'narration-pass',['python3','-u','-m','hackmas.corpus_narration','--queue',REMOTE+'/jobs.private.json',
        '--output',REMOTE+'/results','--state','/home/sprite/archive-analyst/connection.json'],
        files=[(Path('hackmas/corpus_narration.py'),REMOTE+'/hackmas/corpus_narration.py')],timeout='45m',minutes=46)
    if result:raise RuntimeError('Narration pass stopped; inspect its private log and saved partial results')


def publish_research(run,directory='research',version='folder-first-research-v1',label='folder-first-v1'):
    run=Path(run);root=run/directory;client=storage()
    state=json.loads(Path('local/hackmas/connection.json').read_text(encoding='utf-8'));bucket=state['tigris_bucket']
    bundle=root/(version+'.zip')
    names=['corpus-research.md','research-validation.json','research-input.json','evidence-selection.json']
    integrity={'artifacts':[{'path':n,'bytes':(root/n).stat().st_size,'sha256':digest(root/n)} for n in names]}
    save(root/'artifact-manifest.json',integrity)
    with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
        for name in names+['artifact-manifest.json']:
            info=zipfile.ZipInfo(name,(2026,12,31,0,0,0));info.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(info,(root/name).read_bytes())
    payload=bundle.read_bytes();sha=hashlib.sha256(payload).hexdigest();key='objects/sha256/'+sha
    try:client.put_object(Bucket=bucket,Key=key,Body=payload,IfNoneMatch='*',Metadata={'sha256':sha},ContentType='application/zip')
    except ClientError as error:
        if error.response['Error']['Code'] not in ('PreconditionFailed','412'):raise
    body=client.get_object(Bucket=bucket,Key=key)['Body']
    try:
        if hashlib.sha256(body.read()).hexdigest()!=sha:raise ValueError('Research bundle read-back mismatch')
    finally:body.close()
    result={'research_version':version,'review_status':'machine-unverified',
        'bundle':{'uri':f's3://{bucket}/{key}','sha256':sha,'bytes':len(payload)},
        'local_report':(root/'corpus-research.md').as_posix(),
        'source_bundles':json.loads((root/'evidence-selection.json').read_text(encoding='utf-8'))['source_bundles'],
        'verification':'Full ZIP read-back SHA-256 and citation identities checked; interpretation requires human review'}
    receipt=put_verified(client,bucket,f'research/{run.name}/{label}/{sha}/result-manifest.json',
                         json.dumps(result,ensure_ascii=False,indent=2).encode('utf-8'))
    result['manifest_uri']=receipt['uri']
    path=Path('local/private-archive/archive-catalog.json');registry=json.loads(path.read_text(encoding='utf-8'))
    runs=registry.setdefault('research_runs',[])
    runs[:]=[r for r in runs if r.get('research_version')!=result['research_version']];runs.append(result)
    save(path,registry);build_index(registry,run);save(root/'publication-receipt.json',result)
    return result


def research(run,deadline):
    run=Path(run);root=run/'research'
    if (root/'publication-receipt.json').exists():return
    if not (root/'research-input.json').exists():prepare(run,root)
    while time.monotonic()<deadline:
        result=long_command(run,'cross-folder-research',['python3','-u','-m','hackmas.corpus_research','synthesize',REMOTE+'/research/corpus'],
            files=[(Path('hackmas/corpus_research.py'),REMOTE+'/hackmas/corpus_research.py'),
                   (root/'research-input.json',REMOTE+'/research/corpus/research-input.json')],timeout='30m',minutes=31,
            collect_results=False)
        if not result:
            for name in ('corpus-research.md','research-validation.json'):
                p=subprocess.run(['fly','sprites','file','pull','-o','personal','-s','archive-analyst',
                    REMOTE+'/research/corpus/'+name,str(root/name)],capture_output=True,text=True,timeout=120)
                if p.returncode:raise RuntimeError('Research artifact download failed')
            publish_research(run);return
        log=(run/'cross-folder-research.private.log').read_text(encoding='utf-8')
        if 'ModelAllowanceExceeded' not in log:raise RuntimeError('Cross-folder synthesis failed; inspect private log')
        if not wait_for_allowance(run,deadline):return


def supervise(run,hours):
    run=Path(run);deadline=time.monotonic()+hours*3600
    lock=run/'supervisor.lock'
    with lock.open('a+b') as handle:
        if handle.tell()==0:handle.write(b'0');handle.flush()
        handle.seek(0)
        if __import__('os').name=='nt':
            import msvcrt
            try:msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise RuntimeError('Another local supervisor already owns this run')
        else:
            import fcntl
            fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        narration_done=False;publication_waits=0;publication_retries=0
        try:
            while time.monotonic()<deadline:
                count=collect_visible(run)
                if count==19:
                    research(run,deadline)
                    if (run/'research/publication-receipt.json').exists():
                        save(run/'supervisor-status.json',{'phase':'complete','new_collections':19,'all_collections':20,
                            'research_report':str(run/'research/corpus-research.md')})
                        print('All 20 folders and the folder-first research handoff are complete',flush=True);return
                    break
                status=control();state=status['control'];phase=state.get('phase')
                service=status.get('service',{}).get('state',{}).get('status')
                if phase=='complete' and count<19:
                    publication_waits+=1
                    if publication_waits>3:
                        raise RuntimeError('Recognition is complete but publication remains pending; stopped without dispatching another recognition pass')
                    save(run/'supervisor-status.json',{'phase':'finalizing-publication','complete_new_collections':count})
                    time.sleep(30);continue
                publication_waits=0
                if phase in ('blocked-codex-allowance','waiting-for-codex-allowance'):
                    if not narration_done:
                        narration(run);narration_done=True;collect(run)
                    if not wait_for_allowance(run,deadline):break
                    service='stopped'
                elif phase=='blocked-publication':
                    publication_retries+=1
                    if publication_retries>3:raise RuntimeError('Search publication remains blocked; recognition artifacts are preserved')
                    time.sleep(30);service='stopped'
                elif phase=='blocked':raise RuntimeError('Worker has a non-quota error requiring inspection')
                if service in ('stopped','failed',None):short(['sprite-env','services','start','corpus-enrichment-v2'])
                save(run/'supervisor-status.json',{'phase':'processing','complete_new_collections':count,
                                                  'bounded_until':(datetime.now(timezone.utc)+timedelta(seconds=max(0,deadline-time.monotonic()))).isoformat()})
                result=long_command(run,'active-watcher',['python3','-u','watch.py'],timeout='2h',minutes=121)
                if result:raise RuntimeError('Active watcher ended unexpectedly; saved work remains recoverable')
            save(run/'supervisor-status.json',{'phase':'checkpointed-at-supervisor-deadline','complete_new_collections':collect(run)})
        except Exception as error:
            save(run/'supervisor-status.json',{'phase':'blocked','type':type(error).__name__,'message':str(error)[:600]})
            raise


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('run');p.add_argument('--hours',type=float,default=24)
    a=p.parse_args();supervise(a.run,a.hours)
