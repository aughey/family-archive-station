"""Sync a private signed queue and seal verified Sprite outputs into the archive catalog."""
import argparse
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import subprocess
import time
import zipfile

from botocore.exceptions import ClientError
from hackmas.batch import digest, save
from hackmas.cloud import storage
from hackmas.corpus_upload import put_verified


class IndexVisibilityPending(RuntimeError):
    pass


def read_staged_bundle(client,bucket,result,manifest_key):
    """Retry a mutable staging handoff, never accepting mismatched bundle bytes."""
    for attempt in range(3):
        body=client.get_object(Bucket=bucket,Key=result['bundle']['key'])['Body']
        try:payload=body.read()
        finally:body.close()
        if (hashlib.sha256(payload).hexdigest()==result['bundle']['sha256']
                and len(payload)==result['bundle']['bytes']):return result,payload
        if attempt==2:raise ValueError('Worker result checksum/size mismatch persists after fresh manifest reads')
        time.sleep(.5)
        body=client.get_object(Bucket=bucket,Key=manifest_key)['Body']
        try:result=json.loads(body.read())
        finally:body.close()


def recover_sprite_bundle(run,job):
    """Recover a verified producer snapshot when a mutable staging object is stale."""
    root=Path(run)/'sprite-recovery'/job['collection']/job['session'];root.mkdir(parents=True,exist_ok=True)
    remote='/home/sprite/archive-corpus-v2/results/'+job['collection']+'/'+job['session']
    result=None
    for name in ('complete.json','result-manifest.json'):
        local=root/'producer-result.json'
        p=subprocess.run(['fly','sprites','file','pull','-o','personal','-s','archive-analyst',remote+'/'+name,str(local)],
                         capture_output=True,text=True,encoding='utf-8',timeout=120)
        if not p.returncode:
            result=json.loads(local.read_text(encoding='utf-8'));break
    if not result:return None
    if (result.get('collection')!=job['collection'] or result.get('session')!=job['session']
            or result.get('selected_source_manifest',{}).get('sha256')!=job['manifest_receipt']['sha256']):
        raise ValueError('Recovered producer result does not match frozen collection/session inputs')
    path=root/'evidence.zip'
    p=subprocess.run(['fly','sprites','file','pull','-o','personal','-s','archive-analyst',remote+'/evidence.zip',str(path)],
                     capture_output=True,text=True,encoding='utf-8',timeout=120)
    if p.returncode:return None
    payload=path.read_bytes()
    if hashlib.sha256(payload).hexdigest()!=result['bundle']['sha256'] or len(payload)!=result['bundle']['bytes']:
        save(root/'recovery-deferred.json',{'reason':'Producer snapshot changed during transfer; nothing accepted'})
        return None
    return result,payload


def canonical_index(run,job,target,receipt,client,bucket):
    path=target/'canonical-index-receipt.json'
    uri=receipt['bundle']['uri']
    if path.exists():
        record=json.loads(path.read_text(encoding='utf-8'))
        if record.get('bundle_uri')!=uri:raise ValueError('Canonical index receipt belongs to a different bundle')
        return record
    remote='/home/sprite/archive-corpus-v2/results/'+job['collection']+'/'+job['session']
    script=("import json,sys; from pathlib import Path; from hackmas.corpus_worker import index; "
        "root=Path(sys.argv[1]); uri=sys.argv[2]; q=json.loads(Path('jobs.private.json').read_text(encoding='utf-8')); "
        "job=next(j for j in q['jobs'] if j['collection']==sys.argv[3] and j['session']==sys.argv[4]); "
        "state=json.loads(Path('/home/sprite/archive-analyst/connection.json').read_text(encoding='utf-8')); "
        "index(root,job,state,canonical_uri=uri); print(json.dumps(json.loads((root/'canonical-index-receipt.json').read_text(encoding='utf-8'))))")
    proc=subprocess.run(['fly','sprites','exec','-o','personal','-s','archive-analyst','--no-port-forward',
        '--dir','/home/sprite/archive-corpus-v2','--','python3','-c',script,remote,uri,job['collection'],job['session']],
        capture_output=True,text=True,encoding='utf-8',timeout=180)
    if proc.returncode:
        if 'Search source-ID or canonical bundle-URI verification failed' in proc.stderr:
            raise IndexVisibilityPending('Canonical index update is acknowledged but not yet queryable')
        raise RuntimeError('Canonical search publication failed; evidence is preserved: '+proc.stderr[-400:])
    record=json.loads(proc.stdout)
    if not record.get('canonical_bundle_uri_verified') or record.get('bundle_uri')!=uri:
        raise ValueError('Canonical search publication was not verified')
    key=f"runs/{Path(run).name}/{job['collection']}/{job['session']}/{receipt['bundle']['sha256']}/canonical-index-receipt.json"
    proof=put_verified(client,bucket,key,json.dumps(record,indent=2).encode('utf-8'))
    record['durable_receipt_uri']=proof['uri'];save(path,record)
    return record


