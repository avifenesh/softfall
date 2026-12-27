"""Turn speech into actions while it is still arriving.

feed() gets the whole utterance so far, again and again. It returns only what has
become safe to do. Opening, focusing, scrolling and clicking a uniquely named
control start on partial speech. Typing waits for the end of its clause, and for the
end of the order that follows it. When no plain command follows, the verb may belong to
the dictated text. Anything that is not a plain command is left for the planner when the
utterance ends.
"""

import re
import sys
from dataclasses import dataclass, field

MAC = sys.platform == "darwin"
CMD = "Super_L" if MAC else "Control_L"  # the key that shortcuts use
FILLER = r"(?:(?:um+|uh+|mm+|hm+|please|okay|ok|so|now|just|hey|hi|softfall|can you|could you|would you|will you|i want you to|i need you to|i'd like you to|let's|go ahead and|and|then|also)\b[\s,.]*)*"
VERB = (
    r"(?:open(?: up)?|launch|start|switch (?:over )?to|focus(?: on)?|bring up|"
    r"scroll|click(?: on)?|press|tap(?: on)?|hit|select|choose|toggle|check|"
    r"type|write|enter|dictate|"
    r"close|minimi[sz]e|undo|redo|copy|paste|cut|save|go to|go back|search for|search|"
    r"show me|point (?:to|at)|where is|where's)"
)
# A new clause starts at a joiner followed by a verb, so commas inside dictated text stay put.
JOIN = re.compile(
    rf"(?:[,.;!?]+\s*|\s+)(?:(?:and then|and|then|after that)\b[\s,]*){FILLER}(?={VERB}\b)|[,.;!?]+\s+{FILLER}(?={VERB}\b)",
    re.IGNORECASE,
)
HEAD = re.compile(rf"^{FILLER}({VERB})\b[\s,]*(.*)$", re.IGNORECASE | re.DOTALL)
STOP = {"stop", "stop watching", "cancel", "never mind", "nevermind", "wait", "hold on", "stop it", "stop that", "no stop", "no", "pause"}
NOW = STOP - {"no", "wait", "pause"}  # these end what is under way even before the sentence is over
# What ends a countdown when a sentence begins with it, in the languages that the speech models know: no, stop, wait, cancel and "don't send it".
NO = {
    "English": "no|nope|not|stop|wait|cancel|don't|do not|hold (?:on|it|off)|hang on|never ?mind|(?:oh|actually) no",
    "German": "nein|nö|nicht|noch nicht|bitte nicht|stopp|halt|warten?|moment|abbrechen|lass (?:das|es)",
    "French": "non|annule[rz]?|arrête[rz]?|attend(?:s|ez)|n(?:e |').*pas|pas (?:encore|maintenant|ça)|surtout pas",
    "Spanish": "cancel(?:a|ar|e)|cancélalo|esper[ae]n?|detente|detenlo|páralo|alto|(?:todavía|aún) no",
    "Portuguese": "não|cancel(?:a|ar|e)|esper[ae]|parar|pára|pare com|(?:ainda|agora) não",
    "Italian": "non|annulla(?:lo|re)?|aspett[ai]|ferm[aoi]|fermati|basta",
    "Dutch": "nee|niet|nog niet|wacht|annule(?:er|ren)|stoppen",
    "Polish": "nie|jeszcze nie|(?:po|za)?czekaj|anuluj|przestań|stój|zatrzymaj",
    "Swedish": "nej|inte|skicka (?:den |det )?inte|vänta|avbryt|sluta|stoppa?|låt bli",
    "Danish": "nej|ikke|send (?:den |det )?ikke|vent|annull[eé]r|afbryd|stop|lad være",
    "Finnish": "älä|odota|peru(?:uta)?|lopeta|seis|pysäytä|ei (?:vielä|nyt|kiitos)",
    "Estonian": "ära|ärge|oota|oodake|tühista|loobu|lõpeta|peatu|stopp|ei (?:veel|praegu)",
    "Czech": "(?:ještě|teď) ne|počkej(?:te)?|zruš(?:it)?|přestaň|stůj|zastav|ne(?:posílej|odesílej|dělej)(?:te)?",
    "Slovak": "nie|ešte nie|počkaj(?:te)?|zruš(?:iť)?|prestaň|stoj|zastav|ne(?:posielaj|odosielaj)(?:te)?",
    "Slovenian": "še ne|ne (?:pošlji|pošiljaj|še)|počakaj(?:te)?|prekliči|ustavi|nehaj|stoj",
    "Croatian": "još ne|ne (?:pošalji|šalji|još)|nemoj(?:te)?|(?:pri)?čekaj(?:te)?|otkaži|odustani|poništi|prekini|stani|stoj|zaustavi",
    "Bulgarian": "не|още не|недей|стоп|спри|(?:по|из)?чакай|откажи|отказ|отмяна",
    "Romanian": "încă nu|nu (?:(?:l|o|le|mai) )?(?:trimite(?:[țţ]i)?|încă|acum)|opre[șş]te|anulează|a[șş]teaptă|renun[țţ]ă|stai",
    "Hungarian": "nem|(?:meg)?állj|várj|mégsem?|még ne|ne (?:küldd|küldje|még|most)",
    "Greek": "όχι|μην?|στοπ|σταμάτα|σταμάτησε|στάσου|περίμενε|ακύρω(?:ση|σε)|άκυρο",
    "Latvian": "nē|vēl ne|nesūtiet|nesūti|pagaidi(?:et)?|gaidi|atcelt?|beidz|apstājies",
    "Lithuanian": "dar ne|nesiųsk(?:ite)?|palauk(?:ite)?|atšauk(?:ti)?|sustok|stok|atsisakyti",
    "Maltese": "mhux|tibgħat[ux]?x|tibagħtux|stenna|ieqaf",
    "Russian": "нет|не|ещ[её] не|стоп|(?:по)?стой|подожди|погоди|отмена|отмени(?:ть)?|хватит|остановись",
    "Ukrainian": "ні|не|ще не|стоп|стій|(?:за|по)?чекай|скасу(?:й|вати)|зупинись",
    "Hebrew": "לא|(?:עדיין|עוד) לא|אל ת\\w+|ת?עצור|ת?עצרי|ת?חכה|ת?חכי|רגע|שניי?ה|ת?בטלי?|ביטול|תפסיקי?|סטופ|עזוב|עזבי",
}
# These are a no only when nothing follows, or another word for no: "Ne, počkej". "Ne" is one in Czech, but in Finnish it means "they", and "nu" is
# "now" in Swedish, "ei" is "hey" in Portuguese, "le" is "the" in French, "para" is "for" in Spanish, "pare" is "it seems" in Italian and "די" is also "quite".
NO_ALONE = "ne|ei|nu|le|para|pare|די"
REFUSAL = re.compile(rf"(?:(?:{NO_ALONE}) )*(?:{'|'.join(NO.values())})\b")
CLOSE = {"go to sleep", "stop listening", "close softfall", "goodbye softfall", "that's all", "that is all"}
CLEAR = re.compile(r"(?:clear|remove|hide|erase|wipe)(?: away)? (?:the |all |your |my |those |these |that |all the )*(?:drawings?|marks?|notes?|circles?|arrows?|annotations?|box(?:es)?)(?: (?:on|from|off) (?:the |my )?screen)?")
UNMUTE = {"unmute", "unmute yourself", "listen again", "unmute the microphone", "unmute the mic"}
HELP = {"help", "help me", "what can you do", "what can you do for me", "what can i say", "what can i ask", "what can i ask you", "show me what you can do", "how do you work"}
MUTE = {"mute yourself", "mute the microphone", "mute the mic", "mute your microphone", "mute the orb", "mute softfall"}
# Names of buttons in the other languages that the speech models know: what closes, what quits, what loses work or money, what sends.
# A word that also means "end" or "output" counts only as the whole name.
ABROAD = {
    "German": ("schließen|schliessen", "beenden", "löschen|entfernen|verwerfen|überschreiben|nicht (?:speichern|sichern)|in den papierkorb|papierkorb (?:ent)?leeren|kaufen|bezahlen|jetzt zahlen|bestellen", "senden|absenden|veröffentlichen"),
    "French": ("fermer", "quitter", "supprimer|éliminer|effacer|écraser|retirer|ne pas enregistrer|(?:à|vers|dans) la corbeille|vider la corbeille|acheter|payer|^commander$|passer (?:la |ma )?commande", "envoyer|publier|soumettre"),
    "Spanish": ("cerrar", "salir", "eliminar|suprimir|borrar|quitar|sobrescribir|descartar|no guardar|a la papelera|vaciar (?:la )?papelera|comprar|pagar|(?:hacer|realizar) (?:el )?pedido", "enviar|publicar"),
    "Portuguese": ("fechar", "sair|encerrar", "eliminar|excluir|apagar|remover|sobrescrever|descartar|ignorar (?:as )?alterações|não (?:salvar|guardar)|(?:para|esvaziar) (?:a |o )?(?:lixeira|lixo)|comprar|pagar|finalizar compra", "enviar|publicar|submeter"),
    "Italian": ("chiudi|chiudere", "esci", "elimina|cancella|rimuovi|sovrascrivi|scarta|non salvare|nel cestino|cestina|svuota (?:il )?cestino|acquista|compra|paga", "invia|pubblica"),
    "Dutch": ("sluiten|sluit", "afsluiten", "verwijderen|verwijder|wis|overschrijven|niet (?:opslaan|bewaren)|bewaar niet|maak wijzigingen ongedaan|(?:naar|in) (?:de )?prullen(?:bak|mand)|leeg (?:de )?prullen(?:bak|mand)|prullen(?:bak|mand) le(?:gen|digen)|kopen|koop|betalen|bestellen|afrekenen", "verzend(?:en)?|versturen|verstuur|stuur|publiceren"),
    "Polish": ("zamknij", "zakończ|wyjdź|^(?:wyjście|koniec)$", "usuń|skasuj|wymaż|nie (?:zapisuj|zachowuj)|odrzuć zmiany|do kosza|opróżnij kosz|kup|zapłać|zamów|zamawiam", "wyślij|prześlij|opublikuj"),
    "Swedish": ("stäng(?! av)", "avsluta", "ta bort|radera|spara inte|(?:i|till|töm) papperskorg(?:en)?|köp|betala|beställ", "skicka|publicera"),
    "Danish": ("luk", "afslut|^slut(?: \\w+)?$", "slet|fjern|gem ikke|annuller ændringer|(?:i|til|tøm) papirkurv(?:en)?|køb|betal|bestil", "udgiv|offentliggør|publicer"),
    "Finnish": ("sulje", "lopeta", "poista|älä tallenna|hylkää muutokset|roskakoriin|tyhjennä roskakori|osta|maksa", "lähetä|julkaise"),
    "Estonian": ("sulge|sulgemine", "välju|lõpeta", "kustuta|eemalda|ära salvesta|prügikasti|tühjenda prügikast|osta|maksa|telli", "saada|avalda"),
    "Czech": ("zavřít", "ukončit|^konec$", "smazat|odstranit|odebrat|vymazat|zahodit|neukládat|do koše|(?:vysypat|vyprázdnit) koš|koupit|zaplatit|objednat", "odeslat|poslat|publikovat|zveřejnit"),
    "Slovak": ("zavrieť|zatvoriť", "ukončiť|^koniec$", "odstrániť|vymazať|zmazať|zahodiť|neukladať|do koša|(?:vysypať|vyprázdniť) kôš|kúpiť|zaplatiť|objednať", "odoslať|poslať|publikovať|zverejniť"),
    "Slovenian": ("zapri", "^izhod$|končaj", "izbriši(?:te)?|zbriši(?:te)?|odstrani(?:te)?|zavrzi|ne shrani|v (?:koš|smeti)|izprazni koš|kupi|plačaj|naroči", "pošlji|objavi"),
    "Croatian": ("zatvori", "izađi|^izlaz$|napusti", "izbriši|obriši|ukloni|odbaci promjene|nemoj spremiti|ne spremaj|u smeće|isprazni smeće|kupi|kupite|plati|naruči", "pošalji|šalji|objavi"),
    "Bulgarian": ("затвори|затваряне", "^изход$", "изтрий|изтриване|премахни|премахване|без запазване|в (?:кошчето|коша)|изпраз(?:ване на|ни) (?:кошчето|коша)|купи|плати|поръчай", "изпрати|изпращане|публикувай|публикуване"),
    "Romanian": ("[îi]nchide(?:[țţ]i)?", "^ie[șş]ire$|termină", "[șşs]terge(?:[țţ]i)?|elimin(?:ă|a[țţ]i)|suprim(?:ă|a[țţ]i)|nu salva(?:[țţ]i)?|abandona[țţ]i modificările|(?:la|în) (?:co[șş]ul de )?gunoi|mut(?:ă|a[țţ]i) .*în co[șş](?:ul)?|goli[țţ]i co[șş]ul|gole[șş]te co[șş]ul|cumpără|plăte[șş]te|comandă", "trimite|trimite[țţ]i|publică"),
    "Hungarian": ("bezárása?|bezár", "kilépés", "törlése?|eltávolítása?|elvetése?|ne mentse|mentés (?:nélkül|mellőzése)|kukába|lomtárba|(?:kuka|lomtár) ürítése|(?:meg)?vásárlása?|megveszem|megrendelem", "küldés|elküldés|közzététel"),
    "Greek": ("κλε[ίι]σιμο", "^[έε]ξοδος$|τερματισμ[όο]ς", "διαγραφ[ήη]|κατ[άα]ργηση|αφα[ίι]ρεση|σβ[ήη]σιμο|απ[όο]ρριψη αλλαγ[ώω]ν|χωρ[ίι]ς αποθ[ήη]κευση|μην? (?:γ[ίι]νει αποθ[ήη]κευση|αποθηκευτε[ίι])|στον κ[άα]δο|στα απορρ[ίι]μ?ματα|αγορ[άα]|πληρωμ[ήη]|παραγγελ[ίι]α", "αποστολ[ήη]|υποβολ[ήη]|δημοσ[ίι]ευση"),
    "Latvian": ("aizvērt", "iziet", "dzēst|noņemt|izņemt|nesaglabāt|(?:uz|iztukšot) atkritni|pirkt|maksāt|pasūtīt", "sūtīt|nosūtīt|publicēt"),
    "Lithuanian": ("uždaryti|užverti", "išeiti", "ištrinti|šalinti|pašalinti|neįrašyti|neišsaugoti|į šiukšli(?:adėžę|nę)|pirkti|mokėti|sumokėti|užsakyti", "siųsti|išsiųsti|skelbti|paskelbti"),
    "Maltese": ("agħlaq", "oħroġ", "ħassar|neħħi|ixtri|ħallas", "ibgħat|ippubblika"),
    "Russian": ("закрыть", "выйти|^выход$|завершить", "удалить|стереть|отменить изменения|не сохранять|(?:переместить|перенести|отправить) .*в корзину|очистить корзину|купить|оплатить|заказать|оформить заказ", "отправить|опубликовать"),
    "Ukrainian": ("закрити", "вийти|^вихід$|завершити", "видалити|вилучити|стерти|відхилити зміни|не зберігати|(?:перемістити|перенести|пересунути) .*(?:кошика?|смітника?)|очистити (?:кошик|смітник)|купити|сплатити|оплатити|замовити", "надіслати|відправити|опублікувати"),
    "Hebrew": ("סגור|סגירה|סגירת", "צא|יציאה|סיום [\"״]\\w+|סיום בכל זאת", "מחק|מחיקה|מחיקת|הסר|הסרה|הסרת|ביטול השינויים|אל תשמור|לא לשמור|ללא שמירה|לאשפה|לפח|לסל המי?חזור|(?:ריקון|פינוי) ה?אשפה|קנה|קנייה|קניה|רכוש|רכישה|שלם|לתשלום|בצע הזמנה", "שלח|שליחה|שליחת|פרסם"),
}
SHUT, QUIT, LOST, SENT = ("|".join(column) for column in zip(*ABROAD.values()))
# Restart, log out and uninstall as macOS and GNOME write them, then shut down, which counts only as the whole name: it also turns off a setting.
POWER = {
    "German": ("neu ?start(?:en)?|abmelden|herunterfahren|deinstallieren", "ausschalten"),
    "French": ("redémarrer|se déconnecter|désinstaller", "éteindre"),
    "Spanish": ("reiniciar|desinstalar", "apagar"),
    "Portuguese": ("reiniciar|(?:finalizar|terminar) (?:a )?sessão|desinstalar", "desligar"),
    "Italian": ("riavvia|termina (?:la )?sessione|esegui il logout|disinstalla", "spegni|arresta|disconnetti"),
    "Dutch": ("herstart(?:en)?|log uit", "zet uit"),
    "Polish": ("uruchom ponownie|wyloguj", "wyłącz"),
    "Swedish": ("starta om|logga ut", "stäng av"),
    "Danish": ("start igen|genstart|log ud", "luk ned"),
    "Finnish": ("käynnistä uudelleen|kirjaudu ulos", "sammuta"),
    "Czech": ("restartovat|odhlásit", "vypnout"),
    "Slovak": ("reštartovať|odhlásiť", "vypnúť"),
    "Slovenian": ("znova zaženi|ponoven zagon|odjava", "zaustavi"),
    "Croatian": ("ponovno uključi|ponovno pokreni|odjava", "isključi"),
    "Romanian": ("reporni[țţ]i|logout", "opri[țţ]i computerul"),
    "Hungarian": ("újraindítás|kijelentkezés", "kikapcsolás"),
    "Greek": ("επανεκκ[ίι]νηση", "τερματισμ[όο]ς"),
    "Russian": ("перезагрузить|перезапустить", "выключить|выключение"),
    "Ukrainian": ("перезапустити", "вимкнути"),
    "Hebrew": ("הפעלה מחדש|התנתקות|ניתוק", "כיבוי|לכבות"),
}
AGAIN, OFF = ("|".join(column) for column in zip(*POWER.values()))
TRASH = (
    "papierkorb|corbeille|papelera|lixeira|lixo|cestino|prullen(?:bak|mand)|kosz|papperskorg(?:en)?|papirkurv(?:en)?|roskakori|prügikast|koš|kôš|smeće|кошче|co[șş](?:ul)?(?: de gunoi)?|kuka|lomtár|κ[άα]δος|atkritne|šiukšliadėžė|"
    "корзина|кошик|смітник|אשפה|פח|סל המי?חזור"
)
# Leaving full screen loses nothing. Deleting a picture of it does.
LEAVE = re.compile(rf"\b(?:{SHUT}|{QUIT})\b", re.IGNORECASE)
FULL = re.compile(
    r"vollbild|plein écran|pantalla completa|tela cheia|ecrã (?:inteiro|completo)|tutto schermo|schermo intero|schermvullend|volledig scherm|pełno\w*ekran|(?:pełn|cał)\w+ ekran|(?:hel|full)skärm|fuld ?skærm|"
    r"koko näy|täisekraan|celoobrazovk|cel\w+ obrazovk|cel\w* ?zaslon|cjelozaslon|cijel\w+ zaslon|teljes képernyő|πλήρ\w+ οθόνη|ecran complet|tot ecran|pilnekrān|vis\w+ ekran|"
    r"(?:цял|пълен|весь|полн\w+) [еэ]кран|полноэкран|повноекран|מסך מלא",
    re.IGNORECASE,
)
# Work or money may be lost, so these need a yes.
LOSES = re.compile(
    r"\b(?:close|quit|exit(?! full)|force quit|end task|kill|terminate|delete|remove|erase|discard|don['’]t save|empty|uninstall|format (?:disk|drive|volume|partition)|replace all|"
    r"(?:move|send|put)\b.* (?:to|in) (?:the )?(?:trash|(?:recycl(?:e|ing) )?bin|waste ?basket|waste bin)|clear (?:\w+ ){0,3}(?:data|history)|factory (?:data )?reset|overwrite|"
    r"(?:confirm|make|submit|send|complete|authori[sz]e) (?:the |your |my |a )?payment|"
    rf"buy|pay|purchase|order|checkout|check out|transfer|sign out|log out|shut ?down|power off|restart|{SHUT}|{QUIT}|{LOST}|{AGAIN}|^(?:{OFF})(?=\W*$))\b",
    re.IGNORECASE,
)
# Hard to take back, but clear once asked for. These wait a moment, so they can be cancelled.
RISKY = re.compile(rf"\b(?:send|publish|post|submit|unsubscribe|{SENT})\b", re.IGNORECASE)
CLOSE_TAB = re.compile(rf"(?:close|{SHUT})(?: tab)?|tab (?:{SHUT})")
# Short names count only as the whole name: "foot" is a terminal, "Football Manager" is not.
TERMINAL = re.compile(
    r"termin(?:[aáā]l|ator|ology|us)|termite|term\b|console|consola\b|kon[sz]ol|ptyxis|iterm|ghostty|kitty|alacritty|warp|rxvt|yakuake|guake|tilix|tilda|cmux|\bblack ?box\b|"
    r"терм[иі]нал|консоль|τερματικό|κονσόλα|מסוף|pääte|^(?:foot(?: ?client| server)?|st(?:-\w+)?|hyper|tabby|rio|wave)$",
    re.IGNORECASE,
)
# What a Mac calls Messages and Mail in the other languages.
APPS = {
    "German": ("nachrichten", "mail"),
    "French": ("messages", "mail"),
    "Spanish": ("mensajes", "mail"),
    "Portuguese": ("mensagens", "mail"),
    "Italian": ("messaggi", "mail"),
    "Dutch": ("berichten", "mail"),
    "Polish": ("wiadomości", "poczta"),
    "Swedish": ("meddelanden", "mail"),
    "Danish": ("beskeder", "mail"),
    "Finnish": ("viestit", "mail"),
    "Czech": ("zprávy", "mail"),
    "Slovak": ("správy", "mail"),
    "Slovenian": ("sporočila", "pošta"),
    "Croatian": ("poruke", "mail"),
    "Romanian": ("mesaje", "mail"),
    "Hungarian": ("üzenetek", "mail"),
    "Greek": ("μηνύματα", "mail"),
    "Russian": ("сообщения", "почта"),
    "Ukrainian": ("повідомлення", "пошта"),
    "Hebrew": ("הודעות", "דואר"),
}
MESSAGES, POST = ("|".join(column) for column in zip(*APPS.values()))
CHAT = re.compile(
    rf"^(?:{MESSAGES}|{POST})$|messages|messenger|slack|discord|vesktop|telegram|signal|whatsapp|mail|\bteams\b|\belement\b|skype|zulip|wechat|mattermost|viber|threema|kakaotalk|rocket\.?chat|google chat|^line$",
    re.IGNORECASE,
)
# Return is a new line here. With Control or Command it sends.
MAIL = re.compile(rf"^(?:{POST})$|mail|thunderbird|betterbird|outlook|\bevolution\b|\bgeary\b|mimestream", re.IGNORECASE)
ASSISTANT = re.compile(r"chatgpt|claude|codex|gemini|copilot|cursor|antigravity|perplexity|notion|zoom|linear", re.IGNORECASE)
BROWSER = re.compile(r"chrom|firefox|safari|brave|edge|vivaldi|opera|\bzen\b|\barc\b", re.IGNORECASE)
# A recognizer writes "Yeah." for coughs, noise and sometimes for "no", so that word alone is not a yes.
YES = re.compile(r"(?=.*\b(?:yes|it|that|this|ahead|confirm)\b)(?:(?:yes|yeah|yep|confirm|do it|go ahead|(?:close|quit|delete|remove|discard|buy|restart) (?:it|that|this))\b ?)+(?:(?:please|softfall)\b ?)*")
IT = "(?:it|eat|eight|ate|hit|that|this)"
# How the speech models write "close it" and "delete it" when they get them wrong. Only an answer to that question may sound like this.
SOUNDS = {
    answer: re.compile(rf"(?:yes )*(?:(?:{words})(?: |$))+") for answer, words in {
        "close it": rf"(?:close[ds]?|clothes?|clothing) {IT}|closet|closes",
        "delete it": rf"deleted? {IT}|deleted",
        "yes, do it": rf"yes (?:do|to|due|dew) {IT}",
    }.items()
}
# "write Dana as the name, put ... in the message, and send it" fills in a form. Only the planner can do that.
FORM = re.compile(
    r"\bas (?:the|my|a|an) \w|\b(?:in|into|under|on|to) the (?:[\w-]+ ){0,3}(?:field|box|form|cell|column|row|window|page|document)\b|"
    r"[,.;]\s+(?:and |then )*(?:put|fill|set|add)\b.*\b(?:in|into|as|to) (?:the|my)\b|(?:,|\band\b|\bthen\b)\s+(?:send|submit|post) (?:it|that|this|the \w+)[.!]?$",
    re.IGNORECASE,
)
# In "type into the terminal", "type it here" or "type what I said" these are not the words to type.
NOT_WORDS = re.compile(r"\b(?:in|into|inside|on|onto|to|at|out|here|u+h+|u+m+|er+m*)\b|^(?:it|that|this|what|something|the same|again|my|a|an|some)\b", re.IGNORECASE)
# Nobody ends on one of these, so more is coming.
HANGING = re.compile(r"(?:,|\b(?:and|or|but|so|because|that|the|a|an|to|of|in|on|for|with|from|we|i|is|are|not|then|when|if|uh+|um+|like|just|also|which|my|our))[.\s]*$", re.IGNORECASE)
WRITE = re.compile(r"\b(?:type|write|dictate|reply|answer|draft|compose)\b", re.IGNORECASE)
# Says where, but not yet what.
WHERE_ONLY = re.compile(r"(?:type|write|enter|dictate)(?: (?:in|into|inside|on|to|at)(?: (?:the|my|this|that))?(?: \w+){1,2}| (?:here|there|something|it|this|that))?")
PRESS = ("click", "click on", "press", "tap", "tap on", "hit")
# "All", "this" and "here" name no control. A button that only ends in one of them is not meant.
VAGUE = re.compile(r"(?:(?:all|both|every|it|this|that|these|those|them|one|ones|here|there|everything|something|anything|things?)\b ?)+")
# Names that begin with an order of their own: "open the link" is not "Copy link", and "check spam" is not "Report spam".
DOES = re.compile(
    rf"(?:{VERB}|\w+ all|accept|add|approve|archive|attach|block|call|cancel|clear|create|decline|deselect|disable|dismiss|download|duplicate|edit|email|end|exit|export|forward|hide|ignore|import|insert|install|"
    r"join|leave|mark|message|move|mute|new|pin|play|print|reject|rename|replace|reply|report|reset|share|stop|turn off|uncheck|unmark|unmute|unpin|unselect|upload)\b"
)
# "Save it" is "Save changes", but not "Save as", "Save for later" or "Save 20%".
SAVES = re.compile(r"save\b(?!.*\b(?:as|for|to|in|into|on|with|all|copy|\d+)\b)")
# "Enter full screen" and "enter dark mode" switch something. Nobody types that.
MODE = re.compile(r"(?:the )?(?:full ?screen\b.*|picture in picture|.+ (?:mode|view))")
hold_words, ask_words = [], []  # more words that wait or need a yes, from the settings


