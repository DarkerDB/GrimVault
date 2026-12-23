"""Generate a fail-closed WinSparkle appcast with an Ed25519 enclosure signature."""

from __future__ import annotations

import argparse
import base64
import binascii
from email.utils import formatdate
from functools import cmp_to_key
import hashlib
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

from nacl.signing import SigningKey


SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"
RELEASE_HOST = "releases.darkerdb.com"
VERSION = re.compile (
   r"^\d+\.\d+\.\d+(?:-(?:alpha|beta|rc)(?:[.-]\d+)?)?(?:\+[0-9A-Za-z.-]+)?$"
)
PRERELEASE = re.compile (
   r"-(?:alpha|beta|rc)(?:[.-]\d+)?(?:\+[0-9A-Za-z.-]+)?$"
)


def split_version (version: str) -> list [str]:
   """Split a version string into WinSparkle components (number, period, string).

   Mirrors WinSparkle's ``SplitVersionString`` in ``src/updatechecker.cpp``.

      split_version ("2.1.3")      -> ["2", ".", "1", ".", "3"]
      split_version ("2.1.3-rc.1") -> ["2", ".", "1", ".", "3", "-rc", ".", "1"]
      split_version ("1.20rc3")    -> ["1", ".", "20", "rc", "3"]
   """
   if not version:
      return []

   parts: list [str] = []
   current = version [0]
   prev_type = _classify_char (version [0])

   for ch in version [1:]:
      new_type = _classify_char (ch)

      if prev_type != new_type or prev_type == "period":
         parts.append (current)
         current = ch
      else:
         current += ch

      prev_type = new_type

   parts.append (current)
   return parts


def compare_versions (left: str, right: str) -> int:
   """Compare two version strings using WinSparkle's exact precedence rules.

   Returns ``-1`` when ``left < right``, ``0`` when equal, and ``1`` when
   ``left > right``. Mirrors ``UpdateChecker::CompareVersions`` in WinSparkle.

      compare_versions ("2.1.3",      "2.1.2")      ->  1
      compare_versions ("2.1.3",      "2.1.3-rc.1") ->  1
      compare_versions ("2.1.3-rc.1", "2.1.3")      -> -1
      compare_versions ("2.1.3-rc.10","2.1.3-rc.2") ->  1
      compare_versions ("2.1.2",      "2.1.2")      ->  0
   """
   parts_a = split_version (left)
   parts_b = split_version (right)
   common = min (len (parts_a), len (parts_b))

   for index in range (common):
      part_a = parts_a [index]
      part_b = parts_b [index]
      type_a = _classify_char (part_a [0])
      type_b = _classify_char (part_b [0])

      if type_a == type_b:
         if type_a == "string":
            if part_a != part_b:
               return 1 if part_a > part_b else -1
         elif type_a == "number":
            num_a = int (part_a)
            num_b = int (part_b)
            if num_a != num_b:
               return 1 if num_a > num_b else -1
         continue

      if type_a != "string" and type_b == "string":
         return 1
      if type_a == "string" and type_b != "string":
         return -1

      return 1 if type_a == "number" else -1

   if len (parts_a) == len (parts_b):
      return 0

   if len (parts_a) > len (parts_b):
      missing_type = _classify_char (parts_a [common] [0])
      shorter_result = -1
      longer_result = 1
   else:
      missing_type = _classify_char (parts_b [common] [0])
      shorter_result = 1
      longer_result = -1

   if missing_type == "string":
      return shorter_result

   return longer_result


def is_prerelease (version: str) -> bool:
   """Whether a version string carries an alpha, beta, or rc prerelease tag.

      is_prerelease ("2.1.3-rc.1") -> True
      is_prerelease ("2.1.3")      -> False
   """
   return PRERELEASE.search (version) is not None


