"""Text of the public privacy policy page, GET /privacy.

Google Play wants a privacy policy at a public URL, linked from the listing
and the app. The English text follows docs/store/privacy-policy.md; keep the
two in step, and the Hebrew in step with the English.

Paragraphs are lists of segments, (text, strong) or (text, strong, href), so
the template escapes every piece and no string here is trusted as markup.
Blocks are ('p', segments) or ('ul', [segments, ...]).

The three publisher values below come from the owner. Until they are set the
page shows the bracketed placeholders, and tests/test_privacy_page.py lists
them as pending.
"""

from __future__ import annotations

from account_deletion_page import pick_language  # noqa: F401  (same rules)

DEVELOPER_NAME = '<developer name>'
SUPPORT_EMAIL = '<support email>'
EFFECTIVE_DATE = '<effective date>'

DELETION_URL = '/account-deletion'


def _b(text):
    return (text, True)


def _t(text):
    return (text, False)


CONTENT = {
    'en': {
        'dir': 'ltr',
        'title': 'Pick-a-Recipe for Android: Privacy Policy',
        'language_label': 'Language',
        'effective': 'Effective date: ',
        'intro': f'This policy covers the Pick-a-Recipe Android app (package com.pickel.pickarecipe), published by {DEVELOPER_NAME}.',
        'sections': [
            ('The short version', [
                ('ul', [
                    [_t('The app connects only to the Pick-a-Recipe server whose address you enter. '
                        'That server is run by you or by someone you trust (your server admin). It '
                        'holds your data, and its admin controls it.')],
                    [_t("The app's developer runs no server that receives your data. We do not see "
                        'your account, your recipes or what you do in the app.')],
                    [_t('No ads, no tracking, no analytics, no crash reporting. The app contains no '
                        'third-party analytics, advertising or crash-reporting code.')],
                ]),
            ]),
            ('What the app keeps on your device', [
                ('ul', [
                    [_b('The server address'), _t(' you enter. Android may include it in your device '
                                                  'backup and in a transfer to a new phone. Nothing else is backed up.')],
                    [_b('Your sign-in.'), _t(' After you sign in, the server gives the app tokens that keep '
                                             'you signed in. The app stores them encrypted, with a key held by '
                                             'the Android Keystore on this device. They are never backed up or '
                                             'moved to another device. While a browser sign-in is in progress, '
                                             'the app keeps a short-lived encrypted record of it in the same way.')],
                    [_b('Web content'), _t(" from your server (pages, cookies, cached files), kept by Android's "
                                           'WebView as in a browser.')],
                ]),
                ('p', [_t('Signing out removes the tokens. Uninstalling the app, or clearing its storage in '
                          'Android settings, removes everything above.')]),
            ]),
            ('What the app sends to your server', [
                ('p', [_t('The app sends data only to the server you entered:')]),
                ('ul', [
                    [_b('At sign-in:'), _t(' the username and password you type, or, if your server uses single '
                                           'sign-on, the result of that sign-in from your browser. The app also '
                                           "sends a device label (the phone's manufacturer and model, for example "
                                           '"Google Pixel 9") and the platform name "android", so you and your '
                                           'admin can see and sign out your devices.')],
                    [_b('With every request:'), _t(" the app's name, build number and platform, added to the "
                                                   'user agent.')],
                    [_b('When you use the app:'), _t(' what you enter or upload, such as links to videos and '
                                                     'recipe pages, recipes, photos, ratings, favorites, private '
                                                     'notes, your cook log, meal plans, shopping lists, pantry '
                                                     'items and Sous Chef questions.')],
                ]),
            ]),
            ('What your server does with it', [
                ('p', [_t('This describes the Pick-a-Recipe server software. Your admin may run a modified '
                          'copy or change its settings; ask them how they run it.')]),
                ('ul', [
                    [_b('Accounts:'), _t(' username, a password hash, and an admin flag. With single sign-on, '
                                         'also the email address, name, picture URL and ID that the sign-on '
                                         'provider passes on.')],
                    [_b('Recipes:'), _t(' the recipe library, meal plans, shopping lists and pantry are shared '
                                        'with every user on the same server. Your extraction history, favorites, '
                                        'ratings, private notes and cook log are kept per user.')],
                    [_b('Signed-in devices:'), _t(' one record per app sign-in, with the device label, platform '
                                                  'and times. Tokens are not stored in a form that can be reused.')],
                    [_b('Share links and calendar feeds:'), _t(' when you create one, anyone with the link can '
                                                               'see that recipe (read only) or your meal plan feed. '
                                                               "The server keeps only a hash of the link's token. "
                                                               'Regenerating a link turns the old one off.')],
                ]),
                ('p', [_t('To do its work, the server contacts other services. Your admin chooses which:')]),
                ('ul', [
                    [_b('The sites you link to.'), _t(' To import a recipe, the server downloads the video or '
                                                      'page at the link you submit.')],
                    [_b('AI providers.'), _t(' The server sends page text, video transcripts, video frames or '
                                             'whole videos, the names of the tags in your library (so imports reuse '
                                             'them), and Sous Chef questions with matching recipes, to the '
                                             'AI provider your admin set up (for example OpenAI, Google Gemini, '
                                             "Anthropic, OpenRouter, or a model on the admin's own machine). If "
                                             'your admin turns it on, audio is sent there for transcription '
                                             'instead of being transcribed on the server.')],
                    [_b('Open Food Facts.'), _t(' If nutrition lookup is on, ingredient names (not your account) '
                                                'are sent to Open Food Facts to estimate nutrition.')],
                    [_b('Mealie or Tandoor.'), _t(' If your admin connects one, recipes you export are sent to it.')],
                    [_b('A single sign-on provider'), _t(', if your server uses one.')],
                ]),
                ('p', [_t('Each of these services handles data under its own privacy policy.')]),
            ]),
            ('Security', [
                ('p', [_t('The app stores sign-in tokens encrypted on the device. Use an https:// server '
                          'address when you can. The app also accepts plain http:// addresses, for servers on '
                          'a home network; on such a connection, data travels unencrypted and anyone on the '
                          'same network may be able to read it. The app trusts certificate authorities that you '
                          'or your device admin installed, so servers signed by your own authority work.')]),
            ]),
            ('Deleting your data', [
                ('ul', [
                    [_b('On the device:'), _t(" sign out, clear the app's storage, or uninstall it.")],
                    [_b('On the server:'), _t(' sign in and use '), _b('Delete my account'),
                     _t(' in Settings, in the app or in a browser. Confirm with your password, or with '
                        'single sign-on, by typing your username. Your server admin can also delete your '
                        'account. Deleting removes, at once, your account, queued jobs, extraction history, '
                        'favorites, ratings, private notes, cook log, share links, calendar feed, '
                        'notification subscriptions and signed-in device records. Recipes already saved to '
                        'the shared library, and shared meal plans and collections, stay, since other users '
                        'may rely on them; they no longer name you. Ask the admin to remove them too. With '
                        'single sign-on, your account at the sign-on provider is separate and is not deleted. '
                        'See '), ('Delete your Pick-a-Recipe account', False, DELETION_URL),
                     _t('. If you run the server yourself, you control all of this directly.')],
                ]),
                ('p', [_t('The developer holds none of your data, so there is nothing for us to delete. If you '
                          'cannot reach your admin, contact us and we will explain your options.')]),
            ]),
            ('Children', [
                ('p', [_t('The app is not directed at children under 13 and we do not knowingly collect data '
                          "from them. The app's developer receives no data from anyone, including children. The "
                          'data the app sends to your server is described above.')]),
            ]),
            ('Changes', [
                ('p', [_t('We will post any change to this policy on this page and update the effective date. '
                          "Significant changes will also be noted in the app's release notes.")]),
            ]),
            ('Contact', [
                ('p', [_t(f'{DEVELOPER_NAME}, '), (SUPPORT_EMAIL, False, f'mailto:{SUPPORT_EMAIL}')]),
            ]),
        ],
    },
    'he': {
        'dir': 'rtl',
        'title': 'Pick-a-Recipe לאנדרואיד: מדיניות פרטיות',
        'language_label': 'שפה',
        'effective': 'תאריך תחילה: ',
        'intro': f'המדיניות הזו חלה על אפליקציית Pick-a-Recipe לאנדרואיד (חבילה com.pickel.pickarecipe), שמפרסם {DEVELOPER_NAME}.',
        'sections': [
            ('בקצרה', [
                ('ul', [
                    [_t('האפליקציה מתחברת רק לשרת Pick-a-Recipe שאת כתובתו הזנת. השרת מופעל על ידך '
                        'או על ידי מישהו שסומכים עליו (מנהל השרת). המידע שלך שמור בו, ומנהל השרת שולט בו.')],
                    [_t('למפתח האפליקציה אין שרת שמקבל את המידע שלך. איננו רואים את החשבון, את המתכונים '
                        'או את מה שעושים באפליקציה.')],
                    [_t('אין פרסומות, אין מעקב, אין אנליטיקה ואין דיווחי קריסות. אין באפליקציה קוד של '
                        'צד שלישי לאנליטיקה, לפרסום או לדיווח קריסות.')],
                ]),
            ]),
            ('מה האפליקציה שומרת במכשיר', [
                ('ul', [
                    [_b('כתובת השרת'), _t(' שהזנת. אנדרואיד עשוי לכלול אותה בגיבוי המכשיר ובהעברה לטלפון '
                                          'חדש. שום דבר אחר לא מגובה.')],
                    [_b('ההתחברות שלך.'), _t(' אחרי ההתחברות השרת נותן לאפליקציה אסימונים ששומרים על '
                                             'ההתחברות. האפליקציה שומרת אותם מוצפנים, במפתח שמוחזק ב-Android '
                                             'Keystore של המכשיר. הם אף פעם לא מגובים ולא עוברים למכשיר אחר. '
                                             'בזמן התחברות דרך הדפדפן, האפליקציה שומרת באותו אופן רשומה '
                                             'מוצפנת וקצרת חיים שלה.')],
                    [_b('תוכן אינטרנט'), _t(' מהשרת שלך (דפים, עוגיות, קבצים במטמון), שה-WebView של אנדרואיד '
                                            'שומר כמו בדפדפן.')],
                ]),
                ('p', [_t('התנתקות מוחקת את האסימונים. הסרת האפליקציה, או מחיקת האחסון שלה בהגדרות '
                          'אנדרואיד, מוחקת את כל מה שלמעלה.')]),
            ]),
            ('מה האפליקציה שולחת לשרת שלך', [
                ('p', [_t('האפליקציה שולחת מידע רק לשרת שהזנת:')]),
                ('ul', [
                    [_b('בהתחברות:'), _t(' שם המשתמש והסיסמה שהקלדת, או, אם השרת משתמש בהתחברות יחידה '
                                         '(SSO), את תוצאת ההתחברות מהדפדפן. האפליקציה שולחת גם תווית מכשיר '
                                         '(היצרן והדגם, למשל "Google Pixel 9") ואת שם הפלטפורמה "android", '
                                         'כדי שיהיה אפשר, לך ולמנהל השרת, לראות את המכשירים שלך ולנתק אותם.')],
                    [_b('בכל בקשה:'), _t(' שם האפליקציה, מספר ה-build והפלטפורמה, שמתווספים ל-user agent.')],
                    [_b('בזמן השימוש:'), _t(' מה שמזינים או מעלים, למשל קישורים לסרטונים ולדפי מתכונים, '
                                            'מתכונים, תמונות, דירוגים, מועדפים, הערות פרטיות, יומן הבישול, '
                                            'תוכניות ארוחות, רשימות קניות, פריטי מזווה ושאלות לסו שף.')],
                ]),
            ]),
            ('מה השרת עושה במידע', [
                ('p', [_t('כאן מתוארת תוכנת השרת של Pick-a-Recipe. מנהל השרת עשוי להפעיל עותק משונה או '
                          'לשנות הגדרות; כדאי לשאול אותו איך הוא מפעיל את השרת.')]),
                ('ul', [
                    [_b('חשבונות:'), _t(' שם משתמש, גיבוב (hash) של הסיסמה, וסימון מנהל. בהתחברות יחידה, גם '
                                        'כתובת האימייל, השם, כתובת התמונה והמזהה שספק ההתחברות מעביר.')],
                    [_b('מתכונים:'), _t(' ספריית המתכונים, תוכניות הארוחות, רשימות הקניות והמזווה משותפים '
                                        'לכל המשתמשים באותו שרת. היסטוריית החילוצים, המועדפים, הדירוגים, '
                                        'ההערות הפרטיות ויומן הבישול נשמרים לכל משתמש בנפרד.')],
                    [_b('מכשירים מחוברים:'), _t(' רשומה אחת לכל התחברות מהאפליקציה, עם תווית המכשיר, הפלטפורמה '
                                                'והזמנים. האסימונים לא נשמרים בצורה שאפשר להשתמש בה שוב.')],
                    [_b('קישורי שיתוף ופידים ליומן:'), _t(' כשיוצרים אחד, כל מי שיש לו את הקישור יכול לראות את '
                                                          'המתכון (לקריאה בלבד) או את פיד תוכנית הארוחות. השרת '
                                                          'שומר רק גיבוב של האסימון שבקישור. יצירת קישור חדש '
                                                          'מבטלת את הישן.')],
                ]),
                ('p', [_t('כדי לעשות את עבודתו, השרת פונה לשירותים אחרים. מנהל השרת בוחר לאילו:')]),
                ('ul', [
                    [_b('האתרים שאליהם מקשרים.'), _t(' כדי לייבא מתכון, השרת מוריד את הסרטון או הדף שבקישור '
                                                     'ששלחת.')],
                    [_b('ספקי בינה מלאכותית.'), _t(' השרת שולח טקסט של דפים, תמלילי סרטונים, תמונות מתוך '
                                                   'סרטונים או סרטונים שלמים, את שמות התגיות שבספרייה שלך (כדי שייבוא '
                                                   'ישתמש בהן שוב), ושאלות לסו שף עם מתכונים '
                                                   'מתאימים, לספק הבינה המלאכותית שמנהל השרת הגדיר (למשל '
                                                   'OpenAI, Google Gemini, Anthropic, OpenRouter, או מודל במחשב '
                                                   'של המנהל עצמו). אם המנהל מפעיל זאת, גם השמע נשלח לשם '
                                                   'לתמלול במקום שיתומלל בשרת.')],
                    [_b('Open Food Facts.'), _t(' אם חישוב ערכים תזונתיים מופעל, שמות המצרכים (לא החשבון שלך) '
                                                'נשלחים ל-Open Food Facts כדי להעריך ערכים תזונתיים.')],
                    [_b('Mealie או Tandoor.'), _t(' אם המנהל מחבר אחד מהם, מתכונים שמייצאים נשלחים אליו.')],
                    [_b('ספק התחברות יחידה'), _t(', אם השרת משתמש בו.')],
                ]),
                ('p', [_t('כל אחד מהשירותים האלה מטפל במידע לפי מדיניות הפרטיות שלו.')]),
            ]),
            ('אבטחה', [
                ('p', [_t('האפליקציה שומרת את אסימוני ההתחברות מוצפנים במכשיר. כדאי להשתמש בכתובת שרת '
                          'שמתחילה ב-https:// כשאפשר. האפליקציה מקבלת גם כתובות http:// רגילות, לשרתים ברשת '
                          'הביתית; בחיבור כזה המידע עובר לא מוצפן, וכל מי שנמצא באותה רשת עלול לקרוא אותו. '
                          'האפליקציה סומכת על רשויות אישורים שהותקנו במכשיר על ידך או על ידי מנהל המכשיר, כך '
                          'ששרתים עם אישור מרשות משלך עובדים.')]),
            ]),
            ('מחיקת המידע שלך', [
                ('ul', [
                    [_b('במכשיר:'), _t(' מתנתקים, מוחקים את האחסון של האפליקציה, או מסירים אותה.')],
                    [_b('בשרת:'), _t(' מתחברים ובוחרים '), _b('מחיקת החשבון שלי'),
                     _t(' בהגדרות, באפליקציה או בדפדפן. מאשרים עם הסיסמה, או, בהתחברות יחידה, מקלידים את '
                        'שם המשתמש. גם מנהל השרת יכול למחוק את החשבון. המחיקה מסירה מיד את החשבון, המשימות '
                        'שבתור, היסטוריית החילוצים, המועדפים, הדירוגים, ההערות הפרטיות, יומן הבישול, קישורי '
                        'השיתוף, פיד היומן, המינויים להתראות ורשומות המכשירים המחוברים. מתכונים שכבר נשמרו '
                        'בספרייה המשותפת, ותוכניות ארוחות ואוספים משותפים, נשארים, כי משתמשים אחרים עשויים '
                        'להסתמך עליהם; הם כבר לא משויכים אליך. אפשר לבקש ממנהל השרת להסיר גם אותם. בהתחברות '
                        'יחידה, החשבון אצל ספק ההתחברות נפרד ולא נמחק. ראו '),
                     ('מחיקת החשבון שלך ב-Pick-a-Recipe', False, DELETION_URL + '?lang=he'),
                     _t('. מי שמפעיל את השרת בעצמו שולט בכל זה ישירות.')],
                ]),
                ('p', [_t('למפתח אין שום מידע שלך, ולכן אין לנו מה למחוק. אם אין דרך ליצור קשר עם מנהל '
                          'השרת, אפשר לפנות אלינו ונסביר מה האפשרויות.')]),
            ]),
            ('ילדים', [
                ('p', [_t('האפליקציה לא מיועדת לילדים מתחת לגיל 13, ואיננו אוספים ביודעין מידע עליהם. מפתח '
                          'האפליקציה לא מקבל מידע מאף אחד, כולל ילדים. המידע שהאפליקציה שולחת לשרת שלך '
                          'מתואר למעלה.')]),
            ]),
            ('שינויים', [
                ('p', [_t('כל שינוי במדיניות יפורסם בדף הזה, ותאריך התחילה יעודכן. שינויים משמעותיים יצוינו '
                          'גם בהערות הגרסה של האפליקציה.')]),
            ]),
            ('יצירת קשר', [
                ('p', [_t(f'{DEVELOPER_NAME}, '), (SUPPORT_EMAIL, False, f'mailto:{SUPPORT_EMAIL}')]),
            ]),
        ],
    },
}


def pending_placeholders() -> list[str]:
    """Publisher values still unset; the page must not go in Play Console until empty."""
    return [v for v in (DEVELOPER_NAME, SUPPORT_EMAIL, EFFECTIVE_DATE) if v.startswith('<')]
