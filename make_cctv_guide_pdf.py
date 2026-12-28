import math
from pathlib import Path
from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, Rect, String, Wedge
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

FONT_REGULAR = "Helvetica"
FONT_BOLD = "Helvetica-Bold"
if Path("C:/Windows/Fonts/arial.ttf").exists():
    pdfmetrics.registerFont(TTFont("RusArial", "C:/Windows/Fonts/arial.ttf"))
    FONT_REGULAR = "RusArial"
if Path("C:/Windows/Fonts/arialbd.ttf").exists():
    pdfmetrics.registerFont(TTFont("RusArialBold", "C:/Windows/Fonts/arialbd.ttf"))
    FONT_BOLD = "RusArialBold"
else:
    FONT_BOLD = FONT_REGULAR


def build_cctv_ui_diagram() -> Drawing:
    """Векторная схема главного окна CCTV Проектировщика."""
    d = Drawing(175 * mm, 66 * mm)
    d.add(Rect(0, 0, 175 * mm, 66 * mm, fillColor=colors.HexColor("#f8fafc"), strokeColor=colors.HexColor("#64748b"), strokeWidth=1))
    d.add(Rect(0, 59 * mm, 175 * mm, 7 * mm, fillColor=colors.HexColor("#1e3a8a"), strokeWidth=0))
    d.add(String(4 * mm, 61 * mm, "CCTV Проектировщик — Главное окно (СОТ / DORI / МТС Бизнес)", fontName=FONT_BOLD, fontSize=8, fillColor=colors.white))

    d.add(Rect(2 * mm, 2 * mm, 48 * mm, 55 * mm, fillColor=colors.HexColor("#e2e8f0"), strokeColor=colors.HexColor("#94a3b8"), strokeWidth=0.6))
    d.add(String(4 * mm, 52 * mm, "Левая панель:", fontName=FONT_BOLD, fontSize=7.5, fillColor=colors.HexColor("#0f172a")))
    for idx, txt in enumerate([
        "• План / Из буфера (Ctrl+V)",
        "• Автопоиск стен (CV)",
        "• Задача DORI и угол FOV",
        "• Архив NVR или Облако МТС",
        "• Каталог камер и авторасчёт",
        "• Смета Excel и PDF ГОСТ",
    ]):
        d.add(String(4 * mm, (45 - idx * 6.3) * mm, txt, fontName=FONT_REGULAR, fontSize=6.6, fillColor=colors.HexColor("#1e293b")))

    d.add(Rect(52 * mm, 49 * mm, 121 * mm, 8 * mm, fillColor=colors.HexColor("#dbeafe"), strokeColor=colors.HexColor("#93c5fd"), strokeWidth=0.6))
    d.add(String(54 * mm, 51.5 * mm, "[Камера]  [Стены]  [Граница зоны]  [Масштаб]  [Зум +/-]", fontName=FONT_BOLD, fontSize=7, fillColor=colors.HexColor("#1e40af")))

    d.add(Rect(52 * mm, 2 * mm, 121 * mm, 45 * mm, fillColor=colors.white, strokeColor=colors.HexColor("#94a3b8"), strokeWidth=0.6))
    d.add(String(80 * mm, 23 * mm, "Рабочий чертёж: Сектора DORI + Слепые зоны", fontName=FONT_REGULAR, fontSize=8, fillColor=colors.HexColor("#64748b")))
    return d


