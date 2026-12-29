"""Is this meant for Softfall? A small word model answers in well under a millisecond, before any planner sees the words."""

import json
import math
import re
import unicodedata
from pathlib import Path

# How the speech models write the name. In two words most of these mean something, so they count only where a name
# stands: after "hey", before the first comma, or after the last one.
ODD = r"soft (?:full?|fool|fell|fault|fold|ville|4)"
_NAME_LOCAL = r"סופט ?פול|софт ?фолл?|سوفت ?فول|σοφτ ?φολ|ソフトフォール|소프트폴|सॉफ्टफॉल"
NAME = re.compile(
    rf"(?<!\ba )(?<!\bthe )\bsoft ?fall\b|\bsoft(?:full?|fool|fell|fault|fold|vole?|ville|4)\b|"
    rf"(?<=\bhey ){ODD}\b|^{ODD}(?= ?,)|(?<=, ){ODD}(?=\W*$)|{_NAME_LOCAL}",
    re.IGNORECASE,
)
SLURRED = re.compile(r"^(close|mu[td]e)s? off?(?: and| the)? (?:fall|full)\b(?=\W*$)", re.IGNORECASE)  # the s goes under in "close Softfall"
# The training talk holds few requests to compose something, and they are clear from how they begin.
COMPOSE = re.compile(
    r"(?:(?:please|ok|okay|now|and|then|can you|could you)[\s,]+)*(?:(?:write|draft|compose|type|dictate)\s+(?:me\s+|up\s+)?(?:a|an|the|some|another|that|to|in|into)\s+\w|"
    r"(?:answer|reply(?: to)?)\s+(?:him|her|them)\s+(?:that|with)\b)",
    re.IGNORECASE,
)
# Orders to Softfall itself, which the training talk does not hold.
OWN = re.compile(
    r"(?:(?:please|ok|okay|now|and|then|can you|could you)[\s,]+)*(?:mute yourself|mute the mic|what can (?:you do|i (?:say|ask))|"
    r"show me what you can do|clear (?:the|all|your|those|that)|remember that (?:i|my)\b|forget (?:that (?:i|my)|what you)|"
    r"watch (?:this|that|the \w+) (?:and|until|for)|(?:tell|let) me (?:know )?when|draw (?:a|an|the|me|around)|(?:circle|highlight) (?:the|that|this|it))\b",
    re.IGNORECASE,
)
# About the task they were in, but people also ask each other, so by itself it only counts as perhaps.
TASK = re.compile(
    r"(?:(?:so|ok|okay|wait|now|and)[\s,]+)*(?:what were (?:we|you) (?:just )?(?:doing|working on|in the middle of)|where were we|where did (?:we|you|i) (?:stop|leave off|get to))"
    r"(?: again| before| just now)?[\s?.!]*$",
    re.IGNORECASE,
)

# Combining marks preserved inside Unicode words (Latin, Hebrew, Arabic, Devanagari, Thai, Japanese).
_MARKS = r"\u0300-\u036f\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962-\u0963\u0e31\u0e34-\u0e3a\u0e47-\u0e4e\u3099-\u309a"
_DENSE_CHARS = r"\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f\u0e00-\u0e7f"
_SPACED_LETTER = rf"[^\W\d_{_DENSE_CHARS}\uac00-\ud7af]"
_TOKEN = re.compile(
    rf"[{_DENSE_CHARS}]+|[\uac00-\ud7af]+|(?:{_SPACED_LETTER}[{_MARKS}]*)+(?:'(?:{_SPACED_LETTER}[{_MARKS}]*)+)*"
)
_WB_L = rf"(?<![\w{_MARKS}])"
_WB_R = rf"(?![\w{_MARKS}])"

# Optional polite/conversational request openers across languages (stripped before checking imperative start).
_REQ_LEAD = re.compile(
    r"^\s*(?:(?:please|ok|okay|hey|hi|now|and|then|can you|could you|would you|"
    r"אוקיי|בבקשה|אפשר|תוכל|תוכלי|האם אפשר|"
    r"bitte|kannst du|könntest du|würdest du|"
    r"s'il (?:te|vous) pla[îi]t|peux[- ]tu|tu peux|pourrais[- ]tu|pouvez[- ]vous|"
    r"por favor|puedes|podrías|puede|"
    r"pode|poderia|você pode|"
    r"per favore|puoi|potresti|"
    r"alsjeblieft|alstublieft|kun je|zou je|"
    r"пожалуйста|можешь|можете|не мог бы ты|"
    r"будь ласка|можеш|можете|"
    r"من فضلك|لو سمحت|هل يمكنك|ممكن|"
    r"请|請|能不能|可以|"
    r"お願い|すみません|"
    r"제발|"
    r"proszę|czy możesz|możesz|"
    r"lütfen|"
    r"कृपया|क्या आप|"
    r"snälla|kan du|skulle du|"
    r"vær så snill|venligst|kan du|"
    r"ole hyvä|voitko|"
    r"prosím|můžeš|"
    r"παρακαλώ|μπορείς|"
    r"te rog|poți|poti|"
    r"kérlek|tudnál|"
    r"làm ơn|hãy|bạn có thể)"
    rf"(?:{_WB_R})[\s,.،、，¿¡]*)+",
    re.IGNORECASE,
)

