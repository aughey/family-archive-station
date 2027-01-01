"""Supervised completion controller for the explicitly dispatched Box-one batch."""
import json
from pathlib import Path
import subprocess
import time

from batch import save, work
from finish_batch import finish

BASE = Path('/home/sprite/archive-analyst')
ROOT = BASE / 'results/box1-folder1-v1'


def stop_worker():
    result = subprocess.run(['sprite-env', 'services', 'stop', 'box1-enrichment'], capture_output=True, text=True)
    if result.returncode:
        info = subprocess.run(['sprite-env', 'services', 'get', 'box1-enrichment'], capture_output=True, text=True, check=True)
        state = json.loads(info.stdout).get('state', {}).get('status')
        if state not in ('stopped', 'exited', 'completed'):
            raise RuntimeError('Could not stop the task worker; state: ' + str(state))


def run():
    complete = ROOT / 'completion-control.json'
    if complete.exists() and json.loads(complete.read_text(encoding='utf-8')).get('phase') == 'complete':
        return
    deadline = time.monotonic() + 10800
    manifest = json.loads((BASE / 'box1-folder1-manifest.json').read_text(encoding='utf-8'))
    expected_documents = {p['page'].split('/')[1] for p in manifest['pages'] if p['page'].startswith('documents/')}
    while time.monotonic() < deadline:
        if (ROOT / 'box-receipt.json').exists() and (ROOT / 'status.json').exists():
            status = json.loads((ROOT / 'status.json').read_text(encoding='utf-8'))
            all_saved = all((ROOT / 'documents' / (document + '.json')).exists() for document in expected_documents)
            if (ROOT / 'pass-complete.json').exists() or all_saved or status['phase'] in ('complete', 'partial'):
                break
        time.sleep(15)
    else:
        save(complete, {'phase': 'blocked', 'reason': 'Main batch did not finish within three hours'})
        return
    save(complete, {'phase': 'finalizing'})
    # Stop only this task's finite worker after it has durably published its first package.
    stop_worker()
    status = json.loads((ROOT / 'status.json').read_text(encoding='utf-8'))
    if status['phase'] not in ('complete', 'partial'):
        status['phase'] = 'partial'
        save(ROOT / 'status.json', status)
    for attempt in range(6):
        status = json.loads((ROOT / 'status.json').read_text(encoding='utf-8'))
        if not status['errors']:
            break
        history_path = ROOT / 'retry-history.json'
        history = json.loads(history_path.read_text(encoding='utf-8')) if history_path.exists() else []
        history.append({'attempt': attempt + 1, 'errors': status['errors'], 'recorded_at_unix': time.time()})
        save(history_path, history)
        if any(e.get('type') == 'ModelAllowanceExceeded' for e in status['errors']):
            save(complete, {'phase': 'waiting-for-codex-allowance', 'retry_after_seconds': 900, 'attempt': attempt + 1})
            time.sleep(900)
        elif attempt >= 2:
            break
        save(complete, {'phase': 'retrying-incomplete-tasks', 'attempt': attempt + 1})
        work(BASE / 'box1-folder1-manifest.json', BASE / 'connection.json', ROOT)
    for attempt in range(3):
        try:
            finish(ROOT, BASE / 'results/box1-folder1-unassigned', BASE / 'connection.json')
            save(complete, {'phase': 'complete'})
            return
        except Exception as error:
            save(complete, {'phase': 'retrying-finalization', 'attempt': attempt + 1, 'error': type(error).__name__})
            if attempt == 2:
                save(complete, {'phase': 'blocked', 'error': type(error).__name__})
                raise
            time.sleep(20)


if __name__ == '__main__':
    run()
