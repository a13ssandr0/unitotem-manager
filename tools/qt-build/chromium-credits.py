#!/usr/bin/env python3
"""Writes the third-party notices of the Chromium tree inside Qt WebEngine.

Reads every README.chromium under the given Chromium source directory, keeps the components marked `Shipped: yes`
and writes one text file: name, URL, version, licence and the full text of the licence file of each component.
Same data and filter as Chromium's tools/licenses (about:credits).

usage: chromium-credits.py CHROMIUM_SRC_DIR OUTPUT_FILE
"""
import os
import sys

FIELDS = ("Name", "URL", "Version", "License", "License File", "Shipped")


def parse(path):
    """First block of a README.chromium: `Key: value` lines up to the first blank line or `Description:`."""
    out = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if line.startswith("Description:"):
                break
            key, sep, value = line.partition(":")
            if sep and key in FIELDS and key not in out:
                out[key] = value.strip()
    return out


def licence_text(base, rel):
    """Text of the licence file named by `License File:` (several files are separated by spaces or commas)."""
    parts = []
    for name in rel.replace(",", " ").split():
        if name.upper() in ("NOT_SHIPPED", "N/A", "NONE"):
            continue
        p = os.path.normpath(os.path.join(base, name))
        if os.path.isfile(p):
            with open(p, encoding="utf-8", errors="replace") as f:
                parts.append(f.read().strip())
    return "\n\n".join(parts)


def main(src, dst):
    entries = []
    for root, _dirs, files in os.walk(src):
        if "README.chromium" not in files:
            continue
        meta = parse(os.path.join(root, "README.chromium"))
        if meta.get("Shipped", "").lower() != "yes" or "Name" not in meta:
            continue
        entries.append((meta["Name"].lower(), os.path.relpath(root, src), meta,
                        licence_text(root, meta.get("License File", ""))))
    entries.sort()
    with open(dst, "w", encoding="utf-8") as out:
        out.write("Third-party components of the Chromium source tree inside Qt WebEngine (components marked Shipped: yes\n"
                  "in their README.chromium). Components replaced by system libraries are not bundled.\n\n")
        for _key, rel, meta, text in entries:
            out.write("=" * 78 + "\n")
            out.write("%s %s\n" % (meta["Name"], meta.get("Version", "")))
            out.write("Directory: %s\n" % rel)
            out.write("URL: %s\n" % meta.get("URL", ""))
            out.write("License: %s\n\n" % meta.get("License", ""))
            out.write((text or "(no licence file named)") + "\n\n")
    print("%d components written to %s" % (len(entries), dst))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
