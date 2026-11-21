"""Independent receive experiment for an already-bound replica 1.2.10 db.

No WeChat/UI imports, discovery, login, download, threads or CLI side effects.
Use on the thread owning db: adapter = ReceiveAdapter(db, absolute_state_path);
adapter.poll(user, limit=200, include_history=False) -> list[dict].

First poll of each user bootstraps every current shard to its greatest
(sort_seq, local_id), returning []. include_history=True on that first poll
reads existing rows instead. Later polls resume saved cursors; this flag never
rewinds them. Newly appearing shards are read from their beginning.

Per-shard order is (sort_seq, local_id); merge order adds shard as the final
tie breaker. Shard names and local_ids must remain stable and each shard must
append increasing pairs. Late inserts *behind* its cursor are outside this
experiment's contract. A successful poll commits before returning: callers
needing crash-safe downstream delivery must add their own acknowledgement/outbox.

Only the state SQLite is written. It stores a SHA256 account-path binding,
user/shard cursors and row identities, never message bodies or account paths.
Files are reported as pending/local, with no download or copy. Local status
requires both declared length and MD5; pending files are not re-emitted later.
close() releases only the state connection, never the caller's db.
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
import xml.etree.ElementTree as ET


def _canonical(path):
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _opened_path(source):
    """Resolve the actual opened handle before reading any file content.

    Windows-only by design: fail closed on unsupported platforms rather than
    treating a pre-open path check as protection against junction replacement.
    """
    if os.name != "nt":
        raise OSError("local file verification requires Windows handle paths")
    import ctypes
    from ctypes import wintypes
    import msvcrt

    function = ctypes.WinDLL("kernel32", use_last_error=True).GetFinalPathNameByHandleW
    function.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
    function.restype = wintypes.DWORD
    buffer = ctypes.create_unicode_buffer(32768)
    count = function(msvcrt.get_osfhandle(source.fileno()), buffer, len(buffer), 0)
    if not count or count >= len(buffer):
        raise OSError("cannot resolve file handle")
    path = buffer.value
    if path.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path[8:]
    return path[4:] if path.startswith("\\\\?\\") else path


class ReceiveAdapter:
    def __init__(self, db, state_path):
        self.db = db
        path = os.fspath(db.account_dir)
        if not path or not os.path.isabs(path):
            raise ValueError("db.account_dir must be an already-bound absolute path")
        self._account_dir = _canonical(path)
        self._binding = hashlib.sha256(self._account_dir.encode("utf-8")).hexdigest()
        self._file_root = os.path.join(self._account_dir, "msg", "file")
        self._state = sqlite3.connect(state_path)
        try:
            with self._state:
                self._state.execute("BEGIN IMMEDIATE")
                self._state.execute("CREATE TABLE IF NOT EXISTS binding (id INTEGER PRIMARY KEY CHECK(id=1), sha256 TEXT NOT NULL)")
                row = self._state.execute("SELECT sha256 FROM binding WHERE id=1").fetchone()
                if row and row[0] != self._binding:
                    raise ValueError("state belongs to another account")
                self._state.execute("INSERT OR IGNORE INTO binding VALUES (1, ?)", (self._binding,))
                self._state.execute("CREATE TABLE IF NOT EXISTS users (user TEXT PRIMARY KEY)")
                self._state.execute("""CREATE TABLE IF NOT EXISTS cursors (
                    user TEXT, shard TEXT, sort_seq INTEGER NOT NULL, local_id INTEGER NOT NULL,
                    PRIMARY KEY (user, shard))""")
                self._state.execute("""CREATE TABLE IF NOT EXISTS seen (
                    user TEXT, shard TEXT, local_id INTEGER, PRIMARY KEY (user, shard, local_id))""")
                self._check_account()
        except BaseException:
            self.close()
            raise

    def close(self):
        if self._state is not None:
            self._state.close()
            self._state = None

    def _check_account(self):
        if _canonical(self.db.account_dir) != self._account_dir:
            raise ValueError("db.account_dir changed")

    def _save_cursor(self, user, shard, pair):
        self._state.execute("""INSERT INTO cursors VALUES (?, ?, ?, ?)
            ON CONFLICT(user, shard) DO UPDATE SET sort_seq=excluded.sort_seq,
            local_id=excluded.local_id""", (user, shard, *pair))

    def poll(self, user, limit=200, *, include_history=False, sink=None):
        """Return at most limit new rows for this explicit user, atomically saved.

        Dedup identity is (user, shard, local_id), not server_id (which may be 0).
        On a replay, duplicates may consume a page with no output; poll again later.
        Query/convert/state failures propagate with no cursor/dedup advancement.
        """
        if not isinstance(user, str) or not user.strip():
            raise ValueError("user must be a nonempty string")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10000:
            raise ValueError("limit must be an integer between 1 and 10000")
        if not isinstance(include_history, bool):
            raise ValueError("include_history must be bool")
        self._check_account()
        if self._state is None:
            raise ValueError("adapter is closed")
        first = self._state.execute("SELECT 1 FROM users WHERE user=?", (user,)).fetchone() is None
        bootstrap = first and not include_history
        cursors = {r[0]: (r[1], r[2]) for r in self._state.execute(
            "SELECT shard, sort_seq, local_id FROM cursors WHERE user=?", (user,))}

        def build(tables):
            self._check_account()
            rows, labels, tails = [], set(), {}
            for conn, table in tables:
                shard = self.db._shard_label(conn)
                if not shard or shard in labels:
                    raise ValueError("missing or duplicate stable shard label")
                labels.add(shard)
                # Quote identifiers; all data, including shard labels, is bound.
                quoted = '"' + table.replace('"', '""') + '"'
                if bootstrap:
                    tail = conn.execute(f"SELECT sort_seq, local_id FROM {quoted} "
                                        "ORDER BY sort_seq DESC, local_id DESC LIMIT 1").fetchone()
                    if tail is not None:
                        tails[shard] = (tail[0], tail[1])
                    continue
                where, params = "", []
                if shard in cursors:
                    where = "WHERE (sort_seq, local_id) > (?, ?)"
                    params.extend(cursors[shard])
                # Direct SELECT avoids _shard_rows swallowing a shard failure.
                rows.extend(conn.execute(
                    "SELECT local_id, local_type, real_sender_id, create_time, "
                    "message_content, source, packed_info_data, compress_content, "
                    f"server_id, sort_seq, ? AS shard FROM {quoted} {where} "
                    "ORDER BY sort_seq ASC, local_id ASC LIMIT ?",
                    (shard, *params, limit)).fetchall())
            self._check_account()
            return rows, self.db._shard_maps(tables) if not bootstrap else {}, tails

        got = self.db._run_msg_query(user, build)
        self._check_account()
        rows, maps, tails = got if got is not None else ([], {}, {})
        rows.sort(key=lambda row: (row["sort_seq"], row["local_id"], row["shard"]))
        prepared = []
        for row in rows[:limit]:
            shard, local_id = row["shard"], row["local_id"]
            if self._state.execute("SELECT 1 FROM seen WHERE user=? AND shard=? AND local_id=?",
                                   (user, shard, local_id)).fetchone():
                prepared.append((row, None))
                continue
            message = dict(self.db._msg_row_to_dict(row, maps))
            message.update(username=user, rawlocal_type=row["local_type"],
                           server_id=row["server_id"], metadata={
                               "source": row["source"],
                               "packed_info_data": row["packed_info_data"],
                               "compress_content": row["compress_content"]})
            if row["local_type"] in (49, (6 << 32) | 49):
                info = self._file_info(message.get("content"))
                if info is not None: message["file"] = info
            prepared.append((row, message))
        self._check_account()
        with self._state:
            self._state.execute("BEGIN IMMEDIATE")
            current_first = self._state.execute("SELECT 1 FROM users WHERE user=?", (user,)).fetchone() is None
            current_cursors = {r[0]: (r[1], r[2]) for r in self._state.execute(
                "SELECT shard, sort_seq, local_id FROM cursors WHERE user=?", (user,))}
            if current_first != first or current_cursors != cursors:
                raise RuntimeError("receive_cursor_changed")
            for shard, pair in tails.items(): self._save_cursor(user, shard, pair)
            result = []
            for row, message in prepared:
                shard, local_id = row["shard"], row["local_id"]
                inserted = self._state.execute("INSERT OR IGNORE INTO seen VALUES (?, ?, ?)",
                                               (user, shard, local_id)).rowcount
                if inserted and message is not None: result.append(message)
                self._save_cursor(user, shard, (row["sort_seq"], local_id))
            self._state.execute("INSERT OR IGNORE INTO users VALUES (?)", (user,))
            if sink is not None: sink(self._state, result)
            self._check_account()
        return result

    def _safe_path(self, path):
        """Allow only ordinary directories/files below account_dir/msg/file."""
        path = os.path.abspath(path)
        if os.path.commonpath((path, self._file_root)) != self._file_root:
            return False
        current = self._account_dir
        # Include account/msg/file themselves: root junctions must also be rejected.
        parts = [""] + os.path.relpath(path, current).split(os.sep)
        try:
            for part in parts:
                current = os.path.join(current, part) if part else current
                entry = os.lstat(current)
                if stat.S_ISLNK(entry.st_mode) or getattr(entry, "st_file_attributes", 0) & 0x400:
                    return False
            return os.path.commonpath((_canonical(path), self._file_root)) == self._file_root
        except (OSError, ValueError):
            return False

    def _local_file(self, title, size, md5):
        if not self._safe_path(self._file_root):
            return None
        stem, extension = os.path.splitext(title)
        family = re.compile(re.escape(stem) + r"(?:\([1-9][0-9]*\))?" + re.escape(extension))
        for directory, dirs, files in os.walk(self._file_root, followlinks=False):
            if not self._safe_path(directory):
                dirs[:] = []
                continue
            dirs[:] = sorted(name for name in dirs if self._safe_path(os.path.join(directory, name)))
            for name in sorted(files):
                if not family.fullmatch(name):
                    continue
                path = os.path.join(directory, name)
                if not self._safe_path(path):
                    continue
                try:
                    entry = os.lstat(path)
                    if not stat.S_ISREG(entry.st_mode) or entry.st_size != size:
                        continue
                    self._check_account()
                    with open(path, "rb") as source:
                        # Check the opened object, not just the earlier path lookup.
                        actual = _canonical(_opened_path(source))
                        if actual != _canonical(path) or not self._safe_path(actual):
                            continue
                        digest, length = hashlib.md5(), 0
                        while length <= size:
                            block = source.read(min(1024 * 1024, size - length + 1))
                            if not block:
                                break
                            length += len(block)
                            digest.update(block)
                        if length == size and digest.hexdigest() == md5:
                            self._check_account()
                            return path
                except (OSError, ValueError):
                    continue
        return None

    def _file_info(self, content):
        pending = {"status": "pending", "reason": "invalid_metadata"}
        if not isinstance(content, str) or len(content) > 2 * 1024 * 1024:
            return pending
        if re.search(r"<!\s*(?:DOCTYPE|ENTITY)", content, re.I):
            return pending
        # Accept the normal group sender prefix, never embedded quoted cards.
        match = re.fullmatch(r"(?:[^<\r\n]+:\s*)?(<.*)", content.strip(), re.S)
        if not match:
            return pending
        try:
            root = ET.fromstring(match.group(1))
            apps = [root] if root.tag == "appmsg" else root.findall("appmsg") if root.tag == "msg" else []
            if not apps:
                return None
            if len(apps) != 1:
                return pending
            app = apps[0]

            def text(parent, tag, required=False):
                nodes = parent.findall(tag)
                if not nodes and not required:
                    return None
                if len(nodes) != 1 or len(nodes[0]) or not (nodes[0].text or "").strip():
                    raise ValueError("invalid file XML field")
                return nodes[0].text if tag == "title" else nodes[0].text.strip()

            if text(app, "type", True) != "6":
                return None
            title = text(app, "title", True)
            if (title in (".", "..") or title[-1] in ". " or len(title) > 255
                    or any(ord(char) < 32 or char in '/\\:<>"|?*' for char in title)
                    or re.fullmatch(r"(?i)(CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³])(?:\..*)?", title)):
                return pending
            attachments = app.findall("appattach")
            if len(attachments) > 1:
                return pending
            size_text = text(attachments[0], "totallen") if attachments else None
            md5 = text(app, "md5")
            if size_text is not None and (len(size_text) > 19 or not re.fullmatch(r"[0-9]+", size_text)):
                return pending
            if md5 is not None and not re.fullmatch(r"[0-9a-fA-F]{32}", md5):
                return pending
            size = int(size_text) if size_text is not None else None
            info = {"title": title, "size": size, "md5": md5.lower() if md5 else None,
                    "status": "pending", "reason": "missing_integrity"}
            if size is not None and md5:
                path = self._local_file(title, size, md5.lower())
                if path:
                    info.update(status="local", path=path)
                    info.pop("reason")
                else:
                    info["reason"] = "not_found_or_mismatch"
            return info
        except (ET.ParseError, ValueError, OverflowError):
            return pending
