import datetime
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QTextEdit,
)
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas


class RussianClipboardFilter(QObject):
    """Исправляет Ctrl+C, Ctrl+V, Ctrl+X, Ctrl+A, Ctrl+Z при русской раскладке."""

    RU_KEY_MAP = {
        "С": "C",
        "с": "c",
        "М": "V",
        "м": "v",
        "Ч": "X",
        "ч": "x",
        "Ф": "A",
        "ф": "a",
        "Я": "Z",
        "я": "z",
    }

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.KeyPress and (event.modifiers() & Qt.ControlModifier):
            lat = self.RU_KEY_MAP.get(event.text())
            if lat and isinstance(obj, (QLineEdit, QTextEdit)):
                if lat in ("V", "v"):
                    obj.paste()
                    return True
                elif lat in ("C", "c"):
                    obj.copy()
                    return True
                elif lat in ("X", "x"):
                    obj.cut()
                    return True
                elif lat in ("A", "a"):
                    obj.selectAll()
                    return True
                elif lat in ("Z", "z"):
                    obj.undo()
                    return True
        return super().eventFilter(obj, event)


def install_ru_clipboard_fix(app: QApplication):
    flt = RussianClipboardFilter(app)
    app.installEventFilter(flt)
    return flt


class GostCctvStampDialog(QDialog):
    """Диалог ввода реквизитов основной надписи (штампа СПДС, марка СОТ)."""

    def __init__(self, parent=None, default_city: str = "Нижний Новгород"):
        super().__init__(parent)
        self.setWindowTitle("Реквизиты проекта СОТ по ГОСТ Р 21.101-2020")
        self.setMinimumWidth(460)

        form = QFormLayout(self)

        self.org_edit = QLineEdit("ООО «Проектно-монтажная компания»")
        self.cipher_edit = QLineEdit(f"ПМ-{datetime.date.today().year}-СОТ")
        self.object_edit = QLineEdit("Офисно-торговый центр")
        self.address_edit = QLineEdit(f"г. {default_city}")
        self.stage_edit = QLineEdit("Р")
        self.dev_edit = QLineEdit("Иванов И.И.")
        self.chk_edit = QLineEdit("Петров П.П.")
        self.gip_edit = QLineEdit("Сидоров С.С.")

        for field in (
            self.org_edit,
            self.cipher_edit,
            self.object_edit,
            self.address_edit,
            self.stage_edit,
            self.dev_edit,
            self.chk_edit,
            self.gip_edit,
        ):
            field.setClearButtonEnabled(True)

        form.addRow("Организация:", self.org_edit)
        form.addRow("Шифр проекта:", self.cipher_edit)
        form.addRow("Наименование объекта:", self.object_edit)
        form.addRow("Адрес / город:", self.address_edit)
        form.addRow("Стадия (П / Р):", self.stage_edit)
        form.addRow("Разработал:", self.dev_edit)
        form.addRow("Проверил:", self.chk_edit)
        form.addRow("ГИП / Н.контр.:", self.gip_edit)

        btns = QHBoxLayout()
        btn_paste = QPushButton("Вставить объект из буфера")
        btn_paste.clicked.connect(
            lambda: self.object_edit.setText(QApplication.clipboard().text().strip())
        )
        btn_ok = QPushButton("Сформировать PDF по ГОСТ")
        btn_ok.setStyleSheet(
            "background-color: #16a34a; color: white; font-weight: bold; padding: 6px 12px;"
        )
        btn_ok.clicked.connect(self.accept)

        btns.addWidget(btn_paste)
        btns.addWidget(btn_ok)
        form.addRow(btns)

    def get_meta(self) -> dict[str, str]:
        return {
            "org": self.org_edit.text().strip() or "Проектная организация",
            "cipher": self.cipher_edit.text().strip() or "001-СОТ",
            "object": self.object_edit.text().strip() or "Объект строительства",
            "address": self.address_edit.text().strip() or "г. Нижний Новгород",
            "stage": self.stage_edit.text().strip() or "Р",
            "dev": self.dev_edit.text().strip(),
            "chk": self.chk_edit.text().strip(),
            "gip": self.gip_edit.text().strip(),
            "year": str(datetime.date.today().year),
        }


