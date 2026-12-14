import datetime
import json
import os
import random
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Rectangle
from kivy.metrics import dp, sp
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
MIN_QUIZ_QUESTIONS = 30

# Past ochiq ko'k fon va ranglar (RGBA)
COLOR_PASTEL_BLUE = (0.73, 0.87, 0.98, 1.0)
COLOR_CARD_BLUE = (0.60, 0.80, 0.96, 1.0)
COLOR_NAV_BAR = (0.83, 0.92, 0.99, 1.0)
COLOR_BTN_DEFAULT = (0.96, 0.98, 1.0, 1.0)
COLOR_BTN_PRIMARY = (0.20, 0.52, 0.85, 1.0)
COLOR_BTN_DANGER = (0.85, 0.30, 0.30, 1.0)
COLOR_CORRECT = (0.15, 0.75, 0.35, 1.0)
COLOR_WRONG = (0.90, 0.24, 0.24, 1.0)
COLOR_TEXT_DARK = (0.06, 0.13, 0.24, 1.0)
COLOR_TEXT_LIGHT = (1.0, 1.0, 1.0, 1.0)

MIN_FONT_SIZE = 12
MAX_FONT_SIZE = 28
DEFAULT_FONT_SIZE = 15


@dataclass
class QuestionItem:
    question: str
    options: List[str]
    correct_index: int
    explanation: Optional[str] = None