def bare(text):
    """An order without what people say around it: "okay stop please" is "stop"."""
    return re.sub(r"(?: (?:please|now|softfall))+$", "", re.sub(rf"^{FILLER}", "", norm(text)))


def agrees(text, answer=""):
    """Is this a yes to a question that asked for these words?"""
    if re.match(r"\W*(?:mm+|hm+)\b.*\?", text, re.IGNORECASE):
        return False  # "Hmm, close it?" only reads the question
    said = bare(text)
    return any(YES.fullmatch(x) for x in (norm(text), said)) or answer in SOUNDS and bool(SOUNDS[answer].fullmatch(said))


def refuses(text, over=False):
    """Does it begin like a no? over says that nothing follows, and then a few more words are one."""
    text = text.replace("’", "'")
    said = (norm(text), bare(text))  # "please don't" too
    return any(REFUSAL.match(x) for x in said) or over and any(re.fullmatch(rf"(?:(?:{NO_ALONE})\b ?)+", x) for x in said)


def has(words, name):
    return any(re.search(rf"\b{re.escape(w)}\b", name, re.IGNORECASE) for w in words)


def closes(keys):
    """Does this shortcut close something?"""
    mods, key = set(keys[:-1]), keys[-1].lower()
    return key in ("w", "q") and CMD in mods or key == "q" and "Super_L" in mods or key == "f4" and "Alt_L" in mods