def build_index(registry,run):
    """Private local handoff organized by folder; the deployed viewer is unchanged."""
    complete=sum(c['processing_status']=='complete' for c in registry['collections'])
    lines=['# Family archive — folder research index','',
        f"{len(registry['collections'])} folders registered; {complete} have complete verified analysis.",
        'Snapshot: '+datetime.now(timezone.utc).isoformat(),
        'All 20 numbered folders are uploaded and verified. Analysis and human review are separate stages.','',
        'Each folder remains its own research unit. All subject matter is retained; personal correspondence and military service receive research priority.','',
        '| Folder | Analysis | Evidence records | Narration results | Folder brief | Research desk |',
        '| --- | --- | ---: | ---: | --- | --- |']
    for c in registry['collections']:
        counts=c.get('counts',{});status=c['processing_status'];local=c.get('local',{})
        target=Path(local['results_directory']) if local.get('results_directory') else None
        brief='Pending';desk='Pending'
        if target and (target/'collection-brief.md').exists():brief='[Open brief]('+str((target/'collection-brief.md').resolve()).replace('\\','/')+')'
        if target and (target/'research-desk.html').exists():desk='[Open desk]('+str((target/'research-desk.html').resolve()).replace('\\','/')+')'
        records=counts.get('evidence_records',counts.get('evidence_records_including_unassigned',''))
        narration=counts.get('transcripts',counts.get('narration_recordings',0) if status=='complete' else 0)
        lines.append(f"| {c['title']} | {status} | {records} | {narration} | {brief} | {desk} |")
    note=Path(run)/'prior-folder1/focus-brief-v1.md'
    if note.exists():lines+=['','[Focused folder-one research note]('+str(note.resolve()).replace('\\','/')+')']
    research=Path(run)/'research/corpus-research.md'
    if research.exists():lines+=['','[Cross-folder research handoff]('+str(research.resolve()).replace('\\','/')+')']
    correspondence=Path(run)/'correspondence/corpus-research.md'
    if correspondence.exists():lines+=['','[Personal correspondence register]('+str(correspondence.resolve()).replace('\\','/')+')']
    lines+=['','Exact source readings and narration remain in the canonical JSON artifacts. CSV views may contain formula escaping.',
        'Machine-generated readings, summaries and connections require human verification. Unassigned narration remains unassigned.','']
    (Path(run)/'research-index.md').write_text('\n'.join(lines),encoding='utf-8')


