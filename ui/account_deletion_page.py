"""Text of the public "Delete your Pick-a-Recipe account" page.

Google Play wants a web page, reachable without the app or a sign-in, that
tells users how to delete their account. The server serves it itself at
GET /account-deletion. The text follows the public page section of
docs/store/account-deletion.md; keep the two in step.

Paragraphs are lists of (text, strong) segments, so the template escapes every
piece and no string here is ever trusted as markup.
"""

from __future__ import annotations

LANGUAGES = ('en', 'he')
DEFAULT_LANGUAGE = 'en'
# 'iw' is the old code for Hebrew, still sent by some Android versions.
_ALIASES = {'en': 'en', 'he': 'he', 'iw': 'he'}

CONTENT = {
    'en': {
        'dir': 'ltr',
        'title': 'Delete your Pick-a-Recipe account',
        'language_label': 'Language',
        'intro': [
            [('This page is for Pick-a-Recipe, including the Pick-a-Recipe app for Android.', False)],
            [("Your Pick-a-Recipe account lives on the Pick-a-Recipe server you sign in to, "
              "which you or your server's admin runs. The developer of the app holds no "
              "account data, so the deletion happens on that server.", False)],
        ],
        'self_heading': 'Delete it yourself',
        'steps': [
            [("Open the app, or your server's address in a browser, and sign in.", False)],
            [('Open ', False), ('Settings', True), (' and find ', False),
             ('Delete my account', True), ('.', False)],
            [('Confirm with your password. If you sign in with single sign-on, type your '
              'username instead.', False)],
        ],
        'after': [
            [("If you are your server's only admin, make another account an admin first.", False)],
            [('Or ask your admin.', True),
             (" Your server's admin can delete your account for you.", False)],
            [('What is deleted:', True),
             (' your account, your extraction history and queued jobs, your favorites, '
              'ratings, private notes and cook log, the share links and calendar feed you '
              'created, your notification subscriptions and your signed-in devices. It '
              'happens at once and cannot be undone.', False)],
            [('What stays:', True),
             (" recipes saved to the server's shared library, and shared meal plans and "
              'collections, because other people on the server use them. They no longer '
              'show you as their author. Ask your admin if you want them removed too.', False)],
            [('Single sign-on:', True),
             (' your account at the sign-on provider (for example your company or home '
              'identity server) is separate and is not deleted. If you sign in again, the '
              'server starts a new, empty account.', False)],
            [('On your phone:', True),
             (' uninstall the app, or clear its storage, to remove the server address and '
              'sign-in it keeps.', False)],
            [("Can't reach your admin? The developer of the app has no access to your "
              "server, so only you or your server's admin can delete an account there.", False)],
        ],
    },
    'he': {
        'dir': 'rtl',
        'title': 'מחיקת החשבון שלך ב-Pick-a-Recipe',
        'language_label': 'שפה',
        'intro': [
            [('הדף הזה מיועד למשתמשי Pick-a-Recipe, כולל אפליקציית Pick-a-Recipe לאנדרואיד.', False)],
            [('החשבון שלך ב-Pick-a-Recipe שמור בשרת Pick-a-Recipe שאליו מתחברים. את השרת '
              'מפעילים אתם בעצמכם או מנהל השרת. למפתח האפליקציה אין נתוני חשבון, ולכן '
              'המחיקה מתבצעת באותו שרת.', False)],
        ],
        'self_heading': 'מחיקת החשבון בעצמכם',
        'steps': [
            [('פותחים את האפליקציה, או את כתובת השרת בדפדפן, ומתחברים.', False)],
            [('נכנסים אל ', False), ('הגדרות', True), (' ומחפשים את ', False),
             ('מחיקת החשבון שלי', True), ('.', False)],
            [('מאשרים עם הסיסמה. מי שמתחבר בהתחברות יחידה (SSO) מקליד במקומה את שם '
              'המשתמש.', False)],
        ],
        'after': [
            [('אם החשבון שלך הוא המנהל היחיד בשרת, קודם צריך להפוך חשבון אחר למנהל.', False)],
            [('אפשר גם לבקש ממנהל השרת.', True),
             (' מנהל השרת יכול למחוק את החשבון בשבילכם.', False)],
            [('מה נמחק:', True),
             (' החשבון, היסטוריית החילוצים והמשימות שבתור, המועדפים, הדירוגים, ההערות '
              'הפרטיות ויומן הבישול, קישורי השיתוף ופיד היומן שיצרת, המינויים להתראות '
              'והמכשירים המחוברים. המחיקה מיידית ואי אפשר לבטל אותה.', False)],
            [('מה נשאר:', True),
             (' מתכונים שנשמרו בספרייה המשותפת של השרת, וגם תוכניות ארוחות ואוספים '
              'משותפים, כי אנשים אחרים בשרת משתמשים בהם. הם כבר לא ישויכו אליך. אם רוצים '
              'שגם הם יימחקו, אפשר לבקש ממנהל השרת.', False)],
            [('התחברות יחידה (SSO):', True),
             (' החשבון שלך אצל ספק ההתחברות (למשל שרת הזהויות של העבודה או של הבית) נפרד '
              'ולא יימחק. התחברות מחדש תפתח בשרת חשבון חדש וריק.', False)],
            [('בטלפון:', True),
             (' כדי להסיר את כתובת השרת ואת פרטי ההתחברות שהאפליקציה שומרת, מסירים את '
              'האפליקציה או מוחקים את האחסון שלה.', False)],
            [('אין דרך ליצור קשר עם מנהל השרת? למפתח האפליקציה אין גישה לשרת שלכם, ולכן '
              'רק אתם או מנהל השרת יכולים למחוק בו חשבון.', False)],
        ],
    },
}


def pick_language(query_lang: str | None, accept_languages) -> str:
    """?lang=en|he wins; else the first he/iw or en in Accept-Language; else English.

    `accept_languages` is Werkzeug's LanguageAccept, which iterates best first.
    """
    forced = _ALIASES.get((query_lang or '').strip().lower())
    if forced:
        return forced
    for value, _quality in accept_languages:
        primary = value.split('-', 1)[0].split('_', 1)[0].lower()
        if primary in _ALIASES:
            return _ALIASES[primary]
    return DEFAULT_LANGUAGE
