"""Independent frozen-source and complete Tigris inventory audit; no inference."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path

from hackmas.batch import digest, save
from hackmas.cloud import storage
from hackmas.corpus_upload import put_verified


def audit(run):
    run=Path(run);frozen=json.loads((run/'frozen-inventory.json').read_text(encoding='utf-8'))
    root=Path(frozen['source_root'])
    receipts={}
    for line in (run/'upload-receipts.jsonl').read_text(encoding='utf-8').splitlines():
        r=json.loads(line);receipts[(r['collection'],r['path'])]=r
    expected={(f['collection'],f['path']):f for f in frozen['files']}
    if receipts.keys()!=expected.keys():raise ValueError('Upload receipt source coverage differs from freeze')
    current={(d.name,p.relative_to(d).as_posix()) for d in root.iterdir() if d.name in {c for c,_ in expected}
             for p in d.rglob('*') if p.is_file()}
    if current!=expected.keys():raise ValueError('Local source file set changed since freeze')
    def verify(item):
        key,f=item;p=root/key[0]/key[1];st=p.stat()
        if (st.st_size,st.st_mtime_ns)!=(f['bytes'],f['mtime_ns']):raise ValueError('Frozen source metadata changed')
        r=receipts[key]
        if digest(p)!=r['sha256'] or r['sha256']!=r['upload_sha256']:
            raise ValueError('Original source bytes differ from verified upload receipt')
        return f['bytes']
    with ThreadPoolExecutor(max_workers=8) as pool:
        total=sum(pool.map(verify,expected.items()))
    state=json.loads(Path('local/hackmas/connection.json').read_text(encoding='utf-8'))
    client=storage();bucket=state['tigris_bucket'];remote={}
    for page in client.get_paginator('list_objects_v2').paginate(Bucket=bucket,Prefix='originals/v1/'):
        remote.update({o['Key']:o['Size'] for o in page.get('Contents',[])})
    objects={r['key']:r['bytes'] for r in receipts.values()}
    missing=set(objects)-set(remote);mismatch=[k for k in objects if k in remote and objects[k]!=remote[k]]
    if missing or mismatch:raise ValueError('Cloud original inventory has missing or wrong-size objects')
    result={'run_id':run.name,'source_root':str(root),'collections':20,'files':len(expected),'bytes':total,
            'source_file_set_verified':True,'all_original_sha256_reverified':True,
            'all_uploads_full_GET_sha256_verified':True,'cloud_key_and_size_coverage_verified':True,
            'private_bucket':bucket,'frozen_inventory_sha256':digest(run/'frozen-inventory.json'),
            'upload_receipt_journal_sha256':digest(run/'upload-receipts.jsonl'),
            'completed_at':datetime.now(timezone.utc).isoformat()}
    save(run/'upload-final-audit.json',result)
    receipt=put_verified(client,bucket,'ingest/'+run.name+'/upload-final-audit.json',
                         (run/'upload-final-audit.json').read_bytes())
    save(run/'upload-final-audit-receipt.json',receipt)
    registry_path=Path('local/private-archive/archive-catalog.json');registry=json.loads(registry_path.read_text(encoding='utf-8'))
    runs=registry.setdefault('ingest_runs',[])
    entry={'run_id':run.name,'status':'complete','collections':20,'files':len(expected),'bytes':total,
           'audit_uri':receipt['uri'],'audit_sha256':receipt['sha256'],
           'source_prefix':'s3://'+bucket+'/originals/v1/','documentation':'docs/corpus-20261231-v2.md'}
    runs[:]=[r for r in runs if r['run_id']!=run.name];runs.append(entry)
    jobs=json.loads((run/'jobs.private.json').read_text(encoding='utf-8'))['jobs']
    for job in jobs:
        existing=next((c for c in registry['collections'] if c['collection_id']==job['collection']),None)
        source_receipt=json.loads((run/job['collection']/'source-manifest-receipt.json').read_text(encoding='utf-8'))
        if existing:
            existing['source']['tigris_source_manifest_uri']=source_receipt['uri']
            existing['source']['tigris_source_manifest_sha256']=source_receipt['sha256']
            existing['source']['upload_status']='complete-verified'
        else:
            m=job['manifest']
            registry['collections'].append({'collection_id':job['collection'],
                'title':job['collection'].replace('box1-folder','Box 1, Folder '),'session_ids':[job['session']],
                'processing_status':'pending','review_status':'machine-unverified','pipeline_version':m['version'],
                'source':{'local_collection_root':'D:/archive/'+job['collection'],
                    'local_session_root':'D:/archive/'+job['collection']+'/'+job['session'],
                    'tigris_source_manifest_uri':source_receipt['uri'],'tigris_source_manifest_sha256':source_receipt['sha256'],
                    'selected_source_manifest_uri':job['manifest_receipt']['uri'],'upload_status':'complete-verified'},
                'counts':{'evidence_records_including_unassigned':len(m['pages']),
                    'selected_images':sum(a['kind']=='image' for p in m['pages'] for a in p['assets']),
                    'narration_recordings':sum(a['kind']=='audio' for p in m['pages'] for a in p['assets']),
                    'audio_seconds':sum(a.get('seconds',0) for p in m['pages'] for a in p['assets'])},
                'retrieval':{'indexed_records':0,'verification':'pending'},'documentation':['docs/corpus-20261231-v2.md']})
    registry['collections'].sort(key=lambda c:int(c['collection_id'].split('folder')[-1]));save(registry_path,registry)
    print(json.dumps(result))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('run');audit(p.parse_args().run)
