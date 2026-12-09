import os
import threading
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.core.text import LabelBase
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.label import Label
from kivy.uix.scrollview import ScrollView
from kivy.uix.gridlayout import GridLayout

import arabic_reshaper
from bidi.algorithm import get_display

from live_engine import LiveEngine, EXCHANGES


FONT_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)),
    "NotoArabic.ttf"
)

if os.path.isfile(FONT_PATH):
    LabelBase.register(name="NotoArabic", fn_regular=FONT_PATH)
    FONT_NAME = "NotoArabic"
else:
    FONT_NAME = "Roboto"


TEXT = {
    "fa": {
        "title": "شکارچی پامپ ارز دیجیتال",
        "start": "شروع اتصال صرافی‌ها",
        "stop": "توقف اتصال",
        "waiting": "در انتظار دریافت اطلاعات بازار...",
        "subscription": "اشتراک ماهانه",
        "demo": "بخش اشتراک آماده اتصال به درگاه پرداخت است.",
        "all": "تمام صرافی‌ها",
        "connecting": "در حال اتصال به صرافی‌ها...",
        "stopped": "اتصال متوقف شد",
        "pairs": "جفت‌ارزهای بازار",
        "updated": "آخرین به‌روزرسانی",
        "price": "قیمت",
        "score": "امتیاز",
        "status": "وضعیت"
    },
    "en": {
        "title": "Crypto Pump Hunter Pro",
        "start": "CONNECT EXCHANGES",
        "stop": "STOP",
        "waiting": "Waiting for market data...",
        "subscription": "Monthly Subscription",
        "demo": "Subscription section awaits payment integration.",
        "all": "ALL EXCHANGES",
        "connecting": "CONNECTING TO EXCHANGES...",
        "stopped": "CONNECTION STOPPED",
        "pairs": "Market pairs",
        "updated": "Updated",
        "price": "Price",
        "score": "Score",
        "status": "Status"
    },
    "de": {
        "title": "Crypto Pump Hunter Pro",
        "start": "BÖRSEN VERBINDEN",
        "stop": "STOPP",
        "waiting": "Warte auf Marktdaten...",
        "subscription": "Monatsabo",
        "demo": "Der Zahlungsanbieter muss noch integriert werden.",
        "all": "ALLE BÖRSEN",
        "connecting": "VERBINDE MIT BÖRSEN...",
        "stopped": "VERBINDUNG GESTOPPT",
        "pairs": "Handelspaare",
        "updated": "Aktualisiert",
        "price": "Preis",
        "score": "Punktzahl",
        "status": "Status"
    }
}


