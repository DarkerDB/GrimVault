"""Generate a fail-closed WinSparkle appcast with an Ed25519 enclosure signature."""

from __future__ import annotations

import argparse
import base64
import binascii
from email.utils import formatdate
from functools import cmp_to_key
import os
from pathlib import Path
import sys
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

from nacl.signing import SigningKey

if __package__:
   from .checksum import verify_checksum
   from .winsparkle_version import (
      PRERELEASE,
      VERSION,
      compare_versions,
      is_prerelease,
      split_version,
   )
else:
   from checksum import verify_checksum
   from winsparkle_version import (
      PRERELEASE,
      VERSION,
      compare_versions,
      is_prerelease,
      split_version,
   )


SPARKLE = "http://www.andymatuschak.org/xml-namespaces/sparkle"
RELEASE_HOST = "releases.darkerdb.com"


def highest_version (channel: ET.Element) -> str | None:
   """Return the highest ``sparkle:version`` present in an appcast ``<channel>``.

   Validates every item's version (after enclosure fallback) against ``VERSION``
   and raises ``ValueError`` if any existing item has a missing or invalid
   version string.

      highest_version (<channel with items 2.1.1, 2.1.2>) -> "2.1.2"
      highest_version (<empty channel>)                   -> None
   """
   best: str | None = None

   for item in channel.findall ("item"):
      found = _item_version (item)
      if not found or not VERSION.fullmatch (found):
         raise ValueError (f"invalid or missing version in existing appcast item: {found!r}")
      if best is None or compare_versions (found, best) > 0:
         best = found

   return best


def read_feed_highest_version (path: Path) -> str | None:
   """Read an existing appcast XML file and return its highest advertised version.

   Returns ``None`` if ``path`` does not exist or has no items.

      read_feed_highest_version (Path ("appcast-2.1.2.xml")) -> "2.1.2"
      read_feed_highest_version (Path ("missing.xml"))       -> None
   """
   if not path.is_file ():
      return None

   _, channel = _load_document (path)
   return highest_version (channel)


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
      ) -> True   # writes signed XML to appcast.xml with 2.1.3 as the first <item>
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
