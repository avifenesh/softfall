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
import unicodedata
from dataclasses import dataclass, field

# Combining marks across supported scripts (Latin, Hebrew, Arabic, Devanagari, Thai, Japanese).
_MARKS = r"\u0300-\u036f\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962-\u0963\u0e31\u0e34-\u0e3a\u0e47-\u0e4e\u3099-\u309a"
_WB_L = rf"(?<![\w{_MARKS}])"
_WB_R = rf"(?![\w{_MARKS}])"
WORD_SPAN = re.compile(rf"(?:[\w'+][{_MARKS}]*)+")


def norm(text):
    return " ".join(WORD_SPAN.findall(unicodedata.normalize("NFC", text).casefold()))

MAC = sys.platform == "darwin"
CMD = "Super_L" if MAC else "Control_L"  # the key that shortcuts use
FILLER = r"(?:(?:um+|uh+|mm+|hm+|please|okay|ok|so|now|just|hey|hi|softfall|can you|could you|would you|will you|i want you to|i need you to|i'd like you to|let's|go ahead and|and|then|also)\b[\s,.]*)*"
VERB = (
    r"(?:open(?: up)?|launch|start|switch (?:over )?to|focus(?: on)?|bring up|"
    r"scroll|click(?: on)?|press|tap(?: on)?|hit|select|choose|toggle|check|"
    r"type|write|enter|dictate|"
    r"close|quit|minimi[sz]e|undo|redo|copy|paste|cut|save|go to|go back|search for|search|"
    r"show me|point (?:to|at)|where is|where's)"
)
# A quote can still be open in a partial transcript. Apostrophes in contractions belong to the word.
QUOTED = re.compile(r'''"(?:\\.|[^"\\])*(?:"|$)|“[^”]*(?:”|$)|(?<!\w)'(?:[^']|'(?=\w))*(?:'|$)|‘[^’]*(?:’|$)''')
# A new clause starts at a joiner followed by a verb, so commas inside dictated text stay put.
JOIN = re.compile(
    rf"(?:[,.;!?]+\s*|\s+)(?:(?:and then|and|then|after that)\b[\s,]*){FILLER}(?={VERB}\b)|[,.;!?]+\s+{FILLER}(?={VERB}\b)",
    re.IGNORECASE,
)
HEAD = re.compile(rf"^{FILLER}({VERB})\b[\s,]*(.*)$", re.IGNORECASE | re.DOTALL)
# Immediate stop/cancel/abort commands across Softfall's 26 supported languages.
STOP_NOW = {
    # English
    "stop", "stop watching", "cancel", "never mind", "nevermind", "hold on", "stop it", "stop that", "no stop",
    # Hebrew
    "עצור", "תעצור", "עצרי", "תעצרי", "סטופ", "בטל", "תבטל", "בטלי", "תבטלי", "ביטול", "תפסיק", "תפסיקי", "הפסק", "הפסיקי", "עזוב", "עזבי", "לא משנה", "תפסיק לעקוב",
    # Spanish
    "detente", "detenlo", "páralo", "paralo", "alto", "cancela", "cancelar", "cancélalo", "cancelalo", "no importa", "déjalo", "dejalo",
    # French
    "arrête", "arrete", "arrêtez", "arretez", "annule", "annuler", "annulez", "laisse tomber", "tant pis",
    # German
    "stopp", "halt", "abbrechen", "brich ab", "hör auf", "lass es", "lass das", "egal", "schon gut",
    # Portuguese
    "pára", "parar", "deixa pra lá", "esquece",
    # Italian
    "fermati", "ferma", "basta", "annulla", "annullare", "annullalo", "lascia perdere", "non importa",
    # Dutch
    "stoppen", "annuleer", "annuleren", "laat maar", "hou op",
    # Russian
    "стоп", "стой", "отмена", "отмени", "отменить", "хватит", "остановись", "не важно", "забей",
    # Arabic
    "توقف", "قف", "إلغاء", "الغاء", "ألغ", "الغ", "لا يهم", "خلاص", "توقف عن المراقبة",
    # Chinese
    "停止", "停", "停下", "取消", "算了", "别管了", "別管了", "不要了",
    # Japanese
    "止めて", "とめて", "止まれ", "ストップ", "キャンセル", "取り消し", "やめて", "やっぱりいい", "いいや",
    # Korean
    "멈춰", "정지", "중지", "그만", "취소", "됐어", "신경 쓰지 마",
    # Polish
    "stój", "zatrzymaj", "przestań", "anuluj", "nieważne", "daj spokój",
    # Turkish
    "dur", "durdur", "iptal", "iptal et", "vazgeç", "boşver", "boş ver",
    # Ukrainian
    "стій", "скасуй", "скасувати", "зупинись", "годі", "не важливо",
    # Hindi
    "रुको", "रोको", "बंद करो", "रद्द करो", "कैंसिल", "छोड़ो", "रहने दो",
    # Swedish
    "stoppa", "sluta", "avbryt", "strunt i det", "glöm det",
    # Norwegian
    "slutt", "glem det", "la være",
    # Danish
    "afbryd", "annuller", "annullér", "lad være",
    # Finnish
    "seis", "lopeta", "pysäytä", "peruuta", "peru", "anna olla", "unohda se",
    # Czech
    "stůj", "zastav", "přestaň", "zruš", "zrušit", "nevadí", "nech toho",
    # Greek
    "στοπ", "σταμάτα", "σταμάτησε", "στάσου", "ακύρωση", "ακύρωσε", "άκυρο", "άστο", "δεν πειράζει",
    # Romanian
    "oprește", "opreste", "anulează", "anuleaza", "renunță", "renunta", "lasă", "lasa", "nu contează",
    # Hungarian
    "állj", "megállj", "mégse", "mégsem", "hagyd", "nem számít",
    # Vietnamese
    "dừng", "dừng lại", "ngừng", "hủy", "huỷ", "hủy bỏ", "thôi", "bỏ đi", "không sao đâu",
}
# Words that stop only when the whole utterance is over (not mid-sentence).
STOP_HOLD = {
    "no", "wait", "pause",
    "לא", "חכה", "תחכה", "חכי", "תחכי", "רגע", "שנייה", "שניה", "השהה",
    "espera", "espere", "pausa",
    "non", "attends", "attendez",
    "nein", "warte", "warten", "moment",
    "não", "nao",
    "aspetta", "aspetti",
    "nee", "wacht", "pauze",
    "нет", "подожди", "погоди", "пауза",
    "لا", "انتظر", "لحظة", "توقف مؤقت",
    "不", "等等", "等一下", "暂停", "暫停",
    "いいえ", "待って", "ちょっと待って", "一時停止",
    "아니", "아니요", "잠깐", "기다려", "일시 정지",
    "nie", "czekaj", "poczekaj", "pauza",
    "hayır", "bekle", "duraklat",
    "ні", "зачекай", "чекай",
    "नहीं", "इंतज़ार करो", "पॉज़",
    "nej", "vänta",
    "nei", "vent",
    "ei", "odota", "tauko",
    "ne", "počkej", "počkejte",
    "όχι", "περίμενε", "παύση",
    "nu", "așteaptă", "asteapta", "pauză",
    "nem", "várj", "szünet",
    "không", "đợi", "đợi chút", "chờ chút", "tạm dừng",
}
STOP_NOW = {norm(s) for s in STOP_NOW}
STOP_HOLD = {norm(s) for s in STOP_HOLD}
STOP = STOP_NOW | STOP_HOLD
NOW = set(STOP_NOW)  # these end what is under way even before the sentence is over
# What ends a countdown when a sentence begins with it, in the languages that the speech models know: no, stop, wait, cancel and "don't send it".
NO = {
    "English": "no|nope|nah|not|stop|wait|cancel|don't|do not|hold (?:on|it|off)|hang on|never ?mind|(?:oh|actually) no",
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
    "Romanian": "încă nu|nu (?:(?:l|o|le|mai) )?(?:trimite(?:[țţ]i)?|încă|acum)|opre[șş]te|anulează|a[șş]teaptă|renun[țţ]ă",
    "Hungarian": "nem|(?:meg)?állj|várj|mégsem?|még ne|ne (?:küldd|küldje|még|most)",
    "Greek": "όχι|μην?|στοπ|σταμάτα|σταμάτησε|στάσου|περίμενε|ακύρω(?:ση|σε)|άκυρο",
    "Latvian": "nē|vēl ne|nesūtiet|nesūti|pagaidi(?:et)?|gaidi|atcelt?|beidz|apstājies",
    "Lithuanian": "dar ne|nesiųsk(?:ite)?|palauk(?:ite)?|atšauk(?:ti)?|sustok|stok|atsisakyti",
    "Maltese": "mhux|tibgħat[ux]?x|tibagħtux|stenna|ieqaf",
    "Russian": "нет|не|ещ[её] не|стоп|(?:по)?стой|подожди|погоди|отмена|отмени(?:ть)?|хватит|остановись",
    "Ukrainian": "ні|не|ще не|стоп|стій|(?:за|по)?чекай|скасу(?:й|вати)|зупинись",
    "Hebrew": "לא|(?:עדיין|עוד) לא|אל ת\\w+|ת?עצור|ת?עצרי|ת?חכה|ת?חכי|רגע|שניי?ה|ת?בטלי?|ביטול|תפסיקי?|סטופ|עזוב|עזבי",
}
# Additional languages beyond NO's fixed table (keeps NO.keys() backward-compatible).
EXTRA_NO = {
    "Arabic": "لا|كلا|توقف|قف|انتظر|إلغاء|الغاء|ألغ|لا ترسل",
    "Turkish": "hayır|dur|durdur|iptal(?: et)?|bekle|gönderme|yapma|vazgeç",
    "Hindi": "नहीं|मत(?: भेजो)?|रुको|रोको|रद्द(?: करो)?|कैंसिल",
    "Norwegian": "nei|ikke|send (?:den |det )?ikke|vent|avbryt|stopp|la være",
    "Vietnamese": "không|đừng(?: gửi)?|dừng(?: lại)?|h[uủỷ]y(?: bỏ)?|đợi|chờ",
}
EXTRA_NO_DENSE = {
    "Chinese": "不要|别发|別發|取消|停止|等等|等一下",
    "Japanese": "いいえ|いや|やめて|止めて|とめて|待って|ちょっと待って|キャンセル|送らないで|ダメ|だめ",
    "Korean": "아니(?:요|오)?|멈춰|취소|잠깐|기다려|그만|보내지 마",
}
# These are a no only when nothing follows, or another word for no: "Ne, počkej". "Ne" is one in Czech, but in Finnish it means "they", and "nu" is
# "now" in Swedish, "ei" is "hey" in Portuguese, "le" is "the" in French, "para" is "for" in Spanish, "pare" is "it seems" in Italian, "stai" is "you stay" in Italian, "不" starts positive words like "不错", and "די" is also "quite".
NO_ALONE = "ne|ei|nu|le|para|pare|stai|די|不"
REFUSAL = re.compile(
    rf"(?:(?:{NO_ALONE}) )*(?:{'|'.join((*NO.values(), *EXTRA_NO.values()))}){_WB_R}|(?:{'|'.join(EXTRA_NO_DENSE.values())})"
)
CLOSE = {"go to sleep", "stop listening", "close softfall", "goodbye softfall", "that's all", "that is all"}
CLEAR = re.compile(r"(?:clear|remove|hide|erase|wipe)(?: away)? (?:the |all |your |my |those |these |that |all the )*(?:drawings?|marks?|notes?|circles?|arrows?|annotations?|box(?:es)?)(?: (?:on|from|off) (?:the |my )?screen)?")
UNMUTE = {"unmute", "unmute yourself", "listen again", "unmute the microphone", "unmute the mic"}
HELP = {
    # English
    "help", "help me", "what can you do", "what can you do for me", "what can i say", "what can i ask", "what can i ask you", "show me what you can do", "how do you work",
    # Hebrew
    "עזרה", "עזור לי", "תעזור לי", "תעזרי לי", "מה אתה יכול לעשות", "מה את יכולה לעשות", "מה אפשר להגיד", "מה אפשר לשאול", "תראה לי מה אתה יכול לעשות", "איך אתה עובד",
    # Spanish
    "ayuda", "ayúdame", "ayudame", "qué puedes hacer", "que puedes hacer", "qué puedo decir", "que puedo decir", "muéstrame qué puedes hacer", "cómo funcionas", "como funcionas",
    # French
    "aide", "aide moi", "aidez moi", "que peux tu faire", "qu'est ce que tu peux faire", "que puis je dire", "montre moi ce que tu peux faire", "comment tu fonctionnes",
    # German
    "hilfe", "hilf mir", "was kannst du", "was kannst du tun", "was kann ich sagen", "zeig mir was du kannst", "wie funktionierst du",
    # Portuguese
    "ajuda", "me ajuda", "ajude me", "o que você pode fazer", "o que voce pode fazer", "o que podes fazer", "o que posso dizer", "mostre o que você pode fazer", "como você funciona",
    # Italian
    "aiuto", "aiutami", "cosa puoi fare", "che cosa puoi fare", "cosa posso dire", "mostrami cosa puoi fare", "come funzioni",
    # Dutch
    "hulp", "help mij", "wat kun je doen", "wat kan je doen", "wat kan ik zeggen", "laat zien wat je kunt", "hoe werk je",
    # Russian
    "помощь", "помоги", "помоги мне", "что ты умеешь", "что ты можешь делать", "что я могу сказать", "покажи что ты умеешь", "как ты работаешь",
    # Arabic
    "مساعدة", "ساعدني", "ماذا يمكنك أن تفعل", "ماذا تستطيع أن تفعل", "ماذا يمكنني أن أقول", "كيف تعمل",
    # Chinese
    "帮助", "幫助", "帮帮我", "幫幫我", "你能做什么", "你能做什麼", "你可以做什么", "我可以说什么", "你怎么工作",
    # Japanese
    "ヘルプ", "助けて", "たすけて", "何ができる", "なにができる", "何ができますか", "何を言えばいい", "使い方",
    # Korean
    "도움말", "도움", "도와줘", "뭘 할 수 있어", "무엇을 할 수 있어", "무엇을 할 수 있나요", "뭐라고 말할 수 있어", "어떻게 작동해",
    # Polish
    "pomoc", "pomóż", "pomóż mi", "co potrafisz", "co możesz zrobić", "co mogę powiedzieć", "jak działasz",
    # Turkish
    "yardım", "yardım et", "bana yardım et", "ne yapabilirsin", "neler yapabilirsin", "ne diyebilirim", "nasıl çalışıyorsun",
    # Ukrainian
    "допомога", "допоможи", "допоможи мені", "що ти вмієш", "що ти можеш робити", "що я можу сказати", "як ти працюєш",
    # Hindi
    "मदद", "मदद करो", "मेरी मदद करो", "सहायता", "तुम क्या कर सकते हो", "आप क्या कर सकते हैं", "मैं क्या कह सकता हूँ",
    # Swedish
    "hjälp", "hjälp mig", "vad kan du göra", "vad kan jag säga", "hur fungerar du",
    # Norwegian
    "hjelp", "hjelp meg", "hva kan du gjøre", "hva kan jeg si", "hvordan fungerer du",
    # Danish
    "hjælp", "hjælp mig", "hvad kan du gøre", "hvad kan jeg sige", "hvordan virker du",
    # Finnish
    "apu", "apua", "auta minua", "mitä osaat tehdä", "mitä voit tehdä", "mitä voin sanoa", "miten toimit",
    # Czech
    "nápověda", "pomoz mi", "co umíš", "co můžeš udělat", "co můžu říct", "jak funguješ",
    # Greek
    "βοήθεια", "βοήθησέ με", "τι μπορείς να κάνεις", "τι μπορώ να πω", "πώς λειτουργείς",
    # Romanian
    "ajutor", "ajută mă", "ajuta ma", "ce poți face", "ce poti face", "ce pot spune", "cum funcționezi",
    # Hungarian
    "segítség", "segíts", "segíts nekem", "mit tudsz csinálni", "mit mondhatok", "hogyan működsz",
    # Vietnamese
    "trợ giúp", "giúp tôi", "giúp đỡ", "bạn có thể làm gì", "tôi có thể nói gì", "bạn hoạt động như thế nào",
}
HELP = {norm(s) for s in HELP}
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
# Additional languages beyond ABROAD's fixed table (keeps ABROAD.keys() backward-compatible).
EXTRA_ABROAD = {
    "Arabic": ("إغلاق|اغلاق|أغلق|اغلق", "خروج|إنهاء|انهاء", "حذف|احذف|إزالة|مسح|امسح|عدم الحفظ|إفراغ سلة المهملات|شراء|دفع|ادفع|اطلب", "إرسال|ارسال|نشر"),
    "Turkish": ("kapat", "çık|çıkış", "sil|kaldır|kaydetme|çöp kutusunu boşalt|satın al|öde|sipariş ver", "gönder|yayınla|yayımla"),
    "Hindi": ("बंद कर(?:ें|ो|ना)", "बाहर निकल(?:ें|ो)", "हटा(?:एं|एँ|ओ)|डिलीट(?: कर(?:ें|ो))?|मिटा(?:एं|ओ)|सहेजें नहीं|खरीद(?:ें|ो)|भुगतान(?: करें)?", "भेज(?:ें|ो)|प्रकाशित कर(?:ें|ो)"),
    "Norwegian": ("lukk", "avslutt", "slett|fjern|ikke lagre|tøm papirkurv(?:en)?|kjøp|betal|bestill", "send|publiser"),
    "Vietnamese": ("đóng", "thoát", "xóa|xoá|gỡ bỏ|không lưu|dọn thùng rác|mua|thanh toán|đặt hàng", "gửi|đăng|xuất bản"),
}
EXTRA_ABROAD_DENSE = {
    "Chinese": ("关闭|關閉|关掉", "退出|結束|结束", "删除|刪除|移除|清空回收站|不保存|不儲存|购买|購買|支付|付款|下单|下單", "发送|發送|发布|發布|提交"),
    "Japanese": ("閉じる|閉じて", "終了", "削除|消去|消す|保存しない|ゴミ箱を空に|購入|支払(?:う|い)|注文", "送信|公開|投稿"),
    "Korean": ("닫기|닫아", "종료", "삭제|제거|저장 안 함|휴지통 비우기|구매|결제|주문", "보내기|전송|게시"),
}
EXTRA_SHUT, EXTRA_QUIT, EXTRA_LOST, EXTRA_SENT = ("|".join(column) for column in zip(*EXTRA_ABROAD.values()))
DENSE_SHUT, DENSE_QUIT, DENSE_LOST, DENSE_SENT = ("|".join(column) for column in zip(*EXTRA_ABROAD_DENSE.values()))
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
LEAVE = re.compile(rf"{_WB_L}(?:{SHUT}|{QUIT}|{EXTRA_SHUT}|{EXTRA_QUIT}){_WB_R}|(?:{DENSE_SHUT}|{DENSE_QUIT})", re.IGNORECASE)
FULL = re.compile(
    r"vollbild|plein écran|pantalla completa|tela cheia|ecrã (?:inteiro|completo)|tutto schermo|schermo intero|schermvullend|volledig scherm|pełno\w*ekran|(?:pełn|cał)\w+ ekran|(?:hel|full)skärm|fullskjerm|fuld ?skærm|"
    r"koko näy|täisekraan|celoobrazovk|cel\w+ obrazovk|cel\w* ?zaslon|cjelozaslon|cijel\w+ zaslon|teljes képernyő|πλήρ\w+ οθόνη|ecran complet|tot ecran|pilnekrān|vis\w+ ekran|"
    r"(?:цял|пълен|весь|полн\w+) [еэ]кран|полноэкран|повноекран|מסך מלא|ملء الشاشة|tam ekran|toàn màn hình|全屏|全螢幕|フルスクリーン|全画面|전체 화면",
    re.IGNORECASE,
)
# Work or money may be lost, so these need a yes.
LOSES = re.compile(
    rf"{_WB_L}(?:close|quit|exit(?! full)|force quit|end task|kill|terminate|delete|remove|erase|discard|don['’]t save|empty|uninstall|format (?:disk|drive|volume|partition)|replace all|"
    r"(?:move|send|put)\b.* (?:to|in) (?:the )?(?:trash|(?:recycl(?:e|ing) )?bin|waste ?basket|waste bin)|clear (?:\w+ ){0,3}(?:data|history)|factory (?:data )?reset|overwrite|"
    r"(?:confirm|make|submit|send|complete|authori[sz]e) (?:the |your |my |a )?payment|"
    rf"buy|pay|purchase|order|checkout|check out|transfer|sign out|log out|shut ?down|power off|restart|{SHUT}|{QUIT}|{LOST}|{AGAIN}|{EXTRA_SHUT}|{EXTRA_QUIT}|{EXTRA_LOST}|^(?:{OFF})(?=\W*$)){_WB_R}"
    rf"|(?:{DENSE_SHUT}|{DENSE_QUIT}|{DENSE_LOST})",
    re.IGNORECASE,
)
# Hard to take back, but clear once asked for. These wait a moment, so they can be cancelled.
RISKY = re.compile(
    rf"{_WB_L}(?:send|publish|post|submit|unsubscribe|{SENT}|{EXTRA_SENT}){_WB_R}|(?:{DENSE_SENT})",
    re.IGNORECASE,
)
# Browser "tab" equivalents across all 26 supported languages (plus inflected/definite forms).
TAB_WORDS = (
    r"tabs?|כרטיסיי?ה|הכרטיסיי?ה|טאב|הטאב|לשונית|הלשונית|pestañas?|l['’]?onglets?|reiter|"
    r"abas?|separador(?:es)?|guias?|sched[ae]|tabblad(?:en)?|вкладк[ауи]|таб|"
    r"(?:علامة )?(?:ال)?تبويب|لسان|kart[aęyu]|zakładk[aęi]|sekmey?i?|sekmeler|टैब|"
    r"flik(?:en|ar)?|tabb(?:en)?|faneblad(?:et)?|fan[ea]n?|faner|välileh(?:ti|den|teä)|tabi|"
    r"panel|záložk[au]|καρτέλ(?:α|ας|ες)|fil[ăae]|tabul|lap(?:ot)?|fül(?:et)?|tabot|thẻ|"
    r"kartic[au]|zavihek|vahekaart|cilne|kortelė"
)
TAB_DENSE = r"标签页|标签|標籤頁|標籤|分页|分頁|选项卡|選項卡|タブ|탭"
TAB = re.compile(rf"{_WB_L}(?:{TAB_WORDS}){_WB_R}|(?:{TAB_DENSE})", re.IGNORECASE)
_TAB_ART = r"(?:(?:the|a|an|this|that|el|la|las|los|le|les|l'|der|die|das|den|dem|o|os|as|de|het|את|ה|την|της|του|a|az|un|una|в|на)\s+)?"
_SHUT_ALL = rf"close|{SHUT}|{EXTRA_SHUT}"
CLOSE_TAB = re.compile(
    rf"(?:(?:{_SHUT_ALL})(?:\s+{_TAB_ART}(?:{TAB_WORDS}))?|(?:{_TAB_ART}(?:{TAB_WORDS})\s+(?:{_SHUT_ALL}))|"
    rf"(?:{DENSE_SHUT})(?:\s*(?:{TAB_DENSE}))?|(?:(?:{TAB_DENSE})\s*(?:を|을|를)?\s*(?:{DENSE_SHUT})))",
    re.IGNORECASE,
)