def sends(keys, app):
    """Can this shortcut run a command or send a message?"""
    mods, key = set(keys[:-1]), keys[-1].lower()
    if key == "return":
        return bool(TERMINAL.search(app) or CHAT.search(app) or (MAIL.search(app) or BROWSER.search(app)) and mods - {"Shift_L"})  # many mail and chat pages send with Control+Return
    return key == "d" and {"Super_L", "Shift_L"} <= mods and bool(MAIL.search(app))  # Mail on a Mac


def copies(keys, app):
    """In a terminal on Linux Ctrl+Shift+C is Copy. The oldest ones and those on a Mac take it for Ctrl+C."""
    return "Shift_L" in keys and keys[-1].lower() == "c" and not MAC and not re.search(r"xterm|rxvt", app, re.IGNORECASE)


# These three have no such command on a Mac, so Cmd+A is lost there. Terminal, iTerm2, Ghostty and the others select with it.
NO_SELECT = re.compile(r"kitty|alacritty|wezterm", re.IGNORECASE)
SELECT_ALL = re.compile(
    r"(?=.*\b(?:select|highlight|sélectionn|selecci|selecion|selezion|selecteer|selecteaz|(?:aus)?wähl|markier|marker|välj|zaznacz|valitse|vyb[er]|izberi|označi|odaberi|jelöl|kijelöl|επ[ιί]λ|выдел|выбер|виділ|ת?בחרי?|לבחור|ת?סמ(?:ן|ני)|לסמן))"
    r".*\b(?:all|everything|whole|entire|alles?|tout|todo|tudo|tutto|wszystko|allt|alt|kaikki|všechno|vše|všetko|vse|sve|tot|mindent|όλα|вс[её]|усе|הכו?ל)\b",
    re.IGNORECASE | re.DOTALL,
)


