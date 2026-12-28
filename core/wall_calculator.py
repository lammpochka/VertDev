from dataclasses import dataclass, field
import random

from core.calculator import PointDeviation, _adjust_long_side_pair, _limit_deviation_value
from core.wall_matcher import WallSegmentMatch
from core.wall_segment import WallSegment
from readers.survey_reader import SurveyPoint
import config.config as app_config


@dataclass
class WallPairDeviation:
    upper: PointDeviation | None
    lower: PointDeviation | None
    pair_axis_position: float


@dataclass
class WallSegmentDeviations:
    match: WallSegmentMatch
    pairs: list[WallPairDeviation] = field(default_factory=list)


@dataclass
class WallPointPair:
    upper_point: SurveyPoint | None
    lower_point: SurveyPoint | None
    pair_axis_position: float


@dataclass
class WallSegmentPairs:
    match: WallSegmentMatch
    pairs: list[WallPointPair] = field(default_factory=list)


def point_axis_position(segment: WallSegment, point: SurveyPoint) -> float:
    """Координата точки вдоль сегмента: X для горизонтального, Y для вертикального."""
    return point.x if segment.orientation == "X" else point.y


def _segment_parameter(segment: WallSegment, point: SurveyPoint) -> float:
    """Положение точки вдоль направленного от start к end сегмента, в долях длины."""
    dx = segment.end_x - segment.start_x
    dy = segment.end_y - segment.start_y
    denom = dx * dx + dy * dy
    if denom <= 1e-12:
        return 0.0
    return ((point.x - segment.start_x) * dx + (point.y - segment.start_y) * dy) / denom


def _side_index(segment: WallSegment, deviation: PointDeviation) -> int:
    """Относит точку к первой или второй половине грани."""
    return 0 if _segment_parameter(segment, deviation.point) < 0.5 else 1


def _widget_axis_centers(segment: WallSegment) -> tuple[float, float]:
    """Центры двух В/Н-виджетов у концов грани; offset задаётся в настройках в мм."""
    length = max(float(segment.length), 0.0)
    requested = max(0.0, float(getattr(app_config, "WALL_DEVIATION_END_OFFSET_M", 0.3)))
    offset = min(requested, max(0.0, length / 2.0 - float(app_config.PAIR_SPACING) / 2.0))
    dx = segment.end_x - segment.start_x
    dy = segment.end_y - segment.start_y
    if length <= 1e-9:
        return (segment.start_x if segment.orientation == "X" else segment.start_y,) * 2
    ux, uy = dx / length, dy / length
    if segment.orientation == "X":
        return segment.start_x + ux * offset, segment.end_x - ux * offset
    return segment.start_y + uy * offset, segment.end_y - uy * offset


def create_pair(segment: WallSegment, upper_point: SurveyPoint | None, lower_point: SurveyPoint | None) -> WallPointPair:
    positions = [point_axis_position(segment, p) for p in (upper_point, lower_point) if p is not None]
    center = sum(positions) / len(positions) if positions else point_axis_position(segment, SurveyPoint("", segment.center_x, segment.center_y, 0.0))
    return WallPointPair(upper_point, lower_point, center)


def pair_level_points(match: WallSegmentMatch) -> WallSegmentPairs:
    """Формирует пары В/Н по близости вдоль сегмента; каждая нижняя точка используется один раз."""
    segment = match.segment
    upper_points = sorted(match.upper_points, key=lambda p: point_axis_position(segment, p))
    lower_points = sorted(match.lower_points, key=lambda p: point_axis_position(segment, p))
    unused_lower = list(lower_points)
    pairs: list[WallPointPair] = []
    for upper_point in upper_points:
        if not unused_lower:
            pairs.append(create_pair(segment, upper_point, None))
            continue
        upos = point_axis_position(segment, upper_point)
        nearest = min(unused_lower, key=lambda p: abs(point_axis_position(segment, p) - upos))
        unused_lower.remove(nearest)
        pairs.append(create_pair(segment, upper_point, nearest))
    for lower_point in unused_lower:
        pairs.append(create_pair(segment, None, lower_point))
    pairs.sort(key=lambda pair: pair.pair_axis_position)
    return WallSegmentPairs(match, pairs)


def build_wall_pairs(matches: list[WallSegmentMatch]) -> list[WallSegmentPairs]:
    # Сохраняем и сегменты без измеренных точек: при включённом допуске
    # для них тоже должны появиться два сгенерированных В/Н-виджета.
    return [pair_level_points(match) for match in matches]


def wall_point_deviation(segment: WallSegment, point: SurveyPoint, level: str) -> PointDeviation:
    """Считает отклонение точки перпендикулярно проектному сегменту стены."""
    if segment.orientation == "X":
        delta = point.y - segment.start_y
        sign = 1 if delta > 0 else -1 if delta < 0 else 0
        return PointDeviation(point=point, value_mm=round(abs(delta) * 1000), dx=0, dy=sign, level=level, surface="wall")
    delta = point.x - segment.start_x
    sign = 1 if delta > 0 else -1 if delta < 0 else 0
    return PointDeviation(point=point, value_mm=round(abs(delta) * 1000), dx=sign, dy=0, level=level, surface="wall")


