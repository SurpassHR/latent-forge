"""Mask-to-polygon geometry helpers for privacy detection.

Extracted from ``privacy_detection_service.py`` without behavior changes.
"""

from __future__ import annotations

from typing import Any

import numpy as np


def _shoelace(points: list[tuple[int, int]] | list[tuple[float, float]]) -> float:
    area = 0.0
    count = len(points)
    for index in range(count):
        x1, y1 = points[index]
        x2, y2 = points[(index + 1) % count]
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _polygon_area(points: list[list[float]]) -> float:
    if len(points) < 3:
        return 0.0
    area = 0.0
    for index, (x1, y1) in enumerate(points):
        x2, y2 = points[(index + 1) % len(points)]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def _remove_collinear(
    points: list[tuple[float, float]],
) -> list[tuple[float, float]]:
    if len(points) <= 3:
        return list(points)
    out: list[tuple[float, float]] = []
    count = len(points)
    for index in range(count):
        ax, ay = points[index - 1]
        bx, by = points[index]
        cx, cy = points[(index + 1) % count]
        cross = (bx - ax) * (cy - by) - (by - ay) * (cx - bx)
        if abs(cross) > 1e-9:
            out.append((bx, by))
    return out


def _rdp(
    points: list[tuple[float, float]], epsilon: float
) -> list[tuple[float, float]]:
    if len(points) <= 2:
        return list(points)
    stack = [(0, len(points) - 1)]
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    while stack:
        start, end = stack.pop()
        if end <= start + 1:
            continue
        ax, ay = points[start]
        bx, by = points[end]
        dx, dy = bx - ax, by - ay
        length = (dx * dx + dy * dy) ** 0.5
        best_index = -1
        best_distance = -1.0
        for index in range(start + 1, end):
            px, py = points[index]
            if length <= 1e-9:
                distance = ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
            else:
                distance = abs(dy * px - dx * py + bx * ay - by * ax) / length
            if distance > best_distance:
                best_distance = distance
                best_index = index
        if best_distance > epsilon and best_index >= 0:
            keep[best_index] = True
            stack.append((start, best_index))
            stack.append((best_index, end))
    return [point for point, kept in zip(points, keep) if kept]


def _rdp_closed(
    points: list[tuple[float, float]], epsilon: float
) -> list[tuple[float, float]]:
    if len(points) <= 3:
        return list(points)
    x0, y0 = points[0]
    farthest = max(
        range(1, len(points)),
        key=lambda index: (points[index][0] - x0) ** 2 + (points[index][1] - y0) ** 2,
    )
    first = _rdp(points[: farthest + 1], epsilon)
    second = _rdp(points[farthest:] + [points[0]], epsilon)
    merged = first[:-1] + second[:-1]
    return merged if len(merged) >= 3 else list(points)


def mask_to_polygon(mask: Any) -> list[list[float]]:
    """Trace the largest outer contour of a boolean mask into pixel coordinates."""
    array = np.asarray(mask, dtype=bool)
    if array.ndim != 2 or not array.any():
        return []
    padded = np.pad(array, 1, mode="constant", constant_values=False)
    edges: dict[tuple[int, int], list[tuple[int, int]]] = {}

    def add_edge(src: tuple[int, int], dst: tuple[int, int]) -> None:
        edges.setdefault(src, []).append(dst)

    ys, xs = np.nonzero(padded)
    for y, x in zip(ys.tolist(), xs.tolist()):
        if not padded[y - 1, x]:
            add_edge((x, y), (x + 1, y))
        if not padded[y, x + 1]:
            add_edge((x + 1, y), (x + 1, y + 1))
        if not padded[y + 1, x]:
            add_edge((x + 1, y + 1), (x, y + 1))
        if not padded[y, x - 1]:
            add_edge((x, y + 1), (x, y))
    if not edges:
        return []

    def edge_rank(
        previous: tuple[int, int], candidate: tuple[int, int]
    ) -> int:
        right = (-previous[1], previous[0])
        if candidate == right:
            return 0
        if candidate == previous:
            return 1
        if candidate == (-right[0], -right[1]):
            return 2
        return 3

    best: list[tuple[int, int]] = []
    best_area = 0.0
    while edges:
        start = min(edges.keys())
        contour = [start]
        current = start
        previous_dir: tuple[int, int] | None = None
        while True:
            candidates = edges.get(current)
            if not candidates:
                break
            if previous_dir is not None and len(candidates) > 1:
                candidates.sort(
                    key=lambda nxt: edge_rank(
                        previous_dir, (nxt[0] - current[0], nxt[1] - current[1])
                    )
                )
            nxt = candidates.pop(0)
            if not candidates:
                del edges[current]
            contour.append(nxt)
            previous_dir = (nxt[0] - current[0], nxt[1] - current[1])
            current = nxt
            if current == start:
                break
        if len(contour) >= 4:
            area = abs(_shoelace(contour))
            if area > best_area:
                best_area = area
                best = contour
    if len(best) < 4:
        return []
    points = best[:-1] if best[0] == best[-1] else best
    points = [(float(x - 1), float(y - 1)) for x, y in points]
    points = _remove_collinear(points)
    points = _rdp_closed(points, 0.75)
    if len(points) < 3:
        return []
    return [[x, y] for x, y in points]


def _to_numpy(value: Any) -> np.ndarray | None:
    if value is None:
        return None
    if hasattr(value, "detach"):
        value = value.detach()
    if hasattr(value, "cpu"):
        value = value.cpu()
    if hasattr(value, "numpy"):
        value = value.numpy()
    return np.asarray(value)


def _extract_mask_polygons(
    masks: Any, image_size: tuple[int, int]
) -> list[list[tuple[float, float]] | None] | None:
    if masks is None:
        return None
    xy = getattr(masks, "xy", None)
    if xy is not None:
        try:
            entries = list(xy)
        except TypeError:
            entries = []
        if entries:
            polygons: list[list[tuple[float, float]] | None] = []
            for item in entries:
                array = _to_numpy(item)
                if array is None or array.ndim != 2 or array.shape[0] < 3:
                    polygons.append(None)
                else:
                    polygons.append(
                        [(float(point[0]), float(point[1])) for point in array[:, :2]]
                    )
            return polygons
    data = getattr(masks, "data", None)
    if data is None:
        return None
    array = _to_numpy(data)
    if array is None or array.ndim != 3:
        return None
    _count, mask_height, mask_width = array.shape
    scale_x = image_size[0] / max(1, mask_width)
    scale_y = image_size[1] / max(1, mask_height)
    polygons = []
    for mask in array:
        polygon = mask_to_polygon(mask > 0.5)
        if not polygon:
            polygons.append(None)
        else:
            polygons.append([(x * scale_x, y * scale_y) for x, y in polygon])
    return polygons
