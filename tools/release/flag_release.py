"""Promote an already-published GrimVault release to the website and/or auto-update feeds."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from pathlib import Path
import sys
import tempfile

if __package__:
   from .appcast import read_feed_highest_version, update_feed
   from .checksum import verify_checksum
   from .release_store import (
      LocalStore,
      ReleaseManifest,
      ReleaseStore,
      S3Store,
      resolve_prefix,
   )
   from .winsparkle_version import VERSION, compare_versions, is_prerelease
else:
   from appcast import read_feed_highest_version, update_feed
   from checksum import verify_checksum
   from release_store import (
      LocalStore,
      ReleaseManifest,
      ReleaseStore,
      S3Store,
      resolve_prefix,
   )
   from winsparkle_version import VERSION, compare_versions, is_prerelease


PUBLIC_KEY_DEFAULT = "zqNoGIvc3ZHM3bzq59W7hUkseoIODaMd/nsXn42sXRU="
ROLLOUT_CHOICES = ("website", "everyone")


@dataclass
class FlagResult:
   """Summary of which release artifacts and feeds ``flag_release`` updated.

   JSON representation:
      {
         "version": "2.1.3",
         "channel": "stable",
         "rollout": "everyone",
         "installer_url": "https://releases.darkerdb.com/grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
         "sha256": "1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0",
         "updated_feeds": [
            "grimvault/appcast.xml",
            "grimvault/appcast-beta.xml"
         ],
         "skipped_feeds": [],
         "updated_latest": true
      }
   """

   version: str
   channel: str
   rollout: str
   installer_url: str
   sha256: str
   updated_feeds: list [str] = field (default_factory=list)
   skipped_feeds: list [str] = field (default_factory=list)
   updated_latest: bool = False


def flag_release (
   *,
   store: ReleaseStore,
   target_env: str,
   raw_version: str,
   channel: str | None = None,
   rollout: str = "everyone",
   public_key: str = PUBLIC_KEY_DEFAULT,
) -> FlagResult:
   """Promote an already-published GrimVault installer to ``website`` or ``everyone``.

   Reads the immutable ``release.json`` published alongside the installer to
   verify the baked update channel (deriving it when ``channel`` is omitted, or
   rejecting ``channel != manifest.channel`` before any write) and verifies the
   downloaded installer against both ``.sha256`` and ``release.json``.

   - ``rollout="website"`` updates only ``grimvault/latest/`` (``prod`` +
     ``stable`` only), leaving both appcast feeds untouched so installed
     clients are not notified.
   - ``rollout="everyone"`` updates the channel feed (advancing
     ``appcast-beta.xml`` when flagging ``stable`` if beta is older) and
     updates ``grimvault/latest/`` for ``prod`` + ``stable``.

   Refuses any downgrade or damaged version record on either ``grimvault/latest/``
   or the target feed before writing any object. When updating ``grimvault/latest/``,
   writes ``grimvault/latest/release.json`` first to reserve the new minimum
   version before replacing ``GrimVault-Setup.exe`` and ``.sha256``; if a later
   upload is interrupted, older versions are refused and retrying the same
   version completes the update.

      flag_release (
         store=LocalStore (Path ("/tmp/store")),
         target_env="prod",
         raw_version="2.1.3",
         rollout="website",
      )
      -> {
            "version": "2.1.3",
            "channel": "stable",
            "rollout": "website",
            "installer_url": "https://releases.darkerdb.com/grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
            "sha256": "1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0",
            "updated_feeds": [],
            "skipped_feeds": [],
            "updated_latest": true
         }
   """
   prefix = resolve_prefix (target_env)
   version = raw_version.removeprefix ("v")

   if not VERSION.fullmatch (version):
      raise ValueError (f"invalid release version: {raw_version}")

   if channel is not None and channel not in ("stable", "beta"):
      raise ValueError (f"unknown release channel: {channel}")

   if rollout not in ROLLOUT_CHOICES:
      raise ValueError (f"unknown rollout target: {rollout}")

   if rollout == "website" and target_env != "prod":
      raise ValueError (
         f"website-only rollout only applies to prod stable releases "
         f"(got target_env={target_env}; choose rollout everyone for {target_env} feeds)"
      )

   installer_name = f"GrimVault-Setup-{target_env}-{version}.exe"
   installer_key = f"{prefix}/{version}/{installer_name}"
   checksum_key = f"{installer_key}.sha256"
   manifest_key = f"{prefix}/{version}/release.json"
   installer_url = f"https://releases.darkerdb.com/{installer_key}"

   with tempfile.TemporaryDirectory (prefix="grimvault-flag-") as raw_dir:
      work = Path (raw_dir)
      manifest_path = work / "release.json"
      installer_path = work / installer_name
      checksum_path = work / f"{installer_name}.sha256"

      store.download (manifest_key, manifest_path)
      manifest = ReleaseManifest.from_json (manifest_path.read_text (encoding="utf-8"))

      if manifest.version != version:
         raise ValueError (
            f"release.json version {manifest.version} does not match requested {version}"
         )
      if manifest.target_env != target_env:
         raise ValueError (
            f"release.json target_env {manifest.target_env} does not match requested {target_env}"
         )
      if manifest.installer != installer_name:
         raise ValueError (
            f"release.json installer {manifest.installer} does not match {installer_name}"
         )

      effective_channel = manifest.channel
      if channel is not None and channel != effective_channel:
         raise ValueError (
            f"published build {version} was built for {effective_channel} channel, "
            f"cannot flag as {channel}"
         )

      if effective_channel == "stable" and is_prerelease (version):
         raise ValueError (f"prerelease version {version} cannot ship on the stable channel")

      can_update_latest = target_env == "prod" and effective_channel == "stable"
      if rollout == "website" and not can_update_latest:
         raise ValueError (
            f"website-only rollout only applies to prod stable releases "
            f"(got target_env={target_env}, channel={effective_channel})"
         )

      store.download (installer_key, installer_path)
      store.download (checksum_key, checksum_path)
      digest = verify_checksum (installer_path, checksum_path)

      if digest != manifest.sha256:
         raise ValueError (
            f"checksum mismatch against release.json for {installer_name}: "
            f"{digest} != {manifest.sha256}"
         )

      if can_update_latest:
         website_floor = _current_website_floor (store=store, work=work)
         if website_floor is not None and compare_versions (version, website_floor) < 0:
            raise ValueError (
               f"refusing to move website download to {version}: "
               f"grimvault/latest/ already serves newer version {website_floor}"
            )

      result = FlagResult (
         version=version,
         channel=effective_channel,
         rollout=rollout,
         installer_url=installer_url,
         sha256=digest,
      )

      if rollout == "everyone":
         primary_feed = "appcast-beta.xml" if effective_channel == "beta" else "appcast.xml"
         _promote_feed (
            store=store,
            work=work,
            feed_key=f"{prefix}/{primary_feed}",
            channel_name=effective_channel,
            installer_path=installer_path,
            public_key=public_key,
            installer_url=installer_url,
            version=version,
            skip_if_older=False,
            result=result,
         )

         if effective_channel == "stable":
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

      if can_update_latest:
         latest_manifest_path = work / "latest.release.json"
         latest_manifest_path.write_text (manifest.to_json (), encoding="utf-8")
         latest_sha_path = work / "latest.sha256"
         latest_sha_path.write_text (f"{digest}  GrimVault-Setup.exe\n", encoding="utf-8")

         # Reserve the new minimum website version before exposing the new
         # executable so an interrupted upload cannot be downgraded by an
         # older rollout and can be finished by retrying the same version.
         store.upload (
            latest_manifest_path,
            "grimvault/latest/release.json",
            cache_control="no-store, max-age=0",
            content_type="application/json; charset=utf-8",
         )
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


def main (argv: list [str] | None = None) -> int:
   """CLI entry point for promoting an already-published GrimVault release.

   Prints updated and skipped feeds plus ``latest`` status, returning ``0`` on
   success and ``1`` on validation, channel, checksum, signing, or storage errors.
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
      raw_version=options.version,
      channel=options.channel,
      rollout=options.rollout,
      public_key=options.public_key,
   )

   print (
      f"promoted GrimVault {result.version} "
      f"({result.channel}, {result.rollout}, {result.installer_url})"
   )
   for feed in result.updated_feeds:
      print (f"  updated feed: {feed}")
   for feed in result.skipped_feeds:
      print (f"  skipped feed (already newer): {feed}")
   if result.updated_latest:
      print ("  updated latest: grimvault/latest/GrimVault-Setup.exe")
   if result.rollout == "website":
      print ("  appcast feeds left untouched (website-only rollout)")

   return 0