def mentions_tab(text):
    """Whether the spoken words mention a browser tab in any supported language."""
    return bool(TAB.search(norm(text.replace("’", "'"))))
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
# Localized wake words and polite wrappers stripped by bare() and memory prefixes.
_WAKE_LOCAL = r"softfall|סופטפול|סופט פול|софтфолл?|софт фол|سوفت ?فول|σοφτφολ|ソフトフォール|소프트폴|सॉफ्टफॉल"
_POLITE = (
    r"please|now|softfall|בבקשה|por favor|s'il (?:te|vous) pla[îi]t|bitte|per favore|alsjeblieft|alstublieft|"
    r"пожалуйста|من فضلك|لو سمحت|お願いします|ください|제발|proszę|lütfen|будь ласка|कृपया|"
    r"snälla|tack|takk|vær så snill|venligst|kiitos|ole hyvä|prosím|παρακαλώ|te rog|kérlek|làm ơn|"
    r"סופטפול|софтфолл?|سوفت ?فول|ソフトフォール|소프트폴|सॉफ्टफॉल"
)
_YES_MULTI = (
    r"כן|בטח|אשר|מאשרת?|ת?אשרי?|ת?עש[הי] את זה|עשה את זה|קדימה|לך על זה|"
    r"s[íi]|claro|confirmar|confirmo|hazlo|adelante|oui|d'accord|confirme[rz]?|vas y|fais le|"
    r"ja|jawohl|bestätigen?|mach (?:es|das)|tu es|nur zu|"
    r"sim|fa(?:z|ça) isso|pode ir|vai em frente|sì|conferm[ao]|fallo|vai avanti|procedi|"
    r"bevestig(?:en)?|doe (?:het|maar)|ga door|да|подтверждаю|подтвердить|делай|сделай это|давай|"
    r"نعم|أجل|اجل|ايوه|أيوه|أكيد|اكيد|موافق|تأكيد|تاكيد|أكد|افعل ذلك|نفذ|استمر|"
    r"是的?|好的?|对|對|确认|確認|确定|確定|同意|执行|執行|继续|繼續|はい|ええ|確認|承認|やって|実行して|続けて|進めて|네|예|확인|승인|해줘|진행해줘?|실행해줘?|"
    r"tak|potwierdzam|potwierdź|zrób to|śmiało|evet|onayla|onaylıyorum|yap|devam et|"
    r"так|підтверджую|підтвердити|роби|зроби це|давай|जी हाँ|जी हां|हाँ|हां|पुष्टि करें|करो|कर दो|आगे बढ़ो|"
    r"bekräfta|gör det|kör på|bekreft|gjør det|kjør på|bekræft|gør det|bare gør det|"
    r"kyllä|joo|vahvista|tee se|anna mennä|ano|potvrdit|potvrzuji|udělej to|"
    r"ναι|επιβεβαίωση|επιβεβαιώνω|κάνε το|κάντο|προχώρα|da|confirmă?|fă o|continuă|"
    r"igen|megerősítem|megerősítés|csináld|tedd meg|có|vâng|đúng|đồng ý|xác nhận|làm đi|tiếp tục"
)
_CLOSE_MULTI = (
    r"ת?סגו?רי? את זה|ci[ée]rralo|ferme le|schlie(?:ß|ss) es|fech[ae] isso|chiudilo|sluit het|закрой это|أغلقه|اغلقه|关闭它|關閉它|閉じて|닫아줘|"
    r"zamknij to|kapat|закрий це|बंद करो|stäng den|lukk den|luk den|sulje se|zavři to|κλείσε το|închide l|zárd be|"
    r"đóng đi"
)
_DELETE_MULTI = (
    r"ת?מח?קי? את זה|b[óo]rralo|elim[íi]nalo|supprime le|lösch es|apag(?:a|ue) isso|eliminalo|verwijder het|удали это|احذفه|"
    r"删除它|刪除它|消して|削除して|지워줘|삭제해줘|usuń to|sil|видали це|हटा दो|ta bort den|slett den|slet den|poista se|smaž to|"
    r"διέγραψέ το|șterge l|töröld|x[oó]a đi"
)