def selects_nothing(keys, app, words):
    """Is this "select all" in a terminal that takes the keys for something else, or for nothing? Whoever names the keys gets them."""
    if tuple(keys) != (CMD, "a") or not TERMINAL.search(app) or re.search(r"\b(?:cmd|command|ctrl|control)[ +-]+a\b", words, re.IGNORECASE):
        return False
    if MAC:
        return bool(NO_SELECT.search(app))
    # On Linux Ctrl+A goes to the start of the line, or is the prefix of tmux or screen. Only Warp selects with it.
    return bool(SELECT_ALL.search(words)) and not re.search(r"warp", app, re.IGNORECASE)


def danger(kind, what, app="", words=""):
    """What an action needs first: "ask" for a yes, "wait" for a moment to cancel, or "" for nothing.

    It looks at what is about to happen, not at how it was asked for, so a misheard word is caught too.
    """
    if kind == "click":
        if has(ask_words, what):
            return "ask"
        # A browser brings a closed tab back.
        if LOSES.search(LEAVE.sub("", what) if FULL.search(what) else what) and not (CLOSE_TAB.fullmatch(norm(what)) and BROWSER.search(app) and "tab" in norm(words).split()):
            return "ask"
        return "wait" if RISKY.search(what) or has(hold_words, what) else ""
    if kind == "key":
        keys = what.split("+")
        if closes(keys):
            tab = keys[-1].lower() == "w" and len(keys) == 2 and BROWSER.search(app) and "tab" in norm(words).split()
            return "" if tab else "ask"
        if TERMINAL.search(app) and "Control_L" in keys and keys[-1].lower() in ("c", "d", "z", "\\", "backslash") and not copies(keys, app):
            return "ask"  # ends what runs there
        if keys[-1] in ("Delete", "BackSpace") and {"Shift_L", "Super_L"} & set(keys) or {"Control_L", "Alt_L"} < set(keys) and keys[-1] in ("Delete", "BackSpace"):
            return "ask"
        return "wait" if sends(keys, app) else ""
    if kind == "drag":
        return "ask" if re.search(rf"\b(?:trash|bin|waste ?basket|delete|remove|{TRASH})\b", what, re.IGNORECASE) else ""
    if kind == "type" and "\n" in what.rstrip() and TERMINAL.search(app):
        return "wait"  # a plain shell runs every line
    return ""


