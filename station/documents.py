"""Document/page state and keypad actions shared by image and audio capture."""
import json
import os
import shutil
import threading

from .common import sync_dir, write_json


def remove_pending_page(session, context, durable):
    """Remove only the current session's explicitly identified pending page."""
    root = (session/'documents').resolve()
    expected = root/context['document_id']/'pages'/context['page_id']
    page = (session/context['directory']).resolve()
    if page != expected or not page.is_relative_to(root):
        raise ValueError('pending page directory escapes its document/session')
    if page.exists():
        shutil.rmtree(page)
        sync_dir(page.parent, durable)


class DocumentSession:
    def __init__(self, session, config, clock, boundary, error, capture=None):
        self.session, self.config, self.clock = session, config, clock
        self.boundary, self.error = boundary, error
        self.capture = capture
        self.lock = threading.RLock()
        self.root = session/'documents'
        self.root.mkdir(exist_ok=True)
        if any(self.root.iterdir()):
            raise FileExistsError('new document workflow requires an empty documents directory')
        self.journal = (self.root/'events.jsonl').open('xb')
        sync_dir(self.root, config['durable'])
        self.document_number = self.page_number = self.captures = 0
        self.document = self.page = self.context = None
        self.event_sequence = 0
        self._snapshot = self._metrics()

    @staticmethod
    def _context(document, page):
        return dict(document_id=f'document-{document:06}', page_id=f'page-{page:06}',
                    document_number=document, page_number=page,
                    directory=f'documents/document-{document:06}/pages/page-{page:06}')

    def _write(self, relative, value):
        write_json(self.session/relative, value, self.config['durable'])

    def _record(self, action, event, stamp, **details):
        self.event_sequence += 1
        record = dict(sequence=self.event_sequence, action=action, timestamp=self.clock.utc(stamp),
                      clock_ns=stamp, clock_id='CLOCK_BOOTTIME', key_event=event, **details)
        self.journal.write((json.dumps(record)+'\n').encode())
        self.journal.flush()
        if self.config['durable']:
            os.fsync(self.journal.fileno())

    def _rotation(self, orientation):
        defaults = {'landscape': 0, 'portrait': 90}
        return self.config.get('documents', {}).get(orientation+'_rotation_degrees', defaults[orientation])

    def _close_page(self, stamp, reason, orientation=None):
        if self.page is None:
            return
        self.page.update(ended_at=self.clock.utc(stamp), end_clock_ns=stamp, state=reason)
        if orientation:
            self.page.update(orientation=orientation, rotation_degrees=self._rotation(orientation))
        self._write(self.context['directory']+'/page.json', self.page)

    def _open_page(self, stamp, notify=True):
        self.page_number += 1
        document_id = f'document-{self.document_number:06}'
        page_id = f'page-{self.page_number:06}'
        directory = f'documents/{document_id}/pages/{page_id}'
        self.context = dict(document_id=document_id, page_id=page_id, document_number=self.document_number,
                            page_number=self.page_number, directory=directory)
        self._snapshot = self._metrics()
        for sub in ('audio', 'images', 'previews'):
            (self.session/directory/sub).mkdir(parents=True, exist_ok=True)
        self.page = dict(schema_version=1, **self.context, started_at=self.clock.utc(stamp),
                         start_clock_ns=stamp, clock_id='CLOCK_BOOTTIME', ended_at=None,
                         state='open', orientation=None, rotation_degrees=None)
        self._write(directory+'/page.json', self.page)
        self.document['page_count'] = self.page_number
        self._write(f'documents/{document_id}/document.json', self.document)
        if notify:
            self.boundary(dict(self.context), stamp)

    def _discard_page(self, stamp):
        if self.page is None:
            return
        # Audio owns deletion during rotation: its held PCM may still be writing
        # this directory. Do not write page metadata after sending the boundary.
        self.document['page_count'] = self.page_number-1
        self._record('discard_pending_page', None, stamp, target=dict(self.context),
                     reason='no_capture_requested')
        self.page = None

    def handle(self, event, stamp):
        """Return a frozen capture target, then advance narration to the next page."""
        if event['event'] != 'pressed' or event['key_code'] not in (82, 79, 80):
            return None
        with self.lock:
            if event['key_code'] == 82:  # keypad zero: new document, page one
                target = self._context(self.document_number+1, 1)
                self.boundary(dict(target, discard_previous=True), stamp)
                self._discard_page(stamp)
                if self.document:
                    self.document.update(ended_at=self.clock.utc(stamp), state='closed')
                    self._write(f'documents/document-{self.document_number:06}/document.json', self.document)
                self.document_number += 1
                self.page_number = 0
                self.document = dict(schema_version=1, document_id=f'document-{self.document_number:06}',
                                     started_at=self.clock.utc(stamp), start_clock_ns=stamp,
                                     clock_id='CLOCK_BOOTTIME', ended_at=None, state='open', page_count=0)
                self._open_page(stamp, notify=False)
                self._record('new_document', event, stamp, target=dict(self.context))
                return None
            if self.context is None:
                self._record('capture_rejected', event, stamp, reason='press keypad 0 to start a document first')
                self.error('page capture rejected: press keypad 0 to start a document first')
                return None
            orientation = 'landscape' if event['key_code'] == 79 else 'portrait'
            target = dict(self.context, orientation=orientation,
                          rotation_degrees=self._rotation(orientation))
            # Broadcast before filesystem metadata work. Acquisition can select
            # the history immediately, and audio can split its held PCM blocks.
            if self.capture:
                self.capture(event, stamp, target)
            self.boundary(self._context(self.document_number, self.page_number+1), stamp)
            self._close_page(stamp, 'capture_requested', orientation)
            self.captures += 1
            self._record('capture_page', event, stamp, target=target)
            # The page being photographed is frozen above. Narration from this
            # exact key timestamp belongs to the newly opened next page.
            self._open_page(stamp, notify=False)
            return target

    def _metrics(self):
        return dict(document_workflow=True, documents_started=self.document_number,
                        current_document=self.context['document_id'] if self.context else None,
                        current_page=self.context['page_id'] if self.context else None,
                        current_document_number=self.document_number, current_page_number=self.page_number,
                    pages_capture_requested=self.captures)

    def metrics(self):
        # Reading status must never wait for metadata I/O on the input thread.
        return dict(self._snapshot)

    def close(self, stamp):
        """Close metadata after the audio worker has stopped and drained."""
        with self.lock:
            try:
                if self.page is not None:
                    remove_pending_page(self.session, self.context, self.config['durable'])
                    self._discard_page(stamp)
                if self.document:
                    self.document.update(ended_at=self.clock.utc(stamp), state='closed')
                    self._write(f'documents/document-{self.document_number:06}/document.json', self.document)
            finally:
                self.journal.close()
