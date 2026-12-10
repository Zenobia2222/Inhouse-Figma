#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Extract deterministic Chinese SFS facts from an HTML snapshot or directory."""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
from html.parser import HTMLParser


def sha256(path: pathlib.Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


class TextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.text: list[str] = []
        self.actions: list[dict[str, str]] = []
        self.inputs: list[dict[str, str]] = []
        self.assets: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = {key: value or '' for key, value in attrs}
        if values.get('data-action'):
            self.actions.append({'tag': tag, 'action': values['data-action'], 'label': values.get('aria-label') or values.get('title') or ''})
        if tag in {'input', 'textarea', 'select', 'button'}:
            label = values.get('aria-label') or values.get('placeholder') or values.get('title') or ''
            if label:
                self.inputs.append({'tag': tag, 'label': label})
        if tag in {'img', 'script', 'link'}:
            source = values.get('src') or values.get('href')
            if source:
                self.assets.append(source)

    def handle_data(self, data: str) -> None:
        value = ' '.join(data.split())
        if value:
            self.text.append(value)


def line_numbers(source: str, pattern: str) -> list[int]:
    regex = re.compile(pattern)
    return [index for index, line in enumerate(source.splitlines(), 1) if regex.search(line)]


def extract_actions_source(source: str) -> str:
    match = re.search(r'\bconst\s+actions\s*=\s*\{', source)
    if not match:
        return ''
    depth = 0
    for index in range(match.end() - 1, len(source)):
        char = source[index]
        if char == '{':
            depth += 1
        elif char == '}':
            depth -= 1
            if depth == 0:
                return source[match.start():index + 1]
    return ''


def extract(source_path: pathlib.Path) -> dict:
    if source_path.is_file():
        files = [source_path] if source_path.suffix.lower() in {'.html', '.htm'} else []
        root = source_path.parent
    else:
        root = source_path
        files = sorted(path for path in root.rglob('*') if path.is_file() and path.suffix.lower() in {'.html', '.htm'})
    if not files:
        raise SystemExit('no HTML input found')

    primary = files[0]
    source = primary.read_text(encoding='utf-8', errors='replace')
    parser = TextParser()
    parser.feed(source)

    def unique(values: list[str]) -> list[str]:
        return sorted(set(value for value in values if value))

    dynamic_actions = []
    for match in re.finditer(r'data-action=["\\\']([^"\\\']+)', source):
        dynamic_actions.append({'tag': 'template', 'action': match.group(1), 'label': ''})
    actions = sorted({
        (item['tag'], item['action'], item['label'])
        for item in parser.actions + dynamic_actions
        if re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', item['action'])
    })
    storage_keys = unique(re.findall(r"(?:getItem|setItem)\(['\"]([^'\"]+)", source))
    storage_vars = re.findall(r"(?:const|let|var)\s+(\w+)\s*=\s*['\"]([^'\"]+)['\"]", source)
    storage_keys.extend(value for name, value in storage_vars if name.lower().endswith('storagekey'))
    return {
        'snapshot': {
            'root': str(source_path),
            'html_files': [str(path.relative_to(root)) for path in files],
            'file_count': len(files),
            'bytes': primary.stat().st_size,
            'sha256': sha256(primary),
        },
        'views': {
            'render_branches': line_numbers(source, r"state\.(?:view|modal|editor|manager)"),
            'state_fields': unique(re.findall(r"\b(?:view|modal|editor|manager|historyOpen|scan|patient)\s*:", source)),
        },
        'controls': [{'tag': tag, 'action': action, 'label': label} for tag, action, label in actions],
        'action_names': sorted({action for _, action, _ in actions}),
        'user_facing_labels': unique([item['label'] for item in parser.inputs] + [item['label'] for item in parser.actions if item['label']])[:200],
        'actions_source': extract_actions_source(source),
        'persistence': {
            'local_storage_keys': unique(storage_keys),
            'source_lines': line_numbers(source, r'localStorage\.'),
        },
        'embedded_data': {
            'reference_data': bool(re.search(r'<script[^>]+id=["\']reference-data', source, re.I)),
            'script_lines': line_numbers(source, r'<script|</script>'),
        },
        'evidence': {
            'actions_object_lines': line_numbers(source, r'\bconst\s+actions\s*='),
            'render_function_lines': line_numbers(source, r'\bfunction\s+render\s*\('),
            'state_object_lines': line_numbers(source, r'\bconst\s+state\s*='),
            'commit_function_lines': line_numbers(source, r'\bfunction\s+commit\s*\('),
            'matching_rule_lines': line_numbers(source, r'\bfunction\s+matchingRule\s*\('),
        },
        'external_assets': unique(parser.assets),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('input', type=pathlib.Path)
    parser.add_argument('--output', type=pathlib.Path, required=True)
    args = parser.parse_args()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(extract(args.input), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