# Multilingual assistant-directed self-orders (remember, forget, help, mute, clear).
_OWN_MULTI = re.compile(
    r"^\s*(?:(?:בבקשה|אוקיי|bitte|s'il (?:te|vous) pla[îi]t|por favor|per favore|alsjeblieft|пожалуйста|будь ласка|من فضلك|请|請|お願い|제발|proszę|lütfen|कृपया|prosím|παρακαλώ|te rog|kérlek|làm ơn)[\s,.،、，]*)*"
    r"(?:"
    r"ת?זכור(?:י)?\s+ש|לזכור\s+ש|ת?שכח(?:י)?\s+(?:את|ש|הכו?ל)|מה אתה יכול לעשות|מה אפשר להגיד|עזרה|השתק(?: את המיקרופון)?|נקה את הסימונים|"
    r"merke?\s+dir|vergiss\s+(?:alles|dass)|was kannst du|hilfe|stumm\s*schalten|"
    r"souviens[- ]toi|rappelle[- ]toi|oublie\s+(?:tout|que)|que peux[- ]tu faire|aide[- ]moi|coupe le micro|"
    r"recuerd[ae]\s+que|olvida\s+(?:todo|que)|qué puedes hacer|ayúdame|silencia el micrófono|"
    r"lembr[ae](?:-se)?\s+(?:de\s+)?que|esqueç[ae]\s+(?:tudo|que)|o que você pode fazer|ajuda|"
    r"ricorda(?:ti)?\s+che|dimentica\s+(?:tutto|che)|cosa puoi fare|aiuto|"
    r"onthoud\s+dat|vergeet\s+(?:alles|dat)|wat kun je doen|hulp|"
    r"запомни(?:те)?\s+что|забудь(?:те)?\s+(?:вс[её]|что)|что ты умеешь|помощь|выключи микрофон|"
    r"запам['’]ятай(?:те)?\s+що|забудь(?:те)?\s+(?:все|що)|що ти вмієш|допомога|"
    r"تذكر\s+أن|انس(?:ى)?\s+(?:كل|أن)|ماذا يمكنك أن تفعل|مساعدة|اكتم الميكروفون|"
    r"记住|記住|忘记|忘記|你能做什么|你能做什麼|帮助|幫助|静音|靜音|"
    r"覚えて|忘れて|何ができる|ヘルプ|助けて|ミュート|"
    r"기억해|잊어|뭘 할 수 있어|도움말|도와줘|음소거|"
    r"zapamiętaj|zapomnij|co potrafisz|pomoc|"
    r"hatırla|unut|ne yapabilirsin|yardım|"
    r"याद रख(?:ो|ना|िए)|भूल जा(?:ओ|इए)|मदद|"
    r"kom ihåg|glöm\s+allt|vad kan du göra|hjälp|"
    r"husk\s+at|glem\s+alt|hva kan du gjøre|hvad kan du gøre|hjelp|hjælp|"
    r"muista\s+että|unohda\s+kaikki|mitä osaat tehdä|apua|"
    r"zapamatuj|zapomeň|co umíš|nápověda|"
    r"θυμήσου|ξέχασ[εέ]|ξέχνα|τι μπορείς να κάνεις|βοήθεια|"
    r"[țt]ine minte|uit[ăa]\s+tot|ce po[țt]i face|ajutor|"
    r"jegyezd meg|felejtsd el|mit tudsz csinálni|segítség|"
    r"nhớ\s+rằng|ghi nhớ|quên\s+(?:hết|đi)|bạn có thể làm gì|trợ giúp"
    r")",
    re.IGNORECASE,
)

