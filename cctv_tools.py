import csv
import math
import sqlite3
from pathlib import Path
from typing import Any, Callable

# Профили задач видеонаблюдения (ГОСТ Р 51558 / IEC 62676-4)
CCTV_TASK_PROFILES = {
    "Касса / КПП / Лица (Идентификация, 250 пикс/м)": {
        "ppm_target": 250.0,
        "rec_fov": 55.0,
        "rec_fps": 25,
        "wdr": "Обязателен (WDR >= 120 дБ)",
        "height_m": 2.4,
        "color": (220, 38, 38),
    },
    "Входная группа / Коридор (Распознавание, 125 пикс/м)": {
        "ppm_target": 125.0,
        "rec_fov": 82.0,
        "rec_fps": 20,
        "wdr": "Рекомендуется (WDR / BLC)",
        "height_m": 2.8,
        "color": (234, 88, 12),
    },
    "Торговый зал / Офис / Склад (Наблюдение, 62 пикс/м)": {
        "ppm_target": 62.0,
        "rec_fov": 98.0,
        "rec_fps": 15,
        "wdr": "Стандартный (DWDR)",
        "height_m": 3.2,
        "color": (234, 179, 8),
    },
    "Периметр / Парковка / Ворота (Детекция, 25 пикс/м)": {
        "ppm_target": 25.0,
        "rec_fov": 75.0,
        "rec_fps": 15,
        "wdr": "Уличный IP67 + ИК >= 40 м",
        "height_m": 4.5,
        "color": (22, 163, 74),
    },
}

# Стандартные пороги DORI (пикселей на метр)
DORI_THRESHOLDS = [
    ("identification", "Идентификация (>=250 пикс/м)", 250.0, (239, 68, 68, 95)),
    ("recognition", "Распознавание (>=125 пикс/м)", 125.0, (249, 115, 22, 80)),
    ("observation", "Наблюдение (>=62 пикс/м)", 62.0, (250, 204, 21, 65)),
    ("detection", "Детекция (>=25 пикс/м)", 25.0, (34, 197, 94, 50)),
]

def calc_dori_distances_m(
    res_horizontal_px: int, fov_deg: float, ir_max_m: float = 30.0
) -> dict[str, float]:
    """
    Рассчитывает дальность (в метрах) для каждого уровня DORI по горизонтальному разрешению и углу обзора.
    Ширина сцены на дистанции D: W = 2 * D * tan(FOV / 2).
    Плотность PPM = res_horizontal_px / W  =>  D = res_horizontal_px / (2 * PPM * tan(FOV / 2)).
    """
    fov_rad = math.radians(max(5.0, min(170.0, float(fov_deg))))
    denom = 2.0 * math.tan(fov_rad / 2.0)
    res_w = max(640, int(res_horizontal_px or 2560))
    max_cap = max(5.0, float(ir_max_m or 30.0) * 1.35)

    out: dict[str, float] = {}
    for key, _, ppm, _ in DORI_THRESHOLDS:
        dist = res_w / (ppm * denom)
        out[key] = round(min(dist, max_cap), 2)
    return out

def ray_segment_intersection(
    ox: float, oy: float, dx: float, dy: float, x1: float, y1: float, x2: float, y2: float
) -> float | None:
    """Возвращает расстояние t вдоль луча (ox,oy) + t*(dx,dy) до пересечения с отрезком стены, или None."""
    vx, vy = x2 - x1, y2 - y1
    denom = dx * vy - dy * vx
    if abs(denom) < 1e-9:
        return None
    t = ((x1 - ox) * vy - (y1 - oy) * vx) / denom
    u = ((x1 - ox) * dy - (y1 - oy) * dx) / denom
    if t >= 0.0 and 0.0 <= u <= 1.0:
        return t
    return None

def compute_fov_polygon(
    ox: float,
    oy: float,
    azimuth_deg: float,
    fov_deg: float,
    max_radius_px: float,
    walls: list[dict[str, float]],
    num_rays: int = 64,
) -> list[tuple[float, float]]:
    """
    Строит многоугольник видимости сектора камеры с учётом отсечения лучей стенами (2D Raycasting).
    """
    if max_radius_px <= 1.0:
        return [(ox, oy)]

    half_fov = max(2.0, min(175.0, fov_deg)) / 2.0
    start_ang = azimuth_deg - half_fov
    step_ang = (2.0 * half_fov) / max(8, num_rays)

    points: list[tuple[float, float]] = [(ox, oy)]
    for i in range(num_rays + 1):
        ang_rad = math.radians(start_ang + i * step_ang)
        dx = math.cos(ang_rad)
        dy = math.sin(ang_rad)
        best_t = max_radius_px

        for w in walls:
            t = ray_segment_intersection(
                ox, oy, dx, dy, w["x1"], w["y1"], w["x2"], w["y2"]
            )
            if t is not None and t < best_t:
                best_t = t

        points.append((ox + dx * best_t, oy + dy * best_t))

    return points

