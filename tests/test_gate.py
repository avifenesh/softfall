import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import gate
from intent import World


class ScriptAndTokenize(unittest.TestCase):
    def test_unicode_tokenization_preserves_scripts_and_marks(self):
        self.assertEqual(gate.tokenize("Open the calculator."), ["open", "the", "calculator"])
        self.assertEqual(gate.tokenize("yeah I told him we'd be there at six"), ["yeah", "i", "told", "him", "we'd", "be", "there", "at", "six"])
        self.assertEqual(gate.tokenize("Öffne den Rechner."), ["öffne", "den", "rechner"])
        self.assertEqual(gate.tokenize("פתח את המחשבון"), ["פתח", "את", "המחשבון"])
        self.assertEqual(gate.tokenize("פתח את Chrome"), ["פתח", "את", "chrome"])
        self.assertEqual(gate.tokenize("Открой калькулятор"), ["открой", "калькулятор"])
        self.assertEqual(gate.tokenize("افتح الآلة الحاسبة"), ["افتح", "الآلة", "الحاسبة"])
        self.assertEqual(gate.tokenize("Chromeを開いて"), ["chrome", "を開いて"])
        self.assertEqual(gate.tokenize("कैलकुलेटर खोलो"), ["कैलकुलेटर", "खोलो"])
        self.assertEqual(gate.tokenize("Άνοιξε την αριθμομηχανή"), ["άνοιξε", "την", "αριθμομηχανή"])

    def test_detect_script(self):
        cases = {
            "Open the calculator": "latin",
            "Öffne den Rechner": "latin",
            "פתח את המחשבון": "hebrew",
            "פתח את Chrome": "hebrew",
            "افتح الآلة الحاسبة": "arabic",
            "Открой калькулятор": "cyrillic",
            "Открой VS Code": "cyrillic",
            "Άνοιξε την αριθμομηχανή": "greek",
            "電卓を開いて": "cjk",
            "Chromeを開いて": "cjk",
            "打开计算器": "cjk",
            "계산기 열어줘": "hangul",
            "कैलकुलेटर खोलो": "devanagari",
            "12345 !!!": "none",
        }
        for text, expected in cases.items():
            self.assertEqual(gate.detect_script(text), expected, text)
        # Predominantly English sentence dictating a non-Latin word stays Latin.
        self.assertEqual(gate.detect_script("type שלום into the search box"), "latin")

    def test_is_english_distinguishes_english_from_other_latin(self):
        for text in ("Open the calculator.", "scroll down", "Open Ghostty", "Open the résumé", "yeah I told him we'd be there at six"):
            self.assertTrue(gate.is_english(text), text)
        for text in ("Öffne den Rechner.", "Ouvre la calculatrice.", "Abre la calculadora.", "Nach unten scrollen.", "פתח את המחשבון", "Открой калькулятор"):
            self.assertFalse(gate.is_english(text), text)

    def test_features_emit_unicode_tokens(self):
        feats = set(gate.features("פתח את המחשבון"))
        self.assertIn("פתח", feats)
        self.assertIn("^ פתח", feats)
        self.assertIn("פתח את", feats)
        self.assertIn("#0", feats)


