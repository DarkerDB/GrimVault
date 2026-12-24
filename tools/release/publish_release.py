"""Publish versioned GrimVault release artifacts write-once with a channel manifest."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import sys
import tempfile

if __package__:
   from .checksum import verify_checksum
   from .release_store import (
      LocalStore,
      ReleaseManifest,
      ReleaseStore,
      S3Store,
      resolve_prefix,
   )
   from .winsparkle_version import VERSION, is_prerelease
else:
   from checksum import verify_checksum
   from release_store import (
      LocalStore,
      ReleaseManifest,
      ReleaseStore,
      S3Store,
      resolve_prefix,
   )
   from winsparkle_version import VERSION, is_prerelease


IMMUTABLE_CACHE_CONTROL = "public, max-age=31536000, immutable"


@dataclass
class PublishResult:
   """Summary of immutable objects written by ``publish_release``.

   JSON representation:
      {
         "version": "2.1.3",
         "target_env": "prod",
         "channel": "stable",
         "installer_url": "https://releases.darkerdb.com/grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
         "sha256": "1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0",
         "uploaded_keys": [
            "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
            "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe.sha256",
            "grimvault/2.1.3/release.json"
         ]
      }
   """

   version: str
   target_env: str
   channel: str
   installer_url: str
   sha256: str
   uploaded_keys: list [str] = field (default_factory=list)


def publish_release (
   *,
   store: ReleaseStore,
   artifacts_dir: Path,
   target_env: str,
   channel: str,
   raw_version: str,
) -> PublishResult:
   """Verify staged artifacts and upload them write-once with ``release.json``.

   Refuses to overwrite any existing versioned installer, checksum, symbols
   archive, or manifest (raising ``FileExistsError`` so a conflicting second
   publish leaves the original published bytes untouched).

      publish_release (
         store=LocalStore (Path ("/tmp/store")),
         artifacts_dir=Path ("/tmp/artifacts"),
         target_env="prod",
         channel="stable",
         raw_version="2.1.3",
      )
      -> {
            "version": "2.1.3",
            "target_env": "prod",
            "channel": "stable",
            "installer_url": "https://releases.darkerdb.com/grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
            "sha256": "1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0",
            "uploaded_keys": [
               "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
               "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe.sha256",
               "grimvault/2.1.3/release.json"
            ]
         }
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
   installer_path = artifacts_dir / installer_name
   checksum_path = artifacts_dir / f"{installer_name}.sha256"

   if not installer_path.is_file ():
      raise FileNotFoundError (f"staged installer not found: {installer_path}")

   digest = verify_checksum (installer_path, checksum_path)

   manifest = ReleaseManifest (
      version=version,
      target_env=target_env,
      channel=channel,
      installer=installer_name,
      sha256=digest,
   )

   installer_key = f"{prefix}/{version}/{installer_name}"
   checksum_key = f"{installer_key}.sha256"
   manifest_key = f"{prefix}/{version}/release.json"

   uploaded_keys: list [str] = []

   with tempfile.TemporaryDirectory (prefix="grimvault-publish-") as raw_dir:
      manifest_path = Path (raw_dir) / "release.json"
      manifest_path.write_text (manifest.to_json (), encoding="utf-8")

      store.upload_immutable (
         installer_path,
         installer_key,
         cache_control=IMMUTABLE_CACHE_CONTROL,
         content_type="application/vnd.microsoft.portable-executable",
      )
      uploaded_keys.append (installer_key)

      store.upload_immutable (
         checksum_path,
         checksum_key,
         cache_control=IMMUTABLE_CACHE_CONTROL,
         content_type="text/plain; charset=utf-8",
      )
      uploaded_keys.append (checksum_key)

      store.upload_immutable (
         manifest_path,
         manifest_key,
         cache_control=IMMUTABLE_CACHE_CONTROL,
         content_type="application/json; charset=utf-8",
      )
      uploaded_keys.append (manifest_key)

      for symbols_path in sorted (artifacts_dir.glob ("GrimVault-Symbols-*.zip")):
         symbols_key = f"{prefix}/{version}/{symbols_path.name}"
         store.upload_immutable (
            symbols_path,
            symbols_key,
            cache_control=IMMUTABLE_CACHE_CONTROL,
            content_type="application/zip",
         )
         uploaded_keys.append (symbols_key)

   return PublishResult (
      version=version,
      target_env=target_env,
      channel=channel,
      installer_url=f"https://releases.darkerdb.com/{installer_key}",
      sha256=digest,
      uploaded_keys=uploaded_keys,
   )


def main (argv: list [str] | None = None) -> int:
   """CLI entry point for write-once upload of staged release artifacts.

   Prints the direct download URL and returns ``0`` on success or ``1`` on
   validation, checksum, or overwrite-conflict errors.
   """
   options = _parse_args (argv)
   store: ReleaseStore

   if options.local_store is not None:
      store = LocalStore (options.local_store)
   else:
      store = S3Store (options.bucket, options.region)

   result = publish_release (
      store=store,
      artifacts_dir=options.artifacts_dir,
      target_env=options.target_env,
      channel=options.channel,
      raw_version=options.version,
   )

   print (f"Direct download: {result.installer_url}")
   for key in result.uploaded_keys:
      print (f"  uploaded (write-once): {key}")

   return 0


def _parse_args (argv: list [str] | None = None) -> argparse.Namespace:
   """Parse CLI arguments for ``publish_release.py``."""
   parser = argparse.ArgumentParser ()
   parser.add_argument ("--bucket", default="katforge-releases")
   parser.add_argument ("--region", default="us-west-2")
   parser.add_argument ("--local-store", type=Path, default=None)
   parser.add_argument ("--artifacts-dir", type=Path, required=True)
   parser.add_argument ("--target-env", choices=("dev", "qa", "prod"), required=True)
   parser.add_argument ("--channel", choices=("beta", "stable"), required=True)
   parser.add_argument ("--version", required=True)
   return parser.parse_args (argv)


if __name__ == "__main__":
   try:
      sys.exit (main ())
   except (OSError, RuntimeError, ValueError) as error:
      print (f"publish_release: {error}", file=sys.stderr)
      sys.exit (1)
