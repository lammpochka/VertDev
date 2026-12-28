"""Независимый импорт фактических точек для подсистемы плит."""
from dataclasses import dataclass
from pathlib import Path

@dataclass
class SlabSurveyPoint:
    name: str
    x: float
    y: float
    z: float


def read_slab_survey(path: str) -> list[SlabSurveyPoint]:
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Файл съёмки не найден: {file_path}")
    result = []
    with file_path.open('r', encoding='utf-8-sig') as stream:
        for line_no, line in enumerate(stream, 1):
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(',')]
            # Экспорт тахеометра часто оставляет завершающую запятую после Z.
            # Убираем только пустые поля в конце; пустые поля внутри строки остаются ошибкой.
            while parts and parts[-1] == '':
                parts.pop()
            if len(parts) != 4:
                raise ValueError(f"Строка {line_no}: ожидалось 4 поля (имя, X, Y, Z), получено {len(parts)}")
            name, sx, sy, sz = parts
            try:
                # Как в импорте пилонов: тахеометрические X/Y меняются местами для AutoCAD.
                x, y, z = float(sy), float(sx), float(sz)
            except ValueError as exc:
                raise ValueError(f"Строка {line_no}: неверные координаты") from exc
            result.append(SlabSurveyPoint(name, x, y, z))
    return result