# Imperative / desktop action verbs across supported languages (spaced scripts, exact imperative forms, not past tense).
_CMD_SPACED = (
    # Hebrew (imperative & future-as-imperative & infinitive after request opener)
    r"פתח|פתחי|תפתח|תפתחי|לפתוח|הפעל|תפעיל|עבור|תעבור|תעברי|לעבור|הצג|תראה|תראי|"
    r"גלול|תגלול|תגללי|לגלול|לחץ|תלחץ|תלחצי|ללחוץ|הקלק|הקלד|תקליד|תקלידי|להקליד|"
    r"כתוב|תכתוב|תכתבי|לכתוב|סגור|תסגור|תסגרי|לסגור|שמור|תשמור|לשמור|"
    r"העתק|תעתיק|הדבק|תדביק|בטל|תבטל|תבטלי|חפש|תחפש|תחפשי|לחפש|מצא|תמצא|למצוא|"
    r"מחק|תמחק|תמחקי|למחוק|שלח|תשלח|תשלחי|לשלוח|ענה|תענה|השתק|תשתיק|"
    r"נקה|תנקה|זכור|תזכור|שכח|תשכח|עזור|תעזור|עזרה|רענן|תרענן|חזור|תחזור|עצור|תעצור|מזער|הגדל|הקטן|"
    # German
    r"öffne|öffnen|starte|starten|wechsle|wechsel|wechseln|zeige|zeig|zeigen|"
    r"scrolle|scrollen|scroll|klicke|klick|klicken|drücke|drück|drücken|tippe|tippen|schreibe|schreib|schreiben|verfasse|"
    r"schließe|schließ|schließen|speichere|speicher|speichern|kopiere|kopieren|einfügen|"
    r"rückgängig|suche|such|suchen|finde|finden|lösche|lösch|löschen|sende|senden|schicke|antworte|antworten|"
    r"stumm|merke|merk|vergiss|hilfe|aktualisiere|aktualisieren|minimiere|maximiere|stopp|abbrechen|mach|"
    # French
    r"ouvre|ouvrir|lance|lancer|passe à|passe au|passe sur|passer|affiche|afficher|montre|montrer|"
    r"fais défiler|défile|défiler|descends|descendre|remonte|remonter|clique|cliquer|appuie|appuyer|"
    r"tape|taper|écris|écrire|rédige|rédiger|ferme|fermer|enregistre|enregistrer|sauvegarde|sauvegarder|"
    r"copie|copier|colle|coller|annule|annuler|cherche|chercher|recherche|rechercher|trouve|trouver|"
    r"supprime|supprimer|efface|effacer|envoie|envoyer|réponds|répondre|coupe|souviens|rappelle|oublie|"
    r"aide|actualise|recharge|recharger|réduis|agrandis|arrête|arrêter|"
    # Spanish
    r"abre|abrir|inicia|iniciar|lanza|lanzar|cambia|cambiar|pasa a|pasa al|muestra|mostrar|enseña|"
    r"desplaza|desplázate|desplazar|baja|sube|haz clic|pulsa|pulsar|presiona|presionar|"
    r"escribe|escribir|redacta|redactar|dicta|cierra|cerrar|guarda|guardar|copia|copiar|pega|pegar|"
    r"deshaz|busca|buscar|encuentra|encontrar|elimina|eliminar|borra|borrar|envía|enviar|responde|responder|"
    r"silencia|recuerda|olvida|ayuda|actualiza|recarga|vuelve|minimiza|maximiza|detente|cancela|"
    # Portuguese
    r"abra|inicie|muda|mude|mostra|mostre|rola|role|desce|sobe|clica|clique|pressiona|pressione|aperta|"
    r"digita|digite|escreva|escreve|fecha|feche|fechar|salva|salve|salvar|copie|cola|cole|"
    r"desfaz|desfaça|busque|procura|procure|apaga|apague|exclui|envie|responda|lembra|lembre|esquece|esqueça|ajuda|atualiza|voltar|"
    # Italian
    r"apri|aprire|avvia|avviare|passa|mostra|scorri|scorrere|clicca|cliccare|premi|premere|"
    r"scrivi|scrivere|digita|chiudi|chiudere|salva|salvare|copia|incolla|annulla|cerca|cercare|trova|"
    r"elimina|cancella|invia|inviare|rispondi|silenzia|ricorda|dimentica|aiuto|aggiorna|indietro|riduci|fermati|"
    # Dutch
    r"open|openen|start|starten|ga naar|schakel|toon|laat zien|scrol|klik|klikken|druk|drukken|"
    r"typ|typen|schrijf|schrijven|sluit|sluiten|bewaar|opslaan|kopieer|kopiëren|plak|plakken|"
    r"ongedaan|zoek|zoeken|vind|verwijder|verwijderen|stuur|verzend|verzenden|antwoord|demp|onthoud|vergeet|hulp|vernieuw|terug|minimaliseer|"
    # Russian
    r"открой|откройте|открыть|запусти|запустите|запустить|переключи|перейди|покажи|покажите|показать|"
    r"прокрути|прокрутить|пролистай|листай|скролль|нажми|нажмите|нажать|кликни|щёлкни|щелкни|"
    r"напечатай|напиши|написать|введи|ввести|закрой|закройте|закрыть|сохрани|сохранить|"
    r"скопируй|скопировать|вставь|вставить|отмени|отменить|найди|найти|поищи|удали|удалить|"
    r"отправь|отправить|ответь|ответить|выключи|запомни|забудь|помоги|помощь|обнови|сверни|разверни|стоп|отмена|"
    # Ukrainian
    r"відкрий|відкрийте|відкрити|запусти|перейди|покажи|прокрути|прогортай|натисни|клікни|"
    r"надрукуй|напиши|введи|закрий|закрити|збережи|скопіюй|встав|скасуй|знайди|пошукай|видали|надішли|відправ|запам['’]ятай|допоможи|допомога|онови|згорни|"
    # Arabic
    r"افتح|إفتح|فتح|شغل|انتقل|اعرض|أظهر|مرر|انزل|اصعد|اضغط|انقر|اكتب|أكتب|"
    r"أغلق|اغلق|إغلاق|اغلاق|احفظ|حفظ|انسخ|الصق|ألصق|تراجع|ابحث|بحث|احذف|حذف|امسح|أرسل|ارسل|إرسال|"
    r"رد|اكتم|تذكر|انس|انسى|ساعدني|مساعدة|حدث|ارجع|صغر|توقف|إلغاء|"
    # Polish
    r"otwórz|uruchom|przełącz|pokaż|przewiń|kliknij|naciśnij|wpisz|napisz|zamknij|zapisz|"
    r"skopiuj|wklej|cofnij|wyszukaj|szukaj|znajdź|usuń|wyślij|odpowiedz|wycisz|zapamiętaj|zapomnij|pomoc|pomóż|odśwież|zminimalizuj|anuluj|"
    # Turkish
    r"aç|açın|başlat|geç|göster|kaydır|tıkla|basın|tuşuna bas|yaz|kapat|kaydet|kopyala|yapıştır|geri al|ara|bul|sil|gönder|yanıtla|sustur|hatırla|unut|yardım|yenile|küçült|dur|iptal|"
    # Hindi
    r"खोलो|खोलिए|खोलें|शुरू करो|दिखाओ|स्क्रॉल|क्लिक|दबाओ|लिखो|टाइप|बंद करो|बंद करें|सेव करो|कॉपी करो|पेस्ट करो|"
    r"अंडू|खोजो|सर्च करो|डिलीट करो|हटाओ|हटाएं|भेजो|भेजें|जवाब दो|म्यूट|याद रखो|भूल जाओ|मदद|रिफ्रेश|रुको|रद्द करो|"
    # Swedish / Norwegian / Danish / Finnish
    r"öppna|åpne|åbn|starta|byt|bytt|skift|visa|vis|skrolla|rulla|klicka|klikk|klik|tryck|trykk|tryk|"
    r"skriv|stäng|lukk|luk|spara|lagre|gem|kopiera|kopier|klistra in|lim inn|sæt ind|ångra|angre|fortryd|"
    r"sök|søk|søg|hitta|finn|find|ta bort|radera|slett|slet|skicka|send|svara|svar|hjälp|hjelp|hjælp|"
    r"avaa|käynnistä|vaihda|näytä|vieritä|klikkaa|paina|kirjoita|sulje|tallenna|kopioi|liitä|kumoa|etsi|hae|poista|lähetä|vastaa|apua|"
    # Czech / Greek / Romanian / Hungarian / Vietnamese
    r"otevři|otevřete|spusť|přepni|ukaž|posuň|klikni|stiskni|napiš|zavři|zavřít|ulož|zkopíruj|vlož|vrátit|hledej|najdi|smaž|odešli|pošli|odpověz|nápověda|"
    r"άνοιξε|ανοίξτε|ξεκίνα|δείξε|κύλισε|κάνε κλικ|πάτα|πάτησε|γράψε|πληκτρολόγησε|κλείσε|κλείσιμο|αποθήκευσε|αντέγραψε|επικόλλησε|αναίρεση|αναζήτησε|βρες|διέγραψε|στείλε|απάντησε|βοήθεια|"
    r"deschide|pornește|pornesti|treci|arată|derulează|deruleaza|apasă|apasa|scrie|tastează|închide|inchide|salvează|copiază|lipește|anulează|caută|găsește|șterge|sterge|trimite|răspunde|ajutor|"
    r"nyisd|indítsd|válts|mutasd|görgess|kattints|nyomd|írd|zárd|bezár|mentsd|másold|illeszd|visszavonás|keress|keresd|töröld|küldd|válaszolj|segítség|"
    r"mở|chạy|chuyển sang|hiển thị|cho xem|cuộn|nhấp|bấm|nhấn|gõ|viết|đóng|lưu|sao chép|dán|hoàn tác|tìm|tìm kiếm|xóa|xoá|gửi|trả lời|tắt tiếng|trợ giúp"
)
# Dense-script (CJK / Korean) imperative verbs (start or SOV tail).
_CMD_DENSE = (
    # Chinese
    r"打开|打開|开启|開啟|启动|啟動|切换到|切換到|显示|顯示|滚动|滾動|往下滑|往上滑|向下滚|向上滚|"
    r"点击|點擊|按一下|输入|輸入|关闭|關閉|关掉|保存|儲存|复制|複製|粘贴|貼上|撤销|撤銷|"
    r"搜索|搜尋|查找|删除|刪除|发送|發送|回复|回覆|静音|靜音|记住|記住|忘记|忘記|帮助|幫助|刷新|返回|最小化|最大化|停止|取消|"
    # Japanese (imperative / te-form / noun-command, NOT past tense 開いた / した)
    r"開いて|開く|起動して|切り替えて|表示して|見せて|スクロール|クリック|押して|入力して|書いて|"
    r"閉じて|閉じる|保存して|保存|コピーして|貼り付けて|ペーストして|元に戻して|検索して|探して|"
    r"削除して|消して|送信して|送って|返信して|ミュート|覚えて|忘れて|助けて|ヘルプ|更新して|戻って|最小化|最大化|止めて|キャンセル|"
    # Korean (imperative / request form, NOT past tense 열었어 / 했어)
    r"열어줘?|열기|실행해줘?|전환해줘?|보여줘|스크롤|클릭해줘?|클릭|눌러줘?|입력해줘?|써줘|작성해줘?|"
    r"닫아줘?|닫기|저장해줘?|저장|복사해줘?|붙여넣어줘?|실행 취소|되돌려줘?|검색해줘?|찾아줘?|"
    r"삭제해줘?|지워줘?|보내줘?|전송해줘?|답장해줘?|음소거|기억해줘?|잊어줘?|도와줘|도움말|새로고침|최소화|멈춰|취소"
)
_CMD_HEAD = re.compile(rf"^(?:(?:{_CMD_SPACED}){_WB_R}|(?:{_CMD_DENSE}))", re.IGNORECASE)
_CMD_ANY = re.compile(rf"{_WB_L}(?:{_CMD_SPACED}){_WB_R}|(?:{_CMD_DENSE})", re.IGNORECASE)
# SOV / infinitive verb at end of utterance (Japanese, Korean, Turkish, Hindi, German infinitive/separable).
_CMD_TAIL = re.compile(
    rf"(?:(?:{_CMD_DENSE})(?:ください|お願いします)?|"
    rf"{_WB_L}(?:öffnen|starten|wechseln|zeigen|scrollen|klicken|drücken|tippen|schreiben|schließen|speichern|kopieren|einfügen|suchen|finden|löschen|senden|antworten|aktualisieren|minimieren|maximieren|abbrechen|zumachen|aufmachen|"
    r"aç|açın|başlat|geç|göster|kaydır|tıkla|basın|tuşuna bas|yaz|kapat|kaydet|kopyala|yapıştır|geri al|ara|bul|sil|gönder|yanıtla|sustur|hatırla|unut|yenile|küçült|"
    rf"खोलो|खोलिए|खोलें|शुरू करो|दिखाओ|स्क्रॉल करो|क्लिक करो|दबाओ|लिखो|टाइप करो|बंद करो|बंद करें|सेव करो|कॉपी करो|पेस्ट करो|खोजो|सर्च करो|डिलीट करो|हटाओ|भेजो|जवाब दो|याद रखो|भूल जाओ|रिफ्रेश करो)){_WB_R}"
    r"[.!?。！？\s]*$",
    re.IGNORECASE,
)

