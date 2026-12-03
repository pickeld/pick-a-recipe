// Locale strings and run settings for every flow. Loaded by common/setup.yaml.
// Values are Maestro text selectors, so they are regular expressions: escape
// ( ) . ? + * [ ] when a string contains them.
//
// Sources:
//   native  mobile/android-next/app/src/main/res/values{,-iw}/strings.xml
//   web     ui/frontend/src/locales/{en,he}.ts (key named on each line)
// Entries marked "VERIFY after P1-3" name screens that do not exist yet.

/** The value passed with `maestro test -e NAME=...`, or the fallback. */
function pick(value, fallback) {
  return value === undefined || value === null || value === '' ? fallback : String(value)
}

// typeof is safe on a name the CLI never defined.
var locale = pick(typeof LOCALE === 'undefined' ? undefined : LOCALE, 'en')

var strings = {
  en: {
    // native, server picker and startup (P1-1b)
    pickerTitle: 'Connect to your server',
    addressLabel: 'Server address',
    addressInvalid: 'Enter a valid HTTP or HTTPS server address\\.',
    httpWarning: 'This server uses HTTP\\..*',
    connect: 'Connect',
    unreachable: 'Could not check the server',
    notRecognized: 'Server not recognized',
    tooOld: 'Server update needed or wrong address',
    // web
    planToday: 'Today', // plan.today, a button on the planner root
    extractPlaceholder: 'Paste URL here.*', // home-page.tsx, English only
    ingredients: 'Ingredients', // recipe.ingredients
    cookMode: 'Cook mode', // recipe.cook
    addToPlan: 'Add to plan', // recipe.plan
    planDate: 'Date', // plan.date
    inCartOne: 'In the cart \\(1\\)', // shopping.inCart_one
    timerChip: '3 min', // time.m_other, for the seeded 3-minute step
    timerPause: 'Pause', // timers.pause
    timerDismiss: 'Dismiss', // timers.dismiss
    cookExit: 'Exit cook mode', // cook.exit
    // VERIFY after P1-3: native More screen labels; the card names these rows.
    moreTasks: 'Tasks', // nav.tasks
    moreImport: 'Import', // nav.import
    moreCookLog: 'Cook log', // nav.cookLog
    moreSettings: 'Settings', // nav.settings
    moreSignOut: 'Log out', // nav.logout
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
    // VERIFY after P1-3: native More screen labels.
    moreTasks: 'משימות',
    moreImport: 'ייבוא',
    moreCookLog: 'יומן בישול',
    moreSettings: 'הגדרות',
    moreSignOut: 'התנתקות',
  },
}

if (!strings[locale]) throw new Error('LOCALE must be en or he, got ' + locale)

output.s = strings[locale]
output.cfg = {
  locale: locale,
  server: pick(typeof SERVER_URL === 'undefined' ? undefined : SERVER_URL, 'http://10.0.2.2:5006'),
  username: pick(typeof USERNAME === 'undefined' ? undefined : USERNAME, 'maestro'),
  password: pick(typeof PASSWORD === 'undefined' ? undefined : PASSWORD, 'maestro-smoke-pass'),
  // Seeded data, see README "Seed the server". Names stay English in both runs.
  recipe: pick(typeof RECIPE_NAME === 'undefined' ? undefined : RECIPE_NAME, 'Maestro soup'),
  item: pick(typeof SHOPPING_ITEM === 'undefined' ? undefined : SHOPPING_ITEM, 'Maestro lemons'),
  shareUrl: pick(typeof SHARE_URL === 'undefined' ? undefined : SHARE_URL, 'https://example.com/maestro-share'),
}
output.cfg.insecure = output.cfg.server.indexOf('http://') === 0