def collect(run):
    run=Path(run);queue=run/'jobs.private.json'
    if not queue.exists():return 0
    jobs=json.loads(queue.read_text(encoding='utf-8'));client=storage();bucket=jobs['bucket']
    registry_path=Path('local/private-archive/archive-catalog.json')
    registry=json.loads(registry_path.read_text(encoding='utf-8'))
    changed=False;complete=0
    for job in jobs['jobs']:
        collection=job['collection'];session=job['session']
        original=run/collection/'source-manifest-receipt.json'
        record=next((c for c in registry['collections'] if c['collection_id']==collection),None)
        if job.get('reuse_completed'):
            if record and original.exists():
                receipt=json.loads(original.read_text(encoding='utf-8'))
                record['source']['tigris_source_manifest_uri']=receipt['uri']
                record['source']['tigris_source_manifest_sha256']=receipt['sha256'];changed=True
            continue
        try:
            body=client.get_object(Bucket=bucket,Key=job['result_prefix']+'/result-manifest.json')['Body']
            try:result=json.loads(body.read())
            finally:body.close()
        except ClientError as e:
            if e.response['Error']['Code'] in ('NoSuchKey','404','NotFound'):continue
            raise
        sha=result['bundle']['sha256'];target=run/'results'/collection/session/sha
        receipt_path=target/'read-back-receipt.json'
        if not receipt_path.exists():
            try:
                result,payload=read_staged_bundle(client,bucket,result,job['result_prefix']+'/result-manifest.json')
            except ValueError as error:
                if 'checksum/size mismatch' not in str(error):raise
                recovered=recover_sprite_bundle(run,job)
                if recovered is None:continue
                result,payload=recovered
            sha=result['bundle']['sha256'];target=run/'results'/collection/session/sha
            receipt_path=target/'read-back-receipt.json'
            target.mkdir(parents=True,exist_ok=True)
            bundle=target/'evidence.zip';bundle.write_bytes(payload)
            with zipfile.ZipFile(io.BytesIO(payload)) as z:
                if sum(i.file_size for i in z.infolist())>512*1024*1024:raise ValueError('Unexpected derived bundle expansion')
                for info in z.infolist():
                    p=(target/info.filename).resolve()
                    if not p.is_relative_to(target.resolve()) or (info.external_attr>>16)&0o170000==0o120000:
                        raise ValueError('Unsafe derived bundle member')
                integrity=json.loads(z.read('artifact-manifest.json'))
                for a in integrity['artifacts']:
                    data=z.read(a['path'])
                    if len(data)!=a['bytes'] or hashlib.sha256(data).hexdigest()!=a['sha256']:
                        raise ValueError('Artifact member hash mismatch')
                z.extractall(target)
            immutable_key='objects/sha256/'+sha
            try:client.put_object(Bucket=bucket,Key=immutable_key,Body=payload,IfNoneMatch='*',
                                  Metadata={'sha256':sha},ContentType='application/zip')
            except ClientError as e:
                if e.response['Error']['Code'] not in ('PreconditionFailed','412'):raise
            body=client.get_object(Bucket=bucket,Key=immutable_key)['Body']
            try:
                if hashlib.sha256(body.read()).hexdigest()!=sha:raise ValueError('Sealed bundle read-back mismatch')
            finally:body.close()
            sealed=dict(result,bundle=dict(result['bundle'],key=immutable_key,uri=f's3://{bucket}/{immutable_key}'),
                        read_back_verification='full-GET-SHA256-and-all-artifact-members')
            manifest_key=f"runs/{run.name}/{collection}/{session}/{sha}/result-manifest.json"
            manifest_receipt=put_verified(client,bucket,manifest_key,json.dumps(sealed,ensure_ascii=False,indent=2).encode('utf-8'))
            save(receipt_path,{'bundle':sealed['bundle'],'manifest':manifest_receipt,'verified':True,
                               'verified_members':len(integrity['artifacts']),'processing_status':sealed['processing_status']})
            # Viewing derivative uses existing local previews; source bundle is untouched.
            if (target/'page-catalog.csv').exists():
                from hackmas.review_site import build
                build(target,Path('D:/archive')/collection/session)
            print(json.dumps({'event':'result-sealed','collection':collection,'sha256':sha,'phase':sealed['processing_status']}),flush=True)
        receipt=json.loads(receipt_path.read_text(encoding='utf-8'))
        search=target/'search-receipt.json'
        searchable=search.exists() and json.loads(search.read_text(encoding='utf-8')).get('content_query_verified')
        status='complete' if result['processing_status']=='complete' and searchable else 'partial'
        canonical=canonical_index(run,job,target,receipt,client,bucket) if status=='complete' else None
        complete+=status=='complete'
        manifest=job['manifest']
        new={'collection_id':collection,'title':collection.replace('box1-folder','Box 1, Folder '),
            'session_ids':[session],'processing_status':status,'review_status':'machine-unverified',
            'pipeline_version':manifest['version'],
            'source':{'local_collection_root':'D:/archive/'+collection,'local_session_root':'D:/archive/'+collection+'/'+session,
                      'tigris_source_manifest_uri':job['source_manifest_uri'],
                      'selected_source_manifest_uri':job['manifest_receipt']['uri']},
            'counts':result['counts'],'bundle':dict(receipt['bundle'],tigris_uri=receipt['bundle']['uri'],
                                                    tigris_manifest_uri=receipt['manifest']['uri']),
            'local':{'results_directory':target.as_posix(),'research_desk':(target/'research-desk.html').as_posix()},
            'retrieval':{'provider':'Pinecone','index':'archive-narration','namespace':'archive',
                'mode':'full-text BM25','record_id_scheme':'sha256-json-collection-session-page-version-v2',
                'source_path_format':'<collection-id>/<session-id>/<relative-page-path>',
                'indexed_records':result['counts']['evidence_records'] if searchable else 0,
                'verification':'Exact expected source-ID set, lexical query and immutable bundle URI verified' if canonical else 'pending',
                'canonical_bundle_uri':canonical.get('bundle_uri') if canonical else None,
                'canonical_index_receipt_uri':canonical.get('durable_receipt_uri') if canonical else None},
            'runtime':{'organization':'john-aughey','fly_cli_org_alias':'personal','sprite':'archive-analyst',
                'results_directory':'/home/sprite/archive-corpus-v2/results/'+collection+'/'+session},
            'documentation':['docs/corpus-20261231-v2.md']}
        if original.exists():
            original_receipt=json.loads(original.read_text(encoding='utf-8'))
            new['source']['tigris_source_manifest_sha256']=original_receipt['sha256']
            new['source']['upload_status']='complete-verified'
        if record:
            # Preserve separately registered research notes and human annotations.
            merged=dict(record);merged.update(new);new=merged
        revisions={r['sha256']:r for r in new.get('bundle_revisions',[])}
        for saved_receipt in (run/'results'/collection/session).glob('*/read-back-receipt.json'):
            saved=json.loads(saved_receipt.read_text(encoding='utf-8'))
            b=saved['bundle']
            revisions[b['sha256']]={'sha256':b['sha256'],'bytes':b['bytes'],'tigris_uri':b['uri'],
                'tigris_manifest_uri':saved['manifest']['uri'],'evidence_status':saved['processing_status'],
                'search_receipt_in_bundle':(saved_receipt.parent/'search-receipt.json').exists()}
        new['bundle_revisions']=[revisions[k] for k in sorted(revisions)]
        if record!=new:
            if record:registry['collections'].remove(record)
            registry['collections'].append(new);changed=True
    if changed:
        registry['updated_at']=datetime.now(timezone.utc).date().isoformat()
        registry['collections'].sort(key=lambda c:int(c['collection_id'].split('folder')[-1]))
        save(registry_path,registry)
    save(run/'collection-status.json',{'complete_new_collections':complete,'jobs_received':len(jobs['jobs']),
                                      'updated_at':datetime.now(timezone.utc).isoformat()})
    build_index(registry,run)
    from hackmas.corpus_records import build as build_run_records
    build_run_records(run)
    return complete


