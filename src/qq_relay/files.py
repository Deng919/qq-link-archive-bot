import re
import logging
from pathlib import Path
from .network import download
from .store import RelayError

log = logging.getLogger(__name__)


class Files:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self.root = (settings.data_dir / 'files').resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, fid, suffix='.bin'):
        if not isinstance(fid, str) or not re.fullmatch('[0-9a-f]{32}', fid):
            raise RelayError('invalid_file_id')
        path = self.root / (fid + suffix)
        if path.is_symlink() or path.resolve().parent != self.root:
            raise RelayError('invalid_file_path')
        return path

    def fetch(self, row):
        row = self.store.claim_file(row['file_id'])
        if row is None: return
        fid = row['file_id']
        part, target = self.path(fid, '.part'), self.path(fid)
        try:
            download(row['url'], part, min(row['size'], self.settings.file_limit))
            size = part.stat().st_size
            if size > min(row['size'], self.settings.file_limit):
                raise ValueError('file_too_large')
            part.replace(target)
            self.store.finish_file(fid, 'ready', size=size)
        except Exception as exc:
            self.store.finish_file(fid, 'failed', error='download_failed:' + type(exc).__name__)
        finally:
            part.unlink(missing_ok=True)

    def ready_path(self, fid):
        row = self.store.file(fid)
        if row['state'] == 'expired':
            raise RelayError('file_expired', 410)
        if row['state'] != 'ready':
            raise RelayError('file_not_ready', 409, state=row['state'], transfer_error=row['error'])
        path = self.path(fid)
        if not path.is_file():
            raise RelayError('file_missing', 410)
        return path, row

    def recover(self):
        """Reconcile only our UUID cache entries while the instance lock is held."""
        for path in self.root.iterdir():
            if path.is_symlink() or not path.is_file() or not re.fullmatch(r'[0-9a-f]{32}\.(part|bin)', path.name):
                continue
            keep = False
            if path.suffix == '.bin':
                try: keep = self.store.file(path.stem)['state'] == 'ready'
                except RelayError: pass
            if not keep: path.unlink(missing_ok=True)

    def cleanup(self):
        deleted = []
        for fid in self.store.cleanup():
            try:
                self.path(fid).unlink(missing_ok=True)
                self.path(fid, '.part').unlink(missing_ok=True)
                deleted.append(fid)
            except OSError as exc:
                # Windows readers may hold the file open. Keep its quota until
                # a later maintenance pass can actually remove the bytes.
                log.warning('Cache cleanup deferred (%s)', type(exc).__name__)
        self.store.release_files(deleted)
