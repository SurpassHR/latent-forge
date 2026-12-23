from __future__ import annotations

"""Dataset ZIP assembly, upload dedupe cache, training-family resolution and
HF resume-asset helpers. Extracted from ``training_service.py`` without
behavior changes.
"""

import hashlib
import io
import json
import re
import time
import zipfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from ldp.fizgig import FizgigClient, FizgigError, edit_kind_label

from ..db import fetch_collection_names, get_conn
from ..events import event_bus
from .dataset_service import (
    _ascii_slug,
    _compose_caption,
    effective_pair_instruction,
    resolve_dataset_asset_rows,
    resolve_i2i_pair_rows,
)
from .training_common import (
    _DISPATCH_LOCK,
    _JOB_LOG_CACHE,
    _UPLOAD_CACHE_KV_KEY,
    _log_kv_key,
    _norm_url,
    serialize_training_job,
)

def _write_image_as_hq_jpg(zf: zipfile.ZipFile, src: Path, arc_stem: str) -> str:
    """Write ``src`` into ``zf`` as ``<arc_stem>.jpg`` (4:4:4 visually lossless JPEG).

    Already-upright RGB JPEGs are copied verbatim to avoid double-generation loss.
    Other formats (PNG, WebP, RGBA/P, grayscale, CMYK, EXIF-rotated JPEG) are
    normalized to upright RGB and encoded with ``quality=100, subsampling=0``.
    """
    arc_name = f"{arc_stem}.jpg"
    try:
        with Image.open(src) as im:
            exif = im.getexif()
            orientation = exif.get(274, 1) if exif else 1
            if (
                src.suffix.lower() in {".jpg", ".jpeg"}
                and im.format == "JPEG"
                and im.mode == "RGB"
                and orientation in (None, 1)
            ):
                zf.write(src, arcname=arc_name)
                return arc_name

            icc_profile = im.info.get("icc_profile")
            im = ImageOps.exif_transpose(im)
            has_alpha = im.mode in {"RGBA", "LA", "PA"} or (
                im.mode == "P" and "transparency" in im.info
            )
            if has_alpha:
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.getchannel("A"))
                rgb = bg
            elif im.mode != "RGB":
                rgb = im.convert("RGB")
            else:
                rgb = im

            save_kwargs: dict[str, Any] = {
                "format": "JPEG",
                "quality": 100,
                "subsampling": 0,
                "optimize": True,
            }
            if icc_profile:
                save_kwargs["icc_profile"] = icc_profile
            buf = io.BytesIO()
            rgb.save(buf, **save_kwargs)
    except OSError as exc:
        raise FizgigError(f"无法将图片转换为 JPEG：{src.name}: {exc}") from exc

    zf.writestr(arc_name, buf.getvalue())
    return arc_name


