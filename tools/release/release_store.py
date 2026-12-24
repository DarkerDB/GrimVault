"""Storage boundary and release manifest schema for GrimVault releases."""

from __future__ import annotations

from dataclasses import asdict, dataclass
import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Protocol

if __package__:
   from .winsparkle_version import VERSION
else:
   from winsparkle_version import VERSION


NOT_FOUND_PATTERN = re.compile (r"\(404\)|Not Found|NoSuchKey")
PRECONDITION_FAILED_PATTERN = re.compile (r"\(412\)|PreconditionFailed")

PREFIX_BY_ENV = {
   "dev": "grimvault/dev",
   "qa": "grimvault/qa",
   "prod": "grimvault",
}


class ReleaseStore (Protocol):
   """Storage boundary for downloading published installers and writing releases."""

   def download (self, key: str, destination: Path) -> None: ...
   def download_optional (self, key: str, destination: Path) -> bool: ...
   def upload (self, source: Path, key: str, cache_control: str, content_type: str) -> None: ...
   def upload_immutable (
      self,
      source: Path,
      key: str,
      cache_control: str,
      content_type: str,
   ) -> None: ...


@dataclass (frozen=True)
class ReleaseManifest:
   """Immutable metadata published alongside a versioned GrimVault installer.

   Records the channel baked into the binary at build time so flagging cannot
   promote a beta build onto the stable feed or ``latest/``.

   JSON representation written to ``<prefix>/<version>/release.json``:
      {
         "version": "2.1.3",
         "target_env": "prod",
         "channel": "stable",
         "installer": "GrimVault-Setup-prod-2.1.3.exe",
         "sha256": "1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0"
      }
   """

   version: str
   target_env: str
   channel: str
   installer: str
   sha256: str

   def to_json (self) -> str:
      """Serialize this manifest as indented UTF-8 JSON with a trailing newline.

         ReleaseManifest (
            version="2.1.3",
            target_env="prod",
            channel="stable",
            installer="GrimVault-Setup-prod-2.1.3.exe",
            sha256="1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0",
         ).to_json ()
         -> '{\\n   "version": "2.1.3",\\n   "target_env": "prod",\\n   "channel": "stable",\\n'
            '   "installer": "GrimVault-Setup-prod-2.1.3.exe",\\n'
            '   "sha256": "1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0"\\n}\\n'
      """
      return json.dumps (asdict (self), indent=3) + "\n"

   @classmethod
   def from_json (cls, raw: str) -> ReleaseManifest:
      """Parse and validate a ``release.json`` string into a ``ReleaseManifest``.

         ReleaseManifest.from_json (
            '{"version":"2.1.3","target_env":"prod","channel":"stable",'
            '"installer":"GrimVault-Setup-prod-2.1.3.exe",'
            '"sha256":"1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0"}'
         )
         -> ReleaseManifest (
               version="2.1.3",
               target_env="prod",
               channel="stable",
               installer="GrimVault-Setup-prod-2.1.3.exe",
               sha256="1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0",
            )
      """
      try:
         data = json.loads (raw)
      except json.JSONDecodeError as error:
         raise ValueError (f"invalid release.json: {error}") from error

      if not isinstance (data, dict):
         raise ValueError ("release.json must be a JSON object")

      required = ("version", "target_env", "channel", "installer", "sha256")
      missing = [name for name in required if not isinstance (data.get (name), str) or not data [name]]
      if missing:
         raise ValueError (f"release.json missing required fields: {', '.join (missing)}")

      if not VERSION.fullmatch (data ["version"]):
         raise ValueError (f"invalid version in release.json: {data ['version']}")

      if data ["channel"] not in ("stable", "beta"):
         raise ValueError (f"invalid channel in release.json: {data ['channel']}")

      if data ["target_env"] not in PREFIX_BY_ENV:
         raise ValueError (f"invalid target_env in release.json: {data ['target_env']}")

      if not re.fullmatch (r"[0-9a-f]{64}", data ["sha256"].lower ()):
         raise ValueError (f"invalid sha256 in release.json: {data ['sha256']}")

      return cls (
         version=data ["version"],
         target_env=data ["target_env"],
         channel=data ["channel"],
         installer=data ["installer"],
         sha256=data ["sha256"].lower (),
      )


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
   each uploaded object's ``(cache_control, content_type)`` headers.
   """

   def __init__ (self, root: Path) -> None:
      self.root = root
      self.uploads: dict [str, tuple [str, str]] = {}

   def download (self, key: str, destination: Path) -> None:
      """Copy ``root / key`` to ``destination`` or raise ``FileNotFoundError``.

         store.download ("grimvault/2.1.3/release.json", Path ("/tmp/release.json"))
         # Copies file to /tmp/release.json; raises FileNotFoundError if absent.
      """
      source = self.root / key
      if not source.is_file ():
         raise FileNotFoundError (f"release artifact not found in store: {key}")
      destination.parent.mkdir (parents=True, exist_ok=True)
      shutil.copyfile (source, destination)

   def download_optional (self, key: str, destination: Path) -> bool:
      """Copy ``root / key`` to ``destination`` if present.

         store.download_optional ("grimvault/appcast.xml", Path ("/tmp/old.xml"))
         -> True   # when present (destination written)
         -> False  # when absent (destination untouched)
      """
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
      """Overwrite ``root / key`` with ``source`` and record its headers.

         store.upload (Path ("/tmp/appcast.xml"), "grimvault/appcast.xml",
                       "no-store, max-age=0", "application/rss+xml; charset=utf-8")
         # Writes root/grimvault/appcast.xml and sets
         # store.uploads["grimvault/appcast.xml"] = ("no-store, max-age=0", "application/rss+xml; charset=utf-8").
      """
      target = self.root / key
      target.parent.mkdir (parents=True, exist_ok=True)
      shutil.copyfile (source, target)
      self.uploads [key] = (cache_control, content_type)

   def upload_immutable (
      self,
      source: Path,
      key: str,
      cache_control: str,
      content_type: str,
   ) -> None:
      """Write ``source`` to ``root / key`` only if ``key`` does not already exist.

      Uses atomic exclusive creation (``"xb"``) so a conflicting second publish
      raises ``FileExistsError`` without altering the existing bytes.

         store.upload_immutable (exe, "grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
                                 "public, max-age=31536000, immutable",
                                 "application/vnd.microsoft.portable-executable")
         # First call writes the file and records store.uploads[key].
         # Second call raises FileExistsError and leaves existing bytes untouched.
      """
      target = self.root / key
      target.parent.mkdir (parents=True, exist_ok=True)
      try:
         with target.open ("xb") as handle:
            handle.write (source.read_bytes ())
      except FileExistsError as error:
         raise FileExistsError (
            f"release artifact already exists at {key}; publish a new version instead"
         ) from error
      self.uploads [key] = (cache_control, content_type)


class S3Store:
   """AWS CLI-backed ``ReleaseStore`` with fail-closed probes and write-once uploads."""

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

   def upload_immutable (
      self,
      source: Path,
      key: str,
      cache_control: str,
      content_type: str,
   ) -> None:
      """Conditionally upload ``source`` using S3 ``--if-none-match '*'`` (write-once).

      Raises ``FileExistsError`` if S3 returns HTTP 412 ``PreconditionFailed``.
      """
      completed = subprocess.run (
         [
            "aws", "s3api", "put-object",
            "--bucket", self.bucket,
            "--key", key,
            "--body", str (source),
            "--region", self.region,
            "--cache-control", cache_control,
            "--content-type", content_type,
            "--if-none-match", "*",
         ],
         capture_output=True,
         check=False,
         text=True,
      )
      if completed.returncode == 0:
         return

      detail = f"{completed.stdout}\n{completed.stderr}".strip ()
      if PRECONDITION_FAILED_PATTERN.search (detail):
         raise FileExistsError (
            f"release artifact already exists at {key}; publish a new version instead"
         )
      raise RuntimeError (f"aws s3api put-object failed for {key}: {detail}")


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