def build_dori_sector_diagram() -> Drawing:
    """Векторная иллюстрация 4 зон DORI, ручки поворота и отсечения лучей стеной (Raycasting)."""
    d = Drawing(175 * mm, 64 * mm)
    d.add(Rect(0, 0, 175 * mm, 64 * mm, fillColor=colors.HexColor("#f8fafc"), strokeColor=colors.HexColor("#cbd5e1"), strokeWidth=0.8))

    # Сектора DORI камеры CAM-1 (слева направо, угол -30..+30 град)
    cx, cy = 22 * mm, 32 * mm
    for rad_mm, clr in [
        (56 * mm, colors.HexColor("#bbf7d0")),  # Детекция >= 25 пикс/м
        (42 * mm, colors.HexColor("#fef08a")),  # Наблюдение >= 62 пикс/м
        (28 * mm, colors.HexColor("#fed7aa")),  # Распознавание >= 125 пикс/м
        (16 * mm, colors.HexColor("#fecaca")),  # Идентификация >= 250 пикс/м
    ]:
        d.add(Wedge(cx, cy, rad_mm, -28, 28, fillColor=clr, strokeColor=colors.HexColor("#94a3b8"), strokeWidth=0.4))

    # Ось камеры и синяя ручка поворота
    d.add(Line(cx, cy, cx + 32 * mm, cy, strokeColor=colors.HexColor("#2563eb"), strokeWidth=1.2, strokeDashArray=[3, 2]))
    d.add(Circle(cx + 32 * mm, cy, 2.2 * mm, fillColor=colors.white, strokeColor=colors.HexColor("#2563eb"), strokeWidth=1.5))
    d.add(Circle(cx, cy, 3.2 * mm, fillColor=colors.HexColor("#2563eb"), strokeColor=colors.white, strokeWidth=1.2))
    d.add(String(12 * mm, 38 * mm, "CAM-1", fontName=FONT_BOLD, fontSize=7.5, fillColor=colors.HexColor("#1e3a8a")))
    d.add(String(46 * mm, 26 * mm, "Ручка поворота", fontName=FONT_REGULAR, fontSize=6.5, fillColor=colors.HexColor("#1d4ed8")))

    # Справа: иллюстрация отсечения сектора стеной (Raycasting)
    cx2, cy2 = 104 * mm, 32 * mm
    # Обрезанный сектор до стены на X = 136 мм
    wall_x = 136 * mm
    d.add(Polygon(
        [cx2, cy2, wall_x, cy2 - 17 * mm, wall_x, cy2 + 17 * mm],
        fillColor=colors.HexColor("#fde68a"),
        strokeColor=colors.HexColor("#d97706"),
        strokeWidth=0.7,
    ))
    # Мёртвая зона за стеной
    d.add(Rect(wall_x + 1 * mm, 12 * mm, 28 * mm, 40 * mm, fillColor=colors.HexColor("#e2e8f0"), strokeWidth=0))
    d.add(String(wall_x + 4 * mm, 31 * mm, "Слепая зона", fontName=FONT_BOLD, fontSize=7, fillColor=colors.HexColor("#475569")))
    # Стена
    d.add(Line(wall_x, 10 * mm, wall_x, 54 * mm, strokeColor=colors.HexColor("#dc2626"), strokeWidth=3.5))
    d.add(String(wall_x - 12 * mm, 56 * mm, "Стена (Raycasting)", fontName=FONT_BOLD, fontSize=7, fillColor=colors.HexColor("#dc2626")))
    d.add(Circle(cx2, cy2, 3.2 * mm, fillColor=colors.HexColor("#2563eb"), strokeColor=colors.white, strokeWidth=1.2))
    d.add(String(95 * mm, 38 * mm, "CAM-2", fontName=FONT_BOLD, fontSize=7.5, fillColor=colors.HexColor("#1e3a8a")))

    return d


out_pdf = Path("CCTV_Planner_User_Guide.pdf")
doc = SimpleDocTemplate(
    str(out_pdf),
    pagesize=A4,
    leftMargin=18 * mm,
    rightMargin=15 * mm,
    topMargin=14 * mm,
    bottomMargin=14 * mm,
)

styles = getSampleStyleSheet()
style_title = ParagraphStyle(
    "TitleRu",
    parent=styles["Title"],
    fontName=FONT_BOLD,
    fontSize=15,
    leading=19,
    textColor=colors.HexColor("#1e3a8a"),
    spaceAfter=5,
)
style_h2 = ParagraphStyle(
    "H2Ru",
    parent=styles["Heading2"],
    fontName=FONT_BOLD,
    fontSize=11.5,
    leading=14,
    textColor=colors.HexColor("#1d4ed8"),
    spaceBefore=8,
    spaceAfter=4,
)
style_body = ParagraphStyle(
    "BodyRu",
    parent=styles["Normal"],
    fontName=FONT_REGULAR,
    fontSize=9.2,
    leading=13,
    spaceAfter=4,
)
style_bullet = ParagraphStyle(
    "BulletRu",
    parent=style_body,
    leftIndent=10,
    spaceAfter=2.5,
)

