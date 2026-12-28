"""Поиск фактических точек у углов плит и вдоль граней."""
from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class CornerMatch:
    contour_handle: str
    vertex_index: int
    point_names: list[str]
    # Ключ 0 = глобальная ось X, ключ 1 = глобальная ось Y.
    branch_values_mm: dict[int, float]
    status: str
    radius_m: float
    measured_xy: dict[int, tuple[float, float]]


@dataclass
class DirectionMatch:
    """Точка направления вне локальных радиусов всех углов."""
    contour_handle: str
    edge_index: int
    point_name: str
    delta_mm: float
    measured_xy: tuple[float, float]
    projected_xy: tuple[float, float]
    normal_xy: tuple[float, float]
    tangent_xy: tuple[float, float]
    distance_m: float


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _point_segment_projection(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    den = dx * dx + dy * dy
    t = 0.0 if den < 1e-20 else max(
        0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / den)
    )
    projected = (a[0] + t * dx, a[1] + t * dy)
    return projected, _dist(p, projected), t


def _point_segment_distance(p, a, b):
    return _point_segment_projection(p, a, b)[1]


def _inside(p, poly):
    x, y = p
    inside = False
    j = len(poly) - 1
    for i, (xi, yi) in enumerate(poly):
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-30) + xi:
            inside = not inside
        j = i
    return inside


def corner_search_radius(points, index, base_radius_m):
    """Ограничивает радиус половиной расстояния до ближайшей вершины."""
    corner = points[index]
    nearest = min(
        (_dist(corner, points[j]) for j in range(len(points)) if j != index),
        default=base_radius_m * 2,
    )
    return min(base_radius_m, nearest / 2.0) if nearest > 0 else base_radius_m


def _edge_frame(a, b, polygon_ccw=True):
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if length <= 1e-12:
        return (0.0, 0.0), (0.0, 0.0)
    tangent = (dx / length, dy / length)
    # Нормаль направлена наружу контура; знак дельты определяется относительно неё.
    normal = (tangent[1], -tangent[0]) if polygon_ccw else (-tangent[1], tangent[0])
    return tangent, normal


def _polygon_is_ccw(points):
    area2 = sum(
        points[j][0] * points[(j + 1) % len(points)][1]
        - points[(j + 1) % len(points)][0] * points[j][1]
        for j in range(len(points))
    )
    return area2 > 0


def _normal_delta(point_xy, projected_xy, normal_xy):
    return (
        (point_xy[0] - projected_xy[0]) * normal_xy[0]
        + (point_xy[1] - projected_xy[1]) * normal_xy[1]
    ) * 1000.0


