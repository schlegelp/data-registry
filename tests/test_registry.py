import contextlib
import functools
import http.server
import io
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import registry


def unlock(path):
    """Lift the lock on purpose, to simulate damage (macOS needs both steps)."""
    if registry.IMMUTABLE and hasattr(os, "chflags"):
        os.chflags(path, 0)
    os.chmod(path, 0o644)


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name).resolve()
        registry.ROOT, registry.DATA = base / "reg", base / "reg" / "data"
        self.src = base / "edges.csv"
        self.src.write_text("a,b\n1,2\n")

    def tearDown(self):
        for path in Path(self.tmp.name).rglob("*"):
            if path.is_file():
                unlock(path)
        self.tmp.cleanup()

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = registry.main(list(args))
        return code, out.getvalue()

    def add(self, src=None, key="ds/1/edges", *extra):
        return self.run_cli("add", str(src or self.src), key, "--kind", "download",
                            "--source", "https://example.org/e", "--description", "Edges", *extra)

    def stored(self):
        return registry.DATA / "ds/1/edges/data/edges.csv"

    def test_add_locks_and_passes_check(self):
        self.assertEqual(self.add()[0], 0)
        self.assertTrue(registry.is_locked(self.stored()))
        self.assertTrue(self.src.exists())
        self.assertEqual(self.run_cli("check")[0], 0)

    def test_move_removes_original(self):
        self.assertEqual(self.add(None, "ds/1/edges", "--move")[0], 0)
        self.assertFalse(self.src.exists())
        self.assertTrue(self.stored().exists())

    def test_duplicates_and_reused_keys_refused(self):
        self.add()
        code, out = self.add(key="ds/2/copy")
        self.assertEqual(code, 1)
        self.assertIn("ds/1/edges", out)
        self.src.write_text("different")
        self.assertEqual(self.add()[0], 1)
        self.assertEqual(self.add(key="ds/1/edges/inner")[0], 1)
        self.assertEqual(self.add(key="../escape")[0], 1)

    def test_projects_and_history(self):
        self.add()
        for project in ("one", "one", "two"):
            self.run_cli("path", "ds/1/edges", "--project", project, "--by", "claude")
        self.run_cli("note", "ds/1/edges", "--description", "Better")
        info = registry.load("ds/1/edges")[1]
        self.assertEqual([p["name"] for p in info["projects"]], ["one", "two"])
        self.assertEqual([h["action"] for h in info["history"]],
                         ["added", "new project", "new project", "changed description"])
        self.assertTrue(all(h["at"] for h in info["history"]))
        self.assertIn("ds/1/edges", self.run_cli("find", "better", "two")[1])

    def test_check_finds_damage(self):
        self.add()
        unlock(self.stored())
        self.assertIn("not locked", self.run_cli("check")[1])
        self.assertEqual(self.run_cli("check", "--relock")[0], 0)
        unlock(self.stored())
        self.stored().write_text("a,b\n9,9\n")  # same size
        self.assertIn("CONTENT CHANGED", self.run_cli("check", "--relock")[1])
        self.assertFalse(registry.is_locked(self.stored()))
        unlock(self.stored())
        self.stored().unlink()
        self.assertIn("missing", self.run_cli("check")[1])
        self.assertEqual(self.run_cli("path", "ds/1/edges", "--no-record")[0], 1)

    def test_check_finds_strays_and_lost_info(self):
        self.add()
        (registry.DATA / "ds/1/edges/data/extra.txt").write_text("x")
        self.assertIn("unregistered", self.run_cli("check")[1])
        (registry.DATA / "ds/1/edges/info.yaml").unlink()
        self.assertIn("outside any entry", self.run_cli("check")[1])

    def test_folder(self):
        folder = self.src.parent / "parts"
        (folder / "sub").mkdir(parents=True)
        (folder / "a").write_text("a")
        (folder / "sub" / "b").write_text("b")
        code, out = self.add(folder, "ds/1/parts")
        self.assertEqual(code, 0)
        self.assertTrue(out.strip().endswith("ds/1/parts/data"))
        self.assertEqual(self.run_cli("check")[0], 0)

    def test_offload_and_restore(self):
        os.environ["no_proxy"] = "127.0.0.1"

        class Quiet(http.server.SimpleHTTPRequestHandler):
            def log_message(self, *args):
                pass

        handler = functools.partial(Quiet, directory=str(self.src.parent))
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_port}/edges.csv"
        self.run_cli("add", str(self.src), "ds/1/edges", "--kind", "download",
                     "--source", url, "--description", "Edges")

        self.assertIn("ds/1/edges", self.run_cli("stale", "--days", "0")[1])
        self.run_cli("keep", "ds/1/edges")
        self.assertEqual(self.run_cli("offload", "ds/1/edges")[0], 1)
        self.run_cli("keep", "ds/1/edges", "--off")

        self.assertEqual(self.run_cli("offload", "ds/1/edges")[0], 0)
        self.assertFalse(self.stored().exists())
        self.assertEqual(self.run_cli("check")[0], 0)
        self.assertIn("restore", self.run_cli("path", "ds/1/edges", "--no-record")[1])

        original = self.src.read_text()
        self.src.write_text("a,b\n9,9\n")  # server now has other content
        self.assertEqual(self.run_cli("restore", "ds/1/edges")[0], 1)
        self.assertFalse(self.stored().exists())
        self.src.write_text(original)
        self.assertEqual(self.run_cli("restore", "ds/1/edges")[0], 0)
        self.assertTrue(registry.is_locked(self.stored()))
        self.assertEqual(self.run_cli("check")[0], 0)

    def test_offload_refused(self):
        self.add()  # URL does not serve this file
        self.src.write_text("query result")
        self.run_cli("add", str(self.src), "ds/1/query", "--kind", "query",
                     "--source", "some query", "--description", "Q")
        self.assertEqual(self.run_cli("offload", "ds/1/query", "--force")[0], 1)
        self.assertEqual(self.run_cli("check")[0], 0)


if __name__ == "__main__":
    unittest.main()