def sync(run,minutes):
    run=Path(run);deadline=time.monotonic()+minutes*60;previous=''
    while time.monotonic()<deadline:
        queue=run/'jobs.private.json'
        if queue.exists():
            checksum=digest(queue)
            if checksum!=previous:
                # Upload to a temporary path then rename atomically so the worker never reads partial JSON.
                dest='/home/sprite/archive-corpus-v2/jobs.private.next.json'
                result=subprocess.run(['fly','sprites','exec','-o','personal','-s','archive-analyst','--no-port-forward',
                    '--file',str(queue)+':'+dest,'--','python3','-c',
                    "from pathlib import Path; Path('/home/sprite/archive-corpus-v2/jobs.private.next.json').replace('/home/sprite/archive-corpus-v2/jobs.private.json'); print('Queue synchronized')"],
                    capture_output=True,text=True,timeout=90)
                if result.returncode:
                    print(json.dumps({'event':'queue-sync-failed','returncode':result.returncode}),flush=True)
                else:previous=checksum;print(json.dumps({'event':'queue-synced','bytes':queue.stat().st_size}),flush=True)
            try:
                if collect(run)==19:
                    print('All 19 new collections sealed and registered',flush=True);return
            except Exception as error:
                save(run/'collector-error.json',{'type':type(error).__name__,'message':str(error)[:300]})
                print(json.dumps({'event':'collector-error','type':type(error).__name__}),flush=True)
        time.sleep(30)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('run');p.add_argument('--sync-minutes',type=int,default=0)
    a=p.parse_args();sync(a.run,a.sync_minutes) if a.sync_minutes else collect(a.run)