story = [
    Paragraph("Руководство пользователя: «CCTV Проектировщик»", style_title),
    Paragraph(
        "<b>«CCTV Проектировщик»</b> — автономное приложение для Windows (не требует установки и интернета) для проектирования "
        "систем охранного телевидения (СОТ), расчёта секторов обзора по стандарту <b>ГОСТ Р 51558 / IEC 62676-4 (DORI)</b>, "
        "подбора архива NVR или облачного сервиса <b>МТС Бизнес</b> и выпуска документации по <b>ГОСТ Р 21.101-2020</b>.",
        style_body,
    ),
    Spacer(1, 2 * mm),
    build_cctv_ui_diagram(),
    Paragraph("1. Запуск, навигация и работа с планами", style_h2),
    Paragraph("• <b>Запуск:</b> скопируйте <b>CCTV_Planner.exe</b> в любую папку и запустите двойным кликом. Рядом создастся база камер <b>cctv_hardware.db</b>.", style_bullet),
    Paragraph("• <b>Загрузка и вставка плана:</b> выберите файл (PNG, JPG, BMP, WEBP) или вставьте скриншот из буфера обмена (<b>Ctrl+V</b>).", style_bullet),
    Paragraph("• <b>Калибровка и навигация:</b> инструмент «Масштаб (линейка)» задаёт реальные метры по известному пролёту. Зум — колёсиком мыши, перемещение — зажатой правой/средней кнопкой, удаление — клавиша <b>Delete</b>.", style_bullet),
    Paragraph("• <b>Поворот камер и слепые зоны:</b> потяните белую ручку с синей рамкой на оси сектора для поворота камеры на 360°. Сектора автоматически обрезаются по нарисованным или распознанным стенам.", style_bullet),
    Spacer(1, 2 * mm),
    build_dori_sector_diagram(),
    Paragraph("2. Профили задач видеонаблюдения (ГОСТ Р 51558 / DORI)", style_h2),
]

tasks_data = [
    ["Целевая задача", "Уровень DORI", "Плотность", "Рекомендации"],
    ["Касса / КПП / Биометрия", "Идентификация", ">= 250 пикс/м", "FOV 55°, 25 к/с, WDR >= 120 дБ"],
    ["Входная группа / Коридор", "Распознавание", ">= 125 пикс/м", "FOV 82°, 20 к/с, WDR / BLC"],
    ["Торговый зал / Офис / Склад", "Наблюдение", ">= 62 пикс/м", "FOV 98°, 15 к/с, ИК 20-30 м"],
    ["Периметр / Парковка / Ворота", "Детекция", ">= 25 пикс/м", "Улица IP67, ИК >= 40 м"],
]
t_tasks = Table(tasks_data, colWidths=[52 * mm, 34 * mm, 32 * mm, 52 * mm])
t_tasks.setStyle(
    TableStyle(
        [
            ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
            ("FONTNAME", (0, 1), (-1, -1), FONT_REGULAR),
            ("FONTSIZE", (0, 0), (-1, -1), 8.2),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dbeafe")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("ALIGN", (1, 0), (2, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
    )
)
story.append(t_tasks)

story.append(Paragraph("3. Пример таблицы для импорта прайс-листа камер (.xlsx / .csv)", style_h2))
cam_price_data = [
    ["vendor", "model", "megapixels", "res_h", "fov_deg", "ir_range_m", "power_consumption_w", "price_rub"],
    ["МТС Бизнес", "МТС Купольная 4Мп", "4.0", "2560", "100", "30", "6.5", "7900"],
    ["МТС Бизнес", "МТС Цилиндрическая 4Мп", "4.0", "2560", "98", "40", "8.0", "8900"],
    ["HiWatch", "DS-I400(D) 2.8мм", "4.0", "2560", "98", "30", "6.0", "6800"],
    ["Dahua", "DH-IPC-HDW2449T", "4.0", "2560", "95", "30", "7.2", "9400"],
]
t_cams = Table(
    cam_price_data,
    colWidths=[24 * mm, 38 * mm, 18 * mm, 15 * mm, 16 * mm, 18 * mm, 24 * mm, 17 * mm],
)
t_cams.setStyle(
    TableStyle(
        [
            ("FONTNAME", (0, 0), (-1, 0), FONT_BOLD),
            ("FONTNAME", (0, 1), (-1, -1), FONT_REGULAR),
            ("FONTSIZE", (0, 0), (-1, -1), 7.5),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dcfce7")),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
            ("ALIGN", (2, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ]
    )
)
story.append(t_cams)

story.append(Paragraph("4. Архив, смета и выпуск проекта по ГОСТ (марка СОТ)", style_h2))
story.append(
    Paragraph(
        "• <b>Режимы хранения:</b> выбор между локальным видеорегистратором <b>NVR + HDD</b> (автоподбор объёма дисков в ТБ) и <b>Облачным видеонаблюдением МТС Бизнес</b> (расчёт исходящего канала связи и подписки).",
        style_bullet,
    )
)
story.append(
    Paragraph(
        "• <b>Документация по ГОСТ:</b> выгрузка сметы в Excel/CSV и генерация 4-страничного PDF-проекта: Титульный лист (ГОСТ Р 21.101-2020), Пояснительная записка с расчётом архива и PoE, План секторов DORI со штампом Форма 3 и условными обозначениями, Спецификация по ГОСТ 21.110-2013.",
        style_bullet,
    )
)

doc.build(story)
print(f"PDF-руководство создано: {out_pdf.resolve()}")
