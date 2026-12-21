from __future__ import annotations

"""Training-family schema parsing, curated advanced fields and sample-config
assembly. Extracted from ``training_service.py`` without behavior changes.
"""

import re
from pathlib import Path
import sqlite3
from typing import Any

from ldp.fizgig import (
    edit_kind_label,
    form_row,
    normalize_known_override,
)

from ..db import (
    _media_scope_query,
    get_conn,
    get_server_conn,
)
from .training_common import (
    _SCHEMA_CACHE,
    _active_job_server_targets,
    _is_modal_like_server,
    _norm_url,
    _pick_training_server,
    _resolve_fizgig_client,
)

_DEFAULT_MP_CHOICES: list[str] = [
    "0.25", "0.37", "0.5", "0.75", "1.0", "1.05", "1.5", "2.0", "2.4", "3.0", "4.2",
]

_FALLBACK_FAMILIES: list[dict[str, Any]] = [
    {"key": "moss_image", "displayName": "MOSS-Image", "supportsEdit": True, "defaultMode": "i2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "krea2", "displayName": "Krea 2", "supportsEdit": False, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "qwen_image21", "displayName": "Qwen Image 2.1", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "minimax_image", "displayName": "MiniMax H3 Image", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "klein", "displayName": "Klein 9B", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
    {"key": "flux3", "displayName": "Flux 3 Image Klein", "supportsEdit": True, "defaultMode": "t2i", "megapixelChoices": list(_DEFAULT_MP_CHOICES), "defaultSampleAtFirst": True},
]

_CURATED_ADVANCED_ORDER: list[tuple[str, str]] = [
    ("LEARNING_RATE", "optimizer"),
    ("ADAPTIVE_LR", "optimizer"),
    ("OPTIMIZER", "optimizer"),
    ("OPTIMIZER_TYPE", "optimizer"),
    ("LR_SCHEDULER", "optimizer"),
    ("SCHEDULER", "optimizer"),
    ("MAX_GRAD_NORM", "optimizer"),
    ("SEED", "optimizer"),
    ("NETWORK_ALPHA", "lora"),
    ("TRAIN_ATTENTION_ONLY", "lora"),
    ("ATTENTION_ONLY", "lora"),
    ("LOKR_FACTOR", "lora"),
    ("LORA_LR_RATIO", "lora"),
    ("BATCH_SIZE", "memory"),
    ("GRADIENT_ACCUMULATION", "memory"),
    ("FAMILY_PRECISION", "memory"),
    ("BLOCKS_SWAP", "memory"),
    ("COMPILE_BLOCKS", "memory"),
    ("ENABLE_CACHE", "memory"),
    ("STAGE_MP", "memory"),
    ("SAVE_EVERY_N_EPOCHS", "save"),
    ("KEEP_LAST_N_STATES", "save"),
    ("SAVE_STATE", "save"),
    ("SAVE_STATE_ON_TRAIN_END", "save"),
    ("SAMPLE_STEPS", "sample"),
    ("SAMPLE_CFG_SCALE", "sample"),
    ("SAMPLE_SEED", "sample"),
]
_CURATED_ADVANCED_GROUP = {key: grp for key, grp in _CURATED_ADVANCED_ORDER}
_CURATED_ADVANCED_RANK = {key: idx for idx, (key, _grp) in enumerate(_CURATED_ADVANCED_ORDER)}
_OPT_SCHED_HINT_RE = re.compile(r"(OPTIM|SCHED|LR_DECAY|WARMUP)", re.IGNORECASE)


def _extract_family_presets_and_fields(
    fam: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    presets: list[dict[str, Any]] = []
    for item in fam.get("presets") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        raw_vals = item.get("values") if isinstance(item.get("values"), dict) else {}
        clean_vals: dict[str, Any] = {}
        for vk, vv in raw_vals.items():
            if isinstance(vv, (str, int, float, bool)):
                clean_vals[str(vk)] = vv
        presets.append({
            "name": name,
            "values": clean_vals,
        })

    fields: list[dict[str, Any]] = []
    seen: set[str] = set()
    for section in (fam.get("form") or {}).get("sections") or []:
        if not isinstance(section, dict):
            continue
        for row in section.get("rows") or []:
            if not isinstance(row, dict):
                continue
            rk = str(row.get("key") or "").strip()
            if not rk or rk in seen:
                continue
            rlabel = str(row.get("label") or rk).strip()
            is_curated = rk in _CURATED_ADVANCED_GROUP
            is_opt_sched = bool(_OPT_SCHED_HINT_RE.search(rk))
            is_attn_only = (
                "attention_only" in rk.lower()
                or "attn_only" in rk.lower()
                or "attention only" in rlabel.lower()
            )
            if not is_curated and not is_opt_sched and not is_attn_only:
                continue
            seen.add(rk)
            choices = [
                str(c).strip() for c in (row.get("choices") or []) if str(c).strip()
            ]
            default_val = row.get("default")
            if not isinstance(default_val, (str, int, float, bool)):
                default_val = None
            group = _CURATED_ADVANCED_GROUP.get(rk, "lora" if is_attn_only else "optimizer")
            fields.append({
                "key": rk,
                "label": str(row.get("label") or rk).strip(),
                "kind": str(row.get("kind") or "text").strip(),
                "choices": choices,
                "default": default_val,
                "group": group,
            })
    fields.sort(key=lambda item: (_CURATED_ADVANCED_RANK.get(item["key"], 999), item["key"]))
    return presets, fields


def _sanitize_training_overrides(raw: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, Any] = {}
    for raw_key, value in raw.items():
        key = str(raw_key or "").strip()
        if not key or value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        try:
            normalized = normalize_known_override(key, value)
        except ValueError as exc:
            raise ValueError(f"高级参数 {key} 无效：{exc}") from exc
        if isinstance(normalized, str):
            normalized = normalized.strip()
            if not normalized:
                continue
        if isinstance(normalized, (str, int, float, bool)):
            cleaned[key] = normalized
    return cleaned

def get_training_schema(server_id: str | None = None) -> dict[str, Any]:
    """Return available Fizgig model families without waking idle Modal containers."""
    with get_conn() as conn:
        srv = _pick_training_server(conn, server_id)
        local_jobs = [dict(r) for r in conn.execute("SELECT server_id, phase FROM training_jobs").fetchall()]
    with get_server_conn() as sconn:
        srv_rows = sconn.execute("SELECT id, kind, url FROM servers").fetchall()

    if not srv:
        return {
            "online": False,
            "serverId": "",
            "serverName": "",
            "families": list(_FALLBACK_FAMILIES),
        }

    srv_id = str(srv["id"])
    srv_name = str(srv["name"])
    srv_dict = dict(srv)
    srv_url_norm = _norm_url(srv_dict.get("url"))
    all_urls = {str(r["id"]): _norm_url(r["url"]) for r in srv_rows}
    modal_urls = {
        _norm_url(r["url"])
        for r in srv_rows
        if str(r["kind"] or "").lower() == "modal" and _norm_url(r["url"])
    }
    cached_families = _SCHEMA_CACHE.get(srv_url_norm) if srv_url_norm else None

    if str(srv["status"]) != "online":
        return {
            "online": False,
            "serverId": srv_id,
            "serverName": srv_name,
            "families": list(cached_families or _FALLBACK_FAMILIES),
        }

    # Never hit an idle Modal endpoint just because the Push Training modal opened
    if _is_modal_like_server(srv_dict, modal_urls):
        active_ids, active_urls = _active_job_server_targets(local_jobs, all_urls)
        if srv_id not in active_ids and srv_url_norm not in active_urls:
            return {
                "online": bool(cached_families),
                "serverId": srv_id,
                "serverName": srv_name,
                "families": list(cached_families or _FALLBACK_FAMILIES),
                "skippedIdle": True,
            }

    try:
        client = _resolve_fizgig_client(srv, timeout=6.0, reason="schema")
        schema = client.schema()
        raw_families = schema.get("families") or []
        parsed: list[dict[str, Any]] = []
        for fam in raw_families:
            if not isinstance(fam, dict):
                continue
            key = str(fam.get("key") or "").strip()
            if not key:
                continue
            supports_edit = bool(edit_kind_label(fam))
            mp_row = form_row(fam, "DATASET_MEGAPIXELS")
            mp_choices = [
                str(c).strip() for c in (mp_row.get("choices") or []) if str(c).strip()
            ] or list(_DEFAULT_MP_CHOICES)
            first_row = form_row(fam, "SAMPLE_AT_FIRST")
            default_sample_first = bool(first_row.get("default", True))
            presets, advanced_fields = _extract_family_presets_and_fields(fam)
            parsed.append({
                "key": key,
                "displayName": str(fam.get("display_name") or key),
                "supportsEdit": supports_edit,
                "defaultMode": "i2i" if (supports_edit and "moss" in key.lower()) else "t2i",
                "megapixelChoices": mp_choices,
                "defaultSampleAtFirst": default_sample_first,
                "presets": presets,
                "advancedFields": advanced_fields,
            })
        if parsed:
            if srv_url_norm:
                _SCHEMA_CACHE[srv_url_norm] = list(parsed)
            return {
                "online": True,
                "serverId": srv_id,
                "serverName": srv_name,
                "families": parsed,
            }
    except FizgigError:
        pass

    return {
        "online": False,
        "serverId": srv_id,
        "serverName": srv_name,
        "families": list(cached_families or _FALLBACK_FAMILIES),
    }

def _resolve_sample_config(
    conn: sqlite3.Connection,
    *,
    collection_id: str,
    sample_ref_collection_id: str | None,
    sample_ref_asset_ids: list[str],
    sample_pairing: str,
    sample_max_outputs: int,
    sample_every_n_epochs: int,
    sample_prompts: list[str],
    val_collection_id: str | None = None,
    val_collection_name: str = "",
    val_collection_type: str = "",
    megapixels: str = "1.0",
    sample_at_first: bool = True,
    extra_warnings: list[str] | None = None,
) -> dict[str, Any]:
    pairing = (sample_pairing or "one_to_one").strip().lower()
    if pairing not in {"one_to_one", "matrix", "first_only"}:
        pairing = "one_to_one"
    max_outputs = max(1, min(24, int(sample_max_outputs or 6)))
    every_n = max(0, min(50, int(sample_every_n_epochs or 0)))

    ordered_ids: list[str] = []
    seen: set[str] = set()
    for raw_id in sample_ref_asset_ids or []:
        aid = str(raw_id or "").strip()
        if aid and aid not in seen:
            seen.add(aid)
            ordered_ids.append(aid)

    refs: list[dict[str, Any]] = []
    warnings: list[str] = list(extra_warnings or [])
    for aid in ordered_ids:
        row = conn.execute(
            "SELECT id, title, current_path, dimensions, kind FROM assets WHERE id = ? AND trashed = 0",
            (aid,),
        ).fetchone()
        if not row or row["kind"] != "image":
            warnings.append(f"参考图不存在或非图片：{aid}")
            continue
        if not Path(row["current_path"]).is_file():
            warnings.append(f"参考图源文件缺失：{row['title']}")
            continue
        refs.append({
            "id": row["id"],
            "title": row["title"],
            "dimensions": row["dimensions"] or "",
            "thumbnailUrl": f"/media/{row['id']}/thumb{_media_scope_query(first=True)}",
        })

    pairs: list[dict[str, Any]] = []
    if refs:
        if pairing == "first_only":
            pairs = [
                {"refId": refs[0]["id"], "refTitle": refs[0]["title"], "prompt": p}
                for p in sample_prompts
            ]
        elif pairing == "matrix":
            pairs = [
                {"refId": ref["id"], "refTitle": ref["title"], "prompt": p}
                for ref in refs
                for p in sample_prompts
            ]
        else:
            count = min(len(refs), len(sample_prompts))
            if len(refs) != len(sample_prompts):
                warnings.append(
                    f"一一对应模式下参考图({len(refs)}张)与Prompt({len(sample_prompts)}条)数量不一致，将取前 {count} 对"
                )
            pairs = [
                {"refId": refs[i]["id"], "refTitle": refs[i]["title"], "prompt": sample_prompts[i]}
                for i in range(count)
            ]
    else:
        pairs = [{"refId": "", "refTitle": "", "prompt": p} for p in sample_prompts]

    if len(pairs) > max_outputs:
        warnings.append(f"采样组合共 {len(pairs)} 组，将按上限截断为 {max_outputs} 张")
        pairs = pairs[:max_outputs]

    return {
        "valCollectionId": val_collection_id or None,
        "valCollectionName": val_collection_name,
        "valCollectionType": val_collection_type,
        "megapixels": str(megapixels or "1.0").strip() or "1.0",
        "sampleAtFirst": bool(sample_at_first),
        "refCollectionId": val_collection_id or sample_ref_collection_id or "",
        "refAssetIds": [r["id"] for r in refs],
        "refs": refs,
        "pairing": pairing,
        "maxOutputs": max_outputs,
        "everyNEpochs": every_n,
        "previewPairs": pairs,
        "outputsPerEpoch": len(pairs),
        "warnings": warnings,
    }
