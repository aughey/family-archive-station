"""Bounded active Sprite exec: keep the batch awake and report completion."""
import argparse
import json
from pathlib import Path
import time


def watch(root, seconds):
    root = Path(root)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        status = json.loads((root / 'status.json').read_text(encoding='utf-8'))
        controller = json.loads((root / 'completion-control.json').read_text(encoding='utf-8')) if (root / 'completion-control.json').exists() else {}
        saved = len([x for x in (root / 'documents').glob('document-*.json') if '.raw.' not in x.name])
        print(json.dumps({'phase': status['phase'], 'saved_documents': saved,
                          'controller': controller.get('phase', 'waiting'), 'errors': len(status['errors'])}), flush=True)
        if controller.get('phase') == 'complete':
            return 0
        if controller.get('phase') == 'blocked':
            return 2
        time.sleep(30)
    return 3


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root')
    parser.add_argument('--seconds', type=int, default=5400)
    args = parser.parse_args()
    raise SystemExit(watch(args.root, args.seconds))
