"""Release-gate tests for WinSparkle version comparison, appcast signing, and quiet releases."""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import xml.etree.ElementTree as ET

from nacl.signing import SigningKey

RELEASE_DIR = Path (__file__).resolve ().parent
REPO_ROOT = RELEASE_DIR.parent.parent
sys.path.insert (0, str (RELEASE_DIR))

from checksum import verify_checksum
from flag_release import flag_release
from publish_release import publish_release
from release_store import LocalStore, S3Store
from winsparkle_version import compare_versions, split_version


SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"
APPCAST_SCRIPT = RELEASE_DIR / "appcast.py"
PUBLISH_SCRIPT = RELEASE_DIR / "publish_release.py"
FLAG_SCRIPT = RELEASE_DIR / "flag_release.py"


class VersionComparisonTest (unittest.TestCase):
   def test_splits_versions_like_winsparkle (self) -> None:
      self.assertEqual (split_version ("2.1.3"), ["2", ".", "1", ".", "3"])
      self.assertEqual (split_version ("2.1.3-rc.1"), ["2", ".", "1", ".", "3", "-rc", ".", "1"])
      self.assertEqual (split_version ("1.20rc3"), ["1", ".", "20", "rc", "3"])

   def test_orders_stable_and_prereleases_like_winsparkle (self) -> None:
      self.assertEqual (compare_versions ("2.1.3", "2.1.2"), 1)
      self.assertEqual (compare_versions ("2.1.2", "2.1.3"), -1)
      self.assertEqual (compare_versions ("2.1.2", "2.1.2"), 0)

      # Prerelease is strictly older than its matching final release.
      self.assertEqual (compare_versions ("2.1.3", "2.1.3-rc.1"), 1)
      self.assertEqual (compare_versions ("2.1.3-rc.1", "2.1.3"), -1)
      self.assertEqual (compare_versions ("2.1.3-rc.1", "2.1.2"), 1)

      # Numeric prerelease segments compare numerically, not lexicographically.
      self.assertEqual (compare_versions ("2.1.3-rc.10", "2.1.3-rc.2"), 1)
      self.assertEqual (compare_versions ("2.1.3-alpha.1", "2.1.3-beta.1"), -1)
      self.assertEqual (compare_versions ("2.1.3-beta.1", "2.1.3-rc.1"), -1)

      # WinSparkle Sparkle-compatibility edge cases.
      self.assertEqual (compare_versions ("1.5", "1.5b3"), 1)
      self.assertEqual (compare_versions ("1.5.1", "1.5"), 1)


