import datetime
import json
import os
import random
import re
from dataclasses import dataclass
from typing import List, Optional

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle
from kivy.metrics import sp
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.checkbox import CheckBox
from kivy.uix.filechooser import FileChooserListView
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.slider import Slider
from kivy.uix.spinner import Spinner
from kivy.utils import platform

TIME_PRESETS = [
    ("10s", 10),
    ("20s", 20),
    ("30s", 30),
    ("1m", 60),
    ("2m", 120),
    ("3m", 180),
    ("4m", 240),
    ("5m", 300),
    ("6m", 360),
    ("7m", 420),
    ("8m", 480),
    ("9m", 540),
    ("10m", 600),
]
TIME_MAP = dict(TIME_PRESETS)
PICK_FILE_REQUEST = 1001

# Past ochiq ko'k fon va ranglar (RGBA)
COLOR_PASTEL_BLUE = (0.73, 0.87, 0.98, 1.0)    # Past ochiq ko'k orqa fon
COLOR_CARD_BLUE = (0.62, 0.81, 0.96, 1.0)      # Panel / oldingi savol bloki rangi
COLOR_BTN_DEFAULT = (0.96, 0.98, 1.0, 1.0)     # Oddiy tugma rangi
COLOR_BTN_PRIMARY = (0.20, 0.52, 0.85, 1.0)    # Asosiy (Start) tugma rangi
COLOR_BTN_DANGER = (0.85, 0.30, 0.30, 1.0)     # To'xtatish / Chiqish tugma rangi
COLOR_CORRECT = (0.15, 0.75, 0.35, 1.0)        # To'g'ri javob (yashil)
COLOR_WRONG = (0.90, 0.24, 0.24, 1.0)          # Noto'g'ri javob (qizil)
COLOR_TEXT_DARK = (0.06, 0.13, 0.24, 1.0)      # To'q matn rangi
COLOR_TEXT_LIGHT = (1.0, 1.0, 1.0, 1.0)        # Oq matn rangi

MIN_FONT_SIZE = 12
MAX_FONT_SIZE = 30
DEFAULT_FONT_SIZE = 16


@dataclass
class QuestionItem:
    question: str
    options: List[str]
    correct_index: int
    explanation: Optional[str] = None


def parse_json_questions(raw_text: str) -> List[QuestionItem]:
    data = json.loads(raw_text)
    if not isinstance(data, list) or not data:
        raise ValueError("JSON ro'yxat ([...]) ko'rinishida va bo'sh bo'lmasligi kerak.")

    result: List[QuestionItem] = []
    for i, item in enumerate(data, start=1):
        q_text = str(item.get("question", "")).strip()
        options = [str(o).strip() for o in item.get("options", []) if str(o).strip()]
        correct = item.get("correct")
        exp = item.get("explanation")

        if not q_text or len(options) < 2:
            raise ValueError(f"{i}-savolda matn yoki kamida 2 ta variant yetishmayapti.")
        if not isinstance(correct, int) or not (0 <= correct < len(options)):
            raise ValueError(f"{i}-savolda 'correct' indeksi noto'g'ri.")

        result.append(
            QuestionItem(
                question=q_text,
                options=options,
                correct_index=correct,
                explanation=str(exp).strip() if exp else None,
            )
        )
    return result


def parse_txt_questions(raw_text: str) -> List[QuestionItem]:
    blocks = re.split(r"\n\s*\n", raw_text.strip())
    result: List[QuestionItem] = []

    for idx, block in enumerate(blocks, start=1):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue

        q_line = lines[0]
        q_text = q_line.split(":", 1)[1].strip() if q_line.lower().startswith("savol:") else q_line

        options: List[str] = []
        correct_idx: Optional[int] = None
        explanation: Optional[str] = None

        for line in lines[1:]:
            if line.lower().startswith(("izoh:", "explanation:")):
                explanation = line.split(":", 1)[1].strip()
                continue

            is_correct = False
            opt = line
            if opt.startswith("*"):
                is_correct = True
                opt = opt[1:].strip()
            if opt.startswith(("-", "•")):
                opt = opt[1:].strip()

            if opt:
                if is_correct:
                    correct_idx = len(options)
                options.append(opt)

        if not q_text or len(options) < 2 or correct_idx is None:
            raise ValueError(f"{idx}-savol blokida xatolik bor.")

        result.append(
            QuestionItem(
                question=q_text,
                options=options,
                correct_index=correct_idx,
                explanation=explanation,
            )
        )

    if not result:
        raise ValueError("Fayldan savol topilmadi.")
    return result


