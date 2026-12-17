#!/usr/bin/env python3
"""Build index.json from the hishell-style Game and Applet bundles."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATEGORIES = (
	("Games", "games"),
	("Applets", "applets"),
)


class Entry:
	def __init__(self, path):
		self.values = {}
		self.sections = {}
		current = ""
		for raw in path.read_text(encoding="utf-8").splitlines():
			line = raw.strip()
			if not line or line.startswith(("#", ";")):
				continue
			if line.startswith("[") and line.endswith("]"):
				current = line[1:-1].strip()
				self.sections.setdefault(current, {})
				continue
			if "=" not in line:
				continue
			key, value = line.split("=", 1)
			self.sections.setdefault(current, {})[key.strip()] = value.strip()

	def get(self, section, key):
		return self.sections.get(section, {}).get(key)


def files_for(folder):
	files = []
	for path in sorted(folder.rglob("*")):
		if not path.is_file():
			continue
		rel = path.relative_to(folder)
		if any(part.startswith(".") and part != ".directory" for part in rel.parts):
			continue
		if rel.name in {".DS_Store", "Thumbs.db"}:
			continue
		files.append(rel.as_posix())
	return files


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("--check", action="store_true")
	args = parser.parse_args()

	items = []
	for folder_name, category in CATEGORIES:
		base = ROOT / folder_name
		if not base.is_dir():
			continue
		for folder in sorted(base.iterdir(), key=lambda path: path.name):
			if not folder.is_dir():
				continue
			entry_path = folder / ".directory"
			if not entry_path.is_file():
				print(f"warning: {entry_path}: missing .directory", file=sys.stderr)
				continue
			entry = Entry(entry_path)
			kind = entry.get("Seashore", "Type") or ""
			if not kind.startswith("Clam-"):
				print(
					f"warning: {entry_path}: [Seashore] Type is not a Clam-* type",
					file=sys.stderr,
				)
				continue
			if not entry.get("Desktop Entry", "Name"):
				print(f"warning: {entry_path}: missing Name", file=sys.stderr)
				continue
			if not entry.get("Seashore", "SourceUrl"):
				print(f"warning: {entry_path}: missing SourceUrl", file=sys.stderr)
				continue
			items.append(
				{
					"id": entry.get("Seashore", "Id") or folder.name,
					"category": category,
					"path": f"{folder_name}/{folder.name}",
					"directory": f"{folder_name}/{folder.name}/.directory",
					"files": files_for(folder),
				}
			)

	document = {"schema": 1, "items": items}
	text = json.dumps(document, indent="\t", ensure_ascii=False) + "\n"
	out = ROOT / "index.json"
	if args.check:
		if not out.is_file() or out.read_text(encoding="utf-8") != text:
			print("index.json is out of date; run scripts/build_index.py", file=sys.stderr)
			return 1
		return 0
	out.write_text(text, encoding="utf-8")
	print(f"wrote {out} ({len(items)} items)")
	return 0


if __name__ == "__main__":
	sys.exit(main())
