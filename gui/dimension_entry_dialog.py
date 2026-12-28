"""Unified manual entry of factual dimensions for pylons and wall faces."""
from __future__ import annotations

import csv
import math
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import ezdxf
from readers.dxf_reader import read_geometry
import config.config as app_config


class DimensionEntryDialog:
    """Map-based editor. Values are factual millimetres, never deviations."""

    def __init__(self, parent, dxf_path: str, on_values_changed=None, initial_values=None):
        self.dxf_path = Path(dxf_path)
        self.on_values_changed = on_values_changed
        self.initial_values = initial_values or {}
        self.geometry_warnings = []
        self.window = tk.Toplevel(parent)
        self.window.title("VertDev — фактические размеры")
        sw, sh = self.window.winfo_screenwidth(), self.window.winfo_screenheight()
        self.window.minsize(900, 600)
        self.window.resizable(True, True)
        # Максимизируем сразу, сохраняя возможность обычного изменения размера.
        try:
            self.window.state("zoomed")
        except tk.TclError:
            self.window.geometry(f"{sw}x{sh}+0+0")
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        self.items = []
        self.pylons = []
        self.walls = []
        self.active_item = None
        self.active_part = "A"
        self.scale = 1.0
        self.offset_x = self.offset_y = 0.0
        self.pan_origin = None
        self.dirty = False
        self.values = {}
        self.inline_vars = {}
        self._load_geometry()
        for key in list(self.values):
            if key in self.initial_values:
                self.values[key] = self.initial_values[key]
        self._build_ui()
        self.window.after(100, self.fit_view)

    def _load_geometry(self):
        # Open polylines are not returned by read_geometry; report them instead of silently treating them as valid walls.
        try:
            doc = ezdxf.readfile(self.dxf_path)
            open_count = sum(1 for ent in doc.modelspace()
                             if ent.dxftype() == "LWPOLYLINE" and not ent.closed)
            if open_count:
                self.geometry_warnings.append(f"Открытых полилиний исключено: {open_count}")
        except Exception as exc:
            self.geometry_warnings.append(f"Не удалось проверить открытые контуры: {exc}")
        _pylons, _walls, diagnostics = read_geometry(str(self.dxf_path))
        pylon_num = wall_num = 0
        for d in diagnostics:
            points = [tuple(map(float, p[:2])) for p in d.get("cleaned_points", [])]
            handle = str(d.get("entity_handle") or "")
            if len(points) < 3 or not handle:
                continue
            kind = d.get("classification", "СТЕНА")
            xs, ys = zip(*points)
            item = {
                "kind": "pylon" if kind == "ПИЛОН" else "wall",
                "handle": handle,
                "points": points,
                "center": ((min(xs)+max(xs))/2, (min(ys)+max(ys))/2),
                "valid": len(points) >= 3,
            }
            if item["kind"] == "pylon":
                pylon_num += 1
                item.update(label=f"Пилон {pylon_num}", index=pylon_num,
                            target_a=float(d.get("length", 0))*1000,
                            target_b=float(d.get("width", 0))*1000)
                self.pylons.append(item)
                self.values[("pylon", handle, "A")] = ""
                self.values[("pylon", handle, "B")] = ""
            else:
                wall_num += 1
                item.update(label=f"Стена С{wall_num}", index=wall_num,
                            closed=True, faces=[])
                for i, a in enumerate(points):
                    b = points[(i+1) % len(points)]
                    length = math.hypot(b[0]-a[0], b[1]-a[1]) * 1000
                    if length <= 0.1:
                        continue
                    item["faces"].append({"index": len(item["faces"])+1, "a": a, "b": b, "length": length})
                    self.values[("wall", handle, str(len(item["faces"])))] = ""
                if len(item["faces"]) >= 3:
                    self.walls.append(item)
            self.items.append(item)
        # Spatial pylon numbering matches the familiar top-to-bottom, left-to-right order.
        self.pylons.sort(key=lambda p: (-p["center"][1], p["center"][0]))
        for i, p in enumerate(self.pylons, 1):
            p["index"], p["label"] = i, f"Пилон {i}"
        self.bounds = self._bounds()
        self.active_item = self.pylons[0] if self.pylons else (self.walls[0] if self.walls else None)

    def _bounds(self):
        pts = [p for item in self.items for p in item["points"]]
        if not pts:
            return 0, 0, 100, 100
        xs, ys = zip(*pts)
        return min(xs), min(ys), max(xs), max(ys)

    def _build_ui(self):
        root = ttk.Frame(self.window, padding=8)
        root.pack(fill="both", expand=True)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)
        self.canvas = tk.Canvas(root, background="#20252b", highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.canvas.bind("<Configure>", lambda _e: self.draw())
        self.canvas.bind("<MouseWheel>", self._wheel)
        self.canvas.bind("<Button-4>", lambda e: self._zoom(e.x, e.y, 1.15))
        self.canvas.bind("<Button-5>", lambda e: self._zoom(e.x, e.y, 1/1.15))
        self.canvas.bind("<ButtonPress-2>", self._pan_start)
        self.canvas.bind("<B2-Motion>", self._pan_move)
        self.canvas.bind("<ButtonPress-3>", self._pan_start)
        self.canvas.bind("<B3-Motion>", self._pan_move)
        self.canvas.bind("<Button-1>", self._click_map)
        self.canvas.bind("<Double-Button-1>", lambda _e: self.fit_view())

        side = ttk.Frame(root, width=390)
        side.grid(row=0, column=1, sticky="ns")
        side.grid_propagate(False)
        ttk.Label(side, text="Все размеры", font=("", 12, "bold")).pack(anchor="w")
        table_frame = ttk.Frame(side)
        table_frame.pack(fill="both", expand=True, pady=(5, 8))
        self.data_table = ttk.Treeview(
            table_frame, columns=("object", "part", "project", "factual"),
            show="headings", selectmode="browse", height=22
        )
        for col, title, width, anchor in (
            ("object", "Объект", 105, "w"),
            ("part", "Размер", 72, "center"),
            ("project", "Проект, мм", 82, "e"),
            ("factual", "Факт, мм", 82, "e"),
        ):
            self.data_table.heading(col, text=title)
            self.data_table.column(col, width=width, minwidth=55, anchor=anchor, stretch=(col == "object"))
        yscroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.data_table.yview)
        self.data_table.configure(yscrollcommand=yscroll.set)
        self.data_table.pack(side="left", fill="both", expand=True)
        yscroll.pack(side="right", fill="y")
        self.data_table.bind("<<TreeviewSelect>>", self._table_select)
        self._table_rows = {}

        self.inline_frames = {}
        self.inline_rows = {}
        vcmd = (self.window.register(self._valid_value), "%P")
        self.inline_style = ttk.Style(self.window)
        self.inline_style.configure("ActiveInline.TEntry", fieldbackground="#fff0a6")
        self.inline_style.configure("NormalInline.TEntry")
        for part, label in (("A", "Длинная сторона"), ("B", "Торец")):
            frame = tk.LabelFrame(self.canvas, text=label, padx=6, pady=5,
                                  background="#20252b", foreground="#f2f2f2",
                                  highlightthickness=2, highlightbackground="#737b84")
            self.inline_frames[part] = frame
            row = ttk.Frame(frame)
            row.pack(fill="x", pady=1)
            ttk.Label(row, text="Проект:").pack(side="left")
            project_label = ttk.Label(row, text="—", width=7)
            project_label.pack(side="left", padx=(2, 4))
            var = tk.StringVar()
            border = tk.Frame(row, highlightthickness=2, highlightbackground="#59616a", highlightcolor="#ffd54f")
            border.pack(side="left", fill="x", expand=True)
            entry = ttk.Entry(border, textvariable=var, width=10, font=("", 11), validate="key", validatecommand=vcmd)
            entry.pack(fill="x", expand=True, padx=1, pady=1)
            entry.bind("<KeyRelease>", self._mark_dirty)
            entry.bind("<Return>", self._enter_next)
            entry.bind("<FocusIn>", lambda _e, x=part: self._inline_select(x))
            self.inline_vars[part] = var
            self.inline_rows[part] = {"row": row, "entry": entry, "project": project_label,
                                      "border": border, "frame": frame}

        self.wall_frame = tk.LabelFrame(self.canvas, text="Грань стены", padx=6, pady=5,
                                        background="#20252b", foreground="#f2f2f2",
                                        highlightthickness=2, highlightbackground="#737b84")
        self.wall_row = ttk.Frame(self.wall_frame)
        self.wall_row.pack(fill="x", pady=1)
        self.wall_part_label = ttk.Label(self.wall_row, text="Грань")
        self.wall_part_label.pack(side="left")
        ttk.Label(self.wall_row, text="Проект:").pack(side="left", padx=(5, 0))
        self.wall_project_label = ttk.Label(self.wall_row, text="—", width=7)
        self.wall_project_label.pack(side="left", padx=(2, 4))
        self.wall_var = tk.StringVar()
        self.wall_border = tk.Frame(self.wall_row, highlightthickness=2, highlightbackground="#59616a", highlightcolor="#ffd54f")
        self.wall_border.pack(side="left", fill="x", expand=True)
        self.wall_entry = ttk.Entry(self.wall_border, textvariable=self.wall_var, width=10, font=("", 11), validate="key", validatecommand=vcmd)
        self.wall_entry.pack(fill="x", expand=True, padx=1, pady=1)
        self.wall_entry.bind("<KeyRelease>", self._mark_dirty)
        self.wall_entry.bind("<Return>", self._enter_next)
        self.wall_entry.bind("<FocusIn>", lambda _e: self._style_inline_fields())
        self.inline_vars["wall"] = self.wall_var
        self.inline_rows["wall"] = {"row": self.wall_row, "entry": self.wall_entry,
                                     "project": self.wall_project_label, "border": self.wall_border,
                                     "frame": self.wall_frame}
        row = ttk.Frame(side); row.pack(fill="x", pady=(10, 4))
        ttk.Button(row, text="◀ Предыдущая часть", command=self.previous_part).pack(side="left", expand=True, fill="x")
        ttk.Button(row, text="Следующая ▶", command=self.next_part).pack(side="left", expand=True, fill="x", padx=(5, 0))
        ttk.Button(side, text="Вписать весь план", command=self.fit_view).pack(fill="x", pady=3)
        ttk.Separator(side).pack(fill="x", pady=7)
        ttk.Button(side, text="Сохранить в памяти", command=self.save_values).pack(fill="x", pady=3)
        ttk.Button(side, text="Импорт…", command=self.import_values).pack(fill="x", pady=3)
        ttk.Button(side, text="Экспорт…", command=self.export_values).pack(fill="x", pady=3)
        ttk.Button(side, text="Очистить все значения", command=self.reset_values).pack(fill="x", pady=3)
        ttk.Button(side, text="Закрыть", command=self.close).pack(fill="x", pady=(3, 0))
        initial_status = "Нет несохранённых изменений"
        if self.geometry_warnings:
            initial_status = "Предупреждение геометрии: " + "; ".join(self.geometry_warnings)
        self.status_var = tk.StringVar(value=initial_status)
        ttk.Label(root, textvariable=self.status_var, anchor="w").grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        for tag, color in (("green", "#1d5d38"), ("yellow", "#66551b"), ("red", "#6b2929")):
            self.data_table.tag_configure(tag, background=color, foreground="#ffffff")
        self._refresh_table()
        if self.active_item:
            self._activate(self.active_item, self._parts(self.active_item)[0])
        self.draw()
        self.window.after(180, self._focus_active_entry)

    def _valid_value(self, proposed):
        # Фактические размеры задаются целыми миллиметрами: только цифры, без пробелов и знаков.
        return proposed == "" or proposed.isdigit()

    def _tolerance_for(self, item, part):
        if item["kind"] == "pylon" and str(part) == "B":
            low = abs(float(getattr(app_config, "DIMENSION_END_RANDOM_MIN_MM", -3)))
            high = abs(float(getattr(app_config, "DIMENSION_END_RANDOM_MAX_MM", 3)))
        else:
            low = abs(float(getattr(app_config, "DIMENSION_LONG_RANDOM_MIN_MM", -6)))
            high = abs(float(getattr(app_config, "DIMENSION_LONG_RANDOM_MAX_MM", 6)))
        return max(low, high)

    def _status_tag(self, item, part, factual):
        if factual in (None, ""):
            return ()
        try:
            deviation = abs(float(factual) - float(self._project(item, part)))
        except (TypeError, ValueError):
            return ()
        tolerance = self._tolerance_for(item, part)
        if deviation <= tolerance:
            return ("green",)
        if deviation <= tolerance * 2:
            return ("yellow",)
        return ("red",)

    def _mark_dirty(self, _event=None):
        self.dirty = True
        self.status_var.set("Есть несохранённые изменения")
        # Показываем набираемое значение в сводной таблице сразу, не дожидаясь перехода.
        if self.active_item and hasattr(self, "data_table"):
            part = self.active_part
            iid = f"{self.active_item['kind']}|{self.active_item['handle']}|{part}"
            var = self.wall_var if self.active_item["kind"] == "wall" else self.inline_vars[part]
            if iid in self._table_rows:
                factual = var.get().strip()
                self.data_table.set(iid, "factual", factual or "—")
                item, row_part = self._table_rows[iid]
                self.data_table.item(iid, tags=self._status_tag(item, row_part, factual))

    def _key(self, item, part):
        return (item["kind"], item["handle"], str(part))

    def _parts(self, item):
        return ["A", "B"] if item["kind"] == "pylon" else [str(f["index"]) for f in item["faces"]]

    def _project(self, item, part):
        if item["kind"] == "pylon": return item["target_a"] if part == "A" else item["target_b"]
        return item["faces"][int(part)-1]["length"]

    def _activate(self, item, part=None):
        self.active_item = item
        parts = self._parts(item)
        if not parts: return
        self.active_part = str(part) if part is not None and str(part) in parts else parts[0]
        # При выборе нового объекта начинаем с первого поля/грани.
        if item["kind"] == "pylon":
            for part in ("A", "B"):
                self.inline_vars[part].set(self.values.get(self._key(item, part), ""))
                self.inline_rows[part]["project"].configure(text=f"{self._project(item, part):.0f}")
            self.wall_frame.place_forget()
        else:
            self.wall_var.set(self.values.get(self._key(item, self.active_part), ""))
            self.wall_part_label.configure(text=f"Грань {self.active_part}")
            self.wall_project_label.configure(text=f"{self._project(item, self.active_part):.0f}")
        self._style_inline_fields()
        self._sync_table_selection()
        self.draw()
        self.window.after_idle(self._focus_active_entry)

    def _table_select(self, _event=None):
        selection = self.data_table.selection()
        if not selection:
            return
        item_part = self._table_rows.get(selection[0])
        if not item_part:
            return
        item, part = item_part
        if item is self.active_item and str(part) == str(self.active_part):
            return
        if not self._commit_current():
            return
        self._activate(item, part)

    def _refresh_table(self):
        if not hasattr(self, "data_table"):
            return
        self.data_table.delete(*self.data_table.get_children())
        self._table_rows.clear()
        for item in self.pylons + self.walls:
            for part in self._parts(item):
                key = self._key(item, part)
                iid = f"{item['kind']}|{item['handle']}|{part}"
                label = item["label"]
                part_label = ("Длинная" if part == "A" else "Торец") if item["kind"] == "pylon" else f"Грань {part}"
                factual = self.values.get(key, "")
                self.data_table.insert("", "end", iid=iid, values=(label, part_label, f"{self._project(item, part):.0f}", factual or "—"),
                                       tags=self._status_tag(item, part, factual))
                self._table_rows[iid] = (item, part)

    def _sync_table_selection(self):
        if not hasattr(self, "data_table") or not self.active_item:
            return
        iid = f"{self.active_item['kind']}|{self.active_item['handle']}|{self.active_part}"
        if iid in self._table_rows:
            self.data_table.selection_set(iid)
            self.data_table.focus(iid)
            self.data_table.see(iid)

    def _part_changed(self, _event=None):
        # Combobox is no longer part of the UI; retained as a safe compatibility hook.
        return

    def _focus_active_entry(self):
        if not self.active_item:
            return
        entry = self.wall_entry if self.active_item["kind"] == "wall" else self.inline_rows[self.active_part]["entry"]
        try:
            entry.focus_set()
            entry.selection_range(0, "end")
        except tk.TclError:
            pass

    def _commit_current(self):
        if not self.active_item: return True
        var = self.wall_var if self.active_item["kind"] == "wall" else self.inline_vars[self.active_part]
        raw = var.get().strip().replace(",", ".")
        if raw:
            try:
                val = float(raw)
                if not math.isfinite(val) or val <= 0: raise ValueError
                raw = str(int(round(val))) if val.is_integer() else str(val)
            except ValueError:
                messagebox.showwarning("Некорректный размер", "Введи положительное числовое значение в миллиметрах.", parent=self.window)
                (self.wall_entry if self.active_item["kind"] == "wall" else self.inline_rows[self.active_part]["entry"]).focus_set(); return False
        key = self._key(self.active_item, self.active_part)
        if self.values.get(key, "") != raw:
            self.values[key] = raw
            var.set(raw)
            self._mark_dirty()
            self._publish_values()
            self._refresh_table()
            self._sync_table_selection()
        return True

    def _enter_next(self, _event=None):
        if not self._commit_current():
            return "break"
        self.next_part()
        entry = self.wall_entry if self.active_item and self.active_item["kind"] == "wall" else self.inline_rows[self.active_part]["entry"]
        entry.focus_set(); entry.selection_range(0, "end")
        return "break"

    def next_part(self):
        self._commit_current()
        if not self.active_item: return
        parts = self._parts(self.active_item)
        idx = parts.index(self.active_part)
        if idx + 1 < len(parts):
            self._activate(self.active_item, parts[idx+1]); return
        all_items = self.pylons + self.walls
        try: oi = all_items.index(self.active_item)
        except ValueError: return
        if oi + 1 < len(all_items): self._activate(all_items[oi+1], self._parts(all_items[oi+1])[0])
        else: self.status_var.set("Последняя часть плана. Проверь значения и сохрани их.")

    def previous_part(self):
        self._commit_current()
        if not self.active_item: return
        parts = self._parts(self.active_item); idx = parts.index(self.active_part)
        if idx > 0: self._activate(self.active_item, parts[idx-1]); return
        all_items = self.pylons + self.walls
        oi = all_items.index(self.active_item)
        if oi > 0:
            prev = all_items[oi-1]; self._activate(prev, self._parts(prev)[-1])

    def _publish_values(self):
        if self.on_values_changed:
            self.on_values_changed(str(self.dxf_path.resolve()), dict(self.values))

    def _csv_rows(self):
        for key, value in self.values.items():
            kind, obj, part = key
            yield {"type": kind, "object_id": obj, "part": part, "factual": value}

    def _write_csv(self, path):
        self._commit_current()
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["type", "object_id", "part", "factual"])
            writer.writeheader(); writer.writerows(self._csv_rows())

    def save_values(self):
        """Save means commit values to the running application's memory, not to disk."""
        if not self._commit_current():
            return
        self._publish_values()
        self.dirty = False
        self.status_var.set("Значения сохранены в памяти программы.")

    def export_values(self):
        if not self._commit_current():
            return
        path = filedialog.asksaveasfilename(
            parent=self.window, title="Экспорт фактических размеров в файл",
            defaultextension=".csv", initialfile=f"{self.dxf_path.stem}_размеры.csv",
            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            self._write_csv(Path(path))
            self.status_var.set(f"Экспортировано в файл: {Path(path).name}")
        except (OSError, ValueError, csv.Error) as exc:
            messagebox.showerror("Ошибка экспорта", str(exc), parent=self.window)

    def import_values(self):
        path = filedialog.askopenfilename(parent=self.window, title="Импорт фактических размеров", filetypes=[("CSV", "*.csv"), ("Все файлы", "*.*")])
        if not path: return
        if self.dirty and not messagebox.askyesno("Несохранённые изменения", "Импорт заменит текущие значения в памяти программы. Продолжить?", parent=self.window): return
        try:
            with Path(path).open("r", encoding="utf-8-sig", newline="") as f: rows = list(csv.DictReader(f))
            if not rows or not {"type", "object_id", "part", "factual"}.issubset(rows[0]): raise ValueError("Неверная структура CSV. Нужны столбцы type, object_id, part, factual.")
            staged = {k: "" for k in self.values}; imported = 0; unknown = 0
            for row in rows:
                key = (row["type"].strip(), row["object_id"].strip(), row["part"].strip())
                if key not in staged: unknown += 1; continue
                raw = (row.get("factual") or "").strip()
                if raw:
                    try:
                        val = float(raw.replace(",", "."))
                        if not math.isfinite(val) or val <= 0: raise ValueError
                    except ValueError: raise ValueError(f"Некорректное значение '{raw}' для {key}.")
                staged[key] = raw; imported += 1
            if imported == 0: raise ValueError("Ни одна запись не соответствует объектам текущего DXF.")
            self.values = staged; self.dirty = True; self._publish_values()
            self._refresh_table()
            if self.active_item: self._activate(self.active_item, self.active_part)
            self.status_var.set(f"Импортировано записей: {imported}; неизвестных записей: {unknown}. Значения загружены в память.")
        except (OSError, csv.Error, ValueError, KeyError) as exc:
            messagebox.showerror("Ошибка импорта", str(exc), parent=self.window)

    def reset_values(self):
        if not messagebox.askyesno("Очистить значения", "Очистить все фактические размеры пилонов и стен?", parent=self.window): return
        self.values = {k: "" for k in self.values}; self.dirty = True; self._publish_values()
        self._refresh_table()
        if self.active_item: self._activate(self.active_item, self.active_part)
        self.status_var.set("Все значения очищены; изменения не сохранены.")

    def close(self):
        if not self._commit_current(): return
        if self.dirty and not messagebox.askyesno("Несохранённые изменения", "Есть изменения, не подтверждённые кнопкой «Сохранить значения». Закрыть окно?", parent=self.window): return
        self._publish_values(); self.window.destroy()

    def _inline_select(self, part):
        if not self.active_item:
            return
        if self.active_item["kind"] == "pylon" and part in ("A", "B") and self.active_part != part:
            if not self._commit_current():
                return
            self.active_part = part
            self._style_inline_fields()
            self._sync_table_selection()
            self.draw()

    def _style_inline_fields(self):
        if not hasattr(self, "inline_rows") or not self.active_item:
            return
        for part in ("A", "B"):
            row = self.inline_rows[part]
            active = self.active_item["kind"] == "pylon" and self.active_part == part
            row["entry"].configure(style="ActiveInline.TEntry" if active else "NormalInline.TEntry")
            row["border"].configure(highlightbackground="#ffd54f" if active else "#59616a", highlightcolor="#ffd54f")
            row["frame"].configure(highlightbackground="#ffd54f" if active else "#737b84")
        wall_active = self.active_item["kind"] == "wall"
        self.wall_entry.configure(style="ActiveInline.TEntry" if wall_active else "NormalInline.TEntry")
        self.wall_border.configure(highlightbackground="#ffd54f" if wall_active else "#59616a", highlightcolor="#ffd54f")
        self.wall_frame.configure(highlightbackground="#ffd54f" if wall_active else "#737b84")

    def _place_inline_editor(self):
        if not self.active_item:
            return
        cw, ch = max(100, self.canvas.winfo_width()), max(100, self.canvas.winfo_height())
        item = self.active_item
        center_screen = self._screen(*item["center"])

        def place(frame, anchor_world, suffix, preferred=None):
            ax, ay = self._screen(*anchor_world)
            frame.update_idletasks()
            fw = max(frame.winfo_reqwidth(), 180)
            fh = max(frame.winfo_reqheight(), 50)
            dx, dy = ax-center_screen[0], ay-center_screen[1]
            length = math.hypot(dx, dy) or 1.0
            ux, uy = dx/length, dy/length
            # Отодвигаем поля от объекта с большим запасом: перекрытие другими
            # пилонами предпочтительнее, чем перекрытие самого объекта и его граней.
            x = ax + ux * 190
            y = ay + uy * 145
            if preferred is not None:
                x += preferred[0]; y += preferred[1]
            x = min(max(x, fw/2+6), cw-fw/2-6)
            y = min(max(y, fh/2+6), ch-fh/2-6)
            edge_x = x - math.copysign(fw/2, x-ax) if abs(x-ax) > fw/2 else x
            edge_y = y - math.copysign(fh/2, y-ay) if abs(y-ay) > fh/2 else y
            self.canvas.create_line(ax, ay, edge_x, edge_y, fill="#ffd54f", width=2, arrow="last")
            self.canvas.create_window(x, y, window=frame, anchor="center")

        if item["kind"] == "pylon":
            edges = []
            for i, a in enumerate(item["points"]):
                b = item["points"][(i+1) % len(item["points"])]
                length = math.hypot(b[0]-a[0], b[1]-a[1])
                midpoint = ((a[0]+b[0])/2, (a[1]+b[1])/2)
                edges.append((length, midpoint))
            if edges:
                long_anchor = max(edges, key=lambda z:z[0])[1]
                short_anchor = min(edges, key=lambda z:z[0])[1]
            else:
                long_anchor = short_anchor = item["center"]
            place(self.inline_frames["A"], long_anchor, "A", (-15, -20))
            place(self.inline_frames["B"], short_anchor, "B", (15, 25))
        else:
            face = item["faces"][int(self.active_part)-1]
            anchor = ((face["a"][0]+face["b"][0])/2, (face["a"][1]+face["b"][1])/2)
            place(self.wall_frame, anchor, "wall")

    def _screen(self, x, y): return self.offset_x + x*self.scale, self.offset_y - y*self.scale

    def fit_view(self):
        self.window.update_idletasks()
        w, h = max(100, self.canvas.winfo_width()), max(100, self.canvas.winfo_height())
        x1, y1, x2, y2 = self.bounds; dx, dy = max(x2-x1, 1), max(y2-y1, 1)
        self.scale = min((w-50)/dx, (h-50)/dy)
        self.offset_x = (w-dx*self.scale)/2 - x1*self.scale
        self.offset_y = (h-dy*self.scale)/2 + y2*self.scale
        self.draw()

    def _zoom(self, sx, sy, factor):
        wx, wy = (sx-self.offset_x)/self.scale, (self.offset_y-sy)/self.scale
        self.scale = max(1e-8, min(self.scale*factor, 1e8))
        self.offset_x = sx-wx*self.scale; self.offset_y = sy+wy*self.scale
        self.draw()

    def _wheel(self, e): self._zoom(e.x, e.y, 1.15 if e.delta > 0 else 1/1.15)
    def _pan_start(self, e): self.pan_origin = (e.x, e.y, self.offset_x, self.offset_y)
    def _pan_move(self, e):
        if self.pan_origin:
            x, y, ox, oy = self.pan_origin; self.offset_x=ox+e.x-x; self.offset_y=oy+e.y-y; self.draw()

    @staticmethod
    def _point_segment_distance(p, a, b):
        dx, dy = b[0]-a[0], b[1]-a[1]
        if dx == dy == 0: return math.hypot(p[0]-a[0], p[1]-a[1])
        t=max(0,min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/(dx*dx+dy*dy)))
        return math.hypot(p[0]-(a[0]+t*dx),p[1]-(a[1]+t*dy))

    @staticmethod
    def _point_in_polygon(point, polygon):
        x, y = point
        inside = False
        j = len(polygon) - 1
        for i, (xi, yi) in enumerate(polygon):
            xj, yj = polygon[j]
            if ((yi > y) != (yj > y)) and (x < (xj-xi)*(y-yi)/(yj-yi+1e-30)+xi):
                inside = not inside
            j = i
        return inside

    def _click_map(self, e):
        if not self.items: return
        self._commit_current()
        x, y = (e.x-self.offset_x)/self.scale, (self.offset_y-e.y)/self.scale
        # Prefer a wall edge when the click is close to one; otherwise select the nearest contour.
        best_wall = (float("inf"), None, None)
        for wall in self.walls:
            for face in wall["faces"]:
                dist = self._point_segment_distance((x,y), face["a"], face["b"])
                if dist < best_wall[0]: best_wall = (dist, wall, face)
        threshold = max(0.03, 10/self.scale)
        if best_wall[1] is not None and best_wall[0] <= threshold:
            wall, face = best_wall[1], best_wall[2]
            self._activate(wall, str(face["index"]))
            self._sync_table_selection()
            return
        inside = [it for it in self.items if self._point_in_polygon((x, y), it["points"])]
        best = inside[0] if inside else min(self.items, key=lambda it: math.hypot(it["center"][0]-x, it["center"][1]-y))
        # Empty-space clicks should not unexpectedly select a distant contour.
        if not inside and math.hypot(best["center"][0]-x,best["center"][1]-y) > max(0.2, 30/self.scale): return
        self._activate(best, self.active_part if self.active_item is best else None)
        self._sync_table_selection()

    def draw(self):
        if not hasattr(self, "canvas"): return
        self.canvas.delete("all")
        for frame in getattr(self, "inline_frames", {}).values():
            frame.place_forget()
        if hasattr(self, "wall_frame"):
            self.wall_frame.place_forget()
        for item in self.items:
            pts=[self._screen(*p) for p in item["points"]]
            coords=[v for pt in pts for v in pt]
            active=item is self.active_item
            fill = ("#087d91" if active else "#29485b") if item["kind"] == "pylon" else ("#7755a5" if active else "#46404f")
            outline = "#fff176" if active else ("#4c9bd6" if item["kind"] == "pylon" else "#b18ad1")
            self.canvas.create_polygon(*coords, fill=fill, outline=outline, width=2 if active else 1)
            cx, cy=self._screen(*item["center"])
            self.canvas.create_text(cx,cy,text=item["label"],fill="#f2f2f2",font=("",9,"bold"))
            if item["kind"] == "wall":
                for face in item["faces"]:
                    a=self._screen(*face["a"]); b=self._screen(*face["b"])
                    is_face=active and self.active_part == str(face["index"])
                    if is_face:
                        self.canvas.create_line(*a,*b,fill="#ffdb4d",width=5)
                        mx,my=(a[0]+b[0])/2,(a[1]+b[1])/2
                        self.canvas.create_oval(mx-8,my-8,mx+8,my+8,fill="#ffdb4d",outline="")
                        self.canvas.create_text(mx,my-14,text=f"Г{face['index']}",fill="#ffdb4d",font=("",10,"bold"))
            elif active:
                if self.active_part == "A":
                    target=max(item["points"],key=lambda p: p[0]) if item.get("target_a",0) else item["points"][0]
                    self.canvas.create_oval(self._screen(*target)[0]-5,self._screen(*target)[1]-5,self._screen(*target)[0]+5,self._screen(*target)[1]+5,fill="#ffdb4d",outline="")
        if not self.items:
            self.canvas.create_text(30,30,anchor="nw",text="Не найдены корректные замкнутые контуры",fill="white")
        else:
            self._place_inline_editor()