def match_survey_points(
    contours,
    survey_points,
    buffer_mm=200.0,
    corner_tolerance_mm=35.0,
    direction_search_radius_mm=500.0,
    all_contours=None,
):
    """Сопоставляет угловые точки и точки направления.

    - РПУ (35 мм) и РПН (500 мм) локальны для каждого угла и ограничиваются
      половиной расстояния до ближайшей вершины.
    - Точки в угловом радиусе обрабатываются прежним алгоритмом.
    - Точки между угловым радиусом и РПН назначаются ближайшей из двух соседних граней.
    - Точки внутри общей зоны поиска, но вне РПН всех углов, относятся к ближайшей
      грани контура; отклонение считается по нормали, а виджет привязывается к проекции.
    """
    buffer_m = max(0.0, buffer_mm / 1000.0)
    # РПУ — локальный радиус угловой точки (по умолчанию 35 мм).
    near = max(0.0, corner_tolerance_mm / 1000.0)
    base_corner_r = near
    base_direction_r = max(0.0, direction_search_radius_mm / 1000.0)
    # Общая зона — только полоса заданной ширины вокруг границы контура,
    # одинаковая с внутренней и внешней стороны. РПН не расширяет эту зону.
    in_area = []
    for sp in survey_points:
        p = (sp.x, sp.y)
        if any(
            min(
                _point_segment_distance(p, c.points[j], c.points[(j + 1) % len(c.points)])
                for j in range(len(c.points))
            ) <= buffer_m
            for c in contours
        ):
            in_area.append(sp)

    # Радиусы каждого угла заранее нужны и для сопоставления, и для отсева
    # точек, которые попадут в общий поиск направлений.
    corner_zones = []
    for contour in contours:
        for i, corner in enumerate(contour.points):
            corner_r = corner_search_radius(contour.points, i, base_corner_r)
            direction_r = corner_search_radius(contour.points, i, base_direction_r)
            corner_zones.append((contour, i, corner, corner_r, direction_r))

    matches = {}
    used = set()
    for contour, i, corner, corner_radius, direction_radius in corner_zones:
        pts = contour.points
        n = len(pts)
        candidates = [
            p for p in in_area
            if id(p) not in used and _dist(corner, (p.x, p.y)) <= direction_radius
        ]
        candidates.sort(key=lambda p: _dist(corner, (p.x, p.y)))
        if not candidates:
            continue

        corner_candidates = [
            p for p in candidates if _dist(corner, (p.x, p.y)) <= corner_radius
        ]
        close = [p for p in corner_candidates if _dist(corner, (p.x, p.y)) <= near]
        # Если в РПУ уже есть хотя бы одна точка, этот угол считается
        # обеспеченным угловым измерением: поиск направлений для него не выполняем.
        direction_candidates = [] if close else [
            p for p in candidates
            if corner_radius < _dist(corner, (p.x, p.y)) <= direction_radius
        ]

        values: dict[int, float] = {}
        names: list[str] = []
        measured: dict[int, tuple[float, float]] = {}
        statuses = []

        if close:
            p = close[0]
            used.add(id(p))
            names.append(p.name)
            values.update({0: (p.x - corner[0]) * 1000.0, 1: (p.y - corner[1]) * 1000.0})
            measured.update({0: (p.x, p.y), 1: (p.x, p.y)})
            statuses.append(
                'одна точка у угла — ΔX и ΔY' if len(close) == 1
                else 'несколько точек у угла — выбрана ближайшая; ΔX и ΔY'
            )
        elif corner_candidates:
            if len(corner_candidates) >= 2:
                p1, p2 = corner_candidates[:2]
                direct_cost = abs(p1.x - corner[0]) + abs(p2.y - corner[1])
                swapped_cost = abs(p2.x - corner[0]) + abs(p1.y - corner[1])
                x_point, y_point = (p1, p2) if direct_cost <= swapped_cost else (p2, p1)
                values.update({
                    0: (x_point.x - corner[0]) * 1000.0,
                    1: (y_point.y - corner[1]) * 1000.0,
                })
                measured.update({0: (x_point.x, x_point.y), 1: (y_point.x, y_point.y)})
                names.extend((x_point.name, y_point.name))
                used.update((id(x_point), id(y_point)))
                statuses.append('две точки в радиусе поиска угла — ΔX/ΔY по стоимости перестановок')
            else:
                p = corner_candidates[0]
                dx, dy = p.x - corner[0], p.y - corner[1]
                axis = 0 if abs(dx) >= abs(dy) else 1
                values[axis] = (dx if axis == 0 else dy) * 1000.0
                measured[axis] = (p.x, p.y)
                names.append(p.name)
                used.add(id(p))
                statuses.append(f'одна точка в радиусе поиска угла — доминирующая Δ{"X" if axis == 0 else "Y"}')

        # Направляющие точки обрабатываются независимо от наличия угловой точки:
        # они могут дать вторую составляющую у того же угла.
        if direction_candidates:
            prev, nxt = pts[i - 1], pts[(i + 1) % n]
            edges = ((prev, corner), (corner, nxt))
            ccw = _polygon_is_ccw(pts)
            best_by_branch = {}
            for p in direction_candidates:
                pxy = (p.x, p.y)
                distances = [_point_segment_distance(pxy, a, b) for a, b in edges]
                branch = 0 if distances[0] <= distances[1] else 1
                if branch not in best_by_branch or distances[branch] < best_by_branch[branch][0]:
                    best_by_branch[branch] = (distances[branch], p)

            for branch in (0, 1):
                if branch not in best_by_branch:
                    continue
                _, p = best_by_branch[branch]
                a, b = edges[branch]
                # Оба отрезка заданы в порядке обхода контура.
                tangent, normal = _edge_frame(a, b, ccw)
                projected, _, _ = _point_segment_projection((p.x, p.y), a, b)
                delta = _normal_delta((p.x, p.y), projected, normal)
                # Сохраняем существующую X/Y-модель виджетов: выбираем доминирующую
                # глобальную компоненту нормали, но величина — истинное расстояние по нормали.
                axis = 0 if abs(normal[0]) >= abs(normal[1]) else 1
                # Направляющая точка даёт более локальное измерение конкретной грани,
                # поэтому её составляющая имеет приоритет над одноимённой компонентой
                # общей угловой точки; вторая компонента угловой точки сохраняется.
                # Для осевых граней переводим нормальную дельту в глобальный знак X/Y.
                values[axis] = delta * (1.0 if normal[axis] >= 0 else -1.0)
                measured[axis] = (p.x, p.y)
                names.append(p.name)
                used.add(id(p))
            if best_by_branch:
                statuses.append('точки направления в РПН — ближайшие соседние грани')

        if values:
            matches[(contour.handle, i)] = CornerMatch(
                contour.handle, i, names, values,
                '; '.join(statuses), direction_radius, measured,
            )

    # Общие направления: точки в зоне контура, которые не попали ни в один
    # адаптивный РПН. Для каждой точки выбирается ближайший отрезок всех контуров.
    free_directions = []
    for sp in in_area:
        if id(sp) in used:
            continue
        pxy = (sp.x, sp.y)
        inside_any_direction_zone = any(
            _dist((zone_corner[0], zone_corner[1]), pxy) <= zone_radius
            for _, _, zone_corner, _, zone_radius in corner_zones
        )
        if inside_any_direction_zone:
            continue

        best = None
        for contour in contours:
            pts = contour.points
            ccw = _polygon_is_ccw(pts)
            for edge_index, a in enumerate(pts):
                b = pts[(edge_index + 1) % len(pts)]
                projected, distance, _ = _point_segment_projection(pxy, a, b)
                if best is None or distance < best[0]:
                    tangent, normal = _edge_frame(a, b, ccw)
                    # Для внешней границы плиты нужна нормаль наружу контура.
                    # Для отверстия — наоборот, в полость отверстия (вне материала плиты).
                    if getattr(contour, "is_hole", False):
                        normal = (-normal[0], -normal[1])
                    best = (distance, contour, edge_index, projected, tangent, normal)
        if best is None:
            continue
        distance, contour, edge_index, projected, tangent, normal = best
        delta = _normal_delta(pxy, projected, normal)
        free_directions.append(DirectionMatch(
            contour.handle, edge_index, sp.name, delta, pxy, projected,
            normal, tangent, distance,
        ))
        used.add(id(sp))

    # Высотные точки: внутри основной плиты, но вне общей полосы поиска
    # и вне всех локальных РПУ/РПН. Отверстия исключаются как пустоты.
    height_points = []
    height_contour_source = all_contours if all_contours is not None else contours
    slab_contour = max(height_contour_source, key=lambda c: c.area) if height_contour_source else None
    hole_contours = [
        c for c in height_contour_source
        if c is not slab_contour and getattr(c, "is_hole", False)
    ]
    for sp in survey_points:
        pxy = (sp.x, sp.y)
        if slab_contour is None or not _inside(pxy, slab_contour.points):
            continue
        if any(_inside(pxy, hole.points) for hole in hole_contours):
            continue
        if any(sp is candidate for candidate in in_area):
            continue
        in_local_zone = any(
            _dist((zone_corner[0], zone_corner[1]), pxy) <= max(corner_radius, direction_radius)
            for _, _, zone_corner, corner_radius, direction_radius in corner_zones
        )
        if in_local_zone:
            continue
        height_points.append(sp)

    return in_area, matches, free_directions, height_points
