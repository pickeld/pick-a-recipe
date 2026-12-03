# Content rating and App content answers

Play Console > Policy > App content. Draft answers for the Android app.

## Content rating (IARC questionnaire)

How it works, from [Content ratings](https://support.google.com/googleplay/android-developer/answer/9859655)
(read 2026-12-03): you enter an email for IARC correspondence, pick a
category, answer the questions, and submit; the rating authorities (ESRB,
PEGI, USK, ClassInd and others, plus a generic IARC rating elsewhere) each
issue a rating. A new questionnaire is needed when content changes affect the
answers. Misrepresenting content can lead to removal.

The help page does not list the categories or the question wording; those
appear only in the console. The answers below are by topic. **Owner:** match
them to the console's wording when filling it in.

- **Owner:** questionnaire email `<support email>`.
- **Category:** the utility, productivity or reference type the console offers
  (not Game, not Social, not Entertainment). Pick-a-Recipe is a recipe tool.

| Topic | Answer | Why |
|---|---|---|
| Violence, blood, fear | No | Recipes and cooking only. |
| Sexual content, nudity | No | |
| Crude humor, profanity | No | No such content is written by the app. |
| Gambling, simulated gambling | No | |
| Drugs, alcohol, tobacco | No (to check) | The app does not depict or promote them. A user's recipes may list wine or beer as an ingredient; that is user content, covered below. **Owner:** if the console asks about references to alcohol in user content, answer Yes. |
| Users can interact or exchange content | **Yes** (recommended) | Recipes in a server's library are visible to every user of that server, and a share link (`/s/:token`) lets anyone with the link view one recipe, read only. There is no chat, no profile, no messaging. Alternative: No, arguing the server is private to a household. Recommended against: a share link is public to whoever holds it. |
| Shares the user's location | No | The app has no location permission. |
| Digital purchases | No | Free, no in-app purchases. |
| Unrestricted internet access (web browser) | No | The WebView loads only the user's server; other links open in the system browser. |
| Generated content (AI) | Answer truthfully if asked | Extraction and Sous Chef produce text with the server's AI provider. See the note below. |

**Expected rating:** the lowest band at each authority (ESRB Everyone,
PEGI 3, USK 0), with a "Users Interact" or similar note if the interaction
answer is Yes. Confirm on the console's Summary page; Google notes the shown
rating may differ.

**AI-generated content.** [Understanding Google Play's AI-Generated Content policy](https://support.google.com/googleplay/android-developer/answer/14094294)
(read 2026-12-03) puts in scope text-to-text chatbots where the chat "is a
central feature of the app", AI image generators, and AI voice or video of
real people. It leaves out, "at this time", productivity apps that use AI to
improve an existing feature. Extraction turns a video or page into a recipe,
and Sous Chef suggests recipes from the user's own library; neither is a
central chatbot. **Recommended:** treat the app as out of scope. **To check:**
the [AI-Generated Content policy](https://support.google.com/googleplay/android-developer/answer/13985936)
asks in-scope apps for in-app reporting or flagging of offensive output; if
Sous Chef grows into a free-form chat, add that first.

## Target audience and content

From [Target audience and content](https://support.google.com/googleplay/android-developer/answer/9867159)
(read 2026-12-03): pick one or more age groups (5 and under, 6-8, 9-12, 13-15,
16-17, 18 and over). Any group under 13 brings in the Families policy.

- **Target age: 18 and over** (recommended). Accounts come from an adult
  running a server, and the app is not designed for children. Choosing only
  18 and over can also turn on Restrict Minor Access.
  Alternative: 13-15, 16-17 and 18 and over, to allow teenagers in a
  household. Both avoid the Families policy.
- **Appeals to children:** No. Keep the icon, feature graphic and screenshots
  free of cartoon characters or child-oriented art, which Google says can
  lead to rejection.

## Other App content declarations

| Declaration | Answer | Notes |
|---|---|---|
| Privacy policy | URL of the hosted [privacy-policy.md](privacy-policy.md) | **Owner:** host it first. Required before Target audience. |
| Ads | No, the app contains no ads | |
| App access (sign-in details) | Restricted: give instructions | Reviewers cannot use the app without a server. **Owner:** run a demo server reachable from the internet over HTTPS, create a review account with sample recipes, and enter the server address, username and password under "Sign-in details" ([App access](https://support.google.com/googleplay/android-developer/answer/9859455)). Keep it running while reviews are open. |
| Content rating | Above | |
| Target audience | Above | |
| Data safety | [data-safety.md](data-safety.md) | |
| Government app | No | |
| Financial features | None | |
| Health apps | None (to check) | Nutrition estimates are informational only. **To check:** whether the console's health list counts nutrition information; if it does, declare it as such and nothing more. |
| News app | No | |

**Owner:** submit the questionnaire and each declaration in Play Console.
