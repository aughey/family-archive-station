"""Bounded orchestration tests; build release collectors and dashboard first."""
import json
import os
from pathlib import Path
import signal
import shutil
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
READY = sys.platform == "linux" and all((ROOT/"target/release"/name).exists() for name in ("audio-capture","png-encode")) and (ROOT/"dashboard/dist/index.html").exists()


@unittest.skipUnless(READY, "requires Linux release collectors and built monitor")
class Coordinator(unittest.TestCase):
    def config(self, root):
        c=json.loads((ROOT/"config.example.json").read_text())
        c["documents"]["enabled"]=False
        c["integrated_audio"]=False
        c["monitor"]["live_preview"]=False
        c["camera"]["capture_mode"]="continuous"
        c["min_free_bytes"]=0
        c["warn_free_bytes"]=0
        c["audio"]["segment_seconds"]=.5
        c["camera"].update(width=320,height=240,fps=5)
        c["gpio"]["enabled"]=True
        c["keyboard"]["enabled"]=False
        path=root/"test-config.json"
        path.write_text(json.dumps(c))
        return path,c

    def launch(self, root, config, seconds, extra_args=(), repo=ROOT, port=None):
        if port is None:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1",0))
                port=sock.getsockname()[1]
        self.port=port
        return subprocess.Popen([sys.executable,"-m","station.session","--root",str(root/"captures"),"--box","TEST","--config",str(config),"--simulate","--duration",str(seconds),"--port",str(port),*extra_args],cwd=repo,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)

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

    def test_keyboard_session_without_gpio(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config, c = self.config(root)
            c['gpio']['enabled'] = False
            c['keyboard']['enabled'] = True
            config.write_text(json.dumps(c))
            proc = self.launch(root, config, 7)
            try:
                session, status = self.wait_session(root, proc)
                self.assertIn('keyboard', status['process_ids'])
                self.assertNotIn('gpio', status['process_ids'])
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode, 0)
                keys = json.loads((session/'monitor/status/keyboard.json').read_text())
                self.assertEqual(keys['state'], 'stopped')
                self.assertTrue(all(n >= 1 for n in keys['press_counts']))
                self.assertFalse((session/'gpio').exists())
                report = inspect(session)
                self.assertEqual(report['problems'], [])
                self.assertGreaterEqual(report['counts']['keyboard_events'], 22)
            finally:
                self.cleanup(proc)

    def test_preview_only_session_streams_without_archive_images(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config, c = self.config(root)
            c['gpio']['enabled'] = False
            c['keyboard']['enabled'] = True
            c['camera']['preview_only'] = True
            c['monitor'].update(live_preview=True, preview_fps=8, preview_width=320)
            config.write_text(json.dumps(c))
            proc = self.launch(root, config, 4)
            try:
                session, _ = self.wait_session(root, proc)
                ram = Path(json.loads((session/'config.json').read_text())['monitor']['live_preview_directory'])
                with urllib.request.urlopen(f'http://127.0.0.1:{self.port}/live.mjpg', timeout=3) as response:
                    self.assertEqual(response.readline(), b'--frame\r\n')
                proc.wait(timeout=15)
                self.assertEqual(proc.returncode, 0)
                status = json.loads((session/'monitor/status/camera.json').read_text())
                self.assertGreater(status['preview_frames'], 5)
                self.assertEqual(status['frames_finalized'], 0)
                self.assertEqual(list((session/'images').iterdir()), [])
                self.assertFalse(ram.exists())
            finally:
                self.cleanup(proc)

    def test_enter_captures_one_second_in_shared_camera_keyboard_process(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config, c = self.config(root)
            c['gpio']['enabled'] = False
            c['keyboard']['enabled'] = True
            c['camera'].update(capture_mode='triggered', fps=.75)
            c['monitor'].update(live_preview=True, preview_fps=8, preview_width=320)
            config.write_text(json.dumps(c))
            proc = self.launch(root, config, 7)
            try:
                session, status = self.wait_session(root, proc)
                self.assertEqual(status['process_ids']['camera'], status['process_ids']['keyboard'])
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode, 0)
                camera = json.loads((session/'monitor/status/camera.json').read_text())
                manifests = sorted((session/'captures').glob('*.json'))
                self.assertEqual(len(manifests), 1)
                capture = json.loads(manifests[0].read_text())
                self.assertTrue(capture['complete'], capture['reasons'])
                self.assertEqual(capture['window_end_ns']-capture['window_start_ns'], 1_000_000_000)
                self.assertGreaterEqual(len(capture['frames']), 6)
                self.assertLessEqual(len(capture['frames']), 10)
                self.assertGreater(camera['frames_acquired'], camera['frames_finalized'])
                self.assertEqual(camera['frames_finalized'], len(capture['frames']))
                for frame in capture['frames']:
                    self.assertTrue(capture['window_start_ns'] <= frame['clock_ns'] <= capture['window_end_ns'])
                    self.assertTrue((session/'images'/frame['filename']).exists())
                events = [json.loads(line) for line in (session/'keyboard/events.jsonl').read_text().splitlines()]
                self.assertTrue(any(event['key_code'] != 96 for event in events))
                press = next(event for event in events if event['key_code'] == 96 and event['event'] == 'pressed')
                self.assertEqual(capture['trigger_event'], press)
                self.assertEqual(inspect(session)['problems'], [])
            finally:
                self.cleanup(proc)

    def test_documents_pages_orientation_and_audio_share_one_process(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            config, c = self.config(root)
            c['gpio']['enabled'] = False
            c['keyboard']['enabled'] = True
            c['integrated_audio'] = True
            c['documents'].update(enabled=True, landscape_rotation_degrees=180, portrait_rotation_degrees=270)
            c['camera'].update(capture_mode='triggered', fps=.75, max_frames_per_side=5)
            c['monitor'].update(live_preview=True, preview_fps=8, preview_width=320)
            config.write_text(json.dumps(c))
            proc = self.launch(root, config, 6.5)
            try:
                session, status = self.wait_session(root, proc)
                self.assertEqual(len({status['process_ids'][name] for name in ('audio','camera','keyboard')}), 1)
                proc.wait(timeout=25)
                self.assertEqual(proc.returncode, 0)
                documents = sorted((session/'documents').glob('document-*'))
                self.assertEqual(len(documents), 2)
                self.assertEqual([len(list((d/'pages').glob('page-*'))) for d in documents], [2,1])
                captured = list(session.glob('documents/document-*/pages/page-*/capture.json'))
                self.assertEqual(len(captured), 3)
                for manifest_path in captured:
                    manifest = json.loads(manifest_path.read_text())
                    self.assertTrue(manifest['complete'], manifest['reasons'])
                    self.assertLessEqual(len(manifest['frames']), 10)
                    pivot = manifest['trigger_event']['clock_ns']
                    self.assertLessEqual(sum(f['clock_ns'] < pivot for f in manifest['frames']), 5)
                    self.assertLessEqual(sum(f['clock_ns'] >= pivot for f in manifest['frames']), 5)
                    for frame in manifest['frames']:
                        path = session/frame['filename']
                        side = json.loads(path.with_suffix('.json').read_text())
                        expected = (320,240) if manifest['target']['orientation'] == 'landscape' else (240,320)
                        self.assertEqual((side['width'],side['height']), expected)
                        self.assertTrue((session/side['preview_file']).exists())
                for d, p in ((documents[0],3),(documents[1],2)):
                    page = d/'pages'/f'page-{p:06}'
                    self.assertFalse(page.exists())
                    metadata = json.loads((d/'document.json').read_text(encoding='utf-8'))
                    self.assertEqual(metadata['page_count'], p-1)
                report = inspect(session)
                self.assertEqual(report['problems'], [])
                self.assertEqual(report['counts']['pages'], 3)
                self.assertEqual(report['counts']['images'], report['counts']['page_previews'])
                audio_status = json.loads((session/'monitor/status/audio.json').read_text())
                sidecars = list(session.glob('documents/document-*/pages/page-*/audio/*.json'))+list((session/'unassigned/audio').glob('*.json'))
                saved_samples = sum(json.loads(p.read_text())['sample_count'] for p in sidecars)
                self.assertEqual(saved_samples, audio_status['samples_finalized'])
                self.assertLess(saved_samples, audio_status['samples_acquired'])
            finally:
                self.cleanup(proc)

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

    def test_immediate_monitor_restart_and_active_port_conflict(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,_=self.config(root)
            proc=self.launch(root,config,30)
            try:
                first,_=self.wait_session(root,proc)
                port=self.port
                # Let the server actively close the connection, leaving its
                # endpoint in TIME_WAIT after shutdown.
                with socket.create_connection(("127.0.0.1",port),timeout=3) as client:
                    client.sendall(b"GET / HTTP/1.0\r\nHost: localhost\r\n\r\n")
                    response=b""
                    while block:=client.recv(65536):
                        response+=block
                self.assertIn(b"200 OK",response)
                duplicate=subprocess.run([sys.executable,"-m","station.session",
                    "--root",str(root/"captures"),"--box","TEST","--config",str(config),
                    "--simulate","--port",str(port)],cwd=ROOT,capture_output=True,text=True,timeout=10)
                self.assertNotEqual(duplicate.returncode,0)
                self.assertIn("already in use",duplicate.stderr)
                self.assertIn("stop-session.sh",duplicate.stderr)
                self.assertNotIn("Traceback",duplicate.stderr)
                self.assertEqual(len(list((root/"captures/TEST").iterdir())),1)
                self.assertIsNone(proc.poll())
            finally:
                self.cleanup(proc)
            # Prove this test reproduced the original no-reuse bind failure.
            with socket.socket() as plain:
                with self.assertRaises(OSError):
                    plain.bind(("127.0.0.1",port))
            proc=self.launch(root,config,3,port=port)
            try:
                second,_=self.wait_session(root,proc)
                self.assertNotEqual(first,second)
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/status/session.json",timeout=3) as response:
                    self.assertEqual(json.load(response)["session_id"],second.name)
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode,0)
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

    def test_audio_camera_only_without_gpio_config_or_binary(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,c=self.config(root)
            del c["gpio"]
            config.write_text(json.dumps(c))
            isolated=root/"app"
            shutil.copytree(ROOT/"station",isolated/"station",ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT/"dashboard/dist",isolated/"dashboard/dist")
            (isolated/"target/release").mkdir(parents=True)
            shutil.copy2(ROOT/"target/release/audio-capture",isolated/"target/release/audio-capture")
            shutil.copy2(ROOT/"target/release/png-encode",isolated/"target/release/png-encode")
            proc=self.launch(root,config,3,repo=isolated)
            try:
                session,s=self.wait_session(root,proc)
                self.assertEqual(s["enabled_collectors"],["audio","camera"])
                self.assertEqual(set(s["process_ids"]),{"audio","camera","http"})
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode,0)
                self.assertFalse((session/"gpio").exists())
                self.assertFalse((session/"monitor/status/gpio.json").exists())
                self.assertFalse((session/"logs/gpio.log").exists())
                report=inspect(session)
                self.assertEqual(report["problems"],[])
                self.assertGreater(report["counts"]["audio"],0)
                self.assertGreater(report["counts"]["images"],0)
            finally:
                self.cleanup(proc)

    def test_no_gpio_flag_overrides_enabled_config(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,c=self.config(root)
            c["gpio"].update(chip="/dev/nonexistent-gpio-chip",poll_ms=0)
            config.write_text(json.dumps(c))
            proc=self.launch(root,config,3,extra_args=("--no-gpio",))
            try:
                session,s=self.wait_session(root,proc)
                self.assertNotIn("gpio",s["process_ids"])
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode,0)
                self.assertFalse(json.loads((session/"config.json").read_text())["gpio"]["enabled"])
            finally:
                self.cleanup(proc)

    def test_copy_preview_mode_has_valid_images_and_clean_stop(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,c=self.config(root)
            c["monitor"]={"preview_mode":"copy"}
            c["gpio"]["enabled"]=False
            config.write_text(json.dumps(c))
            proc=self.launch(root,config,3)
            try:
                session,_=self.wait_session(root,proc)
                proc.wait(timeout=20)
                self.assertEqual(proc.returncode,0)
                preview=session/"monitor/latest.jpg"
                self.assertFalse(preview.is_symlink())
                camera=json.loads((session/"monitor/status/camera.json").read_text())
                self.assertEqual(camera["archive_format"],"PNG")
                self.assertEqual(camera["preview_sequence"],camera["latest_sequence"])
                self.assertTrue(camera["latest_image"].endswith(".png"))
                self.assertTrue(preview.read_bytes().startswith(b"\xff\xd8"))
                self.assertTrue((session/"images"/camera["latest_image"]).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))
                self.assertEqual(inspect(session)["problems"],[])
            finally:
                self.cleanup(proc)

    def test_png_refuses_symlink_preview_override_before_capture(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,_=self.config(root)
            proc=self.launch(root,config,3,extra_args=("--preview-mode","symlink"))
            proc.wait(timeout=10)
            self.assertEqual(proc.returncode,2)
            self.assertFalse((root/"captures").exists())

    def test_stop_command_drains_checkout_and_preserves_unrelated_server(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config,_=self.config(root)
            isolated=root/"app"
            shutil.copytree(ROOT/"station",isolated/"station",ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(ROOT/"dashboard/dist",isolated/"dashboard/dist")
            (isolated/"target/release").mkdir(parents=True)
            shutil.copy2(ROOT/"target/release/audio-capture",isolated/"target/release/audio-capture")
            shutil.copy2(ROOT/"target/release/png-encode",isolated/"target/release/png-encode")
            proc=self.launch(root,config,60,extra_args=("--no-gpio",),repo=isolated)
            unrelated=subprocess.Popen([sys.executable,"-m","http.server","0","--bind","127.0.0.1","--directory",str(root)],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            try:
                session,_=self.wait_session(root,proc)
                time.sleep(.5)
                stopped=subprocess.run([sys.executable,"-m","station.stop","--timeout","15"],cwd=isolated,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20)
                self.assertEqual(stopped.returncode,0)
                proc.wait(timeout=5)
                self.assertEqual(proc.returncode,0)
                self.assertIsNone(unrelated.poll())
                self.assertEqual(inspect(session)["problems"],[])
            finally:
                self.cleanup(proc)
                self.cleanup(unrelated)


if __name__ == "__main__":
    unittest.main()
