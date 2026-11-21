"""Synthetic-only tests. No WeChat imports, disk databases or fixture files.

Run: D:\\CodexTools\\python\\Scripts\\python.exe -B test-receive-adapter.py
SQLite survives adapter reopen via a shared in-memory keeper. File I/O uses
BytesIO and synthetic directory/stat/handle results, never the host filesystem.
"""
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import sqlite3
import stat
import unittest
from unittest.mock import patch
from xml.sax.saxutils import escape


SOURCE = Path(__file__).resolve().parents[1] / 'src' / 'qq_relay' / 'wechat_native' / 'receive.py'
if SOURCE.exists():
    spec = importlib.util.spec_from_file_location("receive_adapter", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ReceiveAdapter = module.ReceiveAdapter
else:
    module = None
    ReceiveAdapter = None

CONNECT = sqlite3.connect
ACCOUNT = os.path.normcase(os.path.abspath(r"D:\Cache\Synthetic-Receive-Account"))
USER = "synthetic-peer"


class SQLiteDBDouble:
    """Actual SQLite shards, replica 1.2.10 callback and row conversion contract."""
    def __init__(self):
        self.account_dir = ACCOUNT
        self.shards = {}
        self.labels = {}
        self.queries = []
        self.reverse = False

    def add_shard(self, label):
        conn = CONNECT(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute("""CREATE TABLE Msg_synthetic (
            local_id INTEGER PRIMARY KEY, local_type INTEGER, real_sender_id INTEGER,
            create_time INTEGER, message_content TEXT, source TEXT,
            packed_info_data BLOB, compress_content BLOB, server_id INTEGER,
            sort_seq INTEGER)""")
        conn.execute("PRAGMA query_only=ON")
        self.shards[label] = conn
        self.labels[id(conn)] = label

    def add(self, shard, local_id, seq, content="synthetic", local_type=1, server_id=None):
        conn = self.shards[shard]
        conn.execute("PRAGMA query_only=OFF")
        conn.execute("INSERT INTO Msg_synthetic VALUES (?, ?, 7, 1795219200, ?, 'src', ?, NULL, ?, ?)",
                     (local_id, local_type, content, b"packed", server_id or 1000 + local_id, seq))
        conn.commit()
        conn.execute("PRAGMA query_only=ON")

    def _run_msg_query(self, user, build):
        self.queries.append(user)
        if user != USER:
            return None
        items = list(self.shards.items())
        if self.reverse:
            items.reverse()
        return build([(conn, "Msg_synthetic") for _, conn in items]) if items else None

    def _shard_label(self, conn):
        return self.labels[id(conn)]

    def _shard_maps(self, tables):
        return {self._shard_label(conn): {7: "sender-" + self._shard_label(conn)}
                for conn, _ in tables}

    def _msg_row_to_dict(self, row, maps):
        return {"local_id": row["local_id"], "type": "synthetic-type",
                "sender_id": row["real_sender_id"],
                "sender_username": maps[row["shard"]][7],
                "create_time": row["create_time"], "content": row["message_content"],
                "sort_seq": row["sort_seq"], "shard": row["shard"]}

    def close(self):
        for conn in self.shards.values():
            conn.close()


def file_xml(title="sample.bin", size="3", md5="900150983cd24fb0d6963f7d28e17f72", kind="6"):
    return (f"<msg><appmsg><title>{escape(title)}</title><type>{kind}</type>"
            f"<appattach><totallen>{size}</totallen></appattach>"
            f"<md5>{md5}</md5></appmsg></msg>")


class SyntheticFiles:
    """Low-level filesystem boundary; real adapter parsing, paths and hashing run."""
    def __init__(self, entries=None, reparse=None, final=None):
        self.root = os.path.join(ACCOUNT, "msg", "file")
        self.entries = {os.path.join(self.root, name): data for name, data in (entries or {}).items()}
        self.reparse = set(reparse or ())
        self.final = final
        self.reads = []

    def walk(self, root, **kwargs):
        root = os.path.normpath(root)
        if os.path.commonpath((root, self.root)) != self.root:
            raise AssertionError("filesystem traversal escaped synthetic file root")
        directories = {self.root}
        for filename in self.entries:
            parent = os.path.dirname(filename)
            while parent.startswith(self.root):
                directories.add(parent)
                if parent == self.root:
                    break
                parent = os.path.dirname(parent)
        def visit(directory):
            dirs = sorted(os.path.basename(d) for d in directories
                          if d != directory and os.path.dirname(d) == directory)
            files = sorted(os.path.basename(f) for f in self.entries if os.path.dirname(f) == directory)
            yield directory, dirs, files
            for name in dirs:  # honors caller pruning of dirs[:]
                yield from visit(os.path.join(directory, name))
        yield from visit(root)

    def lstat(self, path):
        path = os.fspath(path)
        is_file = path in self.entries
        return type("SyntheticStat", (), {
            "st_mode": (stat.S_IFLNK if path in self.reparse else stat.S_IFREG if is_file else stat.S_IFDIR),
            "st_file_attributes": 0x400 if path in self.reparse else 0,
            "st_size": len(self.entries[path]) if is_file else 0})()

    def open(self, path, mode="r", **kwargs):
        path = os.fspath(path)
        if mode != "rb" or path not in self.entries:
            raise AssertionError("unexpected file access: " + path)
        self.reads.append(path)
        source = io.BytesIO(self.entries[path])
        source.name = path
        return source

    def handle_path(self, source):
        return self.final or source.name


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        self.assertIsNotNone(ReceiveAdapter, "ReceiveAdapter is not implemented")
        self.db = SQLiteDBDouble()
        self.db.add_shard("a.db")
        self.addCleanup(self.db.close)
        self.uri = f"file:receive-state-{id(self)}?mode=memory&cache=shared"
        self.keeper = CONNECT(self.uri, uri=True)
        self.addCleanup(self.keeper.close)
        self.adapters = []
        self.addCleanup(self.close_adapters)
        # Only state connection creation is replaced; all SQL/transactions are real.
        def connect(path, *args, **kwargs):
            self.assertEqual(os.fspath(path), "synthetic-state.sqlite")
            return CONNECT(self.uri, *args, uri=True, **kwargs)
        self.patcher = patch.object(module.sqlite3, "connect", side_effect=connect)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def close_adapters(self):
        for adapter in self.adapters:
            adapter.close()

    def adapter(self):
        adapter = ReceiveAdapter(self.db, "synthetic-state.sqlite")
        self.adapters.append(adapter)
        return adapter

    def poll_files(self, xml=None, local_type=49, files=None):
        self.db.add("a.db", 1, 1, xml if xml is not None else file_xml(), local_type)
        fs = files or SyntheticFiles()
        with patch.object(module.os, "walk", fs.walk), \
             patch.object(module.os, "lstat", fs.lstat), \
             patch.object(module, "open", fs.open, create=True), \
             patch.object(module, "_opened_path", fs.handle_path, create=True):
            return self.adapter().poll(USER, include_history=True)[0], fs

    def test_same_seq_pagination_never_truncates(self):
        for local_id, seq in [(9, 6), (5, 5), (2, 5), (8, 5), (1, 4)]:
            self.db.add("a.db", local_id, seq)
        adapter = self.adapter()
        pages = [adapter.poll(USER, limit=2, include_history=True) for _ in range(4)]
        self.assertEqual([[m["local_id"] for m in p] for p in pages], [[1, 2], [5, 8], [9], []])

    def test_cross_shard_duplicate_ids_and_stable_merge(self):
        self.db.add_shard("b.db")
        for shard in ("a.db", "b.db"):
            self.db.add(shard, 1, 5)
            self.db.add(shard, 2, 5)
        adapter = self.adapter()
        got = []
        for _ in range(5):
            self.db.reverse = not self.db.reverse
            got.extend(adapter.poll(USER, limit=1, include_history=True))
        self.assertEqual([(m["local_id"], m["shard"]) for m in got],
                         [(1, "a.db"), (1, "b.db"), (2, "a.db"), (2, "b.db")])
        self.assertEqual([m["sender_username"] for m in got],
                         ["sender-a.db", "sender-b.db", "sender-a.db", "sender-b.db"])

    def test_restart_keeps_cursor_and_dedup(self):
        self.db.add("a.db", 1, 5)
        first = self.adapter()
        self.assertEqual(len(first.poll(USER, include_history=True)), 1)
        first.close()
        second = self.adapter()
        self.assertEqual(second.poll(USER, include_history=True), [])
        self.db.add("a.db", 2, 5)
        self.assertEqual([m["local_id"] for m in second.poll(USER)], [2])
        # Replay an old row after a cursor rewind: persisted dedup still suppresses it.
        self.keeper.execute("UPDATE cursors SET sort_seq=0, local_id=0")
        self.keeper.commit()
        self.assertEqual(second.poll(USER), [])

    def test_bootstrap_tail_and_per_user_scope(self):
        self.db.add("a.db", 4, 10)
        self.db.add("a.db", 7, 10)
        adapter = self.adapter()
        self.assertEqual(adapter.poll(USER), [])
        self.db.add("a.db", 8, 10)
        self.assertEqual([m["local_id"] for m in adapter.poll(USER)], [8])
        self.assertEqual(adapter.poll("other-synthetic-peer"), [])
        self.assertEqual(self.db.queries, [USER, USER, "other-synthetic-peer"])

    def test_new_shard_after_bootstrap_is_not_skipped(self):
        adapter = self.adapter()
        self.assertEqual(adapter.poll(USER), [])
        self.db.add_shard("b.db")
        self.db.add("b.db", 1, 5)
        self.assertEqual([m["shard"] for m in adapter.poll(USER)], ["b.db"])

    def test_binding_rejects_reopen_and_live_account_switch(self):
        adapter = self.adapter()
        self.db.account_dir += "-other"
        with self.assertRaises(ValueError):
            adapter.poll(USER)
        with self.assertRaises(ValueError):
            self.adapter()
        self.assertEqual(self.db.queries, [])

    def test_binding_is_hash_without_account_plaintext(self):
        self.adapter()
        snapshot = "\n".join(self.keeper.iterdump())
        canonical = os.path.normcase(os.path.realpath(os.path.abspath(ACCOUNT)))
        self.assertIn(hashlib.sha256(canonical.encode("utf-8")).hexdigest(), snapshot)
        self.assertNotIn("synthetic-receive-account", snapshot.casefold())

    def test_preserves_raw_type_server_id_and_metadata(self):
        self.db.add("a.db", 1, 1, local_type=(6 << 32) | 49, content=file_xml(), server_id=987654321)
        with patch.object(module.os, "walk", return_value=iter(())), \
             patch.object(module.os, "lstat", SyntheticFiles().lstat):
            message = self.adapter().poll(USER, include_history=True)[0]
        self.assertEqual(message["rawlocal_type"], (6 << 32) | 49)
        self.assertEqual(message["server_id"], 987654321)
        self.assertEqual(message["metadata"]["packed_info_data"], b"packed")
        self.assertEqual(message["metadata"]["source"], "src")

    def test_conversion_failure_rolls_back_cursor_and_dedup(self):
        self.db.add("a.db", 1, 1)
        self.db.add("a.db", 2, 2)
        adapter = self.adapter()
        convert = self.db._msg_row_to_dict
        def fail_second(row, maps):
            if row["local_id"] == 2:
                raise RuntimeError("synthetic conversion failure")
            return convert(row, maps)
        with patch.object(self.db, "_msg_row_to_dict", side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                adapter.poll(USER, include_history=True)
        self.assertEqual([m["local_id"] for m in adapter.poll(USER, include_history=True)], [1, 2])

    def test_state_write_failure_rolls_back_entire_poll(self):
        self.db.add("a.db", 1, 1)
        adapter = self.adapter()
        self.keeper.execute("""CREATE TRIGGER synthetic_failure BEFORE INSERT ON cursors
            BEGIN SELECT RAISE(ABORT, 'synthetic failure'); END""")
        self.keeper.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            adapter.poll(USER, include_history=True)
        self.assertEqual(self.keeper.execute("SELECT count(*) FROM seen").fetchone()[0], 0)
        self.keeper.execute("DROP TRIGGER synthetic_failure")
        self.keeper.commit()
        self.assertEqual(len(adapter.poll(USER, include_history=True)), 1)

    def test_shard_query_error_does_not_advance_other_shards(self):
        self.db.add("a.db", 1, 1)
        self.db.add_shard("b.db")
        self.db.shards["b.db"].execute("PRAGMA query_only=OFF")
        self.db.shards["b.db"].execute("DROP TABLE Msg_synthetic")
        adapter = self.adapter()
        with self.assertRaises(sqlite3.DatabaseError):
            adapter.poll(USER, include_history=True)
        self.assertEqual(self.keeper.execute("SELECT count(*) FROM cursors").fetchone()[0], 0)

    def test_missing_shard_label_rejected(self):
        self.db.labels[id(self.db.shards["a.db"])] = ""
        with self.assertRaises(ValueError):
            self.adapter().poll(USER)

    def test_invalid_poll_arguments(self):
        adapter = self.adapter()
        for user, limit in [("", 1), (None, 1), (USER, 0), (USER, -1), (USER, True), (USER, 1.5)]:
            with self.subTest(user=user, limit=limit), self.assertRaises(ValueError):
                adapter.poll(user, limit=limit)
        self.assertEqual(self.db.queries, [])

    def test_local_file_requires_matching_size_and_hash(self):
        fs = SyntheticFiles({os.path.join("2026-11", "sample.bin"): b"abc"})
        message, _ = self.poll_files(files=fs)
        self.assertEqual(message["file"]["status"], "local")
        self.assertEqual(message["file"]["size"], 3)
        self.assertEqual(message["file"]["md5"], "900150983cd24fb0d6963f7d28e17f72")
        self.assertEqual(message["file"]["path"], os.path.join(fs.root, "2026-11", "sample.bin"))

    def test_wrong_size_or_hash_remains_pending(self):
        for data in (b"ab", b"abd"):
            with self.subTest(data=data):
                self.set_new_state()
                message, _ = self.poll_files(files=SyntheticFiles({"sample.bin": data}))
                self.assertEqual(message["file"]["status"], "pending")
                self.assertNotIn("path", message["file"])

    def set_new_state(self):
        self.db.shards["a.db"].execute("PRAGMA query_only=OFF")
        self.db.shards["a.db"].execute("DELETE FROM Msg_synthetic")
        self.db.shards["a.db"].commit()
        for table in ("cursors", "seen", "users"):
            exists = self.keeper.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone()
            if exists:
                self.keeper.execute(f"DELETE FROM {table}")
        self.keeper.commit()

    def test_missing_file_and_missing_integrity_metadata_pending(self):
        for xml in (file_xml(), file_xml().replace("<md5>900150983cd24fb0d6963f7d28e17f72</md5>", "")):
            self.set_new_state()
            message, _ = self.poll_files(xml=xml)
            self.assertEqual(message["file"]["status"], "pending")

    def test_filename_traversal_and_windows_special_paths_rejected(self):
        for name in ("../sample.bin", r"..\sample.bin", r"C:\sample.bin", "/sample.bin",
                     r"\\server\sample.bin", "sample.bin:stream", "..", "sample.bin.", "NUL.txt"):
            with self.subTest(name=name):
                self.set_new_state()
                message, fs = self.poll_files(xml=file_xml(title=name), files=SyntheticFiles({"sample.bin": b"abc"}))
                self.assertEqual(message["file"]["status"], "pending")
                self.assertEqual(message["file"]["reason"], "invalid_metadata")
                self.assertEqual(fs.reads, [])

    def test_dtd_entity_oversize_duplicate_and_nested_xml_rejected(self):
        bad = ["<!DOCTYPE msg [<!ENTITY x 'abc'>]>" + file_xml(),
               "<!ENTITY x SYSTEM 'file:///D:/outside'>" + file_xml(),
               file_xml(title="x" * (2 * 1024 * 1024)),
               file_xml(size="-1"), file_xml(md5="wrong"),
               file_xml().replace("<type>6</type>", "<type>6</type><type>6</type>"),
               file_xml().replace("sample.bin</title>", "<b>sample.bin</b></title>")]
        for xml in bad:
            with self.subTest(prefix=xml[:45]):
                self.set_new_state()
                message, fs = self.poll_files(xml=xml)
                self.assertEqual(message["file"]["reason"], "invalid_metadata")
                self.assertEqual(fs.reads, [])

    def test_only_49_type6_is_file(self):
        for raw_type, xml in [(1, file_xml()), ((5 << 32) | 49, file_xml()),
                              (49, file_xml(kind="5")),
                              (49, "<msg><quote>" + file_xml() + "</quote></msg>")]:
            with self.subTest(raw_type=raw_type):
                self.set_new_state()
                message, fs = self.poll_files(xml=xml, local_type=raw_type)
                self.assertNotIn("file", message)
                self.assertEqual(fs.reads, [])

    def test_numeric_collision_filename_matches_hash(self):
        message, _ = self.poll_files(files=SyntheticFiles({"sample.bin": b"abd", "sample(1).bin": b"abc"}))
        self.assertEqual(message["file"]["status"], "local")
        self.assertTrue(message["file"]["path"].endswith("sample(1).bin"))

    def test_reparse_root_parent_or_file_never_read(self):
        root = os.path.join(ACCOUNT, "msg", "file")
        relative = os.path.join("2026-11", "sample.bin")
        for reparse in (os.path.join(ACCOUNT, "msg"), root,
                        os.path.join(root, "2026-11"), os.path.join(root, relative)):
            with self.subTest(reparse=reparse):
                self.set_new_state()
                message, fs = self.poll_files(files=SyntheticFiles({relative: b"abc"}, reparse=[reparse]))
                self.assertEqual(message["file"]["status"], "pending")
                self.assertEqual(fs.reads, [])

    def test_open_handle_escape_is_rejected_before_content_read(self):
        class ForbiddenRead(io.BytesIO):
            def read(self, *args):
                raise AssertionError("read escaped file")
        fs = SyntheticFiles({"sample.bin": b"abc"}, final=os.path.join(ACCOUNT, "outside.bin"))
        def opened(path, mode):
            source = ForbiddenRead(b"abc")
            source.name = path
            return source
        fs.open = opened
        message, _ = self.poll_files(files=fs)
        self.assertEqual(message["file"]["status"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=2)