@dataclass
class AnswerRecord:
    chosen_idx: int
    is_correct: bool
    chosen_label: str
    correct_label: str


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
        self.remaining_seconds: int = 30
        self.timer_event = None
        self.answered_map: Dict[int, AnswerRecord] = {}
        self.option_buttons: List[Button] = []
        self.nav_buttons: List[Button] = []

        self.selected_time_label = "30s"
        self.shuffle_enabled = True
        self.question_limit: Optional[int] = None
        self.base_font_size = DEFAULT_FONT_SIZE
        self.mode: str = "menu"

        if platform == "android":
            from android import activity

            activity.bind(on_activity_result=self._on_activity_result)

        self.root_container = BoxLayout(
            orientation="vertical",
            padding=[dp(10), dp(14), dp(10), dp(10)],
            spacing=dp(8),
        )
        self.add_widget(self.root_container)

        self._build_menu_view()
        self._build_quiz_view()
        self._load_cached_data()
        self.show_main_menu()

    def _get_storage_dir(self) -> str:
        app = App.get_running_app()
        if app is not None and getattr(app, "user_data_dir", None):
            os.makedirs(app.user_data_dir, exist_ok=True)
            return app.user_data_dir
        if platform == "android":
            try:
                from android import mActivity

                ext_dir = mActivity.getExternalFilesDir(None)
                if ext_dir is not None:
                    path = ext_dir.getAbsolutePath()
                    os.makedirs(path, exist_ok=True)
                    return path
            except Exception:
                pass
        return os.getcwd()

    def _cache_file_path(self) -> str:
        return os.path.join(self._get_storage_dir(), "cached_questions.json")

    def _prefs_file_path(self) -> str:
        return os.path.join(self._get_storage_dir(), "quiz_prefs.json")

    def _get_min_selectable_count(self, total_available: int) -> int:
        if total_available <= 0:
            return 0
        return min(MIN_QUIZ_QUESTIONS, total_available)

    def _normalize_question_limit(self) -> int:
        total = len(self.source_questions)
        if total == 0:
            return 0
        min_q = self._get_min_selectable_count(total)
        if self.question_limit is None:
            return total
        return max(min_q, min(total, int(self.question_limit)))

    def _save_preferences(self) -> None:
        try:
            prefs = {
                "selected_time_label": self.selected_time_label,
                "shuffle_enabled": self.shuffle_enabled,
                "question_limit": self.question_limit,
                "base_font_size": self.base_font_size,
            }
            with open(self._prefs_file_path(), "w", encoding="utf-8") as f:
                json.dump(prefs, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _save_questions_to_memory(self) -> None:
        try:
            payload = {
                "file_name": self.loaded_file_name,
                "questions": [
                    {
                        "question": q.question,
                        "options": q.options,
                        "correct": q.correct_index,
                        "explanation": q.explanation,
                    }
                    for q in self.source_questions
                ],
            }
            with open(self._cache_file_path(), "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            self._save_preferences()
        except Exception:
            pass

    def _load_cached_data(self) -> None:
        try:
            prefs_path = self._prefs_file_path()
            if os.path.exists(prefs_path):
                with open(prefs_path, "r", encoding="utf-8") as f:
                    prefs = json.load(f)
                t_label = prefs.get("selected_time_label")
                if t_label in TIME_MAP:
                    self.selected_time_label = t_label
                if isinstance(prefs.get("shuffle_enabled"), bool):
                    self.shuffle_enabled = prefs["shuffle_enabled"]
                q_lim = prefs.get("question_limit")
                if isinstance(q_lim, int) and q_lim > 0:
                    self.question_limit = q_lim
                f_size = prefs.get("base_font_size")
                if isinstance(f_size, int) and MIN_FONT_SIZE <= f_size <= MAX_FONT_SIZE:
                    self.base_font_size = f_size
        except Exception:
            pass

        try:
            cache_path = self._cache_file_path()
            if os.path.exists(cache_path):
                with open(cache_path, "r", encoding="utf-8") as f:
                    payload = json.load(f)
                raw_questions = payload.get("questions", [])
                questions = parse_json_questions(json.dumps(raw_questions, ensure_ascii=False))
                if questions:
                    self.source_questions = questions
                    self.loaded_file_name = str(payload.get("file_name") or "Xotiradagi testlar")
                    if self.question_limit is None:
                        self.question_limit = len(questions)
                    else:
                        self.question_limit = self._normalize_question_limit()
        except Exception:
            pass

    def clear_stored_cache(self, _instance) -> None:
        for path in (self._cache_file_path(), self._prefs_file_path()):
            try:
                if os.path.exists(path):
                    os.remove(path)
            except Exception:
                pass
        self.source_questions = []
        self.loaded_file_name = ""
        self.question_limit = None
        self._refresh_menu_status()
        self.show_message("Tozalandi", "Xotiradagi saqlangan test fayli o'chirildi.")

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
        self.menu_view = BoxLayout(orientation="vertical", spacing=dp(12))

        help_bar = BoxLayout(size_hint_y=None, height=dp(42), spacing=dp(8))
        self.btn_clear_cache = self._style_button(
            Button(text="Xotirani tozalash", size_hint_x=None, width=dp(140), on_press=self.clear_stored_cache),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
            font_scale=-2,
        )
        help_bar.add_widget(self.btn_clear_cache)
        help_bar.add_widget(BoxLayout())
        self.btn_help = self._style_button(
            Button(text="Yordam", size_hint_x=None, width=dp(100), on_press=self.open_help),
            bg_color=COLOR_CARD_BLUE,
            text_color=COLOR_TEXT_DARK,
            font_scale=-1,
        )
        help_bar.add_widget(self.btn_help)
        self.menu_view.add_widget(help_bar)

        header_box = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(120), spacing=dp(4))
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

        center_row = BoxLayout(size_hint_y=None, height=dp(76), spacing=dp(8))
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

        menu_bottom = BoxLayout(size_hint_y=None, height=dp(48))
        self.btn_menu_exit = self._style_button(
            Button(text="Chiqish", on_press=self.exit_app),
            bg_color=COLOR_BTN_DANGER,
            text_color=COLOR_TEXT_LIGHT,
        )
        menu_bottom.add_widget(self.btn_menu_exit)
        self.menu_view.add_widget(menu_bottom)

    def _build_quiz_view(self) -> None:
        self.quiz_view = BoxLayout(orientation="vertical", spacing=dp(6))

        top_panel = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            height=dp(72),
            padding=[dp(6), dp(4)],
            spacing=dp(2),
        )
        with top_panel.canvas.before:
            Color(*COLOR_CARD_BLUE)
            self._top_bg_rect = Rectangle(pos=top_panel.pos, size=top_panel.size)
        top_panel.bind(
            pos=lambda inst, p: setattr(self._top_bg_rect, "pos", p),
            size=lambda inst, s: setattr(self._top_bg_rect, "size", s),
        )

        top_row1 = BoxLayout(size_hint_y=None, height=dp(28), spacing=dp(6))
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
            width=dp(58),
            halign="right",
            valign="middle",
        )
        self.lbl_timer.bind(size=self.lbl_timer.setter("text_size"))
        top_row1.add_widget(self.lbl_quiz_progress)
        top_row1.add_widget(self.lbl_timer)

        top_row2 = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(6))
        self.lbl_score = Label(
            text="To'g'ri: 0 / 0",
            color=COLOR_TEXT_DARK,
            halign="left",
            valign="middle",
        )
        self.lbl_score.bind(size=self.lbl_score.setter("text_size"))
        self.btn_quiz_settings = self._style_button(
            Button(text="Sozlamalar", size_hint_x=None, width=dp(106), on_press=self.open_settings),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
            font_scale=-2,
        )
        top_row2.add_widget(self.lbl_score)
        top_row2.add_widget(self.btn_quiz_settings)

        top_panel.add_widget(top_row1)
        top_panel.add_widget(top_row2)
        self.quiz_view.add_widget(top_panel)

        nav_wrapper = BoxLayout(size_hint_y=None, height=dp(44), padding=[dp(4), dp(3)])
        with nav_wrapper.canvas.before:
            Color(*COLOR_NAV_BAR)
            self._nav_bg_rect = Rectangle(pos=nav_wrapper.pos, size=nav_wrapper.size)
        nav_wrapper.bind(
            pos=lambda inst, p: setattr(self._nav_bg_rect, "pos", p),
            size=lambda inst, s: setattr(self._nav_bg_rect, "size", s),
        )
        self.nav_scroll = ScrollView(
            do_scroll_x=True,
            do_scroll_y=False,
            bar_width=dp(3),
        )
        self.nav_box = BoxLayout(
            orientation="horizontal",
            size_hint_x=None,
            size_hint_y=1,
            spacing=dp(5),
        )
        self.nav_box.bind(minimum_width=self.nav_box.setter("width"))
        self.nav_scroll.add_widget(self.nav_box)
        nav_wrapper.add_widget(self.nav_scroll)
        self.quiz_view.add_widget(nav_wrapper)

        self.q_scroll = ScrollView(
            size_hint_y=None,
            height=dp(96),
            do_scroll_x=False,
            do_scroll_y=True,
            bar_width=dp(3),
        )
        self.lbl_question = Label(
            text="",
            color=COLOR_TEXT_DARK,
            bold=True,
            size_hint_y=None,
            height=dp(40),
            halign="left",
            valign="top",
        )
        self.lbl_question.bind(
            width=lambda inst, w: setattr(inst, "text_size", (max(w - dp(4), dp(20)), None)),
            texture_size=self._update_question_label_height,
        )
        self.q_scroll.add_widget(self.lbl_question)
        self.quiz_view.add_widget(self.q_scroll)

        self.scroll = ScrollView(
            size_hint_y=1,
            do_scroll_x=False,
            do_scroll_y=True,
            bar_width=dp(4),
        )
        self.options_box = BoxLayout(
            orientation="vertical",
            size_hint_y=None,
            spacing=dp(7),
            padding=[0, dp(2)],
        )
        self.options_box.bind(minimum_height=self.options_box.setter("height"))
        self.scroll.add_widget(self.options_box)
        self.quiz_view.add_widget(self.scroll)

        self.lbl_feedback = Label(
            text="",
            color=COLOR_TEXT_DARK,
            bold=True,
            size_hint_y=None,
            height=dp(36),
            halign="left",
            valign="middle",
        )
        self.lbl_feedback.bind(size=self.lbl_feedback.setter("text_size"))
        self.quiz_view.add_widget(self.lbl_feedback)

        self.btn_next = self._style_button(
            Button(text="Keyingi savol", size_hint_y=None, height=dp(44), on_press=self.on_next_button),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
        )
        self.quiz_view.add_widget(self.btn_next)

        bottom_bar = BoxLayout(size_hint_y=None, height=dp(44), spacing=dp(8))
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

    def _update_question_label_height(self, inst: Label, texture_size) -> None:
        inst.height = max(texture_size[1] + dp(8), dp(36))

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
        total = len(self.source_questions)
        if total > 0:
            active_count = self._normalize_question_limit()
            order_mode = "Aralash" if self.shuffle_enabled else "Ketma-ket"
            self.lbl_menu_info.text = (
                f"Fayl: {self.loaded_file_name} (xotirada)\n"
                f"Jami: {total} ta | Tanlangan: {active_count} ta | Tartib: {order_mode} | Vaqt: {self.selected_time_label}"
            )
            self.btn_start.disabled = False
            self.btn_clear_cache.disabled = False
        else:
            self.lbl_menu_info.text = "Test ishlash uchun 'Fayl yuklash' orqali .json yoki .txt fayl tanlang."
            self.btn_start.disabled = True
            self.btn_clear_cache.disabled = True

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
        self.lbl_question.font_size = sp(fs + 1)
        self.lbl_feedback.font_size = sp(max(fs - 1, 12))
        self.lbl_feedback.height = max(dp(36), sp(fs * 2.1))

        self._style_button(self.btn_clear_cache, COLOR_BTN_DEFAULT, COLOR_TEXT_DARK, -2)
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
        for btn in self.nav_buttons:
            btn.font_size = sp(max(fs - 2, 11))

    def _rebuild_nav_numbers(self) -> None:
        self.nav_box.clear_widgets()
        self.nav_buttons = []
        for idx in range(len(self.questions)):
            btn = Button(
                text=str(idx + 1),
                size_hint=(None, 1),
                width=dp(38),
                on_press=lambda _b, target=idx: self.go_to_question(target),
            )
            self.nav_buttons.append(btn)
            self.nav_box.add_widget(btn)
        self._refresh_nav_styles()

    def _refresh_nav_styles(self) -> None:
        for idx, btn in enumerate(self.nav_buttons):
            rec = self.answered_map.get(idx)
            is_current = idx == self.current_index
            if rec is not None:
                bg = COLOR_CORRECT if rec.is_correct else COLOR_WRONG
                fg = COLOR_TEXT_LIGHT
            elif is_current:
                bg = COLOR_BTN_PRIMARY
                fg = COLOR_TEXT_LIGHT
            else:
                bg = COLOR_BTN_DEFAULT
                fg = COLOR_TEXT_DARK

            self._style_button(btn, bg_color=bg, text_color=fg, font_scale=-2)
            btn.bold = is_current

        if 0 <= self.current_index < len(self.nav_buttons):
            Clock.schedule_once(lambda _dt: self._scroll_nav_to_current(), 0.05)

    def _scroll_nav_to_current(self) -> None:
        if not self.nav_buttons or self.nav_box.width <= self.nav_scroll.width:
            return
        target_btn = self.nav_buttons[self.current_index]
        max_scroll = max(self.nav_box.width - self.nav_scroll.width, 1)
        desired_x = max(0.0, min(max_scroll, target_btn.center_x - self.nav_scroll.width / 2))
        self.nav_scroll.scroll_x = desired_x / max_scroll

    def go_to_question(self, index: int) -> None:
        if 0 <= index < len(self.questions):
            self.current_index = index
            self.show_question()

    def open_help(self, _instance) -> None:
        help_text = (
            "1. Bosh menyuda 'Fayl yuklash' orqali .json yoki .txt test faylini tanlang. Fayl xotirada saqlanadi.\n"
            "2. 'Sozlamalar' bo'limidan yechiladigan testlar sonini (eng kami 30 ta), taxminiy aralash tartibni, vaqtni va harf o'lchamini (A- / A+) sozlang.\n"
            "3. 'Start' tugmasi bilan testni boshlang.\n"
            "4. Yuqoridagi raqamlar orqali istalgan savolga o'tishingiz mumkin (yashil — to'g'ri, qizil — xato).\n"
            "5. 'Testni to'xtatish' natijani saqlab bosh menyuga qaytaradi, 'Chiqish' esa dasturni yopadi."
        )
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(10))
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
            texture_size=lambda inst, ts: setattr(inst, "height", max(ts[1] + dp(10), dp(120))),
        )
        scroll.add_widget(lbl)

        btn_close = self._style_button(
            Button(text="Yopish", size_hint_y=None, height=dp(44)),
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
        box = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(10))
        with box.canvas.before:
            Color(*COLOR_PASTEL_BLUE)
            rect = Rectangle(pos=box.pos, size=box.size)
        box.bind(
            pos=lambda inst, p: setattr(rect, "pos", p),
            size=lambda inst, s: setattr(rect, "size", s),
        )
        lbl = Label(text=text, color=COLOR_TEXT_DARK, font_size=sp(self.base_font_size))
        lbl.bind(width=lambda inst, w: setattr(inst, "text_size", (w - dp(20), None)))
        btn = self._style_button(
            Button(text="OK", size_hint_y=None, height=dp(44)),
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

        content = BoxLayout(orientation="vertical", spacing=dp(8), padding=dp(8))
        chooser = FileChooserListView(path=self._get_start_dir(), filters=["*.json", "*.txt"])
        btns = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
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
            self.question_limit = self._get_min_selectable_count(len(questions)) if len(questions) >= MIN_QUIZ_QUESTIONS else len(questions)
            self._save_questions_to_memory()
            self._refresh_menu_status()
            self.show_message(
                "Tayyor",
                f"Fayl yuklandi va xotiraga saqlandi: {name}\nJami testlar: {len(questions)} ta.",
            )
        except Exception as exc:
            self.show_message("Xatolik", str(exc))

    def open_settings(self, _instance) -> None:
        content = BoxLayout(orientation="vertical", padding=dp(12), spacing=dp(8))
        with content.canvas.before:
            Color(*COLOR_PASTEL_BLUE)
            rect = Rectangle(pos=content.pos, size=content.size)
        content.bind(
            pos=lambda inst, p: setattr(rect, "pos", p),
            size=lambda inst, s: setattr(rect, "size", s),
        )

        # 1. Har bir savol vaqti
        lbl_time = Label(text="Har bir savol vaqti (10s - 10m):", color=COLOR_TEXT_DARK, size_hint_y=None, height=dp(24))
        spinner = Spinner(
            text=self.selected_time_label,
            values=[label for label, _ in TIME_PRESETS],
            size_hint_y=None,
            height=dp(38),
        )
        content.add_widget(lbl_time)
        content.add_widget(spinner)

        # 2. Yechiladigan testlar soni (eng kami 30 ta)
        total_avail = len(self.source_questions)
        min_q = self._get_min_selectable_count(total_avail)
        current_lim = self._normalize_question_limit() if total_avail > 0 else 0

        count_header = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(6))
        lbl_count = Label(
            text=f"Testlar soni: {current_lim} / {total_avail} (min: {min_q})",
            color=COLOR_TEXT_DARK,
            halign="left",
            valign="middle",
        )
        lbl_count.bind(size=lbl_count.setter("text_size"))
        btn_q_minus = self._style_button(
            Button(text="-", size_hint_x=None, width=dp(42), disabled=total_avail <= min_q),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
        )
        btn_q_plus = self._style_button(
            Button(text="+", size_hint_x=None, width=dp(42), disabled=total_avail <= min_q),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
        )
        count_header.add_widget(lbl_count)
        count_header.add_widget(btn_q_minus)
        count_header.add_widget(btn_q_plus)
        content.add_widget(count_header)

        slider_count = Slider(
            min=max(min_q, 1),
            max=max(total_avail, 1),
            value=max(current_lim, 1),
            step=1,
            disabled=total_avail <= 1,
            size_hint_y=None,
            height=dp(30),
        )

        def _sync_count(new_val: int):
            if total_avail == 0:
                return
            clamped = max(min_q, min(total_avail, int(new_val)))
            slider_count.value = clamped
            lbl_count.text = f"Testlar soni: {clamped} / {total_avail} (min: {min_q})"

        slider_count.bind(value=lambda _s, val: _sync_count(val))
        btn_q_minus.bind(on_press=lambda _b: _sync_count(slider_count.value - 5))
        btn_q_plus.bind(on_press=lambda _b: _sync_count(slider_count.value + 5))
        content.add_widget(slider_count)

        # 3. Harf o'lchami (A- / A+)
        font_header = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(6))
        lbl_font = Label(
            text=f"Harf o'lchami: {self.base_font_size} sp",
            color=COLOR_TEXT_DARK,
            halign="left",
            valign="middle",
        )
        lbl_font.bind(size=lbl_font.setter("text_size"))
        btn_a_minus = self._style_button(
            Button(text="A-", size_hint_x=None, width=dp(44)),
            bg_color=COLOR_BTN_DEFAULT,
            text_color=COLOR_TEXT_DARK,
        )
        btn_a_plus = self._style_button(
            Button(text="A+", size_hint_x=None, width=dp(44)),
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
            height=dp(30),
        )

        def _sync_font(new_val: int):
            clamped = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, int(new_val)))
            slider_font.value = clamped
            lbl_font.text = f"Harf o'lchami: {clamped} sp"

        slider_font.bind(value=lambda _s, val: _sync_font(val))
        btn_a_minus.bind(on_press=lambda _b: _sync_font(slider_font.value - 2))
        btn_a_plus.bind(on_press=lambda _b: _sync_font(slider_font.value + 2))
        content.add_widget(slider_font)

        # 4. Taxminiy aralash tartibda berish
        shuffle_row = BoxLayout(size_hint_y=None, height=dp(34), spacing=dp(6))
        chk_shuffle = CheckBox(active=self.shuffle_enabled, size_hint_x=None, width=dp(38))
        lbl_shuffle = Label(
            text="Taxminiy aralash tartibda berish",
            color=COLOR_TEXT_DARK,
            halign="left",
            valign="middle",
        )
        lbl_shuffle.bind(size=lbl_shuffle.setter("text_size"))
        shuffle_row.add_widget(chk_shuffle)
        shuffle_row.add_widget(lbl_shuffle)
        content.add_widget(shuffle_row)

        btn_save = self._style_button(
            Button(text="Saqlash", size_hint_y=None, height=dp(44)),
            bg_color=COLOR_BTN_PRIMARY,
            text_color=COLOR_TEXT_LIGHT,
        )
        content.add_widget(btn_save)

        popup = Popup(title="Sozlamalar", content=content, size_hint=(0.92, 0.84))

        def _save(_btn):
            self.selected_time_label = spinner.text
            self.shuffle_enabled = chk_shuffle.active
            self.base_font_size = int(slider_font.value)
            if total_avail > 0:
                self.question_limit = int(slider_count.value)
            self._save_preferences()
            self.apply_font_size()
            if self.mode == "menu":
                self._refresh_menu_status()
            popup.dismiss()

        btn_save.bind(on_press=_save)
        popup.open()

    def _build_session_questions(self) -> List[QuestionItem]:
        pool = list(self.source_questions)
        if not pool:
            return []

        if self.shuffle_enabled:
            random.shuffle(pool)

        limit = self._normalize_question_limit()
        selected = pool[:limit]

        prepared: List[QuestionItem] = []
        for q in selected:
            if self.shuffle_enabled:
                indexed_opts = list(enumerate(q.options))
                random.shuffle(indexed_opts)
                new_options = [opt for _, opt in indexed_opts]
                new_correct = next(i for i, (orig_i, _) in enumerate(indexed_opts) if orig_i == q.correct_index)
                prepared.append(
                    QuestionItem(
                        question=q.question,
                        options=new_options,
                        correct_index=new_correct,
                        explanation=q.explanation,
                    )
                )
            else:
                prepared.append(
                    QuestionItem(
                        question=q.question,
                        options=list(q.options),
                        correct_index=q.correct_index,
                        explanation=q.explanation,
                    )
                )
        return prepared

    def start_quiz(self) -> None:
        if not self.source_questions:
            return
        self.questions = self._build_session_questions()
        self.current_index = 0
        self.answered_map = {}
        self.show_quiz_screen()
        self._rebuild_nav_numbers()
        self.show_question()

    def _get_correct_count(self) -> int:
        return sum(1 for rec in self.answered_map.values() if rec.is_correct)

    def show_question(self) -> None:
        self._cancel_timer()
        total = len(self.questions)
        if total == 0:
            return

        if self.current_index < 0:
            self.current_index = 0
        elif self.current_index >= total:
            self.finish_quiz(stopped_early=False)
            return

        q = self.questions[self.current_index]
        num = self.current_index + 1

        self.lbl_quiz_progress.text = f"Test {num} / {total}"
        self.lbl_score.text = f"To'g'ri: {self._get_correct_count()} / {len(self.answered_map)}"
        self.lbl_question.text = f"{num}. {q.question}"
        self.q_scroll.scroll_y = 1.0
        self.btn_next.text = "Yakunlash" if num >= total else "Keyingi savol"

        self.options_box.clear_widgets()
        self.option_buttons = []

        existing_rec = self.answered_map.get(self.current_index)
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
                padding=[dp(12), dp(8)],
                size_hint_y=None,
                height=dp(48),
                on_press=lambda _b, chosen=idx: self.choose_answer(chosen),
            )
            btn.bind(
                width=lambda inst, w: setattr(inst, "text_size", (max(w - dp(24), dp(40)), None)),
                texture_size=lambda inst, ts: setattr(inst, "height", max(ts[1] + dp(18), dp(46))),
            )
            self.option_buttons.append(btn)
            self.options_box.add_widget(btn)

        if existing_rec is not None:
            self._paint_answer_buttons(existing_rec.chosen_idx, q.correct_index)
            self.lbl_feedback.text = self._format_feedback(existing_rec, q.explanation)
            self.lbl_timer.text = "--"
        else:
            self.lbl_feedback.text = ""
            self.remaining_seconds = TIME_MAP[self.selected_time_label]
            self.lbl_timer.text = f"{self.remaining_seconds}s"
            self.timer_event = Clock.schedule_interval(self._tick_timer, 1)

        self._refresh_nav_styles()

    def _paint_answer_buttons(self, chosen_idx: int, correct_idx: int) -> None:
        for idx, btn in enumerate(self.option_buttons):
            if idx == correct_idx:
                btn.background_color = COLOR_CORRECT
                btn.color = COLOR_TEXT_LIGHT
            elif idx == chosen_idx:
                btn.background_color = COLOR_WRONG
                btn.color = COLOR_TEXT_LIGHT

    @staticmethod
    def _format_feedback(rec: AnswerRecord, explanation: Optional[str]) -> str:
        msg = "To'g'ri!" if rec.is_correct else ("Vaqt tugadi!" if rec.chosen_idx < 0 else "Xato!")
        if explanation:
            msg += f" Izoh: {explanation}"
        return msg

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
        if self.current_index in self.answered_map:
            return
        self._cancel_timer()

        q = self.questions[self.current_index]
        is_correct = chosen_idx == q.correct_index
        chosen_label = (
            q.options[chosen_idx] if 0 <= chosen_idx < len(q.options) else "Vaqt tugadi / Javob berilmadi"
        )
        correct_label = q.options[q.correct_index]

        rec = AnswerRecord(
            chosen_idx=chosen_idx,
            is_correct=is_correct,
            chosen_label=chosen_label,
            correct_label=correct_label,
        )
        self.answered_map[self.current_index] = rec

        self._paint_answer_buttons(chosen_idx, q.correct_index)
        self.lbl_feedback.text = self._format_feedback(rec, q.explanation)
        self.lbl_score.text = f"To'g'ri: {self._get_correct_count()} / {len(self.answered_map)}"
        self._refresh_nav_styles()

    def on_next_button(self, _instance) -> None:
        if self.current_index + 1 >= len(self.questions):
            self.finish_quiz(stopped_early=False)
        else:
            self.current_index += 1
            self.show_question()

    def stop_quiz(self, _instance) -> None:
        self.finish_quiz(stopped_early=True)

    def finish_quiz(self, stopped_early: bool) -> None:
        self._cancel_timer()

        answered = len(self.answered_map)
        total = len(self.questions)
        correct_total = self._get_correct_count()
        denom = answered if stopped_early else total
        percent = round((correct_total / denom) * 100) if denom else 0

        status_word = "To'xtatildi" if stopped_early else "Yakunlandi"
        summary = (
            f"Holat: {status_word}\n"
            f"Javob berilgan: {answered}/{total}\n"
            f"To'g'ri javoblar: {correct_total}/{denom} ({percent}%)"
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
            history_lines: List[str] = []
            for idx in sorted(self.answered_map.keys()):
                rec = self.answered_map[idx]
                q = self.questions[idx]
                mark = "TOG'RI" if rec.is_correct else "XATO"
                history_lines.append(
                    f"{idx + 1}. [{mark}] {q.question}\n"
                    f"   Tanlov: {rec.chosen_label} | To'g'ri: {rec.correct_label}"
                )
            text = summary + "\n\n" + "\n\n".join(history_lines)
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

        if autoclass("android.os.Build$VERSION").SDK_INT < 29:
            full_path = os.path.join(mActivity.getExternalFilesDir(None).getAbsolutePath(), fname)
            with open(full_path, "w", encoding="utf-8") as f:
                f.write(text)
            return full_path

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