def _register_cyrillic_font() -> str:
    candidates = [
        ("GostArial", "C:/Windows/Fonts/arial.ttf"),
        ("GostTimes", "C:/Windows/Fonts/times.ttf"),
        ("GostDejaVu", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ]
    for name, path in candidates:
        if Path(path).exists():
            try:
                pdfmetrics.getFont(name)
            except KeyError:
                pdfmetrics.registerFont(TTFont(name, path))
            return name
    return "Helvetica"


def _draw_gost_frame_and_stamp(
    c: canvas.Canvas,
    font_name: str,
    meta: dict[str, str],
    sheet_title: str,
    sheet_num: int,
    total_sheets: int,
):
    """Рамка А4 (20 мм слева, 5 мм по краям) и основная надпись ГОСТ Р 21.101-2020 (Форма 3)."""
    w, h = A4
    left = 20 * mm
    right = w - 5 * mm
    bottom = 5 * mm
    top = h - 5 * mm

    c.setStrokeColor(colors.black)
    c.setLineWidth(1.2)
    c.rect(left, bottom, right - left, top - bottom)

    stamp_w = 185 * mm
    stamp_h = 55 * mm
    sx = right - stamp_w
    sy = bottom

    c.rect(sx, sy, stamp_w, stamp_h)
    c.setLineWidth(0.6)

    col_x = [
        sx,
        sx + 10 * mm,
        sx + 20 * mm,
        sx + 30 * mm,
        sx + 40 * mm,
        sx + 55 * mm,
        sx + 65 * mm,
    ]
    for x in col_x[1:]:
        c.line(x, sy, x, sy + stamp_h)

    for i in range(1, 11):
        y = sy + i * 5 * mm
        c.line(sx, y, sx + 65 * mm, y)

    c.setFont(font_name, 7)
    headers_left = ["Изм.", "Кол.уч", "Лист", "№ док.", "Подп.", "Дата"]
    for idx, h_txt in enumerate(headers_left):
        c.drawCentredString((col_x[idx] + col_x[idx + 1]) / 2, sy + 26.2 * mm, h_txt)

    roles = ["Разраб.", "Пров.", "Т.контр.", "", "Н.контр.", "ГИП"]
    names = [meta["dev"], meta["chk"], "", "", meta["gip"], meta["gip"]]
    for r_idx, (role, person) in enumerate(zip(roles, names)):
        row_y = sy + (21.2 - r_idx * 5) * mm
        if role:
            c.drawString(sx + 1.5 * mm, row_y, role)
        if person:
            c.drawString(sx + 21 * mm, row_y, person[:16])

    rx = sx + 65 * mm
    c.line(rx, sy + 45 * mm, right, sy + 45 * mm)
    c.line(rx, sy + 35 * mm, right, sy + 35 * mm)
    c.line(rx, sy + 15 * mm, right, sy + 15 * mm)

    bx = right - 50 * mm
    c.line(bx, sy, bx, sy + 35 * mm)
    c.line(bx, sy + 30 * mm, right, sy + 30 * mm)
    c.line(bx, sy + 20 * mm, right, sy + 20 * mm)

    c.line(bx + 15 * mm, sy + 20 * mm, bx + 15 * mm, sy + 35 * mm)
    c.line(bx + 32 * mm, sy + 20 * mm, bx + 32 * mm, sy + 35 * mm)

    c.setFont(font_name, 7)
    c.drawCentredString(bx + 7.5 * mm, sy + 31.2 * mm, "Стадия")
    c.drawCentredString(bx + 23.5 * mm, sy + 31.2 * mm, "Лист")
    c.drawCentredString(bx + 41 * mm, sy + 31.2 * mm, "Листов")

    c.setFont(font_name, 9)
    c.drawCentredString(bx + 7.5 * mm, sy + 23.5 * mm, meta["stage"])
    c.drawCentredString(bx + 23.5 * mm, sy + 23.5 * mm, str(sheet_num))
    c.drawCentredString(bx + 41 * mm, sy + 23.5 * mm, str(total_sheets))

    c.setFont(font_name, 9)
    c.drawCentredString((rx + right) / 2, sy + 48.5 * mm, meta["cipher"])
    c.setFont(font_name, 8)
    c.drawString(rx + 2 * mm, sy + 38.5 * mm, meta["object"][:58])
    c.drawString(rx + 2 * mm, sy + 24 * mm, sheet_title[:36])
    c.setFont(font_name, 8)
    c.drawCentredString((bx + right) / 2, sy + 6 * mm, meta["org"][:28])
def export_cctv_gost_pdf(
    pdf_path: str,
    plan_image_path: str,
    meta: dict[str, str],
    calc_info: dict[str, Any],
    bom_rows: list[dict[str, Any]],
    total_with_margin: float,
):
    """Формирует 4-страничный проект видеонаблюдения (СОТ) по ГОСТ Р 21.101-2020 и ГОСТ 21.110-2013."""
    font_name = _register_cyrillic_font()
    c = canvas.Canvas(pdf_path, pagesize=A4)
    w, h = A4
    total_sheets = 4

    # === ЛИСТ 1: ТИТУЛЬНЫЙ ЛИСТ ===
    _draw_gost_frame_and_stamp(
        c, font_name, meta, "Титульный лист", sheet_num=1, total_sheets=total_sheets
    )
    cx = (20 * mm + (w - 5 * mm)) / 2
    c.setFont(font_name, 12)
    c.drawCentredString(cx, h - 35 * mm, meta["org"].upper())
    c.setFont(font_name, 10)
    c.drawCentredString(cx, h - 55 * mm, "РАБОЧАЯ ДОКУМЕНТАЦИЯ")
    c.setFont(font_name, 15)
    c.drawCentredString(cx, h - 75 * mm, "СИСТЕМА ОХРАННОГО ТЕЛЕВИДЕНИЯ (СОТ)")
    c.setFont(font_name, 11)
    c.drawCentredString(cx, h - 85 * mm, "(Марка СОТ — Видеонаблюдение и видеоаналитика)")

    c.setFont(font_name, 11)
    c.drawCentredString(cx, h - 110 * mm, f"Объект: {meta['object']}")
    c.setFont(font_name, 10)
    c.drawCentredString(cx, h - 118 * mm, f"Адрес: {meta['address']}")
    c.drawCentredString(cx, h - 132 * mm, f"Шифр: {meta['cipher']}")

    c.setFont(font_name, 10)
    c.drawString(
        35 * mm, 95 * mm, f"Главный инженер проекта: ________________ / {meta['gip']} /"
    )
    c.drawString(
        35 * mm, 82 * mm, f"Разработал: ____________________________ / {meta['dev']} /"
    )
    c.drawCentredString(cx, 66 * mm, f"{meta['address']}, {meta['year']} г.")
    c.showPage()

    # === ЛИСТ 2: ПОЯСНИТЕЛЬНАЯ ЗАПИСКА И РАСЧЁТЫ ===
    _draw_gost_frame_and_stamp(
        c,
        font_name,
        meta,
        "Пояснительная записка. Расчёты",
        sheet_num=2,
        total_sheets=total_sheets,
    )
    y = h - 18 * mm
    x0 = 25 * mm

    c.setFont(font_name, 12)
    c.drawString(x0, y, "1. Исходные данные и архитектура системы СОТ")
    y -= 8 * mm
    c.setFont(font_name, 9.5)

    is_cloud = calc_info.get("storage_mode") == "MTS_CLOUD"
    arch_mode_txt = (
        "Облачное видеонаблюдение МТС Бизнес (запись и аналитика в ЦОД МТС)"
        if is_cloud
        else f"Локальная система на базе NVR ({calc_info.get('nvr_channels', 0)} каналов) и HDD"
    )

    lines_pz = [
        f"• Количество проектируемых IP-видеокамер: {calc_info.get('cam_count', 0)} шт.",
        f"• Архитектура хранения и обработки видеопотока: {arch_mode_txt}.",
        f"• Суммарный входящий видеопоток (кодек {calc_info.get('codec', 'H.265')}): {calc_info.get('total_mbps', 0.0)} Мбит/с.",
        f"• Требуемая глубина видеоархива: {calc_info.get('archive_days', 14)} суток.",
        f"• Расчётный объём видеоархива (с 15% запасом): {calc_info.get('storage_tb', 0.0)} ТБ.",
        f"• Рекомендуемая полоса пропускания канала связи (для облака/удалённого доступа): {calc_info.get('upload_channel_rec_mbps', 0.0)} Мбит/с.",
        f"• Масштаб графической схемы: 1 м = {calc_info.get('ppm', 20.0):.1f} пикс.",
    ]
    for line in lines_pz:
        c.drawString(x0, y, line)
        y -= 6 * mm

    y -= 5 * mm
    c.setFont(font_name, 12)
    c.drawString(x0, y, "2. Расчёт электропитания PoE (IEEE 802.3af/at)")
    y -= 8 * mm
    c.setFont(font_name, 9.5)

    poe_lines = [
        f"• Суммарная номинальная мощность камер (с учётом ИК-подсветки): {calc_info.get('total_poe_w', 0.0)} Вт.",
        f"• Расчётный бюджет мощности PoE-коммутатора (+15% запас): {calc_info.get('poe_budget_rec_w', 0.0)} Вт.",
        "• Сектора обзора рассчитаны по стандарту ГОСТ Р 51558 / IEC 62676-4 (критерии DORI)",
        "  с учётом перекрытия обзора капитальными стенами и перегородками (мёртвых зон).",
    ]
    for line in poe_lines:
        c.drawString(x0, y, line)
        y -= 6 * mm

    y -= 5 * mm
    c.setFont(font_name, 12)
    c.drawString(x0, y, "3. Сводные показатели сметной стоимости")
    y -= 8 * mm
    c.setFont(font_name, 9.5)
    c.drawString(
        x0,
        y,
        f"• Ориентировочная стоимость оборудования и монтажных материалов (~15%): {total_with_margin:,.2f} руб.",
    )
    c.showPage()

    # === ЛИСТ 3: ПЛАН РАСПОЛОЖЕНИЯ КАМЕР И СЕКТОРОВ ОБЗОРА ===
    _draw_gost_frame_and_stamp(
        c,
        font_name,
        meta,
        "План расположения камер и зон DORI",
        sheet_num=3,
        total_sheets=total_sheets,
    )
    if Path(plan_image_path).exists():
        c.drawImage(
            plan_image_path,
            24 * mm,
            105 * mm,
            width=176 * mm,
            height=175 * mm,
            preserveAspectRatio=True,
            anchor="c",
        )

    ly = 98 * mm
    c.setFont(font_name, 10)
    c.drawString(25 * mm, ly, "Условные обозначения (ГОСТ Р 51558 / IEC 62676-4):")
    ly -= 5 * mm
    c.setFont(font_name, 8)

    legend_items = [
        (colors.Color(0.15, 0.39, 0.92), "IP-видеокамера с указанием направления оптической оси"),
        (colors.Color(0.93, 0.26, 0.26), "Зона Идентификации (>= 250 пикс/м): лица, кассовые операции, ГРЗ"),
        (colors.Color(0.98, 0.45, 0.09), "Зона Распознавания (>= 125 пикс/м): узнавание знакомых людей, входные группы"),
        (colors.Color(0.98, 0.80, 0.08), "Зона Наблюдения (>= 62 пикс/м): контроль действий в зале/коридоре"),
        (colors.Color(0.13, 0.77, 0.37), "Зона Детекции (>= 25 пикс/м): обнаружение движения на периметре/парковке"),
        (colors.Color(0.86, 0.15, 0.15), "Капитальная стена / перегородка (граница непрозрачности обзора)"),
    ]
    for clr, desc in legend_items:
        c.setFillColor(clr)
        c.rect(25 * mm, ly - 1 * mm, 6 * mm, 3 * mm, fill=1, stroke=1)
        c.setFillColor(colors.black)
        c.drawString(33 * mm, ly - 0.5 * mm, desc)
        ly -= 5.2 * mm
    c.showPage()

    # === ЛИСТ 4: СПЕЦИФИКАЦИЯ ОБОРУДОВАНИЯ (ГОСТ 21.110-2013, ФОРМА 1) ===
    _draw_gost_frame_and_stamp(
        c,
        font_name,
        meta,
        "Спецификация оборудования и материалов",
        sheet_num=4,
        total_sheets=total_sheets,
    )
    sy_top = h - 14 * mm
    sx_left = 20 * mm

    widths = [12 * mm, 63 * mm, 28 * mm, 16 * mm, 22 * mm, 10 * mm, 12 * mm, 10 * mm, 12 * mm]
    headers_spec = [
        "Поз.",
        "Наименование и техническая характеристика",
        "Тип, марка",
        "Код",
        "Поставщик",
        "Ед.",
        "Кол.",
        "Масса",
        "Прим.",
    ]

    c.setLineWidth(0.7)
    row_h = 10 * mm
    cur_x = sx_left
    c.setFont(font_name, 7.5)
    for col_w, h_text in zip(widths, headers_spec):
        c.rect(cur_x, sy_top - row_h, col_w, row_h)
        c.drawCentredString(cur_x + col_w / 2, sy_top - 6.5 * mm, h_text)
        cur_x += col_w

    spec_entries = []
    for idx, r in enumerate(bom_rows, start=1):
        spec_entries.append(
            (str(idx), r["name"], "По каталогу", "", "", "шт.", str(r["count"]), "0.5", f"{r['total']:,.0f} р.")
        )

    cam_cnt = int(calc_info.get("cam_count", 0))
    if cam_cnt > 0:
        spec_entries.append(
            (
                str(len(spec_entries) + 1),
                "Кабель витая пара UTP 4x2x0.52 Cat.5e/6",
                "UTP Cat.5e",
                "",
                "",
                "м",
                str(cam_cnt * 40),
                "0.04",
                "Вкл. в 15%",
            )
        )
        spec_entries.append(
            (
                str(len(spec_entries) + 1),
                "Коробка монтажная герметичная + разъёмы RJ-45",
                "КМ-СОТ",
                "",
                "",
                "компл.",
                str(cam_cnt),
                "0.25",
                "Вкл. в 15%",
            )
        )

    cur_y = sy_top - row_h
    c.setFont(font_name, 7.5)
    for row_vals in spec_entries:
        rh = 8 * mm
        cx_i = sx_left
        for col_idx, (col_w, val) in enumerate(zip(widths, row_vals)):
            c.rect(cx_i, cur_y - rh, col_w, rh)
            if col_idx == 1:
                c.drawString(cx_i + 1.5 * mm, cur_y - 5.2 * mm, val[:42])
            else:
                c.drawCentredString(cx_i + col_w / 2, cur_y - 5.2 * mm, val[:16])
            cx_i += col_w
        cur_y -= rh

    c.save()
