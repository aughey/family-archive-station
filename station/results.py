"""Read-only inventory of published document/page evidence."""
import json
from urllib.parse import quote


def read_metadata(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def inventory(session):
    session = session.resolve()

    def url(path):
        # Never expose files reached through links outside the selected session.
        try:
            path.resolve().relative_to(session)
        except ValueError:
            return None
        return 'archive/files/' + quote(path.relative_to(session).as_posix(), safe='/')

    def metadata(path):
        return {'url': url(path), 'value': read_metadata(path)} if path.is_file() and url(path) else None

    def assets(folder, suffixes):
        result = []
        for path in sorted(folder.glob('*')):
            sidecar = path.with_suffix('.json')
            if path.suffix.lower() not in suffixes or not path.is_file() or not url(path):
                continue
            # A binary without its finalized sidecar is still in progress.
            if not sidecar.is_file() or not url(sidecar):
                continue
            result.append(dict(name=path.name, url=url(path), metadata=metadata(sidecar)))
        return result

    documents = []
    for folder in sorted((session/'documents').glob('document-*')):
        if not folder.is_dir() or not url(folder):
            continue
        pages = []
        for page in sorted((folder/'pages').glob('page-*')):
            if not page.is_dir() or not url(page):
                continue
            images = assets(page/'images', {'.png', '.jpg', '.jpeg'})
            previews = {item['name'].rsplit('.', 1)[0]: item for item in assets(page/'previews', {'.jpg', '.jpeg'})}
            for image in images:
                image['preview_url'] = previews.get(image['name'].rsplit('.', 1)[0], {}).get('url')
            pages.append(dict(id=page.name, metadata=metadata(page/'page.json'),
                              capture=metadata(page/'capture.json'), images=images,
                              audio=assets(page/'audio', {'.wav'})))
        documents.append(dict(id=folder.name, metadata=metadata(folder/'document.json'), pages=pages))
    return dict(session=metadata(session/'session.json'), documents=documents)