class MultilingualGatePrecisionRecall(unittest.TestCase):
    COMMANDS = {
        "English": (
            "Open the calculator.",
            "Scroll down.",
            "Press control z.",
            "Put the word banana in the practice window and save it.",
            "Remember that I use Thunderbird.",
            "Clear the drawings.",
        ),
        "Hebrew": (
            "פתח את המחשבון",
            "תפתח את הדפדפן",
            "גלול למטה",
            "סגור את הכרטיסייה",
            "פתח את Chrome",
            "אפשר לפתוח את ההגדרות?",
            "תזכור שאני משתמש ב-Thunderbird",
        ),
        "German": (
            "Öffne den Rechner.",
            "Nach unten scrollen.",
            "Schließ das Fenster.",
            "Kannst du bitte den Rechner öffnen?",
            "Klick auf Senden.",
            "Merk dir dass ich Thunderbird benutze.",
        ),
        "French": (
            "Ouvre la calculatrice.",
            "Fais défiler vers le bas.",
            "Ferme cet onglet.",
            "Peux-tu ouvrir la calculatrice ?",
            "Clique sur Envoyer.",
            "Souviens-toi que j'utilise Thunderbird.",
        ),
        "Spanish": (
            "Abre la calculadora.",
            "Desplaza hacia abajo.",
            "Cierra esta pestaña.",
            "¿Puedes abrir la calculadora?",
            "Haz clic en Enviar.",
            "Recuerda que uso Thunderbird.",
        ),
        "Russian": (
            "Открой калькулятор",
            "Прокрути вниз",
            "Закрой вкладку",
            "Можешь открыть калькулятор?",
            "Открой Firefox",
            "Запомни что я пользуюсь Thunderbird",
        ),
        "Arabic": (
            "افتح الآلة الحاسبة",
            "مرر للأسفل",
            "أغلق التبويب",
            "هل يمكنك فتح الإعدادات؟",
            "افتح Chrome",
            "تذكر أنني أستخدم Thunderbird",
        ),
        "Japanese": (
            "電卓を開いて",
            "下にスクロールして",
            "タブを閉じて",
            "電卓を開いてください",
            "Chromeを開いて",
            "Thunderbirdを使うことを覚えて",
        ),
        "OtherScripts": (
            "打开计算器",
            "向下滚动",
            "계산기 열어줘",
            "कैलकुलेटर खोलो",
            "Άνοιξε την αριθμομηχανή",
        ),
    }

    CHATTER = {
        "English": (
            "yeah I told him we'd be there at six",
            "so did you see the game last night",
            "I opened the calculator yesterday and it crashed",
            "I remember that day very well",
            "he told me when he was leaving",
        ),
        "Hebrew": (
            "כן אמרתי לו שנגיע בשש בערב אתמול",
            "פתחתי את המחשבון אתמול וזה קרס",
            "מה נשמע הכל טוב",
            "אני זוכר את היום ההוא ממש טוב",
            "לדעתי הפגישה ביום חמישי הייתה ארוכה מדי",
            "תודה רבה",
        ),
        "German": (
            "Ja, ich habe ihm gestern gesagt dass wir um sechs Uhr da sind.",
            "Ich habe gestern den Rechner geöffnet und er ist abgestürzt.",
            "Hast du das Spiel gestern Abend gesehen?",
            "Ich erinnere mich sehr gut an diesen Tag.",
            "Danke schön.",
        ),
        "French": (
            "Ouais je lui ai dit qu'on serait là à six heures hier soir.",
            "J'ai ouvert la calculatrice hier et ça a planté.",
            "Tu as vu le match hier soir ?",
            "Je me souviens très bien de cette journée.",
            "Merci beaucoup.",
        ),
        "Spanish": (
            "Sí, le dije ayer que llegaríamos a las seis de la tarde.",
            "Ayer abrí la calculadora y se cerró.",
            "¿Viste el partido anoche?",
            "Creo que la reunión de ayer fue demasiado larga.",
            "Muchas gracias.",
        ),
        "Russian": (
            "Да, я сказал ему вчера что мы придем в шесть вечера",
            "Я открыл калькулятор вчера и он завис",
            "Ты видел вчерашний матч?",
            "Я хорошо помню тот день",
            "Спасибо большое",
        ),
        "Arabic": (
            "نعم قلت له أمس أننا سنصل الساعة السادسة",
            "فتحت الآلة الحاسبة أمس وتوقفت",
            "هل رأيت المباراة أمس؟",
            "أعتقد أن الاجتماع كان طويلا جدا",
            "شكرا جزيلا",
        ),
        "Japanese": (
            "昨日彼に六時に行くって言ったよ",
            "昨日電卓を開いたらクラッシュした",
            "昨日の試合見た？",
            "ちなみに明日は雨らしいよ",
            "ありがとう",
        ),
    }

    def test_commands_reach_sure_2_across_languages(self):
        tp = 0
        total = 0
        for lang, utterances in self.COMMANDS.items():
            for text in utterances:
                total += 1
                score_idle = gate.for_me(text, "smart", False)
                score_eng = gate.for_me(text, "smart", True)
                self.assertEqual(score_idle, 2, (lang, text, gate.chance(text)))
                self.assertEqual(score_eng, 2, (lang, text, gate.chance(text)))
                tp += 1
        self.assertEqual(tp, total)

    def test_a_question_about_the_task_is_for_softfall(self):
        for text in ("What were we doing?", "where were we", "Okay, where did we stop?", "what were you in the middle of", "Where did you leave off?"):
            self.assertEqual([gate.for_me(text, "smart", engaged) for engaged in (False, True)], [1, 2], text)
            self.assertFalse(gate.certain(text, "smart"), text)  # people also ask each other
        for text in ("What are you doing tonight?", "what are we doing for dinner", "Where were we going again?", "where were we when it rained",
                     "She asked what we were doing on Sunday", "I know where we stopped for lunch"):
            self.assertIsNone(gate.TASK.match(text), text)

    def test_ambient_chatter_stays_sure_0_across_languages(self):
        fp = 0
        total = 0
        for lang, utterances in self.CHATTER.items():
            for text in utterances:
                total += 1
                score_idle = gate.for_me(text, "smart", False)
                score_eng = gate.for_me(text, "smart", True)
                self.assertEqual(score_idle, 0, (lang, text, gate.chance(text)))
                self.assertEqual(score_eng, 0, (lang, text, gate.chance(text)))
                if score_idle > 0 or score_eng > 0:
                    fp += 1
        self.assertEqual(fp, 0)
        self.assertGreater(total, 30)

    def test_canonical_non_english_commands_clear_without_decider_rtt(self):
        for text in ("פתח את המחשבון", "Öffne den Rechner.", "Ouvre la calculatrice.", "Abre la calculadora.", "Открой калькулятор", "افتح الآلة الحاسبة", "電卓を開いて"):
            self.assertTrue(gate.clear(text), text)
            self.assertTrue(gate.certain(text, "smart"), text)
        for text in ("אני זוכר את היום ההוא", "Ja, ich habe ihm gestern gesagt dass wir kommen.", "昨日電卓を開いたらクラッシュした"):
            self.assertFalse(gate.clear(text), text)
            self.assertFalse(gate.certain(text, "smart"), text)

    def test_multilingual_wake_word_and_attention_modes(self):
        for heard in ("סופטפול, פתח את הדואר", "Софтфол, открой почту", "سوفت فول افتح البريد", "ソフトフォール、メールを開いて", "소프트폴, 메일 열어"):
            self.assertEqual(gate.for_me(heard, "name", False), 2, heard)
            self.assertIn("Softfall", gate.named(heard), heard)
        self.assertEqual(gate.for_me("פתח את המחשבון", "name", False), 0)
        self.assertEqual(gate.for_me("פתח את המחשבון", "name", True), 2)
        self.assertEqual(gate.for_me("מה נשמע", "all", False), 2)

    def test_world_context_and_smart_turn_over_signals(self):
        world = World(apps={"מחשבון": "calc", "obsidian": "obs", "slack": "slack"}, controls=["שליחה", "إعدادات", "保存"])
        # Non-Latin utterance matching a visible app/control reaches sure == 2 when world is supplied.
        self.assertEqual(gate.for_me("עבור אל Obsidian", "smart", False, world=world), 2)
        self.assertEqual(gate.for_me("שליחה", "smart", False, world=world), 2)
        self.assertEqual(gate.for_me("إعدادات", "smart", False, context={"controls": ["إعدادات"]}), 2)

        # Past-tense storytelling mentioning an open app stays sure == 0 even with world context.
        self.assertEqual(gate.for_me("השתמשתי ב Obsidian אתמול והוא נתקע", "smart", True, world=world), 0)

        # Short ambiguous non-Latin follow-up: waits at 1 when unengaged & no over; hits 2 when engaged or Smart Turn over=0.9.
        for frag in ("עוד קצת", "ещё немного", "もう少し"):
            self.assertEqual(gate.for_me(frag, "smart", False), 1, frag)
            self.assertEqual(gate.for_me(frag, "smart", True), 2, frag)
            self.assertEqual(gate.for_me(frag, "smart", False, over=0.9), 2, frag)
            self.assertLess(gate.for_me(frag, "smart", False, over=0.1), 2, frag)

        # Long ambient non-command utterance stays sure == 0 even when Smart Turn reports over=True.
        long_ambient = "הפגישה ביום חמישי תהיה ארוכה מדי בשביל כולנו השבוע בחדר הגדול"
        self.assertEqual(gate.for_me(long_ambient, "smart", False, over=True), 0)
        self.assertEqual(gate.for_me(long_ambient, "smart", True, over=True), 0)


if __name__ == "__main__":
    unittest.main()
