"""Build a source-linked social research catalog from completed batch artifacts."""
import argparse
import csv
import hashlib
import json
from pathlib import Path


def build(root):
    root = Path(root)
    manifest = json.loads((root / 'source-manifest.json').read_text(encoding='utf-8'))
    analyses = {}
    candidates = []
    for file in sorted((root / 'documents').glob('document-*.json')):
        if '.raw.' in file.name:
            continue
        result = json.loads(file.read_text(encoding='utf-8'))
        analyses.update({p['page']: p for p in result['pages']})
        for number, angle in enumerate(result['social_story_angles'], 1):
            candidates.append({'candidate_id': f"{result['document_id']}-{number:02}",
                               'document': result['document_id'], 'angle': angle,
                               'status': 'needs-human-review', 'analysis_file': file.relative_to(root).as_posix(),
                               'review_questions': ' | '.join(result['review_questions'])})
    rows = []
    for page in manifest['pages']:
        audio = [a for a in page['assets'] if a['kind'] == 'audio']
        image = next((a for a in page['assets'] if a['kind'] == 'image'), None)
        texts, low_confidence = [], 0
        for asset in audio:
            file = root / 'transcripts' / (asset['sha256'] + '.json')
            if file.exists():
                transcript = json.loads(file.read_text(encoding='utf-8'))
                texts.append(transcript['transcript'])
                low_confidence += sum(w.get('confidence', 1) < 0.8 for w in transcript['words'])
        analysis = analyses.get(page['page'], {})
        rows.append({'collection': manifest['collection'], 'session': manifest['session'], 'page': page['page'],
                     'image_source': image['path'] if image else '', 'image_sha256': image['sha256'] if image else '',
                     'audio_sources': ' | '.join(a['path'] for a in audio),
                     'audio_sha256': ' | '.join(a['sha256'] for a in audio),
                     'audio_seconds': sum(a.get('seconds', 0) for a in audio),
                     'narration_transcript': '\n'.join(texts), 'low_confidence_words': low_confidence,
                     'visible_description': analysis.get('visible_description', ''),
                     'image_transcription': analysis.get('image_transcription', ''),
                     'names_dates_places': analysis.get('names_dates_places', ''),
                     'uncertainties': analysis.get('uncertainties', ''),
                     'capture_warnings': ' | '.join(page['warnings'] + page['capture_reasons']),
                     'analysis_status': ('machine-unverified' if analysis else
                                         'unassigned-narration' if page['page'].startswith('unassigned/') else 'pending'),
                     'publication_status': 'needs-human-review'})
    for filename, records in [('page-catalog.csv', rows), ('story-candidates.csv', candidates)]:
        if records:
            with (root / filename).open('w', newline='', encoding='utf-8-sig') as stream:
                writer = csv.DictWriter(stream, fieldnames=list(records[0]))
                writer.writeheader()
                # Prevent spreadsheet formulas from being evaluated when untrusted source text starts with a formula character.
                writer.writerows({k: "'" + v if isinstance(v, str) and v.lstrip().startswith(('=', '+', '-', '@')) else v
                                  for k, v in record.items()} for record in records)
    overview = ['# ' + manifest['collection'] + '/' + manifest['session'] + ': social research handoff', '',
                f"{len(rows)} page records; {sum(bool(r['image_source']) for r in rows)} selected images; "
                f"{len(analyses)} analyzed page records; {len(candidates)} story candidates.", '',
                'Start with page-catalog.csv for source text and metadata, story-candidates.csv for editorial planning, '
                'review.md for document context, and transcripts/ for word times and recognition confidence.', '',
                'Narration is testimony. Image readings are machine transcriptions. Neither establishes historical '
                'facts by itself. Verify names, dates and quotations against the original before using them publicly. '
                'Review personal information, living-person consent and rights for each selected publication.', '',
                'The original acquisition session reported ' + str(manifest['session_outcome']) + '. '
                'Missing photographs and incomplete capture windows remain visible in the catalog.', '',
                '## Candidate story backlog', '']
    for candidate in candidates:
        overview += ['### ' + candidate['candidate_id'], '', candidate['angle'], '',
                     'Source: `' + candidate['analysis_file'] + '`. Review: ' + candidate['review_questions'], '']
    (root / 'SOCIAL-RESEARCH.md').write_text('\n'.join(overview), encoding='utf-8')
    artifacts = []
    for file in sorted(root.rglob('*')):
        if file.is_file() and (file.parent.name in ('transcripts', 'documents') or file.parent == root):
            if (file.suffix in ('.json', '.md', '.csv') and '.raw.' not in file.name
                    and file.name not in ('artifact-manifest.json', 'completion-control.json', 'pass-complete.json')
                    and not file.name.endswith('receipt.json')):
                artifacts.append({'path': file.relative_to(root).as_posix(), 'bytes': file.stat().st_size,
                                  'sha256': hashlib.sha256(file.read_bytes()).hexdigest()})
    (root / 'artifact-manifest.json').write_text(json.dumps({'artifacts': artifacts}, indent=2) + '\n', encoding='utf-8')
    return {'pages': len(rows), 'analyzed_pages': len(analyses), 'story_candidates': len(candidates)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root')
    args = parser.parse_args()
    print(json.dumps(build(args.root)))