def _confirmations(actions="", translated=""):
    # A recognizer writes "yeah" for noise and sometimes for "no". It cannot approve a step alone.
    repeat = rf"|(?:{actions}) (?:it|that|this)" if actions else ""
    english = rf"(?=.*\b(?:yes|it|that|this|ahead|confirm)\b)(?:(?:yes|yeah|yep|confirm|do it|go ahead{repeat})\b ?)+(?:(?:please|softfall)\b ?)*"
    other = f"{_YES_MULTI}|{translated}" if translated else _YES_MULTI
    return re.compile(rf"(?:{english})|(?:(?:{other})(?: ?(?:{other}))*(?: ?(?:{_POLITE}))*)", re.IGNORECASE)


# An explicit verb must agree with the question, in every language.
YES = _confirmations("close|quit|delete|remove|discard|buy|restart", f"{_CLOSE_MULTI}|{_DELETE_MULTI}")
_CONFIRM = {
    "close it": _confirmations("close", _CLOSE_MULTI),
    "quit": _confirmations("close|quit", _CLOSE_MULTI),
    "delete it": _confirmations("delete|remove", _DELETE_MULTI),
    "yes, do it": _confirmations(),
}
# Strict assistant-directed memory commands across all 26 supported languages.
MEMORY_PREFIX = (
    r"^\s*(?:(?:hey|hi|ok|okay|please|um+|uh+|אוקיי|היי|בבקשה|bitte|hallo|salut|s'il (?:te|vous) pla[îi]t|hola|por favor|olá|ciao|per favore|hoi|alsjeblieft|"
    r"привет|пожалуйста|привіт|будь ласка|مرحبا|من فضلك|لو سمحت|请|請|お願い|제발|proszę|lütfen|कृपया|snälla|vær så snill|venligst|ole hyvä|prosím|παρακαλώ|te rog|kérlek|làm ơn)"
    rf"{_WB_R}[\s,.、，]*)*(?:(?:{_WAKE_LOCAL}){_WB_R}[\s,.、，]*)?"
    r"(?:(?:please|can you|could you|would you|will you|i want you to|i need you to|בבקשה|אפשר|תוכל|תוכלי|bitte|kannst du|s'il (?:te|vous) pla[îi]t|peux[- ]tu|"
    r"por favor|puedes|pode|per favore|puoi|alsjeblieft|kun je|пожалуйста|можешь|будь ласка|من فضلك|请|請|proszę|lütfen|कृपया|prosím|παρακαλώ|te rog|kérlek|làm ơn)"
    rf"{_WB_R}[\s,.、，]*)*"
)
_REMEMBER_HEAD = (
    r"remember(?:\s+that)?|keep in mind(?:\s+that)?|from now on|don['’]t forget(?!\s+to\b)(?:\s+that)?|"
    r"ת?זכור(?:י)?(?:\s+ש)?|זכרי(?:\s+ש)?|לזכור(?:\s+ש)?|מ?עכשיו(?:\s+והלאה)?|אל תשכח(?:י)?(?!\s+ל)(?:\s+ש)?|"
    r"recuerd[ae](?:\s+que)?|ten en cuenta(?:\s+que)?|a partir de ahora|no olvides(?:\s+que)?|"
    r"souviens[- ]toi(?:\s+que)?|rappelle[- ]toi(?:\s+que)?|retiens(?:\s+que)?|désormais|à partir de maintenant|n['’]oublie pas(?!\s+de\b)(?:\s+que)?|"
    r"merke?\s+dir(?:\s+dass)?|merken sie sich|ab jetzt|ab sofort|vergiss nicht(?!\s+zu\b)(?:\s+dass)?|"
    r"lembr[ae](?:-se)?(?:\s+de)?(?:\s+que)?|guard[ae](?:\s+que)?|a partir de agora|não (?:se )?esqueç[ae]|"
    r"ricorda(?:ti)?(?:\s+che)?|tieni a mente(?:\s+che)?|d['’]ora in poi|non dimenticare(?!\s+di\b)(?:\s+che)?|"
    r"onthoud(?:\s+dat)?|vanaf nu|vergeet niet(?:\s+dat)?|"
    r"запомни(?:те)?(?:\s+что)?|имей(?:те)? в виду|с этого момента|не забудь(?:те)?(?:\s+что)?|"
    r"تذكر(?:\s+أن)?|احفظ(?:\s+أن)?|من الآن(?: فصاعدا)?|لا تنس(?:ى)?(?:\s+أن)?|"
    r"zapamiętaj(?:\s+że)?|pamiętaj(?:\s+że)?|od teraz|nie zapomnij(?:\s+że)?|"
    r"hatırla|unutma|aklında tut|bundan sonra|"
    r"запам['’]ятай(?:те)?(?:\s+що)?|відтепер|не забудь(?:те)?(?:\s+що)?|"
    r"याद रख(?:ो|ना|िए)|अब से|भूलना मत|"
    r"kom ihåg(?:\s+att)?|från och med nu|glöm inte(?:\s+att)?|"
    r"husk(?:\s+at)?|fra nå av|ikke glem(?:\s+at)?|"
    r"fra nu af|glem ikke(?:\s+at)?|"
    r"muista(?:\s+että)?|tästä lähtien|älä unohda(?:\s+että)?|"
    r"zapamatuj(?:\s+si)?(?:\s+že)?|pamatuj(?:\s+si)?(?:\s+že)?|od teď|nezapomeň(?:\s+že)?|"
    r"θυμήσου(?:\s+ότι)?|να θυμάσαι(?:\s+ότι)?|από εδώ και πέρα|μην ξεχάσεις(?:\s+ότι)?|"
    r"[țt]ine minte(?:\s+c[ăa])?|re[țt]ine(?:\s+c[ăa])?|aminte[șs]te[- ][țt]i|de acum [îi]nainte|nu uita(?:\s+c[ăa])?|"
    r"jegyezd meg(?:\s+hogy)?|emlékezz(?:\s+rá)?|mostantól|ne felejtsd el(?:\s+hogy)?|"
    r"(?:hãy )?nhớ(?:\s+rằng)?|ghi nhớ|từ giờ|đừng quên(?:\s+rằng)?"
)
_REMEMBER_DENSE = r"记住|記住|以后|以後|从现在起|從現在起|别忘了|別忘了|覚えて(?:おいて|いて|ください)?|記憶して|これからは|忘れないで|기억해(?:줘|둬)?|앞으로|잊지\s*마"
_REMEMBER_SOV_TAIL = rf"(?:覚えて(?:おいて|いて|ください)?|記憶して|忘れないで|기억해(?:줘|둬)?|잊지\s*마|{_WB_L}(?:hatırla|unutma|aklında tut|याद रख(?:ो|ना|िए)|भूलना मत)){_WB_R}[.!?。！？\s]*$"
REMEMBER_CMD = re.compile(
    rf"(?:{MEMORY_PREFIX}(?:(?:{_REMEMBER_HEAD}){_WB_R}|(?:{_REMEMBER_DENSE})))|(?:{_REMEMBER_SOV_TAIL})",
    re.IGNORECASE,
)
_FORGET_HEAD = (
    r"forget|clear\s+(?:all\s+)?(?:your|my)\s+memor(?:y|ies)|"
    r"ת?שכח(?:י)?|שכחי|לשכוח|ת?נקה את הזיכרון|מחק(?:י)? את הזיכרון|"
    r"olvida(?:te)?|olvide|borra\s+(?:toda\s+)?(?:tu|mi)\s+memoria|"
    r"oublie[rz]?|efface\s+(?:toute\s+)?(?:ta|ma)\s+mémoire|"
    r"vergiss|vergessen sie|lösch(?:e)?\s+(?:dein|mein)\s+gedächtnis|lösch(?:e)?\s+(?:alle\s+)?erinnerungen|"
    r"esqueç[ae](?:-se)?|apag(?:a|ue)\s+(?:a\s+)?(?:sua|minha)\s+memória|"
    r"dimentica|cancella\s+(?:la\s+)?(?:tua|mia)\s+memoria|"
    r"vergeet|wis\s+(?:je|mijn)\s+geheugen|"
    r"забудь(?:те)?|очисти(?:те)?\s+память|сотри(?:те)?\s+память|"
    r"انس(?:ى)?|إنس(?:ى)?|امسح الذاكرة|امح الذاكرة|"
    r"zapomnij|wyczyść pamięć|"
    r"unut|hafızayı (?:temizle|sil)|"
    r"очисти(?:те)?\s+пам['’]ять|"
    r"भूल जा(?:ओ|इए)|मेमोरी साफ करो|याददाश्त मिटाओ|"
    r"glöm|rensa minnet|"
    r"glem|tøm minnet|slett minnet|ryd hukommelsen|slet hukommelsen|"
    r"unohda|tyhjennä muisti|"
    r"zapomeň(?:te)?|vymaž paměť|"
    r"ξέχασ[εέ]|ξέχνα|καθάρισε τη μνήμη|διέγραψε τη μνήμη|"
    r"uit[ăa]|[șs]terge memoria|"
    r"felejtsd el|felejts|töröld a memóriát|"
    r"(?:hãy )?quên(?:\s+đi)?|x[oó]a bộ nhớ|x[oó]a trí nhớ"
)
_FORGET_DENSE = r"忘记|忘記|忘掉|清除记忆|清除記憶|清空记忆|清空記憶|忘れて(?:ください)?|記憶を消して|メモリを消して|잊어(?:줘|버려)?|기억\s*(?:지워|삭제해|초기화)"
_FORGET_SOV_TAIL = rf"(?:忘れて(?:ください)?|記憶を消して|メモリを消して|잊어(?:줘|버려)?|기억\s*(?:지워|삭제해|초기화)|{_WB_L}(?:unut|hafızayı (?:temizle|sil)|भूल जा(?:ओ|इए)|मेमोरी साफ करो|याददाश्त मिटाओ)){_WB_R}[.!?。！？\s]*$"
FORGET_CMD = re.compile(
    rf"(?:{MEMORY_PREFIX}(?:(?:{_FORGET_HEAD}){_WB_R}|(?:{_FORGET_DENSE})))|(?:{_FORGET_SOV_TAIL})",
    re.IGNORECASE,
)
_FORGET_ALL_HEAD = (
    r"forget\s+(?:everything|all(?:\s+(?:of\s+)?(?:your|my|the|those)?\s*(?:memories|facts|notes|preferences|lines)?)?)|"
    r"clear\s+(?:all\s+)?(?:your|my)\s+memor(?:y|ies)|"
    r"ת?שכח(?:י)?\s+(?:את\s+)?הכו?ל|ת?נקה את הזיכרון|מחק(?:י)? את הזיכרון|"
    r"olvida(?:te)?\s+todo|borra\s+(?:toda\s+)?(?:tu|mi)\s+memoria|"
    r"oublie[rz]?\s+tout|efface\s+(?:toute\s+)?(?:ta|ma)\s+mémoire|"
    r"vergiss\s+alles|lösch(?:e)?\s+(?:dein|mein)\s+gedächtnis|lösch(?:e)?\s+alle\s+erinnerungen|"
    r"esqueç[ae]\s+tudo|apag(?:a|ue)\s+(?:a\s+)?(?:sua|minha)\s+memória|"
    r"dimentica\s+tutto|cancella\s+(?:la\s+)?(?:tua|mia)\s+memoria|"
    r"vergeet\s+alles|wis\s+(?:je|mijn)\s+geheugen|"
    r"забудь(?:те)?\s+вс[её]|очисти(?:те)?\s+память|сотри(?:те)?\s+память|"
    r"انس(?:ى)?\s+كل شيء|امسح الذاكرة|امح الذاكرة|"
    r"zapomnij\s+wszystko|wyczyść pamięć|"
    r"her şeyi unut|hafızayı (?:temizle|sil)|"
    r"очисти(?:те)?\s+пам['’]ять|"
    r"सब कुछ भूल जा(?:ओ|इए)|मेमोरी साफ करो|याददाश्त मिटाओ|"
    r"glöm\s+allt|rensa minnet|glem\s+alt|tøm minnet|slett minnet|ryd hukommelsen|slet hukommelsen|"
    r"unohda\s+kaikki|tyhjennä muisti|zapomeň(?:te)?\s+vše(?:chno)?|vymaž paměť|"
    r"ξέχασ[εέ]\s+τα\s+(?:όλα|πάντα)|ξέχνα\s+τα\s+(?:όλα|πάντα)|καθάρισε τη μνήμη|"
    r"uit[ăa]\s+tot|[șs]terge memoria|felejts(?:d)?\s+el\s+mindent|töröld a memóriát|"
    r"(?:hãy )?quên\s+(?:hết|tất cả)|x[oó]a bộ nhớ|x[oó]a trí nhớ"
)
_FORGET_ALL_DENSE = r"忘记(?:所有|一切)|忘記(?:所有|一切)|清除记忆|清除記憶|清空记忆|清空記憶|(?:全部|すべて)忘れて|記憶を消して|メモリを消して|(?:다|모두)\s*잊어(?:줘|버려)?|기억\s*(?:지워|삭제해|초기화)"
FORGET_ALL = re.compile(
    rf"(?:{MEMORY_PREFIX}(?:(?:{_FORGET_ALL_HEAD}){_WB_R}|(?:{_FORGET_ALL_DENSE})))",
    re.IGNORECASE,
)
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


