"""Create a self-contained local review browser with existing JPEG previews."""
import argparse
import base64
import csv
import json
from pathlib import Path


def build(root, session):
    root, session = Path(root), Path(session).resolve()
    with (root / 'page-catalog.csv').open(encoding='utf-8-sig') as stream:
        pages = list(csv.DictReader(stream))
    candidates = []
    if (root / 'story-candidates.csv').exists():
        with (root / 'story-candidates.csv').open(encoding='utf-8-sig') as stream:
            candidates = list(csv.DictReader(stream))
    for page in pages:
        page['preview'] = ''
        page['original_url'] = ''
        if page['image_source']:
            original = (session / page['image_source']).resolve()
            if not original.is_relative_to(session):
                raise ValueError('Source image escapes session')
            preview = original.parent.parent / 'previews' / (original.stem + '.jpg')
            if preview.is_file():
                page['preview'] = 'data:image/jpeg;base64,' + base64.b64encode(preview.read_bytes()).decode()
            page['original_url'] = original.as_uri()
    payload = json.dumps({'pages': pages, 'candidates': candidates}, ensure_ascii=False).replace('<', '\\u003c')
    template = '''<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Box 1 · Folder 1 — Research desk</title><style>
:root{font:16px/1.55 system-ui,sans-serif;color:#20372f;background:#f6f3ea}*{box-sizing:border-box}body{margin:0}header{padding:44px max(5vw,20px) 24px;border-bottom:1px solid #cad0bf;background:#e6ecde}h1{font:500 clamp(30px,5vw,60px)/1.15 Georgia,serif;margin:12px 0}header p{max-width:850px;margin:12px 0}.eyebrow{letter-spacing:.18em;text-transform:uppercase;font-size:12px;font-weight:700}.stats{display:flex;gap:30px;flex-wrap:wrap;margin:24px 0 8px}.stats b{font:32px Georgia,serif;display:block}.stats span{font-size:13px}.tools{display:flex;gap:12px;flex-wrap:wrap;padding:18px max(5vw,20px);position:sticky;top:0;background:#f6f3eaf7;border-bottom:1px solid #d5d7cb;z-index:1}input,select,button{font:inherit;padding:10px 14px;border:1px solid #9fae9b;border-radius:8px;background:#fffdf7;color:#20372f}input{flex:1;min-width:180px}button{cursor:pointer}button.active{background:#234c3b;color:white}main{padding:24px max(5vw,20px) 60px}.count{font-size:13px;color:#586a5b;margin-bottom:16px}.card{border:1px solid #d0d6c5;border-radius:12px;background:#fffdf8;margin-bottom:18px;overflow:hidden}.card summary{cursor:pointer;padding:18px;display:flex;align-items:center;gap:18px}.thumb{width:100px;height:108px;object-fit:contain;background:#e9e8df;border-radius:6px}.placeholder{display:grid;place-content:center;text-align:center;font-size:12px;color:#6e776c}.title{font-weight:650}.subtitle{font-size:13px;color:#627164}.badge{display:inline-block;margin-top:6px;font-size:11px;padding:3px 8px;background:#f1e6bf;border-radius:20px}.detail{border-top:1px solid #e3e3d9;padding:22px;display:grid;grid-template-columns:minmax(180px,34%) 1fr;gap:26px}.large{max-width:100%;max-height:650px;object-fit:contain;position:sticky;top:100px}.text{white-space:pre-wrap;overflow-wrap:anywhere;font:15px/1.65 Georgia,serif}h3{font-size:12px;letter-spacing:.1em;text-transform:uppercase;margin:24px 0 8px}h3:first-child{margin-top:0}.source{font:12px/1.5 ui-monospace,monospace;overflow-wrap:anywhere;color:#687464}a{color:#275c43}.story{padding:24px}.story h2{font:25px Georgia,serif;margin:0 0 12px}.story p{white-space:pre-wrap}footer{font-size:12px;color:#627164;padding:20px max(5vw,20px)}@media(max-width:650px){.detail{grid-template-columns:1fr}.large{position:static;max-height:350px}.thumb{width:65px;height:80px}.stats{gap:20px}}@media print{.tools{display:none}.detail{display:block}.card{break-inside:avoid}}
</style><header><div class="eyebrow">Family archive · Research desk</div><h1>Box 1. Folder 1.<br>A collection, finding its voice.</h1><p>Read the narration beside the photographed evidence. Explore extracted text, uncertain readings and story possibilities, with a path back to every source.</p><div class="stats" id="stats"></div><p style="font-size:12px">Machine-generated research · Human verification pending · Private local copy</p></header>
<nav class="tools"><input id="query" aria-label="Search archive" placeholder="Search names, places, dates, or words…"><select id="document" aria-label="Filter document"><option value="">All documents</option></select><button id="pagesTab" class="active">Evidence</button><button id="storiesTab">Story desk</button></nav><main><div class="count" id="count"></div><div id="results"></div></main><footer>Existing JPEG previews are embedded. Original-image links open local files on this archive workstation. No external scripts, analytics or network services are used.</footer>
<script id="data" type="application/json">__DATA__</script><script>
const data=JSON.parse(document.getElementById('data').textContent),q=document.getElementById('query'),filter=document.getElementById('document'),results=document.getElementById('results');let mode='pages';
const esc=x=>String(x||'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const doc=p=>p.startsWith('documents/')?p.split('/')[1]:'unassigned';
const docs=[...new Set(data.pages.map(p=>doc(p.page)))];for(const d of docs){const o=document.createElement('option');o.value=d;o.textContent=d;filter.appendChild(o)}
document.getElementById('stats').innerHTML=[[data.pages.length,'evidence records'],[data.pages.filter(p=>p.image_source).length,'photographed pages'],[(data.pages.reduce((s,p)=>s+Number(p.audio_seconds),0)/60).toFixed(1),'minutes of narration'],[data.candidates.length,'story candidates']].map(([n,t])=>`<div><b>${n}</b><span>${t}</span></div>`).join('');
function render(){const query=q.value.toLowerCase(),rows=(mode==='pages'?data.pages:data.candidates).filter(p=>(!filter.value||(mode==='pages'?doc(p.page):p.document)===filter.value)&&(!query||JSON.stringify(p,(k,v)=>['preview','original_url'].includes(k)?undefined:v).toLowerCase().includes(query)));document.getElementById('count').textContent=rows.length+' '+(mode==='pages'?'evidence records':'story candidates');results.innerHTML=rows.map(p=>mode==='pages'?`<details class="card"><summary>${p.preview?`<img class="thumb" loading="lazy" src="${p.preview}" alt="Preview of ${esc(p.page)}">`:'<div class="thumb placeholder">Narration<br>only</div>'}<div><div class="title">${esc(p.page.replace('documents/','').replace('/pages/',' · '))}</div><div class="subtitle">${Number(p.audio_seconds).toFixed(1)} seconds · ${esc(p.names_dates_places.slice(0,150))}</div><span class="badge">Review pending</span></div></summary><div class="detail"><div>${p.preview?`<a href="${esc(p.original_url)}" target="_blank" rel="noopener"><img class="large" src="${p.preview}" alt="Selected capture preview"></a>`:'No photographed image is assigned to this narration.'}<p class="source">${esc(p.image_source)}<br>${esc(p.image_sha256)}</p></div><div><h3>What is visible</h3><div class="text">${esc(p.visible_description||'No image analysis available.')}</div><h3>Text in the image</h3><div class="text">${esc(p.image_transcription||'—')}</div><h3>Narration transcript</h3><div class="text">${esc(p.narration_transcript||'(No speech recognized)')}</div><h3>Uncertain readings</h3><div class="text">${esc(p.uncertainties||'—')}</div><h3>Capture notes</h3><div class="text">${esc(p.capture_warnings||'No capture warnings recorded.')}</div><p class="source">Audio: ${esc(p.audio_sources)}<br>SHA-256: ${esc(p.audio_sha256)}</p></div></div></details>`:`<article class="card story"><div class="eyebrow">${esc(p.document)}</div><h2>${esc(p.candidate_id)}</h2><p>${esc(p.angle)}</p><details><summary>Source and review questions</summary><p>${esc(p.review_questions)}</p><p class="source">${esc(p.analysis_file)}</p></details></article>`).join('')}
q.addEventListener('input',render);filter.addEventListener('change',render);for(const [id,m]of[['pagesTab','pages'],['storiesTab','stories']])document.getElementById(id).onclick=()=>{mode=m;document.getElementById('pagesTab').classList.toggle('active',mode==='pages');document.getElementById('storiesTab').classList.toggle('active',mode==='stories');render()};render();
</script></html>'''
    target = root / 'research-desk.html'
    title = pages[0]['collection'] if pages else session.parent.name
    import html
    template = template.replace('Box 1 · Folder 1', html.escape(title)).replace('Box 1. Folder 1.', html.escape(title))
    target.write_text(template.replace('__DATA__', payload), encoding='utf-8')
    print(target.resolve())
    return target


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root')
    parser.add_argument('--session', required=True)
    args = parser.parse_args()
    build(args.root, args.session)