class OfflineQuizController(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", **kwargs)

        Window.clearcolor = COLOR_PASTEL_BLUE
        with self.canvas.before:
            self._bg_color = Color(*COLOR_PASTEL_BLUE)
            self._bg_rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._update_bg_rect, size=self._update_bg_rect)

        self.source_questions: List[QuestionItem] = []
        self.loaded_file_name: str = ""
        self.questions: List[QuestionItem] = []
        self.current_index: int = 0
        self.correct_count: int = 0
        self.remaining_seconds: int = 30
        self.timer_event = None
        self.answered_current: bool = False
        self.history_lines: List[str] = []
        self.last_qa_summary: Optional[str] = None
        self.option_buttons: List[Button] = []

        self.selected_time_label = "30s"
        self.shuffle_enabled = False
        self.base_font_size = DEFAULT_FONT_SIZE
        self.mode: str = "menu"  # "menu" yoki "quiz"

        if platform == "android":
            from android import activity

            activity.bind(on_activity_result=self._on_activity_result)

        self.root_container = BoxLayout(orientation="vertical", padding=12, spacing=10)
        self.add_widget(self.root_container)

        self._build_menu_view()
        self._build_quiz_view()
        self.show_main_menu()

    def _update_bg_rect(self, *_args) -> None:
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size

    def _style_button(
        self,
        btn: Button,
        bg_color=COLOR_BTN_DEFAULT,
        text_color=COLOR_TEXT_DARK,
        font_scale: int = 0,
    ) -> Button:
        btn.background_normal = ""
        btn.background_down = ""
        btn.background_color = bg_color
        btn.color = text_color
        btn.disabled_color = text_color
        btn.font_size = sp(max(MIN_FONT_SIZE, self.base_font_size + font_scale))
        return btn

    def _build_menu_view(self) -> None:
        self.menu_view = BoxLayout(orientation="vertical", spacing=14)

        # Yuqori qismda Yordam tugmasi
        help_bar = BoxLayout(size_hint_y=None, height=44)
        help_bar.add_widget(BoxLayout())
        self.btn_help = self._style_button(
            Button(text="Yordam", size_hint_x=None, width=110, on_press=self.open_help),
            bg_color=COLOR_CARD_BLUE,
            text_color=COLOR_TEXT_DARK,
            font_scale=-1,
        )
        help_bar.add_widget(self.btn_help)
        self.menu_view.add_widget(help_bar)

        # Sarlavha va yuklangan fayl ma'lumoti
        header_box = BoxLayout(orientation="vertical", size_hint_y=None, height=110, spacing=4)
        self.lbl_menu_title = Label(
            text="BOSH MENYU",
            color=COLOR_TEXT_DARK,
            bold=True,
            font_size=sp(24),
        )
        self.lbl_menu_info = Label(
            text="Test fayli yuklanmagan",
            color=COLOR_TEXT_DARK,
            halign="center",
            valign="middle",
        )
        self.lbl_menu_info.bind(size=self.lbl_menu_info.setter("text_size"))
        header_box.add_widget(self.lbl_menu_title)
        header_box.add_widget(self.lbl_menu_info)
        self.menu_view.add_widget(header_box)

        # Markaziy qator: Chapda Sozlamalar, O'rtada Start, O'ngda Fayl yuklash
        center_row = BoxLayout(size_hint_y=None, height=84, spacing=10)
        self.btn_menu_settings = self._style_button(
            Button(text="Sozlamalar", on_press=self.open_settings),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
            font_scale=-1,
        )
        self.btn_start = self._style_button(
            Button(text="Start", disabled=True, bold=True, on_press=lambda _b: self.start_quiz()),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
            font_scale=3,
        )
        self.btn_menu_load = self._style_button(
            Button(text="Fayl yuklash", on_press=self.open_file_chooser),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
            font_scale=-1,
        )
        center_row.add_widget(self.btn_menu_settings)
        center_row.add_widget(self.btn_start)
        center_row.add_widget(self.btn_menu_load)

        self.menu_view.add_widget(BoxLayout())
        self.menu_view.add_widget(center_row)
        self.menu_view.add_widget(BoxLayout())

        # Bosh menyu pastida Chiqish tugmasi
        menu_bottom = BoxLayout(size_hint_y=None, height=50)
        self.btn_menu_exit = self._style_button(
            Button(text="Chiqish", on_press=self.exit_app),
            bg_color=COLOR_BTN_DANGER,
            text_color=COLOR_TEXT_LIGHT,
        )
        menu_bottom.add_widget(self.btn_menu_exit)
        self.menu_view.add_widget(menu_bottom)

    def _build_quiz_view(self) -> None:
        self.quiz_view = BoxLayout(orientation="vertical", spacing=8)

        # 1. Yuqori panel: Jami testlar, joriy test raqami, taymer va Sozlamalar tugmasi
        top_panel = BoxLayout(orientation="vertical", size_hint_y=None, height=78, spacing=4)
        with top_panel.canvas.before:
            self._top_bg_color = Color(*COLOR_CARD_BLUE)
            self._top_bg_rect = Rectangle(pos=top_panel.pos, size=top_panel.size)
        top_panel.bind(
            pos=lambda inst, p: setattr(self._top_bg_rect, "pos", p),
            size=lambda inst, s: setattr(self._top_bg_rect, "size", s),
        )

        top_row1 = BoxLayout(size_hint_y=None, height=34, padding=(8, 2), spacing=8)
        self.lbl_quiz_progress = Label(
            text="Test 0 / 0",
            color=COLOR_TEXT_DARK,
            bold=True,
            halign="left",
            valign="middle",
        )
        self.lbl_quiz_progress.bind(size=self.lbl_quiz_progress.setter("text_size"))
        self.lbl_timer = Label(
            text="30s",
            color=COLOR_TEXT_DARK,
            bold=True,
            size_hint_x=None,
            width=70,
            halign="right",
            valign="middle",
        )
        self.lbl_timer.bind(size=self.lbl_timer.setter("text_size"))
        top_row1.add_widget(self.lbl_quiz_progress)
        top_row1.add_widget(self.lbl_timer)

        top_row2 = BoxLayout(size_hint_y=None, height=38, padding=(8, 0, 8, 4), spacing=8)
        self.lbl_score = Label(
            text="To'g'ri: 0",
            color=COLOR_TEXT_DARK,
            halign="left",
            valign="middle",
        )
        self.lbl_score.bind(size=self.lbl_score.setter("text_size"))
        self.btn_quiz_settings = self._style_button(
            Button(text="Sozlamalar", size_hint_x=None, width=125, on_press=self.open_settings),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
            font_scale=-2,
        )
        top_row2.add_widget(self.lbl_score)
        top_row2.add_widget(self.btn_quiz_settings)

        top_panel.add_widget(top_row1)
        top_panel.add_widget(top_row2)
        self.quiz_view.add_widget(top_panel)

        # 2. Oldingi test savoli va javobini ko'rsatuvchi blok
        self.prev_box = BoxLayout(orientation="vertical", size_hint_y=None, height=74, padding=(8, 6))
        with self.prev_box.canvas.before:
            self._prev_bg_color = Color(0.84, 0.92, 0.99, 1.0)
            self._prev_bg_rect = Rectangle(pos=self.prev_box.pos, size=self.prev_box.size)
        self.prev_box.bind(
            pos=lambda inst, p: setattr(self._prev_bg_rect, "pos", p),
            size=lambda inst, s: setattr(self._prev_bg_rect, "size", s),
        )
        self.lbl_prev_qa = Label(
            text="Oldingi savol: hali yo'q (1-test)",
            color=COLOR_TEXT_DARK,
            halign="left",
            valign="top",
        )
        self.lbl_prev_qa.bind(
            width=lambda inst, w: setattr(inst, "text_size", (w, None)),
            texture_size=lambda inst, ts: setattr(self.prev_box, "height", min(max(ts[1] + 14, 54), 130)),
        )
        self.prev_box.add_widget(self.lbl_prev_qa)
        self.quiz_view.add_widget(self.prev_box)

        # 3. Joriy savol matni
        self.q_scroll = ScrollView(size_hint_y=0.25)
        self.lbl_question = Label(
            text="",
            color=COLOR_TEXT_DARK,
            bold=True,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        self.lbl_question.bind(
            width=lambda inst, w: setattr(inst, "text_size", (w, None)),
            texture_size=lambda inst, ts: setattr(inst, "height", max(ts[1] + 10, 50)),
        )
        self.q_scroll.add_widget(self.lbl_question)
        self.quiz_view.add_widget(self.q_scroll)

        # 4. Variantlar ro'yxati
        self.scroll = ScrollView(size_hint_y=0.75)
        self.options_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=8)
        self.options_box.bind(minimum_height=self.options_box.setter("height"))
        self.scroll.add_widget(self.options_box)
        self.quiz_view.add_widget(self.scroll)

        # 5. Joriy javob izohi va "Keyingi savol" tugmasi
        self.lbl_feedback = Label(
            text="",
            color=COLOR_TEXT_DARK,
            bold=True,
            size_hint_y=None,
            height=54,
            halign="left",
            valign="middle",
        )
        self.lbl_feedback.bind(size=self.lbl_feedback.setter("text_size"))
        self.quiz_view.add_widget(self.lbl_feedback)

        self.btn_next = self._style_button(
            Button(text="Keyingi savol", size_hint_y=None, height=48, disabled=True, on_press=self.on_next_button),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
        )
        self.quiz_view.add_widget(self.btn_next)

        # 6. Pastki qism: Testni to'xtatish va Chiqish tugmalari
        bottom_bar = BoxLayout(size_hint_y=None, height=48, spacing=10)
        self.btn_stop = self._style_button(
            Button(text="Testni to'xtatish", on_press=self.stop_quiz),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
            font_scale=-1,
        )
        self.btn_exit = self._style_button(
            Button(text="Chiqish", on_press=self.exit_app),
            bg_color=COLOR_BTN_DANGER,
            text_color=COLOR_TEXT_LIGHT,
            font_scale=-1,
        )
        bottom_bar.add_widget(self.btn_stop)
        bottom_bar.add_widget(self.btn_exit)
        self.quiz_view.add_widget(bottom_bar)

    def show_main_menu(self) -> None:
        self._cancel_timer()
        self.mode = "menu"
        self.root_container.clear_widgets()
        self.root_container.add_widget(self.menu_view)
        self._refresh_menu_status()
        self.apply_font_size()

    def show_quiz_screen(self) -> None:
        self.mode = "quiz"
        self.root_container.clear_widgets()
        self.root_container.add_widget(self.quiz_view)
        self.apply_font_size()

    def _refresh_menu_status(self) -> None:
        if self.source_questions:
            self.lbl_menu_info.text = (
                f"Fayl: {self.loaded_file_name}\n"
                f"Jami testlar: {len(self.source_questions)} ta | Vaqt: {self.selected_time_label}"
            )
            self.btn_start.disabled = False
        else:
            self.lbl_menu_info.text = "Test ishlash uchun 'Fayl yuklash' orqali .json yoki .txt fayl tanlang."
            self.btn_start.disabled = True

    def change_font_size(self, delta: int) -> None:
        self.base_font_size = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, self.base_font_size + delta))
        self.apply_font_size()

    def apply_font_size(self) -> None:
        fs = self.base_font_size
        self.lbl_menu_title.font_size = sp(fs + 8)
        self.lbl_menu_info.font_size = sp(fs)
        self.lbl_quiz_progress.font_size = sp(fs)
        self.lbl_timer.font_size = sp(fs)
        self.lbl_score.font_size = sp(max(fs - 1, 11))
        self.lbl_prev_qa.font_size = sp(max(fs - 2, 11))
        self.lbl_question.font_size = sp(fs + 2)
        self.lbl_feedback.font_size = sp(max(fs - 1, 12))
        self.lbl_feedback.height = max(54, int(fs * 3.2))

        self._style_button(self.btn_help, COLOR_CARD_BLUE, COLOR_TEXT_DARK, -1)
        self._style_button(self.btn_menu_settings, COLOR_BTN_DEFAULT, COLOR_TEXT_DARK, -1)
        self._style_button(self.btn_start, COLOR_BTN_PRIMARY, COLOR_TEXT_LIGHT, 3)
        self._style_button(self.btn_menu_load, COLOR_BTN_DEFAULT, COLOR_TEXT_DARK, -1)
        self._style_button(self.btn_menu_exit, COLOR_BTN_DANGER, COLOR_TEXT_LIGHT, 0)

        self._style_button(self.btn_quiz_settings, COLOR_BTN_DEFAULT, COLOR_TEXT_DARK, -2)
        self._style_button(self.btn_next, COLOR_BTN_PRIMARY, COLOR_TEXT_LIGHT, 0)
        self._style_button(self.btn_stop, COLOR_BTN_DEFAULT, COLOR_TEXT_DARK, -1)
        self._style_button(self.btn_exit, COLOR_BTN_DANGER, COLOR_TEXT_LIGHT, -1)

        for btn in self.option_buttons:
            btn.font_size = sp(fs)

    def open_help(self, _instance) -> None:
        help_text = (
            "1. Bosh menyuda 'Fayl yuklash' tugmasi orqali .json yoki .txt test faylini tanlang.\n"
            "2. 'Sozlamalar' bo'limidan vaqt, savollarni aralashtirish va yozuv o'lchamini (A- / A+) sozlang.\n"
            "3. 'Start' tugmasi bilan testni boshlang.\n"
            "4. To'g'ri javob yashil, noto'g'ri javob qizil rangda ko'rinadi; 2-savoldan oldingi savol va javob ko'rinadi.\n"
            "5. Pastda 'Testni to'xtatish' (natijani saqlash) va 'Chiqish' tugmalari mavjud."
        )
        box = BoxLayout(orientation="vertical", padding=12, spacing=10)
        with box.canvas.before:
            Color(*COLOR_PASTEL_BLUE)
            rect = Rectangle(pos=box.pos, size=box.size)
        box.bind(
            pos=lambda inst, p: setattr(rect, "pos", p),
            size=lambda inst, s: setattr(rect, "size", s),
        )

        scroll = ScrollView()
        lbl = Label(text=help_text, color=COLOR_TEXT_DARK, size_hint_y=None, halign="left", valign="top")
        lbl.font_size = sp(max(self.base_font_size - 1, 13))
        lbl.bind(
            width=lambda inst, w: setattr(inst, "text_size", (w, None)),
            texture_size=lambda inst, ts: setattr(inst, "height", max(ts[1] + 10, 120)),
        )
        scroll.add_widget(lbl)

        btn_close = self._style_button(
            Button(text="Yopish", size_hint_y=None, height=44),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
        )
        popup = Popup(title="Yordam", content=box, size_hint=(0.92, 0.72))
        btn_close.bind(on_press=popup.dismiss)
        box.add_widget(scroll)
        box.add_widget(btn_close)
        popup.open()

    def _get_start_dir(self) -> str:
        for candidate in ("/storage/emulated/0/Download", "/sdcard/Download", "/storage/emulated/0", "/sdcard"):
            if os.path.exists(candidate):
                return candidate
        return os.getcwd()

    def show_message(self, title: str, text: str) -> None:
        box = BoxLayout(orientation="vertical", padding=12, spacing=10)
        with box.canvas.before:
            Color(*COLOR_PASTEL_BLUE)
            rect = Rectangle(pos=box.pos, size=box.size)
        box.bind(
            pos=lambda inst, p: setattr(rect, "pos", p),
            size=lambda inst, s: setattr(rect, "size", s),
        )
        lbl = Label(text=text, color=COLOR_TEXT_DARK, font_size=sp(self.base_font_size))
        lbl.bind(width=lambda inst, w: setattr(inst, "text_size", (w - 20, None)))
        btn = self._style_button(
            Button(text="OK", size_hint_y=None, height=44),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
        )
        popup = Popup(title=title, content=box, size_hint=(0.88, 0.45))
        btn.bind(on_press=popup.dismiss)
        box.add_widget(lbl)
        box.add_widget(btn)
        popup.open()

    def open_file_chooser(self, _instance) -> None:
        if platform == "android":
            self._open_android_picker()
            return

        content = BoxLayout(orientation="vertical", spacing=8, padding=8)
        chooser = FileChooserListView(path=self._get_start_dir(), filters=["*.json", "*.txt"])
        btns = BoxLayout(size_hint_y=None, height=46, spacing=8)
        btn_cancel = self._style_button(Button(text="Bekor qilish"))
        btn_select = self._style_button(
            Button(text="Tanlash"),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
        )
        btns.add_widget(btn_cancel)
        btns.add_widget(btn_select)
        content.add_widget(chooser)
        content.add_widget(btns)

        popup = Popup(title="Test faylini tanlang (.json / .txt)", content=content, size_hint=(0.95, 0.9))
        btn_cancel.bind(on_press=popup.dismiss)

        def _select(_btn):
            if not chooser.selection:
                return
            path = chooser.selection[0]
            popup.dismiss()
            self.load_file(path)

        btn_select.bind(on_press=_select)
        popup.open()

    def _open_android_picker(self) -> None:
        from android import mActivity
        from jnius import autoclass

        Intent = autoclass("android.content.Intent")
        intent = Intent(Intent.ACTION_OPEN_DOCUMENT)
        intent.addCategory(Intent.CATEGORY_OPENABLE)
        intent.setType("*/*")
        mActivity.startActivityForResult(intent, PICK_FILE_REQUEST)

    def _on_activity_result(self, request_code, result_code, intent) -> None:
        if request_code != PICK_FILE_REQUEST or result_code != -1 or intent is None:
            return
        uri = intent.getData()
        Clock.schedule_once(lambda _dt: self._load_android_uri(uri))

    def _load_android_uri(self, uri) -> None:
        try:
            from android import mActivity

            resolver = mActivity.getContentResolver()

            name = ""
            cursor = resolver.query(uri, None, None, None, None)
            if cursor is not None:
                if cursor.moveToFirst():
                    name = cursor.getString(cursor.getColumnIndex("_display_name"))
                cursor.close()

            fd = resolver.openFileDescriptor(uri, "r").detachFd()
            with os.fdopen(fd, "r", encoding="utf-8-sig") as f:
                raw = f.read()
        except Exception as exc:
            self.show_message("Xatolik", str(exc))
            return
        self._load_text(name, raw)

    def load_file(self, path: str) -> None:
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                raw = f.read()
        except Exception as exc:
            self.show_message("Xatolik", str(exc))
            return
        self._load_text(os.path.basename(path), raw)

    def _load_text(self, name: str, raw: str) -> None:
        try:
            lower = name.lower()
            if lower.endswith(".json"):
                questions = parse_json_questions(raw)
            elif lower.endswith(".txt"):
                questions = parse_txt_questions(raw)
            else:
                raise ValueError("Faqat .json yoki .txt fayl tanlang.")

            self.source_questions = questions
            self.loaded_file_name = name
            self._refresh_menu_status()
            self.show_message("Tayyor", f"Fayl yuklandi: {name}\nJami testlar: {len(questions)} ta.")
        except Exception as exc:
            self.show_message("Xatolik", str(exc))

    def open_settings(self, _instance) -> None:
        content = BoxLayout(orientation="vertical", padding=12, spacing=10)
        with content.canvas.before:
            Color(*COLOR_PASTEL_BLUE)
            rect = Rectangle(pos=content.pos, size=content.size)
        content.bind(
            pos=lambda inst, p: setattr(rect, "pos", p),
            size=lambda inst, s: setattr(rect, "size", s),
        )

        lbl_time = Label(text="Har bir savol vaqti (10s - 10m):", color=COLOR_TEXT_DARK, size_hint_y=None, height=26)
        spinner = Spinner(
            text=self.selected_time_label,
            values=[label for label, _ in TIME_PRESETS],
            size_hint_y=None,
            height=42,
        )
        content.add_widget(lbl_time)
        content.add_widget(spinner)

        # Harflarni katta va kichik qilish bo'limi
        font_header = BoxLayout(size_hint_y=None, height=38, spacing=8)
        lbl_font = Label(
            text=f"Harf o'lchami: {self.base_font_size} sp",
            color=COLOR_TEXT_DARK,
            halign="left",
            valign="middle",
        )
        lbl_font.bind(size=lbl_font.setter("text_size"))

        btn_a_minus = self._style_button(
            Button(text="A-", size_hint_x=None, width=48),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
        )
        btn_a_plus = self._style_button(
            Button(text="A+", size_hint_x=None, width=48),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
        )
        font_header.add_widget(lbl_font)
        font_header.add_widget(btn_a_minus)
        font_header.add_widget(btn_a_plus)
        content.add_widget(font_header)

        slider_font = Slider(
            min=MIN_FONT_SIZE,
            max=MAX_FONT_SIZE,
            value=self.base_font_size,
            step=1,
            size_hint_y=None,
            height=34,
        )

        def _sync_font_label(new_val: int):
            clamped = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, int(new_val)))
            slider_font.value = clamped
            lbl_font.text = f"Harf o'lchami: {clamped} sp"

        slider_font.bind(value=lambda _s, val: _sync_font_label(val))
        btn_a_minus.bind(on_press=lambda _b: _sync_font_label(slider_font.value - 2))
        btn_a_plus.bind(on_press=lambda _b: _sync_font_label(slider_font.value + 2))
        content.add_widget(slider_font)

        shuffle_row = BoxLayout(size_hint_y=None, height=38, spacing=8)
        chk_shuffle = CheckBox(active=self.shuffle_enabled, size_hint_x=None, width=40)
        lbl_shuffle = Label(text="Savollarni aralashtirish", color=COLOR_TEXT_DARK, halign="left", valign="middle")
        lbl_shuffle.bind(size=lbl_shuffle.setter("text_size"))
        shuffle_row.add_widget(chk_shuffle)
        shuffle_row.add_widget(lbl_shuffle)
        content.add_widget(shuffle_row)

        btn_save = self._style_button(
            Button(text="Saqlash", size_hint_y=None, height=46),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
        )
        content.add_widget(btn_save)

        popup = Popup(title="Sozlamalar", content=content, size_hint=(0.90, 0.72))

        def _save(_btn):
            self.selected_time_label = spinner.text
            self.shuffle_enabled = chk_shuffle.active
            self.base_font_size = int(slider_font.value)
            self.apply_font_size()
            if self.mode == "menu":
                self._refresh_menu_status()
            popup.dismiss()

        btn_save.bind(on_press=_save)
        popup.open()

    def start_quiz(self) -> None:
        if not self.source_questions:
            return
        self.questions = list(self.source_questions)
        if self.shuffle_enabled:
            random.shuffle(self.questions)

        self.current_index = 0
        self.correct_count = 0
        self.history_lines = []
        self.last_qa_summary = None
        self.show_quiz_screen()
        self.show_question()

    def show_question(self) -> None:
        self._cancel_timer()
        if self.current_index >= len(self.questions):
            self.finish_quiz(stopped_early=False)
            return

        q = self.questions[self.current_index]
        total = len(self.questions)
        num = self.current_index + 1

        self.answered_current = False
        self.lbl_quiz_progress.text = f"Test {num} / {total}"
        self.lbl_score.text = f"To'g'ri: {self.correct_count}"

        if self.last_qa_summary:
            self.lbl_prev_qa.text = f"Oldingi test:\n{self.last_qa_summary}"
        else:
            self.lbl_prev_qa.text = "Oldingi test: hali yo'q (birinchi test)"

        self.lbl_question.text = f"{num}. {q.question}"
        self.q_scroll.scroll_y = 1.0
        self.lbl_feedback.text = ""
        self.btn_next.disabled = True
        self.btn_next.text = "Natijani ko'rish" if num >= total else "Keyingi savol"

        self.options_box.clear_widgets()
        self.option_buttons = []

        for idx, opt_text in enumerate(q.options):
            btn = Button(
                text=opt_text,
                font_size=sp(self.base_font_size),
                background_normal="",
                background_down="",
                background_color=COLOR_BTN_DEFAULT,
                color=COLOR_TEXT_DARK,
                disabled_color=COLOR_TEXT_DARK,
                halign="left",
                valign="middle",
                padding=(14, 10),
                size_hint_y=None,
                on_press=lambda _b, chosen=idx: self.choose_answer(chosen),
            )
            btn.bind(
                width=lambda inst, w: setattr(inst, "text_size", (max(w - 28, 50), None)),
                texture_size=lambda inst, ts: setattr(inst, "height", max(ts[1] + 24, 52)),
            )
            self.option_buttons.append(btn)
            self.options_box.add_widget(btn)

        self.remaining_seconds = TIME_MAP[self.selected_time_label]
        self.lbl_timer.text = f"{self.remaining_seconds}s"
        self.timer_event = Clock.schedule_interval(self._tick_timer, 1)

    def _tick_timer(self, _dt) -> None:
        self.remaining_seconds -= 1
        self.lbl_timer.text = f"{max(self.remaining_seconds, 0)}s"
        if self.remaining_seconds <= 0:
            self._cancel_timer()
            self.choose_answer(-1)

    def _cancel_timer(self) -> None:
        if self.timer_event is not None:
            self.timer_event.cancel()
            self.timer_event = None

    def choose_answer(self, chosen_idx: int) -> None:
        if self.answered_current:
            return
        self.answered_current = True
        self._cancel_timer()

        q = self.questions[self.current_index]
        is_correct = chosen_idx == q.correct_index
        if is_correct:
            self.correct_count += 1

        # To'g'ri javob yashil, noto'g'ri tanlov qizil bo'ladi
        for idx, btn in enumerate(self.option_buttons):
            if idx == q.correct_index:
                btn.background_color = COLOR_CORRECT
                btn.color = COLOR_TEXT_LIGHT
            elif idx == chosen_idx:
                btn.background_color = COLOR_WRONG
                btn.color = COLOR_TEXT_LIGHT

        chosen_label = (
            q.options[chosen_idx] if 0 <= chosen_idx < len(q.options) else "Vaqt tugadi / Javob berilmadi"
        )
        correct_label = q.options[q.correct_index]
        mark = "TO'G'RI" if is_correct else "XATO"

        feedback = "To'g'ri!" if is_correct else ("Vaqt tugadi!" if chosen_idx < 0 else "Xato!")
        if q.explanation:
            feedback += f" Izoh: {q.explanation}"
        self.lbl_feedback.text = feedback
        self.lbl_score.text = f"To'g'ri: {self.correct_count}"

        self.history_lines.append(
            f"{self.current_index + 1}. [{mark}] {q.question}\n"
            f"   Tanlov: {chosen_label} | To'g'ri: {correct_label}"
        )
        self.last_qa_summary = (
            f"{self._shorten(q.question)}\n"
            f"Javobingiz: {self._shorten(chosen_label)} ({mark})\n"
            f"To'g'ri javob: {self._shorten(correct_label)}"
        )
        self.btn_next.disabled = False

    @staticmethod
    def _shorten(text: str, limit: int = 60) -> str:
        return text if len(text) <= limit else text[: limit - 3] + "..."

    def on_next_button(self, _instance) -> None:
        if not self.answered_current:
            return
        self.current_index += 1
        self.show_question()

    def stop_quiz(self, _instance) -> None:
        self.finish_quiz(stopped_early=True)

    def finish_quiz(self, stopped_early: bool) -> None:
        self._cancel_timer()

        answered = len(self.history_lines)
        total = len(self.questions)
        denom = answered if stopped_early else total
        percent = round((self.correct_count / denom) * 100) if denom else 0

        status_word = "To'xtatildi" if stopped_early else "Yakunlandi"
        summary = (
            f"Holat: {status_word}\n"
            f"Javob berilgan: {answered}/{total}\n"
            f"To'g'ri javoblar: {self.correct_count}/{denom} ({percent}%)"
        )

        message = summary
        if answered > 0:
            saved_path = self._save_result_file(summary)
            if saved_path:
                message += f"\nNatija saqlandi: {saved_path}"

        self.show_main_menu()
        self.show_message("Natija", message)

    def _save_result_file(self, summary: str) -> Optional[str]:
        try:
            fname = f"quiz_natija_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            text = summary + "\n\n" + "\n\n".join(self.history_lines)
            if platform == "android":
                return self._save_android(fname, text)
            full_path = os.path.join(self._get_start_dir(), fname)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(text)
            return full_path
        except Exception:
            return None

    def _save_android(self, fname: str, text: str) -> str:
        from android import mActivity
        from jnius import autoclass

        # Android 10 dan past: ilovaning o'z papkasiga yoziladi
        if autoclass("android.os.Build$VERSION").SDK_INT < 29:
            full_path = os.path.join(mActivity.getExternalFilesDir(None).getAbsolutePath(), fname)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(text)
            return full_path

        # Android 10+: "Download" papkasiga MediaStore orqali yoziladi
        ContentValues = autoclass("android.content.ContentValues")
        Downloads = autoclass("android.provider.MediaStore$Downloads")
        values = ContentValues()
        values.put("_display_name", fname)
        values.put("mime_type", "text/plain")
        resolver = mActivity.getContentResolver()
        uri = resolver.insert(Downloads.EXTERNAL_CONTENT_URI, values)
        fd = resolver.openFileDescriptor(uri, "w").detachFd()
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        return f"Download/{fname}"

    def exit_app(self, _instance) -> None:
        self._cancel_timer()
        App.get_running_app().stop()


class OfflineQuizApp(App):
    def build(self):
        self.title = "Offline Quiz"
        return OfflineQuizController()


if __name__ == "__main__":
    OfflineQuizApp().run()
