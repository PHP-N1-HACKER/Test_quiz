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

# Orqa fon va tugma ranglari (RGBA)
COLOR_BG_BLUE = (0.07, 0.24, 0.52, 1.0)      # Asosiy ko'k orqa fon
COLOR_DEFAULT = (0.93, 0.97, 1.0, 1.0)      # Oddiy variant tugmasi (och ko'kish-oq)
COLOR_CORRECT = (0.15, 0.78, 0.35, 1.0)     # To'g'ri javob (yorqin yashil)
COLOR_WRONG = (0.92, 0.24, 0.24, 1.0)       # Noto'g'ri javob (yorqin qizil)
COLOR_TEXT_DARK = (0.07, 0.12, 0.22, 1.0)   # Variant matni rangi
COLOR_TEXT_LIGHT = (1.0, 1.0, 1.0, 1.0)     # Oq matn

MIN_FONT_SIZE = 12
MAX_FONT_SIZE = 32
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


class OfflineQuizLayout(BoxLayout):
    def __init__(self, **kwargs):
        super().__init__(orientation="vertical", padding=12, spacing=10, **kwargs)

        # Orqa fonni ko'k rangga bo'yash
        Window.clearcolor = COLOR_BG_BLUE
        with self.canvas.before:
            self._bg_color = Color(*COLOR_BG_BLUE)
            self._bg_rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._update_bg_rect, size=self._update_bg_rect)

        self.source_questions: List[QuestionItem] = []
        self.questions: List[QuestionItem] = []
        self.current_index: int = 0
        self.correct_count: int = 0
        self.remaining_seconds: int = 30
        self.timer_event = None
        self.answered_current: bool = False
        self.history_lines: List[str] = []
        self.option_buttons: List[Button] = []

        self.selected_time_label = "30s"
        self.shuffle_enabled = False
        self.base_font_size = DEFAULT_FONT_SIZE

        if platform == "android":
            from android import activity

            activity.bind(on_activity_result=self._on_activity_result)

        # Yuqori tugmalar paneli + Shrift o'lchami tugmalari (A- / A+)
        top_bar = BoxLayout(size_hint_y=None, height=48, spacing=6)
        self.btn_load = Button(text="Fayl", on_press=self.open_file_chooser)
        self.btn_settings = Button(text="Sozlama", on_press=self.open_settings)
        self.btn_font_down = Button(
            text="A-",
            size_hint_x=None,
            width=46,
            on_press=lambda _b: self.change_font_size(-2),
        )
        self.btn_font_up = Button(
            text="A+",
            size_hint_x=None,
            width=46,
            on_press=lambda _b: self.change_font_size(2),
        )
        self.btn_stop = Button(text="To'xtatish", disabled=True, on_press=self.stop_quiz)

        top_bar.add_widget(self.btn_load)
        top_bar.add_widget(self.btn_settings)
        top_bar.add_widget(self.btn_font_down)
        top_bar.add_widget(self.btn_font_up)
        top_bar.add_widget(self.btn_stop)
        self.add_widget(top_bar)

        # Holat va taymer qatori
        status_bar = BoxLayout(size_hint_y=None, height=36, spacing=8)
        self.lbl_status = Label(
            text="Savollar yuklanmagan",
            color=COLOR_TEXT_LIGHT,
            halign="left",
            valign="middle",
        )
        self.lbl_status.bind(size=self.lbl_status.setter("text_size"))
        self.lbl_timer = Label(
            text="30s",
            color=COLOR_TEXT_LIGHT,
            size_hint_x=None,
            width=80,
        )
        status_bar.add_widget(self.lbl_status)
        status_bar.add_widget(self.lbl_timer)
        self.add_widget(status_bar)

        # Savol matni
        self.q_scroll = ScrollView(size_hint_y=0.32)
        self.lbl_question = Label(
            text="Test ishlash uchun 'Fayl' tugmasini bosing (.json yoki .txt).",
            color=COLOR_TEXT_LIGHT,
            size_hint_y=None,
            halign="left",
            valign="top",
        )
        self.lbl_question.bind(
            width=lambda inst, w: setattr(inst, "text_size", (w, None)),
            texture_size=lambda inst, ts: setattr(inst, "height", max(ts[1] + 10, 60)),
        )
        self.q_scroll.add_widget(self.lbl_question)
        self.add_widget(self.q_scroll)

        # Javob variantlari ro'yxati
        self.scroll = ScrollView(size_hint_y=0.68)
        self.options_box = BoxLayout(orientation="vertical", size_hint_y=None, spacing=8)
        self.options_box.bind(minimum_height=self.options_box.setter("height"))
        self.scroll.add_widget(self.options_box)
        self.add_widget(self.scroll)

        # Izoh va natija xabari
        self.lbl_feedback = Label(
            text="",
            color=COLOR_TEXT_LIGHT,
            size_hint_y=None,
            height=64,
            halign="left",
            valign="middle",
        )
        self.lbl_feedback.bind(size=self.lbl_feedback.setter("text_size"))
        self.add_widget(self.lbl_feedback)

        # Asosiy boshqaruv tugmasi
        self.btn_main = Button(
            text="Testni boshlash",
            size_hint_y=None,
            height=52,
            disabled=True,
            on_press=self.on_main_button,
        )
        self.add_widget(self.btn_main)

        self.apply_font_size()

    def _update_bg_rect(self, *_args) -> None:
        self._bg_rect.pos = self.pos
        self._bg_rect.size = self.size

    def change_font_size(self, delta: int) -> None:
        self.base_font_size = max(MIN_FONT_SIZE, min(MAX_FONT_SIZE, self.base_font_size + delta))
        self.apply_font_size()

    def apply_font_size(self) -> None:
        fs = self.base_font_size
        self.lbl_question.font_size = sp(fs + 2)
        self.lbl_status.font_size = sp(max(fs - 2, 11))
        self.lbl_timer.font_size = sp(fs)
        self.lbl_feedback.font_size = sp(max(fs - 1, 12))
        self.lbl_feedback.height = max(64, int(fs * 3.8))
        self.btn_main.font_size = sp(fs + 1)

        for btn in self.option_buttons:
            btn.font_size = sp(fs)

    def _get_start_dir(self) -> str:
        for candidate in ("/storage/emulated/0/Download", "/sdcard/Download", "/storage/emulated/0", "/sdcard"):
            if os.path.exists(candidate):
                return candidate
        return os.getcwd()

    def show_message(self, title: str, text: str) -> None:
        box = BoxLayout(orientation="vertical", padding=10, spacing=10)
        lbl = Label(text=text, font_size=sp(self.base_font_size))
        lbl.bind(width=lambda inst, w: setattr(inst, "text_size", (w - 20, None)))
        btn = Button(text="OK", size_hint_y=None, height=44)
        popup = Popup(title=title, content=box, size_hint=(0.85, 0.45))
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
        btn_cancel = Button(text="Bekor qilish")
        btn_select = Button(text="Tanlash")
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
            self.lbl_status.text = f"Savollar: {len(questions)} ta | Vaqt: {self.selected_time_label}"
            self.lbl_question.text = f"Fayl yuklandi: {name} ({len(questions)} ta savol)."
            self.lbl_feedback.text = ""
            self.btn_main.disabled = False
            self.btn_main.text = "Testni boshlash"
        except Exception as exc:
            self.show_message("Xatolik", str(exc))

    def open_settings(self, _instance) -> None:
        content = BoxLayout(orientation="vertical", padding=12, spacing=12)

        content.add_widget(Label(text="Har bir savol vaqti (10s - 10m):", size_hint_y=None, height=28))
        spinner = Spinner(
            text=self.selected_time_label,
            values=[label for label, _ in TIME_PRESETS],
            size_hint_y=None,
            height=44,
        )
        content.add_widget(spinner)

        lbl_font = Label(
            text=f"Yozuv o'lchami: {self.base_font_size} sp",
            size_hint_y=None,
            height=28,
        )
        slider_font = Slider(
            min=MIN_FONT_SIZE,
            max=MAX_FONT_SIZE,
            value=self.base_font_size,
            step=1,
            size_hint_y=None,
            height=36,
        )
        slider_font.bind(value=lambda _s, val: setattr(lbl_font, "text", f"Yozuv o'lchami: {int(val)} sp"))
        content.add_widget(lbl_font)
        content.add_widget(slider_font)

        shuffle_row = BoxLayout(size_hint_y=None, height=40, spacing=8)
        chk_shuffle = CheckBox(active=self.shuffle_enabled, size_hint_x=None, width=40)
        shuffle_row.add_widget(chk_shuffle)
        shuffle_row.add_widget(Label(text="Savollarni aralashtirish", halign="left"))
        content.add_widget(shuffle_row)

        btn_save = Button(text="Saqlash", size_hint_y=None, height=46)
        content.add_widget(btn_save)

        popup = Popup(title="Sozlamalar", content=content, size_hint=(0.88, 0.68))

        def _save(_btn):
            self.selected_time_label = spinner.text
            self.shuffle_enabled = chk_shuffle.active
            self.base_font_size = int(slider_font.value)
            self.apply_font_size()
            if self.source_questions:
                self.lbl_status.text = (
                    f"Savollar: {len(self.source_questions)} ta | Vaqt: {self.selected_time_label}"
                )
            popup.dismiss()

        btn_save.bind(on_press=_save)
        popup.open()

    def on_main_button(self, _instance) -> None:
        if not self.questions and not self.source_questions:
            return

        if self.btn_main.text == "Testni boshlash" or self.btn_main.text == "Qayta boshlash":
            self.start_quiz()
        elif self.btn_main.text in ("Keyingi savol", "Natijani ko'rish"):
            self.current_index += 1
            self.show_question()

    def start_quiz(self) -> None:
        self.questions = list(self.source_questions)
        if self.shuffle_enabled:
            random.shuffle(self.questions)

        self.current_index = 0
        self.correct_count = 0
        self.history_lines = []
        self.btn_stop.disabled = False
        self.btn_load.disabled = True
        self.btn_settings.disabled = True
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
        self.lbl_status.text = f"Savol {num}/{total} | To'g'ri: {self.correct_count}"
        self.lbl_question.text = q.question
        self.q_scroll.scroll_y = 1.0
        self.lbl_feedback.text = ""
        self.btn_main.disabled = True
        self.btn_main.text = "Keyingi savol"

        self.options_box.clear_widgets()
        self.option_buttons = []

        for idx, opt_text in enumerate(q.options):
            btn = Button(
                text=opt_text,
                font_size=sp(self.base_font_size),
                background_normal="",
                background_down="",
                background_color=COLOR_DEFAULT,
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

        # Tugmalarni yashil / qizil rangga bo'yash
        for idx, btn in enumerate(self.option_buttons):
            btn.disabled = True
            if idx == q.correct_index:
                btn.background_color = COLOR_CORRECT
                btn.color = COLOR_TEXT_LIGHT
                btn.disabled_color = COLOR_TEXT_LIGHT
            elif idx == chosen_idx:
                btn.background_color = COLOR_WRONG
                btn.color = COLOR_TEXT_LIGHT
                btn.disabled_color = COLOR_TEXT_LIGHT

        chosen_label = (
            q.options[chosen_idx] if 0 <= chosen_idx < len(q.options) else "Vaqt tugadi / Javob berilmadi"
        )
        correct_label = q.options[q.correct_index]

        feedback = "To'g'ri!" if is_correct else f"Xato. To'g'ri javob: {correct_label}"
        if q.explanation:
            feedback += f"\nIzoh: {q.explanation}"
        self.lbl_feedback.text = feedback

        mark = "TOG'RI" if is_correct else "XATO"
        self.history_lines.append(
            f"{self.current_index + 1}. [{mark}] {q.question}\n"
            f"   Tanlov: {chosen_label} | To'g'ri: {correct_label}"
        )

        self.btn_main.disabled = False
        if self.current_index + 1 >= len(self.questions):
            self.btn_main.text = "Natijani ko'rish"
        else:
            self.btn_main.text = "Keyingi savol"

    def stop_quiz(self, _instance) -> None:
        self.finish_quiz(stopped_early=True)

    def finish_quiz(self, stopped_early: bool) -> None:
        self._cancel_timer()
        self.btn_stop.disabled = True
        self.btn_load.disabled = False
        self.btn_settings.disabled = False
        self.options_box.clear_widgets()
        self.option_buttons = []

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
        self.lbl_question.text = summary
        self.lbl_feedback.text = ""
        self.btn_main.disabled = False
        self.btn_main.text = "Qayta boshlash"

        if answered > 0:
            saved_path = self._save_result_file(summary)
            if saved_path:
                self.lbl_feedback.text = f"Natija saqlandi: {saved_path}"

    def _save_result_file(self, summary: str) -> Optional[str]:
        try:
            fname = f"quiz_natija_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
            text = summary + "\n\n" + "\n\n".join(self.history_lines)
            if platform == "android":
                return self._save_android(fname, text)
            target_dir = self._get_start_dir()
            full_path = os.path.join(target_dir, fname)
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


class OfflineQuizApp(App):
    def build(self):
        self.title = "Offline Quiz"
        return OfflineQuizLayout()


if __name__ == "__main__":
    OfflineQuizApp().run()