# UI / computer-domain nouns and directional scroll targets across languages.
_UI_SPACED = (
    r"chrome|firefox|safari|edge|brave|slack|discord|zoom|spotify|youtube|gmail|outlook|whatsapp|telegram|notion|github|vscode|vs code|terminal|finder|settings|"
    r"מחשבון|המחשבון|כרטיסיי?ה|הכרטיסיי?ה|טאב|הטאב|חלון|החלון|דפדפן|הדפדפן|כפתור|הכפתור|תפריט|התפריט|קובץ|הקובץ|תיקיי?ה|מסך|המסך|הגדרות|דואר|אימייל|מייל|הודעה|מסוף|קישור|עמוד|דף|מיקרופון|למטה|למעלה|התחלה|סוף|"
    r"rechner|taschenrechner|fenster|browser|tab|tabs|button|knopf|taste|menü|datei|ordner|bildschirm|einstellungen|mail|e-mail|nachricht|konsole|link|seite|mikrofon|unten|oben|anfang|ende|"
    r"calculatrice|fenêtre|navigateur|onglet|onglets|bouton|touche|menu|fichier|dossier|écran|paramètres|réglages|courriel|message|lien|page|micro|en bas|vers le bas|en haut|vers le haut|"
    r"calculadora|ventana|navegador|pestaña|pestañas|botón|tecla|menú|archivo|carpeta|pantalla|ajustes|configuración|correo|mensaje|enlace|página|micrófono|abajo|arriba|"
    r"janela|aba|botão|arquivo|pasta|tela|configurações|mensagem|baixo|cima|"
    r"calcolatrice|finestra|scheda|pulsante|tasto|file|cartella|schermo|impostazioni|posta|messaggio|collegamento|pagina|giù|in su|"
    r"rekenmachine|venster|tabblad|knop|bestand|map|scherm|instellingen|bericht|pagina|beneden|boven|"
    r"калькулятор|окно|окна|браузер|вкладка|вкладку|кнопка|кнопку|меню|файл|папка|папку|экран|настройки|почта|почту|письмо|сообщение|терминал|ссылка|ссылку|страница|страницу|микрофон|вниз|вверх|"
    r"калькулятор|вікно|вкладка|вкладку|кнопка|кнопку|файл|тека|екран|налаштування|пошта|повідомлення|термінал|посилання|сторінка|вниз|вгору|"
    r"الحاسبة|آلة حاسبة|نافذة|النافذة|متصفح|المتصفح|تبويب|التبويب|زر|الزر|قائمة|ملف|مجلد|شاشة|الشاشة|إعدادات|الإعدادات|بريد|رسالة|رابط|صفحة|ميكروفون|للأسفل|لأسفل|للأعلى|لأعلى|"
    r"kalkulator|okno|karta|kartę|przycisk|plik|folder|ekran|ustawienia|poczta|wiadomość|strona|dół|górę|"
    r"hesap makinesi(?:ni)?|pencere(?:yi)?|tarayıcı|sekme(?:yi)?|düğme|buton|dosya|klasör|ekran|ayarlar|posta|mesaj|sayfa|aşağı|yukarı|"
    r"कैलकुलेटर|विंडो|ब्राउज़र|टैब|बटन|फ़ाइल|फ़ोल्डर|स्क्रीन|सेटिंग्स|ईमेल|संदेश|पेज|नीचे|ऊपर|"
    r"kalkylatorn?|kalkulator(?:en)?|lommeregner(?:en)?|fönster|vindu(?:et)?|vindue(?:t)?|flik(?:en)?|fan[ea]n?|knapp(?:en)?|fil(?:en)?|skärm(?:en)?|skjerm(?:en)?|inställningar|innstillinger|indstillinger|ned|ner|upp|opp|opad|"
    r"laskin|ikkuna|välilehti|painike|tiedosto|kansio|näyttö|asetukset|alas|ylös|"
    r"kalkulačk[au]|okno|kart[au]|tlačítko|soubor|složk[au]|obrazovk[au]|nastavení|dolů|nahoru|"
    r"αριθμομηχανή|παράθυρο|καρτέλα|κουμπί|αρχείο|φάκελος|οθόνη|ρυθμίσεις|μήνυμα|σελίδα|κάτω|πάνω|"
    r"calculator(?:ul)?|fereastr[ăa]|fil[ăa]|buton(?:ul)?|fișier|dosar|ecran|setări|mesaj|pagin[ăa]|jos|sus|"
    r"számológép(?:et)?|ablak(?:ot)?|lap(?:ot)?|fül(?:et)?|gomb(?:ot)?|fájl|mappa|képernyő|beállítások|üzenet|oldal|lefelé|felfelé|"
    r"máy tính|cửa sổ|trình duyệt|thẻ|nút|tệp|thư mục|màn hình|cài đặt|tin nhắn|trang|xuống|lên"
)
_UI_DENSE = (
    r"计算器|計算器|窗口|視窗|浏览器|瀏覽器|标签页|标签|標籤頁|標籤|按钮|按鈕|菜单|菜單|文件|檔案|屏幕|螢幕|设置|設定|邮件|郵件|消息|页面|頁面|向下|向上|往下|往上|"
    r"電卓|ウィンドウ|ブラウザ|タブ|ボタン|メニュー|ファイル|フォルダ|画面|設定|メール|メッセージ|ページ|下に|上に|下へ|上へ|"
    r"계산기|창|브라우저|탭|버튼|메뉴|파일|폴더|화면|설정|메일|메시지|페이지|아래로?|위로?"
)
_UI_TARGET = re.compile(rf"{_WB_L}(?:{_UI_SPACED}){_WB_R}|(?:{_UI_DENSE})", re.IGNORECASE)

