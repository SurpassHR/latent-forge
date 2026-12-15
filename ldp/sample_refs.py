"""Resolve sample reference images and pair them with preview prompts.

The training queue stores the resolved pairs so a later enqueue can reuse the
same references, and Fizgig receives one remote directory instead of a single
hard-coded ``_control/0000.png``.
"""

from __future__ import annotations

import hashlib
import re
import zipfile

from pathlib import Path
from typing import Any

from PIL import Image

from .media import IMAGE_EXTS

# Intentional exception to the pipeline's shared image set: sample reference
# images also accept BMP and AVIF. Keep this explicit local whitelist instead
# of widening ldp.media.IMAGE_EXTS for every ingest path.
SAMPLE_REFERENCE_EXTS = IMAGE_EXTS | {".bmp", ".avif"}
PAIRINGS = {"one_to_one", "matrix", "first_only"}


class SampleRefError(ValueError):
    """A sample reference request that cannot be resolved."""


def _images(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in SAMPLE_REFERENCE_EXTS
    )


def _dedupe(paths: list[Path]) -> tuple[list[Path], list[str]]:
    seen: set[str] = set()
    kept: list[Path] = []
    warnings: list[str] = []
    for path in paths:
        key = path.name.lower()
        if key in seen:
            warnings.append(f"{path.name}: duplicate reference name ignored")
            continue
        seen.add(key)
        kept.append(path)
    return kept, warnings


def _caption(path: Path) -> str:
    try:
        return path.with_suffix(".txt").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _one_line(value: object) -> str:
    return " ".join(str(value or "").split())


def _short_side(path: Path) -> int | None:
    try:
        with Image.open(path) as image:
            return min(image.size)
    except Exception:  # noqa: BLE001 - a broken image is reported by its size
        return None


def _dataset_source(data_dir: Path, name: str) -> Path | None:
    if not re.fullmatch(r"[\w\-\u4e00-\u9fff]+", name or ""):
        return None
    raw = data_dir / "raw" / name
    if raw.is_dir():
        return raw
    dataset = data_dir / "dataset" / name
    return dataset if dataset.is_dir() else None


def _digest(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode("utf-8"))
        digest.update(str(path.stat().st_size).encode("ascii"))
        with path.open("rb") as handle:
            while chunk := handle.read(1 << 20):
                digest.update(chunk)
    return digest.hexdigest()


