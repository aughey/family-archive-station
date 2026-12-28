"""Bounded orchestration tests; build release collectors and dashboard first."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from unittest.mock import patch

from station.inspect import inspect
from station.session import create_session

ROOT = Path(__file__).resolve().parent.parent
READY = sys.platform == "linux" and (ROOT/"target/release/audio-capture").exists() and (ROOT/"dashboard/dist/index.html").exists()


@unittest.skipUnless(READY, "requires Linux release collectors and built monitor")
class Coordinator(unittest.TestCase):
    def config(self, root):
        c=json.loads((ROOT/"config.example.json").read_text())
        c["min_free_bytes"]=0
        c["warn_free_bytes"]=0
        c["audio"]["segment_seconds"]=.5
        c["camera"].update(width=320,height=240,fps=5)
        path=root/"test-config.json"
        path.write_text(json.dumps(c))
        return path,c

    def launch(self, root, config, seconds):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port=sock.getsockname()[1]
        self.port=port
        return subprocess.Popen([sys.executable,"-m","station.session","--root",str(root/"captures"),"--box","TEST","--config",str(config),"--simulate","--duration",str(seconds),"--port",str(port)],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

    def wait_session(self, root, proc):
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            for path in root.glob("captures/TEST/session-*"):
                try:
                    s=json.loads((path/"monitor/status/session.json").read_text())
                    if s.get("process_ids") and s["state"]=="recording":
                        return path,s
                except (OSError, ValueError):
                    pass
            if proc.poll() is not None:
                self.fail("launcher exited before ready")
            time.sleep(.05)
        self.fail("launcher readiness timed out")

    def cleanup(self, proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)

    def test_clean_stop_and_new_sessions(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,c=self.config(root)
            proc=self.launch(root,config,3)
            try:
                session,_=self.wait_session(root,proc)
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode,0)
                self.assertEqual(inspect(session)["problems"],[])
                self.assertGreaterEqual(inspect(session)["counts"]["audio"],2)
                self.assertEqual(json.loads((session/"session.json").read_text())["outcome"],"complete")
                for collector in ("audio","camera","gpio"):
                    self.assertEqual(json.loads((session/f"monitor/status/{collector}.json").read_text())["state"],"stopped")
                other,_=create_session(root/"captures","TEST",c)
                self.assertNotEqual(session,other)
                self.assertTrue((session/"audio/000001.wav").exists())
            finally:
                self.cleanup(proc)

    def test_monitor_and_collector_independence(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,_=self.config(root)
            proc=self.launch(root,config,5)
            try:
                session,s=self.wait_session(root,proc)
                os.kill(s["process_ids"]["http"],signal.SIGTERM)
                time.sleep(.5)
                a=json.loads((session/"monitor/status/audio.json").read_text())
                self.assertEqual(a["state"],"recording")
                os.kill(s["process_ids"]["audio"],signal.SIGTERM)
                before=json.loads((session/"monitor/status/camera.json").read_text()).get("frames_acquired",0)
                time.sleep(.8)
                after=json.loads((session/"monitor/status/camera.json").read_text())
                self.assertGreater(after["frames_acquired"],before)
                self.assertEqual(after["state"],"recording")
                proc.wait(timeout=20)
                self.assertNotEqual(proc.returncode,0)
                self.assertEqual(inspect(session)["problems"],[])
            finally:
                self.cleanup(proc)

    def test_low_storage_refused(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            _,c=self.config(root)
            c["min_free_bytes"]=10
            c["warn_free_bytes"]=20
            with patch("station.session.shutil.disk_usage") as disk:
                disk.return_value.free=5
                with self.assertRaisesRegex(RuntimeError,"critical threshold"):
                    create_session(root,"TEST",c)
            self.assertFalse((root/"TEST").exists())

    def test_lan_config_serves_monitor(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,c=self.config(root)
            c["monitor"]={"bind":"0.0.0.0"}
            config.write_text(json.dumps(c))
            proc=self.launch(root,config,3)
            try:
                session,s=self.wait_session(root,proc)
                meta=json.loads((session/"session.json").read_text())
                self.assertEqual(meta["configuration"]["monitor"]["bind"],"0.0.0.0")
                # The real static server must be listening on all IPv4 addresses.
                # Linux's TCP table represents that address as 00000000.
                with open(f"/proc/{s['process_ids']['http']}/net/tcp") as tcp:
                    self.assertTrue(any(row.split()[1]==f"00000000:{self.port:04X}" and row.split()[3]=="0A" for row in tcp.readlines()[1:]))
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/",timeout=2) as response:
                    self.assertIn(b'id="root"',response.read())
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode,0)
            finally:
                self.cleanup(proc)


if __name__ == "__main__":
    unittest.main()
