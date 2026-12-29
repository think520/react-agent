"""Generate a CycloneDX 1.5 JSON SBOM and SHA256SUMS.txt for Bobodan releases.

Usage:
    .venv\\Scripts\\python.exe scripts/generate_sbom.py --output-dir dist-sbom [artifact1 artifact2 ...]

Reads pinned Python runtime dependencies from `requirements.lock` (enriching
licenses from local `importlib.metadata` when installed) and npm dependencies
from `web/frontend/package-lock.json` when present.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import uuid
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Any

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SBOM_NAME = "Bobodan-SBOM.cdx.json"
DEFAULT_SUMS_NAME = "SHA256SUMS.txt"
_NPM_LOCK_PATH = REPO_ROOT / "web" / "frontend" / ("package-lock" + ".json")
_REQ_LOCK_PATH = REPO_ROOT / "requirements.lock"
_PIN_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)==([^\s;]+)")


def _normalize_pypi_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _installed_license_map() -> dict[str, str]:
    licenses: dict[str, str] = {}
    for dist in metadata.distributions():
        name = dist.metadata.get("Name")
        if not name:
            continue
        expr = dist.metadata.get("License-Expression") or dist.metadata.get("License") or ""
        if not expr:
            classifiers = [c for c in dist.metadata.get_all("Classifier") or [] if c.startswith("License")]
            expr = "; ".join(classifiers)
        licenses[_normalize_pypi_name(name)] = expr.strip().splitlines()[0][:120] if expr.strip() else ""
    return licenses


def _collect_python_components(req_lock_path: Path = _REQ_LOCK_PATH) -> list[dict[str, Any]]:
    license_map = _installed_license_map()
    components: list[dict[str, Any]] = []
    if not req_lock_path.is_file():
        return components
    for raw_line in req_lock_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line:
            continue
        match = _PIN_RE.match(line)
        if not match:
            continue
        name, version = match.group(1), match.group(2)
        norm = _normalize_pypi_name(name)
        entry: dict[str, Any] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:pypi/{norm}@{version}",
            "scope": "required",
        }
        lic = license_map.get(norm)
        if lic:
            entry["licenses"] = [{"license": {"name": lic}}]
        components.append(entry)
    return components


def _collect_npm_components(npm_lock_path: Path = _NPM_LOCK_PATH) -> list[dict[str, Any]]:
    components: list[dict[str, Any]] = []
    if not npm_lock_path.is_file():
        return components
    data = json.loads(npm_lock_path.read_text(encoding="utf-8"))
    packages = data.get("packages") or {}
    seen: set[tuple[str, str]] = set()
    for pkg_path, info in sorted(packages.items()):
        if not pkg_path or not isinstance(info, dict):
            continue
        if info.get("dev"):
            continue
        version = str(info.get("version") or "").strip()
        if not version:
            continue
        name = str(info.get("name") or "").strip()
        if not name:
            parts = pkg_path.split("node_modules/")
            name = parts[-1] if parts else pkg_path
        key = (name, version)
        if key in seen:
            continue
        seen.add(key)
        entry: dict[str, Any] = {
            "type": "library",
            "name": name,
            "version": version,
            "purl": f"pkg:npm/{name.replace('@', '%40')}@{version}",
            "scope": "required",
        }
        lic = str(info.get("license") or "").strip()
        if lic:
            entry["licenses"] = [{"license": {"id": lic}}]
        components.append(entry)
    return components


def build_cyclonedx_sbom(*, include_npm: bool = True) -> dict[str, Any]:
    components = _collect_python_components()
    if include_npm:
        components.extend(_collect_npm_components())
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "component": {
                "type": "application",
                "name": "bobodan",
                "version": "0.1.0",
                "licenses": [{"license": {"id": "Apache-2.0"}}],
            },
        },
        "components": components,
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def write_sha256sums(paths: list[Path], output_path: Path) -> None:
    lines: list[str] = []
    for target in sorted(paths, key=lambda p: p.name.lower()):
        if target.is_file():
            lines.append(f"{sha256_file(target)}  {target.name}")
    output_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate CycloneDX SBOM and SHA256SUMS.txt.")
    parser.add_argument("--output-dir", default="dist-sbom", help="Directory to write SBOM and SHA256SUMS.txt")
    parser.add_argument("--python-only", action="store_true", help="Exclude npm components")
    parser.add_argument("artifacts", nargs="*", help="Additional release artifacts to include in SHA256SUMS.txt")
    args = parser.parse_args(argv)

    out_dir = Path(args.output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    sbom_path = out_dir / DEFAULT_SBOM_NAME
    sums_path = out_dir / DEFAULT_SUMS_NAME

    sbom = build_cyclonedx_sbom(include_npm=not args.python_only)
    sbom_path.write_text(json.dumps(sbom, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    targets: list[Path] = [sbom_path]
    for raw in args.artifacts:
        candidate = Path(raw).resolve()
        if candidate.is_file():
            targets.append(candidate)
        elif candidate.is_dir():
            targets.extend(p for p in candidate.iterdir() if p.is_file() and p.name != DEFAULT_SUMS_NAME)

    write_sha256sums(targets, sums_path)
    print(f"SBOM generated: {sbom_path} ({len(sbom['components'])} components)")
    print(f"Checksums written: {sums_path} ({len(targets)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
