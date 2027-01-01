"""Offline tests. No downloads, service, secrets, or actual cluster access."""
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE))
import export
import gke
import public_inputs


class BoundaryTests(unittest.TestCase):
    def test_commits_only(self):
        with tempfile.TemporaryDirectory() as folder:
            d=Path(folder)
            repo=d/"r"
            subprocess.run(["git","init","-q",repo],check=True)
            path=repo/"build.py"
            path.write_bytes(b"committed")
            export.git(repo,"add","--","build.py")
            export.git(repo,"-c","user.name=fixture","-c","user.email=fixture@example.invalid",
                       "-c","commit.gpgsign=false","commit","-qm","fixture")
            rev=export.git(repo,"rev-parse","HEAD").decode().strip()
            path.write_bytes(b"not included")
            (repo/"demo.apk").write_bytes(b"not included")
            with patch.dict(export.ALLOW,{"builder":["build.py"]}):
                export.export(repo,"builder",rev,d/"packet")
                with export.tarfile.open(d/"packet/builder.tgz") as archive:
                    self.assertEqual(archive.getnames(),["src/builder/build.py"])
                    self.assertEqual(archive.extractfile(archive.getmembers()[0]).read(),b"committed")
                with self.assertRaises(ValueError):
                    export.rows(repo,"builder","HEAD")
            export.git(repo,"add","--","demo.apk")
            with patch.dict(export.ALLOW,{"builder":["demo.apk"]}):
                with self.assertRaises(ValueError):
                    export.rows(repo,"builder",rev)

    def test_inventory(self):
        files=public_inputs.inventory()
        self.assertIn("python.tgz",files)
        self.assertTrue(any(p.endswith("-linux.jar") and "aapt2" in p for p in files))
        self.assertFalse(any("caches/" in p or "modules-2/" in p for p in files))
        self.assertEqual(len(files),len(set(n.casefold() for n in files)))

    def test_tamper_missing_extra_and_reuse(self):
        with tempfile.TemporaryDirectory() as d, patch.object(public_inputs,"inventory",return_value={
                "test":hashlib.sha256(b"public").hexdigest()}):
            folder=Path(d)
            with self.assertRaises(ValueError):
                public_inputs.verify(folder)
            (folder/"test").write_bytes(b"public")
            public_inputs.verify(folder)
            (folder/"test").write_bytes(b"modified")
            with self.assertRaises(ValueError):
                public_inputs.verify(folder)
            (folder/"test").write_bytes(b"public")
            (folder/"old").write_bytes(b"")
            with self.assertRaises(ValueError):
                public_inputs.verify(folder)
            with self.assertRaises(FileExistsError):
                public_inputs.prepare(folder)

    def test_pristine_gradle(self):
        script=(HERE/"clean.sh").read_text()
        self.assertNotIn("gradle --version",script)
        self.assertIn("GRADLE_USER_HOME=",script)
        self.assertIn("PIP_NO_CACHE_DIR=1",script)

    def test_list_not_suppressed_when_namespace_empty(self):
        j=gke.Job.__new__(gke.Job)
        def fake(*args,**kwargs):
            if "--ignore-not-found" in args:
                return b""
            return b'{"items":[]}'
        with patch.object(j,"api",fake):
            self.assertIsNone(j.get("job","km-absent"))
            self.assertEqual(j.get("jobs"),{"items":[]})
            self.assertEqual(j.get("pods","-l","batch.kubernetes.io/job-name=km-absent"),{"items":[]})
            self.assertEqual(j.get("networkpolicy"),{"items":[]})

    def test_job(self):
        hashes={n:"e"*64 for n in gke.INPUTS}
        spec=gke.manifest("km-unit","isolated",hashes)["spec"]
        self.assertEqual((spec["activeDeadlineSeconds"],spec["backoffLimit"],spec["completions"],spec["parallelism"]),(1710,0,1,1))
        pod=spec["template"]["spec"]
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(pod["restartPolicy"],"Never")
        self.assertEqual(len(pod["containers"]),1)
        self.assertEqual(spec["template"]["metadata"]["annotations"]["cluster-autoscaler.kubernetes.io/safe-to-evict"],"false")
        self.assertEqual(pod["containers"][0]["resources"]["requests"],{"cpu":"3","memory":"10Gi","ephemeral-storage":"10Gi"})
        self.assertNotIn("priorityClassName",pod)
        self.assertEqual(pod["volumes"],[{"name":"scratch","emptyDir":{"sizeLimit":"10Gi"}}])
        with self.assertRaises(ValueError):
            gke.manifest("km-unit","isolated",dict(hashes,cached="f"*64))

if __name__=="__main__":
    unittest.main()
