"""SHA-256 verification for GrimVault release installers."""

from __future__ import annotations

import hashlib
from pathlib import Path
import re


def verify_checksum (installer: Path, checksum_file: Path) -> str:
   """Verify the installer against a UTF-8 checksum file and return lowercase hex.

   The file contains a SHA-256 digest and basename separated by whitespace.
   A missing checksum file, bad format, wrong basename or mismatch raises
   ``ValueError``. Reading a missing installer raises ``FileNotFoundError``.

   Example file contents:
      {
         "demo.exe": "real-bytes",
         "demo.exe.sha256": "767A6ECEF8816899008584B308FD15EE1D99DC8E3B9835E335DDF26C92C8B077\\tdemo.exe\\n"
      }
      verify_checksum (Path ("demo.exe"), Path ("demo.exe.sha256"))
      -> "767a6ecef8816899008584b308fd15ee1d99dc8e3b9835e335ddf26c92c8b077"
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
