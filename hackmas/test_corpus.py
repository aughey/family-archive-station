import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

from hackmas.batch import digest, save, work
from hackmas.corpus_upload import identity, selection
from hackmas.corpus_worker import audit, safe, recover_raw, package, index
from hackmas.corpus_collect import read_staged_bundle


class CorpusTests(unittest.TestCase):
    def fixture(self,root,collection,session,unassigned=False):
        s=root/collection/session
        p=s/'documents/document-000001/pages/page-000001'
        (p/'audio').mkdir(parents=True)
        save(s/'session.json',{'outcome':'complete_with_errors','ended_at':'2026-12-31T00:00:00Z'})
        save(p/'page.json',{})
        targets=[p/'audio/000001.wav']
        if unassigned:targets.append(s/'unassigned/audio/000001.wav')
        for a in targets:
            a.parent.mkdir(parents=True,exist_ok=True)
            with wave.open(str(a),'wb') as w:
                w.setparams((1,2,8000,0,'NONE','not compressed'));w.writeframes(b'\0'*16000)
            save(a.with_suffix('.json'),{})
        files={p.relative_to(s.parent).as_posix():{'sha256':digest(p),'bytes':p.stat().st_size,
               'key':'originals/v1/'+collection+'/'+p.relative_to(s.parent).as_posix()} for p in s.rglob('*') if p.is_file()}
        return s,selection(s,collection,files,'private-bucket')

    def test_two_collections_two_sessions_have_independent_ids_and_destinations(self):
        with tempfile.TemporaryDirectory() as t:
            ids=set()
            for c in ('box1-folder2','box1-folder3'):
                for session in ('session-a','session-b'):
                    root,m=self.fixture(Path(t),c,session,True)
                    self.assertEqual(m['collection'],c);self.assertEqual(m['session'],session)
                    self.assertEqual(len(m['pages']),2)
                    self.assertTrue(m['pages'][0]['source_reference'].startswith(c+'/'+session+'/'))
                    self.assertTrue(m['pages'][0]['assets'][0]['key'].startswith('originals/v1/'+c+'/'+session+'/'))
                    self.assertEqual(m['pages'][1]['page'],'unassigned/audio')
                    self.assertEqual(m['pages'][1]['assets'][0]['seconds'],1)
                    ids.add(m['pages'][0]['record_id'])
            self.assertEqual(len(ids),4)
            self.assertNotEqual(identity('c','s','p','v1'),identity('c','s','p','v2'))

    def test_optional_unassigned_and_faithful_warnings(self):
        with tempfile.TemporaryDirectory() as t:
            _,m=self.fixture(Path(t),'box1-folder2','session-a')
            self.assertEqual(len(m['pages']),1)
            self.assertIn('No finalized page photograph',m['pages'][0]['warnings'])
            self.assertEqual(m['session_outcome'],'complete_with_errors')

    def test_tigris_worker_never_uses_box_and_reuses_valid_cached_results(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t);source,m=self.fixture(base,'box1-folder2','session-a',True)
            manifest=base/'manifest.json';save(manifest,m)
            state=base/'state.json';save(state,{'deepgram_gateway_url':'fixture'})
            out=base/'output'; calls=[]
            def transcribe(*args):
                calls.append('audio')
                return {'transcript':'fixture testimony','words':[],'chunks':[{'seconds':1}],
                        'processed_seconds':1,'total_seconds':1,'truncated':False}
            def model(command,**kwargs):
                raw=Path(command[command.index('-o')+1]);p=m['pages'][0]['page']
                save(raw,{'document_id':'document-000001','summary':'fixture','pages':[{'page':p,'image_source':'',
                    'visible_description':'','image_transcription':'','narration_summary':'fixture','names_dates_places':'',
                    'uncertainties':''}],'social_story_angles':[],'review_questions':[]})
                return subprocess.CompletedProcess(command,0,stdout='',stderr='')
            with patch('hackmas.batch.Box') as box,patch('hackmas.agent.transcribe',side_effect=transcribe),patch('hackmas.batch.subprocess.run',side_effect=model) as codex:
                for _ in range(2):work(manifest,state,out,fetch_asset=lambda a:source/a['path'],publish_box=False)
                box.assert_not_called();self.assertEqual(codex.call_count,1);self.assertEqual(len(calls),1)
            self.assertEqual(audit(out,m)['phase'],'complete')
            # Same relative document numbers cannot reuse another collection's cache.
            altered=dict(m,collection='box1-folder3');save(manifest,altered)
            with patch('hackmas.batch.subprocess.run') as codex:
                with self.assertRaisesRegex(ValueError,'identity changed'):
                    work(manifest,state,out,fetch_asset=lambda a:source/a['path'],publish_box=False)
                codex.assert_not_called()

    def test_path_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as t:
            with self.assertRaises(ValueError):safe(Path(t),'../outside.wav')

    def test_raw_identity_recovery_preserves_readings_and_refuses_wrong_page(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);_,m=self.fixture(root,'box1-folder2','session-a')
            out=root/'out';(out/'documents').mkdir(parents=True);save(out/'source-manifest.json',m)
            original={'document_id':'box1-folder2/session-a/document-000001','pages':[
                {'page':m['pages'][0]['page'],'image_source':'','image_transcription':'[uncertain] café'}]}
            raw=out/'documents/document-000001.raw.json';save(raw,original);before=raw.read_bytes()
            with patch('hackmas.batch.subprocess.run') as model:recover_raw(out,m);model.assert_not_called()
            recovered=json.loads((out/'documents/document-000001.json').read_text(encoding='utf-8'))
            self.assertEqual(recovered['document_id'],'document-000001')
            self.assertEqual(recovered['pages'],original['pages']);self.assertEqual(raw.read_bytes(),before)
            (out/'documents/document-000001.json').unlink()
            original['pages'][0]['page']='documents/document-000002/pages/page-000001';save(raw,original)
            with self.assertRaisesRegex(ValueError,'refused'):recover_raw(out,m)

    def test_package_retains_search_verification_and_excludes_control_receipts(self):
        import zipfile
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            manifest={'collection':'fixture','session':'session-a','session_outcome':'complete','bucket':'private','pages':[]}
            save(root/'source-manifest.json',manifest)
            save(root/'search-receipt.json',{'content_query_verified':True,'verified_ids':0})
            save(root/'complete.json',{'old_control':'excluded'})
            save(root/'box-receipt.json',{'obsolete':'excluded'})
            job={'manifest':manifest,'result_prefix':'fixture','source_manifest_uri':'s3://private/source',
                 'manifest_receipt':{},'evidence_zip_put':'put-zip','result-manifest_json_put':'put-manifest'}
            with patch('hackmas.corpus_worker.request'):
                result=package(root,job,{'phase':'complete'})
            self.assertTrue(result['retrieval']['content_query_verified'])
            with zipfile.ZipFile(root/'evidence.zip') as z:
                self.assertIn('search-receipt.json',z.namelist())
                self.assertNotIn('complete.json',z.namelist());self.assertNotIn('box-receipt.json',z.namelist())

    def test_speech_quota_stops_other_uncached_audio_in_the_pass(self):
        import urllib.error
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);source,m=self.fixture(root,'box1-folder2','session-a',True)
            save(root/'manifest.json',m);save(root/'state.json',{'deepgram_gateway_url':'fixture'})
            denied=urllib.error.HTTPError('fixture',402,'quota',{},None)
            with patch('hackmas.agent.transcribe',side_effect=denied) as transcribe:
                work(root/'manifest.json',root/'state.json',root/'out',images=False,
                     fetch_asset=lambda a:source/a['path'],publish_box=False)
                self.assertEqual(transcribe.call_count,1)
            status=json.loads((root/'out/status.json').read_text(encoding='utf-8'))
            self.assertEqual(status['phase'],'partial')
            self.assertTrue(all(e['type']=='SpeechAllowanceExceeded' for e in status['errors']))

    def test_staging_publication_race_refreshes_manifest_but_never_accepts_bad_hash(self):
        import hashlib,io
        from unittest.mock import Mock
        old={'bundle':{'key':'staging.zip','sha256':hashlib.sha256(b'old').hexdigest(),'bytes':3}}
        new={'bundle':{'key':'staging.zip','sha256':hashlib.sha256(b'new').hexdigest(),'bytes':3}}
        client=Mock();client.get_object.side_effect=[{'Body':io.BytesIO(b'new')},
            {'Body':io.BytesIO(json.dumps(new).encode())},{'Body':io.BytesIO(b'new')}]
        with patch('hackmas.corpus_collect.time.sleep'):
            result,payload=read_staged_bundle(client,'private',old,'manifest.json')
        self.assertEqual(result,new);self.assertEqual(payload,b'new')
        client=Mock();client.get_object.side_effect=lambda **kw:{'Body':io.BytesIO(
            json.dumps(old).encode() if kw['Key']=='manifest.json' else b'corrupt')}
        with patch('hackmas.corpus_collect.time.sleep'):
            with self.assertRaisesRegex(ValueError,'persists'):read_staged_bundle(client,'private',old,'manifest.json')

    def test_index_visibility_retry_preserves_acknowledged_upserts(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);_,manifest=self.fixture(root,'box1-folder2','session-a')
            out=root/'output';(out/'transcripts').mkdir(parents=True)
            asset=manifest['pages'][0]['assets'][0]
            save(out/'transcripts'/(asset['sha256']+'.json'),{'transcript':'fixture testimony'})
            job={'manifest':manifest,'result_prefix':'fixture'}
            uri='s3://private/objects/sha256/fixture'
            hits=[{'_id':'archive-v2-'+p['record_id'],'source_path':p['source_reference'],
                   'run_id':manifest['version'],'transcript_uri':uri} for p in manifest['pages']]
            searches=iter([{'matches':[]},{'matches':hits},{'matches':hits}])
            api=Mock(side_effect=lambda gateway,op,body:next(searches) if op=='search' else {})
            with patch('hackmas.corpus_worker.pinecone',api),patch('hackmas.corpus_worker.time.sleep'):
                index(out,job,{'pinecone_gateway_url':'fixture'},canonical_uri=uri)
                (out/'canonical-index-receipt.json').unlink()
                index(out,job,{'pinecone_gateway_url':'fixture'},canonical_uri=uri)
            self.assertEqual(sum(c.args[1]=='upsert' for c in api.call_args_list),1)
            receipt=json.loads((out/'canonical-index-receipt.json').read_text(encoding='utf-8'))
            self.assertTrue(receipt['canonical_bundle_uri_verified'])