# Ambient conversational / storytelling / small-talk markers across languages.
_CHATTER_SPACED = (
    # Hebrew
    r"כן אמרתי|אמרתי לו|אמרתי לה|אמרתי להם|הוא אמר|היא אמרה|הם אמרו|שמעתי ש|ראית את|היינו ב|אתמול|שלשום|ביום שני|ביום שלישי|ביום רביעי|ביום חמישי|ביום שישי|בשבת|"
    r"לדעתי|נראה לי|אני חושב|אני חושבת|אני זוכר|אני זוכרת|טוב אז|בכל מקרה|אגב|בקיצור|מה נשמע|מה קורה|מה שלומך|איך היה|הכל טוב|תודה|תודה רבה|שלום|להתראות|סבבה|מעניין|נכון מאוד|קרס|נתקע|"
    # German
    r"ja ich habe|ich habe ihm|ich habe ihr|ich habe gestern|er hat gesagt|sie hat gesagt|gestern|vorgestern|hast du (?:gesehen|gehört)|wir waren|ich war|ich erinnere mich|ich glaube|ich denke|meiner meinung nach|"
    r"übrigens|na ja|eigentlich|wie geht|was machst du|danke|vielen dank|hallo|tschüss|guten morgen|genau|schön|abgestürzt|"
    # French
    r"ouais|je lui ai dit|il m'a dit|elle m'a dit|j'ai ouvert|j'ai dit|j'ai vu|hier|avant[- ]hier|tu as vu|t'as vu|on était|on serait|nous étions|je me souviens|je pense que|je crois que|à mon avis|"
    r"en fait|au fait|du coup|ça va|comment ça|merci|bonjour|salut|bonsoir|au revoir|super|génial|a planté|"
    # Spanish
    r"sí le dije|le dije|me dijo|ayer|anteayer|anoche|viste el|viste la|estuvimos|llegaríamos|abrí|recuerdo aquel|creo que|pienso que|en mi opinión|"
    r"por cierto|bueno pues|la verdad|qué tal|cómo estás|gracias|muchas gracias|hola|adiós|hasta luego|genial|se cerró|"
    # Portuguese
    r"sim eu disse|eu falei|ele disse|ela disse|ontem|você viu|a gente foi|acho que|na minha opinião|aliás|na verdade|tudo bem|obrigado|obrigada|olá|tchau|"
    # Italian
    r"sì gli ho detto|gli ho detto|mi ha detto|ieri|hai visto|siamo stati|penso che|credo che|comunque|in realtà|come stai|grazie|ciao|buongiorno|"
    # Dutch
    r"ja ik zei|ik zei|hij zei|zij zei|gisteren|heb je gezien|ik denk dat|trouwens|eigenlijk|hoe gaat het|bedankt|dank je|hoi|doei|"
    # Russian
    r"да я сказал|я сказал|я сказала|он сказал|она сказала|я открыл|я открыла|я помню|вчера|позавчера|ты видел|ты видела|мы были|мы придем|мы придём|по-моему|я думаю|"
    r"кстати|короче|вообще|как дела|как жизнь|спасибо|привет|пока|хорошо|ладно|круто|завис|"
    # Ukrainian
    r"так я сказав|я сказав|він сказав|вона сказала|я відкрив|я пам['’]ятаю|вчора|ти бачив|ми були|до речі|як справи|я думаю|дякую|привіт|бувай|"
    # Arabic
    r"نعم قلت|قلت له|قلت لها|قال لي|قالت لي|فتحت|أمس|امس|البارحة|هل رأيت|كنا|سنصل|بالمناسبة|أعتقد أن|كيف حالك|شكرا|شكراً|مرحبا|أهلا|أهلاً|مع السلامة|توقفت|"
    # Polish / Turkish / Hindi / Nordic / Czech / Greek / Romanian / Hungarian / Vietnamese
    r"powiedziałem|powiedział|wczoraj|widziałeś|moim zdaniem|dziękuję|cześć|pa|"
    r"dedim|dedi|dün|gördün mü|bence|teşekkürler|merhaba|nasılsın|unuttum|"
    r"मैंने कहा|उसने कहा|कल|क्या तुमने देखा|मुझे लगता है|धन्यवाद|नमस्ते|कैसे हो|भूल गया|"
    r"jag sa|han sa|hon sa|igår|i går|såg du|jag tycker|tack|hej|hejdå|takk|hei|huomenta|kiitos|eilen|minusta|"
    r"řekl jsem|včera|viděl jsi|myslím že|děkuji|ahoj|"
    r"του είπα|είπε|χθες|είδες|νομίζω ότι|ευχαριστώ|γεια|"
    r"i-am spus|a spus|ieri|ai văzut|cred că|mulțumesc|salut|"
    r"mondtam neki|azt mondta|tegnap|láttad|szerintem|köszönöm|szia|"
    r"tôi nói|anh ấy nói|hôm qua|bạn có thấy|tôi nghĩ|cảm ơn|xin chào"
)
_CHATTER_DENSE = (
    # Chinese
    r"昨天|前天|我跟他说|我跟她說|他说|她说|他說|她說|你看了吗|你看了嗎|对了|對了|其实|其實|我觉得|我覺得|怎么样|怎麼樣|挺好的|谢谢|謝謝|你好|再见|再見|"
    # Japanese (past tense & conversational particles)
    r"昨日|きのう|言った|言ってた|見た？|だった|したよ|だよね|そうだね|ちなみに|ところで|元気|と思う|ありがとう|こんにちは|おはよう|さようなら|なるほど|すごい|クラッシュした|開いたら|"
    # Korean
    r"어제|그랬어|말했어|봤어|열었어|잊어버렸어|그런데|사실|어때|잘 지내|생각해|감사합니다|고마워|안녕|안녕하세요"
)
_CHATTER_SPACED_RE = re.compile(rf"{_WB_L}(?:{_CHATTER_SPACED}){_WB_R}", re.IGNORECASE)
_CHATTER_DENSE_RE = re.compile(rf"(?:{_CHATTER_DENSE})")

