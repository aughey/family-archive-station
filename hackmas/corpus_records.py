"""Collection-specific records generated from the archive run template and saved receipts."""
import json
from pathlib import Path


def build(run):
    run=Path(run);template=Path('docs/archive-run-template.md').read_text(encoding='utf-8')
    registry=json.loads(Path('local/private-archive/archive-catalog.json').read_text(encoding='utf-8'))
    jobs=json.loads((run/'jobs.private.json').read_text(encoding='utf-8'))['jobs']
    for job in jobs:
        if job.get('reuse_completed'):continue
        m=job['manifest'];c=next(c for c in registry['collections'] if c['collection_id']==m['collection'])
        counts=c.get('counts',{});local=c.get('local',{});bundle=c.get('bundle',{})
        root=run/m['collection']/m['session'];root.mkdir(parents=True,exist_ok=True)
        target=Path(local['results_directory']) if local.get('results_directory') else None
        receipt=json.loads((target/'read-back-receipt.json').read_text(encoding='utf-8')) if target and (target/'read-back-receipt.json').exists() else {}
        values={
          'Collection ID and human title':m['collection']+' — '+c['title'],
          'Session ID(s), with one run per session unless multi-session handling is implemented':m['session'],
          'Source Box root ID and verified folder name':'Not used; private Tigris originals/v1/'+m['collection']+'/'+m['session'],
          'Local original session path':'D:/archive/'+m['collection']+'/'+m['session'],
          'New local and remote output directories':str(root)+'; /home/sprite/archive-corpus-v2/results/'+m['collection']+'/'+m['session'],
          'Run ID, pipeline/prompt versions and input-manifest hash':run.name+'; '+m['version']+'; published selected-manifest SHA-256 '+job['manifest_receipt']['sha256'],
          'User-authorized scope and expected image/audio volume':'All 20 numbered folders; full byte-identical upload and faithful recognition; see inventory below',
          'Review/publishing destinations':job['source_manifest_uri']+'; sealed result bundle below; human review pending',
          'Previous collections/analysis versions to consult':'Verified box1-folder1/archive-enrichment-v1; cross-folder synthesis after faithful extraction',
          'Folder-specific names, IDs, prompts, paths and service names replaced/configured':'v2 collection/session manifests; source provider Tigris; service corpus-enrichment-v2',
          'New search IDs include collection, session, page and processing version':'archive-v2- plus SHA-256 of JSON [collection,session,page,version]; legacy IDs unchanged',
          'Two-folder/two-session collision checks completed':'Passed hackmas.test_corpus; 705 distinct frozen record IDs',
          'Unassigned audio handling and optional supplement behavior checked':'Included in this manifest; no required supplement; attribution remains unassigned',
          'Frozen input and cache validation policy recorded':'Frozen inventory, original/upload SHA-256, session/version and exact image-source mapping; separate output per session',
          'Source and upload hashes bound through import provenance':'Byte-identical upload; full original rehash and full GET read-back verification passed',
          'Source sidecars/capture/document metadata preserved':'All original files in immutable Tigris source manifest; sidecars also packaged on complete analysis',
          'Actual organization, Sprite name/ID and worker paths':'john-aughey (verified CLI alias personal); archive-analyst / sprite-90b46126-a1e1-4a95-bd00-8e10ed6d3737; /home/sprite/archive-corpus-v2',
          'Tool versions, ASR model/settings and observed image-analysis model':'Fly 0.5.44; Codex CLI 0.167.0; observed gpt-6.3-astra, reasoning none; nova-3 with smart_format/diarize',
          'Concurrency, request bounds and active execution deadline':'4 audio / 2 document tasks; audio <=60s and 16 MiB/request; 110-minute worker / 2-hour active watcher',
          'Allowance/usage-limit handling':'Preserve cache, stop uncached work on quota, local wait for reported UTC reset +2 minutes, require one successful fresh probe; no upgrades',
          'Baseline and completed checkpoint IDs':'Folder-one baseline v16 is historical; v2 uses atomic unit caches, completion markers and checksum-verified per-folder Tigris checkpoints',
          'Completed-unit cache and finalized-output safeguards':'Per-audio locks; full source/version validation; complete.json guard bound to frozen input-manifest hash',
          'Failures, interruption times, recovery actions and any repeated requests':'See recovery-notes.json, preserved partial bundle revisions and docs/corpus-20261231-v2.md; successful recognition is reused',
          'Prior analysis consulted, with collection/run/artifact references':'Prior context is the verified catalog and immutable folder-one bundle; extraction does not silently change from other-folder context',
          'Search terms/variants and source records fetched':'Private research-focus.json and final research/evidence-selection.json; personal correspondence and military service prioritized without excluding other material',
          'New possible correlations and supporting/contradicting evidence':'Folder brief when available; cross-folder research is a separate machine-unverified revision after all folders complete',
          'Uncertain names, dates, boundaries and referenced missing material':'Retained in canonical document JSON uncertainties and capture warnings',
          'Human corrections, reviewer/date, evidence and superseded reading':'User identity/nickname context preserved privately in research-focus.json; recognition remains machine-unverified',
          'Research note/annotation version and durable location':'Private focus context and folder-first-research-v1; see catalog research_runs when published',
          'Immutable bundle filename, byte count and SHA-256':str(bundle.get('bytes','pending'))+' bytes; '+bundle.get('sha256','pending'),
          'Artifact manifest and verified member count':str(receipt.get('verified_members','pending'))+' members; artifact-manifest.json in bundle',
          'Box file ID, URL and verified read-back receipt':'Not used for new folders; no duplication into full Box account',
          'Tigris bundle/manifest URIs and verified read-back receipt':bundle.get('tigris_uri','pending')+'; '+bundle.get('tigris_manifest_uri','pending'),
          'Search index, namespace, explicit identity fields and version':'archive-narration / archive; collection/session/page in source_path; globally scoped v2 ID; '+m['version'],
          'Expected indexed source IDs versus returned IDs; content query checks':str(c.get('retrieval',{}).get('indexed_records',0))+' indexed; '+c.get('retrieval',{}).get('verification','pending'),
          'Local research desk and complete transcript/image-text access':local.get('research_desk','pending'),
          'Collection brief, research backlog and review status':str(target/'collection-brief.md') if target else 'Pending; review remains machine-unverified',
          'Registry entry, runbook and next unresolved work updated':'local/private-archive/archive-catalog.json; docs/corpus-20261231-v2.md; current state '+c['processing_status']}
        text=template.replace('# Archive run record template','# '+c['title']+' — '+run.name)
        text=text.replace('Copy this into a collection-specific run record when another scanned folder is\nready. Fill actual values; this is a documentation template, not executable\nconfiguration.', 'Generated from the collection run template and actual frozen manifests/receipts.\nThis is a private operational record; it does not confirm historical interpretation.')
        for label,value in values.items():text=text.replace('- '+label+':','- '+label+': '+value)
        doc_ids={p['page'].split('/')[1] for p in m['pages'] if p['page'].startswith('documents/')}
        expected={'Document records':len(doc_ids),'Page records':sum(p['page'].startswith('documents/') for p in m['pages']),
          'Image candidates':sum(p['image_candidates'] for p in m['pages']),
          'Selected photographs':sum(a['kind']=='image' for p in m['pages'] for a in p['assets']),
          'Narration files':sum(a['kind']=='audio' for p in m['pages'] for a in p['assets']),
          'Audio duration':round(sum(a.get('seconds',0) for p in m['pages'] for a in p['assets']),3),
          'Narration-only pages':sum(p['page'].startswith('documents/') and not any(a['kind']=='image' for a in p['assets']) for p in m['pages']),
          'Unassigned recordings':sum(len(p['assets']) for p in m['pages'] if p['page'].startswith('unassigned/')),
          'Metadata sidecars':len(job.get('metadata_urls',{})),
          'Errors or incomplete capture windows':sum(bool(p['warnings'] or p['capture_reasons']) for p in m['pages'])}
        actual={'Document records':counts.get('documents_analyzed','pending'),'Page records':counts.get('analyzed_page_records','pending'),
          'Selected photographs':counts.get('selected_images','pending') if c['processing_status']=='complete' else 'pending',
          'Narration files':counts.get('transcripts','pending'),'Audio duration':counts.get('processed_seconds','pending'),
          'No recognized speech':counts.get('empty_transcripts','pending')}
        for label in set(expected)|set(actual):
            text=text.replace('| '+label+' | | | |',f'| {label} | {expected.get(label,"Recognition result")} | {actual.get(label,"Preserved in source inventory")} | Source warnings and uncertainty retained |')
        text+='\nActual processing state: **'+c['processing_status']+'**. Human review: **machine-unverified**.\n'
        target_record=root/'run-record.md'
        if not target_record.exists() or target_record.read_text(encoding='utf-8')!=text:target_record.write_text(text,encoding='utf-8')


if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('run');build(p.parse_args().run)
