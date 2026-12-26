"""Dump or compare OpenAPI and ordered HTTP routes without starting the app."""

import argparse
import difflib
import json
import os
import sys
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import routing
from starlette.routing import Route


def duplicates(routes):
    counts = Counter(
        f"{method} {route['path']}"
        for route in routes
        for method in route["methods"]
    )
    return {key: count for key, count in counts.items() if count > 1}


def snapshot():
    from app.main import app

    # Newer FastAPI versions keep included routers lazy, with prefixes on contexts.
    iterator = getattr(routing, "_iter_routes_with_context", None)
    entries = iterator(app.routes) if iterator else ((r, None) for r in app.routes)
    routes = []
    for route, context in entries:
        if isinstance(route, Route):
            effective = context or route
            routes.append({
                "path": effective.path,
                "methods": sorted(route.methods or ()),
                "name": route.name,
                "include_in_schema": effective.include_in_schema,
            })
    return {"openapi": app.openapi(), "routes": routes, "duplicates": duplicates(routes)}


def allow_removal(before, after, key):
    # Only accept deleting one single-method registration. All surviving
    # registrations must retain their exact metadata and relative order.
    routes = before["routes"]
    if key not in duplicates(routes) or before["duplicates"] != duplicates(routes):
        return
    for index, route in enumerate(routes):
        if len(route["methods"]) != 1 or key != f"{route['methods'][0]} {route['path']}":
            continue
        remaining = routes[:index] + routes[index + 1:]
        if remaining == after["routes"]:
            before.update(routes=remaining, duplicates=duplicates(remaining))
            return


def render(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dump", type=Path)
    mode.add_argument("--compare", type=Path)
    parser.add_argument("--allow-removed-duplicate", metavar="METHOD PATH")
    args = parser.parse_args()
    if args.dump and args.allow_removed_duplicate:
        parser.error("--allow-removed-duplicate requires --compare")

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.environ.update(
            DATABASE_URL=f"sqlite+aiosqlite:///{(root / 'contract.db').as_posix()}",
            STORAGE_WORK_DIR=str(root / "work"),
            STORAGE_NAS_DIR=str(root / "nas"),
            CC_HOME_ROOT=str(root / "cc_home"),
            LOG_FILE=str(root / "contract.log"),
        )
        current = snapshot()

    print(f"HTTP routes: {len(current['routes'])}, duplicates: {current['duplicates']}")
    if args.dump:
        args.dump.write_text(render(current), encoding="utf-8")
        return 0

    baseline = json.loads(args.compare.read_text(encoding="utf-8"))
    if args.allow_removed_duplicate:
        allow_removal(baseline, current, args.allow_removed_duplicate)
    expected, actual = render(baseline), render(current)
    if expected != actual:
        sys.stderr.writelines(difflib.unified_diff(
            expected.splitlines(True), actual.splitlines(True),
            fromfile=str(args.compare), tofile="current",
        ))
        return 1
    print("Route contract matches.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
