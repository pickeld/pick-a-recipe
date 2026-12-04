# Foreground service declarations

The app declares two foreground services. Play Console asks for a
declaration of every foreground service type an app uses before a release
with its `FOREGROUND_SERVICE_<TYPE>` permission can go to production.
Internal testing does not need them.

| Service | Type | Permission | Since | Section |
|---|---|---|---|---|
| `timers/TimerService` | `specialUse` | `FOREGROUND_SERVICE_SPECIAL_USE` | #230 | [Special use](#special-use-kitchen-timers) |
| `share/VideoUploadService` | `dataSync` | `FOREGROUND_SERVICE_DATA_SYNC` | #321 | [Data sync](#data-sync-shared-video-upload) |

Where: Play Console > the app > **Monitor and improve > App content >
Foreground service permissions**. Tick each type, then answer its questions
([help](https://support.google.com/googleplay/android-developer/answer/13392821)).

The forms are answered in English; the Hebrew at the end is for the owner to
read.

## Special use (kitchen timers)

### Answers to paste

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

### Demo video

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

## Data sync (shared video upload)

`share/VideoUploadService` uploads a video the user shared to the app, to the
user's own Pick-a-Recipe server, which extracts the recipe from it. The share
sheet starts it when the user taps Import, so the upload is always started by
the user and in front of them. It runs as a foreground service so that Android
does not stop a long upload once the user leaves the sheet. Its notification
shows the progress and a Cancel button. The service stops as soon as the
upload ends, fails or is cancelled.

Android's list of `dataSync` uses includes data upload or download
([types](https://developer.android.com/develop/background-work/services/fgs/service-types#data-sync)).
Android 15 caps `dataSync` at 6 hours per 24 hours; past that the app stops
the upload and says so ("The upload was stopped").

### Answers to paste

**Tasks that use this type** (if the form offers a list): **Network transfer:
upload or download** / **Data upload**. Pick the closest one; Google rewords
these labels now and then.

**Description:**

> Shared video upload: when the user shares a cooking video to the app and
> taps Import, a foreground service uploads that one video to the user's own
> recipe server, which extracts the recipe from it. The ongoing notification
> shows the upload's progress and a Cancel button. The service runs only
> while such an upload is in progress and stops as soon as it finishes, fails
> or is cancelled. The app never uploads in the background on its own.

**User impact if the task is deferred or interrupted:**

> The upload of the video the user just shared fails part-way, no recipe is
> created, and the user has to share the video again and wait for the whole
> upload to start over.

**Video link:** the demo recording (below).

### Demo video

[`media/fgs-data-sync-demo.mp4`](media/fgs-data-sync-demo.mp4): 79 s, 1080x2400,
one take, recorded on 2026-12-04 on an API 36 emulator with the signed release
build v26.12.04-34 and the upload throttled to about 1.1 MB/s (on the server:
the emulator's network speed setting does not slow traffic to the host at
10.0.2.2). In order:

| Time | Shown |
|---|---|
| 0-3 s | Home screen; Files opens Videos > Movies with a 67 MB test video |
| 6 s | Long press selects the video |
| 8-12 s | Share: the system share sheet; Pick-a-Recipe is picked |
| 13 s | The app's sheet: "Import this video?" with its size (67 MB) |
| 15 s | Import: the sheet says the upload goes on in the background, with a progress bar |
| 18 s | Home: the user leaves the app; the upload goes on |
| 21-75 s | The shade: the ongoing "Uploading a video" notification with its progress bar and Cancel |
| 75 s | "The server is checking the video" |
| 78.5 s | "Video uploaded": the upload ended, the service stopped and its notification was replaced |

Video link for the form:
<https://github.com/pickeld/pick-a-recipe/raw/main/docs/store/media/fgs-data-sync-demo.mp4>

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

### Special use: טיימר בישול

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

### Data sync: העלאת סרטון ששותף

**שימוש:** העלאת סרטון בישול שהמשתמש שיתף לאפליקציה, לשרת המתכונים של
המשתמש עצמו.

**תיאור:** כשהמשתמש משתף סרטון בישול לאפליקציה ולוחץ "ייבוא", שירות בחזית
מעלה את הסרטון הזה לשרת של המשתמש, והשרת מחלץ ממנו את המתכון. ההתראה
הקבועה מציגה את התקדמות ההעלאה וכפתור ביטול. השירות פועל רק בזמן העלאה
כזו, ונעצר מיד כשהיא מסתיימת, נכשלת או מבוטלת. האפליקציה אף פעם לא מעלה
דבר ברקע מיוזמתה.

**ההשפעה על המשתמש אם השירות נדחה או נקטע:** ההעלאה נקטעת באמצע, לא נוצר
מתכון, והמשתמש צריך לשתף את הסרטון שוב ולחכות להעלאה מההתחלה.

**סרטון:** שיתוף סרטון לאפליקציה, לחיצה על Home, ההתראה עם ההתקדמות, וסיום
ההעלאה או ביטולה. הקישור כבר בקובץ, ואתה רק מדביק אותו.

**Full-screen intent (טופס נפרד):** עונים שהפונקציה המרכזית של האפליקציה
**איננה** שעון מעורר ואיננה שיחות. אם הטופס מבקש תיאור: טיימרי הבישול
משתמשים במסך מלא רק כדי להציג "הזמן נגמר" מעל מסך הנעילה כשטיימר שהמשתמש
הפעיל מסתיים. באנדרואיד 14 ומעלה זה קורה רק אם המשתמש אישר זאת בהגדרות;
אחרת הצלצול מופיע כהתראה רגילה.
