"""WinSparkle-compatible version splitting, comparison, and prerelease checks."""

from __future__ import annotations

import re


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

      compare_versions ("2.1.3",       "2.1.2")      ->  1
      compare_versions ("2.1.3",       "2.1.3-rc.1") ->  1
      compare_versions ("2.1.3-rc.1",  "2.1.3")      -> -1
      compare_versions ("2.1.3-rc.10", "2.1.3-rc.2") ->  1
      compare_versions ("2.1.2",       "2.1.2")      ->  0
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