_LEAD_LOCAL = re.compile(
    rf"^(?:(?:{_WAKE_LOCAL}|אוקיי|היי|בבקשה|bitte|s'il (?:te|vous) pla[îi]t|por favor|per favore|alsjeblieft|alstublieft|пожалуйста|будь ласка|من فضلك|لو سمحت|请|請|お願い|제발|proszę|lütfen|कृपया|snälla|vær så snill|venligst|ole hyvä|prosím|παρακαλώ|te rog|kérlek|làm ơn) )+"
)
_TRAIL_LOCAL = re.compile(rf"(?: (?:{_POLITE}))+$")


def bare(text):
    """An order without what people say around it: "okay stop please" is "stop"."""
    cleaned = norm(text.replace("’", "'"))
    cleaned = re.sub(rf"^{FILLER}", "", cleaned)
    cleaned = _LEAD_LOCAL.sub("", cleaned)
    cleaned = _TRAIL_LOCAL.sub("", cleaned)
    return cleaned


def close_target(text, app=""):
    """Only a single current target. A named app must match the foreground app."""
    m = re.fullmatch(r"(close|quit)(?: (.*))?", bare(text))
    if not m:
        return ""
    arg = (m[2] or "").removesuffix(" for me")
    foreground = norm(app).replace(" ", "")
    if MAC and re.fullmatch(r"(?:(?:this|that|the) )?(?:(?:active|current) )?app(?:lication)?", arg):
        return "app"
    if m[1] == "quit":
        return "app" if MAC and foreground and arg.replace(" ", "") == foreground else ""
    if not arg or re.fullmatch(r"it|(?:this|that)(?: one)?", arg):
        return "it"
    target = re.fullmatch(r"(?:(?:this|that|the|my) )?(?:(?:active|current) )?(window|tab|file|document)", arg)
    if target:
        return target[1]
    named = re.fullmatch(r"(?:(?:this|the) )?(.+) (window|tab)", arg)
    return named[2] if named and foreground and named[1].replace(" ", "") == foreground else ""