class AppcastTest (unittest.TestCase):
   def run_generator (
      self,
      directory: Path,
      key: SigningKey,
      public_key: str,
      *,
      channel: str = "stable",
      version: str = "2.0.0",
      url: str = "https://releases.darkerdb.com/grimvault/2.0.0/GrimVault-Setup-prod-2.0.0.exe",
      existing: Path | None = None,
      checksum_file: Path | None = None,
      skip_if_older: bool = False,
   ) -> subprocess.CompletedProcess [str]:
      installer = directory / f"GrimVault-Setup-prod-{version}.exe"
      installer.write_bytes (b"signed-installer-fixture")
      output = directory / "appcast.xml"
      env = os.environ.copy ()
      env ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

      command = [
         sys.executable,
         str (APPCAST_SCRIPT),
         "--channel", channel,
         "--existing", str (existing or (directory / "missing.xml")),
         "--installer", str (installer),
         "--output", str (output),
         "--public-key", public_key,
         "--url", url,
         "--version", version,
      ]
      if checksum_file is not None:
         command.extend (["--checksum-file", str (checksum_file)])
      if skip_if_older:
         command.append ("--skip-if-older")

      return subprocess.run (
         command,
         capture_output=True,
         check=False,
         env=env,
         text=True,
      )

   def test_generates_a_verifiable_enclosure_signature (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         directory = Path (raw_directory)
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")

         result = self.run_generator (directory, key, public_key)
         self.assertEqual (result.returncode, 0, result.stderr)

         root = ET.parse (directory / "appcast.xml").getroot ()
         enclosure = root.find ("channel/item/enclosure")
         self.assertIsNotNone (enclosure)
         assert enclosure is not None
         signature = base64.b64decode (enclosure.attrib [f"{{{SPARKLE}}}edSignature"])
         key.verify_key.verify (b"signed-installer-fixture", signature)

   def test_rejects_a_mismatched_public_key (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         result = self.run_generator (
            Path (raw_directory),
            SigningKey.generate (),
            base64.b64encode (bytes (SigningKey.generate ().verify_key)).decode ("ascii"),
         )

         self.assertNotEqual (result.returncode, 0)
         self.assertIn ("does not match", result.stderr)

   def test_rejects_the_platform_release_host (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         key = SigningKey.generate ()
         result = self.run_generator (
            Path (raw_directory),
            key,
            base64.b64encode (bytes (key.verify_key)).decode ("ascii"),
            url="https://releases.katforge.com/grimvault/2.0.0/GrimVault-Setup.exe",
         )

         self.assertNotEqual (result.returncode, 0)
         self.assertIn ("releases.darkerdb.com/grimvault", result.stderr)

   def test_rejects_prerelease_on_stable_channel (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")

         result = self.run_generator (
            Path (raw_directory),
            key,
            public_key,
            channel="stable",
            version="2.1.3-rc.1",
            url="https://releases.darkerdb.com/grimvault/2.1.3-rc.1/GrimVault-Setup-prod-2.1.3-rc.1.exe",
         )

         self.assertNotEqual (result.returncode, 0)
         self.assertIn ("prerelease version", result.stderr)

   def test_refuses_downgrade_on_existing_feed (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         directory = Path (raw_directory)
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")

         first = self.run_generator (
            directory,
            key,
            public_key,
            version="2.1.3",
            url="https://releases.darkerdb.com/grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
         )
         self.assertEqual (first.returncode, 0, first.stderr)
         existing = directory / "existing.xml"
         existing.write_bytes ((directory / "appcast.xml").read_bytes ())

         downgrade = self.run_generator (
            directory,
            key,
            public_key,
            version="2.1.2",
            url="https://releases.darkerdb.com/grimvault/2.1.2/GrimVault-Setup-prod-2.1.2.exe",
            existing=existing,
         )
         self.assertNotEqual (downgrade.returncode, 0)
         self.assertIn ("refusing to offer 2.1.2", downgrade.stderr)

         prerelease_downgrade = self.run_generator (
            directory,
            key,
            public_key,
            channel="beta",
            version="2.1.3-rc.1",
            url="https://releases.darkerdb.com/grimvault/2.1.3-rc.1/GrimVault-Setup-prod-2.1.3-rc.1.exe",
            existing=existing,
         )
         self.assertNotEqual (prerelease_downgrade.returncode, 0)
         self.assertIn ("refusing to offer 2.1.3-rc.1", prerelease_downgrade.stderr)

   def test_skip_if_older_leaves_output_unwritten (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         directory = Path (raw_directory)
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")

         first = self.run_generator (
            directory,
            key,
            public_key,
            channel="beta",
            version="2.2.0-rc.1",
            url="https://releases.darkerdb.com/grimvault/2.2.0-rc.1/GrimVault-Setup-prod-2.2.0-rc.1.exe",
         )
         self.assertEqual (first.returncode, 0, first.stderr)
         existing = directory / "existing-beta.xml"
         existing.write_bytes ((directory / "appcast.xml").read_bytes ())
         (directory / "appcast.xml").unlink ()

         skipped = self.run_generator (
            directory,
            key,
            public_key,
            channel="beta",
            version="2.1.4",
            url="https://releases.darkerdb.com/grimvault/2.1.4/GrimVault-Setup-prod-2.1.4.exe",
            existing=existing,
            skip_if_older=True,
         )
         self.assertEqual (skipped.returncode, 0, skipped.stderr)
         self.assertFalse ((directory / "appcast.xml").exists ())
         self.assertIn ("skipped beta appcast", skipped.stdout)

   def test_verify_checksum_rejects_corruption (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         directory = Path (raw_directory)
         installer = directory / "GrimVault-Setup-prod-2.1.3.exe"
         installer.write_bytes (b"real-bytes")
         checksum = directory / "GrimVault-Setup-prod-2.1.3.exe.sha256"
         digest = hashlib.sha256 (b"real-bytes").hexdigest ()
         checksum.write_text (f"{digest}  {installer.name}\n", encoding="utf-8")

         self.assertEqual (verify_checksum (installer, checksum), digest)

         installer.write_bytes (b"tampered-bytes")
         with self.assertRaises (ValueError):
            verify_checksum (installer, checksum)


class PublishAndFlagReleaseTest (unittest.TestCase):
   def stage_artifacts (
      self,
      root: Path,
      target_env: str,
      version: str,
      payload: bytes,
   ) -> tuple [Path, str]:
      staged = root / f"stage-{target_env}-{version}-{hashlib.sha256 (payload).hexdigest () [:8]}"
      staged.mkdir (parents=True, exist_ok=True)
      name = f"GrimVault-Setup-{target_env}-{version}.exe"
      digest = hashlib.sha256 (payload).hexdigest ()
      (staged / name).write_bytes (payload)
      (staged / f"{name}.sha256").write_text (f"{digest}  {name}\n", encoding="utf-8")
      return staged, digest

   def publish_quiet (
      self,
      store: LocalStore,
      stage_root: Path,
      target_env: str,
      channel: str,
      version: str,
      payload: bytes,
   ) -> str:
      staged, digest = self.stage_artifacts (stage_root, target_env, version, payload)
      publish_release (
         store=store,
         artifacts_dir=staged,
         target_env=target_env,
         channel=channel,
         raw_version=version,
      )
      return digest

   def read_feed_versions (self, path: Path) -> list [str]:
      root = ET.parse (path).getroot ()
      return [
         item.findtext (f"{{{SPARKLE}}}version") or ""
         for item in root.findall ("channel/item")
      ]

   def test_quiet_then_flag_updates_stable_beta_and_latest_with_exact_file (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            # Start with 2.1.2 on stable and 2.1.1 on beta (matching live state).
            self.publish_quiet (store, stages, "prod", "beta", "2.1.1", b"beta-2.1.1-bytes")
            flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.1",
               public_key=public_key,
            )
            self.publish_quiet (store, stages, "prod", "stable", "2.1.2", b"stable-2.1.2-bytes")
            flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.2",
               public_key=public_key,
            )

            # Publish a quiet 2.1.3: only its versioned directory exists; feeds stay at 2.1.2.
            quiet_payload = b"signed-quiet-2.1.3-exact-bytes"
            quiet_sha = self.publish_quiet (store, stages, "prod", "stable", "2.1.3", quiet_payload)
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast.xml"),
               ["2.1.2"],
            )
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe").read_bytes (),
               b"stable-2.1.2-bytes",
            )

            # Flag the tested 2.1.3 without rebuilding (channel derived from release.json).
            result = flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.3",
               public_key=public_key,
            )
            self.assertEqual (result.version, "2.1.3")
            self.assertEqual (result.channel, "stable")
            self.assertEqual (
               result.updated_feeds,
               ["grimvault/appcast.xml", "grimvault/appcast-beta.xml"],
            )
            self.assertEqual (result.skipped_feeds, [])
            self.assertTrue (result.updated_latest)

            # Both feeds offer 2.1.3 first, and latest/ carries the exact tested bytes.
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast.xml"),
               ["2.1.3", "2.1.2"],
            )
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast-beta.xml"),
               ["2.1.3", "2.1.2", "2.1.1"],
            )
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe").read_bytes (),
               quiet_payload,
            )
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe.sha256").read_text (encoding="utf-8"),
               f"{quiet_sha}  GrimVault-Setup.exe\n",
            )
            self.assertEqual (
               store.uploads ["grimvault/appcast.xml"],
               ("no-store, max-age=0", "application/rss+xml; charset=utf-8"),
            )
            self.assertEqual (
               store.uploads ["grimvault/appcast-beta.xml"],
               ("no-store, max-age=0", "application/rss+xml; charset=utf-8"),
            )
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_second_quiet_publish_refuses_to_overwrite_existing_version (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"

         first_payload = b"first-9-b"
         first_sha = self.publish_quiet (store, stages, "prod", "stable", "2.1.3", first_payload)

         second_stage, _ = self.stage_artifacts (stages, "prod", "2.1.3", b"second-13-byt")
         with self.assertRaises (FileExistsError):
            publish_release (
               store=store,
               artifacts_dir=second_stage,
               target_env="prod",
               channel="stable",
               raw_version="2.1.3",
            )

         exe_path = store.root / "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe"
         sha_path = store.root / "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe.sha256"
         self.assertEqual (exe_path.read_bytes (), first_payload)
         self.assertEqual (
            sha_path.read_text (encoding="utf-8"),
            f"{first_sha}  GrimVault-Setup-prod-2.1.3.exe\n",
         )

   def test_s3_upload_immutable_uses_if_none_match_and_reports_412 (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         sample = Path (raw_directory) / "GrimVault-Setup-prod-2.1.3.exe"
         sample.write_bytes (b"fixture")
         store = S3Store ("katforge-releases", "us-west-2")

         ok = subprocess.CompletedProcess (args=[], returncode=0, stdout="", stderr="")
         with mock.patch ("release_store.subprocess.run", return_value=ok) as run_mock:
            store.upload_immutable (
               sample,
               "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
               "public, max-age=31536000, immutable",
               "application/vnd.microsoft.portable-executable",
            )
            cmd = run_mock.call_args [0] [0]
            self.assertEqual (cmd [:3], ["aws", "s3api", "put-object"])
            self.assertIn ("--if-none-match", cmd)
            self.assertEqual (cmd [cmd.index ("--if-none-match") + 1], "*")

         conflict = subprocess.CompletedProcess (
            args=[],
            returncode=254,
            stdout="",
            stderr="An error occurred (PreconditionFailed) when calling the PutObject operation",
         )
         with mock.patch ("release_store.subprocess.run", return_value=conflict):
            with self.assertRaises (FileExistsError):
               store.upload_immutable (
                  sample,
                  "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
                  "public, max-age=31536000, immutable",
                  "application/vnd.microsoft.portable-executable",
               )

   def test_beta_build_with_final_version_cannot_be_flagged_as_stable (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            beta_payload = b"https://releases.darkerdb.com/grimvault/appcast-beta.xml"
            self.publish_quiet (store, stages, "prod", "beta", "2.1.3", beta_payload)

            # Explicitly requesting stable must fail closed before writing anything.
            with self.assertRaisesRegex (ValueError, "built for beta channel, cannot flag as stable"):
               flag_release (
                  store=store,
                  target_env="prod",
                  channel="stable",
                  raw_version="2.1.3",
                  public_key=public_key,
               )
            self.assertFalse ((store.root / "grimvault/appcast.xml").exists ())
            self.assertFalse ((store.root / "grimvault/appcast-beta.xml").exists ())
            self.assertFalse ((store.root / "grimvault/latest/GrimVault-Setup.exe").exists ())

            # Omitting channel derives beta from release.json and touches ONLY beta.
            result = flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.3",
               public_key=public_key,
            )
            self.assertEqual (result.channel, "beta")
            self.assertEqual (result.updated_feeds, ["grimvault/appcast-beta.xml"])
            self.assertFalse (result.updated_latest)
            self.assertFalse ((store.root / "grimvault/appcast.xml").exists ())
            self.assertFalse ((store.root / "grimvault/latest/GrimVault-Setup.exe").exists ())
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_stable_hotfix_skips_beta_feed_when_beta_is_already_newer (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.publish_quiet (store, stages, "prod", "stable", "2.1.3", b"stable-2.1.3")
            flag_release (store=store, target_env="prod", raw_version="2.1.3", public_key=public_key)

            self.publish_quiet (store, stages, "prod", "beta", "2.2.0-rc.1", b"beta-2.2.0-rc.1")
            flag_release (store=store, target_env="prod", raw_version="2.2.0-rc.1", public_key=public_key)

            # Flag a 2.1.4 stable hotfix: stable advances, beta stays on 2.2.0-rc.1.
            self.publish_quiet (store, stages, "prod", "stable", "2.1.4", b"stable-2.1.4")
            result = flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.4",
               public_key=public_key,
            )

            self.assertEqual (result.updated_feeds, ["grimvault/appcast.xml"])
            self.assertEqual (result.skipped_feeds, ["grimvault/appcast-beta.xml"])
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast.xml"),
               ["2.1.4", "2.1.3"],
            )
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast-beta.xml"),
               ["2.2.0-rc.1", "2.1.3"],
            )
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_qa_flag_does_not_touch_prod_latest (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.publish_quiet (store, stages, "qa", "stable", "2.1.3", b"qa-2.1.3")
            result = flag_release (
               store=store,
               target_env="qa",
               raw_version="2.1.3",
               public_key=public_key,
            )
            self.assertFalse (result.updated_latest)
            self.assertEqual (
               result.updated_feeds,
               ["grimvault/qa/appcast.xml", "grimvault/qa/appcast-beta.xml"],
            )
            self.assertFalse ((store.root / "grimvault/latest/GrimVault-Setup.exe").exists ())
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_flag_refuses_downgrade_and_missing_artifact (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            with self.assertRaises (FileNotFoundError):
               flag_release (
                  store=store,
                  target_env="prod",
                  raw_version="2.1.9",
                  public_key=public_key,
               )

            self.publish_quiet (store, stages, "prod", "stable", "2.1.3", b"stable-2.1.3")
            flag_release (store=store, target_env="prod", raw_version="2.1.3", public_key=public_key)
            self.publish_quiet (store, stages, "prod", "stable", "2.1.2", b"older-2.1.2")

            with self.assertRaises (ValueError):
               flag_release (
                  store=store,
                  target_env="prod",
                  raw_version="2.1.2",
                  public_key=public_key,
               )

            with self.assertRaises (ValueError):
               flag_release (
                  store=store,
                  target_env="prod",
                  raw_version="../2.1.3",
                  public_key=public_key,
               )

            with self.assertRaises (ValueError):
               self.publish_quiet (store, stages, "prod", "stable", "2.1.4-rc.1", b"bad-prerelease")
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_stable_flag_moves_prerelease_beta_users_to_final_release (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.publish_quiet (store, stages, "prod", "beta", "2.1.3-rc.1", b"beta-rc1-bytes")
            flag_release (store=store, target_env="prod", raw_version="2.1.3-rc.1", public_key=public_key)

            self.publish_quiet (store, stages, "prod", "stable", "2.1.3", b"stable-2.1.3-bytes")
            result = flag_release (
               store=store,
               target_env="prod",
               raw_version="v2.1.3",
               public_key=public_key,
            )

            self.assertEqual (result.version, "2.1.3")
            self.assertEqual (
               result.updated_feeds,
               ["grimvault/appcast.xml", "grimvault/appcast-beta.xml"],
            )
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast-beta.xml"),
               ["2.1.3", "2.1.3-rc.1"],
            )
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_flag_aborts_before_touching_feeds_when_checksum_mismatches (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.publish_quiet (store, stages, "prod", "stable", "2.1.3", b"good-bytes")
            store.uploads.clear ()
            bad_exe = store.root / "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe"
            bad_exe.write_bytes (b"corrupted-bytes")

            with self.assertRaises (ValueError):
               flag_release (
                  store=store,
                  target_env="prod",
                  raw_version="2.1.3",
                  public_key=public_key,
               )

            self.assertEqual (store.uploads, {})
            self.assertFalse ((store.root / "grimvault/appcast.xml").exists ())
            self.assertFalse ((store.root / "grimvault/latest/GrimVault-Setup.exe").exists ())
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_cli_scripts_run_directly_end_to_end (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store_dir = root / "store"
         stages = root / "stages"
         staged, _ = self.stage_artifacts (stages, "prod", "2.1.3", b"cli-direct-bytes")
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         env = os.environ.copy ()
         env ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         pub = subprocess.run (
            [
               sys.executable, str (PUBLISH_SCRIPT),
               "--local-store", str (store_dir),
               "--artifacts-dir", str (staged),
               "--target-env", "prod",
               "--channel", "stable",
               "--version", "2.1.3",
            ],
            capture_output=True,
            check=False,
            env=env,
            text=True,
         )
         self.assertEqual (pub.returncode, 0, pub.stderr)
         self.assertIn ("Direct download:", pub.stdout)

         flg = subprocess.run (
            [
               sys.executable, str (FLAG_SCRIPT),
               "--local-store", str (store_dir),
               "--target-env", "prod",
               "--version", "2.1.3",
               "--public-key", public_key,
            ],
            capture_output=True,
            check=False,
            env=env,
            text=True,
         )
         self.assertEqual (flg.returncode, 0, flg.stderr)
         self.assertIn ("promoted GrimVault 2.1.3 (stable, everyone", flg.stdout)
         self.assertEqual (
            self.read_feed_versions (store_dir / "grimvault/appcast.xml"),
            ["2.1.3"],
         )

   def test_website_only_updates_latest_without_touching_feeds_then_everyone_succeeds (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            # Start with live-like state: 2.1.1 on beta, 2.1.2 on stable + latest.
            self.publish_quiet (store, stages, "prod", "beta", "2.1.1", b"beta-2.1.1")
            flag_release (store=store, target_env="prod", raw_version="2.1.1", public_key=public_key)
            self.publish_quiet (store, stages, "prod", "stable", "2.1.2", b"stable-2.1.2")
            flag_release (store=store, target_env="prod", raw_version="2.1.2", public_key=public_key)

            stable_before = (store.root / "grimvault/appcast.xml").read_bytes ()
            beta_before = (store.root / "grimvault/appcast-beta.xml").read_bytes ()

            # Stage 1 (link-only): publish 2.1.3 quietly.
            payload_213 = b"signed-website-2.1.3-bytes"
            sha_213 = self.publish_quiet (store, stages, "prod", "stable", "2.1.3", payload_213)
            store.uploads.clear ()

            # Stage 2 (website only): updates latest/ without touching either appcast.
            web_result = flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.3",
               rollout="website",
               public_key=public_key,
            )
            self.assertEqual (web_result.rollout, "website")
            self.assertEqual (web_result.updated_feeds, [])
            self.assertEqual (web_result.skipped_feeds, [])
            self.assertTrue (web_result.updated_latest)
            self.assertNotIn ("grimvault/appcast.xml", store.uploads)
            self.assertNotIn ("grimvault/appcast-beta.xml", store.uploads)
            self.assertEqual ((store.root / "grimvault/appcast.xml").read_bytes (), stable_before)
            self.assertEqual ((store.root / "grimvault/appcast-beta.xml").read_bytes (), beta_before)
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe").read_bytes (),
               payload_213,
            )
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe.sha256").read_text (encoding="utf-8"),
               f"{sha_213}  GrimVault-Setup.exe\n",
            )
            self.assertTrue ((store.root / "grimvault/latest/release.json").is_file ())

            # Stage 3 (everyone): succeeds cleanly after the website-only step.
            all_result = flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.3",
               rollout="everyone",
               public_key=public_key,
            )
            self.assertEqual (all_result.rollout, "everyone")
            self.assertEqual (
               all_result.updated_feeds,
               ["grimvault/appcast.xml", "grimvault/appcast-beta.xml"],
            )
            self.assertTrue (all_result.updated_latest)
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast.xml"),
               ["2.1.3", "2.1.2"],
            )
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast-beta.xml"),
               ["2.1.3", "2.1.2", "2.1.1"],
            )
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_website_downgrade_refused_from_latest_manifest_and_legacy_appcast (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            # Legacy store: appcast.xml is at 2.1.2, latest/release.json does not exist yet.
            self.publish_quiet (store, stages, "prod", "stable", "2.1.2", b"stable-2.1.2")
            flag_release (store=store, target_env="prod", raw_version="2.1.2", public_key=public_key)
            (store.root / "grimvault/latest/release.json").unlink ()

            self.publish_quiet (store, stages, "prod", "stable", "2.1.1", b"older-2.1.1")
            store.uploads.clear ()
            with self.assertRaisesRegex (ValueError, "refusing to move website download to 2.1.1"):
               flag_release (
                  store=store,
                  target_env="prod",
                  raw_version="2.1.1",
                  rollout="website",
                  public_key=public_key,
               )
            self.assertEqual (store.uploads, {})
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe").read_bytes (),
               b"stable-2.1.2",
            )

            # Website moves to 2.1.4 while appcast stays at 2.1.2; 2.1.3 must be refused
            # for both website-only and everyone rollouts without touching feeds or latest.
            self.publish_quiet (store, stages, "prod", "stable", "2.1.4", b"website-2.1.4")
            flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.4",
               rollout="website",
               public_key=public_key,
            )
            self.publish_quiet (store, stages, "prod", "stable", "2.1.3", b"older-2.1.3")
            store.uploads.clear ()

            for rollout in ("website", "everyone"):
               with self.assertRaisesRegex (ValueError, "refusing to move website download to 2.1.3"):
                  flag_release (
                     store=store,
                     target_env="prod",
                     raw_version="2.1.3",
                     rollout=rollout,
                     public_key=public_key,
                  )
            self.assertEqual (store.uploads, {})
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast.xml"),
               ["2.1.2"],
            )
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe").read_bytes (),
               b"website-2.1.4",
            )
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_website_only_rejects_beta_and_non_prod_builds (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store = LocalStore (root / "store")
         stages = root / "stages"

         self.publish_quiet (store, stages, "prod", "beta", "2.1.3", b"beta-2.1.3")
         self.publish_quiet (store, stages, "qa", "stable", "2.1.3", b"qa-2.1.3")
         store.uploads.clear ()

         with self.assertRaisesRegex (ValueError, "website-only rollout only applies to prod stable"):
            flag_release (
               store=store,
               target_env="prod",
               raw_version="2.1.3",
               rollout="website",
            )

         with self.assertRaisesRegex (ValueError, "website-only rollout only applies to prod stable"):
            flag_release (
               store=store,
               target_env="qa",
               raw_version="2.1.3",
               rollout="website",
            )

         self.assertEqual (store.uploads, {})
         self.assertFalse ((store.root / "grimvault/latest/GrimVault-Setup.exe").exists ())

   def test_cli_website_then_everyone_end_to_end (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         root = Path (raw_directory)
         store_dir = root / "store"
         stages = root / "stages"
         staged, _ = self.stage_artifacts (stages, "prod", "2.1.3", b"cli-staged-2.1.3")
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         env = os.environ.copy ()
         env ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         pub = subprocess.run (
            [
               sys.executable, str (PUBLISH_SCRIPT),
               "--local-store", str (store_dir),
               "--artifacts-dir", str (staged),
               "--target-env", "prod",
               "--channel", "stable",
               "--version", "2.1.3",
            ],
            capture_output=True,
            check=False,
            env=env,
            text=True,
         )
         self.assertEqual (pub.returncode, 0, pub.stderr)

         web = subprocess.run (
            [
               sys.executable, str (FLAG_SCRIPT),
               "--local-store", str (store_dir),
               "--target-env", "prod",
               "--rollout", "website",
               "--version", "2.1.3",
               "--public-key", public_key,
            ],
            capture_output=True,
            check=False,
            env=env,
            text=True,
         )
         self.assertEqual (web.returncode, 0, web.stderr)
         self.assertIn ("appcast feeds left untouched", web.stdout)
         self.assertFalse ((store_dir / "grimvault/appcast.xml").exists ())
         self.assertTrue ((store_dir / "grimvault/latest/GrimVault-Setup.exe").is_file ())

         everyone = subprocess.run (
            [
               sys.executable, str (FLAG_SCRIPT),
               "--local-store", str (store_dir),
               "--target-env", "prod",
               "--rollout", "everyone",
               "--version", "2.1.3",
               "--public-key", public_key,
            ],
            capture_output=True,
            check=False,
            env=env,
            text=True,
         )
         self.assertEqual (everyone.returncode, 0, everyone.stderr)
         self.assertEqual (
            self.read_feed_versions (store_dir / "grimvault/appcast.xml"),
            ["2.1.3"],
         )


class WorkflowConcurrencyTest (unittest.TestCase):
   def extract_concurrency_block (self, workflow_path: Path) -> tuple [str, str]:
      text = workflow_path.read_text (encoding="utf-8")
      match = re.search (
         r"^concurrency:\s*\n\s+group:\s*(.+)\n\s+cancel-in-progress:\s*(\S+)",
         text,
         re.MULTILINE,
      )
      self.assertIsNotNone (match, f"missing concurrency block in {workflow_path}")
      assert match is not None
      return match.group (1).strip (), match.group (2).strip ()

   def test_release_and_flag_workflows_share_per_env_concurrency_group (self) -> None:
      release_group, release_cancel = self.extract_concurrency_block (
         REPO_ROOT / ".github/workflows/release.yml"
      )
      flag_group, flag_cancel = self.extract_concurrency_block (
         REPO_ROOT / ".github/workflows/flag-release.yml"
      )

      self.assertEqual (release_cancel, "false")
      self.assertEqual (flag_cancel, "false")
      self.assertEqual (
         release_group,
         "release-grimvault-${{ github.event_name == 'release' && 'prod' || inputs.target_env }}",
      )
      self.assertEqual (
         flag_group,
         "release-grimvault-${{ inputs.target_env }}",
      )

   def test_workflows_expose_consistent_rollout_choices_and_safe_defaults (self) -> None:
      release_text = (REPO_ROOT / ".github/workflows/release.yml").read_text (encoding="utf-8")
      flag_text = (REPO_ROOT / ".github/workflows/flag-release.yml").read_text (encoding="utf-8")

      self.assertIn ("default: link-only", release_text)
      self.assertIn ("options: [ link-only, website, everyone ]", release_text)
      self.assertIn ("default: website", flag_text)
      self.assertIn ("options: [ website, everyone ]", flag_text)


if __name__ == "__main__":
   unittest.main ()