def _build_fizgig_dataset_zips(
    collection_id: str,
    train_mode: str,
    prepend_trigger: bool,
    tmp_dir: Path,
) -> tuple[Path, Path | None, str, str, str]:
    """Build flat Fizgig upload ZIPs for target images (+ control start images when i2i)."""
    with get_conn() as conn:
        col = conn.execute(
            "SELECT * FROM collections WHERE id = ? AND trashed = 0",
            (collection_id,),
        ).fetchone()
        if not col:
            raise KeyError(f"Collection not found: {collection_id}")
        slug = _ascii_slug(col["name"])
        trigger = (col["trigger_word"] or "").strip()
        is_i2i = train_mode == "i2i" or (col["dataset_type"] or "t2i") == "i2i"

        if is_i2i:
            rows = resolve_i2i_pair_rows(conn, collection_id)
        else:
            rows = resolve_dataset_asset_rows(conn, collection_id, kind="image")

    target_zip = tmp_dir / f"{slug}.zip"
    if is_i2i:
        control_slug = f"{slug}_start"
        control_zip = tmp_dir / f"{control_slug}.zip"
        sample_instruction = ""
        count = 0
        with (
            zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf_end,
            zipfile.ZipFile(control_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf_start,
        ):
            for r in rows:
                s_path = Path(r["start_path"])
                e_path = Path(r["end_path"])
                if not s_path.is_file() or not e_path.is_file():
                    continue
                stem = f"{count:04d}"
                _write_image_as_hq_jpg(zf_start, s_path, stem)
                _write_image_as_hq_jpg(zf_end, e_path, stem)
                raw_txt = effective_pair_instruction(r)
                txt = _compose_caption(raw_txt, trigger, prepend_trigger)
                if not sample_instruction and txt:
                    sample_instruction = txt
                zf_end.writestr(f"{stem}.txt", txt.encode("utf-8"))
                count += 1
        if count == 0:
            raise FizgigError("I2I 配对源文件缺失，无法打包上传")
        return target_zip, control_zip, slug, control_slug, sample_instruction

    count = 0
    with zipfile.ZipFile(target_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for r in rows:
            src = Path(r["current_path"])
            if not src.is_file():
                continue
            stem = f"{count:04d}"
            _write_image_as_hq_jpg(zf, src, stem)
            txt = _compose_caption(
                r["description"] or r["caption"] or r["title"] or "",
                trigger,
                prepend_trigger,
            )
            zf.writestr(f"{stem}.txt", txt.encode("utf-8"))
            count += 1
    if count == 0:
        raise FizgigError("数据集中没有可训练的图像文件")
    return target_zip, None, slug, "", ""


def _build_sample_refs_zip(ref_ids: list[str], tmp_dir: Path) -> tuple[Path | None, list[str]]:
    if not ref_ids:
        return None, []
    with get_conn() as conn:
        items: list[tuple[Path, str]] = []
        for aid in ref_ids:
            row = conn.execute(
                "SELECT title, current_path FROM assets WHERE id = ? AND trashed = 0 AND kind = 'image'",
                (aid,),
            ).fetchone()
            if row and Path(row["current_path"]).is_file():
                items.append((Path(row["current_path"]), str(row["title"] or "")))
    if not items:
        return None, []
    zip_path = tmp_dir / "sample_refs.zip"
    arc_names: list[str] = []
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (p, title) in enumerate(items):
            raw_stem = Path(title).stem if title else p.stem
            safe_stem = re.sub(r"[^a-zA-Z0-9._-]+", "_", raw_stem).strip("._-") or f"ref_{idx}"
            arc = _write_image_as_hq_jpg(zf, p, f"{idx:02d}_{safe_stem}")
            arc_names.append(arc)
    return zip_path, arc_names


def _update_job(job_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
    if not fields:
        return None
    sets = [f"{k} = ?" for k in fields]
    params = [*fields.values(), job_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE training_jobs SET {', '.join(sets)} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM training_jobs WHERE id = ?", (job_id,)).fetchone()
        names = fetch_collection_names(conn) if row else {}
        cached_stats: dict[str, dict[str, Any]] = {}
        if row:
            with _DISPATCH_LOCK:
                st = _JOB_LOG_CACHE.get(job_id)
                if st and isinstance(st.get("systemStats"), dict):
                    cached_stats[job_id] = st["systemStats"]
            if job_id not in cached_stats:
                kv_row = conn.execute(
                    "SELECT value_json FROM kv_store WHERE key = ?",
                    (_log_kv_key(job_id),),
                ).fetchone()
                if kv_row and kv_row["value_json"]:
                    try:
                        cand = json.loads(kv_row["value_json"]).get("systemStats")
                        if isinstance(cand, dict) and cand:
                            cached_stats[job_id] = cand
                    except (TypeError, ValueError):
                        pass
    if not row:
        return None
    serialized = serialize_training_job(
        row, collection_names=names, system_stats_map=cached_stats or None
    )
    event_bus.publish("training.updated", {"job": serialized})
    return serialized

def _zip_content_sha256(zip_path: Path) -> tuple[str, int]:
    """Deterministic SHA-256 over sorted ZIP member names and uncompressed bytes."""
    h = hashlib.sha256()
    count = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in sorted(zf.infolist(), key=lambda item: item.filename):
            if info.is_dir():
                continue
            count += 1
            h.update(info.filename.encode("utf-8"))
            h.update(b"\0")
            h.update(str(info.file_size).encode("ascii"))
            h.update(b"\0")
            with zf.open(info, "r") as member:
                for chunk in iter(lambda: member.read(1024 * 1024), b""):
                    h.update(chunk)
            h.update(b"\n")
    return h.hexdigest(), count

def _load_upload_cache() -> dict[str, dict[str, Any]]:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value_json FROM kv_store WHERE key = ?",
            (_UPLOAD_CACHE_KV_KEY,),
        ).fetchone()
    if not row:
        return {}
    try:
        parsed = json.loads(row["value_json"] or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _save_upload_cache_entry(cache_key: str, entry: dict[str, Any]) -> None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value_json FROM kv_store WHERE key = ?",
            (_UPLOAD_CACHE_KV_KEY,),
        ).fetchone()
        try:
            cur = json.loads(row["value_json"] or "{}") if row else {}
            if not isinstance(cur, dict):
                cur = {}
        except (TypeError, ValueError):
            cur = {}
        cur[cache_key] = entry
        conn.execute(
            """
            INSERT INTO kv_store (key, value_json)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json
            """,
            (_UPLOAD_CACHE_KV_KEY, json.dumps(cur, ensure_ascii=False)),
        )

def _remote_folder_exists(
    client: FizgigClient,
    remote_path: str,
    folder: str,
    *,
    nested: bool = False,
) -> bool:
    norm_remote = str(remote_path or "").strip().rstrip("/")
    if not norm_remote:
        return False
    if not nested:
        try:
            for item in client.datasets().get("datasets") or []:
                if not isinstance(item, dict):
                    continue
                if str(item.get("name") or "") == folder:
                    return True
                if str(item.get("path") or "").strip().rstrip("/") == norm_remote:
                    return True
        except FizgigError:
            pass
    try:
        payload = client.samples(norm_remote)
        items = payload.get("items") or payload.get("samples") or []
        if isinstance(items, list) and len(items) > 0:
            return True
    except FizgigError:
        pass
    return False


def _upload_zip_if_changed(
    client: FizgigClient,
    server_url: str,
    zip_path: Path,
    folder: str,
    *,
    nested: bool = False,
    fallback_remote_path: str = "",
) -> tuple[str, bool]:
    """Upload a dataset ZIP only if content changed; isolate changed content in a versioned folder.

    - Matching content SHA-256 on the same server (even after a collection rename) reuses the
      existing remote folder without re-uploading.
    - When the same logical folder name receives *different* content, upload into
      ``<folder>_<sha8>`` so Fizgig's additive unzip never collides with stale ``.jpg``/``.png`` files.
    """
    digest, member_count = _zip_content_sha256(zip_path)
    norm_srv = _norm_url(server_url)
    cache_key = f"{norm_srv}|{folder}"
    cache = _load_upload_cache()
    cached = cache.get(cache_key)

    # 1. Exact folder + content hit
    if (
        isinstance(cached, dict)
        and str(cached.get("sha256") or "") == digest
        and str(cached.get("remotePath") or "").strip()
        and _remote_folder_exists(client, str(cached["remotePath"]), folder, nested=nested)
    ):
        return str(cached["remotePath"]).strip(), True

    # 2. Same content on same server under a previous name (e.g. after dataset rename)
    srv_prefix = f"{norm_srv}|"
    for key, entry in cache.items():
        if not key.startswith(srv_prefix) or key == cache_key or not isinstance(entry, dict):
            continue
        prev_folder = key.split("|", 1)[1]
        if bool(prev_folder.startswith("sample_refs/")) != bool(nested):
            continue
        if (
            str(entry.get("sha256") or "") == digest
            and str(entry.get("remotePath") or "").strip()
            and _remote_folder_exists(client, str(entry["remotePath"]), prev_folder, nested=nested)
        ):
            _save_upload_cache_entry(cache_key, {**entry, "updatedAt": int(time.time() * 1000)})
            return str(entry["remotePath"]).strip(), True

    # 3. Same folder previously held different bytes -> use fresh content-addressed folder
    #    to avoid Fizgig merging stale files (e.g. 0010.jpg + 0010.png collision).
    upload_folder = folder
    if (
        isinstance(cached, dict)
        and str(cached.get("sha256") or "")
        and str(cached.get("sha256") or "") != digest
    ):
        upload_folder = f"{folder}_{digest[:8]}"

    uploaded = client.upload_dataset(zip_path, upload_folder, nested=nested)
    remote_path = _extract_uploaded_path(
        uploaded,
        upload_folder,
        client,
        fallback_path=(
            f"{fallback_remote_path}_{digest[:8]}"
            if fallback_remote_path and upload_folder != folder
            else (fallback_remote_path or f"/mnt/fizgig/datasets/{upload_folder}")
        ),
        nested=nested,
    )
    entry_payload = {
        "sha256": digest,
        "remotePath": remote_path,
        "fileCount": member_count,
        "updatedAt": int(time.time() * 1000),
    }
    _save_upload_cache_entry(cache_key, entry_payload)
    if upload_folder != folder:
        _save_upload_cache_entry(f"{norm_srv}|{upload_folder}", entry_payload)
    return remote_path, False


def _extract_uploaded_path(
    uploaded: dict[str, Any],
    folder: str,
    client: FizgigClient,
    *,
    fallback_path: str = "",
    nested: bool = False,
) -> str:
    if isinstance(uploaded, dict):
        if uploaded.get("path"):
            return str(uploaded["path"])
        ds = uploaded.get("dataset")
        if isinstance(ds, dict) and ds.get("path"):
            return str(ds["path"])
    try:
        ds_resp = client.datasets()
        datasets = ds_resp.get("datasets") or []
        norm_folder = folder.strip("/")
        if not nested:
            for item in datasets:
                if item.get("name") == norm_folder and item.get("path"):
                    return str(item["path"])
        else:
            top_name, _, sub_rel = norm_folder.partition("/")
            for item in datasets:
                if item.get("name") == top_name and item.get("path"):
                    base_path = str(item["path"]).rstrip("/")
                    return f"{base_path}/{sub_rel}" if sub_rel else base_path
        root = str(ds_resp.get("root") or "").strip().rstrip("/")
        if not root:
            for item in datasets:
                p = str(item.get("path") or "").strip().rstrip("/")
                n = str(item.get("name") or "").strip("/")
                if p and n and not item.get("elsewhere") and p.endswith(f"/{n}"):
                    root = p[: -len(n) - 1].rstrip("/")
                    if root:
                        break
        if root:
            return f"{root}/{norm_folder}"
    except FizgigError:
        pass
    return fallback_path or f"/mnt/fizgig/datasets/{folder}"

def _pick_family_key(schema: dict[str, Any], requested: str, train_mode: str) -> str:
    families = [f for f in (schema.get("families") or []) if isinstance(f, dict) and f.get("key")]
    if not families:
        return "moss_image" if requested == "moss_image_edit" else (requested or ("moss_image" if train_mode == "i2i" else "krea2"))
    if requested:
        exact = next((f["key"] for f in families if f["key"] == requested), None)
        if exact:
            return exact
        if requested == "moss_image_edit":
            alias = next((f["key"] for f in families if f["key"] == "moss_image"), None)
            if alias:
                return alias
    if train_mode == "i2i":
        moss_edit = next(
            (f["key"] for f in families if f["key"] == "moss_image" and edit_kind_label(f)),
            None,
        )
        if moss_edit:
            return moss_edit
        edit_fam = next((f["key"] for f in families if edit_kind_label(f)), None)
        if edit_fam:
            return edit_fam
    return str(families[0]["key"])

_STATE_EPOCH_RE = re.compile(r"-(\d+)-state(?:\.tar\.gz)?$", re.IGNORECASE)


def _pick_hf_resume_assets(hf_backup: dict[str, Any]) -> tuple[str, str, list[str]]:
    """Return (repo, newest_state_repo_path, dataset_repo_paths) from hf_backup manifest."""
    repo = str(hf_backup.get("repo") or "").strip()
    raw_files = hf_backup.get("files") if isinstance(hf_backup.get("files"), list) else []
    state_items: list[tuple[int, str, str]] = []
    ds_paths: list[str] = []
    for entry in raw_files:
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "").strip().lower()
        repo_path = str(entry.get("repoPath") or "").strip().lstrip("/")
        name = str(entry.get("name") or Path(repo_path).name).strip()
        if not repo_path:
            continue
        if kind == "state":
            m = _STATE_EPOCH_RE.search(name)
            ep = int(m.group(1)) if m else 0
            state_items.append((ep, name, repo_path))
        elif kind == "dataset":
            ds_paths.append(repo_path)
    state_items.sort(key=lambda item: (item[0], item[1]))
    newest_state = state_items[-1][2] if state_items else ""
    return repo, newest_state, ds_paths
