"""Google Flow conversion automation tests (browser driver fully mocked)."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import subprocess
import sys
import threading
import time

from pathlib import Path

import pytest
from PIL import Image

from ldp import flow_automation as flow
from ldp.flow_automation import (
    FIXED_PROMPT,
    PROMPT_SHA256,
    SUPPORTED_ASPECTS,
    BrowserUnavailableError,
    DownloadError,
    FlowConverter,
    FlowDownload,
    FlowError,
    FlowGenerationError,
    FlowMedia,
    FlowSelection,
    FlowSettings,
    FlowVerificationError,
    InvalidDatasetNameError,
    OutputValidationError,
    UnsupportedAspectError,
    aspect_ratio,
    normalize_aspect,
    validate_dataset_name,
    validate_source_filename,
)
from ldp.workspace import overview


ROOT = Path(__file__).resolve().parent.parent


def _write_image(path: Path, size: tuple[int, int] = (640, 480),
                 color: tuple[int, int, int] = (25, 50, 75)) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path, "JPEG", quality=88)
    return path


def _dimensions_for(aspect: str, *, area: int = 1536 * 1024) -> tuple[int, int]:
    ratio = aspect_ratio(aspect)
    height = max(1, round(math.sqrt(area / ratio)))
    width = max(1, round(height * ratio))
    return width, height


class ActivityTracker:
    def __init__(self):
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0

    def enter(self):
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)

    def leave(self):
        with self.lock:
            self.active -= 1


class FakeDriver:
    def __init__(self, *, upload: bool = False, browser_error: FlowError | None = None,
                 fail_generate_once: bool = False,
                 fail_download_index: int | None = None,
                 bad_dimensions: tuple[int, int] | None = None,
                 activity: ActivityTracker | None = None,
                 generate_delay: float = 0.0):
        self.calls: list[tuple] = []
        self.upload = upload
        self.browser_error = browser_error
        self.fail_generate_once = fail_generate_once
        self.fail_download_index = fail_download_index
        self.bad_dimensions = bad_dimensions
        self.activity = activity
        self.generate_delay = generate_delay
        self.aspect = "3:2"
        self.generate_count = 0

    def session(self):
        return contextlib.nullcontext()

    def snapshot_media_ids(self) -> set[str]:
        self.calls.append(("snapshot_media_ids",))
        if self.browser_error:
            raise self.browser_error
        return {"existing-1"}

    def select_source(self, image: str, *, source_path: Path) -> FlowSelection:
        self.calls.append(("select_source", image, Path(source_path)))
        return FlowSelection(label=image, uploaded=self.upload, media_id="source-media-id")

    def configure(self, *, aspect: str, model: str, mode: str, resolution: str,
                  output_count: int, thinking: str) -> FlowSettings:
        self.aspect = aspect
        args = {
            "aspect": aspect, "model": model, "mode": mode,
            "resolution": resolution, "output_count": output_count,
            "thinking": thinking,
        }
        self.calls.append(("configure", args))
        return FlowSettings(mode=mode, model=model, matched_aspect=aspect,
                            resolution=resolution, output_count="x2", thinking="中")

    def set_prompt(self, prompt: str) -> None:
        self.calls.append(("set_prompt", prompt))

    def generate(self, *, expected_aspect: str) -> None:
        self.calls.append(("generate", expected_aspect))
        self.generate_count += 1
        if self.activity:
            self.activity.enter()
        try:
            if self.generate_delay:
                time.sleep(self.generate_delay)
            if self.fail_generate_once and self.generate_count == 1:
                raise FlowGenerationError("mock generation failure")
        finally:
            if self.activity:
                self.activity.leave()

    def wait_for_results(self, *, baseline_ids: set[str], count: int,
                         timeout_s: float, poll_interval_s: float) -> list[FlowMedia]:
        self.calls.append(("wait_for_results", count, timeout_s, poll_interval_s))
        assert "existing-1" in baseline_ids
        return [FlowMedia(media_id="media-01", label="result", order=1),
                FlowMedia(media_id="media-02", label="result", order=2)]

    def download_original(self, media: FlowMedia, *, resolution: str,
                          staging_dir: Path, index: int, timeout_s: float,
                          poll_interval_s: float) -> FlowDownload:
        self.calls.append(("download_original", media.media_id, resolution, index))
        if self.fail_download_index == index:
            raise DownloadError("mock download failure")
        staging_dir.mkdir(parents=True, exist_ok=True)
        part = staging_dir / f"flow_{index:02d}.jpg.part"
        size = self.bad_dimensions or _dimensions_for(self.aspect)
        _write_image(part, size=size, color=(index * 40, 90, 120))
        payload = part.read_bytes()
        return FlowDownload(
            path=part, width=size[0], height=size[1], size=len(payload),
            sha256=hashlib.sha256(payload).hexdigest(), format="JPEG",
            media_id=media.media_id, resolution=resolution,
        )

    def capture_screenshot(self, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"mock-jpeg-screenshot")
        return path


def _setup(tmp_path: Path, *, filename: str = "google_07370d19bb947346.jpeg"):
    data_dir = tmp_path / "data"
    source_dir = data_dir / "raw" / flow.DEFAULT_SOURCE_DATASET
    source = _write_image(source_dir / filename)
    return data_dir, source_dir, source


# ------------------------------------------------------------ pure rules

def test_supported_aspects_are_exact_and_never_silently_snapped():
    assert SUPPORTED_ASPECTS == (
        "8:1", "4:1", "21:9", "16:9", "3:2", "4:3", "5:4",
        "1:8", "1:4", "9:16", "2:3", "3:4", "4:5", "1:1",
    )
    assert normalize_aspect(" 3:2 ") == "3:2"
    for bad in ("2:1", "1:2", "16x9", "3:2:1", ""):
        with pytest.raises(UnsupportedAspectError) as exc:
            normalize_aspect(bad)
        assert exc.value.code == "unsupported_aspect"
        assert "支持" in str(exc.value)


def test_fixed_prompt_and_archive_name_validation():
    assert FIXED_PROMPT.count("\n\n") == 2
    assert FIXED_PROMPT.startswith("Edit this photograph into a mixed-media image:")
    assert FIXED_PROMPT.endswith("inside the real photograph.")
    assert PROMPT_SHA256 == hashlib.sha256(FIXED_PROMPT.encode()).hexdigest()
    assert validate_dataset_name(flow.DEFAULT_FLOW_DATASET) == flow.DEFAULT_FLOW_DATASET
    for bad in ("test", "Start", "../x", "中文", "a", "run_123"):
        with pytest.raises(InvalidDatasetNameError):
            validate_dataset_name(bad)
    assert validate_source_filename("google_07370d19bb947346.jpeg") == "google_07370d19bb947346.jpeg"
    for bad in ("", "../a.jpg", "dir/a.jpg", ".."):
        with pytest.raises(FlowError) as exc:
            validate_source_filename(bad)
        assert exc.value.code == "invalid_image_name"


# ----------------------------------------------------------- main flow

def test_single_call_builds_correct_sequence_and_manifest(tmp_path):
    data_dir, _source_dir, source = _setup(tmp_path)
    original_bytes = source.read_bytes()
    driver = FakeDriver()
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: driver)

    result = conv.convert(source.name, "3:2")

    assert result["ok"] is True
    assert result["status"] == "success"
    assert result["source"] == source.name
    assert result["requested_aspect"] == result["matched_aspect"] == "3:2"
    assert result["skipped"] is False and result["cache_hit"] is False
    assert result["sizes"] == [[1536, 1024], [1536, 1024]]
    assert [Path(p).name for p in result["output_paths"]] == [
        f"{source.stem}__flow_01.jpg", f"{source.stem}__flow_02.jpg",
    ]
    assert all(Path(p).is_file() for p in result["output_paths"])

    assert [c[0] for c in driver.calls] == [
        "snapshot_media_ids", "select_source", "configure", "set_prompt",
        "generate", "wait_for_results", "download_original", "download_original",
    ]
    assert driver.calls[1] == ("select_source", source.name, source)
    configure = driver.calls[2][1]
    assert configure == {
        "aspect": "3:2", "model": "Nano Banana 3", "mode": "image",
        "resolution": "1K", "output_count": 2, "thinking": "medium",
    }
    assert driver.calls[3] == ("set_prompt", FIXED_PROMPT)
    assert driver.calls[4] == ("generate", "3:2")
    assert driver.calls[6] == ("download_original", "media-01", "1K", 1)
    assert driver.calls[7] == ("download_original", "media-02", "1K", 2)
    assert source.read_bytes() == original_bytes
    assert not (data_dir / "raw" / "flow_targets" / "_flow_staging").exists()

    raw = data_dir / "raw" / "flow_targets"
    manifest = json.loads((raw / "manifest.json").read_text())
    assert manifest["schema"] == 1 and manifest["kind"] == "dataset"
    assert manifest["model"] == "Nano Banana 3"
    assert manifest["resolution"] == "1K" and manifest["output_count"] == 2
    assert manifest["thinking"] == "medium"
    assert manifest["prompt_sha256"] == PROMPT_SHA256
    assert len(manifest["files"]) == 2
    for file_info in manifest["files"]:
        path = raw / file_info["path"]
        assert file_info["size"] == path.stat().st_size
        assert file_info["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert (file_info["width"], file_info["height"]) == (1536, 1024)
    mapping = manifest["sources"][source.name]
    assert mapping["requested_aspect"] == mapping["matched_aspect"] == "3:2"
    assert mapping["media_ids"] == ["media-01", "media-02"]
    assert [o["path"] for o in mapping["outputs"]] == [
        f"{source.stem}__flow_01.jpg", f"{source.stem}__flow_02.jpg",
    ]
    assert mapping["prompt_sha256"] == PROMPT_SHA256

    info = json.loads((raw / "dataset_info.json").read_text())
    assert info["images"] == 2 and info["resolution"] == "1K"
    assert info["source_dataset"] == flow.DEFAULT_SOURCE_DATASET
    meta = [json.loads(line) for line in (raw / "meta.jsonl").read_text().splitlines()]
    assert len(meta) == 2
    assert {row["flow_source"] for row in meta} == {source.name}
    assert {row["flow_media_id"] for row in meta} == {"media-01", "media-02"}
    assert overview(data_dir, "flow_targets")["images"] == 2
    state = json.loads((raw / "flow_converted.json").read_text())
    assert state["entries"][source.name]["status"] == "success"


def test_successful_source_is_idempotently_skipped(tmp_path):
    data_dir, _source_dir, source = _setup(tmp_path)
    driver = FakeDriver()
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: driver)
    first = conv.convert(source.name, "3:2")
    assert first["ok"]
    calls_after_first = list(driver.calls)
    raw = data_dir / "raw" / "flow_targets"
    before = {p.name: (p.stat().st_mtime_ns, p.read_bytes())
              for p in [raw / f"{source.stem}__flow_01.jpg",
                        raw / f"{source.stem}__flow_02.jpg"]}

    second = conv.convert(source.name, "3:2")

    assert second["ok"] is True
    assert second["status"] == "skipped"
    assert second["skipped"] is True and second["cache_hit"] is True
    assert second["output_paths"] == first["output_paths"]
    assert driver.calls == calls_after_first
    assert {p.name: (p.stat().st_mtime_ns, p.read_bytes())
            for p in [raw / f"{source.stem}__flow_01.jpg",
                      raw / f"{source.stem}__flow_02.jpg"]} == before

    conflict = conv.convert(source.name, "16:9")
    assert conflict["ok"] is False
    assert conflict["error"]["code"] == "output_conflict"
    assert driver.calls == calls_after_first


def test_failure_records_log_screenshot_and_can_retry(tmp_path):
    data_dir, _source_dir, source = _setup(tmp_path)
    driver = FakeDriver(fail_generate_once=True)
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: driver)

    failed = conv.convert(source.name, "3:2")
    assert failed["ok"] is False
    assert failed["status"] == "error"
    assert failed["error"]["code"] == "generation_failed"
    assert Path(failed["log_path"]).is_file()
    assert Path(failed["screenshot_path"]).is_file()
    raw = data_dir / "raw" / "flow_targets"
    state = json.loads((raw / "flow_converted.json").read_text())
    assert state["entries"][source.name]["status"] == "failed"
    assert not list(raw.glob(f"{source.stem}__flow_*.jpg"))

    retried = conv.convert(source.name, "3:2")
    assert retried["ok"] is True and retried["status"] == "success"
    assert len(retried["output_paths"]) == 2
    state = json.loads((raw / "flow_converted.json").read_text())
    assert state["entries"][source.name]["status"] == "success"
    assert not list((raw / "_flow_logs").glob("*.part"))


def test_download_failure_cleans_part_and_retries(tmp_path):
    data_dir, _source_dir, source = _setup(tmp_path)
    driver = FakeDriver(fail_download_index=2)
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: driver)

    failed = conv.convert(source.name, "3:2")
    assert failed["ok"] is False
    assert failed["error"]["code"] == "download_failed"
    raw = data_dir / "raw" / "flow_targets"
    assert not list(raw.rglob("*.part"))
    assert not list(raw.glob(f"{source.stem}__flow_*"))
    failed_state = json.loads((raw / "flow_converted.json").read_text())
    failed_entry = failed_state["entries"][source.name]
    assert failed_entry["stage"] == "generated"
    assert failed_entry["media_ids"] == ["media-01", "media-02"]

    driver.fail_download_index = None
    ok = conv.convert(source.name, "3:2")
    assert ok["ok"] is True and len(ok["outputs"]) == 2
    # The retry resumes from the already-generated media ids and never clicks
    # Generate a second time.
    assert driver.generate_count == 1
    assert ok["media_ids"] == ["media-01", "media-02"]


def test_browser_unavailable_returns_structured_guidance(tmp_path):
    data_dir, _source_dir, source = _setup(tmp_path)
    error = BrowserUnavailableError(
        "未找到已登录的 Flow 标签页", hint="在 Chrome 中打开固定 Flow 项目标签页。"
    )
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: FakeDriver(browser_error=error))
    result = conv.convert(source.name, "3:2")
    assert result["ok"] is False
    assert result["status"] == "error"
    assert result["error"]["code"] == "browser_unavailable"
    assert "Chrome" in result["error"]["hint"]
    assert Path(result["log_path"]).is_file()
    assert result["output_paths"] == []


@pytest.mark.parametrize("bad_dims,needle", [
    ((1600, 900), "比例"),
    ((2496, 1664), "1K"),
])
def test_download_validation_rejects_wrong_aspect_or_non_1k(tmp_path, bad_dims, needle):
    data_dir, _source_dir, source = _setup(tmp_path)
    driver = FakeDriver(bad_dimensions=bad_dims)
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: driver)
    result = conv.convert(source.name, "3:2")
    assert result["ok"] is False
    assert result["error"]["code"] == "output_validation_failed"
    assert needle in result["error"]["message"]
    raw = data_dir / "raw" / "flow_targets"
    assert not list(raw.glob(f"{source.stem}__flow_*"))
    assert not list(raw.rglob("*.part"))


def test_errors_for_unsupported_aspect_missing_source_and_bad_names(tmp_path):
    data_dir, source_dir, _source = _setup(tmp_path)
    factory_calls = []
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: factory_calls.append(1) or FakeDriver())
    bad_aspect = conv.convert("google_07370d19bb947346.jpeg", "2:1")
    assert bad_aspect["ok"] is False
    assert bad_aspect["error"]["code"] == "unsupported_aspect"
    missing = conv.convert("does_not_exist.jpeg", "3:2")
    assert missing["ok"] is False and missing["error"]["code"] == "source_not_found"
    invalid = conv.convert("../google_07370d19bb947346.jpeg", "3:2")
    assert invalid["ok"] is False and invalid["error"]["code"] == "invalid_image_name"
    assert factory_calls == []
    assert not (data_dir / "raw" / "flow_targets").exists()
    assert source_dir.is_dir()


def test_existing_dataset_or_output_is_never_overwritten(tmp_path):
    data_dir, _source_dir, source = _setup(tmp_path)
    driver = FakeDriver()
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: driver)

    foreign = data_dir / "raw" / "flow_foreign"
    foreign.mkdir(parents=True)
    (foreign / "keep.jpg").write_bytes(b"do-not-touch")
    other = FlowConverter(data_dir=data_dir, dataset="flow_foreign",
                          driver_factory=lambda: driver)
    conflict = other.convert(source.name, "3:2")
    assert conflict["ok"] is False and conflict["error"]["code"] == "output_conflict"
    assert (foreign / "keep.jpg").read_bytes() == b"do-not-touch"
    assert driver.calls == []

    managed = data_dir / "raw" / "flow_managed"
    managed.mkdir(parents=True)
    (managed / "flow_converted.json").write_text(json.dumps({
        "schema": 1, "kind": "flow-conversions", "dataset": "flow_managed",
        "source_dataset": flow.DEFAULT_SOURCE_DATASET, "created_at": "",
        "updated_at": "", "entries": {},
    }))
    existing = managed / f"{source.stem}__flow_01.jpg"
    existing.write_bytes(b"existing-output")
    managed_conv = FlowConverter(data_dir=data_dir, dataset="flow_managed",
                                 driver_factory=lambda: driver)
    conflict2 = managed_conv.convert(source.name, "3:2")
    assert conflict2["ok"] is False and conflict2["error"]["code"] == "output_conflict"
    assert existing.read_bytes() == b"existing-output"
    assert driver.calls == []


def test_interrupted_publish_recovers_without_regeneration_and_missing_output_is_not_replaced(tmp_path):
    data_dir, _source_dir, source = _setup(tmp_path)
    raw = data_dir / "raw" / "flow_targets"
    raw.mkdir(parents=True)
    outputs = []
    for idx in (1, 2):
        path = raw / f"{source.stem}__flow_{idx:02d}.jpg"
        _write_image(path, color=(idx * 50, 10, 20))
        payload = path.read_bytes()
        outputs.append({
            "path": path.name, "index": idx, "width": 640, "height": 480,
            "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest(),
            "format": "JPEG", "extension": ".jpg", "media_id": f"media-{idx}",
            "resolution": "1K",
        })
    now = "2026-12-17T00:00:00+00:00"
    (raw / "flow_converted.json").write_text(json.dumps({
        "schema": 1, "kind": "flow-conversions", "dataset": "flow_targets",
        "source_dataset": flow.DEFAULT_SOURCE_DATASET, "project_url": flow.FLOW_PROJECT_URL,
        "created_at": now, "updated_at": now,
        "entries": {source.name: {
            "source": source.name, "source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "status": "running", "stage": "publishing", "requested_aspect": "3:2",
            "matched_aspect": "3:2", "model": "Nano Banana 3", "mode": "image",
            "resolution": "1K", "output_count": 2, "thinking": "medium",
            "prompt_sha256": PROMPT_SHA256, "outputs": outputs,
            "media_ids": ["media-1", "media-2"], "created_at": now, "updated_at": now,
        }},
    }))
    factory_calls = []
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: factory_calls.append(1) or FakeDriver())
    recovered = conv.convert(source.name, "3:2")
    assert recovered["ok"] is True and recovered["recovered"] is True
    assert recovered["status"] == "success"
    assert factory_calls == []
    assert (raw / "manifest.json").is_file()

    (raw / f"{source.stem}__flow_02.jpg").unlink()
    refused = conv.convert(source.name, "3:2")
    assert refused["ok"] is False
    assert refused["error"]["code"] == "output_conflict"
    assert factory_calls == []


def test_concurrency_is_capped_at_two_for_three_tasks(tmp_path):
    data_dir, source_dir, _source = _setup(tmp_path)
    names = [f"google_task_{i}.jpeg" for i in range(3)]
    for i, name in enumerate(names):
        _write_image(source_dir / name, color=(i + 1, 20, 40))
    tracker = ActivityTracker()
    driver = FakeDriver(activity=tracker, generate_delay=0.15)
    conv = FlowConverter(data_dir=data_dir, dataset="flow_batch",
                         driver_factory=lambda: driver)
    items = [{"image": name, "aspect": "3:2"} for name in names]

    results = conv.convert_batch(items, concurrency=2)

    assert len(results) == 3 and all(r["ok"] for r in results)
    assert tracker.max_active == 2
    assert tracker.active == 0
    for result in results:
        assert len(result["output_paths"]) == 2
    assert overview(data_dir, "flow_batch")["images"] == 6
    with pytest.raises(FlowError) as exc:
        conv.convert_batch(items, concurrency=3)
    assert exc.value.code == "invalid_concurrency"
    assert tracker.max_active <= flow.MAX_CONCURRENCY == 2


def test_dry_run_and_cli_do_not_connect_or_write_disk(tmp_path):
    data_dir, source_dir, source = _setup(tmp_path)
    factory_calls = []
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: factory_calls.append(1) or FakeDriver())
    result = conv.convert(source.name, "3:2", dry_run=True)
    assert result["ok"] is True and result["status"] == "dry_run"
    assert result["planned_outputs"] == [
        f"{source.stem}__flow_01.<flow-format-ext>",
        f"{source.stem}__flow_02.<flow-format-ext>",
    ]
    assert factory_calls == []
    assert not (data_dir / "raw" / "flow_targets").exists()

    proc = subprocess.run([
        sys.executable, str(ROOT / "scripts" / "flow_convert.py"),
        "--image", source.name, "--aspect", "3:2", "--dataset", "flow_cli",
        "--data-dir", str(data_dir), "--source-dir", str(source_dir), "--dry-run",
    ], cwd=ROOT, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stderr
    cli = json.loads(proc.stdout)
    assert cli["ok"] is True and cli["status"] == "dry_run"
    assert cli["dataset"] == "flow_cli"
    assert not (data_dir / "raw" / "flow_cli").exists()


def test_upload_fallback_is_recorded_and_cli_batch_needs_per_item_aspect(tmp_path):
    data_dir, source_dir, source = _setup(tmp_path)
    driver = FakeDriver(upload=True)
    conv = FlowConverter(data_dir=data_dir, dataset="flow_targets",
                         driver_factory=lambda: driver)
    result = conv.convert(source.name, "3:2")
    assert result["ok"] is True and result["uploaded"] is True
    manifest = json.loads((data_dir / "raw" / "flow_targets" / "manifest.json").read_text())
    assert manifest["sources"][source.name]["uploaded"] is True

    second = "google_second.jpeg"
    _write_image(source_dir / second, color=(70, 80, 90))
    batch = tmp_path / "jobs.json"
    batch.write_text(json.dumps({"items": [
        {"image": source.name, "aspect": "3:2"},
        {"image": second, "aspect": "16:9"},
    ]}))
    proc = subprocess.run([
        sys.executable, str(ROOT / "scripts" / "flow_convert.py"),
        "--batch", str(batch), "--concurrency", "2", "--dataset", "flow_batch_cli",
        "--data-dir", str(data_dir), "--source-dir", str(source_dir), "--dry-run",
    ], cwd=ROOT, text=True, capture_output=True)
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["ok"] is True and len(payload["results"]) == 2
    assert [r["requested_aspect"] for r in payload["results"]] == ["3:2", "16:9"]

    too_many = subprocess.run([
        sys.executable, str(ROOT / "scripts" / "flow_convert.py"),
        "--batch", str(batch), "--concurrency", "3", "--dataset", "flow_batch_cli",
        "--data-dir", str(data_dir), "--source-dir", str(source_dir), "--dry-run",
    ], cwd=ROOT, text=True, capture_output=True)
    assert too_many.returncode == 2
    assert json.loads(too_many.stderr)["error"]["code"] == "invalid_concurrency"


def test_chrome_driver_reuses_orphan_1k_download_and_ignores_hires(tmp_path):
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    media = FlowMedia(media_id="fa6b115f-1924-4181-b5d7-0959a0978506")
    good = downloads / "Edit_photograph_into_cartoon_fa6b115f.jpg"
    _write_image(good, size=(1248, 832))
    bad = downloads / "Edit_photograph_into_cartoon_fa6b115f_4k.jpg"
    _write_image(bad, size=(2496, 1664), color=(1, 2, 3))
    driver = flow.ChromeAppleScriptDriver(downloads_dir=downloads)
    found = driver._find_reusable_download(media.media_id)
    assert found is not None
    # The 1K orphan is preferred; the >1K-tier file is not reused.
    assert found[0] == good
    staging = tmp_path / "dataset" / "_flow_staging" / "google_test"
    item = driver._stage_download(found[0], media, staging, 2)
    assert not good.exists() and item.path.is_file() and item.path.name.endswith(".part")
    assert (item.width, item.height) == (1248, 832)
    assert good not in list(downloads.iterdir())


def test_mcp_tool_dry_run_and_clear_unsupported_ratio_error(tmp_path):
    from tests.test_mcp import StdioServer

    data_dir, _source_dir, source = _setup(tmp_path)
    server = StdioServer(data_dir, no_studio=True,
                         env={"LDP_FLOW_DATASET": "flow_mcp_targets"})
    try:
        server.connect()
        assert "ldp_flow_convert" in set(server.names())
        ok = server.call_ok("ldp_flow_convert", {
            "image": source.name, "aspect": "3:2", "dry_run": True,
        })
        assert ok["ok"] is True and ok["status"] == "dry_run"
        assert ok["dataset"] == "flow_mcp_targets"
        bad = server.call_ok("ldp_flow_convert", {
            "image": source.name, "aspect": "2:1", "dry_run": True,
        })
        assert bad["ok"] is False
        assert bad["error"]["code"] == "unsupported_aspect"
        assert "2:1" in bad["error"]["message"]
    finally:
        server.close()

