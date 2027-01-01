"""Immutable, resumable upload of stopped archive collections to private Tigris."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import threading
import time
import wave

from botocore.exceptions import ClientError
from hackmas.agent import inventory
from hackmas.batch import digest, save
from hackmas.cloud import storage

VERSION = 'archive-enrichment-v2'


def now():
    return datetime.now(timezone.utc).isoformat()


def identity(collection, session, page, version=VERSION):
    return hashlib.sha256(json.dumps([collection, session, page, version], separators=(',', ':')).encode()).hexdigest()


def selection(session, collection, files, bucket):
    """Bind selected finalized evidence to the complete byte-identical source inventory."""
    pages = []
    for p in inventory(session)['pages']:
        directory = (session / p['source']).parent
        capture = json.loads((directory / 'capture.json').read_text(encoding='utf-8')) if (directory / 'capture.json').exists() else {}
        trigger = capture.get('trigger_event', {}).get('clock_ns')
        distances = {f['filename']: abs(f['clock_ns'] - trigger) for f in capture.get('frames', [])
                     if trigger is not None and f.get('clock_ns') is not None}
        image = min(p['images'], key=lambda name: (distances.get(name, float('inf')), name)) if p['images'] else None
        pages.append({'page': directory.relative_to(session).as_posix(), 'paths': p['audio'] + ([image] if image else []),
                      'warnings': p['warnings'], 'capture_complete': capture.get('complete'),
                      'capture_reasons': capture.get('reasons', []), 'image_candidates': len(p['images']),
                      'image_selection': 'nearest trigger clock_ns; lexical fallback'})
    unassigned = [p.relative_to(session).as_posix() for p in sorted((session/'unassigned/audio').glob('*.wav'))
                  if p.with_suffix('.json').is_file()]
    if unassigned:
        pages.append({'page': 'unassigned/audio', 'paths': unassigned,
                      'warnings': ['Unassigned narration; do not attribute to a document or speaker'],
                      'capture_complete': None, 'capture_reasons': [], 'image_candidates': 0,
                      'image_selection': 'no assigned image'})
    for page in pages:
        page['source_reference'] = f"{collection}/{session.name}/{page['page']}"
        page['record_id'] = identity(collection, session.name, page['page'])
        page['assets'] = []
        for relative in page.pop('paths'):
            source = session / relative
            record = files[session.name + '/' + relative]
            asset = {'path': relative, 'sha256': record['sha256'], 'bytes': record['bytes'],
                     'key': record['key'], 'uri': f"s3://{bucket}/{record['key']}",
                     'kind': 'audio' if source.suffix.lower() == '.wav' else 'image'}
            if asset['kind'] == 'audio':
                with wave.open(str(source)) as audio:
                    asset['seconds'] = audio.getnframes() / audio.getframerate()
            page['assets'].append(asset)
    meta = json.loads((session/'session.json').read_text(encoding='utf-8'))
    return {'version': VERSION, 'collection': collection, 'session': session.name, 'created_at': now(),
            'source_provider': 'tigris', 'bucket': bucket, 'session_outcome': meta.get('outcome'),
            'session_metadata': meta, 'pages': pages}


def put_verified(client, bucket, key, payload):
    checksum = hashlib.sha256(payload).hexdigest()
    try:
        client.put_object(Bucket=bucket, Key=key, Body=payload, IfNoneMatch='*',
                          Metadata={'sha256': checksum}, ContentType='application/json')
    except ClientError as error:
        if error.response['Error']['Code'] not in ('PreconditionFailed', '412'):
            raise
    body = client.get_object(Bucket=bucket, Key=key)['Body']
    try:
        if hashlib.sha256(body.read()).hexdigest() != checksum:
            raise ValueError('Immutable manifest conflicts with remote object')
    finally:
        body.close()
    return {'uri': f's3://{bucket}/{key}', 'key': key, 'sha256': checksum, 'bytes': len(payload), 'verified': True}


def upload(root, output, workers=8):
    root, output = Path(root).resolve(), Path(output).resolve()
    if output.is_relative_to(root):
        raise ValueError('Run output must be outside original source root')
    output.mkdir(parents=True, exist_ok=True)
    state = json.loads(Path('local/hackmas/connection.json').read_text(encoding='utf-8'))
    client, bucket = storage(), state['tigris_bucket']
    if bucket != 'family-archive-hackmas-john-aughey':
        raise ValueError('Unexpected archive bucket')
    acl = client.get_bucket_acl(Bucket=bucket)
    if any('AllUsers' in g.get('Grantee', {}).get('URI', '') or 'AuthenticatedUsers' in g.get('Grantee', {}).get('URI', '') for g in acl.get('Grants', [])):
        raise ValueError('Archive bucket must remain private')
    collections = sorted((d for d in root.iterdir() if d.is_dir() and re.fullmatch(r'box1-folder\d+', d.name)),
                         key=lambda d: (d.name == 'box1-folder1', int(d.name.split('folder')[-1])))
    if len(collections) != 20:
        raise ValueError(f'Expected 20 numbered folders, found {len(collections)}')
    freeze = output/'frozen-inventory.json'
    if not freeze.exists():
        items=[]
        for folder in collections:
            for session in folder.glob('session-*'):
                meta=json.loads((session/'session.json').read_text(encoding='utf-8'))
                if not meta.get('ended_at') or meta.get('outcome') not in ('complete', 'complete_with_errors'):
                    raise ValueError('Source session has not stopped')
            for path in sorted(folder.rglob('*')):
                if path.is_symlink() or not path.resolve().is_relative_to(folder):
                    raise ValueError('Source symlink or path escape')
                if path.is_file():
                    st=path.stat(); items.append({'collection':folder.name,'path':path.relative_to(folder).as_posix(),
                        'bytes':st.st_size,'mtime_ns':st.st_mtime_ns})
        save(freeze, {'created_at':now(),'source_root':str(root),'files':items})
    frozen=json.loads(freeze.read_text(encoding='utf-8'))
    receipt_path=output/'upload-receipts.jsonl'
    receipts={}
    if receipt_path.exists():
        for line in receipt_path.read_text(encoding='utf-8').splitlines():
            try:
                item=json.loads(line);receipts[(item['collection'],item['path'])]=item
            except ValueError:
                raise ValueError('Truncated receipt journal requires recovery')
    jobs_path=output/'jobs.private.json'
    jobs=json.loads(jobs_path.read_text(encoding='utf-8')) if jobs_path.exists() else {'version':VERSION,'bucket':bucket,'jobs':[]}
    progress={'phase':'uploading','started_at':now(),'total_files':len(frozen['files']),
              'total_bytes':sum(f['bytes'] for f in frozen['files']),'verified_files':len(receipts),
              'verified_bytes':sum(f['bytes'] for f in receipts.values()),'collections':[],'errors':[]}
    save(output/'upload-status.json',progress)

    def one(item):
        path=root/item['collection']/item['path'];st=path.stat()
        if (st.st_size,st.st_mtime_ns)!=(item['bytes'],item['mtime_ns']):
            raise ValueError('Frozen source changed: '+item['collection']+'/'+item['path'])
        previous=receipts.get((item['collection'],item['path']))
        if previous:
            return previous,False
        sha=digest(path);key=f"originals/v1/{item['collection']}/{item['path']}"
        try:
            head=client.head_object(Bucket=bucket,Key=key)
            if head['ContentLength']!=item['bytes'] or head.get('Metadata',{}).get('sha256')!=sha:
                raise ValueError('Immutable object conflict: '+key)
        except ClientError as e:
            if e.response['Error']['Code'] not in ('404','NoSuchKey','NotFound'):raise
            with path.open('rb') as stream:
                client.put_object(Bucket=bucket,Key=key,Body=stream,ContentLength=item['bytes'],
                                  IfNoneMatch='*',Metadata={'sha256':sha,'source-sha256':sha})
        body=client.get_object(Bucket=bucket,Key=key)['Body'];check=hashlib.sha256()
        try:
            for chunk in iter(lambda:body.read(1024*1024),b''):check.update(chunk)
        finally:body.close()
        if check.hexdigest()!=sha:raise ValueError('Remote read-back checksum mismatch: '+key)
        after=path.stat()
        if (after.st_size,after.st_mtime_ns)!=(st.st_size,st.st_mtime_ns):raise ValueError('Source changed during upload')
        return dict(item,key=key,sha256=sha,upload_sha256=sha,verified_at=now(),verification='full-GET-SHA256'),True

    for folder in collections:
        items=[f for f in frozen['files'] if f['collection']==folder.name]
        print(json.dumps({'event':'collection-start','collection':folder.name,'files':len(items),'bytes':sum(f['bytes'] for f in items)}),flush=True)
        last=time.monotonic()
        with ThreadPoolExecutor(max_workers=workers) as pool, receipt_path.open('a',encoding='utf-8') as journal:
            futures={pool.submit(one,item):item for item in items}
            for future in as_completed(futures):
                item=futures[future]
                try:
                    receipt,fresh=future.result()
                    if fresh:
                        journal.write(json.dumps(receipt)+'\n');journal.flush()
                        receipts[(item['collection'],item['path'])]=receipt
                        progress['verified_files']+=1;progress['verified_bytes']+=item['bytes']
                except Exception as e:
                    progress['errors'].append({'collection':folder.name,'path':item['path'],'type':type(e).__name__})
                if time.monotonic()-last>15:
                    progress['updated_at']=now();save(output/'upload-status.json',progress)
                    print(json.dumps({k:progress[k] for k in ('verified_files','total_files','verified_bytes','total_bytes')}),flush=True);last=time.monotonic()
        if any(e['collection']==folder.name for e in progress['errors']):
            save(output/'upload-status.json',progress);raise ValueError('Collection upload incomplete; successful receipts retained')
        files={f['path']:receipts[(folder.name,f['path'])] for f in items}
        source_manifest=output/folder.name/'complete-source-manifest.json'
        if not source_manifest.exists():
            save(source_manifest,{'collection':folder.name,'source_root':str(folder),'created_at':now(),
                'directories':[p.relative_to(folder).as_posix() for p in sorted(folder.rglob('*')) if p.is_dir()],
                'files':list(files.values()),'preservation':'byte-identical originals; nothing omitted'})
        prefix=f"ingest/{output.name}/{folder.name}"
        receipt=put_verified(client,bucket,prefix+'/complete-source-manifest.json',source_manifest.read_bytes())
        save(source_manifest.with_name('source-manifest-receipt.json'),receipt)
        for session in sorted(folder.glob('session-*')):
            manifest_path=output/folder.name/session.name/'source-manifest.json'
            if not manifest_path.exists():save(manifest_path,selection(session,folder.name,files,bucket))
            manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
            manifest_key=prefix+'/'+session.name+'/source-manifest.json'
            manifest_receipt=put_verified(client,bucket,manifest_key,manifest_path.read_bytes())
            if not any(j['collection']==folder.name and j['session']==session.name for j in jobs['jobs']):
                result_prefix=f"analysis/{VERSION}/{folder.name}/{session.name}/{digest(manifest_path)[:24]}"
                job={'collection':folder.name,'session':session.name,'manifest':manifest,
                     'manifest_receipt':manifest_receipt,'source_manifest_uri':receipt['uri'],
                     'reuse_completed':folder.name=='box1-folder1','input_urls':{},'result_prefix':result_prefix}
                for page in manifest['pages']:
                    for asset in page['assets']:
                        job['input_urls'][asset['path']]=client.generate_presigned_url('get_object',Params={'Bucket':bucket,'Key':asset['key']},ExpiresIn=604800)
                # Complete acquisition sidecars are retained in the immutable source manifest.
                job['metadata_urls']={}
                for relative,f in files.items():
                    if relative.startswith(session.name+'/') and (relative.endswith('.json') or relative.endswith('.jsonl')):
                        job['metadata_urls'][relative[len(session.name)+1:]]={'sha256':f['sha256'],
                            'url':client.generate_presigned_url('get_object',Params={'Bucket':bucket,'Key':f['key']},ExpiresIn=604800)}
                for name in ('evidence.zip','result-manifest.json','progress.json'):
                    job[name.replace('.','_')+'_put']=client.generate_presigned_url('put_object',Params={'Bucket':bucket,'Key':result_prefix+'/'+name},ExpiresIn=604800)
                jobs['jobs'].append(job);save(jobs_path,jobs)
        progress['collections'].append(folder.name);progress['updated_at']=now();save(output/'upload-status.json',progress)
        print(json.dumps({'event':'collection-verified','collection':folder.name,'verified_files':len(items),'source_manifest_uri':receipt['uri']}),flush=True)
    progress['phase']='complete';progress['completed_at']=now();save(output/'upload-status.json',progress)
    print(json.dumps({'event':'upload-complete','files':progress['verified_files'],'bytes':progress['verified_bytes']}),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root');p.add_argument('--output',required=True);p.add_argument('--workers',type=int,default=8)
    a=p.parse_args();upload(a.root,a.output,a.workers)
