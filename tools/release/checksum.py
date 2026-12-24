"""SHA-256 verification for GrimVault release installers."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re


def verify_checksum (installer: Path, checksum_file: Path) -> str:
   """Verify ``installer`` against a ``<sha256>  <filename>`` file and return the hash.

   Raises ``ValueError`` when the checksum file is missing, malformed, names a
   different file, or does not match the installer bytes.

      verify_checksum (
         Path ("GrimVault-Setup-prod-2.1.3.exe"),
         Path ("GrimVault-Setup-prod-2.1.3.exe.sha256"),
      ) -> "1d83e34d9790566e5fb343b127afe9ae4c4dec71787c6472b9bb103e7cc71ad0"
   """
   if not checksum_file.is_file ():
      raise ValueError (f"checksum file does not exist: {checksum_file}")

   raw_line = checksum_file.read_text (encoding="utf-8").strip ()
   parts = raw_line.split ()

   if len (parts) != 2:
      raise ValueError (f"invalid checksum line in {checksum_file}")

   expected_hash = parts [0].lower ()
   expected_name = parts [1]

   if not re.fullmatch (r"[0-9a-f]{64}", expected_hash):
      raise ValueError (f"invalid sha256 digest in {checksum_file}")

   if expected_name != installer.name:
      raise ValueError (
         f"checksum file targets {expected_name}, expected {installer.name}"
      )

   actual_hash = hashlib.sha256 (installer.read_bytes ()).hexdigest ().lower ()

   if actual_hash != expected_hash:
      raise ValueError (
         f"checksum mismatch for {installer.name}: {actual_hash} != {expected_hash}"
      )

   return actual_hash
