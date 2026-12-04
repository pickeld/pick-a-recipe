# Foreground service declaration (Special use)

The app declares one foreground service, `timers/TimerService`, with type
`specialUse` (PR #230). Play Console asks for a declaration of it before a
release with `FOREGROUND_SERVICE_SPECIAL_USE` can go to production. Internal
testing does not need it.

Where: Play Console > the app > **Monitor and improve > App content >
Foreground service permissions** > **Special use**
([help](https://support.google.com/googleplay/android-developer/answer/13392821)).

The form is answered in English; the Hebrew below is for the owner to read.

## Answers to paste

**Use case** (free text):

> Kitchen / cooking countdown timer

**Description:**

> Kitchen timer: when the user starts a cooking timer and has not allowed
> exact alarms, a foreground service shows the countdown in an ongoing
> notification and rings when it ends. It runs only while such a timer counts
> down, and stops when the timer ends, is paused or removed, or when the user
> allows exact alarms. The app never requests USE_EXACT_ALARM.

**User impact if the task is deferred or interrupted:**

> The timer rings minutes late or not at all, so food the user is cooking
> overcooks or burns.

**Video link:** the demo recording (below).

The same subtype text is in the manifest as
`android.app.PROPERTY_SPECIAL_USE_FGS_SUBTYPE`
(`mobile/android/app/src/main/AndroidManifest.xml`); keep the two consistent.

## Demo video

[`media/fgs-demo.mp4`](media/fgs-demo.mp4): 87 s, 1080x2400, one take,
recorded on 2026-12-04 on an API 36 emulator with the signed release build
v26.12.03-39 and the exact alarm grant revoked. In order:

| Time | Shown |
|---|---|
| 0-19 s | Settings > Apps > Pick-a-Recipe > Alarms & reminders: Not allowed |
| 19 s | A 1-minute timer starts in cook mode |
| 19-32 s | The ongoing countdown notification in the shade ("1 minute / Soft-boiled eggs") |
| 32 s | Screen locked (recording continues, black) |
| 79.4 s | The timer rings, 60 s after the start: the screen turns on by itself with the full-screen "Time's up: 1 minute" screen |
| ~85 s | Stop: the ring, the service and the notification end |

During the recording `dumpsys` showed `TimerService` with
`isForeground=true types=0x40000000` (special use).

Video link for the form:
<https://github.com/pickeld/pick-a-recipe/raw/main/docs/store/media/fgs-demo.mp4>

**Owner:** paste the link; no recording needed.

## Full-screen intent declaration

From the release that includes #282, the timer ring carries a full-screen
intent (`USE_FULL_SCREEN_INTENT`) to `TimerRingActivity`, which turns the
screen on over the lock screen. Play asks every app that declares this
permission to say whether its core function is an alarm clock or calling,
the only two uses for which Android 14+ grants it by default
([policy](https://support.google.com/googleplay/android-developer/answer/13392821)).

Where: Play Console > the app > **Monitor and improve > App content >
Full-screen intent**.

**Answer:** the app's core functionality is **neither** an alarm clock nor
calling (pick the option that says so; Google rewords these labels now and
then). If the form asks for a description:

> Pick-a-Recipe is a recipe app. Its kitchen timers use a full-screen intent
> only to show the "time's up" screen over the lock screen when a cooking
> timer the user started ends. On Android 14 and later the app uses it only
> if the user has allowed it in system settings; otherwise the ring is a
> heads-up notification.

Answering "neither" means Android 14+ does not grant the permission on
install; the app already checks `canUseFullScreenIntent()` and falls back.

## בעברית (להבנה בלבד, הטופס באנגלית)

**שימוש:** טיימר בישול לספירה לאחור.

**תיאור:** כשהמשתמש מפעיל טיימר בישול ולא אישר "התראות ותזכורות" (exact
alarms), שירות בחזית מציג את הספירה לאחור בהתראה קבועה ומצלצל כשהיא
מסתיימת. השירות פועל רק בזמן שטיימר כזה רץ, ונעצר כשהטיימר מסתיים, נעצר
או נמחק, או כשהמשתמש מאשר exact alarms. האפליקציה לא מבקשת אף פעם את
ההרשאה USE_EXACT_ALARM.

**ההשפעה על המשתמש אם השירות נדחה או נקטע:** הטיימר מצלצל באיחור של כמה
דקות או לא מצלצל בכלל, והאוכל נשרף או מתבשל יותר מדי.

**סרטון:** הקלטה של טיימר שמופעל במצב בישול, ההתראה הקבועה, נעילת המסך,
והצלצול בזמן על מסך הנעילה. הקישור יגיע ממני, ואתה רק מדביק אותו.

**Full-screen intent (טופס נפרד):** עונים שהפונקציה המרכזית של האפליקציה
**איננה** שעון מעורר ואיננה שיחות. אם הטופס מבקש תיאור: טיימרי הבישול
משתמשים במסך מלא רק כדי להציג "הזמן נגמר" מעל מסך הנעילה כשטיימר שהמשתמש
הפעיל מסתיים. באנדרואיד 14 ומעלה זה קורה רק אם המשתמש אישר זאת בהגדרות;
אחרת הצלצול מופיע כהתראה רגילה.
