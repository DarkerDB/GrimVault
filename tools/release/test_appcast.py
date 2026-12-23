"""Release-gate tests for WinSparkle version comparison, appcast signing, and quiet releases."""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

from nacl.signing import SigningKey

sys.path.insert (0, str (Path (__file__).resolve ().parent))

from appcast import compare_versions, split_version, verify_checksum
from flag_release import LocalStore, flag_release


SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"
SCRIPT = Path (__file__).with_name ("appcast.py")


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
         str (SCRIPT),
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


class FlagReleaseTest (unittest.TestCase):
   def seed_quiet_release (
      self,
      store: LocalStore,
      target_env: str,
      version: str,
      payload: bytes,
   ) -> str:
      prefix = "grimvault" if target_env == "prod" else f"grimvault/{target_env}"
      name = f"GrimVault-Setup-{target_env}-{version}.exe"
      digest = hashlib.sha256 (payload).hexdigest ()

      installer_path = store.root / prefix / version / name
      installer_path.parent.mkdir (parents=True, exist_ok=True)
      installer_path.write_bytes (payload)

      checksum_path = store.root / prefix / version / f"{name}.sha256"
      checksum_path.write_text (f"{digest}  {name}\n", encoding="utf-8")
      return digest

   def read_feed_versions (self, path: Path) -> list [str]:
      root = ET.parse (path).getroot ()
      return [
         item.findtext (f"{{{SPARKLE}}}version") or ""
         for item in root.findall ("channel/item")
      ]

   def test_quiet_then_flag_updates_stable_beta_and_latest_with_exact_file (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         store = LocalStore (Path (raw_directory))
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            # Start with 2.1.2 on stable and 2.1.1 on beta (matching live state).
            self.seed_quiet_release (store, "prod", "2.1.1", b"beta-2.1.1-bytes")
            flag_release (
               store=store,
               target_env="prod",
               channel="beta",
               raw_version="2.1.1",
               public_key=public_key,
            )
            self.seed_quiet_release (store, "prod", "2.1.2", b"stable-2.1.2-bytes")
            flag_release (
               store=store,
               target_env="prod",
               channel="stable",
               raw_version="2.1.2",
               public_key=public_key,
            )

            # Publish a quiet 2.1.3: only its versioned directory exists; feeds stay at 2.1.2.
            quiet_payload = b"signed-quiet-2.1.3-exact-bytes"
            quiet_sha = self.seed_quiet_release (store, "prod", "2.1.3", quiet_payload)
            self.assertEqual (
               self.read_feed_versions (store.root / "grimvault/appcast.xml"),
               ["2.1.2"],
            )
            self.assertEqual (
               (store.root / "grimvault/latest/GrimVault-Setup.exe").read_bytes (),
               b"stable-2.1.2-bytes",
            )

            # Flag the tested 2.1.3 without rebuilding.
            result = flag_release (
               store=store,
               target_env="prod",
               channel="stable",
               raw_version="2.1.3",
               public_key=public_key,
            )
            self.assertEqual (result.version, "2.1.3")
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

   def test_stable_hotfix_skips_beta_feed_when_beta_is_already_newer (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         store = LocalStore (Path (raw_directory))
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.seed_quiet_release (store, "prod", "2.1.3", b"stable-2.1.3")
            flag_release (
               store=store,
               target_env="prod",
               channel="stable",
               raw_version="2.1.3",
               public_key=public_key,
            )
            self.seed_quiet_release (store, "prod", "2.2.0-rc.1", b"beta-2.2.0-rc.1")
            flag_release (
               store=store,
               target_env="prod",
               channel="beta",
               raw_version="2.2.0-rc.1",
               public_key=public_key,
            )

            # Flag a 2.1.4 stable hotfix: stable advances, beta stays on 2.2.0-rc.1.
            self.seed_quiet_release (store, "prod", "2.1.4", b"stable-2.1.4")
            result = flag_release (
               store=store,
               target_env="prod",
               channel="stable",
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
         store = LocalStore (Path (raw_directory))
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.seed_quiet_release (store, "qa", "2.1.3", b"qa-2.1.3")
            result = flag_release (
               store=store,
               target_env="qa",
               channel="stable",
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
         store = LocalStore (Path (raw_directory))
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            with self.assertRaises (FileNotFoundError):
               flag_release (
                  store=store,
                  target_env="prod",
                  channel="stable",
                  raw_version="2.1.9",
                  public_key=public_key,
               )

            self.seed_quiet_release (store, "prod", "2.1.3", b"stable-2.1.3")
            flag_release (
               store=store,
               target_env="prod",
               channel="stable",
               raw_version="2.1.3",
               public_key=public_key,
            )
            self.seed_quiet_release (store, "prod", "2.1.2", b"older-2.1.2")

            with self.assertRaises (ValueError):
               flag_release (
                  store=store,
                  target_env="prod",
                  channel="stable",
                  raw_version="2.1.2",
                  public_key=public_key,
               )

            with self.assertRaises (ValueError):
               flag_release (
                  store=store,
                  target_env="prod",
                  channel="stable",
                  raw_version="../2.1.3",
                  public_key=public_key,
               )

            with self.assertRaises (ValueError):
               flag_release (
                  store=store,
                  target_env="prod",
                  channel="stable",
                  raw_version="2.1.4-rc.1",
                  public_key=public_key,
               )
         finally:
            if old_priv is None:
               os.environ.pop ("APPCAST_ED25519_PRIV", None)
            else:
               os.environ ["APPCAST_ED25519_PRIV"] = old_priv

   def test_stable_flag_moves_prerelease_beta_users_to_final_release (self) -> None:
      with tempfile.TemporaryDirectory () as raw_directory:
         store = LocalStore (Path (raw_directory))
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.seed_quiet_release (store, "prod", "2.1.3-rc.1", b"beta-rc1-bytes")
            flag_release (
               store=store,
               target_env="prod",
               channel="beta",
               raw_version="2.1.3-rc.1",
               public_key=public_key,
            )

            self.seed_quiet_release (store, "prod", "2.1.3", b"stable-2.1.3-bytes")
            result = flag_release (
               store=store,
               target_env="prod",
               channel="stable",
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
         store = LocalStore (Path (raw_directory))
         key = SigningKey.generate ()
         public_key = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
         old_priv = os.environ.get ("APPCAST_ED25519_PRIV")
         os.environ ["APPCAST_ED25519_PRIV"] = base64.b64encode (bytes (key)).decode ("ascii")

         try:
            self.seed_quiet_release (store, "prod", "2.1.3", b"good-bytes")
            bad_exe = store.root / "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe"
            bad_exe.write_bytes (b"corrupted-bytes")

            with self.assertRaises (ValueError):
               flag_release (
                  store=store,
                  target_env="prod",
                  channel="stable",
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


if __name__ == "__main__":
   unittest.main ()