weights = {}
_en_unigrams = set()


def _load():
    if not weights:
        weights.update(json.loads(Path(__file__).with_name("gate.json").read_text()))
        _en_unigrams.clear()
        _en_unigrams.update(k for k in weights if " " not in k and k != "bias" and not k.startswith("#"))


def named(text):
    """The same words with the name spelled right."""
    return NAME.sub("Softfall", SLURRED.sub(lambda m: ("Close" if m[1][0] in "cC" else "Mute") + " Softfall", text))


def tokenize(text):
    """Unicode word tokenizer preserving apostrophes, combining marks, and splitting dense vs spaced scripts."""
    normed = unicodedata.normalize("NFC", text).replace("’", "'").replace("ʼ", "'").casefold()
    return _TOKEN.findall(normed)


def _char_script(ch):
    code = ord(ch)
    if (0x0041 <= code <= 0x024F) or (0x1E00 <= code <= 0x1EFF):
        return "latin"
    if 0x0590 <= code <= 0x05FF:
        return "hebrew"
    if (0x0600 <= code <= 0x06FF) or (0x0750 <= code <= 0x077F) or (0x08A0 <= code <= 0x08FF) or (0xFB50 <= code <= 0xFDFF) or (0xFE70 <= code <= 0xFEFF):
        return "arabic"
    if (0x0400 <= code <= 0x052F):
        return "cyrillic"
    if (0x0370 <= code <= 0x03FF) or (0x1F00 <= code <= 0x1FFF):
        return "greek"
    if (0x3040 <= code <= 0x30FF) or (0x3400 <= code <= 0x4DBF) or (0x4E00 <= code <= 0x9FFF) or (0xF900 <= code <= 0xFAFF) or (0xFF66 <= code <= 0xFF9F):
        return "cjk"
    if (0xAC00 <= code <= 0xD7AF) or (0x1100 <= code <= 0x11FF) or (0x3130 <= code <= 0x318F):
        return "hangul"
    if 0x0900 <= code <= 0x097F:
        return "devanagari"
    if ch.isalpha():
        return "other"
    return None


