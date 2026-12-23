"""Flag an already-published GrimVault release in WinSparkle feeds and latest/."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Protocol

try:
   from tools.release.appcast import (
      VERSION,
      is_prerelease,
      update_feed,
      verify_checksum,
   )
except ImportError:
   from appcast import (
      VERSION,
      is_prerelease,
      update_feed,
      verify_checksum,
   )


PUBLIC_KEY_DEFAULT = "zqNoGIvc3ZHM3bzq59W7hUkseoIODaMd/nsXn42sXRU="
NOT_FOUND_PATTERN = re.compile (r"\(404\)|Not Found|NoSuchKey")

PREFIX_BY_ENV = {
   "dev": "grimvault/dev",
   "qa": "grimvault/qa",
   "prod": "grimvault",
}


class ReleaseStore (Protocol):
   """Storage boundary for downloading published installers and writing feeds."""

   def download (self, key: str, destination: Path) -> None: ...
   def download_optional (self, key: str, destination: Path) -> bool: ...
   def upload (self, source: Path, key: str, cache_control: str, content_type: str) -> None: ...


@dataclass
class FlagResult:
   """Summary of which release artifacts and feeds ``flag_release`` updated.

   Example:
      FlagResult (
         version="2.1.3",
         installer_url="https://releases.darkerdb.com/grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
         sha256="<64-hex>",
         updated_feeds=["grimvault/appcast.xml", "grimvault/appcast-beta.xml"],
         skipped_feeds=[],
         updated_latest=True,
      )
   """

   version: str
   installer_url: str
   sha256: str
   updated_feeds: list [str] = field (default_factory=list)
   skipped_feeds: list [str] = field (default_factory=list)
   updated_latest: bool = False


def flag_release (
   *,
   store: ReleaseStore,
   target_env: str,
   channel: str,
   raw_version: str,
   public_key: str = PUBLIC_KEY_DEFAULT,
) -> FlagResult:
   """Flag an already-published GrimVault installer for auto-updaters.

   Downloads the exact signed installer and ``.sha256`` from ``store``, verifies
   the checksum, updates the target channel feed (failing on any downgrade),
   advances ``appcast-beta.xml`` when flagging ``stable`` (skipping if beta is
   already newer), and updates ``grimvault/latest/`` for ``prod`` + ``stable``.

      flag_release (
         store=LocalStore (Path ("/tmp/store")),
         target_env="prod",
         channel="stable",
         raw_version="2.1.3",
         public_key="<b64>",
      ) -> FlagResult (
         version="2.1.3",
         updated_feeds=["grimvault/appcast.xml", "grimvault/appcast-beta.xml"],
         skipped_feeds=[],
         updated_latest=True,
      )
   """
   prefix = resolve_prefix (target_env)
   version = raw_version.removeprefix ("v")

   if not VERSION.fullmatch (version):
      raise ValueError (f"invalid release version: {raw_version}")

   if channel not in ("stable", "beta"):
      raise ValueError (f"unknown release channel: {channel}")

   if channel == "stable" and is_prerelease (version):
      raise ValueError (f"prerelease version {version} cannot ship on the stable channel")

   installer_name = f"GrimVault-Setup-{target_env}-{version}.exe"
   installer_key = f"{prefix}/{version}/{installer_name}"
   checksum_key = f"{installer_key}.sha256"
   installer_url = f"https://releases.darkerdb.com/{installer_key}"

   with tempfile.TemporaryDirectory (prefix="grimvault-flag-") as raw_dir:
      work = Path (raw_dir)
      installer_path = work / installer_name
      checksum_path = work / f"{installer_name}.sha256"

      store.download (installer_key, installer_path)
      store.download (checksum_key, checksum_path)
      digest = verify_checksum (installer_path, checksum_path)

      result = FlagResult (
         version=version,
         installer_url=installer_url,
         sha256=digest,
      )

      primary_feed = "appcast-beta.xml" if channel == "beta" else "appcast.xml"
      _promote_feed (
         store=store,
         work=work,
         feed_key=f"{prefix}/{primary_feed}",
         channel_name=channel,
         installer_path=installer_path,
         public_key=public_key,
         installer_url=installer_url,
         version=version,
         skip_if_older=False,
         result=result,
      )

      if channel == "stable":
         _promote_feed (
            store=store,
            work=work,
            feed_key=f"{prefix}/appcast-beta.xml",
            channel_name="beta",
            installer_path=installer_path,
            public_key=public_key,
            installer_url=installer_url,
            version=version,
            skip_if_older=True,
            result=result,
         )

      if target_env == "prod" and channel == "stable":
         latest_sha_path = work / "latest.sha256"
         latest_sha_path.write_text (f"{digest}  GrimVault-Setup.exe\n", encoding="utf-8")

         store.upload (
            installer_path,
            "grimvault/latest/GrimVault-Setup.exe",
            cache_control="no-store, max-age=0",
            content_type="application/vnd.microsoft.portable-executable",
         )
         store.upload (
            latest_sha_path,
            "grimvault/latest/GrimVault-Setup.exe.sha256",
            cache_control="no-store, max-age=0",
            content_type="text/plain; charset=utf-8",
         )
         result.updated_latest = True

      return result


def resolve_prefix (target_env: str) -> str:
   """Map a GrimVault target environment name to its S3 key prefix.

      resolve_prefix ("prod") -> "grimvault"
      resolve_prefix ("qa")   -> "grimvault/qa"
      resolve_prefix ("dev")  -> "grimvault/dev"
   """
   if target_env not in PREFIX_BY_ENV:
      raise ValueError (f"unknown target environment: {target_env}")
   return PREFIX_BY_ENV [target_env]


class LocalStore:
   """Filesystem-backed ``ReleaseStore`` for offline tests without S3 access.

   Keys map directly to relative paths under ``root``, and ``uploads`` records
   each uploaded object's headers for assertions.
   """

   def __init__ (self, root: Path) -> None:
      self.root = root
      self.uploads: dict [str, tuple [str, str]] = {}

   def download (self, key: str, destination: Path) -> None:
      """Copy ``key`` from ``root`` to ``destination`` or raise ``FileNotFoundError``."""
      source = self.root / key
      if not source.is_file ():
         raise FileNotFoundError (f"release artifact not found in store: {key}")
      destination.parent.mkdir (parents=True, exist_ok=True)
      shutil.copyfile (source, destination)

   def download_optional (self, key: str, destination: Path) -> bool:
      """Copy ``key`` if present and return ``True``, else return ``False``."""
      source = self.root / key
      if not source.is_file ():
         return False
      destination.parent.mkdir (parents=True, exist_ok=True)
      shutil.copyfile (source, destination)
      return True

   def upload (
      self,
      source: Path,
      key: str,
      cache_control: str,
      content_type: str,
   ) -> None:
      """Write ``source`` to ``root / key`` and record its cache and MIME headers."""
      target = self.root / key
      target.parent.mkdir (parents=True, exist_ok=True)
      shutil.copyfile (source, target)
      self.uploads [key] = (cache_control, content_type)


class S3Store:
   """AWS CLI-backed ``ReleaseStore`` that fails closed on non-404 probe errors."""

   def __init__ (self, bucket: str, region: str) -> None:
      self.bucket = bucket
      self.region = region

   def download (self, key: str, destination: Path) -> None:
      """Download required object ``s3://<bucket>/<key>`` to ``destination``."""
      _run_aws ([
         "s3", "cp", f"s3://{self.bucket}/{key}", str (destination),
         "--region", self.region, "--no-progress",
      ])

   def download_optional (self, key: str, destination: Path) -> bool:
      """Download ``key`` when present; return ``False`` only on confirmed 404."""
      probe = subprocess.run (
         [
            "aws", "s3api", "head-object",
            "--bucket", self.bucket,
            "--key", key,
            "--region", self.region,
         ],
         capture_output=True,
         check=False,
         text=True,
      )

      if probe.returncode == 0:
         self.download (key, destination)
         return True

      error_text = f"{probe.stdout}\n{probe.stderr}"
      if NOT_FOUND_PATTERN.search (error_text):
         return False

      raise RuntimeError (
         f"cannot confirm whether {key} exists (refusing to publish a truncated feed): "
         f"{error_text.strip ()}"
      )

   def upload (
      self,
      source: Path,
      key: str,
      cache_control: str,
      content_type: str,
   ) -> None:
      """Upload ``source`` to ``s3://<bucket>/<key>`` with explicit HTTP headers."""
      _run_aws ([
         "s3", "cp", str (source), f"s3://{self.bucket}/{key}",
         "--region", self.region,
         "--no-progress",
         "--cache-control", cache_control,
         "--content-type", content_type,
      ])