class HunterApp(App):

    def display_text(self, text):
        text = str(text)

        if self.language == "fa":
            try:
                return get_display(arabic_reshaper.reshape(text))
            except Exception:
                return text

        return text

    def tr(self, key):
        return self.display_text(TEXT[self.language][key])

    def build(self):
        self.engine = LiveEngine()
        self.connected = False
        self.current_exchange = "ALL"
        self.language = "fa"

        root = BoxLayout(
            orientation="vertical",
            padding=8,
            spacing=6
        )

        self.title_label = Label(
            text=self.tr("title"),
            size_hint_y=None,
            height=52,
            font_size=21,
            font_name=FONT_NAME
        )
        root.add_widget(self.title_label)

        controls = BoxLayout(
            size_hint_y=None,
            height=48,
            spacing=5
        )

        self.connect_button = Button(
            text=self.tr("start"),
            font_name=FONT_NAME
        )
        self.connect_button.bind(
            on_press=self.toggle_connection
        )
        controls.add_widget(self.connect_button)

        self.lang_button = Button(
            text="FA / EN / DE",
            size_hint_x=.4,
            font_name=FONT_NAME
        )
        self.lang_button.bind(
            on_press=self.change_language
        )
        controls.add_widget(self.lang_button)

        root.add_widget(controls)

        exchanges = GridLayout(
            cols=3,
            spacing=5,
            size_hint_y=None,
            height=112
        )

        for name in EXCHANGES.keys():
            button = Button(
                text=name,
                font_size=13,
                font_name=FONT_NAME
            )
            button.bind(
                on_press=lambda b, n=name: self.select_exchange(n)
            )
            exchanges.add_widget(button)

        self.all_button = Button(
            text=self.tr("all"),
            font_name=FONT_NAME
        )
        self.all_button.bind(
            on_press=lambda b: self.select_exchange("ALL")
        )
        exchanges.add_widget(self.all_button)

        root.add_widget(exchanges)

        self.status = Label(
            text=self.tr("waiting"),
            size_hint_y=None,
            height=42,
            font_name=FONT_NAME
        )
        root.add_widget(self.status)

        self.output = Label(
            text="",
            halign="right",
            valign="top",
            size_hint_y=None,
            font_name=FONT_NAME
        )
        self.output.bind(
            texture_size=self.resize_output
        )

        scroll = ScrollView()
        scroll.add_widget(self.output)
        root.add_widget(scroll)

        self.subscription = Button(
            text=self.tr("subscription"),
            size_hint_y=None,
            height=48,
            font_name=FONT_NAME
        )
        self.subscription.bind(
            on_press=self.show_subscription
        )
        root.add_widget(self.subscription)

        Clock.schedule_interval(self.refresh, 3)
        return root

    def resize_output(self, instance, size):
        if self.root:
            instance.text_size = (
                max(100, self.root.width - 30),
                None
            )
            instance.height = size[1]

    def toggle_connection(self, instance):
        if not self.connected:
            self.engine.running = True

            for exchange, config in EXCHANGES.items():
                threading.Thread(
                    target=self.engine.run_exchange,
                    args=(exchange, config),
                    daemon=True
                ).start()

            self.connected = True
            self.connect_button.text = self.tr("stop")
            self.status.text = self.tr("connecting")

        else:
            self.engine.running = False
            self.connected = False
            self.connect_button.text = self.tr("start")
            self.status.text = self.tr("stopped")

    def select_exchange(self, name):
        self.current_exchange = name
        self.refresh(0)

    def change_language(self, instance):
        languages = ["fa", "en", "de"]
        index = languages.index(self.language)
        self.language = languages[(index + 1) % len(languages)]

        self.title_label.text = self.tr("title")
        self.connect_button.text = (
            self.tr("stop") if self.connected
            else self.tr("start")
        )
        self.subscription.text = self.tr("subscription")
        self.all_button.text = self.tr("all")

        if self.connected:
            self.refresh(0)
        else:
            self.status.text = self.tr("waiting")

        self.output.halign = (
            "right" if self.language == "fa" else "left"
        )

    def show_subscription(self, instance):
        self.status.text = self.tr("demo")

    def refresh(self, dt):
        if not self.connected:
            return

        lines = []

        exchanges = (
            list(EXCHANGES.keys())
            if self.current_exchange == "ALL"
            else [self.current_exchange]
        )

        for exchange in exchanges:
            with self.engine.lock:
                symbols = list(
                    self.engine.data.get(exchange, {}).items()
                )

            for symbol, data in symbols:
                try:
                    price = data.get("price", 0)

                    result = self.engine.analyze_pump_score(
                        exchange, symbol
                    )

                    if isinstance(result, dict):
                        score = result.get("score", 0)
                        level = result.get("level", "UNKNOWN")
                    else:
                        score = 0
                        level = "WAITING"

                    item = (
                        f"{exchange} | {symbol}\n"
                        f"{TEXT[self.language]['price']}: {price} | "
                        f"{TEXT[self.language]['score']}: {score}/100\n"
                        f"{TEXT[self.language]['status']}: {level}\n"
                    )

                    lines.append((float(score), item))

                except Exception:
                    continue

        lines.sort(key=lambda x: x[0], reverse=True)

        output_text = "\n".join(
            item[1] for item in lines[:30]
        ) or TEXT[self.language]["waiting"]

        self.output.text = self.display_text(output_text)

        status_text = (
            f"{len(lines)} {TEXT[self.language]['pairs']} | "
            f"{TEXT[self.language]['updated']}: "
            f"{datetime.now().strftime('%H:%M:%S')}"
        )

        self.status.text = self.display_text(status_text)

    def on_stop(self):
        self.engine.running = False


if __name__ == "__main__":
    HunterApp().run()
