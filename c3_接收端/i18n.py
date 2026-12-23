# -*- coding: utf-8 -*-
"""UI 简短文案。语言列表使用本族语名称，不能翻译成当前语言。"""
ORDER = ('zh', 'en', 'zh-hant', 'ja', 'ko', 'es', 'fr', 'de', 'it', 'pt-br', 'ru')
NAMES = ('简体中文', 'English', '繁體中文', '日本語', '한국어',
         'Español', 'Français', 'Deutsch', 'Italiano', 'Português (Brasil)', 'Русский')
# 注意译文保持短小以适配 240px 小屏；翻译可由本地化人员再校对。
TEXT = {
'zh': ('花色','点数','数字','双张','单张','设置','按键方位','花色指派','屏幕亮度','等待时间','恢复出厂','语言','正位','左手位','右手位','请按按键','冲突重试','确认恢复？','保存花色？','完成','恢复默认','取消','返回'),
'en': ('Suit','Value','Number','Double','Single','Settings','Orientation','Suit keys','Brightness','Delay','Factory reset','Language','Normal','Left hand','Right hand','Press a key','Key used','Reset settings?','Save suits?','Done','Defaults','Cancel','Back'),
'zh-hant': ('花色','點數','數字','雙張','單張','設定','按鍵方向','花色指定','螢幕亮度','等待時間','恢復原廠','語言','正位','左手位','右手位','請按按鍵','按鍵重複','確認重設？','儲存花色？','完成','預設值','取消','返回'),
'ja': ('マーク','数字','番号','ダブル','シングル','設定','向き','マーク設定','明るさ','待ち時間','初期化','言語','標準','左手','右手','キーを押す','重複キー','初期化しますか？','保存しますか？','完了','初期値','取消','戻る'),
'ko': ('무늬','숫자','번호','더블','싱글','설정','방향','무늬 지정','밝기','대기 시간','초기화','언어','기본','왼손','오른손','키를 누르세요','중복 키','초기화할까요?','저장할까요?','완료','기본값','취소','뒤로'),
'es': ('Palo','Valor','Número','Doble','Simple','Ajustes','Orientación','Asignar palos','Brillo','Espera','Restablecer','Idioma','Normal','Mano izq.','Mano der.','Pulse tecla','Tecla usada','¿Restablecer?','¿Guardar?','Listo','Defecto','Cancelar','Volver'),
'fr': ('Couleur','Valeur','Nombre','Double','Simple','Réglages','Orientation','Attrib. couleurs','Luminosité','Délai','Réinitialiser','Langue','Normal','Main gauche','Main droite','Appuyez','Touche prise','Réinitialiser ?','Enregistrer ?','Terminé','Défaut','Annuler','Retour'),
'de': ('Farbe','Wert','Zahl','Doppel','Einzel','Menü','Ausrichtung','Farben zuordnen','Helligkeit','Wartezeit','Zurücksetzen','Sprache','Normal','Linkshand','Rechtshand','Taste drücken','Taste belegt','Zurücksetzen?','Speichern?','Fertig','Standard','Abbruch','Zurück'),
'it': ('Seme','Valore','Numero','Doppie','Singole','Impostazioni','Orientamento','Assegna semi','Luminosità','Attesa','Ripristino','Lingua','Normale','Mano sin.','Mano des.','Premi tasto','Tasto usato','Ripristinare?','Salvare?','Fatto','Predefinito','Annulla','Indietro'),
'pt-br': ('Naipe','Valor','Número','Duplas','Simples','Ajustes','Orientação','Atribuir naipes','Brilho','Espera','Restaurar','Idioma','Normal','Mão esquerda','Mão direita','Aperte botão','Botão usado','Restaurar?','Salvar?','Pronto','Padrão','Cancelar','Voltar'),
'ru': ('Масть','Знач.','Номер','Двойн.','Один.','Настройки','Ориентация','Назнач. мастей','Яркость','Задержка','Сброс','Язык','Обычно','Левая рука','Правая рука','Нажмите кнопку','Кнопка занята','Сбросить?','Сохранить?','Готово','По умолч.','Отмена','Назад'),
}
FIELDS = ('suit','point','number','double','single','settings','orientation','assign','brightness','timeout','factory','language','normal','left','right','press','used','confirm_factory','confirm_suits','done','defaults','cancel','back')
IDX = dict((s,i) for i,s in enumerate(FIELDS))


def tr(language, key):
    return TEXT.get(language, TEXT['en'])[IDX[key]]

# Large-result captions; concise labels optimized for the small display.
RESULT_TITLES={
 'zh':('关键牌','朝向'), 'en':('Key card','Side'),
 'zh-hant':('關鍵牌','朝向'), 'ja':('キーカード','向き'),
 'ko':('기준 카드','방향'), 'es':('Carta clave','Cara'),
 'fr':('Carte clé','Face'), 'de':('Karte','Seite'),
 'it':('Carta chiave','Lato'), 'pt-br':('Carta-chave','Lado'),
 'ru':('Ключ. карта','Сторона')
}