def detect_script(text):
    """Detect the dominant writing script: latin, hebrew, arabic, cyrillic, greek, cjk, hangul, devanagari, other, or none."""
    counts = {}
    for ch in text:
        s = _char_script(ch)
        if s:
            counts[s] = counts.get(s, 0) + 1
    if not counts:
        return "none"
    latin = counts.get("latin", 0)
    non_latin = {k: v for k, v in counts.items() if k != "latin"}
    if not non_latin:
        return "latin"
    top_nl = max(non_latin, key=non_latin.get)
    nl_total = sum(non_latin.values())
    if latin == 0:
        return top_nl
    # Mixed script (e.g. "פתח את Chrome" or "Chromeを開いて" vs "type שלום into the box").
    if latin >= nl_total * 2:
        _load()
        latin_words = [w for w in tokenize(text) if w.isascii() and w.replace("'", "").isalpha()]
        if sum(1 for w in latin_words if w in _en_unigrams) >= 2:
            return "latin"
    if nl_total >= 2 or (top_nl in ("cjk", "hangul") and nl_total >= 1):
        return top_nl
    return "latin"


_EN_CMD_HEAD = frozenset({
    "open", "close", "click", "press", "tap", "hit", "scroll", "type", "write", "enter", "dictate",
    "search", "find", "select", "choose", "toggle", "check", "save", "copy", "paste", "cut", "undo", "redo",
    "delete", "remove", "send", "reply", "show", "point", "switch", "focus", "launch", "start", "quit",
    "minimize", "minimise", "maximize", "maximise", "mute", "unmute", "go", "play", "pause", "stop",
    "read", "edit", "rename", "move", "print", "export", "import", "upload", "download", "refresh", "reload",
})


def is_english(text, words=None):
    """Whether the English lexical weights in gate.json apply to this utterance."""
    if detect_script(text) != "latin":
        return False
    _load()
    words = tokenize(text) if words is None else words
    if not words:
        return True
    hits = sum(1 for w in words if w in _en_unigrams)
    ratio = hits / len(words)
    has_diacritics = any(ord(c) > 127 and c.isalpha() for c in text)
    if has_diacritics:
        if ratio >= 0.65 and hits >= 2:
            return True
        if (
            len(words) <= 3
            and hits >= 1
            and ratio >= 0.5
            and words[0].isascii()
            and words[0] in _EN_CMD_HEAD
            and not any(_CMD_ANY.fullmatch(w) for w in words if not w.isascii())
        ):
            return True
        return False
    return ratio >= 0.5 or (hits >= 2 and ratio >= 0.45)