class ResearchPreparationTests(unittest.TestCase):
    def test_confirmed_focus_survives_folder_brief_discovery(self):
        import os
        from hackmas.corpus_research import prepare,prepare_correspondence
        with tempfile.TemporaryDirectory() as t:
            base=Path(t);run=base/'run';run.mkdir()
            confirmed={'grandfather':{'name':'Fixture Person'},'correspondence_priority':{'participants':['Fixture']}}
            save(run/'research-focus.json',confirmed)
            collections=[]
            for number in range(1,21):
                root=run/('prior-folder1' if number==1 else f'folder{number}')
                root.mkdir();save(root/'source-manifest.json',{'session':'session-fixture','pages':[]})
                (root/'collection-brief.md').write_text('Fixture brief',encoding='utf-8')
                (root/'focus-brief-v1.md').write_text('Fixture focused brief',encoding='utf-8')
                collections.append({'collection_id':f'box1-folder{number}','processing_status':'complete',
                    'local':{'results_directory':str(root)},'counts':{},'bundle':{'sha256':'fixture'}})
            save(base/'local/private-archive/archive-catalog.json',{'collections':collections})
            previous=Path.cwd()
            try:
                os.chdir(base);prepare(run,run/'research')
            finally:os.chdir(previous)
            result=json.loads((run/'research/research-input.json').read_text(encoding='utf-8'))
            self.assertEqual(result['focus'],confirmed)
            self.assertEqual(len(result['folders']),20)
            root=run/'folder2'
            page_paths=[f'documents/document-000001/pages/page-{i:06d}' for i in range(1,5)]
            pages=[{'page':p,'assets':[],'warnings':[]} for p in page_paths]
            pages.append({'page':'unassigned/audio','warnings':[],
                'assets':[{'kind':'audio','sha256':'fixture','path':'unassigned/audio/fixture.wav'}]})
            save(root/'source-manifest.json',{'session':'session-fixture','pages':pages})
            save(root/'documents/document-000001.json',{'pages':[
                {'page':p,'image_transcription':'Fixture' if i==1 else 'Unrelated text'}
                for i,p in enumerate(page_paths)]})
            save(root/'transcripts/fixture.json',{'transcript':'Fixture spoken without a page assignment'})
            try:
                os.chdir(base);prepare_correspondence(run,run/'correspondence')
            finally:os.chdir(previous)
            selected=json.loads((run/'correspondence/research-input.json').read_text(encoding='utf-8'))
            refs=[p['reference'] for p in selected['canonical_page_evidence']]
            self.assertEqual(len(refs),4)
            self.assertFalse(any(p.endswith('page-000003') for p in refs))
            self.assertEqual(selected['canonical_page_evidence'][-1]['attribution'],'unassigned')


if __name__=='__main__':unittest.main()
