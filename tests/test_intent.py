import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import intent
from intent import ABROAD, APPS, CMD, POWER, WHERE_ONLY, YES, Act, Intent, World, danger, line_break, norm

world = World(
    apps={"text editor": "te", "calculator": "calc", "files": "files", "firefox": "ff", "text tools": "tt", "calendar": "cal"},
    controls=["Save", "Save As", "Open", "Send", "Main Menu", "Close"],
)


def stream(text, w=world):
    """Feed word by word, twice each, as a recognizer does. Returns [(words heard, action)] and the rest."""
    it, words, got = Intent(), text.split(), []
    for n in range(1, len(words) + 1):
        for _ in range(2):
            got += [(n, a) for a in it.feed(" ".join(words[:n]), False, w)[0]]
    rest = ""
    while not rest:
        acts, rest = it.feed(text, True, w)
        got += [(len(words) + 1, a) for a in acts]
        if not acts or acts[0].kind == "stop":
            break
    return got, rest


class Streaming(unittest.TestCase):
    def test_matching_partial_selections_cannot_click_before_the_final_audio_check(self):
        it = Intent()
        world = World(controls=["Oil"])
        for rests in (False, False, True):
            self.assertEqual(it.feed("Select oil.", False, world, rests), ([], ""))
        self.assertFalse(it.done)
        self.assertEqual(it.feed("Select all.", True, world), ([], "Select all."))
        self.assertEqual(Intent().feed("Select oil.", True, world)[0][0].kind, "click")

    def test_a_named_close_after_switching_apps_needs_the_new_foreground(self):
        for mac, modifier, key in ((True, "command", "Super_L"), (False, "alt", "Alt_L")):
            with self.subTest(mac=mac), mock.patch.object(intent, "MAC", mac):
                it = Intent()
                words = f"Press {modifier} tab and close the Google Chrome tab"
                self.assertEqual(it.feed(words, True, World(app="Google Chrome")),
                                 ([Act("key", keys=(key, "Tab"))], ""))
                self.assertEqual(it.feed(words, True, World(app="Firefox")), ([], "close the Google Chrome tab"))

    def test_translated_replies_cannot_approve_a_different_action(self):
        for phrase in ("תמחק את זה", "כן תמחק את זה", "bórralo", "supprime le", "删除它", "削除して", "sil"):
            with self.subTest(phrase=phrase):
                self.assertFalse(intent.agrees(phrase, "close it", "window"))
                self.assertTrue(intent.agrees(phrase, "delete it"))
        for phrase in ("תסגור את זה", "ciérralo", "关闭它", "閉じて", "kapat"):
            with self.subTest(phrase=phrase):
                self.assertTrue(intent.agrees(phrase, "close it", "window"))
                self.assertFalse(intent.agrees(phrase, "delete it"))

    def test_a_named_app_must_be_the_one_in_front(self):
        with mock.patch.multiple(intent, MAC=True, CMD="Super_L"):
            editor = World(app="TextEdit")
            for phrase in ("Please quit TextEdit.", "Quit Text Edit."):
                self.assertEqual(Intent().feed(phrase, True, editor), ([Act("key", keys=("Super_L", "q"))], ""))
            self.assertEqual(Intent().feed("Close the TextEdit window.", True, editor),
                             ([Act("key", keys=("Super_L", "w"))], ""))
            for other in ("Quit Safari.", "Quit all applications.", "Close TextEdit.", "Close the other TextEdit window."):
                self.assertEqual(Intent().feed(other, True, editor), ([], other))

    def test_only_an_unquoted_join_starts_a_new_action(self):
        for literal in ('"Save and quit the app"', "“Yes, close that window”", "'Don't panic and quit the app'"):
            words = f"Type {literal} and click Save"
            self.assertEqual(intent.split(words), [f"Type {literal}", "click Save"])
            self.assertEqual(Intent().feed(words, True, World(controls=["Save"])),
                             ([Act("type", literal[1:-1]), Act("click", "Save")], ""))
        self.assertEqual(intent.split('Type "save and quit the app'), ['Type "save and quit the app'])
        self.assertEqual(intent.split("Type it's done and click Save"), ["Type it's done", "click Save"])

    def test_document_requests_never_choose_window_or_tab_shortcuts_in_other_apps(self):
        for mac, app, words in ((False, "Editor", "Close my current document."), (False, "Terminal", "Close the file."),
                                (True, "Safari", "Close the window."), (True, "Arc", "Close this window."),
                                (True, "Firefox", "Close my document.")):
            with mock.patch.object(intent, "MAC", mac):
                self.assertEqual(Intent().feed(words, True, World(app=app)), ([], words))

    def test_a_mac_browser_window_and_a_tab_are_different_targets(self):
        with mock.patch.object(intent, "MAC", True):
            for browser in ("Google Chrome", "Firefox", "Microsoft Edge"):
                page = World(app=browser)
                for words, keys in (("Close this tab.", (CMD, "w")), ("Close it.", (CMD, "w")),
                                    ("Close my current window.", (CMD, "Shift_L", "w")),
                                    ("Close this window for me.", (CMD, "Shift_L", "w"))):
                    self.assertEqual(Intent().feed(words, True, page), ([Act("key", keys=keys)], ""), words)
                    if "window" in words:
                        self.assertEqual(danger("key", "+".join(keys), browser, words), "ask")

    def test_current_close_targets_are_local_and_named_or_multiple_targets_wait(self):
        for mac in (True, False):
            with mock.patch.object(intent, "MAC", mac):
                for words in ("Close the current window.", "Can you close this one?", "Please close the active window.", "Close that window please."):
                    acts, rest = Intent().feed(words, True, world)
                    self.assertEqual((acts, rest), ([Act("key", keys=(CMD, "w") if mac else ("Alt_L", "F4"))], ""), words)
                for words in ("close the current tab", "close this tab please"):
                    self.assertEqual(Intent().feed(words, True, world), ([Act("key", keys=(CMD, "w"))], ""))
                for words in ("close all windows", "close that other tab", "close the mail window", "quit Safari", "close it later", "do not close this one"):
                    self.assertFalse(Intent().feed(words, True, world)[0], words)
        with mock.patch.object(intent, "MAC", True):
            for words in ("Close this app.", "Quit the current application."):
                self.assertEqual(Intent().feed(words, True, world), ([Act("key", keys=("Super_L", "q"))], ""))
                self.assertEqual(danger("key", "Super_L+q", "TextEdit", words), "ask")

    def test_a_different_action_does_not_confirm_a_close(self):
        for other in ("Delete it", "Yes, buy it", "Discard this", "Restart that", "Quit it"):
            self.assertFalse(intent.agrees(other, "close it", "window"), other)
        for yes in ("Yes.", "Close it.", "Go ahead.", "Please close this window."):
            self.assertTrue(intent.agrees(yes, "close it", "window"), yes)
        self.assertTrue(intent.agrees("Quit it", "close it", "app"))

    def test_nah_is_a_refusal_and_never_an_affirmation(self):
        for words in ("Nah.", "Nah, don't close it.", "Oh no!", "nope"):
            self.assertTrue(intent.refuses(words, True), words)
            self.assertFalse(intent.agrees(words, "close it"), words)
        for words in ("Yeah.", "Now.", "The answer was no.", "Nahum."):
            self.assertFalse(intent.refuses(words, True), words)

    def test_save_the_named_field_needs_a_matching_editable_target_and_one_save(self):
        self.assertEqual(Intent().feed("Save my draft.", True, World({}, ["Save"], "Draft")), ([Act("click", "Save")], ""))
        self.assertEqual(Intent().feed("Save the poem.", True, World({}, ["Save poem"], "Poem")), ([Act("click", "Save poem")], ""))
        self.assertFalse(Intent().feed("Save my payment.", True, World({}, ["Save"], "Payment"))[0])
        for words in ("Can you save my note?", "Save this note.", "Please save the note."):
            for field, buttons, direct in (("Note", ["Save"], True), ("", ["Save"], False), ("Title", ["Save"], False),
                                           ("Note", ["Save As"], False), ("Note", ["Save", "Save"], False)):
                current = World({}, buttons, field)
                acts, rest = Intent().feed(words, True, current)
                self.assertEqual(acts, [Act("click", "Save")] if direct else [])
                self.assertEqual(bool(rest), not direct)
        self.assertFalse(Intent().feed("Save my note to the cloud", True, World({}, ["Save"], "Note"))[0])

    def test_help_is_free(self):
        for said in ("What can you do?", "Softfall, what can I say?", "Help."):
            acts, rest = Intent().feed(said, True, World({}))
            self.assertEqual(([a.kind for a in acts], rest), (["help"], ""), said)

    def test_help_starts_no_planner_on_the_way(self):
        for text in ("Softfall, show me what you can do", "Can you show me what you can do", "Softfall, what can you do for me"):
            words = text.split()
            for n in range(1, len(words) + 1):
                self.assertFalse(Intent().beyond(" ".join(words[:n]), World({})), words[:n])

    def test_starts_before_the_sentence_ends(self):
        got, _ = stream("Open the calculator and then scroll down")
        self.assertEqual(got[0], (3, Act("open", "calc")))
        self.assertEqual(got[1][1].kind, "scroll")

    def test_waits_while_a_longer_name_is_possible(self):
        self.assertEqual(stream("Open text editor please")[0][0][0], 3)

    def test_typing_waits_for_its_clause(self):
        got, _ = stream("Type hello, world and click close")
        self.assertEqual([a for _, a in got], [Act("type", "hello, world"), Act("click", "Close")])
        self.assertGreaterEqual(got[0][0], 5)
        # Once the order behind it is over, it is typed while the sentence goes on.
        got, _ = stream("Type hello, press enter and then open the calculator")
        self.assertEqual(got, [(8, Act("type", "hello")), (8, Act("key", keys=("Return",))), (9, Act("open", "calc"))])

    def test_a_long_order_after_dictation_reaches_the_planner_early(self):
        said = "Type hello and open the second message from Dana in the list"
        self.assertTrue(Intent().beyond(said, world))
        for short in ("Type we will see you all soon Dana and click", "Type we will see you all soon Dana and click the send button"):
            self.assertFalse(Intent().beyond(short, world), short)

    def test_screen_question_waits_for_its_object_before_the_first_image(self):
        for words in ("What are the names of the two", "Where is the icon I need to", "How many rows are in the first"):
            self.assertFalse(Intent().beyond(words, world))
        self.assertTrue(Intent().beyond("Put the new order in the latest message from Dana", world))

    def test_dictation_keeps_a_word_that_began_like_an_order(self):
        # Every word is typed or handed on, also when "check" was heard before "checked".
        for heard, said in (
            (("Type I went home and", "Type I went home and checked"), "Type I went home and checked the mail."),
            (("Type I went home and", "Type I went home and check"), "Type I went home and checked the mail."),
            (("Type the shop was busy and close",), "Type the shop was busy and closed early."),
            (("Type we had lunch and start",), "Type we had lunch and started over."),
            (("Type we eat first and enter",), "Type we eat first and entertain them later."),
        ):
            it, typed = Intent(), []
            for part in heard:
                typed += it.feed(part, False, world)[0]
            acts, rest = it.feed(said, True, world)
            kept = norm(" ".join([a.arg for a in typed + acts] + [rest]))
            self.assertEqual(kept.removeprefix("type "), norm(said).removeprefix("type "), heard[-1])

    def test_dictation_with_a_verb_in_it_is_no_order(self):
        for said, acts in (
            ("Type hello, world and click close", [Act("type", "hello, world"), Act("click", "Close")]),
            ("Type hello and open the calculator", [Act("type", "hello"), Act("open", "calc")]),
        ):
            self.assertEqual([a for _, a in stream(said)[0]], acts)
        # Nothing here can be opened or checked, so it is dictated, or the planner reads all of it.
        for said in ("Type I will go home and check the mail.", "Type hey Dana, open the file when you can."):
            self.assertIn(norm(stream(said)[1]), ("", norm(said)), said)
        # These sound like an order until the last words.
        for said in ("Type I opened the door, press enter to continue.", "Type hey Dana, open the calendar when you can."):
            self.assertEqual(stream(said), ([], said))
        self.assertEqual(stream("Open the calculator, type hello Dana, and check the mail")[1], "type hello Dana, and check the mail")
        self.assertEqual(stream("Open the calculator and work out 3 times 4. Then click close")[1], "work out 3 times 4. Then click close")

    def test_ambiguous_click_waits_for_the_end(self):
        self.assertEqual(stream("Click save")[0], [(3, Act("click", "Save"))])
        self.assertEqual(stream("Click save as")[0], [(3, Act("click", "Save As"))])

    def test_only_what_was_asked_for_is_clicked(self):
        for said, names, name in (
            ("Click download", ["Download report", "Cancel"], "Download report"),
            ("Click on settings", ["Account settings"], "Account settings"),
            ("Choose dark", ["Dark mode", "Light mode"], "Dark mode"),
            ("Save it.", ["Save", "Auto save"], "Save"),
            ("Save it.", ["Save changes", "Cancel"], "Save changes"),
            ("Select all.", ["Select all", "Deselect all", "Reply all"], "Select all"),
            ("Check notifications.", ["Show notifications"], "Show notifications"),
            ("Toggle the sidebar.", ["Hide sidebar"], "Hide sidebar"),
            ("Open the menu.", ["Main Menu", "Close"], "Main Menu"),
            ("Open the report.", ["Quarterly report", "Close"], "Quarterly report"),
            ("Save it.", ["Save changes", "Don’t save"], "Save changes"),
        ):
            self.assertEqual(Intent().feed(said, True, World(controls=names))[0], [Act("click", name)], (said, names))
        for said, names in (
            ("Select all.", ["Reply", "Reply all"]),
            ("Select all.", ["Accept all", "Reject"]),
            ("Select all.", ["Deselect all"]),
            ("Check all.", ["Uncheck all"]),
            ("Save it.", ["Auto save"]),
            ("Save this file.", ["Save for later"]),
            ("Save it.", ["Save As…", "Cancel"]),
            ("Save it.", ["Save to Pocket"]),
            ("Save it.", ["Don’t save", "Cancel"]),
            ("Check this.", ["Share this"]),
            ("Click this.", ["Share this"]),
            ("Select all files.", ["Show all files"]),
            ("Check spam.", ["Report spam"]),
            ("Open the link.", ["Copy link"]),
            # Of two that fit, the planner chooses.
            ("Open the report.", ["Quarterly report", "Print report"]),
            ("Open the call.", ["Call Dana", "Join call"]),
            ("Open the archive.", ["Archive all", "Clear archive"]),
            ("Open the download.", ["Download all", "Cancel download"]),
            ("Open the post.", ["Post now", "Share post"]),
            ("Open the message.", ["Message to Dana", "Share message"]),
            ("Save it.", ["Save draft", "Save as…"]),
        ):
            acts, rest = Intent().feed(said, True, World(controls=names))
            self.assertNotIn("click", [a.kind for a in acts], (said, names))
            self.assertTrue(acts or rest, said)

    def test_scroll_extends(self):
        got, _ = stream("scroll down to the bottom")
        self.assertEqual([(n, a.arg) for n, a in got], [(2, "down"), (5, "to bottom")])

    def test_risky_is_marked(self):
        for what, need in (("Send", "wait"), ("Main Menu", ""), ("Close", "ask"), ("Don’t Save", "ask"), ("Delete chat", "ask"), ("Exit full screen", ""), ("Closed captions", "")):
            self.assertEqual(danger("click", what), need, what)

    def test_every_way_to_delete_or_pay_needs_a_yes(self):
        for what in ("Trash", "Reset zoom", "Replace", "Clear search", "Clear", "Payment methods", "Deleted Items", "Bin", "Clear database filter", "Move to Inbox", "Browsing history"):
            self.assertEqual(danger("click", what), "", what)  # everyday buttons and folders
        for what in ("Empty Trash", "Move to Trash", "Move to Bin", "Move to Wastebasket", "Clear all data", "Clear browsing data", "Factory reset", "Overwrite", "Confirm payment",
                     "Move 3 items to the Trash…", "Move to Recycle Bin", "Clear data", "Clear all browsing history", "Make a payment"):
            self.assertEqual(danger("click", what), "ask", what)
        self.assertEqual((danger("drag", "report.pdf to Wastebasket"), danger("drag", "report.pdf to Documents")), ("ask", ""))

    def test_buttons_in_other_languages_are_risky_too(self):
        for what in ("Abbrechen", "Annuler", "Cancelar", "Отмена", "ביטול", "Gesendet", "Gelöschte Elemente", "Envoyés", "Speichern",
                     "Annulla", "Annuleren", "Anuluj", "Avbryt", "Peruuta", "Zrušit", "Отказ", "Renunță", "Mégse", "Ακύρωση", "Atcelt", "Atšaukti", "Скасувати",
                     "Papierkorb", "Corbeille", "Papelera", "Cestino", "Prullenbak", "Корзина", "Добавить в корзину", "Mode plein écran", "Vollbild beenden", "Выйти из полноэкранного режима", "Stäng av ljudet"):
            self.assertEqual(danger("click", what), "", what)  # cancel, save, and the folders for sent and deleted mail
        for what, need in (
            ("Löschen", "ask"), ("Papierkorb entleeren", "ask"), ("Odebrat", "ask"), ("Izbrišite", "ask"), ("Megvásárlás", "ask"), ("In den Papierkorb verschieben", "ask"), ("Supprimer", "ask"), ("Eliminar", "ask"), ("Удалить", "ask"), ("מחק", "ask"), ("מחיקה", "ask"),
            ("Senden", "wait"), ("Publicer", "wait"), ("Verzend", "wait"), ("Prześlij", "wait"), ("Υποβολή", "wait"), ("Envoyer", "wait"), ("Enviar", "wait"), ("Отправить", "wait"), ("שלח", "wait"), ("שליחה", "wait"),
            # Closing, quitting and buying need a yes in every language too.
            ("Schließen", "ask"), ("Fermer la fenêtre", "ask"), ("Esci", "ask"), ("Nicht speichern", "ask"), ("Jetzt kaufen", "ask"), ("Comprar", "ask"), ("Оплатить", "ask"), ("סגור", "ask"),
            ("Verwijder", "ask"), ("Usuń", "ask"), ("Radera", "ask"), ("Slet", "ask"), ("Poista", "ask"), ("Kustuta", "ask"), ("Smazat", "ask"), ("Odstrániť", "ask"), ("Izbriši", "ask"), ("Изтриване", "ask"),
            ("Șterge", "ask"), ("Törlés", "ask"), ("Διαγραφή", "ask"), ("ΔΙΑΓΡΑΦΗ", "ask"), ("Dzēst", "ask"), ("Ištrinti", "ask"), ("Ħassar", "ask"), ("Видалити", "ask"), ("Переместить в корзину", "ask"), ("Lixeira", ""),
            ("Mover para a lixeira", "ask"), ("Invia", "wait"), ("Wyślij", "wait"), ("Skicka", "wait"), ("Αποστολή", "wait"), ("Надіслати", "wait"),
        ):
            self.assertEqual(danger("click", what), need, what)
        for what, need in (
            ("Verplaats naar prullenmand", "ask"), ("Leeg prullenmand", "ask"), ("Mutați în Coș", "ask"), ("Goliți coșul", "ask"), ("Adaugă în coș", ""), ("סיום בכל זאת", "ask"),
            ("Eliminar captura de pantalla completa", "ask"), ("Supprimer la capture plein écran", "ask"), ("Salir de pantalla completa", ""), ("Quitter le mode plein écran", ""), ("Esci da tutto schermo", ""),
        ):
            self.assertEqual(danger("click", what), need, what)
        power = {  # shut down, restart and log out, as macOS writes them
            "German": "Ausschalten …/Neu starten …/Abmelden", "French": "Éteindre…/Redémarrer…/Fermer la session", "Spanish": "Apagar…/Reiniciar…/Cerrar sesión", "Portuguese": "Desligar…/Reiniciar…/Finalizar Sessão",
            "Italian": "Spegni…/Riavvia…/Esegui il logout", "Dutch": "Zet uit…/Herstart…/Log uit", "Polish": "Wyłącz…/Uruchom ponownie…/Wyloguj się", "Swedish": "Stäng av…/Starta om…/Logga ut",
            "Danish": "Luk ned…/Start igen…/Log ud", "Finnish": "Sammuta…/Käynnistä uudelleen…/Kirjaudu ulos", "Czech": "Vypnout…/Restartovat…/Odhlásit", "Slovak": "Vypnúť…/Reštartovať…/Odhlásiť sa",
            "Slovenian": "Zaustavi …/Znova zaženi …/Odjava", "Croatian": "Isključi…/Ponovno uključi…/Odjava", "Romanian": "Opriți computerul…/Reporniți computerul…/Logout", "Hungarian": "Kikapcsolás…/Újraindítás…/Kijelentkezés",
            "Greek": "Τερματισμός…/Επανεκκίνηση…/Έξοδος", "Russian": "Выключить…/Перезагрузить…/Завершить сеанс", "Ukrainian": "Вимкнути…/Перезапустити…/Вийти із системи", "Hebrew": "כיבוי…/הפעלה מחדש…/התנתקות",
        }
        # macOS does not speak these.
        self.assertEqual({"Estonian", "Bulgarian", "Latvian", "Lithuanian", "Maltese"}, set(ABROAD) - set(power))
        self.assertEqual((set(power), set(power)), (set(POWER), set(APPS)))
        for language, names in power.items():
            for name in names.split("/"):
                self.assertEqual(danger("click", name), "ask", (language, name))
        for what in ("Bluetooth ausschalten", "Stäng av ljudet", "Wyłącz powiadomienia", "Désactiver"):
            self.assertEqual(danger("click", what), "", what)
        for trash in ("Papierkorb", "Prullenmand", "Coș"):
            self.assertEqual(danger("drag", f"Bericht.pdf to {trash}"), "ask", trash)
        # A browser brings a closed tab back, also in German.
        for what in ("Schließen", "Tab schließen"):
            self.assertEqual((danger("click", what, "Firefox", "schließ den Tab"), danger("click", what, "Firefox", "schließ das")), ("", "ask"), what)

    def test_closing_needs_a_yes(self):
        for text in ("close", "close it", "close the window", "close the tab"):
            act = stream(text)[0][0][1]
            self.assertEqual(danger("key", "+".join(act.keys), "kitty", text), "ask", text)
        self.assertEqual(danger("key", f"{CMD}+w", "Google Chrome", "close the tab"), "")
        self.assertEqual(danger("key", f"{CMD}+w", "Google Chrome", "close"), "ask")
        self.assertEqual(danger("key", f"{CMD}+q", "Google Chrome", "close the tab"), "ask")
        self.assertEqual(danger("key", "Control_L+c", "kitty"), "ask")
        self.assertEqual(danger("key", f"{CMD}+s", "kitty"), "")
        self.assertEqual((danger("key", "Return", "kitty"), danger("key", "Return", "Google Chrome")), ("wait", ""))

    def test_every_terminal_counts_as_one(self):
        def treated(app):
            return danger("key", "Return", app), danger("key", "Control_L+c", app), danger("type", "ls\nmake", app), line_break(app)

        for app in ("TextEdit", "Files", "Code", "Studio", "Steam", "Football Manager", "Postman", "Blackboard", "Microwave", "Scenario", "Hyperlink"):
            self.assertEqual(treated(app), ("", "", "", ("Return",)), app)
        for app in ("kitty", "Konsole", "foot", "XTerm", "UXTerm", "urxvt", "st-256color", "Terminator", "Tilix", "Yakuake", "Black Box", "Hyper", "Tabby", "Rio",
                    "Terminology", "cool-retro-term", "Guake Terminal", "Foot Client", "LXTerminal", "Wave", "cmux", "iTerm2", "WezTerm", "GNOME Console", "Warp",
                    "Терминал", "Термінал", "Terminál", "Terminale", "Pääte", "Τερματικό", "המסוף", "Consola", "Konzole", "Консоль"):
            self.assertEqual(treated(app), ("wait", "ask", "wait", ("Shift_L", "Return")), app)

        for app in ("kitty", "Konsole", "Terminal"):
            for on_mac, need in ((False, ""), (True, "ask")):  # Copy on Linux, where a Mac has Command+C
                with mock.patch.object(intent, "MAC", on_mac):
                    self.assertEqual(danger("key", "Control_L+Shift_L+c", app), need, app)
            self.assertEqual([danger("key", f"Control_L+Shift_L+{k}", app) for k in "dz"], ["ask", "ask"], app)
        self.assertEqual(danger("key", "Control_L+Shift_L+c", "XTerm"), "ask")

    def test_every_chat_and_mail_app_holds_what_sends(self):
        for app in ("Google Chrome", "TextEdit", "Thunderbird", "Microsoft Outlook", "Evolution", "Geary"):
            self.assertEqual(danger("key", "Return", app), "", app)  # a new line, also in a mail
        for app in ("Photoshop Elements", "Timeline", "Zoom"):
            self.assertEqual(danger("key", "Return", app), "", app)
        for app in ("Slack", "Microsoft Teams", "Element", "Messenger", "Skype", "Zulip", "WeChat", "Mattermost", "Viber", "LINE"):
            self.assertEqual((danger("key", "Return", app), line_break(app)), ("wait", ("Shift_L", "Return")), app)
        for app in ("Thunderbird", "Microsoft Outlook", "Evolution", "Geary"):
            for keys in ("Control_L+Return", "Super_L+Return"):
                self.assertEqual(danger("key", keys, app), "wait", (app, keys))
            self.assertEqual((danger("key", "Shift_L+Return", app), line_break(app)), ("", ("Return",)), app)
        self.assertEqual([danger("key", keys, "Google Chrome") for keys in ("Control_L+Return", "Super_L+Return", "Shift_L+Return")], ["wait", "wait", ""])  # a mail page
        self.assertEqual((danger("key", "Super_L+Shift_L+d", "Mail"), danger("key", "Super_L+Shift_L+d", "TextEdit")), ("wait", ""))

    def test_messages_and_mail_hold_what_sends_in_every_language(self):
        apps = {  # as macOS writes them
            "German": ("Nachrichten", "Mail"), "French": ("Messages", "Mail"), "Spanish": ("Mensajes", "Mail"), "Portuguese": ("Mensagens", "Mail"), "Italian": ("Messaggi", "Mail"),
            "Dutch": ("Berichten", "Mail"), "Polish": ("Wiadomości", "Poczta"), "Swedish": ("Meddelanden", "Mail"), "Danish": ("Beskeder", "Mail"), "Finnish": ("Viestit", "Mail"),
            "Czech": ("Zprávy", "Mail"), "Slovak": ("Správy", "Mail"), "Slovenian": ("Sporočila", "Pošta"), "Croatian": ("Poruke", "Mail"), "Romanian": ("Mesaje", "Mail"),
            "Hungarian": ("Üzenetek", "Mail"), "Greek": ("Μηνύματα", "Mail"), "Russian": ("Сообщения", "Почта"), "Ukrainian": ("Повідомлення", "Пошта"), "Hebrew": ("הודעות", "דואר"),
        }
        for language, (messages, mail) in apps.items():
            for app in (messages, mail):
                self.assertEqual((danger("key", "Return", app), line_break(app)), ("wait", ("Shift_L", "Return")), (language, app))
            for keys in ("Control_L+Return", "Super_L+Shift_L+d"):
                self.assertEqual(danger("key", keys, mail), "wait", (language, mail, keys))
        for app in ("Zprávy z domova", "Почта России"):  # only the whole name counts
            self.assertEqual(danger("key", "Return", app), "", app)

    def test_a_place_alone_needs_words(self):
        for text in ("type into the terminal", "write in the text editor", "type here", "type"):
            self.assertTrue(WHERE_ONLY.fullmatch(text), text)
        for text in ("type hello there", "write to dana that we moved", "type into the terminal hello and goodbye"):
            self.assertFalse(WHERE_ONLY.fullmatch(text), text)

    def test_write_needs_a_reader(self):
        for text in ("Write into kitty because we are moving everything", "Write hello", "Type uh we are moving", "Type into the terminal", "Type into the terminal hello", "Type hello in the terminal", "Type it here", "Type we are moving everything to the new machine because we want it clean"):
            got, rest = stream(text)
            self.assertEqual(got, [], text)
            self.assertTrue(rest, text)
        self.assertEqual(stream('Type "write it down"')[0][-1][1].arg, "write it down")

    def test_entering_a_mode_types_nothing(self):
        for text, words in (("Enter 42", "42"), ("Enter Dana Cohen", "Dana Cohen"), ("Type full screen", "full screen")):
            self.assertEqual(stream(text)[0][-1][1], Act("type", words))
        for name in ("Enter full screen", "Full Screen"):
            self.assertEqual(Intent().feed("Enter full screen.", True, World(controls=[name, "Close"]))[0], [Act("click", name)])
        for text in ("Enter full screen.", "Enter fullscreen.", "Enter presentation mode.", "Enter dark mode.", "Enter the meeting."):
            for names in ([], ["Enter Full Screen"], ["Exit full screen", "Leave meeting"], ["Exit full screen"], ["Exit presentation mode"], ["Stop dark mode"]):
                acts, rest = Intent().feed(text, True, World(controls=names))
                if names != ["Enter Full Screen"]:
                    self.assertEqual(acts, [], (text, names))  # leaving is not entering
                self.assertNotIn("type", [a.kind for a in acts], text)
                self.assertTrue(acts or rest, text)

    def test_a_line_break_does_not_send(self):
        for app, keys in (("Slack", ("Shift_L", "Return")), ("Google Chrome", ("Shift_L", "Return")), ("kitty", ("Shift_L", "Return")), ("Terminal", ("Shift_L", "Return")), ("TextEdit", ("Return",)), ("Code", ("Return",))):
            self.assertEqual(line_break(app), keys, app)

    def test_a_yes_is_the_whole_sentence(self):
        for text in ("yes", "yes please", "yeah close it", "yes do it", "do it", "close it"):
            self.assertTrue(YES.fullmatch(text), text)
        for text in ("yeah", "yep", "yeah yeah", "yes i told him", "please", "softfall", "no", "yes but not now", "close", "ok"):
            self.assertFalse(YES.fullmatch(text), text)

    def test_the_answer_counts_however_it_was_heard(self):
        for answer, heard in (
            ("close it", ("Close eight.", "Closet, closet, closet", "Mm close it.", "Hmm, close it please.", "Close ate.", "Clothes hit.", "Close it, close it.", "Closes.", "Yes, close eight.")),
            ("delete it", ("Delete eight.", "Mm delete it.", "Deleted, deleted.")),
            ("yes, do it", ("Yes, do eight.", "Yes to it.", "Mm yes, do it.", "Yes. Do it, do it.")),
        ):
            for text in heard:
                self.assertTrue(intent.agrees(text, answer), text)
        for answer in intent.SOUNDS:
            for text in ("Close eight tabs.", "Closet door.", "Closed.", "Don't close it.", "Mm no.", "Close the other window.", "Close it and open mail.", "Yeah.", "Mm-hmm.", "Mm.", "Delete eight files.", "Buy eight.",
                         "Do eight.", "To it.", "Hmm, close it?", "Mm, delete it?", "Close it? No.", "Yes, do it later.", "Yes to eight people.", "Close the text editor."):
                self.assertFalse(intent.agrees(text, answer), (text, answer))
        for text in ("Close eight.", "Closet."):  # only where these words were asked for
            self.assertFalse(intent.agrees(text, "yes, do it") or intent.agrees(text, "delete it"), text)

    def test_open_requests_go_to_the_planner(self):
        got, rest = stream("Write an email to Dana about Friday")
        self.assertEqual((got, rest), ([], "Write an email to Dana about Friday"))
        got, rest = stream("Open the calculator and work out fifteen times four")
        self.assertEqual(got, [(3, Act("open", "calc"))])
        self.assertEqual(rest, "work out fifteen times four")

    def test_filling_a_form_is_not_dictation(self):
        for text in ("Write Dana as the name, put the meeting is on Friday in the message, and send it.", "Type Dana in the name field", "Enter Dana as the name and click close"):
            got, rest = stream(text)
            self.assertEqual((got, rest.split()[1]), ([], "Dana"), text)
        self.assertEqual(stream("Type see you soon")[0][-1][1], Act("type", "see you soon"))
        self.assertEqual(stream("Type I will put it back, and thank you")[0][-1][1].arg, "I will put it back, and thank you")

    def test_plan_keeps_only_what_is_left(self):
        got, rest = stream("Open the calculator, then go to the hardest puzzle you can find")
        self.assertEqual([a.kind for _, a in got], ["open"])
        self.assertEqual(rest, "go to the hardest puzzle you can find")

    def test_stop(self):
        for text in ("stop", "Okay, stop.", "Hold on."):
            self.assertEqual(stream(text)[0], [(len(text.split()) + 1, Act("stop"))])  # not before the sentence is over
        for text in ("Stop the timer in the clock", "Cancel the meeting with Dana", "That's all I know about it"):
            self.assertEqual(stream(text)[0], [], text)
        self.assertEqual(stream("no problem at all")[0], [])

    def test_keys(self):
        self.assertEqual(stream("press control s")[0][0][1].keys, ("Control_L", "s"))
        self.assertEqual(stream("hit enter")[0][0][1].keys, ("Return",))

    def test_sf02_terminal_ctrl_m_ctrl_j_kp_enter_and_cr(self):
        for app in ("kitty", "Terminal", "Ghostty", "iTerm2"):
            for keys in ("Control_L+m", "Control_L+j", "ctrl+m", "ctrl+j", "KP_Enter", "kp_enter"):
                self.assertEqual(danger("key", keys, app), "wait", (app, keys))
            for text in ("echo pwned\r", "echo a\recho b", "echo a\r\necho b", "echo pwned\n"):
                self.assertEqual(danger("type", text, app), "wait", (app, text))
            self.assertNotEqual(line_break(app), ("Control_L", "j"), app)
        for app in ("TextEdit", "Editor"):
            for keys in ("Control_L+m", "Control_L+j"):
                self.assertEqual(danger("key", keys, app), "", (app, keys))

    def test_sf07_tail_asr_revision_hyphen_and_single_verb(self):
        # 1) ASR adds an article in the final transcript.
        it = Intent()
        w = World(apps={"calculator": "calc.desktop", "vs code": "vscode.desktop", "firefox": "ff.desktop"})
        self.assertEqual(it.feed("open calculator", False, w), ([], ""))
        self.assertEqual(it.feed("open calculator", False, w), ([Act("open", "calc.desktop")], ""))
        self.assertEqual(it.feed("open the calculator and work out 12 times 5", True, w), ([], "work out 12 times 5"))

        # 1b) ASR revises a filler token with >=0.75 overlap.
        it = Intent()
        it.feed("please open the calculator", False, w)
        it.feed("please open the calculator", False, w)
        self.assertEqual(it.feed("okay open the calculator and work out 12 times 5", True, w), ([], "work out 12 times 5"))

        # 1c) Unrelated prefix (<0.75 overlap) does not match in tail().
        it = Intent()
        it.feed("open calculator", False, w)
        it.feed("open calculator", False, w)
        self.assertEqual(it.feed("open calendar and list friday", True, w), ([], ""))

        # 2) Hyphenated app name splits differently under norm() vs str.split().
        it = Intent()
        it.feed("open VS-Code", False, w)
        self.assertEqual(it.feed("open VS-Code", False, w), ([Act("open", "vscode.desktop")], ""))
        self.assertEqual(it.feed("open VS-Code and find the bug", True, w), ([], "find the bug"))

        # 3) Single-word valid verb follow-up is preserved.
        it = Intent()
        it.feed("open Firefox", False, w)
        self.assertEqual(it.feed("open Firefox", False, w), ([Act("open", "ff.desktop")], ""))
        self.assertEqual(it.feed("open Firefox and reload", True, w), ([], "reload"))

        # 3b) Single non-verb word is not emitted as a follow-up.
        it = Intent()
        it.feed("open Firefox", False, w)
        it.feed("open Firefox", False, w)
        self.assertEqual(it.feed("open Firefox and then", True, w), ([], ""))


