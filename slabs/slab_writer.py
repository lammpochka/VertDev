from __future__ import annotations

import math
import random
from dataclasses import dataclass
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

from slabs.slab_dxf_reader import SlabContour
import config.config as app_config
from slabs.slab_point_matcher import match_survey_points, corner_search_radius, CornerMatch


@dataclass
class WidgetBox:
    xmin: float
    ymin: float
    xmax: float
    ymax: float

    def intersects(self, other: "WidgetBox", gap: float) -> bool:
        return not (
            self.xmax + gap <= other.xmin or other.xmax + gap <= self.xmin
            or self.ymax + gap <= other.ymin or other.ymax + gap <= self.ymin
        )


def _unit(vx: float, vy: float) -> tuple[float, float]:
    length = math.hypot(vx, vy)
    if length < 1e-12:
        return 0.0, 0.0
    return vx / length, vy / length


def _edge_continuation_directions(
    points: list[tuple[float, float]], index: int
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Два направления продолжения соседних рёбер за вершиной."""
    prev = points[index - 1]
    cur = points[index]
    nxt = points[(index + 1) % len(points)]
    incoming = _unit(cur[0] - prev[0], cur[1] - prev[1])
    outgoing = _unit(cur[0] - nxt[0], cur[1] - nxt[1])
    return incoming, outgoing


def _add_layer(doc, name: str, color: int, lineweight: int = 18) -> None:
    if name not in doc.layers:
        doc.layers.new(name, dxfattribs={"color": color, "lineweight": lineweight})


def _draw_pylon_style_arrow(
    msp,
    start: tuple[float, float],
    end: tuple[float, float],
    layer: str,
    text_h: float,
) -> None:
    """Контурная стрелка по той же геометрической схеме, что и в пилонах."""
    dx, dy = _unit(end[0] - start[0], end[1] - start[1])
    px, py = -dy, dx
    arrow_size = text_h * 0.50
    body_half_width = text_h * 0.05
    head_half_width = arrow_size * 0.42
    back_offset = arrow_size * 0.30

    base_x = end[0] - dx * arrow_size * 2.2
    base_y = end[1] - dy * arrow_size * 2.2
    corner_x = base_x - dx * back_offset
    corner_y = base_y - dy * back_offset

    tail_left = (start[0] + px * body_half_width, start[1] + py * body_half_width)
    tail_right = (start[0] - px * body_half_width, start[1] - py * body_half_width)
    neck_left = (base_x + px * body_half_width, base_y + py * body_half_width)
    neck_right = (base_x - px * body_half_width, base_y - py * body_half_width)
    head_left = (corner_x + px * head_half_width, corner_y + py * head_half_width)
    head_right = (corner_x - px * head_half_width, corner_y - py * head_half_width)

    msp.add_lwpolyline(
        [tail_left, neck_left, head_left, end, head_right, neck_right, tail_right],
        close=True,
        dxfattribs={"layer": layer, "color": 256},
    )


def _draw_value(
    msp,
    value: int,
    start: tuple[float, float],
    direction: tuple[float, float],
    text_h: float,
    arrow_len: float,
    arrow_layer: str,
    text_layer: str,
    start_offset: float | None = None,
    normal_direction: tuple[float, float] | None = None,
    normal_offset: float = 0.0,
    arrow_direction: tuple[float, float] | None = None,
    arrow_axis_direction: tuple[float, float] | None = None,
) -> WidgetBox:
    # start_offset — смещение вдоль грани от угла; normal_offset — поперёк грани.
    offset = text_h * 1.05 if start_offset is None else start_offset
    sx = start[0] + direction[0] * offset
    sy = start[1] + direction[1] * offset
    if normal_direction is not None and normal_offset:
        sx += normal_direction[0] * normal_offset
        sy += normal_direction[1] * normal_offset
    # Геометрия виджета привязана к исходному направлению грани.
    # Знак отклонения меняет только направление стрелки: поворот на 180°
    # вокруг неизменного центра. Положение цифры также не зависит от знака.
    placement_dx, placement_dy = _unit(*direction)
    axis_dx, axis_dy = _unit(*(arrow_axis_direction or arrow_direction or direction))
    actual_dx, actual_dy = _unit(*(arrow_direction or (axis_dx, axis_dy)))
    center_x = sx + placement_dx * arrow_len * 0.5
    center_y = sy + placement_dy * arrow_len * 0.5
    if actual_dx * axis_dx + actual_dy * axis_dy >= 0:
        arrow_start = (center_x - axis_dx * arrow_len * 0.5, center_y - axis_dy * arrow_len * 0.5)
        arrow_end = (center_x + axis_dx * arrow_len * 0.5, center_y + axis_dy * arrow_len * 0.5)
    else:
        arrow_start = (center_x + axis_dx * arrow_len * 0.5, center_y + axis_dy * arrow_len * 0.5)
        arrow_end = (center_x - axis_dx * arrow_len * 0.5, center_y - axis_dy * arrow_len * 0.5)
    _draw_pylon_style_arrow(msp, arrow_start, arrow_end, arrow_layer, text_h)
    ex, ey = arrow_end

    # Цифра остаётся на прежней стороне виджета, независимо от разворота стрелки.
    arrow_dx, arrow_dy = placement_dx, placement_dy
    text_distance = arrow_len + text_h * 0.70
    tx = sx + arrow_dx * text_distance
    ty = sy + arrow_dy * text_distance
    if abs(arrow_dx) >= abs(arrow_dy):
        rotation = 0.0
    else:
        rotation = 90.0

    # Используем тот же текстовый стиль, что и основная подсистема пилонов.
    text_style = getattr(app_config, "TEXT_STYLE", "СПДС")
    if text_style not in msp.doc.styles:
        text_style = "Standard"
    text = msp.add_text(
        str(value),
        dxfattribs={
            "height": text_h,
            "rotation": rotation,
            "layer": text_layer,
            "style": text_style,
        },
    )
    text.set_placement((tx, ty), align=TextEntityAlignment.MIDDLE_CENTER)

    # Приближённая рамка виджета для простого контроля пересечений.
    text_w = text_h * 0.75
    half_h = text_h * 0.60
    x2 = tx + arrow_dx * text_w
    y2 = ty + arrow_dy * text_w
    return WidgetBox(
        min(sx, ex, tx, x2) - half_h,
        min(sy, ey, ty, y2) - half_h,
        max(sx, ex, tx, x2) + half_h,
        max(sy, ey, ty, y2) + half_h,
    )


def _branch_normal_for_writer(points, index: int, branch: int):
    """Единичная нормаль к соответствующей соседней грани (ветвь 0=prev, 1=next)."""
    neighbor = points[index - 1] if branch == 0 else points[(index + 1) % len(points)]
    dx, dy = neighbor[0] - points[index][0], neighbor[1] - points[index][1]
    length = math.hypot(dx, dy)
    if length <= 1e-12:
        return (0.0, 0.0)
    return (-dy / length, dx / length)


def create_slab_dxf(
    doc,
    contours: list[SlabContour],
    output_path: str,
    seed: int | None = None,
    large_hole_area_m2: float = 3.0,
    hole_arrow_corner_offset_mm: float = 220.0,
    hole_arrow_normal_offset_mm: float = 120.0,
    survey_points=None,
    search_buffer_mm: float = 200.0,
    corner_tolerance_mm: float = 35.0,
    direction_search_radius_mm: float = 500.0,
    project_top_elevation_m: float = 0.0,
    tolerance_generation_enabled: bool = False,
    height_limit_mm: float = 5.0,
    height_min_limit_mm: float | None = None,
    height_max_limit_mm: float | None = None,
    deviation_limit_mm: float = 5.0,
    random_deviation_min_mm: float = -5.0,
    random_deviation_max_mm: float = 5.0,
) -> dict:
    """Формирует отклонения по контурам, фактическим точкам и высотным отметкам.

    Площадь DXF считается в квадратных метрах (координаты чертежа — м).
    Для внутренних отверстий стрелки направляются внутрь отверстия:
    с независимым отступом вдоль грани от угла и поперёк грани.
    """
    msp = doc.modelspace()
    arrow_layer = "SLAB_ARROWS"
    text_layer = "SLAB_VALUES"
    survey_layer = "SLAB_SURVEY_POINTS"
    survey_label_layer = "SLAB_SURVEY_POINT_NAMES"
    search_zone_layer = "SLAB_SEARCH_ZONES"
    height_value_layer = "SLAB_HEIGHT_VALUES"
    _add_layer(doc, arrow_layer, 1, 18)
    _add_layer(doc, text_layer, 3, 18)
    _add_layer(doc, survey_layer, 5, 25)
    _add_layer(doc, survey_label_layer, 5, 13)
    _add_layer(doc, search_zone_layer, 4, 13)
    _add_layer(doc, height_value_layer, 6, 18)

    if not contours:
        raise ValueError("В DXF не найдены замкнутые полилинии с площадью больше нуля.")

    all_x = [p[0] for c in contours for p in c.points]
    all_y = [p[1] for c in contours for p in c.points]
    span = max(max(all_x) - min(all_x), max(all_y) - min(all_y), 1e-6)
    text_h = max(span * 0.006, 0.01)
    arrow_len = text_h * 2.25

    # Классификация до поиска: малые отверстия полностью исключаем из поиска.
    large_holes = 0
    area_limit_m2 = large_hole_area_m2
    slab_contour = max(contours, key=lambda c: c.area)
    classifications = {}
    for contour in contours:
        if contour.handle == slab_contour.handle:
            classifications[contour.handle] = "ПЛИТА (максимальная площадь)"
        elif contour.area < slab_contour.area and contour.area > area_limit_m2:
            classifications[contour.handle] = "ОТВЕРСТИЕ (меньше плиты, больше порога)"
        elif contour.is_hole:
            classifications[contour.handle] = "МАЛОЕ ОТВЕРСТИЕ (пропущено: ниже порога)"
        else:
            classifications[contour.handle] = "МАЛЫЙ КОНТУР (ниже порога)"

    skipped_small_holes = sum(1 for c in contours if c.is_hole and c.area <= area_limit_m2)
    searchable_contours = [c for c in contours if not (c.is_hole and c.area <= area_limit_m2)]
    occupied: list[WidgetBox] = []
    generated = 0
    found_points, corner_matches, free_directions, height_points = match_survey_points(
        searchable_contours, survey_points or [], search_buffer_mm,
        corner_tolerance_mm, direction_search_radius_mm, all_contours=contours
    )

    # Режим допуска: сначала заполняем отсутствующие углы случайными значениями,
    # затем ограничиваем все полученные/измеренные отклонения заданным пределом.
    if tolerance_generation_enabled:
        rng = random.Random(seed)
        low = float(random_deviation_min_mm)
        high = float(random_deviation_max_mm)
        if low > high:
            low, high = high, low
        for contour in searchable_contours:
            if contour.is_hole and contour.area <= area_limit_m2:
                continue
            for vertex_index, vertex in enumerate(contour.points):
                key = (contour.handle, vertex_index)
                if key in corner_matches and corner_matches[key].branch_values_mm:
                    continue  # Углы с фактическими измерениями не генерируем.
                values = {}
                for axis in (0, 1):
                    values[axis] = rng.uniform(low, high)
                corner_matches[key] = CornerMatch(
                    contour.handle, vertex_index, [], values,
                    "сгенерировано для допуска: фактических значений нет",
                    0.0, {},
                )

        limit = abs(float(deviation_limit_mm))
        for match in corner_matches.values():
            match.branch_values_mm = {
                axis: max(-limit, min(limit, value))
                for axis, value in match.branch_values_mm.items()
            }
        free_directions = [
            type(d)(d.contour_handle, d.edge_index, d.point_name,
                    max(-limit, min(limit, d.delta_mm)), d.measured_xy,
                    d.projected_xy, d.normal_xy, d.tangent_xy, d.distance_m)
            for d in free_directions
        ]
        # Границы высотных отклонений задаются независимо: нижняя и верхняя.
        height_min_limit = float(height_min_limit_mm) if height_min_limit_mm is not None else -abs(float(height_limit_mm))
        height_max_limit = float(height_max_limit_mm) if height_max_limit_mm is not None else abs(float(height_limit_mm))

    # Все фактические точки выводим в DXF обычными POINT. Для сопоставления
    # используются только точки, прошедшие общий буфер поиска.
    for sp in (survey_points or []):
        msp.add_point((sp.x, sp.y, sp.z), dxfattribs={"layer": survey_layer})
        msp.add_text(sp.name, dxfattribs={"height": max(text_h * 0.65, 0.005), "layer": survey_label_layer, "style": getattr(app_config, "TEXT_STYLE", "Standard") if getattr(app_config, "TEXT_STYLE", "Standard") in msp.doc.styles else "Standard"}).set_placement((sp.x, sp.y))

    # Диагностическая полоса поиска только вокруг обрабатываемых контуров.
    # Её ширина строго равна общему буферу; РПН строится отдельно у углов.
    buffer_m = search_buffer_mm / 1000.0
    for contour in searchable_contours:
        poly = contour.points
        for j, a in enumerate(poly):
            b = poly[(j + 1) % len(poly)]
            dx, dy = b[0]-a[0], b[1]-a[1]
            length = math.hypot(dx, dy)
            if length <= 1e-12:
                continue
            nx, ny = -dy/length, dx/length
            for side in (-1.0, 1.0):
                ox, oy = nx*buffer_m*side, ny*buffer_m*side
                msp.add_line((a[0]+ox,a[1]+oy), (b[0]+ox,b[1]+oy), dxfattribs={"layer": search_zone_layer, "color": 4})
        for x, y in poly:
            if buffer_m > 0:
                msp.add_circle((x,y), buffer_m, dxfattribs={"layer": search_zone_layer, "color": 4})

    # Локальные зоны поиска не создаём для малых отверстий.
    for contour in searchable_contours:
        for idx, (x, y) in enumerate(contour.points):
            radius = corner_search_radius(contour.points, idx, corner_tolerance_mm / 1000.0)
            if radius > 0:
                msp.add_circle((x,y), radius, dxfattribs={"layer": search_zone_layer, "color": 6})
            direction_radius = corner_search_radius(
                contour.points, idx, direction_search_radius_mm / 1000.0
            )
            if direction_radius > radius:
                msp.add_circle((x, y), direction_radius, dxfattribs={"layer": search_zone_layer, "color": 2})

    skipped_small_holes = 0
    for contour in contours:
        # Маленькие отверстия пока полностью пропускаем: ни стрелок, ни цифр.
        if contour.is_hole and contour.area <= area_limit_m2:
            skipped_small_holes += 1
            continue
        pts = contour.points
        use_inside_hole_placement = classifications[contour.handle].startswith("ОТВЕРСТИЕ")
        if use_inside_hole_placement:
            large_holes += 1
        for i, point in enumerate(pts):
            # По умолчанию стрелки продолжают рёбра наружу.
            # У крупных отверстий разворачиваем оба направления внутрь контура.
            directions = _edge_continuation_directions(pts, i)
            if use_inside_hole_placement:
                # Для каждой соседней грани: направление вдоль грани внутрь контура,
                # плюс нормаль внутрь отверстия. Знак нормали зависит от обхода полигона.
                signed_area2 = sum(
                    pts[j][0] * pts[(j + 1) % len(pts)][1]
                    - pts[(j + 1) % len(pts)][0] * pts[j][1]
                    for j in range(len(pts))
                )
                ccw = signed_area2 > 0
                prev_dir, next_dir = directions
                directions = ((-prev_dir[0], -prev_dir[1]), (-next_dir[0], -next_dir[1]))
                inward_normals = []
                for branch, direction in enumerate(directions):
                    dx, dy = direction
                    # Направление к предыдущей вершине идёт против обхода,
                    # к следующей — по обходу.
                    if branch == 0:
                        normal = (dy, -dx) if ccw else (-dy, dx)
                    else:
                        normal = (-dy, dx) if ccw else (dy, -dx)
                    inward_normals.append(normal)
            else:
                inward_normals = [None, None]
            match = corner_matches.get((contour.handle, i))
            if match is None:
                continue
            # X-виджет размещается на горизонтальной соседней грани,
            # Y-виджет — на вертикальной. Направление задаёт знак глобальной ΔX/ΔY.
            branch_for_axis = {}
            for branch, edge_dir in enumerate(directions):
                ex, ey = edge_dir
                branch_for_axis[0 if abs(ex) >= abs(ey) else 1] = branch
            for axis_index in (0, 1):
                if axis_index not in branch_for_axis or axis_index not in match.branch_values_mm:
                    continue
                branch = branch_for_axis[axis_index]
                direction = directions[branch]
                normal = inward_normals[branch]
                signed_value = match.branch_values_mm[axis_index]
                value = abs(int(round(signed_value)))
                placement_axis = (1.0, 0.0) if axis_index == 0 else (0.0, 1.0)
                if value == 0:
                    # Нулевое отклонение тоже показываем. Стрелку направляем
                    # наружу от угла вдоль выбранной соседней грани.
                    outward_sign = 1.0 if direction[axis_index] >= 0 else -1.0
                    deviation_direction = (placement_axis[0] * outward_sign,
                                           placement_axis[1] * outward_sign)
                else:
                    sign = 1.0 if signed_value > 0 else -1.0
                    deviation_direction = (placement_axis[0] * sign, placement_axis[1] * sign)
                along_offset = hole_arrow_corner_offset_mm / 1000.0
                across_offset = hole_arrow_normal_offset_mm / 1000.0
                box = _draw_value(
                    msp, value, point, direction, text_h, arrow_len,
                    arrow_layer, text_layer,
                    start_offset=along_offset if use_inside_hole_placement else None,
                    normal_direction=normal,
                    normal_offset=across_offset if use_inside_hole_placement else 0.0,
                    arrow_direction=deviation_direction,
                    arrow_axis_direction=placement_axis,
                )
                occupied.append(box)
                generated += 1

    # Точки направления вне всех локальных РПН привязываются к ближайшей грани.
    # Стрелка располагается точно в проекции точки на грань и направлена по нормали.
    for direction_match in free_directions:
        signed_value = direction_match.delta_mm
        value = abs(int(round(signed_value)))
        tangent = direction_match.tangent_xy
        normal = direction_match.normal_xy
        projected = direction_match.projected_xy
        # Свободное направление оформляется как обычный виджет у грани:
        # от проекции отступаем наружу по нормали, затем стрелка и цифра.
        # Знак отклонения разворачивает только стрелку, но не переносит виджет.
        sign = 1.0 if signed_value >= 0 else -1.0
        arrow_direction = (normal[0] * sign, normal[1] * sign)
        box = _draw_value(
            msp, value, projected, normal, text_h, arrow_len,
            arrow_layer, text_layer,
            arrow_direction=arrow_direction,
            arrow_axis_direction=normal,
        )
        occupied.append(box)
        generated += 1

    # Высотные точки: показываем превышение/понижение относительно проектной
    # отметки верха плиты непосредственно в координате фактической точки.
    height_text_style = getattr(app_config, "TEXT_STYLE", "СПДС")
    if height_text_style not in msp.doc.styles:
        height_text_style = "Standard"
    for sp in height_points:
        delta_mm = (sp.z - project_top_elevation_m) * 1000.0
        if tolerance_generation_enabled:
            delta_mm = max(height_min_limit, min(height_max_limit, delta_mm))
        rounded_delta = int(round(delta_mm))
        label = f"{rounded_delta:+d}" if rounded_delta != 0 else "0"
        msp.add_text(
            label,
            dxfattribs={
                "height": text_h,
                "layer": height_value_layer,
                "style": height_text_style,
            },
        ).set_placement((sp.x, sp.y), align=TextEntityAlignment.MIDDLE_CENTER)

    doc.saveas(str(Path(output_path)))
    return {
        "contours": len(contours),
        "vertices": sum(len(c.points) for c in contours),
        "widgets": generated,
        "survey_points_in_buffer": len(found_points),
        "search_buffer_mm": search_buffer_mm,
        "corner_zones": sum(len(c.points) for c in searchable_contours),
        "matched_corners": len(corner_matches),
        "free_direction_count": len(free_directions),
        "height_point_count": len(height_points),
        "project_top_elevation_m": project_top_elevation_m,
        "tolerance_generation_enabled": tolerance_generation_enabled,
        "height_min_limit_mm": (height_min_limit_mm if height_min_limit_mm is not None else -abs(height_limit_mm)),
        "height_max_limit_mm": (height_max_limit_mm if height_max_limit_mm is not None else abs(height_limit_mm)),
        "deviation_limit_mm": deviation_limit_mm,
        "random_deviation_min_mm": random_deviation_min_mm,
        "random_deviation_max_mm": random_deviation_max_mm,
        "height_points": [
            {
                "point": p.name,
                "delta_mm": (
                    max(
                        height_min_limit_mm if height_min_limit_mm is not None else -abs(height_limit_mm),
                        min(height_max_limit_mm if height_max_limit_mm is not None else abs(height_limit_mm),
                            (p.z - project_top_elevation_m) * 1000.0),
                    )
                    if tolerance_generation_enabled
                    else (p.z - project_top_elevation_m) * 1000.0
                ),
            }
            for p in height_points
        ],
        "free_directions": [
            {
                "handle": d.contour_handle, "edge": d.edge_index + 1,
                "point": d.point_name, "delta_mm": d.delta_mm,
                "distance_mm": d.distance_m * 1000.0,
                "projected_xy": d.projected_xy,
            }
            for d in free_directions
        ],
        "corner_matches": [
            {"handle": m.contour_handle, "vertex": m.vertex_index + 1, "points": m.point_names, "status": m.status, "radius_mm": m.radius_m * 1000.0, "values": m.branch_values_mm}
            for m in corner_matches.values()
        ],
        "holes": sum(1 for c in contours if c.is_hole),
        "large_holes": large_holes,
        "skipped_small_holes": skipped_small_holes,
        "text_height": text_h,
        "slab_handle": slab_contour.handle,
        "area_limit_m2": large_hole_area_m2,
        "search_buffer_mm": search_buffer_mm,
        "corner_tolerance_mm": corner_tolerance_mm,
        "direction_search_radius_mm": direction_search_radius_mm,
        "hole_arrow_corner_offset_mm": hole_arrow_corner_offset_mm,
        "hole_arrow_normal_offset_mm": hole_arrow_normal_offset_mm,
        "classifications": [
            {
                "handle": c.handle,
                "layer": c.layer,
                "area_m2": c.area,
                "vertices": len(c.points),
                "classification": classifications[c.handle],
            }
            for c in sorted(contours, key=lambda item: item.area, reverse=True)
        ],
    }