def line_break(app):
    """The keys for a new line inside text. Return alone sends the first half in chats, terminals and many web pages."""
    if TERMINAL.search(app):
        return ("Control_L", "j")  # a new line for the agents that run there, in every terminal
    return ("Shift_L", "Return") if CHAT.search(app) or BROWSER.search(app) or ASSISTANT.search(app) else ("Return",)


KEYS = {
    "enter": "Return", "return": "Return", "escape": "Escape", "tab": "Tab", "space": "space", "backspace": "BackSpace",
    "delete": "Delete", "up": "Up", "down": "Down", "left": "Left", "right": "Right", "home": "Home", "end": "End",
    "page up": "Page_Up", "page down": "Page_Down",
}
MODS = {"control": "Control_L", "ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L", "super": "Super_L", "command": "Super_L", "cmd": "Super_L", "option": "Alt_L"}
ALIAS = {
    "browser": ("safari",) * MAC + ("firefox", "google chrome", "chrome", "chromium", "brave"),
    "chrome": ("google chrome",),
    "settings": ("system settings",),
    "terminal": ("terminal", "ptyxis", "console", "ghostty", "kitty", "alacritty"),
    "files": ("files", "nautilus", "finder"),
    "file manager": ("files", "nautilus", "finder"),
    "notepad": ("text editor", "textedit"),
    "editor": ("text editor", "textedit"),
    "text editor": ("textedit",),
}