def _world_names(world):
    """Extract normalized app, window, and control names from a World, dict, or iterable."""
    if not world:
        return []
    raw = []
    if isinstance(world, dict):
        apps = world.get("apps") or {}
        raw.extend(apps.keys() if isinstance(apps, dict) else apps)
        raw.extend(world.get("controls") or ())
        raw.extend(world.get("windows") or ())
        for node in world.get("nodes") or ():
            if isinstance(node, dict) and node.get("name"):
                raw.append(node["name"])
            elif isinstance(node, str):
                raw.append(node)
    elif hasattr(world, "apps") or hasattr(world, "controls"):
        apps = getattr(world, "apps", None) or {}
        raw.extend(apps.keys() if isinstance(apps, dict) else apps)
        raw.extend(getattr(world, "controls", None) or ())
        raw.extend(getattr(world, "windows", None) or ())
    elif isinstance(world, (list, tuple, set, frozenset)):
        raw.extend(world)
    names = []
    for item in raw:
        if not isinstance(item, str):
            continue
        cleaned = " ".join(tokenize(item))
        if not cleaned:
            continue
        is_dense = any(_char_script(c) in ("cjk", "hangul", "hebrew", "arabic") for c in cleaned)
        if len(cleaned) >= (2 if is_dense else 3):
            names.append(cleaned)
    return names


def _matches_world(text, words, world):
    names = _world_names(world)
    if not names:
        return False
    joined = " ".join(words)
    compact = unicodedata.normalize("NFC", text).casefold()
    for name in names:
        if any(_char_script(c) in ("cjk", "other") for c in name):
            if name in compact:
                return True
        else:
            if re.search(rf"{_WB_L}{re.escape(name)}{_WB_R}", joined) or re.search(rf"{_WB_L}{re.escape(name)}{_WB_R}", compact):
                return True
    return False


def _effective_units(words):
    units = 0
    for w in words:
        if any(_char_script(c) in ("cjk", "other") for c in w):
            units += max(1, round(len(w) / 2.2))
        else:
            units += 1
    return units


def _non_english_chance(text, words, *, over=None, world=None):
    n = _effective_units(words)
    if n == 0:
        return 0.0
    stripped = unicodedata.normalize("NFC", text).strip()
    after_lead = _REQ_LEAD.sub("", stripped).strip()
    chatter_hits = len({m.group().casefold() for m in _CHATTER_SPACED_RE.finditer(stripped)})
    chatter_hits += len({m.group() for m in _CHATTER_DENSE_RE.finditer(stripped)})

    has_head = bool(_CMD_HEAD.match(after_lead) or _CMD_TAIL.search(stripped))
    has_any = has_head or (chatter_hits == 0 and bool(_CMD_ANY.search(after_lead)))
    has_ui = bool(_UI_TARGET.search(stripped))
    has_world = _matches_world(stripped, words, world)

    z = -0.8
    if n <= 5:
        z += 0.55
    elif n <= 7:
        z += 0.10
    elif n <= 11:
        z -= 0.75 if (has_head or has_world) else 1.20
    else:
        z -= 1.45 if (has_head or has_world) else 1.80

    if has_head:
        z += 1.85
    elif has_any:
        z += 1.35

    if has_ui:
        z += 0.75
    if has_world:
        z += 1.35

    if chatter_hits >= 2:
        z -= 3.40
    elif chatter_hits == 1:
        z -= 2.60

    if over is not None:
        p_over = 1.0 if over is True else 0.0 if over is False else max(0.0, min(1.0, float(over)))
        if p_over >= 0.5 and n <= 7 and chatter_hits == 0:
            z += 0.65 * p_over
        elif p_over < 0.3:
            z -= 0.45

    if stripped.endswith(("?", "؟", "？")) and not (has_any or has_ui or has_world):
        z -= 0.65
    elif stripped.endswith(("!", "！")) and n <= 5 and chatter_hits == 0 and (has_any or has_ui or has_world):
        z += 0.25

    return 1 / (1 + math.exp(-z))


def features(text):
    words = tokenize(text)
    yield from (f"{a} {b}" for a, b in zip(["^", *words], words))
    yield from words
    yield f"#{min(len(words), 30) // 5}"
    # How it begins says most: "open the", "can you", "yeah I told".
    yield "^ " + " ".join(words[:3])


def chance(text, *, over=None, world=None, context=None):
    _load()
    words = tokenize(text)
    if is_english(text, words):
        return 1 / (1 + math.exp(-weights["bias"] - sum(weights.get(f, 0) for f in set(features(text)))))
    return _non_english_chance(text, words, over=over, world=world if world is not None else context)


def clear(text, *, over=None, world=None, context=None):
    """Whether the words alone say that they are a request."""
    stripped = text.strip()
    if NAME.search(text) or COMPOSE.match(stripped) or OWN.match(stripped) or _OWN_MULTI.match(stripped):
        return True
    return chance(text, over=over, world=world, context=context) > 0.9


def certain(text, attention, *, over=None, world=None, context=None):
    """Whether no model needs to confirm that this is a request."""
    return attention != "smart" or clear(text, over=over, world=world, context=context)


def for_me(text, attention, engaged, *, over=None, world=None, context=None):
    """0: other talk, it goes nowhere. 1: perhaps, so wait for the whole sentence. 2: clearly a request.

    engaged: Softfall did something for this person moments ago, so "a bit lower" is likely for it too.
    """
    if attention == "all" or NAME.search(text):
        return 2
    if attention == "name":
        return 2 if engaged else 0
    stripped = text.strip()
    if COMPOSE.match(stripped) or OWN.match(stripped) or _OWN_MULTI.match(stripped):
        return 2
    if TASK.match(stripped):
        return 2 if engaged else 1
    p = chance(text, over=over, world=world, context=context)
    return 2 if p > (0.3 if engaged else 0.5) else 1 if p > 0.15 else 0