def estimate_camera_bitrate_mbps(
    megapixels: float, fps: int = 20, codec: str = "H.265", motion_pct: int = 60
) -> float:
    """Оценка среднего битрейта одной IP-камеры (Мбит/с) с учётом кодека и активности сцены."""
    mp = max(1.0, float(megapixels or 4.0))
    base_h264 = mp * 1.45 * (max(5, fps) / 25.0)
    codec_mult = {"H.264": 1.0, "H.265": 0.58, "H.265+": 0.42}.get(codec, 0.6)
    activity_mult = 0.55 + 0.45 * (max(10, min(100, motion_pct)) / 100.0)
    return round(max(0.4, base_h264 * codec_mult * activity_mult), 2)

def calculate_storage_and_network(
    cameras: list[dict[str, Any]],
    archive_days: int = 14,
    codec: str = "H.265",
    storage_mode: str = "LOCAL_NVR",
) -> dict[str, Any]:
    """
    Рассчитывает суммарный битрейт (Мбит/с), объём архива HDD (ТБ) и подбирает NVR / облако МТС.
    """
    total_mbps = 0.0
    total_poe_w = 0.0
    for cam in cameras:
        mp = float(cam.get("megapixels") or 4.0)
        fps = int(cam.get("fps") or 20)
        total_mbps += estimate_camera_bitrate_mbps(mp, fps=fps, codec=codec)
        total_poe_w += float(cam.get("power_consumption_w") or 7.5)

    # 1 Мбит/с за сутки = 10.8 ГБ (86400 сек / 8 / 1000)
    gb_per_day = total_mbps * 10.8
    total_tb_raw = (gb_per_day * max(1, archive_days)) / 1000.0
    # Запас 15% на файловую систему и служебные метаданные
    total_tb_rec = round(total_tb_raw * 1.15, 2)

    cam_count = len(cameras)
    nvr_channels = (
        0
        if cam_count == 0
        else (4 if cam_count <= 4 else (8 if cam_count <= 8 else (16 if cam_count <= 16 else 32)))
    )

    return {
        "cam_count": cam_count,
        "total_mbps": round(total_mbps, 2),
        "upload_channel_rec_mbps": round(total_mbps * 1.25, 1),
        "archive_days": archive_days,
        "storage_tb": total_tb_rec,
        "nvr_channels": nvr_channels,
        "total_poe_w": round(total_poe_w, 1),
        "poe_budget_rec_w": round(total_poe_w * 1.15, 1),
        "storage_mode": storage_mode,
    }

def export_cctv_bom(file_path: str, rows: list[dict[str, Any]], total_with_margin: float) -> str:
    """Экспортирует смету видеонаблюдения в Excel (.xlsx) или CSV."""
    out = Path(file_path)
    if out.suffix.lower() == ".xlsx":
        try:
            import openpyxl
            from openpyxl.styles import Font

            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Смета СОТ (Видеонаблюдение)"
            ws.append(["№", "Наименование оборудования / услуги", "Кол-во", "Цена, руб.", "Сумма, руб."])
            for cell in ws[1]:
                cell.font = Font(bold=True)
            for idx, r in enumerate(rows, start=1):
                ws.append([idx, r["name"], r["count"], round(r["price"], 2), round(r["total"], 2)])
            ws.append(["", "Итого с кабелем и монтажом (~15%):", "", "", round(total_with_margin, 2)])
            ws[f"B{ws.max_row}"].font = Font(bold=True)
            ws[f"E{ws.max_row}"].font = Font(bold=True)
            wb.save(out)
            return str(out)
        except ImportError:
            out = out.with_suffix(".csv")

    with out.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f, delimiter=";")
        writer.writerow(["№", "Наименование", "Кол-во", "Цена, руб.", "Сумма, руб."])
        for idx, r in enumerate(rows, start=1):
            writer.writerow([idx, r["name"], r["count"], f"{r['price']:.2f}", f"{r['total']:.2f}"])
        writer.writerow(["", "Итого с материалами (~15%)", "", "", f"{total_with_margin:.2f}"])
    return str(out)
