// Locale strings and run settings for every flow. Loaded by common/setup.yaml.
// Values are Maestro text selectors, so they are regular expressions matched
// against the whole text: escape ( ) . ? + * [ ] when a string contains them.
//
// Sources (the resource name or locale key is on each line):
//   native  mobile/android/app/src/main/res/values{,-iw}/strings*.xml
//   web     ui/frontend/src/locales/{en,he}.ts

/** The value passed with `maestro test -e NAME=...`, or the fallback. */
function pick(value, fallback) {
  return value === undefined || value === null || value === '' ? fallback : String(value)
}

// typeof is safe on a name the CLI never defined.
var locale = pick(typeof LOCALE === 'undefined' ? undefined : LOCALE, 'en')

var strings = {
  en: {
    // native: server picker and startup (ui/ServerPickerScreen.kt, ui/BlockingScreen.kt)
    pickerTitle: 'Connect to your server', // server_picker_title
    addressLabel: 'Server address', // server_address_label
    addressInvalid: 'Enter a valid HTTP or HTTPS server address\\.', // server_address_invalid
    httpWarning: 'This server uses HTTP\\..*', // server_http_warning
    connect: 'Connect', // server_connect
    unreachable: 'Could not check the server', // startup_unreachable_title
    notRecognized: 'Server not recognized', // startup_not_recognized_title
    tooOld: 'Server update needed or wrong address', // startup_old_server_title
    // native: sign-in (ui/SignInScreen.kt)
    signInTitle: 'Sign in to your server', // auth_sign_in_title
    username: 'Username', // auth_username
    password: 'Password', // auth_password
    signIn: 'Sign in', // auth_sign_in
    invalidCredentials: 'Invalid username or password\\.', // auth_invalid_credentials
    // native: shell (nav/Screens.kt toolbar up button)
    navBack: 'Back', // nav_back
    // native: More tab (more/MoreRows.kt, more/MoreFragment.kt)
    moreTasks: 'Tasks', // more_tasks
    moreImport: 'Import', // more_import
    moreCookLog: 'Cook log', // more_cook_log
    moreSettings: 'Settings', // more_settings
    moreServerAccount: 'Server & account', // more_server_account
    moreAppearance: 'Appearance', // more_appearance
    moreLanguage: 'Language', // more_language
    signOut: 'Sign out', // more_sign_out: the row and the dialog's confirm button
    signOutTitle: 'Sign out\\?', // more_sign_out_confirm_title
    signOutBody: 'You will need to sign in again.*', // more_sign_out_confirm_body
    // native: kitchen timers (timers/ExactAlarmPrompt.kt)
    exactAlarmTitle: 'Ring timers on time', // timers_exact_title
    exactAlarmLater: 'Not now', // timers_exact_later
    // native: share sheet (share/ShareActivity.kt)
    shareTitle: 'Import this recipe\\?', // share_confirm_title
    shareImport: 'Import', // share_import
    cancel: 'Cancel', // auth_cancel
    // web
    planToday: 'Today', // plan.today, a button on the planner root
    extractPlaceholder: 'Paste URL here.*', // home-page.tsx input placeholder, English only
    ingredients: 'Ingredients', // recipe.ingredients
    cookMode: 'Cook mode', // recipe.cook
    addToPlan: 'Add to plan', // recipe.plan
    planDate: 'Date', // plan.date
    // The heading is CSS uppercase; the WebView may report either case.
    inCartOne: '(?i)In the cart \\(1\\)', // shopping.inCart_one
    timerChip: '3 min', // time.m_other, for the seeded 3-minute step
    timerPause: 'Pause', // timers.pause
    timerDismiss: 'Dismiss', // timers.dismiss
    cookExit: 'Exit cook mode', // cook.exit
  },
  he: {
    pickerTitle: 'חיבור לשרת שלך',
    addressLabel: 'כתובת השרת',
    addressInvalid: 'יש להזין כתובת שרת תקינה ב־HTTP או ב־HTTPS\\.',
    httpWarning: 'השרת משתמש ב־HTTP\\..*',
    connect: 'התחברות',
    unreachable: 'לא ניתן לבדוק את השרת',
    notRecognized: 'השרת לא זוהה',
    tooOld: 'נדרש עדכון לשרת או שהכתובת שגויה',
    signInTitle: 'כניסה לשרת שלך',
    username: 'שם משתמש',
    password: 'סיסמה',
    signIn: 'כניסה',
    invalidCredentials: 'שם המשתמש או הסיסמה שגויים\\.',
    navBack: 'חזרה',
    moreTasks: 'משימות',
    moreImport: 'ייבוא',
    moreCookLog: 'יומן בישול',
    moreSettings: 'הגדרות',
    moreServerAccount: 'שרת וחשבון',
    moreAppearance: 'מראה',
    moreLanguage: 'שפה',
    signOut: 'התנתקות',
    signOutTitle: 'להתנתק\\?',
    signOutBody: 'כדי להשתמש בשרת הזה צריך יהיה להתחבר שוב.*',
    exactAlarmTitle: 'צלצול טיימרים בזמן',
    exactAlarmLater: 'לא עכשיו',
    shareTitle: 'לייבא את המתכון\\?',
    shareImport: 'ייבוא',
    cancel: 'ביטול',
    planToday: 'היום',
    extractPlaceholder: 'Paste URL here.*',
    ingredients: 'מצרכים',
    cookMode: 'מצב בישול',
    addToPlan: 'הוספה לתכנון',
    planDate: 'תאריך',
    inCartOne: 'בעגלה \\(1\\)',
    timerChip: '3 דק׳',
    timerPause: 'השהיה',
    timerDismiss: 'סגירה',
    cookExit: 'יציאה ממצב בישול',
  },
}

if (!strings[locale]) throw new Error('LOCALE must be en or he, got ' + locale)

output.s = strings[locale]
output.cfg = {
  locale: locale,
  server: pick(typeof SERVER_URL === 'undefined' ? undefined : SERVER_URL, 'http://10.0.2.2:5006'),
  username: pick(typeof USERNAME === 'undefined' ? undefined : USERNAME, 'maestro'),
  password: pick(typeof PASSWORD === 'undefined' ? undefined : PASSWORD, 'maestro-smoke-pass'),
  // Seeded data (mobile/maestro/ci/seed.py). Names stay English in both runs.
  recipe: pick(typeof RECIPE_NAME === 'undefined' ? undefined : RECIPE_NAME, 'Maestro soup'),
  item: pick(typeof SHOPPING_ITEM === 'undefined' ? undefined : SHOPPING_ITEM, 'Maestro lemons'),
  shareUrl: pick(typeof SHARE_URL === 'undefined' ? undefined : SHARE_URL, 'https://example.com/maestro-share'),
}
output.cfg.insecure = output.cfg.server.indexOf('http://') === 0
