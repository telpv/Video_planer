import csv
import json
import math
import os
import site
import sqlite3
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
    user_site = Path(site.getusersitepackages())
    for folder in ("shiboken6", "PySide6"):
        dll_dir = user_site / folder
        if dll_dir.exists():
            os.add_dll_directory(str(dll_dir))
            os.environ["PATH"] = str(dll_dir) + os.pathsep + os.environ.get("PATH", "")
    os.environ["QT_PLUGIN_PATH"] = str(user_site / "PySide6" / "plugins")
    os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(
        user_site / "PySide6" / "plugins" / "platforms"
    )

import cv2
import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QIcon,
    QImage,
    QPainter,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsPixmapItem,
    QGraphicsPolygonItem,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cctv_gost_pdf import (
    GostCctvStampDialog,
    export_cctv_gost_pdf,
    install_ru_clipboard_fix,
)
from cctv_tools import (
    CCTV_TASK_PROFILES,
    DORI_THRESHOLDS,
    calc_dori_distances_m,
    calculate_storage_and_network,
    compute_fov_polygon,
    export_cctv_bom,
)

DB_NAME = str(APP_DIR / "cctv_hardware.db")


def detect_walls_from_image(
    image_path: str, min_thickness: int = 4, min_length: int = 35
) -> list[tuple[float, float, float, float]]:
    """Распознавание капитальных тёмных стен на плане с отсеиванием мебели и текста."""
    data = np.fromfile(image_path, dtype=np.uint8)
    img = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return []

    _, binary = cv2.threshold(img, 140, 255, cv2.THRESH_BINARY_INV)
    k = max(2, min_thickness)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    walls_mask = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)

    lines = cv2.HoughLinesP(
        walls_mask,
        rho=1,
        theta=np.pi / 180,
        threshold=30,
        minLineLength=min_length,
        maxLineGap=10,
    )
    if lines is None:
        return []
    return [
        (float(x1), float(y1), float(x2), float(y2))
        for x1, y1, x2, y2 in lines.reshape(-1, 4)
    ]