def main (argv: list [str] | None = None) -> int:
   """CLI entry point for flagging an already-published GrimVault release.

   Prints updated and skipped feeds plus ``latest`` status, returning ``0`` on
   success and ``1`` on validation, checksum, signing, or storage errors.
   """
   options = _parse_args (argv)
   store: ReleaseStore

   if options.local_store is not None:
      store = LocalStore (options.local_store)
   else:
      store = S3Store (options.bucket, options.region)

   result = flag_release (
      store=store,
      target_env=options.target_env,
      channel=options.channel,
      raw_version=options.version,
      public_key=options.public_key,
   )

   print (f"flagged GrimVault {result.version} ({result.installer_url})")
   for feed in result.updated_feeds:
      print (f"  updated feed: {feed}")
   for feed in result.skipped_feeds:
      print (f"  skipped feed (already newer): {feed}")
   if result.updated_latest:
      print ("  updated latest: grimvault/latest/GrimVault-Setup.exe")

   return 0


def _promote_feed (
   *,
   store: ReleaseStore,
   work: Path,
   feed_key: str,
   channel_name: str,
   installer_path: Path,
   public_key: str,
   installer_url: str,
   version: str,
   skip_if_older: bool,
   result: FlagResult,
) -> None:
   """Fetch, update, and upload a single appcast feed inside ``store``.

   Appends ``feed_key`` to ``result.updated_feeds`` when written or to
   ``result.skipped_feeds`` when skipped via ``skip_if_older``.
   """
   safe_name = feed_key.replace ("/", "_")
   existing_path = work / f"old_{safe_name}"
   output_path = work / f"new_{safe_name}"

   store.download_optional (feed_key, existing_path)
   wrote = update_feed (
      channel_name=channel_name,
      existing=existing_path,
      installer=installer_path,
      output=output_path,
      public_key=public_key,
      url=installer_url,
      version=version,
      skip_if_older=skip_if_older,
   )

   if not wrote:
      result.skipped_feeds.append (feed_key)
      return

   store.upload (
      output_path,
      feed_key,
      cache_control="no-store, max-age=0",
      content_type="application/rss+xml; charset=utf-8",
   )
   result.updated_feeds.append (feed_key)