@dataclass(frozen=True)
class Act:
    kind: str
    arg: str = ""
    keys: tuple = ()
    amount: float = 1.0


@dataclass
class World:
    apps: dict = field(default_factory=dict)  # spoken name -> desktop id
    controls: list = field(default_factory=list)  # names in the focused window


def core(text):
    """The words without a loose end such as "and then the", which asks for nothing yet."""
    while hangs := HANGING.search(text):
        text = text[: hangs.start()]
    return text


def norm(text):
    return " ".join(re.findall(r"[\w'+]+", text.casefold()))


def plain(name):
    return re.sub(r"^(?:the|my|a|an)\s+", "", norm(name))


def app_for(name, apps, closed):
    name = re.sub(r"\s+(?:app|application|window|program)$", "", plain(name))
    if not name:
        return None
    for option in (name, *ALIAS.get(name, ())):
        if option in apps:
            # "text" must wait while "text editor" is still possible.
            if closed or not any(other.startswith(option + " ") for other in apps):
                return apps[option]
            return None
    if closed:
        hits = {i for other, i in apps.items() if name in other.split() or other.endswith(" " + name) or other.startswith(name + " ")}
        if len(hits) == 1:
            return hits.pop()
    return None


def control_for(name, controls, closed, verb="click"):
    """The control that these words name. verb says what should happen to it."""
    want = plain(name)
    short = re.sub(r"\s+(?:button|link|tab|menu|icon|checkbox|check box|item|option|field)$", "", want)
    names = {}
    for c in controls:
        names.setdefault(norm(c), c)
    for option in (want, short):
        if option and option in names:
            if closed or option != want or not any(o.startswith(option + " ") for o in names):
                return names[option]
            return None
    if closed and f"{verb} {want}" in names:
        return names[f"{verb} {want}"]  # "Select all" can be a button
    if closed and len(short) > 2 and not VAGUE.fullmatch(short):
        other = lambda n: verb not in (*PRESS, "toggle") and not n.startswith(verb) and any(p.match(n) for p in (DOES, LOSES, RISKY))
        hits = [n for n in names if n.startswith(short + " ") or n.endswith(" " + short)]
        # With two of them the planner decides, also when one does something else: "open the call" is hardly "Call Dana" where "Join call" is.
        if len(hits) == 1 and (hits[0].startswith(short + " ") or not other(hits[0])):
            return names[hits[0]]
    return None