class DirectionHandleItem(QGraphicsEllipseItem):
    """Независимая ручка поворота направления камеры (не двигает саму камеру)."""

    def __init__(self, parent_cam: "CameraGraphicsItem"):
        super().__init__(-8, -8, 16, 16, parent=parent_cam)
        self.parent_cam = parent_cam
        self.setBrush(QBrush(QColor(255, 255, 255)))
        self.setPen(QPen(QColor(37, 99, 235), 2.5))
        self.setCursor(Qt.OpenHandCursor)
        self.setAcceptedMouseButtons(Qt.LeftButton)
        self.setZValue(50)
        self.setToolTip("Зажмите левую кнопку и потяните для поворота сектора")
        self._dragging = False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._dragging = True
            self.setCursor(Qt.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._dragging:
            # Переводим координаты курсора в систему координат родительской камеры
            pt_in_cam = self.parent_cam.mapFromScene(event.scenePos())
            if math.hypot(pt_in_cam.x(), pt_in_cam.y()) > 3.0:
                ang = math.degrees(math.atan2(pt_in_cam.y(), pt_in_cam.x()))
                self.parent_cam.azimuth_deg = ang % 360.0
                self.parent_cam.rebuild_fov_sectors()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.LeftButton:
            self._dragging = False
            self.setCursor(Qt.OpenHandCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CameraGraphicsItem(QGraphicsEllipseItem):
    """Значок IP-видеокамеры с 4 зонами DORI, обрезаемыми стенами (Raycasting)."""

    def __init__(
        self,
        x: float,
        y: float,
        cam_data: dict,
        azimuth_deg: float = 0.0,
        fov_deg: float | None = None,
        task_name: str = "",
        on_change_cb=None,
    ):
        super().__init__(-8, -8, 16, 16)
        self.setPos(x, y)
        self.cam_data = cam_data
        self.azimuth_deg = azimuth_deg
        self.fov_deg = float(fov_deg if fov_deg is not None else (cam_data.get("fov_deg") or 90.0))
        self.task_name = task_name
        self.on_change_cb = on_change_cb

        self.setBrush(QBrush(QColor(37, 99, 235)))
        self.setPen(QPen(Qt.white, 1.8))
        self.setFlags(
            QGraphicsEllipseItem.ItemIsMovable
            | QGraphicsEllipseItem.ItemIsSelectable
            | QGraphicsEllipseItem.ItemSendsGeometryChanges
        )
        self.setZValue(15)

        self.sector_items: dict[str, QGraphicsPolygonItem] = {}
        for key, _, _, rgba in reversed(DORI_THRESHOLDS):
            poly_it = QGraphicsPolygonItem(parent=self)
            poly_it.setBrush(QBrush(QColor(*rgba)))
            poly_it.setPen(QPen(QColor(rgba[0], rgba[1], rgba[2], 140), 0.8))
            poly_it.setAcceptedMouseButtons(Qt.NoButton)
            poly_it.setZValue(-1)
            self.sector_items[key] = poly_it

        self.axis_line = QGraphicsLineItem(0, 0, 35, 0, parent=self)
        self.axis_line.setPen(QPen(QColor(37, 99, 235), 1.5, Qt.DashLine))
        self.axis_line.setAcceptedMouseButtons(Qt.NoButton)
        self.axis_line.setZValue(12)

        self.handle = DirectionHandleItem(self)
        self.update_tooltip()

    def update_tooltip(self):
        self.setToolTip(
            f"{self.cam_data['vendor']} {self.cam_data['model']} ({self.cam_data['megapixels']} Мп)\n"
            f"Угол обзора: {self.fov_deg:.0f}° | Азимут: {self.azimuth_deg:.0f}°\n"
            f"Задача: {self.task_name}"
        )

    def rebuild_fov_sectors(self):
        scene = self.scene()
        ppm = getattr(scene, "pixels_per_meter", 20.0) if scene else 20.0
        walls = getattr(scene, "walls", []) if scene else []

        res_h = int(self.cam_data.get("res_h") or 2560)
        ir_m = float(self.cam_data.get("ir_range_m") or 30.0)
        dori_m = calc_dori_distances_m(res_h, self.fov_deg, ir_max_m=ir_m)

        ox, oy = self.pos().x(), self.pos().y()

        for key, _, _, _ in DORI_THRESHOLDS:
            rad_px = dori_m[key] * ppm
            pts_global = compute_fov_polygon(
                ox, oy, self.azimuth_deg, self.fov_deg, rad_px, walls, num_rays=56
            )
            poly_local = QPolygonF([QPointF(px - ox, py - oy) for px, py in pts_global])
            self.sector_items[key].setPolygon(poly_local)

        handle_dist = max(32.0, min(65.0, dori_m["recognition"] * ppm * 0.7))
        ang_rad = math.radians(self.azimuth_deg)
        self.axis_line.setLine(0, 0, math.cos(ang_rad) * handle_dist, math.sin(ang_rad) * handle_dist)
        self.handle.setPos(math.cos(ang_rad) * handle_dist, math.sin(ang_rad) * handle_dist)
        self.update_tooltip()

    def itemChange(self, change, value):
        if change == QGraphicsEllipseItem.ItemPositionHasChanged:
            self.rebuild_fov_sectors()
            if self.on_change_cb:
                self.on_change_cb()
        return super().itemChange(change, value)

class ZoomableGraphicsView(QGraphicsView):
    """Поле чертежа с масштабированием колёсиком мыши и перетаскиванием средней/правой кнопкой."""

    def __init__(self, scene: QGraphicsScene):
        super().__init__(scene)
        self.setRenderHint(QPainter.Antialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self._panning = False
        self._pan_start = QPointF()

    def wheelEvent(self, event):
        factor = 1.15 if event.angleDelta().y() > 0 else 1 / 1.15
        self.scale(factor, factor)

    def mousePressEvent(self, event):
        if event.button() in (Qt.MiddleButton, Qt.RightButton):
            if getattr(self.scene(), "mode", "") != "ZONE":
                self._panning = True
                self._pan_start = event.position()
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._panning:
            delta = event.position() - self._pan_start
            self._pan_start = event.position()
            self.horizontalScrollBar().setValue(
                int(self.horizontalScrollBar().value() - delta.x())
            )
            self.verticalScrollBar().setValue(
                int(self.verticalScrollBar().value() - delta.y())
            )
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._panning and event.button() in (Qt.MiddleButton, Qt.RightButton):
            self._panning = False
            self.setCursor(Qt.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CctvFloorScene(QGraphicsScene):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode = "CAM"  # CAM, WALL, ZONE, CALIBRATE
        self.current_cam_data: dict | None = None
        self.current_task_name = list(CCTV_TASK_PROFILES.keys())[0]
        self.override_fov_deg: float | None = None
        self.pixels_per_meter = 20.0

        self.start_point: QPointF | None = None
        self.temp_line: QGraphicsLineItem | None = None
        self.walls: list[dict] = []
        self.cam_items: list[CameraGraphicsItem] = []

        self.zone_points: list[QPointF] = []
        self.zone_poly_item: QGraphicsPolygonItem | None = None
        self.temp_zone_lines: list[QGraphicsLineItem] = []

        self.plan_pixmap_item: QGraphicsPixmapItem | None = None
        self.plan_path = ""
        self.on_update_callback = None
        self.on_scale_changed = None

    def mousePressEvent(self, event):
        pos = event.scenePos()
        if self.mode == "ZONE":
            if event.button() == Qt.LeftButton:
                self.zone_points.append(pos)
                if len(self.zone_points) > 1:
                    p_prev = self.zone_points[-2]
                    line = QGraphicsLineItem(p_prev.x(), p_prev.y(), pos.x(), pos.y())
                    line.setPen(QPen(QColor(168, 85, 247), 2, Qt.DashLine))
                    line.setZValue(8)
                    self.addItem(line)
                    self.temp_zone_lines.append(line)
                return
            elif event.button() == Qt.RightButton and len(self.zone_points) >= 3:
                self.finalize_zone_polygon()
                return

        if event.button() == Qt.LeftButton:
            if self.mode == "WALL":
                self.start_point = pos
                self.temp_line = QGraphicsLineItem(pos.x(), pos.y(), pos.x(), pos.y())
                self.temp_line.setPen(QPen(QColor(220, 38, 38), 4))
                self.temp_line.setFlag(QGraphicsLineItem.ItemIsSelectable, True)
                self.temp_line.setZValue(5)
                self.addItem(self.temp_line)
                return
            elif self.mode == "CALIBRATE":
                self.start_point = pos
                self.temp_line = QGraphicsLineItem(pos.x(), pos.y(), pos.x(), pos.y())
                self.temp_line.setPen(QPen(QColor(147, 51, 234), 2, Qt.DashDotLine))
                self.temp_line.setZValue(9)
                self.addItem(self.temp_line)
                return
            elif self.mode == "CAM" and self.current_cam_data:
                clicked = [
                    it
                    for it in self.items(pos)
                    if isinstance(it, (CameraGraphicsItem, DirectionHandleItem))
                ]
                if not clicked:
                    self.place_camera(pos.x(), pos.y(), self.current_cam_data)
                    self._placing_cam = self.cam_items[-1]
                    return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.mode == "ZONE" and len(self.zone_points) >= 3:
            self.finalize_zone_polygon()
            return
        super().mouseDoubleClickEvent(event)

    def finalize_zone_polygon(self):
        for ln in self.temp_zone_lines:
            self.removeItem(ln)
        self.temp_zone_lines.clear()

        if self.zone_poly_item:
            self.removeItem(self.zone_poly_item)

        poly = QPolygonF(self.zone_points)
        self.zone_poly_item = QGraphicsPolygonItem(poly)
        self.zone_poly_item.setPen(QPen(QColor(147, 51, 234), 3, Qt.DashLine))
        self.zone_poly_item.setBrush(QBrush(QColor(147, 51, 234, 15)))
        self.zone_poly_item.setFlag(QGraphicsPolygonItem.ItemIsSelectable, True)
        self.zone_poly_item.setZValue(4)
        self.addItem(self.zone_poly_item)
        self.zone_points.clear()

    def clear_zone_polygon(self):
        for ln in self.temp_zone_lines:
            self.removeItem(ln)
        self.temp_zone_lines.clear()
        self.zone_points.clear()
        if self.zone_poly_item:
            self.removeItem(self.zone_poly_item)
            self.zone_poly_item = None

    def mouseMoveEvent(self, event):
        if getattr(self, "_placing_cam", None) is not None:
            pos = event.scenePos()
            cam = self._placing_cam
            dx = pos.x() - cam.pos().x()
            dy = pos.y() - cam.pos().y()
            if math.hypot(dx, dy) > 4.0:
                cam.azimuth_deg = math.degrees(math.atan2(dy, dx)) % 360.0
                cam.rebuild_fov_sectors()
            return

        if self.start_point and self.temp_line:
            pos = event.scenePos()
            self.temp_line.setLine(
                self.start_point.x(), self.start_point.y(), pos.x(), pos.y()
            )
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if getattr(self, "_placing_cam", None) is not None and event.button() == Qt.LeftButton:
            self._placing_cam = None
            return

        if event.button() == Qt.LeftButton and self.start_point and self.temp_line:
            p1 = self.start_point
            p2 = event.scenePos()
            if self.mode == "WALL":
                if math.hypot(p2.x() - p1.x(), p2.y() - p1.y()) > 4:
                    self.walls.append(
                        {
                            "item": self.temp_line,
                            "x1": p1.x(),
                            "y1": p1.y(),
                            "x2": p2.x(),
                            "y2": p2.y(),
                        }
                    )
                    self.refresh_all_sectors()
                else:
                    self.removeItem(self.temp_line)
            elif self.mode == "CALIBRATE":
                dist_px = math.hypot(p2.x() - p1.x(), p2.y() - p1.y())
                self.removeItem(self.temp_line)
                if dist_px > 5:
                    meters, ok = QInputDialog.getDouble(
                        None,
                        "Калибровка масштаба",
                        "Длина отрезка в метрах:",
                        6.0,
                        0.2,
                        500.0,
                        2,
                    )
                    if ok and meters > 0:
                        self.pixels_per_meter = dist_px / meters
                        if self.on_scale_changed:
                            self.on_scale_changed(self.pixels_per_meter)
                        self.refresh_all_sectors()
            self.start_point = None
            self.temp_line = None
            if self.on_update_callback:
                self.on_update_callback()
            return
        super().mouseReleaseEvent(event)

    def add_wall_segment(self, x1: float, y1: float, x2: float, y2: float):
        line = QGraphicsLineItem(x1, y1, x2, y2)
        line.setPen(QPen(QColor(220, 38, 38), 4))
        line.setFlag(QGraphicsLineItem.ItemIsSelectable, True)
        line.setZValue(5)
        self.addItem(line)
        self.walls.append({"item": line, "x1": x1, "y1": y1, "x2": x2, "y2": y2})

    def place_camera(
        self,
        x: float,
        y: float,
        cam_data: dict,
        azimuth_deg: float = 0.0,
        fov_deg: float | None = None,
        task_name: str | None = None,
    ):
        t_name = task_name or self.current_task_name
        eff_fov = fov_deg if fov_deg is not None else self.override_fov_deg
        item = CameraGraphicsItem(
            x,
            y,
            cam_data,
            azimuth_deg=azimuth_deg,
            fov_deg=eff_fov,
            task_name=t_name,
            on_change_cb=self.on_update_callback,
        )
        self.addItem(item)
        item.rebuild_fov_sectors()
        self.cam_items.append(item)
        if self.on_update_callback:
            self.on_update_callback()

    def refresh_all_sectors(self):
        for cam in self.cam_items:
            cam.rebuild_fov_sectors()

    def delete_selected(self):
        changed = False
        for item in list(self.selectedItems()):
            if isinstance(item, CameraGraphicsItem):
                self.cam_items.remove(item)
                self.removeItem(item)
                changed = True
            elif isinstance(item, QGraphicsLineItem):
                self.walls = [w for w in self.walls if w["item"] != item]
                self.removeItem(item)
                changed = True
            elif item == self.zone_poly_item:
                self.clear_zone_polygon()
                changed = True
        if changed:
            self.refresh_all_sectors()
            if self.on_update_callback:
                self.on_update_callback()

    def clear_cameras(self):
        for item in list(self.cam_items):
            self.removeItem(item)
        self.cam_items.clear()

    def clear_walls(self):
        for w in list(self.walls):
            self.removeItem(w["item"])
        self.walls.clear()
        self.refresh_all_sectors()


class CctvPlannerApp(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("CCTV Проектировщик v1.0 (СОТ / DORI / МТС Бизнес + ГОСТ)")
        self.resize(1440, 910)

        icon_path = Path(getattr(sys, "_MEIPASS", APP_DIR)) / "cctv_icon.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.ensure_db()
        self.cam_catalog = self.load_hardware()
        self.init_ui()

    def ensure_db(self):
        conn = sqlite3.connect(DB_NAME)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cameras (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                vendor TEXT NOT NULL,
                model TEXT NOT NULL UNIQUE,
                form_factor TEXT,
                megapixels REAL,
                res_h INTEGER,
                lens_mm TEXT,
                fov_deg REAL,
                ir_range_m REAL,
                poe_standard TEXT,
                power_consumption_w REAL,
                price_rub REAL
            )
            """
        )
        cnt = conn.execute("SELECT COUNT(*) FROM cameras").fetchone()[0]
        if cnt == 0:
            seed = [
                ("МТС Бизнес", "МТС Купольная 2Мп (внутр.)", "Купольная", 2.0, 1920, "2.8 мм", 102.0, 20.0, "802.3af", 5.5, 5900),
                ("МТС Бизнес", "МТС Купольная 4Мп (внутр. + звук)", "Купольная", 4.0, 2560, "2.8 мм", 100.0, 30.0, "802.3af", 6.5, 7900),
                ("МТС Бизнес", "МТС Цилиндрическая 4Мп (улица IP67)", "Цилиндрическая", 4.0, 2560, "2.8 мм", 98.0, 40.0, "802.3af", 8.0, 8900),
                ("МТС Бизнес", "МТС Варифокальная 4Мп (2.7-13.5мм)", "Варифокальная", 4.0, 2560, "2.7-13.5 мм", 55.0, 50.0, "802.3af", 10.5, 13500),
                ("МТС Бизнес", "МТС Поворотная PTZ 4Мп (25x зум)", "PTZ", 4.0, 2560, "4.8-120 мм", 35.0, 100.0, "802.3at", 18.0, 34900),
                ("HiWatch", "DS-I400(D) (2.8 мм)", "Цилиндрическая", 4.0, 2560, "2.8 мм", 98.0, 30.0, "802.3af", 6.0, 6800),
                ("Dahua", "DH-IPC-HDW2449T-S-IL (2.8 мм)", "Купольная", 4.0, 2560, "2.8 мм", 95.0, 30.0, "802.3af", 7.2, 9400),
                ("Trassir", "TR-D2151IR3 v2 (2.8 мм, 5Мп)", "Цилиндрическая", 5.0, 2592, "2.8 мм", 96.0, 30.0, "802.3af", 7.5, 10200),
            ]
            conn.executemany(
                "INSERT OR IGNORE INTO cameras VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?)",
                seed,
            )
        conn.commit()
        conn.close()

    def load_hardware(self) -> list[dict]:
        conn = sqlite3.connect(DB_NAME)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT * FROM cameras ORDER BY vendor, model").fetchall()
        conn.close()
        return [dict(r) for r in rows]

    def init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)

        sidebar = QVBoxLayout()
        sidebar.setAlignment(Qt.AlignTop)

        # 1. План и проект
        row_file = QHBoxLayout()
        btn_plan = QPushButton("План (файл)")
        btn_plan.clicked.connect(self.load_floor_plan)
        btn_paste = QPushButton("Из буфера")
        btn_paste.clicked.connect(self.paste_floor_plan)
        btn_save = QPushButton("Сохранить")
        btn_save.clicked.connect(self.save_project)
        btn_open = QPushButton("Открыть")
        btn_open.clicked.connect(self.open_project)
        for b in (btn_plan, btn_paste, btn_save, btn_open):
            row_file.addWidget(b)
        sidebar.addLayout(row_file)

        # 2. Автопоиск стен
        sidebar.addWidget(QLabel("<b>1. Стены и слепые зоны (CV):</b>"))
        row_cv = QHBoxLayout()
        self.cv_thick_spin = QSpinBox()
        self.cv_thick_spin.setRange(2, 12)
        self.cv_thick_spin.setValue(4)
        self.cv_thick_spin.setPrefix("Толщ: ")
        self.cv_thick_spin.setSuffix(" пикс")
        btn_detect = QPushButton("Найти стены на плане")
        btn_detect.clicked.connect(self.run_wall_detection)
        row_cv.addWidget(self.cv_thick_spin)
        row_cv.addWidget(btn_detect)
        sidebar.addLayout(row_cv)

        # 3. Целевая задача DORI и угол обзора
        sidebar.addWidget(QLabel("<b>2. Задача наблюдения (ГОСТ / DORI):</b>"))
        self.task_combo = QComboBox()
        self.task_combo.addItems(list(CCTV_TASK_PROFILES.keys()))
        self.task_combo.currentTextChanged.connect(self.on_task_changed)
        sidebar.addWidget(self.task_combo)

        self.task_hint_lbl = QLabel("Рекомендация: FOV 55°, 25 к/с, WDR >= 120 дБ")
        self.task_hint_lbl.setStyleSheet("color: #334155; font-size: 11px;")
        sidebar.addWidget(self.task_hint_lbl)

        row_fov = QHBoxLayout()
        self.fov_override_cb = QCheckBox("Свой угол FOV:")
        self.fov_spin = QDoubleSpinBox()
        self.fov_spin.setRange(10.0, 160.0)
        self.fov_spin.setValue(55.0)
        self.fov_spin.setSuffix(" °")
        self.fov_override_cb.toggled.connect(self.on_fov_override_changed)
        self.fov_spin.valueChanged.connect(self.on_fov_override_changed)
        row_fov.addWidget(self.fov_override_cb)
        row_fov.addWidget(self.fov_spin)
        sidebar.addLayout(row_fov)
        # 4. Архив, кодек и архитектура (Локальный NVR / Облако МТС)
        sidebar.addWidget(QLabel("<b>3. Архив и архитектура (NVR / МТС Облако):</b>"))
        self.arch_combo = QComboBox()
        self.arch_combo.addItems(
            [
                "Локальный NVR + HDD (автоподбор)",
                "Облачное видеонаблюдение МТС Бизнес",
            ]
        )
        self.arch_combo.currentIndexChanged.connect(self.update_bom)
        sidebar.addWidget(self.arch_combo)

        row_arch = QHBoxLayout()
        row_arch.addWidget(QLabel("Архив:"))
        self.days_spin = QSpinBox()
        self.days_spin.setRange(1, 365)
        self.days_spin.setValue(14)
        self.days_spin.setSuffix(" сут.")
        self.days_spin.valueChanged.connect(self.update_bom)
        row_arch.addWidget(self.days_spin)

        row_arch.addWidget(QLabel("Кодек:"))
        self.codec_combo = QComboBox()
        self.codec_combo.addItems(["H.265", "H.265+", "H.264"])
        self.codec_combo.currentTextChanged.connect(self.update_bom)
        row_arch.addWidget(self.codec_combo)
        sidebar.addLayout(row_arch)

        # 5. Каталог камер и авторасстановка
        sidebar.addWidget(QLabel("<b>4. Оборудование и авторасстановка:</b>"))
        self.cam_combo = QComboBox()
        self.refresh_cam_combo()
        self.cam_combo.currentIndexChanged.connect(
            lambda i: setattr(self.scene, "current_cam_data", self.cam_combo.itemData(i))
        )
        sidebar.addWidget(self.cam_combo)

        row_db = QHBoxLayout()
        btn_add_cam = QPushButton("+ Камера")
        btn_add_cam.clicked.connect(lambda: self.open_cam_dialog(edit_data=None))
        btn_edit_cam = QPushButton("Редакт.")
        btn_edit_cam.clicked.connect(self.edit_selected_cam)
        btn_del_cam = QPushButton("Удалить")
        btn_del_cam.clicked.connect(self.delete_selected_cam)
        btn_imp_cam = QPushButton("Импорт")
        btn_imp_cam.clicked.connect(self.import_cameras_dialog)
        for b in (btn_add_cam, btn_edit_cam, btn_del_cam, btn_imp_cam):
            row_db.addWidget(b)
        sidebar.addLayout(row_db)

        btn_auto = QPushButton("Авторасстановка камер под задачу")
        btn_auto.setStyleSheet(
            "background-color: #2563eb; color: white; font-weight: bold; padding: 6px;"
        )
        btn_auto.clicked.connect(self.run_auto_placement)
        sidebar.addWidget(btn_auto)

        # 6. Спецификация и бюджет
        sidebar.addWidget(QLabel("<b>5. Расчёт потока, архива и сметы:</b>"))
        self.status_lbl = QLabel("Поток: 0 Мбит/с | Архив: 0 ТБ | PoE: 0 Вт")
        self.status_lbl.setWordWrap(True)
        sidebar.addWidget(self.status_lbl)

        self.bom_table = QTableWidget(0, 3)
        self.bom_table.setHorizontalHeaderLabels(["Позиция", "Кол-во", "Сумма, ₽"])
        sidebar.addWidget(self.bom_table)

        self.total_lbl = QLabel("<b>Итого (с кабелем и монтажом ~15%): 0 ₽</b>")
        sidebar.addWidget(self.total_lbl)

        row_exp = QHBoxLayout()
        btn_xlsx = QPushButton("Смета Excel/CSV")
        btn_xlsx.clicked.connect(self.export_bom_dialog)
        btn_pdf = QPushButton("Проект по ГОСТ (PDF)")
        btn_pdf.clicked.connect(self.export_pdf)
        row_exp.addWidget(btn_xlsx)
        row_exp.addWidget(btn_pdf)
        sidebar.addLayout(row_exp)

        # Правая часть: Верхняя панель + Чертеж / Экспликация
        right_panel = QVBoxLayout()
        self.scene = CctvFloorScene()
        self.scene.on_update_callback = self.update_bom
        self.scene.on_scale_changed = lambda ppm: self.scale_lbl.setText(
            f"Масштаб: 1 м = {ppm:.1f} пикс."
        )
        if self.cam_catalog:
            self.scene.current_cam_data = self.cam_catalog[0]

        self.view = ZoomableGraphicsView(self.scene)
        right_panel.addLayout(self.build_plan_toolbar())

        self.tabs = QTabWidget()
        self.tabs.addTab(self.view, "Графический план (Сектора DORI)")
        self.init_room_table_tab()
        right_panel.addWidget(self.tabs)

        root.addLayout(sidebar, 1)
        root.addLayout(right_panel, 3)

    def build_plan_toolbar(self) -> QHBoxLayout:
        bar = QHBoxLayout()
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)

        modes = [
            ("Установка камеры", "CAM"),
            ("Рисовать стены", "WALL"),
            ("Граница зоны (Полигон)", "ZONE"),
            ("Масштаб (линейка)", "CALIBRATE"),
        ]
        for idx, (label, mode_code) in enumerate(modes):
            btn = QPushButton(label)
            btn.setCheckable(True)
            if idx == 0:
                btn.setChecked(True)
            btn.clicked.connect(lambda _, m=mode_code: self.set_scene_mode(m))
            self.mode_group.addButton(btn, idx)
            bar.addWidget(btn)

        btn_clear_zone = QPushButton("Сброс зоны")
        btn_clear_zone.clicked.connect(self.scene.clear_zone_polygon)
        bar.addWidget(btn_clear_zone)

        btn_clear_walls = QPushButton("Очистить стены")
        btn_clear_walls.clicked.connect(self.scene.clear_walls)
        bar.addWidget(btn_clear_walls)

        btn_zoom_in = QPushButton("Зум +")
        btn_zoom_in.clicked.connect(lambda: self.view.scale(1.2, 1.2))
        btn_zoom_out = QPushButton("Зум -")
        btn_zoom_out.clicked.connect(lambda: self.view.scale(1 / 1.2, 1 / 1.2))
        bar.addWidget(btn_zoom_in)
        bar.addWidget(btn_zoom_out)

        self.scale_lbl = QLabel("Масштаб: 1 м = 20.0 пикс.")
        bar.addWidget(self.scale_lbl)
        return bar

    def set_scene_mode(self, mode_code: str):
        self.scene.mode = mode_code
        if mode_code == "ZONE":
            QMessageBox.information(
                self,
                "Граница расчётной зоны",
                "Кликайте левой кнопкой мыши по углам нужной области.\n"
                "Для замыкания контура нажмите правую кнопку мыши или сделайте двойной клик.",
            )

    def on_task_changed(self, task_name: str):
        self.scene.current_task_name = task_name
        prof = CCTV_TASK_PROFILES.get(task_name, {})
        rec_fov = prof.get("rec_fov", 85.0)
        rec_fps = prof.get("rec_fps", 20)
        wdr_txt = prof.get("wdr", "")
        self.task_hint_lbl.setText(f"Рекомендация: FOV {rec_fov:.0f}°, {rec_fps} к/с, {wdr_txt}")
        if not self.fov_override_cb.isChecked():
            self.fov_spin.setValue(rec_fov)

    def on_fov_override_changed(self):
        if self.fov_override_cb.isChecked():
            self.scene.override_fov_deg = self.fov_spin.value()
        else:
            self.scene.override_fov_deg = None

    def run_wall_detection(self):
        if not self.scene.plan_path or not Path(self.scene.plan_path).exists():
            QMessageBox.warning(
                self, "Автопоиск стен", "Сначала загрузите план или вставьте его из буфера."
            )
            return

        segs = detect_walls_from_image(
            self.scene.plan_path,
            min_thickness=self.cv_thick_spin.value(),
            min_length=35,
        )
        if not segs:
            QMessageBox.information(
                self,
                "Автопоиск стен",
                "Капитальные стены не найдены. Попробуйте уменьшить параметр толщины.",
            )
            return

        poly = (
            self.scene.zone_poly_item.polygon() if self.scene.zone_poly_item else None
        )
        added = 0
        for x1, y1, x2, y2 in segs:
            if poly is not None:
                mid = QPointF((x1 + x2) / 2.0, (y1 + y2) / 2.0)
                if not poly.containsPoint(mid, Qt.OddEvenFill):
                    continue
            self.scene.add_wall_segment(x1, y1, x2, y2)
            added += 1

        self.scene.refresh_all_sectors()
        QMessageBox.information(
            self,
            "Автопоиск завершён",
            f"Распознано отрезков стен: {added}.\nСектора камер автоматически обрезаны по стенам.",
        )

    def run_auto_placement(self):
        if not self.scene.current_cam_data:
            return
        if self.scene.cam_items:
            ans = QMessageBox.question(
                self,
                "Авторасстановка камер",
                "Заменить уже расставленные камеры на схеме?",
            )
            if ans != QMessageBox.Yes:
                return
            self.scene.clear_cameras()

        poly = (
            self.scene.zone_poly_item.polygon() if self.scene.zone_poly_item else None
        )
        if poly is not None:
            bounds = poly.boundingRect()
        elif self.scene.walls:
            xs = [w["x1"] for w in self.scene.walls] + [w["x2"] for w in self.scene.walls]
            ys = [w["y1"] for w in self.scene.walls] + [w["y2"] for w in self.scene.walls]
            from PySide6.QtCore import QRectF

            bounds = QRectF(min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))
        elif self.scene.plan_pixmap_item:
            bounds = self.scene.plan_pixmap_item.boundingRect()
        else:
            from PySide6.QtCore import QRectF

            bounds = QRectF(0, 0, 600, 400)

        cam = self.scene.current_cam_data
        task_name = self.task_combo.currentText()
        prof = CCTV_TASK_PROFILES.get(task_name, {})
        ppm_target = prof.get("ppm_target", 62.0)
        eff_fov = (
            self.fov_spin.value()
            if self.fov_override_cb.isChecked()
            else float(cam.get("fov_deg") or prof.get("rec_fov", 85.0))
        )

        # Рассчитываем рабочую дальность сектора под целевой критерий DORI
        fov_rad = math.radians(max(10.0, min(160.0, eff_fov)))
        res_h = int(cam.get("res_h") or 2560)
        work_dist_m = res_h / (ppm_target * 2.0 * math.tan(fov_rad / 2.0))
        work_dist_m = max(3.5, min(work_dist_m, float(cam.get("ir_range_m") or 30.0)))

        step_px = max(40.0, work_dist_m * self.scene.pixels_per_meter * 1.15)
        cols = max(1, int(math.ceil(bounds.width() / step_px)))
        rows = max(1, int(math.ceil(bounds.height() / step_px)))

        placed = 0
        for r in range(rows):
            for c in range(cols):
                px = bounds.left() + (c + 0.2) * (bounds.width() / cols)
                py = bounds.top() + (r + 0.2) * (bounds.height() / rows)
                if poly is not None and not poly.containsPoint(
                    QPointF(px, py), Qt.OddEvenFill
                ):
                    continue
                cx_cell = bounds.left() + (c + 0.6) * (bounds.width() / cols)
                cy_cell = bounds.top() + (r + 0.6) * (bounds.height() / rows)
                az = math.degrees(math.atan2(cy_cell - py, cx_cell - px)) % 360.0
                self.scene.place_camera(
                    px, py, cam, azimuth_deg=az, fov_deg=eff_fov, task_name=task_name
                )
                placed += 1

        if placed == 0 and poly is not None:
            center = poly.boundingRect().center()
            self.scene.place_camera(
                center.x(),
                center.y(),
                cam,
                azimuth_deg=45.0,
                fov_deg=eff_fov,
                task_name=task_name,
            )

    def init_room_table_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.room_table = QTableWidget(0, 4)
        self.room_table.setHorizontalHeaderLabels(
            ["Зона / Помещение", "Площадь, м²", "Задача (DORI)", "Камер (ручн.)"]
        )
        layout.addWidget(self.room_table)

        btns = QHBoxLayout()
        btn_add_row = QPushButton("+ Добавить зону")
        btn_add_row.clicked.connect(self.add_room_row)
        btn_calc_rooms = QPushButton("Рассчитать камеры по таблице")
        btn_calc_rooms.clicked.connect(self.calc_from_room_table)
        btns.addWidget(btn_add_row)
        btns.addWidget(btn_calc_rooms)
        layout.addLayout(btns)

        self.tabs.addTab(tab, "Табличный ввод (Экспликация)")

    def add_room_row(self):
        r = self.room_table.rowCount()
        self.room_table.insertRow(r)
        self.room_table.setItem(r, 0, QTableWidgetItem(f"Зона {r + 1}"))
        self.room_table.setItem(r, 1, QTableWidgetItem("50"))
        self.room_table.setItem(r, 2, QTableWidgetItem("Наблюдение (62 пикс/м)"))
        self.room_table.setItem(r, 3, QTableWidgetItem("0"))

    def calc_from_room_table(self):
        if not self.scene.current_cam_data:
            return
        total_cams = 0
        for r in range(self.room_table.rowCount()):
            try:
                area = float(self.room_table.item(r, 1).text().replace(",", "."))
                manual_cnt = int(self.room_table.item(r, 3).text())
                if manual_cnt > 0:
                    total_cams += manual_cnt
                elif area > 0:
                    total_cams += max(1, math.ceil(area / 45.0))
            except Exception:
                continue

        if total_cams <= 0:
            QMessageBox.warning(self, "Таблица", "Добавьте хотя бы одну зону с площадью > 0.")
            return

        self.scene.clear_cameras()
        cam = self.scene.current_cam_data
        for idx in range(total_cams):
            col = idx % 5
            row = idx // 5
            self.scene.place_camera(60 + col * 90, 60 + row * 90, cam, azimuth_deg=45.0)
        self.tabs.setCurrentIndex(0)
        QMessageBox.information(
            self, "Расчёт по таблице", f"Размещено камер по экспликации: {total_cams} шт."
        )

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.scene.delete_selected()
        elif (event.modifiers() & Qt.ControlModifier) and (
            event.key() == Qt.Key_V or event.text() in ("v", "V", "м", "М")
        ):
            self.paste_floor_plan()
            return
        super().keyPressEvent(event)

    def refresh_cam_combo(self):
        self.cam_combo.clear()
        for c in self.cam_catalog:
            self.cam_combo.addItem(
                f"{c['vendor']} {c['model']} ({c['megapixels']}Мп, FOV {c['fov_deg']:.0f}°, {c['price_rub']:,.0f} ₽)",
                c,
            )
        if not self.cam_catalog:
            self.scene.current_cam_data = None

    def _set_plan_image(self, pix: QPixmap, path: str):
        self.scene.clear()
        self.scene.walls.clear()
        self.scene.cam_items.clear()
        self.scene.zone_points.clear()
        self.scene.temp_zone_lines.clear()
        self.scene.zone_poly_item = None
        self.scene.plan_path = path
        self.scene.plan_pixmap_item = self.scene.addPixmap(pix)
        self.scene.plan_pixmap_item.setZValue(0)
        self.scene.setSceneRect(0, 0, pix.width(), pix.height())
        self.view.fitInView(self.scene.plan_pixmap_item, Qt.KeepAspectRatio)
        self.update_bom()

    def load_floor_plan(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Выберите план этажа", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)"
        )
        if not path:
            return
        data = np.fromfile(path, dtype=np.uint8)
        img_bgr = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img_bgr is None:
            QMessageBox.critical(self, "Ошибка", f"Не удалось прочитать файл:\n{path}")
            return
        img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
        h, w, ch = img_rgb.shape
        qimg = QImage(img_rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()
        self._set_plan_image(QPixmap.fromImage(qimg), path)

    def paste_floor_plan(self):
        qimg = QApplication.clipboard().image()
        if qimg.isNull():
            QMessageBox.warning(
                self, "Буфер пуст", "Сделайте скриншот (Win+Shift+S) или скопируйте план."
            )
            return
        temp_path = str(APP_DIR / "clipboard_cctv_plan.png")
        qimg.save(temp_path, "PNG")
        self._set_plan_image(QPixmap.fromImage(qimg), temp_path)
    def edit_selected_cam(self):
        cam = self.cam_combo.currentData()
        if not cam:
            QMessageBox.warning(self, "Редактирование", "Выберите модель камеры из списка.")
            return
        self.open_cam_dialog(edit_data=cam)

    def delete_selected_cam(self):
        cam = self.cam_combo.currentData()
        if not cam:
            return
        ans = QMessageBox.question(
            self,
            "Удаление камеры",
            f"Удалить модель «{cam['vendor']} {cam['model']}» из справочника?",
        )
        if ans != QMessageBox.Yes:
            return
        conn = sqlite3.connect(DB_NAME)
        conn.execute("DELETE FROM cameras WHERE id = ?", (cam["id"],))
        conn.commit()
        conn.close()
        self.cam_catalog = self.load_hardware()
        self.refresh_cam_combo()

    def open_cam_dialog(self, edit_data: dict | None = None):
        is_edit = edit_data is not None
        dlg = QDialog(self)
        dlg.setWindowTitle("Редактировать камеру" if is_edit else "Добавить камеру в базу")
        dlg.setMinimumWidth(350)
        form = QFormLayout(dlg)

        vendor = QLineEdit(edit_data["vendor"] if is_edit else "МТС Бизнес")
        model = QLineEdit(edit_data["model"] if is_edit else "")
        ff = QComboBox()
        ff.setEditable(True)
        ff.addItems(["Купольная", "Цилиндрическая", "Варифокальная", "PTZ", "Кубическая"])
        if is_edit and edit_data.get("form_factor"):
            ff.setCurrentText(str(edit_data["form_factor"]))

        mp = QDoubleSpinBox()
        mp.setRange(1.0, 32.0)
        mp.setValue(float(edit_data["megapixels"]) if is_edit else 4.0)
        mp.setSuffix(" Мп")

        res_h = QSpinBox()
        res_h.setRange(640, 8192)
        res_h.setValue(int(edit_data["res_h"]) if is_edit else 2560)
        res_h.setSuffix(" пикс")

        lens = QLineEdit(edit_data["lens_mm"] if is_edit else "2.8 мм")
        fov = QDoubleSpinBox()
        fov.setRange(5.0, 175.0)
        fov.setValue(float(edit_data["fov_deg"]) if is_edit else 98.0)
        fov.setSuffix(" °")

        ir_m = QDoubleSpinBox()
        ir_m.setRange(0.0, 300.0)
        ir_m.setValue(float(edit_data["ir_range_m"]) if is_edit else 30.0)
        ir_m.setSuffix(" м")

        poe = QLineEdit(edit_data["poe_standard"] if is_edit else "802.3af")
        watts = QDoubleSpinBox()
        watts.setRange(1.0, 120.0)
        watts.setValue(float(edit_data["power_consumption_w"]) if is_edit else 7.5)
        watts.setSuffix(" Вт")

        price = QDoubleSpinBox()
        price.setRange(0.0, 5000000.0)
        price.setSingleStep(500.0)
        price.setValue(float(edit_data["price_rub"]) if is_edit else 8900.0)
        price.setSuffix(" ₽")

        for lbl, w in [
            ("Производитель:", vendor),
            ("Модель:", model),
            ("Корпус:", ff),
            ("Разрешение:", mp),
            ("Ширина кадра:", res_h),
            ("Объектив:", lens),
            ("Угол обзора (FOV):", fov),
            ("ИК-подсветка:", ir_m),
            ("Питание PoE:", poe),
            ("Потребление:", watts),
            ("Цена:", price),
        ]:
            form.addRow(lbl, w)

        btn_ok = QPushButton("Сохранить")
        btn_ok.setStyleSheet("background-color: #16a34a; color: white; font-weight: bold; padding: 6px;")
        btn_ok.clicked.connect(dlg.accept)
        form.addRow(btn_ok)

        if dlg.exec() == QDialog.Accepted:
            v_txt, m_txt = vendor.text().strip(), model.text().strip()
            if not v_txt or not m_txt:
                return
            params = (
                v_txt,
                m_txt,
                ff.currentText().strip(),
                mp.value(),
                res_h.value(),
                lens.text().strip(),
                fov.value(),
                ir_m.value(),
                poe.text().strip(),
                watts.value(),
                price.value(),
            )
            conn = sqlite3.connect(DB_NAME)
            if is_edit:
                conn.execute(
                    """
                    UPDATE cameras SET vendor=?, model=?, form_factor=?, megapixels=?, res_h=?,
                    lens_mm=?, fov_deg=?, ir_range_m=?, poe_standard=?, power_consumption_w=?, price_rub=?
                    WHERE id=?
                    """,
                    (*params, edit_data["id"]),
                )
            else:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO cameras
                    (vendor, model, form_factor, megapixels, res_h, lens_mm, fov_deg, ir_range_m, poe_standard, power_consumption_w, price_rub)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    params,
                )
            conn.commit()
            conn.close()
            self.cam_catalog = self.load_hardware()
            self.refresh_cam_combo()

    def import_cameras_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Импорт прайса камер", "", "Таблицы (*.csv *.xlsx)"
        )
        if not path:
            return
        rows_raw: list[dict] = []
        p = Path(path)
        if p.suffix.lower() == ".xlsx":
            import openpyxl

            wb = openpyxl.load_workbook(p, data_only=True)
            ws = wb.active
            headers = [str(c.value or "").strip().lower() for c in ws[1]]
            for row in ws.iter_rows(min_row=2, values_only=True):
                rows_raw.append(dict(zip(headers, row)))
        else:
            with p.open("r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f, delimiter=";")
                for r in reader:
                    rows_raw.append({k.strip().lower(): v for k, v in r.items() if k})

        conn = sqlite3.connect(DB_NAME)
        added = 0
        for r in rows_raw:
            vendor = str(r.get("vendor") or r.get("производитель") or "").strip()
            model = str(r.get("model") or r.get("модель") or "").strip()
            if not vendor or not model:
                continue
            mp_val = float(str(r.get("megapixels") or r.get("мп") or 4.0).replace(",", "."))
            res_w = int(float(r.get("res_h") or (1920 if mp_val <= 2.1 else 2560)))
            fov_val = float(str(r.get("fov_deg") or r.get("угол") or 90.0).replace(",", "."))
            ir_val = float(str(r.get("ir_range_m") or r.get("ик") or 30.0).replace(",", "."))
            w_val = float(str(r.get("power_consumption_w") or r.get("ватт") or 7.5).replace(",", "."))
            pr_val = float(str(r.get("price_rub") or r.get("цена") or 0.0).replace(",", "."))
            conn.execute(
                """
                INSERT OR REPLACE INTO cameras
                (vendor, model, form_factor, megapixels, res_h, lens_mm, fov_deg, ir_range_m, poe_standard, power_consumption_w, price_rub)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)
                """,
                (vendor, model, "IP-камера", mp_val, res_w, "2.8 мм", fov_val, ir_val, "802.3af", w_val, pr_val),
            )
            added += 1
        conn.commit()
        conn.close()
        self.cam_catalog = self.load_hardware()
        self.refresh_cam_combo()
        QMessageBox.information(self, "Импорт завершён", f"Загружено моделей камер: {added}")

    def collect_bom_rows(self) -> tuple[list[dict], float, dict]:
        summary: dict[str, dict] = {}
        cams_for_calc = []
        for it in self.scene.cam_items:
            c = it.cam_data
            prof = CCTV_TASK_PROFILES.get(it.task_name, {})
            cams_for_calc.append({**c, "fps": prof.get("rec_fps", 20)})
            name = f"{c['vendor']} {c['model']}"
            if name not in summary:
                summary[name] = {
                    "name": name,
                    "count": 0,
                    "price": float(c.get("price_rub") or 0.0),
                    "total": 0.0,
                }
            summary[name]["count"] += 1
            summary[name]["total"] = summary[name]["count"] * summary[name]["price"]

        is_cloud = self.arch_combo.currentIndex() == 1
        mode_code = "MTS_CLOUD" if is_cloud else "LOCAL_NVR"
        calc = calculate_storage_and_network(
            cams_for_calc,
            archive_days=self.days_spin.value(),
            codec=self.codec_combo.currentText(),
            storage_mode=mode_code,
        )
        calc["codec"] = self.codec_combo.currentText()
        calc["ppm"] = self.scene.pixels_per_meter

        rows = list(summary.values())
        cam_cnt = calc["cam_count"]
        if cam_cnt > 0:
            # PoE-коммутатор
            ports = 4 if cam_cnt <= 4 else (8 if cam_cnt <= 8 else (16 if cam_cnt <= 16 else 24))
            sw_price = {4: 6900.0, 8: 11500.0, 16: 21000.0, 24: 32000.0}[ports]
            rows.append(
                {
                    "name": f"Коммутатор PoE {ports} портов (бюджет {calc['poe_budget_rec_w']:.0f} Вт)",
                    "count": 1,
                    "price": sw_price,
                    "total": sw_price,
                }
            )
            if is_cloud:
                # Облачный сервис МТС Бизнес (оценка подписки на 1 мес. с архивом)
                sub_price = 550.0 if self.days_spin.value() <= 7 else (850.0 if self.days_spin.value() <= 14 else 1290.0)
                rows.append(
                    {
                        "name": f"Подписка «МТС Бизнес Видеонаблюдение» (архив {self.days_spin.value()} сут., 1 мес.)",
                        "count": cam_cnt,
                        "price": sub_price,
                        "total": cam_cnt * sub_price,
                    }
                )
            else:
                # Локальный NVR + HDD
                ch = calc["nvr_channels"]
                nvr_price = {4: 9500.0, 8: 14500.0, 16: 23900.0, 32: 38000.0}[ch]
                rows.append(
                    {
                        "name": f"Сетевой видеорегистратор NVR {ch} каналов (4K / H.265)",
                        "count": 1,
                        "price": nvr_price,
                        "total": nvr_price,
                    }
                )
                hdd_units = max(1, math.ceil(calc["storage_tb"] / 4.0))
                rows.append(
                    {
                        "name": f"Жёсткий диск для видеонаблюдения 4 ТБ (расчёт {calc['storage_tb']} ТБ)",
                        "count": hdd_units,
                        "price": 11800.0,
                        "total": hdd_units * 11800.0,
                    }
                )

            hdd_units = max(1, math.ceil(calc["storage_tb"] / 4.0))
            rows.append(
                {
                    "name": f"Жёсткий диск для видеонаблюдения 4 ТБ (расчёт {calc['storage_tb']} ТБ)",
                    "count": hdd_units,
                    "price": 11800.0,
                    "total": hdd_units * 11800.0,
                }
            )

        raw_sum = sum(r["total"] for r in rows)
        return rows, raw_sum * 1.15, calc

    def update_bom(self):
        rows, total_margin, calc = self.collect_bom_rows()
        self.bom_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            self.bom_table.setItem(i, 0, QTableWidgetItem(r["name"]))
            self.bom_table.setItem(i, 1, QTableWidgetItem(str(r["count"])))
            self.bom_table.setItem(i, 2, QTableWidgetItem(f"{r['total']:,.0f}"))

        self.status_lbl.setText(
            f"Поток: <b>{calc['total_mbps']} Мбит/с</b> (канал ≥ {calc['upload_channel_rec_mbps']} Мбит/с) | "
            f"Архив: <b>{calc['storage_tb']} ТБ</b> | PoE: <b>{calc['total_poe_w']} Вт</b>"
        )
        self.total_lbl.setText(f"<b>Итого (с кабелем и монтажом ~15%): {total_margin:,.0f} ₽</b>")

    def save_project(self):
        path, _ = QFileDialog.getSaveFileName(self, "Сохранить проект СОТ", "cctv_project.json", "JSON (*.json)")
        if not path:
            return
        zone_pts = []
        if self.scene.zone_poly_item:
            poly = self.scene.zone_poly_item.polygon()
            zone_pts = [[poly.at(i).x(), poly.at(i).y()] for i in range(poly.count())]

        data = {
            "plan_path": self.scene.plan_path,
            "ppm": self.scene.pixels_per_meter,
            "days": self.days_spin.value(),
            "codec": self.codec_combo.currentText(),
            "arch": self.arch_combo.currentIndex(),
            "zone": zone_pts,
            "walls": [{"x1": w["x1"], "y1": w["y1"], "x2": w["x2"], "y2": w["y2"]} for w in self.scene.walls],
            "cameras": [
                {
                    "x": it.pos().x(),
                    "y": it.pos().y(),
                    "azimuth": it.azimuth_deg,
                    "fov": it.fov_deg,
                    "task": it.task_name,
                    "cam_data": it.cam_data,
                }
                for it in self.scene.cam_items
            ],
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def open_project(self):
        path, _ = QFileDialog.getOpenFileName(self, "Открыть проект СОТ", "", "JSON (*.json)")
        if not path:
            return
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.scene.clear()
        self.scene.walls.clear()
        self.scene.cam_items.clear()
        self.scene.zone_points.clear()
        self.scene.temp_zone_lines.clear()
        self.scene.zone_poly_item = None

        if data.get("plan_path") and Path(data["plan_path"]).exists():
            img_data = np.fromfile(data["plan_path"], dtype=np.uint8)
            img_bgr = cv2.imdecode(img_data, cv2.IMREAD_COLOR)
            if img_bgr is not None:
                img_rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
                h, w, ch = img_rgb.shape
                qimg = QImage(img_rgb.data, w, h, ch * w, QImage.Format_RGB888).copy()
                self._set_plan_image(QPixmap.fromImage(qimg), data["plan_path"])

        self.scene.pixels_per_meter = data.get("ppm", 20.0)
        self.scale_lbl.setText(f"Масштаб: 1 м = {self.scene.pixels_per_meter:.1f} пикс.")
        self.days_spin.setValue(data.get("days", 14))
        self.codec_combo.setCurrentText(data.get("codec", "H.265"))
        self.arch_combo.setCurrentIndex(data.get("arch", 0))

        if data.get("zone"):
            self.scene.zone_points = [QPointF(pt[0], pt[1]) for pt in data["zone"]]
            self.scene.finalize_zone_polygon()

        for w in data.get("walls", []):
            self.scene.add_wall_segment(w["x1"], w["y1"], w["x2"], w["y2"])

        for c in data.get("cameras", []):
            self.scene.place_camera(
                c["x"],
                c["y"],
                c["cam_data"],
                azimuth_deg=c.get("azimuth", 0.0),
                fov_deg=c.get("fov"),
                task_name=c.get("task"),
            )
        self.update_bom()

    def export_bom_dialog(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Выгрузить смету СОТ", "smeta_cctv.xlsx", "Excel (*.xlsx);;CSV (*.csv)"
        )
        if path:
            rows, total_margin, _ = self.collect_bom_rows()
            saved = export_cctv_bom(path, rows, total_margin)
            QMessageBox.information(self, "Смета сохранена", f"Файл создан:\n{saved}")

    def export_pdf(self):
        dlg = GostCctvStampDialog(self, default_city="Нижний Новгород")
        if dlg.exec() != QDialog.Accepted:
            return
        meta = dlg.get_meta()
        path, _ = QFileDialog.getSaveFileName(
            self, "Сохранить проект СОТ по ГОСТ (PDF)", f"{meta['cipher']}.pdf", "PDF (*.pdf)"
        )
        if not path:
            return

        rect = self.scene.itemsBoundingRect().adjusted(-20, -20, 20, 20)
        if rect.isEmpty():
            rect = self.scene.sceneRect()
        img = QImage(rect.size().toSize(), QImage.Format_ARGB32)
        img.fill(Qt.white)
        painter = QPainter(img)
        self.scene.render(painter, target=img.rect(), source=rect)
        painter.end()
        temp_img = str(APP_DIR / "temp_cctv_plan.png")
        img.save(temp_img)

        rows, total_margin, calc = self.collect_bom_rows()
        export_cctv_gost_pdf(
            pdf_path=path,
            plan_image_path=temp_img,
            meta=meta,
            calc_info=calc,
            bom_rows=rows,
            total_with_margin=total_margin,
        )
        Path(temp_img).unlink(missing_ok=True)
        QMessageBox.information(self, "Готово", f"Проект СОТ по ГОСТ сохранён:\n{path}")

if __name__ == "__main__":
    app = QApplication(sys.argv)
    _ru_clip = install_ru_clipboard_fix(app)
    win = CctvPlannerApp()
    win.show()
    sys.exit(app.exec())