def close_keys(target, app):
    """A known shortcut for this scope, or none when the planner needs to locate a control."""
    if not target:
        return ()
    if target == "app":
        return ("Super_L", "q") if MAC else ()
    if target in ("document", "file") and (not MAC or BROWSER.search(app) or TERMINAL.search(app)):
        return ()
    if MAC and target == "window" and BROWSER.search(app):
        if norm(app) in ("google chrome", "chromium", "firefox", "microsoft edge"):
            return CMD, "Shift_L", "w"
        return ()
    return (CMD, "w") if MAC or target == "tab" else ("Alt_L", "F4")


def agrees(text, answer="", target="", app=""):
    """Is this a yes to a question that asked for these words?"""
    if re.match(r"\W*(?:mm+|hm+)\b.*\?", text, re.IGNORECASE):
        return False  # "Hmm, close it?" only reads the question
    raw = norm(text.replace("’", "'"))
    said = bare(text)
    yes = _CONFIRM.get("quit" if answer == "close it" and target == "app" else answer, YES)
    if answer == "close it" and target:
        repeat = re.sub(r"^(?:yes|yeah|yep|confirm) ", "", said)
        if target != "it" and close_target(repeat, app) == target:
            return True
        if target != "app" and repeat in ("close this one", "close that one"):
            return True
    return any(x and yes.fullmatch(x) for x in (raw, said)) or answer in SOUNDS and bool(SOUNDS[answer].fullmatch(said))


