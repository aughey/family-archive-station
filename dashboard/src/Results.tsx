import React, { useEffect, useState } from 'react';

type Metadata = { url: string | null; value: Record<string, unknown> | null } | null;
type Asset = { name: string; url: string; preview_url?: string; metadata: Metadata };
type Page = { id: string; metadata: Metadata; capture: Metadata; images: Asset[]; audio: Asset[] };
type Document = { id: string; metadata: Metadata; pages: Page[] };
type Inventory = { session: Metadata; documents: Document[] };

function Raw({ label, data }: { label: string; data: Metadata }) {
  return data ? <details className="raw"><summary>{label}</summary>{data.url && <a href={data.url} target="_blank" rel="noreferrer">Open JSON</a>}<pre>{JSON.stringify(data.value, null, 2) ?? 'Metadata unavailable'}</pre></details> : null;
}

export function Results() {
  const [data, setData] = useState<Inventory | null>(null);
  const [failed, setFailed] = useState(false);
  const [documentId, setDocumentId] = useState('');
  const [pageId, setPageId] = useState('');
  const [frameName, setFrameName] = useState('');
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController;
    async function refresh() {
      controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 5000);
      try {
        const response = await fetch('archive/index.json', { cache: 'no-store', signal: controller.signal });
        if (!response.ok) throw new Error('Results unavailable');
        const next: Inventory = await response.json();
        if (!Array.isArray(next.documents)) throw new Error('Invalid results');
        if (active) { setData(next); setFailed(false); }
      } catch { if (active) setFailed(true); }
      finally { clearTimeout(timeout); if (active) timer = setTimeout(refresh, 5000); }
    }
    void refresh();
    return () => { active = false; clearTimeout(timer); controller?.abort(); };
  }, []);
  const document = data?.documents.find(item => item.id === documentId) ?? data?.documents[0];
  const page = document?.pages.find(item => item.id === pageId) ?? document?.pages[0];
  const frame = page?.images.find(item => item.name === frameName) ?? page?.images[0];
  return <div className="results">
    <div className="results-heading"><h2>Session results</h2><span className="quiet">{data ? `${data.documents.length} documents · ${data.documents.reduce((sum, item) => sum + item.pages.length, 0)} pages` : 'Loading saved evidence…'}</span></div>
    {failed && <p className="warnings" role="alert">Could not refresh results. Start the session viewer with python -m station.monitor --session PATH. {data && 'Showing the last loaded inventory.'}</p>}
    {data?.documents.length === 0 && <section className="results-empty">No documents in this session yet. Document capture begins when keypad 0 is pressed. Older continuous sessions have no document/page structure.</section>}
    {!!data?.documents.length && <div className="results-layout">
      <section className="result-list"><div className="panel-heading"><h2>Documents</h2></div><nav aria-label="Captured documents">{data.documents.map(item => <button type="button" key={item.id} aria-current={document?.id === item.id ? 'true' : undefined} onClick={() => { setDocumentId(item.id); setPageId(''); setFrameName(''); }}><strong>{item.id}</strong><small>{item.pages.length} pages</small></button>)}</nav></section>
      <section className="result-list"><div className="panel-heading"><h2>Pages</h2></div><nav aria-label="Document pages">{document?.pages.map(item => <button type="button" key={item.id} aria-current={page?.id === item.id ? 'true' : undefined} onClick={() => { setPageId(item.id); setFrameName(''); }}><strong>{item.id}</strong><small>{item.images.length} frames · {item.audio.length} audio files</small><small>{String(item.metadata?.value?.state ?? 'Metadata unavailable')}</small></button>)}</nav></section>
      <section className="page-results"><div className="panel-heading"><h2>{document?.id} / {page?.id ?? 'No pages yet'}</h2></div>
        {page && <>
          <p className="result-description">{String(page.metadata?.value?.orientation ?? 'No capture orientation')} · {String(page.metadata?.value?.started_at ?? 'No start timestamp')}</p>
          {frame ? <><div className="saved-preview"><img key={frame.url} src={frame.preview_url ?? frame.url} alt={`${document?.id}, ${page.id}, frame ${frame.name}`} /></div><div className="frame-controls"><label>Captured frame <select value={frame.name} onChange={event => setFrameName(event.target.value)}>{page.images.map(item => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label><a href={frame.url} target="_blank" rel="noreferrer">Open original image</a></div><Raw label="Image metadata" data={frame.metadata}/></> : <p className="results-empty">No finalized images for this page. Narration and metadata are shown below when available.</p>}
          <div className="narration"><h2>Page narration</h2>{page.audio.length ? page.audio.map(item => <div key={item.url}><p><a href={item.url} target="_blank" rel="noreferrer">{item.name}</a></p><audio controls preload="none" src={item.url}/><Raw label="Audio metadata" data={item.metadata}/></div>) : <p>No finalized audio yet.</p>}</div>
          <Raw label="Page metadata" data={page.metadata}/><Raw label="Capture manifest" data={page.capture}/>
        </>}
        <Raw label="Document metadata" data={document?.metadata ?? null}/>
      </section>
    </div>}
    <Raw label="Session metadata" data={data?.session ?? null}/>
    <p className="footnote">Refreshes every 5 seconds. Files appear after their sidecars are published. Pages without photographs remain visible.</p>
  </div>;
}
