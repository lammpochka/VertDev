from __future__ import annotations

import json
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from config.config import CONFIG_PATH
from slabs.slab_dxf_reader import read_closed_contours
from slabs.slab_writer import create_slab_dxf
from slabs.slab_survey_reader import read_slab_survey


class SlabTab:
    """Интерфейс обработки плит."""

    def __init__(self, parent):
        self.frame = ttk.Frame(parent)
        self.dxf_path = tk.StringVar()
        self.txt_path = tk.StringVar()
        self.search_buffer = tk.StringVar(value="200")
        self.corner_tolerance = tk.StringVar(value="35")
        self.direction_search_radius = tk.StringVar(value="500")
        self.output_folder = tk.StringVar()
        self.status = tk.StringVar(value="Выберите DXF с контурами плит.")
        self.last_result_path = None
        self.large_hole_area = tk.StringVar(value="3")
        self.hole_arrow_corner_offset = tk.StringVar(value="220")
        self.hole_arrow_normal_offset = tk.StringVar(value="120")
        self.project_top_elevation = tk.StringVar(value="157.300")

        self.tolerance_enabled = tk.BooleanVar(value=False)
        self.height_min_limit = tk.StringVar(value="-5")
        self.height_max_limit = tk.StringVar(value="5")
        self.deviation_limit = tk.StringVar(value="5")
        self.random_deviation_min = tk.StringVar(value="-5")
        self.random_deviation_max = tk.StringVar(value="5")
        self._tolerance_entries = []

        self._load_saved_settings()
        self._build()
        self._toggle_tolerance_fields()

    def _load_saved_settings(self):
        """Загружает сохранённые параметры подсистемы плит."""
        try:
            with CONFIG_PATH.open("r", encoding="utf-8") as f:
                settings = json.load(f)
            saved = settings.get("slabs", {})
            folder = saved.get("output_folder", "")
            # Совместимость с v25, где сохранялся полный путь к одному DXF.
            if not folder and saved.get("output_path"):
                folder = str(Path(saved["output_path"]).parent)
            self.output_folder.set(folder)
            self.project_top_elevation.set(str(saved.get("project_top_elevation", "157.300")))
            self.large_hole_area.set(str(saved.get("large_hole_area", "3")))
            self.hole_arrow_corner_offset.set(str(saved.get("hole_arrow_corner_offset", "220")))
            self.hole_arrow_normal_offset.set(str(saved.get("hole_arrow_normal_offset", "120")))
            self.search_buffer.set(str(saved.get("search_buffer", "200")))
            self.corner_tolerance.set(str(saved.get("corner_tolerance", "35")))
            self.direction_search_radius.set(str(saved.get("direction_search_radius", "500")))
            self.tolerance_enabled.set(bool(saved.get("tolerance_enabled", False)))
            legacy_height_limit = abs(float(saved.get("height_limit", "5")))
            self.height_min_limit.set(str(saved.get("height_min_limit", -legacy_height_limit)))
            self.height_max_limit.set(str(saved.get("height_max_limit", legacy_height_limit)))
            self.deviation_limit.set(str(saved.get("deviation_limit", "5")))
            self.random_deviation_min.set(str(saved.get("random_deviation_min", "-5")))
            self.random_deviation_max.set(str(saved.get("random_deviation_max", "5")))
        except (OSError, json.JSONDecodeError, AttributeError, TypeError, ValueError):
            pass

    def _save_settings(self, show_message=True):
        """Сохраняет параметры плит, не затрагивая остальные настройки VertDev."""
        try:
            if CONFIG_PATH.exists():
                with CONFIG_PATH.open("r", encoding="utf-8") as f:
                    settings = json.load(f)
            else:
                settings = {}
            settings.setdefault("slabs", {}).update({
                "output_folder": self.output_folder.get().strip(),
                "project_top_elevation": self.project_top_elevation.get().strip(),
                "large_hole_area": self.large_hole_area.get().strip(),
                "hole_arrow_corner_offset": self.hole_arrow_corner_offset.get().strip(),
                "hole_arrow_normal_offset": self.hole_arrow_normal_offset.get().strip(),
                "search_buffer": self.search_buffer.get().strip(),
                "corner_tolerance": self.corner_tolerance.get().strip(),
                "direction_search_radius": self.direction_search_radius.get().strip(),
                "tolerance_enabled": self.tolerance_enabled.get(),
                "height_min_limit": self.height_min_limit.get().strip(),
                "height_max_limit": self.height_max_limit.get().strip(),
                "deviation_limit": self.deviation_limit.get().strip(),
                "random_deviation_min": self.random_deviation_min.get().strip(),
                "random_deviation_max": self.random_deviation_max.get().strip(),
            })
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            with CONFIG_PATH.open("w", encoding="utf-8") as f:
                json.dump(settings, f, ensure_ascii=False, indent=4)
            if show_message:
                messagebox.showinfo("Настройки", "Настройки плит сохранены.")
            return True
        except (OSError, json.JSONDecodeError, AttributeError) as exc:
            messagebox.showwarning("Настройки", f"Не удалось сохранить настройки:\n{exc}")
            return False

    def _build(self):
        self.frame.columnconfigure(0, weight=1)
        self.frame.rowconfigure(6, weight=1)

        ttk.Label(
            self.frame, text="Генерация отклонений плит",
            font=("TkDefaultFont", 12, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(12, 6))
        ttk.Label(
            self.frame,
            text=("Поиск фактических точек, расчёт отклонений по углам и граням, "
                  "а также обработка высотных точек."),
            wraplength=950, justify="left",
        ).grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 10))

        source = ttk.LabelFrame(self.frame, text="Исходные файлы")
        source.grid(row=2, column=0, sticky="ew", padx=12, pady=4)
        source.columnconfigure(0, weight=1)
        ttk.Entry(source, textvariable=self.dxf_path, width=58).grid(row=0, column=0, sticky="ew", padx=(8, 4), pady=5)
        ttk.Button(source, text="Выбрать DXF…", command=self._choose_dxf).grid(row=0, column=1, padx=(0, 8), pady=5)
        ttk.Entry(source, textvariable=self.txt_path, width=58).grid(row=1, column=0, sticky="ew", padx=(8, 4), pady=5)
        ttk.Button(source, text="Выбрать TXT…", command=self._choose_txt).grid(row=1, column=1, padx=(0, 8), pady=5)

        destination = ttk.LabelFrame(self.frame, text="Папка результата")
        destination.grid(row=3, column=0, sticky="ew", padx=12, pady=4)
        destination.columnconfigure(0, weight=1)
        ttk.Entry(destination, textvariable=self.output_folder, width=58).grid(row=0, column=0, sticky="ew", padx=(8, 4), pady=6)
        ttk.Button(destination, text="Выбрать папку…", command=self._choose_output_folder).grid(row=0, column=1, padx=3, pady=6)
        ttk.Button(destination, text="Сохранить настройки", command=self._save_settings).grid(row=0, column=2, padx=3, pady=6)
        ttk.Button(destination, text="Построить", command=self._generate).grid(row=0, column=3, padx=3, pady=6)
        ttk.Button(destination, text="Открыть результат", command=self._open_result).grid(row=0, column=4, padx=(3, 8), pady=6)

        settings = ttk.LabelFrame(self.frame, text="Параметры")
        settings.grid(row=4, column=0, sticky="ew", padx=12, pady=4)
        settings.columnconfigure(1, weight=1)
        ttk.Label(settings, text="Порог площади отверстия, м²:").grid(row=0, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(settings, textvariable=self.large_hole_area, width=10).grid(row=0, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(settings, text="Отступ вдоль грани от угла, мм:").grid(row=1, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(settings, textvariable=self.hole_arrow_corner_offset, width=10).grid(row=1, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(settings, text="Отступ внутрь от грани, мм:").grid(row=2, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(settings, textvariable=self.hole_arrow_normal_offset, width=10).grid(row=2, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(settings, text="Ширина общей зоны поиска, мм:").grid(row=3, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(settings, textvariable=self.search_buffer, width=10).grid(row=3, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(settings, text="РПУ — радиус поиска угловых точек, мм:").grid(row=4, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(settings, textvariable=self.corner_tolerance, width=10).grid(row=4, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(settings, text="РПН — радиус поиска направлений, мм:").grid(row=5, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(settings, textvariable=self.direction_search_radius, width=10).grid(row=5, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(settings, text="Проектная отметка верха плиты, м:").grid(row=6, column=0, sticky="w", padx=8, pady=3)
        ttk.Entry(settings, textvariable=self.project_top_elevation, width=10).grid(row=6, column=1, sticky="w", padx=8, pady=3)
        ttk.Label(settings, text="Это значение будет подставлено в окно перед построением.", foreground="gray").grid(row=6, column=2, sticky="w", padx=4, pady=3)

        tolerance = ttk.LabelFrame(self.frame, text="Допуск")
        tolerance.grid(row=5, column=0, sticky="ew", padx=12, pady=4)
        ttk.Checkbutton(
            tolerance, text="Генерация допуска", variable=self.tolerance_enabled,
            command=self._toggle_tolerance_fields,
        ).grid(row=0, column=0, sticky="w", padx=8, pady=4)
        fields = [
            ("Минимум высотных отклонений, мм:", self.height_min_limit),
            ("Максимум высотных отклонений, мм:", self.height_max_limit),
            ("Ограничение остальных отклонений, мм:", self.deviation_limit),
            ("От значения случайного отклонения, мм:", self.random_deviation_min),
            ("До значения случайного отклонения, мм:", self.random_deviation_max),
        ]
        for row, (label, variable) in enumerate(fields, 1):
            ttk.Label(tolerance, text=label).grid(row=row, column=0, sticky="w", padx=8, pady=2)
            entry = ttk.Entry(tolerance, textvariable=variable, width=10)
            entry.grid(row=row, column=1, sticky="w", padx=8, pady=2)
            self._tolerance_entries.append(entry)

        console_frame = ttk.Frame(self.frame)
        console_frame.grid(row=6, column=0, sticky="nsew", padx=12, pady=(5, 5))
        console_frame.rowconfigure(0, weight=1)
        console_frame.columnconfigure(0, weight=1)
        self.console = tk.Text(console_frame, height=8, wrap="word", state="disabled")
        scrollbar = ttk.Scrollbar(console_frame, orient="vertical", command=self.console.yview)
        self.console.configure(yscrollcommand=scrollbar.set)
        self.console.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        ttk.Label(self.frame, textvariable=self.status, relief="sunken", anchor="w").grid(
            row=7, column=0, sticky="ew", padx=12, pady=(2, 0)
        )

    def _toggle_tolerance_fields(self):
        state = "normal" if self.tolerance_enabled.get() else "disabled"
        for entry in self._tolerance_entries:
            entry.configure(state=state)

    def _choose_dxf(self):
        path = filedialog.askopenfilename(
            title="Выберите DXF с контурами плит",
            filetypes=[("DXF", "*.dxf"), ("Все файлы", "*.*")],
        )
        if path:
            self.dxf_path.set(path)
            if not self.output_folder.get().strip():
                self.output_folder.set(str(Path(path).parent))
            self.status.set(f"Выбран файл: {Path(path).name}")

    def _choose_txt(self):
        path = filedialog.askopenfilename(
            title="Выберите TXT с фактическими координатами",
            filetypes=[("TXT", "*.txt"), ("Все файлы", "*.*")],
        )
        if path:
            self.txt_path.set(path)

    def _choose_output_folder(self):
        initial = self.output_folder.get().strip()
        path = filedialog.askdirectory(
            title="Выберите папку для результатов",
            initialdir=initial if initial and os.path.isdir(initial) else None,
            mustexist=True,
        )
        if path:
            self.output_folder.set(path)

    @staticmethod
    def _number(variable, label):
        try:
            value = float(variable.get().strip().replace(",", "."))
        except ValueError:
            raise ValueError(f"Параметр «{label}» должен быть числом.")
        return value

    def _generate(self):
        source = self.dxf_path.get().strip()
        output_folder = self.output_folder.get().strip()
        if not source or not os.path.isfile(source):
            messagebox.showwarning("Нет исходного DXF", "Сначала выберите существующий DXF-файл.")
            return
        if not output_folder or not os.path.isdir(output_folder):
            messagebox.showwarning("Не задана папка", "Выберите существующую папку для сохранения результата.")
            return
        txt = self.txt_path.get().strip()
        if not txt or not os.path.isfile(txt):
            messagebox.showwarning("Нет исходного TXT", "Выберите TXT-файл с фактическими координатами.")
            return

        try:
            area_limit = self._number(self.large_hole_area, "Порог площади отверстия")
            corner_offset = self._number(self.hole_arrow_corner_offset, "Отступ вдоль грани")
            normal_offset = self._number(self.hole_arrow_normal_offset, "Отступ внутрь от грани")
            search_buffer = self._number(self.search_buffer, "Ширина общей зоны")
            corner_tolerance = self._number(self.corner_tolerance, "РПУ")
            direction_radius = self._number(self.direction_search_radius, "РПН")
            if area_limit < 0 or min(search_buffer, corner_tolerance, direction_radius, corner_offset, normal_offset) < 0:
                raise ValueError("Параметры площади, поиска и отступов не могут быть отрицательными.")
            if direction_radius <= corner_tolerance:
                raise ValueError("РПН должен быть больше РПУ.")

            height_min_limit = height_max_limit = deviation_limit = random_min = random_max = 0.0
            if self.tolerance_enabled.get():
                height_min_limit = self._number(self.height_min_limit, "Минимум высотных отклонений")
                height_max_limit = self._number(self.height_max_limit, "Максимум высотных отклонений")
                deviation_limit = self._number(self.deviation_limit, "Ограничение остальных отклонений")
                random_min = self._number(self.random_deviation_min, "Начальное значение случайного диапазона")
                random_max = self._number(self.random_deviation_max, "Конечное значение случайного диапазона")
                if height_min_limit > height_max_limit:
                    raise ValueError("Минимум высотных отклонений не может быть больше максимума.")
                if deviation_limit < 0:
                    raise ValueError("Ограничение остальных отклонений не может быть отрицательным.")
                if random_min > random_max:
                    raise ValueError("Начальное значение случайного диапазона не может быть больше конечного.")
                if max(abs(random_min), abs(random_max)) > deviation_limit:
                    raise ValueError("Случайный диапазон не должен выходить за ограничение отклонений.")

            project_top_text = simpledialog.askstring(
                "Проектная отметка плиты",
                "Введите проектную отметку верха плиты, м\nНапример: 157.300",
                initialvalue=self.project_top_elevation.get().strip() or "157.300", parent=self.frame.winfo_toplevel(),
            )
            if project_top_text is None:
                return
            try:
                project_top_elevation = float(project_top_text.strip().replace(",", "."))
                self.project_top_elevation.set(project_top_text.strip().replace(",", "."))
            except ValueError:
                raise ValueError("Проектная отметка должна быть числом, например 157.300.")

            survey_points = read_slab_survey(txt)
            if not survey_points:
                raise ValueError("В TXT-файле нет точек.")
            doc, contours = read_closed_contours(source)

            source_path = Path(source)
            suffix = "DOPUSK" if self.tolerance_enabled.get() else "FACT"
            base_name = f"{source_path.stem}_VD_plita_{suffix}"
            output_path = Path(output_folder) / f"{base_name}.dxf"
            number = 1
            while output_path.exists():
                output_path = Path(output_folder) / f"{base_name}_{number}.dxf"
                number += 1
            output = str(output_path)
            if os.path.abspath(source) == os.path.abspath(output):
                raise ValueError("Результат нельзя сохранять поверх исходного DXF.")
            stats = create_slab_dxf(
                doc, contours, output,
                large_hole_area_m2=area_limit,
                hole_arrow_corner_offset_mm=corner_offset,
                hole_arrow_normal_offset_mm=normal_offset,
                survey_points=survey_points,
                search_buffer_mm=search_buffer,
                corner_tolerance_mm=corner_tolerance,
                direction_search_radius_mm=direction_radius,
                project_top_elevation_m=project_top_elevation,
                tolerance_generation_enabled=self.tolerance_enabled.get(),
                height_min_limit_mm=height_min_limit,
                height_max_limit_mm=height_max_limit,
                deviation_limit_mm=deviation_limit,
                random_deviation_min_mm=random_min,
                random_deviation_max_mm=random_max,
            )
        except ValueError as exc:
            messagebox.showwarning("Проверьте настройки", str(exc))
            return
        except Exception as exc:
            messagebox.showerror("Ошибка генерации", str(exc))
            self.status.set("Не удалось сформировать результат.")
            return

        self.last_result_path = output
        # Запоминаем точный путь последнего результата, включая суффикс режима.
        self._save_settings(show_message=False)
        self._write_diagnostics(stats)
        self.status.set(
            f"Готово: контуров — {stats['contours']}, виджетов — {stats['widgets']}, "
            f"высотных точек — {stats['height_point_count']}."
        )
        messagebox.showinfo(
            "Результат создан",
            f"Файл сохранён:\n{output}\n\n"
            f"Контуров: {stats['contours']}\n"
            f"Фактических точек в общей зоне: {stats['survey_points_in_buffer']}\n"
            f"Сопоставлено углов: {stats['matched_corners']}\n"
            f"Свободных направлений: {stats['free_direction_count']}\n"
            f"Высотных точек: {stats['height_point_count']}\n"
            f"Сгенерировано значений: {stats['widgets']}\n"
            f"Режим: {'DOPUSK' if self.tolerance_enabled.get() else 'FACT'}",
        )

    def _write_diagnostics(self, stats: dict) -> None:
        lines = [
            "АНАЛИЗ КОНТУРОВ",
            f"Найдено контуров: {stats['contours']}",
            f"Порог отверстия: {stats['area_limit_m2']:g} м²",
            "Правило: самый большой контур — плита; остальные сравниваются с ним и порогом.", "",
        ]
        for index, item in enumerate(stats["classifications"], 1):
            lines.append(
                f"{index}. Handle={item['handle']} | слой={item['layer']} | "
                f"площадь={item['area_m2']:.3f} м² | вершин={item['vertices']}"
            )
            lines.append(f"   => {item['classification']}")
        lines += ["", f"Фактических точек в общей зоне: {stats['survey_points_in_buffer']}",
                  f"Сопоставлено углов: {stats['matched_corners']}",
                  f"Свободных направлений: {stats['free_direction_count']}", "", "СОПОСТАВЛЕНИЕ ТОЧЕК"]
        for m in stats["corner_matches"]:
            vals = ", ".join((f"ΔX: {v:+.1f} мм" if k == 0 else f"ΔY: {v:+.1f} мм") for k, v in m["values"].items())
            lines.append(f"{m['handle']} / вершина {m['vertex']}: {', '.join(m['points'])} | {m['status']} | {vals}")
        lines += ["", "ВЫСОТНЫЕ ТОЧКИ", f"Проектная отметка верха плиты: {stats.get('project_top_elevation_m', 0):.3f} м"]
        for hp in stats.get("height_points", []):
            lines.append(f"{hp['point']}: {hp['delta_mm']:+.1f} мм")
        lines += ["", "НАПРАВЛЕНИЯ ВНЕ ЛОКАЛЬНЫХ РАДИУСОВ"]
        for d in stats.get("free_directions", []):
            px, py = d["projected_xy"]
            lines.append(
                f"{d['handle']} / грань {d['edge']}: {d['point']} | "
                f"расстояние до грани {d['distance_mm']:.1f} мм | "
                f"Δ по нормали: {d['delta_mm']:+.1f} мм | проекция=({px:.3f}, {py:.3f})"
            )
        lines += ["", f"Режим размещения внутри: {stats['large_holes']} контур(а/ов)."]
        self.console.configure(state="normal")
        self.console.delete("1.0", "end")
        self.console.insert("1.0", "\n".join(lines))
        self.console.configure(state="disabled")

    def _open_result(self) -> None:
        path = self.last_result_path
        if not path or not os.path.isfile(path):
            messagebox.showwarning("Нет результата", "Сначала сформируйте результат.")
            return
        try:
            if sys.platform.startswith("win"):
                os.startfile(path)
            elif sys.platform == "darwin":
                subprocess.Popen(["open", path])
            else:
                subprocess.Popen(["xdg-open", path])
        except Exception as exc:
            messagebox.showerror("Не удалось открыть файл", str(exc))