def refuses(text, over=False):
    """Does it begin like a no? over says that nothing follows, and then a few more words are one."""
    text = text.replace("’", "'")
    said = (norm(text), bare(text))  # "please don't" too
    return any(REFUSAL.match(x) for x in said) or over and any(re.fullmatch(rf"(?:(?:{NO_ALONE})\b ?)+", x) for x in said)


def has(words, name):
    return any(re.search(rf"\b{re.escape(w)}\b", name, re.IGNORECASE) for w in words)


_MOD_CANON = {
    "control": "Control_L", "ctrl": "Control_L", "controll": "Control_L", "controlr": "Control_L",
    "ctrll": "Control_L", "ctrlr": "Control_L",
    "shift": "Shift_L", "shiftl": "Shift_L", "shiftr": "Shift_L",
    "alt": "Alt_L", "altl": "Alt_L", "altr": "Alt_L",
    "option": "Alt_L", "optionl": "Alt_L", "optionr": "Alt_L",
    "opt": "Alt_L", "optl": "Alt_L", "optr": "Alt_L",
    "super": "Super_L", "superl": "Super_L", "superr": "Super_L",
    "command": "Super_L", "commandl": "Super_L", "commandr": "Super_L",
    "cmd": "Super_L", "cmdl": "Super_L", "cmdr": "Super_L",
    "meta": "Super_L", "metal": "Super_L", "metar": "Super_L",
    "win": "Super_L", "winl": "Super_L", "winr": "Super_L", "windows": "Super_L",
}
_ENTER_KEYS = frozenset({"return", "enter", "kp_enter", "kpenter", "linefeed", "iso_enter", "isoenter", "numpad_enter", "numpadenter"})
_DELETE_KEYS = frozenset({"delete", "del", "backspace", "back_space"})


