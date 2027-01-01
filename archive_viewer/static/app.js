const status = document.querySelector('#status');
const content = document.querySelector('#content');
const breadcrumbs = document.querySelector('#breadcrumbs');
let root;
let view = 0;
let updateCurrentPage = () => {};
function element(tag, text, parent) { const node = document.createElement(tag); if (text) node.textContent = text; if (parent) parent.append(node); return node; }
function label(name) { return name.replace(/^document-0*/, 'Document ').replace(/^page-0*/, 'Page ').replace(/^session-/, 'Capture '); }
async function api(path, options) {
  const response = await fetch(path, {cache:'no-store', ...options});
  if (!response.ok) throw new Error(response.status === 401 ? 'Open the private link you were sent. It may have expired or been revoked.' : 'This part of the archive is temporarily unavailable. Please try again.');
  return response.json();
}
function photograph(image, parent, pageName) {
  const figure = element('figure', '', parent);
  const link = element('a', '', figure); link.href = `/api/files/${image.id}`; link.target = '_blank'; link.rel = 'noreferrer';
  const img = element('img', '', link); img.src = link.href; img.loading = 'lazy'; img.decoding = 'async'; img.alt = 'Photograph of ' + label(pageName);
  img.addEventListener('load', () => updateCurrentPage());
  img.addEventListener('error', () => { if (!figure.querySelector('.image-error')) element('p', 'This photograph is not available yet. Try Refresh shortly.', figure).className = 'image-error'; });
}
async function documentPages(pages, current, title) {
  const ordered = [...pages].sort((a,b) => a.name.localeCompare(b.name, undefined, {numeric:true}));
  const nav = element('nav', '', content); nav.className = 'page-nav'; nav.setAttribute('aria-label', 'Document pages');
  const reader = element('div', '', content); reader.className = 'document-reader';
  const sections = ordered.map(page => {
    const section = element('section', '', reader); section.className = 'document-page'; section.id = 'page-' + page.id;
    const button = element('button', label(page.name), nav); button.onclick = () => section.scrollIntoView({behavior:'smooth', block:'start'});
    element('h3', label(page.name), section);
    const body = element('div', '', section); body.setAttribute('aria-busy', 'true');
    element('p', 'Loading photograph…', body).className = 'page-message';
    return {page, section, button, body};
  });
  updateCurrentPage = () => {
    if (current !== view || !sections.length) return;
    const middle = window.innerHeight / 2;
    const nearest = sections.reduce((best, entry) => {
      const bounds = entry.section.getBoundingClientRect();
      const distance = middle < bounds.top ? bounds.top - middle : middle > bounds.bottom ? middle - bounds.bottom : 0;
      return !best || distance < best.distance ? {entry, distance} : best;
    }, null).entry;
    sections.forEach(entry => { if (entry === nearest) entry.button.setAttribute('aria-current','page'); else entry.button.removeAttribute('aria-current'); });
  };
  updateCurrentPage();
  status.textContent = `${title} · ${pages.length} ${pages.length === 1 ? 'page' : 'pages'} · Photographs in page order`;
  let next = 0;
  async function load() {
    while (next < sections.length && current === view) {
      const entry = sections[next++];
      try {
        const result = await api(`/api/pages/${entry.page.id}`);
        if (current !== view) return;
        entry.body.replaceChildren();
        if (result.image) photograph(result.image, entry.body, entry.page.name);
        else element('p', 'No photograph is available for this page. If an import is running, use Refresh to check again.', entry.body).className = 'page-message';
      } catch (error) {
        if (current !== view) return;
        entry.body.replaceChildren(); element('p', error.message, entry.body).className = 'page-message';
      } finally { entry.body.removeAttribute('aria-busy'); }
    }
  }
  await Promise.all(Array.from({length: Math.min(3, sections.length)}, load));
  if (current === view) updateCurrentPage();
}
window.addEventListener('scroll', () => requestAnimationFrame(() => updateCurrentPage()), {passive:true});
window.addEventListener('resize', () => updateCurrentPage());
async function show(id) {
  const current = ++view;
  updateCurrentPage = () => {};
  window.scrollTo(0, 0);
  status.textContent = 'Opening…'; content.replaceChildren(); breadcrumbs.replaceChildren();
  try {
    const folder = await api(`/api/folders/${id}`);
    if (current !== view) return;
    for (const ancestor of folder.ancestors) {
      if (['pages','documents'].includes(ancestor.name)) continue;
      const b = element('button', ancestor.id === root ? 'All documents' : label(ancestor.name), breadcrumbs); b.onclick = () => show(ancestor.id);
    }
    element('span', label(folder.name), breadcrumbs);
    const heading = element('h2', label(folder.name), content);
    const refresh = element('button', 'Refresh', content); refresh.onclick = () => show(id);
    const folders = folder.entries.filter(x => x.type === 'folder' && !['logs','monitor','captures','keyboard','unassigned','audio'].includes(x.name));
    const pagesFolder = folders.find(x => x.name === 'pages');
    if (pagesFolder) {
      const listing = await api(`/api/folders/${pagesFolder.id}`);
      if (current !== view) return;
      const pages = listing.entries.filter(x => x.type === 'folder' && /^page-\d+$/.test(x.name));
      if (!pages.length) { status.textContent = 'This document’s pages are still uploading. Try Refresh shortly.'; return; }
      await documentPages(pages, current, label(folder.name)); return;
    }
    if (folders.some(x => /^page-\d+$/.test(x.name))) {
      const document = [...folder.ancestors].reverse().find(x => /^document-\d+$/.test(x.name));
      const title = document ? label(document.name) : 'Document'; heading.textContent = title;
      await documentPages(folders.filter(x => /^page-\d+$/.test(x.name)), current, title); return;
    }
    if (folders.some(x => ['previews','images'].includes(x.name)) || /^page-\d+$/.test(folder.name)) {
      await documentPages([folder], current, label(folder.name)); return;
    }
    if (folders.length === 1 && (folders[0].name === 'documents' || folders[0].name.startsWith('session-'))) { await show(folders[0].id); return; }
    const grid = element('div', '', content); grid.className = 'folders';
    for (const child of folders) { const button = element('button', label(child.name), grid); element('small', child.name.startsWith('document-') ? 'View all pages →' : 'Open folder →', button); button.onclick = () => show(child.id); }
    for (const image of folder.entries.filter(x => /\.(png|jpe?g)$/i.test(x.name))) photograph(image, content, image.name);
    for (const item of folder.entries.filter(x => /\.pdf$/i.test(x.name))) { const p = element('p', '', content); const a = element('a', item.name, p); a.href = `/api/files/${item.id}`; a.target = '_blank'; a.rel = 'noreferrer'; }
    status.textContent = folder.entries.length ? 'Read-only · Refresh to see newly uploaded files.' : 'This folder is waiting for files to finish uploading. Try Refresh shortly.';
  } catch (error) { if (current === view) status.textContent = error.message; }
}
(async () => {
  try {
    const token = location.hash.slice(1);
    if (token) history.replaceState(null, '', '/');
    const access = token ? await api('/api/open', {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({token})}) : await api('/api/access');
    root = access.root_id; document.title = access.title + ' · Family Archive'; document.querySelector('h1').textContent = access.title;
    await show(root);
  } catch (error) { status.textContent = error.message; }
})();
