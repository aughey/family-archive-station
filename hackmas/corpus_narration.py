"""Complete narration independently when image-model allowance is unavailable."""
import argparse
import json
from pathlib import Path

from hackmas.batch import work, save
from hackmas.corpus_worker import audit, download, package


def run(queue_path,base,state_path):
    import fcntl
    base=Path(base);base.mkdir(parents=True,exist_ok=True)
    with (base/'worker.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Image worker is active; do not run concurrent output writers')
        jobs=json.loads(Path(queue_path).read_text(encoding='utf-8'))['jobs']
        finished=[]
        for job in jobs:
            if job.get('reuse_completed'):continue
            root=base/job['collection']/job['session']
            if (root/'complete.json').exists():
                finished.append(job['collection']);continue
            root.mkdir(parents=True,exist_ok=True)
            manifest_path=root/'source-manifest.json'
            if manifest_path.exists() and json.loads(manifest_path.read_text(encoding='utf-8'))!=job['manifest']:
                raise ValueError('Manifest changed within versioned run')
            save(manifest_path,job['manifest'])
            def fetch(asset):
                return download(root/'inputs',asset['path'],job['input_urls'][asset['path']],asset['sha256'])
            work(manifest_path,state_path,root,images=False,fetch_asset=fetch,publish_box=False)
            status=audit(root,job['manifest'])
            missing=[e for e in status['errors'] if e.get('error') in ('missing transcript','audio coverage or identity')]
            if missing:
                save(base/'narration-status.json',{'phase':'blocked','collection':job['collection'],'errors':missing})
                raise ValueError('Narration coverage incomplete; successful results preserved')
            status['recognition_stage']='narration-complete';save(root/'status.json',status)
            package(root,job,status)
            finished.append(job['collection'])
            save(base/'narration-status.json',{'phase':'processing','completed_collections':finished,
                 'note':'Narration complete for listed collections; image analysis may still be pending'})
            print(json.dumps({'event':'narration-complete','collection':job['collection'],
                              'transcripts':status['transcripts'],'seconds':status['processed_seconds']}),flush=True)
        save(base/'narration-status.json',{'phase':'complete','completed_collections':finished,
             'note':'All new-folder narration is saved. Reuse existing folder-one narration; image work has separate status.'})


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--queue',required=True);p.add_argument('--output',required=True);p.add_argument('--state',required=True)
    a=p.parse_args();run(a.queue,a.output,a.state)