def parse_chord(keys):
    """Split a key chord into canonical modifiers and lowercased primary keys regardless of token order."""
    mods, primaries = set(), []
    for raw in keys:
        if not raw:
            continue
        low = str(raw).strip().lower()
        compact = re.sub(r"[ _-]", "", low)
        if compact in _MOD_CANON:
            mods.add(_MOD_CANON[compact])
        else:
            primaries.append(low)
    if not primaries and keys:
        primaries = [str(keys[-1]).strip().lower()]
    return mods, primaries


def is_activate_key(keys):
    """True when the chord contains an Enter or Space key that activates a focused button."""
    _, primaries = parse_chord(keys)
    return any(k in _ENTER_KEYS or k == "space" for k in primaries)


def closes(keys):
    """Does this shortcut close something?"""
    mods, primaries = parse_chord(keys)
    return any(
        key in ("w", "q") and CMD in mods
        or key == "q" and "Super_L" in mods
        or key == "f4" and "Alt_L" in mods
        for key in primaries
    )


def sends(keys, app):
    """Can this shortcut run a command or send a message?"""
    mods, primaries = parse_chord(keys)
    if any(k in _ENTER_KEYS for k in primaries):
        return bool(TERMINAL.search(app) or CHAT.search(app) or (MAIL.search(app) or BROWSER.search(app)) and mods - {"Shift_L"})  # many mail and chat pages send with Control+Return
    if TERMINAL.search(app):
        if any(k in ("m", "j") for k in primaries) and "Control_L" in mods:
            return True  # Ctrl+M (CR) and Ctrl+J (LF) execute commands in POSIX terminals
        if "v" in primaries and ({"Control_L", "Super_L"} & mods):
            return True  # pasting into a terminal can execute multiline clipboard commands
        if "insert" in primaries and "Shift_L" in mods:
            return True  # Shift+Insert pastes X11 selection into terminals
    return "d" in primaries and {"Super_L", "Shift_L"} <= mods and bool(MAIL.search(app))  # Mail on a Mac


def copies(keys, app):
    """In a terminal on Linux Ctrl+Shift+C is Copy. The oldest ones and those on a Mac take it for Ctrl+C."""
    mods, primaries = parse_chord(keys)
    return "Shift_L" in mods and "c" in primaries and not MAC and not re.search(r"xterm|rxvt", app, re.IGNORECASE)


# These three have no such command on a Mac, so Cmd+A is lost there. Terminal, iTerm2, Ghostty and the others select with it.
NO_SELECT = re.compile(r"kitty|alacritty|wezterm", re.IGNORECASE)
SELECT_ALL = re.compile(
    r"(?=.*\b(?:select|highlight|sélectionn|selecci|selecion|selezion|selecteer|selecteaz|(?:aus)?wähl|markier|marker|välj|zaznacz|valitse|vyb[er]|izberi|označi|odaberi|jelöl|kijelöl|επ[ιί]λ|выдел|выбер|виділ|ת?בחרי?|לבחור|ת?סמ(?:ן|ני)|לסמן))"
    r".*\b(?:all|everything|whole|entire|alles?|tout|todo|tudo|tutto|wszystko|allt|alt|kaikki|všechno|vše|všetko|vse|sve|tot|mindent|όλα|вс[её]|усе|הכו?ל)\b",
    re.IGNORECASE | re.DOTALL,
)


def selects_nothing(keys, app, words):
    """Is this "select all" in a terminal that takes the keys for something else, or for nothing? Whoever names the keys gets them."""
    mods, primaries = parse_chord(keys)
    if mods != {CMD} or primaries != ["a"] or not TERMINAL.search(app) or re.search(r"\b(?:cmd|command|ctrl|control)[ +-]+a\b", words, re.IGNORECASE):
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
        if LOSES.search(LEAVE.sub("", what) if FULL.search(what) else what) and not (CLOSE_TAB.fullmatch(norm(what.replace("’", "'"))) and BROWSER.search(app) and mentions_tab(words)):
            return "ask"
        return "wait" if RISKY.search(what) or has(hold_words, what) else ""
    if kind == "key":
        keys = what.split("+")
        mods, primaries = parse_chord(keys)
        if closes(keys):
            tab = primaries == ["w"] and mods == {CMD} and BROWSER.search(app) and mentions_tab(words)
            return "" if tab else "ask"
        if TERMINAL.search(app) and "Control_L" in mods and any(k in ("c", "d", "z", "\\", "backslash") for k in primaries) and not copies(keys, app):
            return "ask"  # ends what runs there
        if any(k in _DELETE_KEYS for k in primaries) and ({"Shift_L", "Super_L"} & mods or {"Control_L", "Alt_L"} <= mods):
            return "ask"
        return "wait" if sends(keys, app) else ""
    if kind == "drag":
        return "ask" if re.search(rf"\b(?:trash|bin|waste ?basket|delete|remove|{TRASH})\b", what, re.IGNORECASE) else ""
    if kind == "type" and ("\n" in what or "\r" in what) and TERMINAL.search(app):
        return "wait"  # a plain shell runs every line
    return ""