def calculate_wall_deviations(segment_pairs: list[WallSegmentPairs]) -> list[WallSegmentDeviations]:
    results: list[WallSegmentDeviations] = []
    for segment_result in segment_pairs:
        segment = segment_result.match.segment
        pairs = []
        for pair in segment_result.pairs:
            upper = wall_point_deviation(segment, pair.upper_point, "В") if pair.upper_point is not None else None
            lower = wall_point_deviation(segment, pair.lower_point, "Н") if pair.lower_point is not None else None
            pairs.append(WallPairDeviation(upper, lower, pair.pair_axis_position))
        results.append(WallSegmentDeviations(segment_result.match, pairs))
    return results


def _outward_normal(contour, segment: WallSegment) -> tuple[int, int]:
    points = contour.points
    area = sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1] for i in range(len(points))) / 2.0
    dx, dy = segment.end_x - segment.start_x, segment.end_y - segment.start_y
    nx, ny = ((dy, -dx) if area > 0 else (-dy, dx))
    if abs(nx) >= abs(ny):
        return (1 if nx > 0 else -1), 0
    return 0, (1 if ny > 0 else -1)


def _signed_outward(deviation: PointDeviation, normal: tuple[int, int]) -> int:
    return int(deviation.value_mm) * (deviation.dx * normal[0] + deviation.dy * normal[1])


def _make_generated_wall_deviation(segment, normal, level, slot, signed_value) -> PointDeviation:
    centers = _widget_axis_centers(segment)
    axis_center = centers[slot]
    if segment.orientation == "X":
        x, y = axis_center, segment.start_y
    else:
        x, y = segment.start_x, axis_center
    x += normal[0] * signed_value / 1000.0
    y += normal[1] * signed_value / 1000.0
    point = SurveyPoint(name="GEN_WALL", x=x, y=y, z=0.0)
    direction = 1 if signed_value >= 0 else -1
    return PointDeviation(point=point, value_mm=abs(int(signed_value)), dx=normal[0] * direction, dy=normal[1] * direction, level=level, surface="wall")


def limit_wall_deviations(results: list[WallSegmentDeviations], limit_mm: int, generate_missing: bool = True) -> None:
    """Ставит два В/Н-виджета у концов каждой грани и применяет алгоритм допуска длинной стороны.

    В режиме допуска недостающие значения заполняются, каждое ограничивается лимитом,
    а значения на двух концах одной грани влияют друг на друга.
    """
    limit_mm = max(1, int(limit_mm))
    for result in results:
        segment = result.match.segment
        # При включённом допуске не создаём искусственные отклонения на
        # гранях, где вообще нет измеренных точек. Если хотя бы одна точка
        # есть, недостающие В/Н на обоих концах этой грани можно дополнить.
        if generate_missing and not (result.match.upper_points or result.match.lower_points):
            result.pairs = []
            continue

        centers = _widget_axis_centers(segment)
        groups = [{"В": [], "Н": []}, {"В": [], "Н": []}]
        for pair in result.pairs:
            for level, deviation in (("В", pair.upper), ("Н", pair.lower)):
                if deviation is not None:
                    groups[_side_index(segment, deviation)][level].append(deviation)
        # На каждом конце должен быть один В и один Н. Если точек несколько,
        # сохраняем наиболее выраженное измеренное отклонение.
        for slot in range(2):
            for level in ("В", "Н"):
                groups[slot][level].sort(key=lambda d: d.value_mm, reverse=True)
                groups[slot][level] = groups[slot][level][:1]

        normal = _outward_normal(result.match.contour, segment)
        if generate_missing:
            originals = [[groups[s][level][0] if groups[s][level] else None for level in ("В", "Н")] for s in range(2)]
            for slot in range(2):
                for level_index, level in enumerate(("В", "Н")):
                    if groups[slot][level]:
                        continue
                    references = [originals[slot][1 - level_index], originals[1 - slot][level_index], originals[1 - slot][1 - level_index]]
                    reference = next((item for item in references if item is not None), None)
                    signed = random.randint(-10, 10) if reference is None else _signed_outward(reference, normal) + random.randint(-3, 3)
                    groups[slot][level] = [_make_generated_wall_deviation(segment, normal, level, slot, signed)]

        if generate_missing:
            for deviation in (d for slot in groups for level in ("В", "Н") for d in slot[level]):
                _limit_deviation_value(deviation, limit_mm)
            upper = [groups[s]["В"][0] if groups[s]["В"] else None for s in range(2)]
            lower = [groups[s]["Н"][0] if groups[s]["Н"] else None for s in range(2)]
            if upper[0] is not None and upper[1] is not None:
                _adjust_long_side_pair(upper[0], upper[1], limit_mm, lower_is_second=False)
            if lower[0] is not None and lower[1] is not None:
                _adjust_long_side_pair(lower[0], lower[1], limit_mm, lower_is_second=False)
            for upper_deviation in upper:
                for lower_deviation in lower:
                    if upper_deviation is not None and lower_deviation is not None:
                        _adjust_long_side_pair(upper_deviation, lower_deviation, limit_mm, lower_is_second=True)

        result.pairs = [
            WallPairDeviation(groups[slot]["В"][0] if groups[slot]["В"] else None,
                              groups[slot]["Н"][0] if groups[slot]["Н"] else None,
                              centers[slot])
            for slot in range(2)
        ]
