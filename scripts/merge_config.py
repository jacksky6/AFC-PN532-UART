#!/usr/bin/env python3
"""Merge a versioned AFC-PN532-UART config without losing user choices."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple


SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*(?:[#;].*)?$")
OPTION_RE = re.compile(r"^\s*([^#;\s][^:]*?)\s*:(.*)$")
VERSION_RE = re.compile(r"^\s*#\s*AFC-PN532-UART config-version:\s*\d+\s*$", re.I)
LANE_SECTION_RE = re.compile(r"^afc_pn532\s+lane\d+$", re.I)
MOVED_LANE_OPTIONS = {
    "rx_gain", "scan_timeout", "tag_parsing", "scan_distance",
    "scan_speed", "scan_accel", "debug",
}


def read_lines(path: Path) -> List[str]:
    with path.open("r", encoding="utf-8-sig", newline="") as stream:
        return stream.readlines()


def split_sections(lines: List[str]) -> Tuple[List[str], List[Tuple[str, List[str]]]]:
    preamble: List[str] = []
    sections: List[Tuple[str, List[str]]] = []
    current_name: Optional[str] = None
    current_lines: List[str] = []
    for line in lines:
        match = SECTION_RE.match(line.rstrip("\r\n"))
        if match:
            if current_name is not None:
                sections.append((current_name, current_lines))
            current_name = match.group(1).strip()
            current_lines = [line]
        elif current_name is None:
            preamble.append(line)
        else:
            current_lines.append(line)
    if current_name is not None:
        sections.append((current_name, current_lines))
    return preamble, sections


def option_map(lines: List[str]) -> Dict[str, Tuple[str, str]]:
    result: Dict[str, Tuple[str, str]] = {}
    for line in lines:
        match = OPTION_RE.match(line.rstrip("\r\n"))
        if match:
            key = match.group(1).strip().lower()
            result.setdefault(key, (match.group(2).strip(), line))
    return result


def is_lane_section(name: str) -> bool:
    return bool(LANE_SECTION_RE.fullmatch(name.strip()))


def merge_section(
    section_name: str, existing: List[str], template: List[str],
    baseline: Optional[List[str]]
) -> List[str]:
    existing_options = option_map(existing)
    template_options = option_map(template)
    baseline_options = option_map(baseline or [])
    merged: list[str] = []

    for line in existing:
        match = OPTION_RE.match(line.rstrip("\r\n"))
        if not match:
            merged.append(line)
            continue
        key = match.group(1).strip().lower()
        previous = baseline_options.get(key)
        current_template = template_options.get(key)
        if previous is not None and current_template is None:
            # These options moved from each lane to the shared section. Keep a
            # user override, while dropping an unchanged old default so the
            # new shared default takes effect.
            if (is_lane_section(section_name) and key in MOVED_LANE_OPTIONS
                    and match.group(2).strip() != previous[0]):
                merged.append(line)
            continue
        if previous is not None and current_template is not None:
            current_value = existing_options[key][0]
            if current_value == previous[0]:
                # The user kept the old default, so adopt a changed default.
                merged.append(current_template[1])
            else:
                # A user-selected value wins over an updated template default.
                merged.append(line)
        else:
            # Options absent from the old template are user-defined.
            merged.append(line)

    additions = []
    for key, (_, template_line) in template_options.items():
        if key in existing_options or key in baseline_options:
            continue
        # New options receive the new template default.
        additions.append(template_line)

    if additions:
        insert_at = 1
        for index, line in enumerate(merged):
            if OPTION_RE.match(line.rstrip("\r\n")):
                insert_at = index + 1
        if insert_at > 0 and insert_at <= len(merged):
            prior = merged[insert_at - 1]
            if prior and not prior.endswith(("\n", "\r")):
                merged[insert_at - 1] = prior + "\n"
        merged[insert_at:insert_at] = additions
    return merged


def merge_config(existing_path: Path, template_path: Path,
                 baseline_path: Path, output_path: Path) -> None:
    existing_preamble, existing_sections = split_sections(read_lines(existing_path))
    template_preamble, template_sections = split_sections(read_lines(template_path))
    baseline_preamble, baseline_sections = split_sections(read_lines(baseline_path))

    existing_map = {name.lower(): (name, lines) for name, lines in existing_sections}
    template_map = {name.lower(): (name, lines) for name, lines in template_sections}
    baseline_map = {name.lower(): (name, lines) for name, lines in baseline_sections}

    output: list[str] = []
    # Use current documentation while retaining comments the user added to the
    # file preamble. Version markers come from the new template only.
    output.extend(template_preamble)
    template_preamble_text = set(template_preamble)
    baseline_preamble_text = set(baseline_preamble)
    for line in existing_preamble:
        if VERSION_RE.match(line.rstrip("\r\n")):
            continue
        if line not in template_preamble_text and line not in baseline_preamble_text:
            output.append(line)

    emitted = set()
    for key, (template_name, template_lines) in template_map.items():
        old = existing_map.get(key)
        baseline = baseline_map.get(key)
        if old is None:
            # Missing old sections are treated as intentional omissions. New
            # lane sections are also left out to retain the user's lane count.
            if baseline is not None or is_lane_section(template_name):
                continue
            output.extend(template_lines)
        else:
            output.extend(merge_section(template_name, old[1], template_lines,
                                        baseline[1] if baseline else None))
        emitted.add(key)

    for key, (old_name, old_lines) in existing_map.items():
        if key in emitted:
            continue
        if key not in baseline_map:
            # Preserve custom sections that are outside the shipped template.
            output.extend(old_lines)

    with output_path.open("w", encoding="utf-8", newline="") as stream:
        stream.write("".join(output))


def main(argv: List[str]) -> int:
    if len(argv) != 5:
        print("usage: merge_config.py EXISTING TEMPLATE BASELINE OUTPUT", file=sys.stderr)
        return 2
    merge_config(*(Path(arg) for arg in argv[1:]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