def resolve(
    data_dir: Path,
    *,
    name: str,
    control_dataset: str = "",
    sample_reference_dataset: str = "",
    sample_reference_dir: str = "",
    sample_references: list[str] | None = None,
    sample_pairing: str = "one_to_one",
    sample_prompts: list[str] | None = None,
    sample_use_ref_captions: bool = False,
    sample_max_outputs: int = 12,
    sample_every_n_epochs: int = 0,
) -> dict[str, Any]:
    """Resolve local references and their prompt pairs.

    With no reference arguments this returns the legacy single reference (the
    first image of an i2i dataset's ``_control/``) and ``first_only`` pairing,
    so an old enqueue body keeps the same behaviour.
    """
    explicit = bool(sample_reference_dataset or sample_reference_dir or sample_references)
    warnings: list[str] = []
    source: Path | None = None
    if sample_reference_dataset:
        source = _dataset_source(data_dir, sample_reference_dataset)
        if source is None:
            raise SampleRefError(f"sample_reference_dataset 不存在：{sample_reference_dataset}")
    elif sample_reference_dir:
        source = Path(sample_reference_dir).expanduser()
        if not source.is_dir():
            raise SampleRefError(f"sample_reference_dir 不存在：{sample_reference_dir}")

    refs: list[Path] = []
    if sample_references:
        for value in sample_references:
            path = Path(str(value)).expanduser()
            if not path.is_absolute() and source is not None:
                path = source / path
            if not path.is_file():
                warnings.append(f"{value}: reference image not found")
                continue
            if path.suffix.lower() not in SAMPLE_REFERENCE_EXTS:
                warnings.append(f"{path.name}: not an image")
                continue
            refs.append(path)
    elif source is not None:
        refs = (_images(source / "_control")
                if sample_reference_dataset == name and control_dataset
                and (source / "_control").is_dir()
                else _images(source))
        if not refs and (source / "_control").is_dir():
            refs = _images(source / "_control")

    if not explicit:
        dataset = data_dir / "dataset" / name
        control = dataset / "_control"
        refs = _images(control)[:1] if control.is_dir() else _images(dataset)[:1]

    refs, duplicate_warnings = _dedupe(refs)
    warnings.extend(duplicate_warnings)
    if explicit and not refs:
        warnings.append("no reference images found")

    pairing = str(sample_pairing or "one_to_one").strip().lower()
    if pairing not in PAIRINGS:
        raise SampleRefError(f"sample_pairing 只能是 {' / '.join(sorted(PAIRINGS))}")
    if not explicit:
        pairing = "first_only"

    # Fizgig reads ``--sample_reference_dir`` with ``sorted(os.listdir(...))``.
    # Keep the local pairs in the same order; an explicit list may arrive in
    # another order, and pairing prompts by its positions would otherwise
    # drift from the remote run.
    requested_refs = list(refs) if sample_references else []
    refs = sorted(refs, key=lambda path: path.name)

    prompts = [_one_line(prompt) for prompt in (sample_prompts or [])
               if _one_line(prompt)]
    if pairing == "one_to_one" and requested_refs and prompts:
        # Prompts supplied alongside an explicit reference list are positional:
        # move them with their reference instead of re-pairing them after the
        # folder-order sort above.
        by_ref = {
            ref.name: prompts[index]
            for index, ref in enumerate(requested_refs[:len(prompts)])
        }
        prompts = [by_ref[ref.name] for ref in refs if ref.name in by_ref]
    if sample_use_ref_captions and explicit:
        captions: list[str] = []
        for index, ref in enumerate(refs):
            text = _one_line(_caption(ref))
            if text:
                captions.append(text)
                continue
            fallback = prompts[index] if index < len(prompts) else "A high quality photo"
            warnings.append(
                f"{ref.name}: missing same-name .txt; "
                + (f"using sample_prompts[{index}]" if index < len(prompts)
                   else "using the default prompt")
            )
            captions.append(fallback)
        prompts = captions
    if not explicit and refs and not prompts:
        prompts = [""]
    if explicit and not prompts:
        prompts = [""]

    pairs: list[tuple[Path | None, str]] = []
    if pairing == "first_only":
        if refs:
            pairs = [(refs[0], prompt) for prompt in prompts]
        else:
            pairs = [(None, prompt) for prompt in prompts]
    elif pairing == "one_to_one":
        count = min(len(refs), len(prompts))
        if len(refs) != len(prompts):
            if len(refs) < len(prompts):
                warnings.append(f"only {len(refs)} of {len(prompts)} prompts will be used")
            else:
                warnings.append(f"only {len(prompts)} of {len(refs)} references will be used")
        pairs = [(refs[index], prompts[index]) for index in range(count)]
    else:
        all_pairs = [(ref, prompt) for ref in refs for prompt in prompts]
        limit = max(1, int(sample_max_outputs or 12))
        if len(all_pairs) > limit:
            warnings.append(
                f"matrix {len(refs)}x{len(prompts)}={len(all_pairs)} exceeds "
                f"sample_max_outputs={limit}; truncated"
            )
            all_pairs = all_pairs[:limit]
        pairs = all_pairs
    limit = max(1, int(sample_max_outputs or 12))
    if len(pairs) > limit:
        warnings.append(f"pairing produced {len(pairs)} previews; truncated to {limit}")
        pairs = pairs[:limit]

    for ref in refs:
        side = _short_side(ref)
        if side is not None and side < 512:
            warnings.append(f"{ref.name}: short side {side} < 512")

    if not explicit and refs:
        # Legacy behaviour is one hard-coded reference, even when several
        # prompts run against it.
        resolved = [{
            "ref": refs[0].name,
            "local": str(refs[0]),
            "remote": "",
            "prompt": prompts[0] if prompts else "",
        }]
    else:
        resolved = [
            {
                "ref": ref.name if ref is not None else "",
                "local": str(ref) if ref is not None else "",
                "remote": "",
                "prompt": prompt,
            }
            for ref, prompt in pairs
        ]
    upload_paths: list[Path] = []
    for ref in refs:
        upload_paths.append(ref)
        caption = ref.with_suffix(".txt")
        if caption.is_file():
            upload_paths.append(caption)
    return {
        "explicit": explicit,
        "source_dir": str(source) if source is not None else "",
        "sample_reference_dataset": str(sample_reference_dataset or ""),
        "sample_reference_dir": str(sample_reference_dir or ""),
        "sample_references": [str(ref) for ref in refs],
        "sample_pairing": pairing,
        "sample_use_ref_captions": bool(sample_use_ref_captions),
        "sample_max_outputs": max(1, int(sample_max_outputs or 12)),
        "sample_every_n_epochs": max(0, int(sample_every_n_epochs or 0)),
        "sample_outputs_per_epoch": len(pairs),
        "resolved_sample_references": resolved,
        "sample_warnings": warnings,
        "prompts": prompts,
        "refs": refs,
        "upload_paths": upload_paths,
        "hash": _digest(upload_paths),
        "bytes": sum(path.stat().st_size for path in upload_paths),
    }


def build_zip(paths: list[Path], destination: Path) -> None:
    """Zip references and their captions under their original base names."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in paths:
            archive.write(path, arcname=path.name)