def keys_for(text):
    words = norm(text).replace("+", " ").split()
    if words[:1] == ["the"]:
        words = words[1:]
    if words[-1:] == ["key"]:
        words = words[:-1]
    mods = []
    while words and words[0] in MODS:
        mods.append(MODS[words.pop(0)])
    rest = " ".join(words)
    if rest in KEYS:
        return (*mods, KEYS[rest])
    if mods and len(rest) == 1:
        return (*mods, rest)
    return None


def spans(text):
    """Where each clause begins and ends."""
    cuts = [0, *(at for join in JOIN.finditer(text) for at in join.span()), len(text)]
    return [(a, b) for a, b in zip(cuts[::2], cuts[1::2]) if text[a:b].strip()]


def split(text):
    text = text.strip()
    return [text[a:b].strip() for a, b in spans(text)]


def complete(clauses):
    """How many clauses nothing can be added to while somebody still speaks. A verb alone begins none yet: "check" may become "checked"."""
    return len(clauses) - 1 - (len(clauses) > 1 and not norm(HEAD.match(clauses[-1])[2]))


def dangles(text):
    """Does an order begin after dictated words, without saying yet what it is about? "Type hello and click" is not over."""
    clauses = split(text)
    if len(clauses) < 2 or not (before := HEAD.match(clauses[-2])) or norm(before[1]) not in ("type", "write", "enter", "dictate"):
        return False
    return not norm(HEAD.match(clauses[-1])[2]) and Intent().match(clauses[-1], True, World()) is None