def line_break(app):
    """The keys for a new line inside text. Return alone sends the first half in chats, terminals and many web pages."""
    return ("Shift_L", "Return") if TERMINAL.search(app) or CHAT.search(app) or BROWSER.search(app) or ASSISTANT.search(app) else ("Return",)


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
    editable: str = ""  # label of the current text field, never its contents
    app: str = ""
    has_editor: bool = False  # some toolkits expose an editable target without a label
    page_fields: tuple = ()  # normalized labels, never the contents


def names_field(text, fields):
    """A named field can be clear even when the opening verb is not."""
    words = f" {norm(text)} "
    return bool(fields and re.search(r"\b(?:in|into|to|with|as)\b", words)
                and any(f" {field} " in words for field in fields))


def core(text):
    """The words without a loose end such as "and then the", which asks for nothing yet."""
    while hangs := HANGING.search(text):
        text = text[: hangs.start()]
    return text


ARTICLES = frozenset({"the", "a", "an", "my"})
SINGLE_TAIL = re.compile(
    rf"^(?:{VERB}|reload|refresh|quit|exit|back|print|reply|forward|archive|delete|remove|send|submit|post|mute|unmute|pause|resume|play|stop|cancel|clear|reset|share|download|upload|zoom|maximi[sz]e|sync|run|build|test|next|previous|prev)$",
    re.IGNORECASE,
)


def _lcs_len(a, b):
    if not a or not b:
        return 0
    dp = [0] * (len(b) + 1)
    for x in a:
        prev = 0
        for j, y in enumerate(b, 1):
            cur = dp[j]
            dp[j] = prev + 1 if x == y else max(dp[j], dp[j - 1])
            prev = cur
    return dp[-1]


def _prefix_overlap(before, prefix):
    if not before or not prefix:
        return 0.0
    raw = _lcs_len(before, prefix) / max(len(before), len(prefix))
    b_core = [w for w in before if w not in ARTICLES] or before
    p_core = [w for w in prefix if w not in ARTICLES] or prefix
    core_ratio = _lcs_len(b_core, p_core) / max(len(b_core), len(p_core))
    return max(raw, core_ratio)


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
    outside = QUOTED.sub(lambda m: "x" * len(m[0]), text)
    cuts = [0, *(at for join in JOIN.finditer(outside) for at in join.span()), len(text)]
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

    def launches(self, text, world):
        """A known app can be opened before reading any controls."""
        if self.done or self.stuck or not world.apps:
            return False
        clauses = split(text)
        first = self.match(clauses[0], True, world) if clauses else None
        return first is not None and first.kind == "open"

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
            # A short selection can still be corrected by the full audio.
            # Even two matching partials must not click a sound-alike label.
            if not final and act and act.kind == "click" and bare(clause).startswith("select "):
                break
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
            # A key can switch apps or close a window. Resolve the next target in the new one.
            if act.kind in ("open", "click", "key", "url"):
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
        if any(x and h.startswith(x) for h in HELP for x in (bare(text), norm(text))):
            return False  # "what can you do" is answered here, for nothing
        act = None if self.stuck or n >= len(clauses) else self.match(clauses[n], True, world)
        if act and act.kind == "type" and n + 1 < len(clauses):
            # Dictation waits for what follows it, so that is what counts.
            left, act = " ".join(clauses[n + 1 :]), self.match(clauses[n + 1], True, world)
        # An answer must wait for the whole question. Asking halfway sends
        # the screen twice and queues the real question behind a "wait".
        if re.match(r"^(?:what|where|when|which|who|why|how)\b", bare(left)):
            return False
        # A partial form command can still change both the destination and what to do
        # with the edit. Let the final words select the field before sending the view.
        if names_field(left, world.page_fields):
            return False
        if (world.editable or world.has_editor) and re.search(
                r"\b(?:put|type|write|insert|enter|fill|replace)\b.*\b(?:in|into|as|on)\b"
                r"|\breplace\b.*\bwith\b|\bset\b.*\bto\b", norm(left)):
            return False
        return act is None and len(left.split()) >= 7

    def tail(self, clause):
        """ "Open the calculator and work out..." opened early. Return what came after."""
        if not self.done or self.done[-1].kind == "type":
            return ""
        before = [m.group().casefold() for m in WORD_SPAN.finditer(self.said[-1])]
        tokens = [(m.group().casefold(), m.start(), m.end()) for m in WORD_SPAN.finditer(clause)]
        if not before or len(tokens) < 2:
            return ""
        best = None
        limit = min(len(tokens) - 1, len(before) + 6)
        for k in range(1, limit + 1):
            after = clause[tokens[k - 1][2] :]
            joined = re.match(r"^[,.;\s]*(?:and then|and|then|to)\s+(.+)$", after, re.IGNORECASE | re.DOTALL)
            if not joined:
                continue
            overlap = _prefix_overlap(before, [t[0] for t in tokens[:k]])
            if overlap >= 0.75 and (best is None or overlap > best[0]):
                best = (overlap, joined[1].strip())
        if not best:
            return ""
        rest = best[1]
        if len(rest.split()) > 1 or SINGLE_TAIL.fullmatch(norm(rest)):
            return rest
        return ""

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
        if verb == "go to" and closed:
            url = re.fullmatch(r"((?:https?://)?[\w-]+(?:\s?(?:\.| dot )\s?[\w-]+)+)([/?#]\S*)?", bare, re.IGNORECASE)
            if url:
                # Only the scheme and host are case insensitive.
                return Act("url", re.sub(r"\s?(?:\.| dot )\s?", ".", url[1].lower()) + (url[2] or ""))
        if closed and verb in ("close", "quit"):
            keys = close_keys(close_target(clause, world.app), world.app)
            return Act("key", keys=keys) if keys else None
        if closed and verb == "save" and world.editable:
            field = norm(world.editable)
            if field and re.sub(r"^(?:my|this|the) ", "", norm(bare)) == field:
                labels = {f"save {field}"}
                if field in {"note", "draft", "document", "file"}:
                    labels.add("save")
                saves = [c for c in world.controls if norm(c) in labels]
                if len(saves) == 1:
                    return Act("click", saves[0])
        if closed and not re.sub(r"\b(?:it|that|this|the|file|window|document|tab)\b", "", norm(bare)).strip():
            keys = {
                "undo": (CMD, "z"), "redo": (CMD, "Shift_L", "z"), "copy": (CMD, "c"),
                "paste": (CMD, "v"), "cut": (CMD, "x"), "save": (CMD, "s"),
                "go back": (CMD, "bracketleft") if MAC else ("Alt_L", "Left"),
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