def _current_website_floor (*, store: ReleaseStore, work: Path) -> str | None:
   """Return the highest version currently served or reserved by ``grimvault/latest/``.

   Checks both ``grimvault/latest/release.json`` (written first by every
   website or everyone rollout) and ``grimvault/appcast.xml`` (legacy lower
   bound for releases published before ``latest/release.json`` existed),
   returning the higher of the two or ``None`` on a brand-new store. Raises
   ``ValueError`` if either existing record is damaged or inconsistent.

      # When latest/release.json is at 2.1.3 and appcast.xml is still at 2.1.2:
      _current_website_floor (store=store, work=work) -> "2.1.3"

      # When latest/release.json is absent (legacy 2.1.2) and appcast.xml is at 2.1.2:
      _current_website_floor (store=store, work=work) -> "2.1.2"
   """
   candidates: list [str] = []

   latest_manifest_path = work / "current_latest_release.json"
   if store.download_optional ("grimvault/latest/release.json", latest_manifest_path):
      latest_manifest = ReleaseManifest.from_json (
         latest_manifest_path.read_text (encoding="utf-8")
      )
      expected_installer = f"GrimVault-Setup-prod-{latest_manifest.version}.exe"
      if (
         latest_manifest.target_env != "prod"
         or latest_manifest.channel != "stable"
         or latest_manifest.installer != expected_installer
      ):
         raise ValueError (
            f"invalid grimvault/latest/release.json metadata: "
            f"target_env={latest_manifest.target_env}, "
            f"channel={latest_manifest.channel}, "
            f"installer={latest_manifest.installer}"
         )
      candidates.append (latest_manifest.version)

   stable_feed_path = work / "current_stable_appcast.xml"
   if store.download_optional ("grimvault/appcast.xml", stable_feed_path):
      stable_highest = read_feed_highest_version (stable_feed_path)
      if stable_highest is not None:
         candidates.append (stable_highest)

   floor: str | None = None
   for candidate in candidates:
      if floor is None or compare_versions (candidate, floor) > 0:
         floor = candidate
   return floor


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

   Mutates ``result`` in place, appending ``feed_key`` to ``updated_feeds`` when
   the feed is written or to ``skipped_feeds`` when skipped via ``skip_if_older``.

      # Before (flagging 2.1.4 stable while beta is at 2.2.0-rc.1):
      #   result = {
      #      "version": "2.1.4", "channel": "stable", "rollout": "everyone",
      #      "installer_url": "https://releases.darkerdb.com/grimvault/2.1.4/GrimVault-Setup-prod-2.1.4.exe",
      #      "sha256": "cceb56a4083566e9eed0e2c6a36ca352ab6eb951e19347d3358390ee5b2016cc",
      #      "updated_feeds": ["grimvault/appcast.xml"],
      #      "skipped_feeds": [], "updated_latest": false
      #   }
      _promote_feed (..., feed_key="grimvault/appcast-beta.xml", skip_if_older=True, result=result)
      # After:
      #   result = {
      #      "version": "2.1.4", "channel": "stable", "rollout": "everyone",
      #      "installer_url": "https://releases.darkerdb.com/grimvault/2.1.4/GrimVault-Setup-prod-2.1.4.exe",
      #      "sha256": "cceb56a4083566e9eed0e2c6a36ca352ab6eb951e19347d3358390ee5b2016cc",
      #      "updated_feeds": ["grimvault/appcast.xml"],
      #      "skipped_feeds": ["grimvault/appcast-beta.xml"], "updated_latest": false
      #   }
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


def _parse_args (argv: list [str] | None = None) -> argparse.Namespace:
   """Parse CLI arguments for ``flag_release.py``.

      _parse_args (["--target-env", "prod", "--version", "2.1.3", "--rollout", "website"]).rollout
      -> "website"
   """
   parser = argparse.ArgumentParser ()
   parser.add_argument ("--bucket", default="katforge-releases")
   parser.add_argument ("--region", default="us-west-2")
   parser.add_argument ("--local-store", type=Path, default=None)
   parser.add_argument ("--target-env", choices=("dev", "qa", "prod"), required=True)
   parser.add_argument ("--channel", choices=("beta", "stable"), default=None)
   parser.add_argument ("--rollout", choices=ROLLOUT_CHOICES, required=True)
   parser.add_argument ("--version", required=True)
   parser.add_argument ("--public-key", default=PUBLIC_KEY_DEFAULT)
   return parser.parse_args (argv)


if __name__ == "__main__":
   try:
      sys.exit (main ())
   except (OSError, RuntimeError, ValueError) as error:
      print (f"flag_release: {error}", file=sys.stderr)
      sys.exit (1)