def verify_checksum (installer: Path, checksum_file: Path) -> str:
   """Verify ``installer`` against a ``<sha256>  <filename>`` file and return the hash.

   Raises ``ValueError`` when the file is malformed, names a different file,
   or does not match the installer bytes.

      verify_checksum (Path ("GrimVault-Setup-prod-2.1.3.exe"),
                       Path ("GrimVault-Setup-prod-2.1.3.exe.sha256"))
      -> "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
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


def highest_version (channel: ET.Element) -> str | None:
   """Return the highest ``sparkle:version`` present in an appcast ``<channel>``.

      highest_version (<channel with items 2.1.1, 2.1.2>) -> "2.1.2"
      highest_version (<empty channel>)                   -> None
   """
   best: str | None = None

   for item in channel.findall ("item"):
      found = _item_version (item)
      if not found:
         continue
      if best is None or compare_versions (found, best) > 0:
         best = found

   return best


def update_feed (
   *,
   channel_name: str,
   existing: Path,
   installer: Path,
   output: Path,
   public_key: str,
   url: str,
   version: str,
   checksum_file: Path | None = None,
   skip_if_older: bool = False,
) -> bool:
   """Sign ``installer`` and write an updated appcast XML to ``output``.

   Returns ``True`` when ``output`` was written, or ``False`` when
   ``skip_if_older`` is set and the existing feed already advertises a newer
   version. Raises ``ValueError`` on invalid inputs, checksum mismatch, key
   mismatch, prerelease on the stable channel, or any downgrade when
   ``skip_if_older`` is ``False``.

      update_feed (
         channel_name="stable", existing=Path ("old.xml"),
         installer=Path ("GrimVault-Setup-prod-2.1.3.exe"),
         output=Path ("appcast.xml"), public_key="<b64>",
         url="https://releases.darkerdb.com/grimvault/2.1.3/GrimVault-Setup-prod-2.1.3.exe",
         version="2.1.3",
      ) -> True
   """
   if not VERSION.fullmatch (version):
      raise ValueError (f"invalid release version: {version}")

   if channel_name == "stable" and is_prerelease (version):
      raise ValueError (f"prerelease version {version} cannot ship on the stable channel")

   if not installer.is_file ():
      raise ValueError (f"installer does not exist: {installer}")

   if checksum_file is not None:
      verify_checksum (installer, checksum_file)

   installer_url = urlparse (url)
   valid_url = (
      installer_url.scheme == "https"
      and installer_url.netloc == RELEASE_HOST
      and installer_url.path.startswith ("/grimvault/")
   )

   if not valid_url:
      raise ValueError ("installer URL must use releases.darkerdb.com/grimvault")

   ET.register_namespace ("sparkle", SPARKLE)
   tree, channel = _load_document (existing)

   current_highest = highest_version (channel)
   if current_highest is not None and compare_versions (version, current_highest) < 0:
      if skip_if_older:
         return False
      raise ValueError (
         f"refusing to offer {version}: {channel_name} feed already has newer version {current_highest}"
      )

   key = _signing_key (public_key)
   installer_bytes = installer.read_bytes ()
   signature = key.sign (installer_bytes).signature
   encoded_signature = base64.b64encode (signature).decode ("ascii")

   existing_items: list [ET.Element] = []
   for item in list (channel.findall ("item")):
      channel.remove (item)
      if _item_version (item) != version:
         existing_items.append (item)

   new_item = ET.Element ("item")
   ET.SubElement (new_item, "title").text = f"GrimVault {version}"
   ET.SubElement (new_item, f"{{{SPARKLE}}}version").text = version
   ET.SubElement (new_item, f"{{{SPARKLE}}}shortVersionString").text = version
   ET.SubElement (new_item, f"{{{SPARKLE}}}minimumSystemVersion").text = "10.0.17763"
   ET.SubElement (new_item, "pubDate").text = formatdate (usegmt=True)
   ET.SubElement (new_item, "enclosure", {
      "url": url,
      "length": str (len (installer_bytes)),
      "type": "application/vnd.microsoft.portable-executable",
      f"{{{SPARKLE}}}edSignature": encoded_signature,
      f"{{{SPARKLE}}}version": version,
   })

   all_items = [new_item, *existing_items]
   all_items.sort (
      key=cmp_to_key (
         lambda a, b: compare_versions (_item_version (b) or "", _item_version (a) or "")
      )
   )

   for item in all_items [:20]:
      channel.append (item)

   ET.indent (tree, space="   ")
   tree.write (output, encoding="utf-8", xml_declaration=True)
   return True


def main (argv: list [str] | None = None) -> int:
   """CLI entry point for signing and updating a single WinSparkle appcast.

   Writes ``--output`` and prints a one-line status message, returning ``0`` on
   success (including when skipped via ``--skip-if-older``) and ``1`` on error.
   """
   options = _parse_args (argv)
   wrote = update_feed (
      channel_name=options.channel,
      existing=options.existing,
      installer=options.installer,
      output=options.output,
      public_key=options.public_key,
      url=options.url,
      version=options.version,
      checksum_file=options.checksum_file,
      skip_if_older=options.skip_if_older,
   )

   if wrote:
      print (f"wrote signed {options.channel} appcast: {options.output}")
   else:
      print (f"skipped {options.channel} appcast: existing feed is newer than {options.version}")

   return 0


def _classify_char (ch: str) -> str:
   """Classify one version character as ``period``, ``number``, or ``string``.

      _classify_char (".") -> "period"
      _classify_char ("7") -> "number"
      _classify_char ("-") -> "string"
   """
   if ch == ".":
      return "period"
   if "0" <= ch <= "9":
      return "number"
   return "string"


def _item_version (item: ET.Element) -> str | None:
   """Extract the version string from an appcast ``<item>`` element.

      _item_version (<item><sparkle:version>2.1.3</sparkle:version></item>) -> "2.1.3"
   """
   value = item.findtext (f"{{{SPARKLE}}}version")
   if value:
      return value

   enclosure = item.find ("enclosure")
   if enclosure is not None:
      return enclosure.attrib.get (f"{{{SPARKLE}}}version")

   return None


def _parse_args (argv: list [str] | None = None) -> argparse.Namespace:
   """Parse CLI arguments for ``appcast.py``.

      _parse_args (["--channel", "stable", ...]).channel -> "stable"
   """
   parser = argparse.ArgumentParser ()
   parser.add_argument ("--channel", choices=("beta", "stable"), required=True)
   parser.add_argument ("--existing", type=Path, required=True)
   parser.add_argument ("--installer", type=Path, required=True)
   parser.add_argument ("--output", type=Path, required=True)
   parser.add_argument ("--public-key", required=True)
   parser.add_argument ("--url", required=True)
   parser.add_argument ("--version", required=True)
   parser.add_argument ("--checksum-file", type=Path, default=None)
   parser.add_argument ("--skip-if-older", action="store_true")
   return parser.parse_args (argv)


def _signing_key (expected_public: str) -> SigningKey:
   """Load ``APPCAST_ED25519_PRIV`` and confirm it matches ``expected_public``.

      _signing_key ("<base64-pubkey>") -> SigningKey (...)
   """
   encoded = os.environ.get ("APPCAST_ED25519_PRIV", "")
   if not encoded:
      raise ValueError ("APPCAST_ED25519_PRIV is required")

   try:
      raw = base64.b64decode (encoded, validate=True)
   except binascii.Error as error:
      raise ValueError ("APPCAST_ED25519_PRIV is not valid base64") from error

   if len (raw) == 64:
      raw = raw [:32]
   if len (raw) != 32:
      raise ValueError ("APPCAST_ED25519_PRIV must decode to a 32-byte seed or 64-byte key")

   key = SigningKey (raw)
   actual = base64.b64encode (bytes (key.verify_key)).decode ("ascii")
   if actual != expected_public:
      raise ValueError ("appcast private key does not match the public key embedded in GrimVault")
   return key


def _load_document (path: Path) -> tuple [ET.ElementTree, ET.Element]:
   """Parse an existing appcast XML or construct an empty RSS channel.

      _load_document (Path ("missing.xml")) -> (ElementTree, <channel>)
   """
   if path.exists ():
      tree = ET.parse (path)
      root = tree.getroot ()
      channel = root.find ("channel")
      if root.tag != "rss" or channel is None:
         raise ValueError ("existing appcast is not an RSS channel")
      return tree, channel

   root = ET.Element ("rss", { "version": "2.0" })
   channel = ET.SubElement (root, "channel")
   ET.SubElement (channel, "title").text = "GrimVault Updates"
   ET.SubElement (channel, "link").text = "https://darkerdb.com/grimvault"
   ET.SubElement (channel, "description").text = "Signed GrimVault desktop releases"
   return ET.ElementTree (root), channel


if __name__ == "__main__":
   try:
      sys.exit (main ())
   except (ET.ParseError, OSError, ValueError) as error:
      print (f"appcast: {error}", file=sys.stderr)
      sys.exit (1)
