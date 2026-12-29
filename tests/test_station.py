import copy
import functools
import http.server
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import urllib.request

from station.common import latest, now, publish_new, write_json
from station.inspect import inspect
from station.session import audio_environment, capabilities, validate

ROOT = Path(__file__).resolve().parent.parent


class Files(unittest.TestCase):
    def test_audio_environment_is_explicit_and_config_relative(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            (root/"audio.conf").write_text("pcm.archive { type pipewire }")
            (root/"plugins").mkdir()
            c={"audio":{"alsa_config_path":"audio.conf","alsa_plugin_dir":"plugins"}}
            base={"UNCHANGED":"yes","ALSA_CONFIG_PATH":"old"}
            env=audio_environment(c,root/"settings.json",base)
            self.assertEqual(env["ALSA_CONFIG_PATH"],str(root/"audio.conf"))
            self.assertEqual(env["ALSA_PLUGIN_DIR"],str(root/"plugins"))
            self.assertEqual(env["UNCHANGED"],"yes")
            self.assertEqual(base["ALSA_CONFIG_PATH"],"old")
            self.assertEqual(c["audio"]["alsa_config_path"],str(root/"audio.conf"))

    def test_missing_audio_environment_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            with self.assertRaisesRegex(ValueError,"alsa_config_path"):
                audio_environment({"audio":{"alsa_config_path":"missing.conf"}},root/"config.json",{})

    def test_immutable_and_atomic(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)/"file.json"
            write_json(dest, {"n": 1}, immutable=True)
            with self.assertRaises(FileExistsError):
                write_json(dest, {"n": 2}, immutable=True)
            self.assertEqual(json.loads(dest.read_text()), {"n": 1})

    @unittest.skipUnless(sys.platform == "linux", "POSIX atomic replacement contract")
    def test_concurrent_readers_and_open_symlink(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            capabilities(root)
            (root/"monitor").mkdir()
            (root/"images").mkdir()
            (root/"images/000001.jpg").write_bytes(b"old")
            (root/"images/000002.jpg").write_bytes(b"new")
            latest(root/"monitor", "000001.jpg")
            with (root/"monitor/latest.jpg").open("rb") as held:
                latest(root/"monitor", "000002.jpg")
                self.assertEqual(held.read(), b"old")
            self.assertEqual((root/"monitor/latest.jpg").read_bytes(), b"new")
            status = root/"status.json"
            write_json(status, {"n": 0})
            errors = []
            def writer():
                try:
                    for n in range(200):
                        write_json(status, {"n": n})
                except Exception as exc:
                    errors.append(exc)
            t = threading.Thread(target=writer)
            t.start()
            while t.is_alive():
                self.assertIsInstance(json.loads(status.read_text())["n"], int)
            t.join()
            self.assertEqual(errors, [])

    def test_invalid_config(self):
        c = json.loads((ROOT/"config.example.json").read_text())
        c["documents"]["enabled"]=False
        c["integrated_audio"]=False
        c["monitor"]["live_preview"]=False
        c["camera"]["capture_mode"]="continuous"
        c["keyboard"]["enabled"]=False
        validate(c)
        for field, value in (("fps", 0), ("queue_frames", 0), ("jpeg_quality", 101)):
            broken = copy.deepcopy(c)
            broken["camera"][field] = value
            with self.assertRaises(ValueError):
                validate(broken)

    @unittest.skipUnless(sys.platform == "linux", "Linux publication contract")
    def test_copy_preview_never_exposes_partial_data(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            capabilities(root, "copy")
            (root/"monitor").mkdir()
            (root/"images").mkdir()
            first=b"first"*20000
            second=b"second"*20000
            (root/"images/000001.jpg").write_bytes(first)
            (root/"images/000002.jpg").write_bytes(second)
            latest(root/"monitor","000001.jpg",mode="copy")
            errors=[]
            def writer():
                try:
                    for i in range(100):
                        latest(root/"monitor",f"{i%2+1:06}.jpg",mode="copy")
                except Exception as error:
                    errors.append(error)
            with (root/"monitor/latest.jpg").open("rb") as held:
                thread=threading.Thread(target=writer)
                thread.start()
                while thread.is_alive():
                    self.assertIn((root/"monitor/latest.jpg").read_bytes(),(first,second))
                thread.join()
                self.assertEqual(held.read(),first)
            self.assertEqual(errors,[])
            self.assertFalse((root/"monitor/latest.jpg").is_symlink())
            self.assertEqual((root/"images/000001.jpg").read_bytes(),first)


@unittest.skipUnless(sys.platform == "linux", "Linux session contract")
class CameraIntegration(unittest.TestCase):
    def test_native_png_preserves_rgb_with_independent_decoder(self):
        from PIL import Image
        from station.camera import native_encoder,publish_image
        if not native_encoder().is_file():
            self.skipTest("build release png-encode first")
        pixels=bytes((i*37+i//7)%256 for i in range(64*48*3))
        image=Image.frombytes("RGB",(64,48),pixels)
        with tempfile.TemporaryDirectory() as td:
            for preset in ("fast","fastest"):
                dest=Path(td)/(preset+".png")
                publish_image(image,dest,{"format":"png","png_encoder":"rust","png_preset":preset})
                with Image.open(dest) as decoded:
                    self.assertEqual(decoded.mode,"RGB")
                    self.assertEqual(decoded.tobytes(),pixels)
        image.close()
    def test_png_preserves_every_rgb_byte_and_preview_is_separate(self):
        from PIL import Image
        from station.camera import publish_image
        from station.common import jpeg_preview
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            (root/"images").mkdir()
            (root/"monitor").mkdir()
            pixels=bytes((i*37+i//7)%256 for i in range(64*48*3))
            image=Image.frombytes("RGB",(64,48),pixels)
            settings=[(level,strategy) for level in (0,1,9) for strategy in ("default","rle","huffman")]
            for sequence,(level,strategy) in enumerate(settings,start=1):
                dest=root/f"images/{sequence:06}.png"
                publish_image(image,dest,{"format":"png","png_compress_level":level,"png_strategy":strategy})
                with Image.open(dest) as decoded:
                    self.assertEqual(decoded.format,"PNG")
                    self.assertEqual(decoded.mode,"RGB")
                    self.assertEqual(decoded.tobytes(),pixels)
            jpeg_preview(root/"monitor",image,max_width=32,quality=75)
            self.assertEqual(image.tobytes(),pixels)
            with Image.open(root/"monitor/latest.jpg") as preview:
                self.assertEqual(preview.format,"JPEG")
                self.assertEqual(preview.size,(32,24))
            image.close()

    def test_png_collection_and_legacy_jpeg_inspection(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            c=self.session(root,fps=5)
            c["camera"].update(format="png",queue_frames=3)
            write_json(root/"config.json",c)
            subprocess.run([sys.executable,"-m","station.camera","--session",td,"--simulate","--max-frames","3"],cwd=ROOT,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            meta=json.loads((root/"images/000001.json").read_text())
            self.assertEqual(meta["format"],"PNG")
            self.assertTrue(meta["lossless"])
            self.assertNotIn("jpeg_quality",meta)
            status=json.loads((root/"monitor/status/camera.json").read_text())
            self.assertGreaterEqual(status["focus_score"],0)
            self.assertEqual(status["focus_sequence"],status["preview_sequence"])
            self.assertEqual(status["focus_timestamp"],json.loads((root/f'images/{status["focus_sequence"]:06}.json').read_text())["timestamp"])
            self.assertEqual(status["focus_roi"],dict(x=0,y=0,width=320,height=240))
            legacy=root/"images/000004.jpg"
            Image.new("RGB",(320,240)).save(legacy)
            write_json(legacy.with_suffix(".json"),{"sequence":4,"filename":legacy.name,"width":320,"height":240,"timestamp":now()})
            report=inspect(root)
            self.assertEqual(report["counts"]["images"],4)
            self.assertEqual(report["image_formats"],{"PNG":3,"JPEG":1})
            self.assertEqual(report["problems"],[])

    def test_parallel_writers_never_regress_latest_image(self):
        from station import camera
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            c=self.session(root,fps=10)
            c["camera"].update(format="png",writer_workers=3,queue_frames=3)
            write_json(root/"config.json",c)
            original=camera.publish_image
            def delayed(image,dest,config,durable=False):
                if dest.stem=="000001":
                    time.sleep(1.2)
                original(image,dest,config,durable)
            with patch("station.camera.publish_image",side_effect=delayed), patch("station.camera.signal.signal"):
                camera.run(root,simulate=True,max_frames=8)
            status=json.loads((root/"monitor/status/camera.json").read_text())
            self.assertEqual(status["frames_finalized"],8)
            self.assertEqual(status["latest_sequence"],8)
            self.assertEqual(status["preview_sequence"],8)
            self.assertGreater(status["preview_skipped"],0)
            self.assertEqual(inspect(root)["problems"],[])

    def test_preview_errors_do_not_stop_archival_writes(self):
        from station import camera
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            c=self.session(root,fps=5)
            c["camera"].update(format="png",writer_workers=2,queue_frames=3)
            write_json(root/"config.json",c)
            with patch("station.camera.jpeg_preview",side_effect=OSError("preview failure")), patch("station.camera.signal.signal"):
                camera.run(root,simulate=True,max_frames=3)
            status=json.loads((root/"monitor/status/camera.json").read_text())
            self.assertEqual(status["frames_finalized"],3)
            self.assertEqual(status["frames_dropped"],0)
            self.assertGreater(status["preview_errors"],0)
            self.assertGreater(status["error_count"],0)
            self.assertEqual(inspect(root)["problems"],[])

    def test_warmup_is_startup_not_missed_capture_cadence(self):
        from station import camera
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            self.session(root,fps=5)
            capture=camera.SimulatedCamera.capture
            first=[True]
            def delayed(source):
                if first[0]:
                    time.sleep(.6)
                    first[0]=False
                return capture(source)
            with patch("station.camera.SimulatedCamera.capture",new=delayed),patch("station.camera.signal.signal"):
                camera.run(root,simulate=True,max_frames=3)
            status=json.loads((root/"monitor/status/camera.json").read_text())
            self.assertEqual(status["cadence_missed"],0)
            self.assertEqual(status["frames_finalized"],3)
            self.assertGreaterEqual(status["startup_seconds"],.6)

    def session(self, root, delay=0, fps=10, count_size=(320,240)):
        c = json.loads((ROOT/"config.example.json").read_text())
        c["documents"]["enabled"]=False
        c["integrated_audio"]=False
        c["monitor"]["live_preview"]=False
        c["camera"]["capture_mode"]="continuous"
        c["keyboard"]["enabled"]=False
        c["camera"].update(format="jpeg",png_encoder="pillow",writer_workers=1,width=count_size[0], height=count_size[1], fps=fps, writer_delay_ms=delay, queue_frames=1)
        for sub in ("audio", "images", "gpio", "monitor/status"):
            (root/sub).mkdir(parents=True)
        write_json(root/"session.json", {"session_id": "test", "started_at": now()})
        write_json(root/"config.json", c)
        return c

    def test_camera_reader_stress_and_sidecars(self):
        from PIL import Image
        import io
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            config = self.session(root, fps=5)
            config["camera"]["queue_frames"] = 3
            write_json(root/"config.json", config)
            handler=functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(root/"monitor"))
            server=http.server.ThreadingHTTPServer(("127.0.0.1",0),handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            proc=subprocess.Popen([sys.executable,"-m","station.camera","--session",td,"--simulate","--max-frames","15"],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            reads=0
            try:
                while proc.poll() is None:
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/latest.jpg",timeout=1) as response:
                            with Image.open(io.BytesIO(response.read())) as image:
                                image.load()
                                self.assertEqual(image.size,(320,240))
                        reads+=1
                    except urllib.error.HTTPError as exc:
                        self.assertEqual(exc.code,404)
                    time.sleep(.02)
                self.assertEqual(proc.returncode,0)
                report=inspect(root)
                self.assertEqual(report["problems"],[])
                self.assertEqual(report["counts"]["images"],15)
                self.assertGreater(reads,5)
            finally:
                if proc.poll() is None:
                    proc.terminate(); proc.wait(timeout=10)
                server.shutdown();server.server_close();thread.join()

    def test_queue_pressure_and_acquisition_timestamps(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            self.session(root,delay=300)
            subprocess.run([sys.executable,"-m","station.camera","--session",td,"--simulate","--max-frames","10"],cwd=ROOT,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            status=json.loads((root/"monitor/status/camera.json").read_text())
            self.assertGreater(status["frames_dropped"],0)
            self.assertEqual(status["frames_finalized"]+status["frames_dropped"],status["frames_acquired"])
            self.assertGreater(status["error_count"],0)
            self.assertEqual(inspect(root)["problems"],[])
            side=root/"images/000001.json"
            acquisition=json.loads(side.read_text())["timestamp"]
            import datetime as dt
            at=dt.datetime.fromisoformat(acquisition.replace("Z","+00:00")).timestamp()
            self.assertGreater(side.stat().st_mtime-at,.25)

    def test_restart_skips_preserved_temporary_sequence(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            self.session(root)
            partial=root/"images/.000041.jpg.interrupted.part"
            partial.write_bytes(b"preserve incomplete evidence")
            subprocess.run([sys.executable,"-m","station.camera","--session",td,"--simulate","--max-frames","1"],cwd=ROOT,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.assertTrue((root/"images/000042.jpg").exists())
            self.assertEqual(partial.read_bytes(),b"preserve incomplete evidence")

    def test_failed_publication_and_orphan_reporting(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            self.session(root)
            # Force a write failure after acquisition without requiring root or
            # changing machine-wide free space.
            (root/"images").rmdir()
            (root/"images").write_bytes(b"not a directory")
            p=subprocess.run([sys.executable,"-m","station.camera","--session",td,"--simulate","--max-frames","2"],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            self.assertNotEqual(p.returncode,0)
            self.assertEqual(json.loads((root/"monitor/status/camera.json").read_text())["state"],"error")
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            self.session(root)
            (root/"images/000001.jpg").write_bytes(b"orphan")
            (root/"gpio/events.jsonl").write_bytes(b'{"sequence":1')
            problems=inspect(root)["problems"]
            self.assertTrue(any("orphan" in p for p in problems))
            self.assertTrue(any("incomplete trailing" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