def _run_aws (args: list [str]) -> None:
   """Execute an ``aws`` CLI command and raise ``RuntimeError`` on non-zero exit."""
   completed = subprocess.run (
      ["aws", *args],
      capture_output=True,
      check=False,
      text=True,
   )
   if completed.returncode != 0:
      detail = (completed.stderr or completed.stdout).strip ()
      raise RuntimeError (f"aws {' '.join (args [:2])} failed: {detail}")


def _parse_args (argv: list [str] | None = None) -> argparse.Namespace:
   """Parse CLI arguments for ``flag_release.py``."""
   parser = argparse.ArgumentParser ()
   parser.add_argument ("--bucket", default="katforge-releases")
   parser.add_argument ("--region", default="us-west-2")
   parser.add_argument ("--local-store", type=Path, default=None)
   parser.add_argument ("--target-env", choices=("dev", "qa", "prod"), required=True)
   parser.add_argument ("--channel", choices=("beta", "stable"), required=True)
   parser.add_argument ("--version", required=True)
   parser.add_argument ("--public-key", default=PUBLIC_KEY_DEFAULT)
   return parser.parse_args (argv)


if __name__ == "__main__":
   try:
      sys.exit (main ())
   except (OSError, RuntimeError, ValueError) as error:
      print (f"flag_release: {error}", file=sys.stderr)
      sys.exit (1)
