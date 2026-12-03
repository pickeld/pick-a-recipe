# Google Play store listing

Play Console > Grow users > Store presence > Main store listing. English
(en-US) is the default language; Hebrew (iw-IL) is a translation.

Limits from [Add app details](https://support.google.com/googleplay/android-developer/answer/9859152)
(read 2026-12-03): app name 30 characters, short description 80, full
description 4,000; one localized name per language; a contact email is
required, a website is recommended. The short description takes no emoji and
no promotional words such as "Best" or "New"
([Add preview assets](https://support.google.com/googleplay/android-developer/answer/9866151)).

Character counts below were measured with Python `len()`; recount after any edit.

## English (en-US)

**App name** (13): Pick-a-Recipe

**Short description** (76):

> Turn cooking videos and recipe pages into recipes, on your own recipe server

**Full description** (about 1,544 once the lines are joined):

> Pick-a-Recipe turns cooking videos and recipe web pages into clean,
> structured recipes, and keeps them in a library you can cook from.
>
> IMPORTANT: this app needs a Pick-a-Recipe server. It is a client for a
> server you or your household run yourselves (self-hosted). It does not work
> on its own and there is no account to sign up for here. To set up a server,
> see github.com/pickeld/pick-a-recipe.
>
> What you can do\
> • Paste a link to a cooking video or a recipe page, and get a recipe with
> ingredients, steps, times and a photo
> • Review the result before it is saved
> • Keep a searchable recipe library with tags, collections, favorites,
> ratings and private notes
> • Cook step by step with built-in timers, and the screen stays on
> • Plan meals for the week and build a shopping list from them
> • Ask Sous Chef for ideas based on what you have at home
> • See nutrition estimates per serving
> • Share a recipe with a read-only link
> • Export recipes to Mealie or Tandoor, if your server is connected
> • Use it in English or Hebrew
>
> Your data stays with your server\
> The app talks only to the server address you enter. Your recipes, account
> and history live on that server, under the control of whoever runs it. The
> app has no ads, no tracking and no analytics, and its developer receives
> none of your data. How recipes are extracted (which AI service, if any) is
> set by your server's admin.
>
> Signing in\
> Use the account your server admin gave you, or your server's single
> sign-on. Plain-HTTP servers on a home network are supported; use HTTPS
> where you can.

## Hebrew (iw-IL)

**App name** (13): Pick-a-Recipe

Kept in Latin letters, as in the app (`values-iw/strings.xml`). **Owner:**
decide whether to add a Hebrew name; the web UI's Hebrew locale also uses the
Latin name.

**Short description** (69):

> סרטוני בישול ודפי מתכונים הופכים למתכונים מסודרים, בשרת המתכונים שלכם

**Full description** (about 1,234 once the lines are joined):

> Pick-a-Recipe הופכת סרטוני בישול ודפי מתכונים באינטרנט למתכונים מסודרים
> וברורים, ושומרת אותם בספרייה שאפשר לבשל ממנה.
>
> חשוב לדעת: האפליקציה עובדת מול שרת Pick-a-Recipe. היא מתחברת לשרת שאתם או
> מישהו בבית מפעילים בעצמכם (אירוח עצמי), ואינה עובדת בלעדיו. אין כאן הרשמה
> לחשבון. להקמת שרת: github.com/pickeld/pick-a-recipe
>
> מה אפשר לעשות\
> • להדביק קישור לסרטון בישול או לדף מתכון ולקבל מתכון מלא: מצרכים, שלבים,
> זמנים ותמונה
> • לעבור על התוצאה לפני השמירה
> • לנהל ספריית מתכונים עם חיפוש, תגיות, אוספים, מועדפים, דירוגים והערות
> אישיות
> • לבשל שלב אחר שלב עם טיימרים מובנים, בלי שהמסך ייכבה
> • לתכנן ארוחות לשבוע ולהפיק מהן רשימת קניות
> • לבקש מהסו שף רעיונות לפי מה שיש בבית
> • לראות הערכת ערכים תזונתיים למנה
> • לשתף מתכון בקישור לצפייה בלבד
> • לייצא מתכונים ל-Mealie או ל-Tandoor, אם השרת מחובר אליהם
> • להשתמש באפליקציה בעברית או באנגלית
>
> המידע שלכם נשאר בשרת שלכם\
> האפליקציה מתחברת רק לכתובת השרת שהזנתם. המתכונים, החשבון וההיסטוריה
> נשמרים בשרת הזה, בשליטת מי שמפעיל אותו. אין פרסומות, אין מעקב ואין
> אנליטיקה, והמפתח לא מקבל שום מידע שלכם. מנהל השרת קובע איך מחולצים
> המתכונים ובאיזה שירות בינה מלאכותית, אם בכלל.
>
> התחברות\
> מתחברים עם החשבון שקיבלתם ממנהל השרת, או דרך הכניסה האחידה (SSO) של השרת. יש תמיכה
> גם בשרתי HTTP ברשת הביתית, אבל עדיף HTTPS כשאפשר.

## Category, tags, contact

- **App or game:** App. **Free or paid:** Free.
- **Category:** Food and Drink. Google's example for it is recipes
  ([Choose a category and tags](https://support.google.com/googleplay/android-developer/answer/9859673)).
- **Tags:** at most five, picked from Play Console's list (same page). Suggested,
  if offered: Recipes, Cooking, Meal planning, Shopping list, Food. Check the
  console's list; it may name them differently.
- **Owner:** contact email `<support email>` (required).
- **Owner:** website `<website URL>` (recommended), for example the GitHub
  repository or the GitHub Pages site that hosts the privacy policy.
- **Owner:** phone `<phone>` (optional; leave empty unless wanted).
- **Owner:** privacy policy URL `<privacy policy URL>`, the hosted copy of
  [privacy-policy.md](privacy-policy.md) (App content > Privacy policy).

## Graphics

Specs from [Add preview assets](https://support.google.com/googleplay/android-developer/answer/9866151), read 2026-12-03.

| Asset | Spec | Plan |
|---|---|---|
| App icon | 512 x 512 px, 32-bit PNG with alpha, at most 1,024 KB; no badges or text suggesting rank, price or category | Export from the app's adaptive icon artwork. |
| Feature graphic | 1024 x 500 px, JPEG or 24-bit PNG, no alpha; alt text recommended, 140 characters or less | Logo and one line: "Your recipes, on your server" / "המתכונים שלכם, בשרת שלכם". |
| Phone screenshots | 2 to 8, PNG or JPEG, up to 8 MB each, each side 320 to 3,840 px, 9:16 portrait or 16:9 landscape | 4 portrait shots at 1080 x 1920 or more, which also meets the promotion bar (at least four at 1080 px or more). |
| Tablet, foldable screenshots | Optional; tablets need at least 4 at 1,080 to 7,680 px | Skip until the app is tested on large screens. |

Suggested phone shots, each in English and in Hebrew (right to left):

1. Server address screen, with "Needs your own Pick-a-Recipe server" in the caption.
2. Extraction: a link pasted and the job's progress.
3. A finished recipe: ingredients and steps.
4. Cook mode with a running timer.
5. Meal planner or shopping list.

**Owner:** use a demo server with sample recipes, no real accounts, and no
third-party brand logos or copyrighted video thumbnails in the shots.