class Intent:
    def __init__(self):
        self.reset()

    def reset(self):
        self.done = []  # one entry per clause already handled
        self.said = []  # what each of those clauses said when it was handled
        self.last = {}
        self.stuck = False
        self.held = False  # dictation was heard, and waits for what follows it

    def feed(self, text, final, world, rests=False):
        """Return (actions, rest). rest is for the planner, and only when final. rests: the voice sounds as if this was all."""
        whole = norm(text)
        # "Stop" may be the beginning of "stop the timer", so it counts once the sentence is over.
        for act, said in ((Act("stop"), whole in STOP or bare(text) in STOP), (Act("close"), whole in CLOSE), (Act("clear"), CLEAR.fullmatch(re.sub(rf"^{FILLER}", "", whole))), (Act("help"), bare(text) in HELP or whole in HELP), (Act("mute", "on"), whole in MUTE), (Act("mute", "off"), whole in UNMUTE)):
            if said:
                self.reset()
                return [act] if final else [], ""
        clauses = split(text)
        out = []
        for i, clause in enumerate(clauses):
            closed = final or i < len(clauses) - 1
            if i < len(self.done):
                out += self.extend(i, clause)
                continue
            # "Open the calculator and work out 3 times 4, then scroll down": the middle is nobody's yet.
            self.stuck = self.stuck or bool(i and self.tail(clauses[i - 1]))
            if self.stuck:
                break
            act = self.match(clause, closed, world)
            if act and act.kind == "type" and i + 1 < len(clauses):
                self.held = True
                if not final and complete(clauses) < i + 2 and not (rests and i + 2 == len(clauses) and self.match(clauses[i + 1], True, world)):
                    break  # "I went home and check" may still be "I went home and checked the mail"
                if self.match(clauses[i + 1], True, world) is None:
                    act = None  # "I will go home and check the mail" may be dictated to its end, so a reader gets all of it
            if act is None:
                self.stuck = closed
                break
            # Partial text wobbles, so an early action needs the same answer twice.
            if not closed and not rests and self.last.get(i) != act:
                self.last[i] = act
                break
            self.done.append(act)
            self.said.append(clause)
            out.append(act)
            # What follows depends on the window this opens, so later clauses wait for a new look.
            if act.kind in ("open", "click"):
                break
        return out, self.left(text) if final and (self.stuck or len(clauses) == len(self.done)) else ""

    def begins(self, text):
        """Do these words, from another speech model, begin with what is already done?"""
        clauses = split(text)
        return len(clauses) >= len(self.said) and all(norm(c).startswith(norm(s)) for c, s in zip(clauses, self.said))

    def left(self, text):
        """What the utterance asks for beyond the clauses already handled, word for word, because some of it may be dictated."""
        text = text.strip()
        at, n = spans(text), len(self.done)
        if 0 < n <= len(at) and (tail := self.tail(text[slice(*at[n - 1])].strip())):
            return tail + text[at[n - 1][1] :]
        return text[at[n][0] :] if n < len(at) else ""

    def beyond(self, text, world):
        """True once half a sentence is clearly more than a plain command, so the planner can start on it.

        The newest words are often misheard until more follow, and a question about "put the word bad"
        only delays the one about "put the word banana in the", so it takes a few words to begin.
        """
        clauses, n, left = split(text), len(self.done), self.left(text)
        if any(h.startswith(x) for h in HELP for x in (bare(text), norm(text))):
            return False  # "what can you do" is answered here, for nothing
        act = None if self.stuck or n >= len(clauses) else self.match(clauses[n], True, world)
        if act and act.kind == "type" and n + 1 < len(clauses):
            # Dictation waits for what follows it, so that is what counts.
            left, act = " ".join(clauses[n + 1 :]), self.match(clauses[n + 1], True, world)
        return act is None and len(left.split()) >= 7

    def tail(self, clause):
        """ "Open the calculator and work out..." opened early. Return what came after."""
        before = norm(self.said[-1]).split()
        words = clause.split()
        if self.done[-1].kind == "type" or [norm(w) for w in words[: len(before)]] != before:
            return ""
        after = " ".join(words[len(before) :])
        joined = re.match(r"^[,.;\s]*(?:and then|and|then|to)\s+(.+)$", after, re.IGNORECASE | re.DOTALL)
        return joined[1].strip() if joined and len(joined[1].split()) > 1 else ""

    def extend(self, i, clause):
        """Scrolling starts at once. "...to the bottom" may still follow."""
        act = self.done[i]
        if act.kind != "scroll" or act.arg.startswith("to "):
            return []
        end = re.search(r"\b(?:to|all the way|until) .*?(bottom|end|top|start|beginning)\b", clause, re.IGNORECASE)
        if not end:
            return []
        self.said[i] = clause
        self.done[i] = Act("scroll", "to top" if end[1].lower() in ("top", "start", "beginning") else "to bottom")
        return [self.done[i]]

    def match(self, clause, closed, world):
        m = HEAD.match(clause)
        if not m:
            return None
        verb, arg = norm(m[1]), m[2].strip()
        bare = arg.rstrip(" .!?,")
        if verb in ("open", "open up", "launch", "start", "switch to", "switch over to", "focus", "focus on", "bring up"):
            app = app_for(bare, world.apps, closed)
            if app:
                return Act("open", app)
            if verb.startswith("open") and closed:
                name = control_for(bare, world.controls, closed, "open")
                return Act("click", name) if name else None
            return None
        if verb == "scroll":
            way = re.match(r"(?:a (?:bit|little)|slightly|back)?\s*(up|down)\b", bare, re.IGNORECASE)
            end = re.search(r"\b(bottom|end|top|beginning)\b", bare, re.IGNORECASE)
            if end:
                return Act("scroll", "to bottom" if end[1].lower() in ("bottom", "end") else "to top")
            if way:
                little = re.search(r"\b(?:bit|little|slightly)\b", bare, re.IGNORECASE)
                return Act("scroll", way[1].lower(), amount=0.2 if little else 0.5)
            return Act("scroll", "down", amount=0.5) if closed and not bare else None
        if verb in ("press", "hit", "tap", "tap on"):
            keys = keys_for(bare)
            if keys:
                return Act("key", keys=keys)
        if verb in (*PRESS, "select", "choose", "toggle", "check"):
            name = control_for(bare, world.controls, closed, verb)
            return Act("click", name) if name else None
        if verb in ("show me", "point to", "point at", "where is", "where's"):
            name = control_for(bare, world.controls, closed)
            return Act("point", name) if name else None
        if verb in ("type", "write", "enter", "dictate"):
            if not closed or not arg:
                return None
            if re.fullmatch(r"[\"“'].+[\"”'][.]?", arg):
                return Act("type", dictated(arg))
            if verb == "enter" and MODE.fullmatch(norm(bare)):
                name = control_for(bare, world.controls, closed, verb)
                return Act("click", name) if name else None
            # "type hello there" is dictation. "Write ..." says what to write about, "type into the terminal" says where,
            # "enter the meeting" goes somewhere, and a long text has an "uh" in it. That takes the whole sentence and a reader.
            if verb == "write" or verb == "enter" and norm(bare).startswith("the ") or FORM.search(arg) or len(arg.split()) > 10 or NOT_WORDS.search(arg):
                return None
            return Act("type", dictated(arg))
        if verb in ("go to",) and closed and re.fullmatch(r"(?:https?://)?[\w-]+(?:\s?(?:\.| dot )\s?[\w-]+)+(?:/\S*)?", bare):
            return Act("url", re.sub(r"\s?(?:\.| dot )\s?", ".", bare).lower())
        if closed and not re.sub(r"\b(?:it|that|this|the|file|window|document|tab)\b", "", norm(bare)).strip():
            tab = "tab" in norm(bare).split()
            keys = {
                "undo": (CMD, "z"), "redo": (CMD, "Shift_L", "z"), "copy": (CMD, "c"),
                "paste": (CMD, "v"), "cut": (CMD, "x"), "save": (CMD, "s"),
                "go back": (CMD, "bracketleft") if MAC else ("Alt_L", "Left"), "close": (CMD, "w") if tab or MAC else ("Alt_L", "F4"),
                "minimize": ("Super_L", "m" if MAC else "h"), "minimise": ("Super_L", "m" if MAC else "h"),
            }.get(verb)
            if verb == "save":
                name = control_for("save", [c for c in world.controls if norm(c).startswith("save")], True)
                if name and SAVES.match(norm(name)):
                    return Act("click", name)
            if keys:
                return Act("key", keys=keys)
        return None


def dictated(text):
    text = text.strip()
    quoted = re.fullmatch(r"[\"“'](.+)[\"”'][.]?", text)
    if quoted:
        return quoted[1]
    # Recognizers close every utterance with a period. Keep it only for real sentences.
    if text.endswith(".") and len(text.split()) < 6 and "." not in text[:-1]:
        text = text[:-1]
    return text