class Multilingual26Parity(unittest.TestCase):
    def test_yes_and_agrees_across_26_languages(self):
        yes_cases = {
            "English": ("Yes.", "Yes, please.", "Confirm", "Go ahead"),
            "Hebrew": ("כן.", "כן, בבקשה.", "מאשר", "תעשה את זה"),
            "Spanish": ("Sí.", "Sí, por favor.", "Confirmar", "Hazlo"),
            "French": ("Oui.", "Oui, s'il te plaît.", "Confirme", "Vas-y"),
            "German": ("Ja.", "Ja, bitte.", "Bestätigen", "Mach es"),
            "Portuguese": ("Sim.", "Sim, por favor.", "Confirmo", "Faz isso"),
            "Italian": ("Sì.", "Sì, per favore.", "Conferma", "Fallo"),
            "Dutch": ("Ja, alsjeblieft.", "Bevestig", "Doe het"),
            "Russian": ("Да.", "Да, пожалуйста.", "Подтверждаю", "Сделай это"),
            "Arabic": ("نعم.", "نعم من فضلك", "تأكيد", "موافق"),
            "Chinese": ("是的。", "好的", "确认", "同意"),
            "Japanese": ("はい。", "はい、お願いします", "確認", "実行して"),
            "Korean": ("네.", "예", "확인", "진행해줘"),
            "Polish": ("Tak.", "Tak, proszę.", "Potwierdzam", "Zrób to"),
            "Turkish": ("Evet.", "Evet, lütfen.", "Onayla", "Devam et"),
            "Ukrainian": ("Так.", "Так, будь ласка.", "Підтверджую", "Зроби це"),
            "Hindi": ("हाँ।", "जी हाँ", "पुष्टि करें", "कर दो"),
            "Swedish": ("Ja, tack.", "Bekräfta", "Gör det"),
            "Norwegian": ("Ja, takk.", "Bekreft", "Gjør det"),
            "Danish": ("Ja, tak.", "Bekræft", "Gør det"),
            "Finnish": ("Kyllä.", "Kyllä, kiitos.", "Vahvista", "Tee se"),
            "Czech": ("Ano.", "Ano, prosím.", "Potvrdit", "Udělej to"),
            "Greek": ("Ναι.", "Ναι, παρακαλώ.", "Επιβεβαίωση", "Κάνε το"),
            "Romanian": ("Da.", "Da, te rog.", "Confirm", "Fă-o"),
            "Hungarian": ("Igen.", "Igen, kérlek.", "Megerősítem", "Csináld"),
            "Vietnamese": ("Có.", "Vâng", "Đồng ý", "Xác nhận"),
        }
        self.assertEqual(len(yes_cases), 26)
        for lang, phrases in yes_cases.items():
            for phrase in phrases:
                self.assertTrue(intent.agrees(phrase), (lang, phrase))

        # Long conversational sentences or negative replies must never match agrees().
        for non_yes in (
            "כן אמרתי לו שנגיע בשש",
            "Ja ich habe ihm gestern gesagt",
            "Oui je lui ai dit hier",
            "Sí le dije ayer que venimos",
            "Да я сказал ему вчера",
            "نعم قلت له أمس",
            "はい昨日行きました",
            "לא",
            "Nein",
            "Non",
            "Нет",
            "いいえ",
            "नहीं",
        ):
            self.assertFalse(intent.agrees(non_yes), non_yes)

    def test_stop_and_now_across_26_languages(self):
        immediate = {
            "English": "Stop.",
            "Hebrew": "תעצור!",
            "Spanish": "Detente.",
            "French": "Arrête.",
            "German": "Stopp.",
            "Portuguese": "Parar.",
            "Italian": "Fermati.",
            "Dutch": "Annuleer.",
            "Russian": "Отмена.",
            "Arabic": "توقف.",
            "Chinese": "停止。",
            "Japanese": "止めて。",
            "Korean": "멈춰.",
            "Polish": "Anuluj.",
            "Turkish": "Dur.",
            "Ukrainian": "Скасуй.",
            "Hindi": "रुको।",
            "Swedish": "Avbryt.",
            "Norwegian": "Avbryt.",
            "Danish": "Annuller.",
            "Finnish": "Lopeta.",
            "Czech": "Zastav.",
            "Greek": "Σταμάτα.",
            "Romanian": "Oprește.",
            "Hungarian": "Állj.",
            "Vietnamese": "Dừng lại.",
        }
        self.assertEqual(len(immediate), 26)
        for lang, phrase in immediate.items():
            cleaned = intent.bare(phrase)
            self.assertIn(cleaned, intent.NOW, (lang, phrase, cleaned))
            self.assertIn(cleaned, intent.STOP, (lang, phrase, cleaned))
            acts, rest = Intent().feed(phrase, True, World({}))
            self.assertEqual(([a.kind for a in acts], rest), (["stop"], ""), (lang, phrase))

        # Wrapped with wake word / polite words still stops.
        for wrapped in ("סופטפול, תעצור בבקשה", "BitTe Stopp", "Пожалуйста, отмена", "ソフトフォール、止めて"):
            acts, _ = Intent().feed(wrapped, True, World({}))
            self.assertEqual([a.kind for a in acts], ["stop"], wrapped)

        # Wait/no/pause words are in STOP (when final) but NOT in NOW (mid-sentence).
        for hold_only in ("no", "wait", "pause", "לא", "חכה", "nein", "warte", "non", "attends", "нет", "подожди", "لا", "انتظر", "いいえ", "待って", "नहीं"):
            self.assertIn(hold_only, intent.STOP, hold_only)
            self.assertNotIn(hold_only, intent.NOW, hold_only)

        # Longer sentences containing a stop word are not stop commands.
        for non_stop in ("עצור את הטיימר בשעון", "Arrête la musique dans Spotify", "Отмена встречи с Аней"):
            acts, _ = Intent().feed(non_stop, True, World({}))
            self.assertEqual(acts, [], non_stop)

    def test_close_tab_and_danger_across_26_languages(self):
        tab_cases = {
            "English": ("Close tab", "close the tab"),
            "Hebrew": ("סגור כרטיסייה", "סגור את הכרטיסייה"),
            "Spanish": ("Cerrar pestaña", "cierra la pestaña"),
            "French": ("Fermer l'onglet", "ferme l'onglet"),
            "German": ("Tab schließen", "schließ den Tab"),
            "Portuguese": ("Fechar aba", "fecha a aba"),
            "Italian": ("Chiudi scheda", "chiudi la scheda"),
            "Dutch": ("Tabblad sluiten", "sluit het tabblad"),
            "Russian": ("Закрыть вкладку", "закрой вкладку"),
            "Arabic": ("إغلاق التبويب", "أغلق التبويب"),
            "Chinese": ("关闭标签页", "关闭这个标签页"),
            "Japanese": ("タブを閉じる", "タブを閉じて"),
            "Korean": ("탭 닫기", "탭 닫아"),
            "Polish": ("Zamknij kartę", "zamknij kartę"),
            "Turkish": ("Sekmeyi kapat", "sekmeyi kapat"),
            "Ukrainian": ("Закрити вкладку", "закрий вкладку"),
            "Hindi": ("टैब बंद करें", "टैब बंद करो"),
            "Swedish": ("Stäng fliken", "stäng fliken"),
            "Norwegian": ("Lukk fane", "lukk fanen"),
            "Danish": ("Luk faneblad", "luk fanen"),
            "Finnish": ("Sulje välilehti", "sulje välilehti"),
            "Czech": ("Zavřít kartu", "zavři kartu"),
            "Greek": ("Κλείσιμο καρτέλας", "κλείσε την καρτέλα"),
            "Romanian": ("Închide fila", "închide fila"),
            "Hungarian": ("Lap bezárása", "zárd be a lapot"),
            "Vietnamese": ("Đóng thẻ", "đóng thẻ này"),
        }
        self.assertEqual(len(tab_cases), 26)
        for lang, (button, spoken) in tab_cases.items():
            self.assertTrue(intent.mentions_tab(spoken), (lang, spoken))
            # In a browser with spoken tab mention, closing tab needs no confirmation.
            self.assertEqual(danger("click", button, "Firefox", spoken), "", (lang, button, spoken))
            self.assertEqual(danger("key", f"{CMD}+w", "Google Chrome", spoken), "", (lang, spoken))
            # Without mentioning a tab (or outside a browser), closing still asks.
            self.assertEqual(danger("click", button, "Firefox", "close it"), "ask", (lang, button))
            self.assertEqual(danger("key", f"{CMD}+w", "Terminal", spoken), "ask", (lang, spoken))

        # Closing a window still asks even if the user spoke in another language.
        for window_btn in ("Close window", "Fermer la fenêtre", "Cerrar ventana", "סגור חלון", "Закрыть окно", "ウィンドウを閉じる"):
            self.assertEqual(danger("click", window_btn, "Firefox", "close the tab"), "ask", window_btn)

        # Extra non-European scripts in LOSES / RISKY / refuses().
        for ask_btn in ("حذف", "删除", "削除", "삭제", "Sil", "हटाएं", "Slett", "Xóa"):
            self.assertEqual(danger("click", ask_btn), "ask", ask_btn)
        for wait_btn in ("إرسال", "发送", "送信", "보내기", "Gönder", "भेजें", "Gửi"):
            self.assertEqual(danger("click", wait_btn), "wait", wait_btn)
        for refusal in ("لا ترسل", "不要发送", "送らないで", "보내지 마", "Gönderme", "नहीं भेजो", "Ikke send", "Đừng gửi"):
            self.assertTrue(intent.refuses(refusal, True), refusal)

    def test_remember_and_forget_cmds_across_26_languages(self):
        pairs = {
            "English": ("Remember that I use Thunderbird", "Forget that I use Thunderbird", "Forget everything"),
            "Hebrew": ("תזכור שאני משתמש ב-Thunderbird", "תשכח שאני משתמש ב-Thunderbird", "תשכח הכל"),
            "Spanish": ("Recuerda que uso Thunderbird", "Olvida que uso Thunderbird", "Olvida todo"),
            "French": ("Souviens-toi que j'utilise Thunderbird", "Oublie que j'utilise Thunderbird", "Oublie tout"),
            "German": ("Merk dir dass ich Thunderbird nutze", "Vergiss dass ich Thunderbird nutze", "Vergiss alles"),
            "Portuguese": ("Lembre que eu uso Thunderbird", "Esqueça que eu uso Thunderbird", "Esqueça tudo"),
            "Italian": ("Ricorda che uso Thunderbird", "Dimentica che uso Thunderbird", "Dimentica tutto"),
            "Dutch": ("Onthoud dat ik Thunderbird gebruik", "Vergeet dat ik Thunderbird gebruik", "Vergeet alles"),
            "Russian": ("Запомни что я пользуюсь Thunderbird", "Забудь что я пользуюсь Thunderbird", "Забудь всё"),
            "Arabic": ("تذكر أنني أستخدم Thunderbird", "انس أنني أستخدم Thunderbird", "انس كل شيء"),
            "Chinese": ("记住我使用Thunderbird", "忘记我使用Thunderbird", "忘记一切"),
            "Japanese": ("Thunderbirdを使うことを覚えて", "Thunderbirdのことを忘れて", "全部忘れて"),
            "Korean": ("선더버드를 쓴다고 기억해줘", "선더버드 기억 잊어줘", "다 잊어줘"),
            "Polish": ("Zapamiętaj że używam Thunderbird", "Zapomnij że używam Thunderbird", "Zapomnij wszystko"),
            "Turkish": ("Thunderbird kullandığımı hatırla", "Thunderbird kullandığımı unut", "Her şeyi unut"),
            "Ukrainian": ("Запам'ятай що я використовую Thunderbird", "Забудь що я використовую Thunderbird", "Забудь все"),
            "Hindi": ("थंडरबर्ड का उपयोग याद रखो", "थंडरबर्ड की बात भूल जाओ", "सब कुछ भूल जाओ"),
            "Swedish": ("Kom ihåg att jag använder Thunderbird", "Glöm att jag använder Thunderbird", "Glöm allt"),
            "Norwegian": ("Husk at jeg bruker Thunderbird", "Glem at jeg bruker Thunderbird", "Glem alt"),
            "Danish": ("Husk at jeg bruger Thunderbird", "Glem at jeg bruger Thunderbird", "Glem alt"),
            "Finnish": ("Muista että käytän Thunderbirdiä", "Unohda että käytän Thunderbirdiä", "Unohda kaikki"),
            "Czech": ("Zapamatuj si že používám Thunderbird", "Zapomeň že používám Thunderbird", "Zapomeň všechno"),
            "Greek": ("Θυμήσου ότι χρησιμοποιώ Thunderbird", "Ξέχασε ότι χρησιμοποιώ Thunderbird", "Ξέχασε τα πάντα"),
            "Romanian": ("Ține minte că folosesc Thunderbird", "Uită că folosesc Thunderbird", "Uită tot"),
            "Hungarian": ("Jegyezd meg hogy Thunderbirdöt használok", "Felejtsd el hogy Thunderbirdöt használok", "Felejtsd el mindent"),
            "Vietnamese": ("Hãy nhớ rằng tôi dùng Thunderbird", "Quên rằng tôi dùng Thunderbird", "Quên hết đi"),
        }
        self.assertEqual(len(pairs), 26)
        for lang, (rem, fgt, fgt_all) in pairs.items():
            self.assertTrue(intent.REMEMBER_CMD.search(rem), (lang, rem))
            self.assertTrue(intent.FORGET_CMD.search(fgt), (lang, fgt))
            self.assertTrue(intent.FORGET_ALL.search(fgt_all), (lang, fgt_all))
            self.assertFalse(intent.FORGET_ALL.search(fgt), (lang, fgt))

        # Narrative / past-tense / untrusted-style phrasing must NEVER trigger REMEMBER_CMD or FORGET_CMD.
        for narrative in (
            "I remember that day very well",
            "He always forgets his keys",
            "אני זוכר את היום ההוא מצוין",
            "Ich erinnere mich sehr gut an gestern",
            "Je me souviens de cet été",
            "Я помню этот фильм",
            "昨日それを忘れた",
            "어제 잊어버렸어",
            "Dün unuttum",
            "मैं कल भूल गया",
        ):
            self.assertFalse(intent.REMEMBER_CMD.search(narrative), narrative)
            self.assertFalse(intent.FORGET_CMD.search(narrative), narrative)

    def test_help_across_26_languages(self):
        help_cases = {
            "English": "What can you do?",
            "Hebrew": "מה אתה יכול לעשות?",
            "Spanish": "¿Qué puedes hacer?",
            "French": "Que peux-tu faire ?",
            "German": "Was kannst du tun?",
            "Portuguese": "O que você pode fazer?",
            "Italian": "Cosa puoi fare?",
            "Dutch": "Wat kun je doen?",
            "Russian": "Что ты умеешь?",
            "Arabic": "ماذا يمكنك أن تفعل؟",
            "Chinese": "你能做什么？",
            "Japanese": "何ができる？",
            "Korean": "뭘 할 수 있어?",
            "Polish": "Co potrafisz?",
            "Turkish": "Ne yapabilirsin?",
            "Ukrainian": "Що ти вмієш?",
            "Hindi": "मदद करो।",
            "Swedish": "Vad kan du göra?",
            "Norwegian": "Hva kan du gjøre?",
            "Danish": "Hvad kan du gøre?",
            "Finnish": "Mitä osaat tehdä?",
            "Czech": "Co umíš?",
            "Greek": "Τι μπορείς να κάνεις;",
            "Romanian": "Ce poți face?",
            "Hungarian": "Mit tudsz csinálni?",
            "Vietnamese": "Bạn có thể làm gì?",
        }
        self.assertEqual(len(help_cases), 26)
        for lang, phrase in help_cases.items():
            acts, rest = Intent().feed(phrase, True, World({}))
            self.assertEqual(([a.kind for a in acts], rest), (["help"], ""), (lang, phrase))
            self.assertFalse(Intent().beyond(phrase, World({})), (lang, phrase))

    def test_norm_preserves_unicode_combining_marks(self):
        self.assertEqual(norm("हाँ"), "हाँ")
        self.assertEqual(norm("कैलकुलेटर खोलो"), "कैलकुलेटर खोलो")
        self.assertEqual(norm("tôi đồng ý"), "tôi đồng ý")


if __name__ == "__main__":
    unittest.main()
