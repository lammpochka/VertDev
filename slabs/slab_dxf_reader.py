from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import ezdxf


@dataclass
class SlabContour:
    handle: str
    layer: str
    points: list[tuple[float, float]]
    area: float
    parent_handle: str | None = None
    is_hole: bool = False


def _area(points: list[tuple[float, float]]) -> float:
    return 0.5 * sum(
        points[i][0] * points[(i + 1) % len(points)][1]
        - points[(i + 1) % len(points)][0] * points[i][1]
        for i in range(len(points))
    )


def _clean(points: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []
    for p in points:
        q = (float(p[0]), float(p[1]))
        if not result or abs(q[0] - result[-1][0]) > 1e-8 or abs(q[1] - result[-1][1]) > 1e-8:
            result.append(q)
    if len(result) > 1 and abs(result[0][0] - result[-1][0]) < 1e-8 and abs(result[0][1] - result[-1][1]) < 1e-8:
        result.pop()
    return result


def _normalize_duplicate_points(points: list[tuple[float, float]], tolerance: float = 0.01) -> list[tuple[float, float]]:
    """Локальная копия нормализации из dxf_reader: убирает соседние дубли."""
    normalized: list[tuple[float, float]] = []
    for point in points:
        if normalized and (
            abs(point[0] - normalized[-1][0]) <= tolerance
            and abs(point[1] - normalized[-1][1]) <= tolerance
        ):
            continue
        normalized.append(point)
    if len(normalized) >= 2:
        first, last = normalized[0], normalized[-1]
        if abs(first[0] - last[0]) <= tolerance and abs(first[1] - last[1]) <= tolerance:
            normalized.pop()
    return normalized


def _remove_collinear_points(points: list[tuple[float, float]], tolerance: float = 0.0001) -> list[tuple[float, float]]:
    """Копия алгоритма VertDev: удаляет промежуточные точки на прямых."""
    points = _normalize_duplicate_points(points)
    if len(points) <= 3:
        return points
    cleaned: list[tuple[float, float]] = []
    for index in range(len(points)):
        previous = points[index - 1]
        current = points[index]
        following = points[(index + 1) % len(points)]
        first_x, first_y = current[0] - previous[0], current[1] - previous[1]
        second_x, second_y = following[0] - current[0], following[1] - current[1]
        cross = first_x * second_y - first_y * second_x
        if abs(cross) > tolerance:
            cleaned.append(current)
    # Не допускаем повреждения вырожденных/почти вырожденных контуров.
    return cleaned if len(cleaned) >= 3 else points


def _point_in_polygon(point: tuple[float, float], polygon: list[tuple[float, float]]) -> bool:
    x, y = point
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if (yi > y) != (yj > y):
            cross_x = (xj - xi) * (y - yi) / ((yj - yi) or 1e-30) + xi
            if x < cross_x:
                inside = not inside
        j = i
    return inside


def _interior_probe(points: list[tuple[float, float]]) -> tuple[float, float]:
    """Находит точку чуть внутри полигона, а не использует вершину на границе."""
    signed = _area(points)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    scale = max(max(xs) - min(xs), max(ys) - min(ys), 1.0)
    epsilon = max(scale * 1e-7, 1e-5)
    for i, a in enumerate(points):
        b = points[(i + 1) % len(points)]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = (dx * dx + dy * dy) ** 0.5
        if length <= 1e-12:
            continue
        # Для CCW внутренность слева от ребра, для CW — справа.
        side = 1.0 if signed > 0 else -1.0
        probe = ((a[0] + b[0]) / 2 - side * dy / length * epsilon,
                 (a[1] + b[1]) / 2 + side * dx / length * epsilon)
        if _point_in_polygon(probe, points):
            return probe
    # Резерв для нестандартной геометрии.
    return (sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points))


def read_closed_contours(path: str) -> tuple[ezdxf.document.Drawing, list[SlabContour]]:
    """Читает только замкнутые LWPOLYLINE/POLYLINE из выбранного DXF."""
    doc = ezdxf.readfile(path)
    msp = doc.modelspace()
    contours: list[SlabContour] = []

    for entity in msp:
        kind = entity.dxftype()
        points = None
        closed = False
        if kind == "LWPOLYLINE":
            closed = bool(entity.closed)
            points = [(p[0], p[1]) for p in entity.get_points("xy")]
        elif kind == "POLYLINE" and not entity.is_polygon_mesh and not entity.is_poly_face_mesh:
            closed = bool(entity.is_closed)
            points = [(v.dxf.location.x, v.dxf.location.y) for v in entity.vertices]
        if not closed or points is None:
            continue
        points = _remove_collinear_points(_clean(points))
        if len(points) < 3:
            continue
        signed_area = _area(points)
        if abs(signed_area) <= 1e-10:
            continue
        contours.append(SlabContour(
            handle=entity.dxf.handle,
            layer=entity.dxf.layer,
            points=points,
            area=abs(signed_area),
        ))

    # Контур является отверстием, если он находится внутри другого контура.
    # При нескольких возможных родителях выбирается ближайший по площади.
    by_area = sorted(contours, key=lambda c: c.area)
    for contour in by_area:
        probe = _interior_probe(contour.points)
        containers = [
            other for other in contours
            if other.area > contour.area and _point_in_polygon(probe, other.points)
        ]
        if containers:
            parent = min(containers, key=lambda c: c.area)
            contour.parent_handle = parent.handle
            contour.is_hole = True

    return doc, contours
