package com.pickel.pickarecipe.session

/**
 * P1-9: [next] with `lang=[lang]` as its only `lang` parameter, so the web's first load starts in the app's
 * language (`?lang=` beats everything there). A `next` that already carries one, as a path remembered from
 * an earlier handoff can, keeps a single `lang`. Null [lang] leaves [next] unchanged.
 */
fun withLang(next: String, lang: String?): String {
    if (lang == null) return next
    val fragment = next.indexOf('#').let { if (it < 0) "" else next.substring(it) }
    val rest = next.removeSuffix(fragment)
    val params = rest.substringAfter('?', "").split('&').filter { it.isNotEmpty() && it.substringBefore('=') != "lang" }
    return rest.substringBefore('?') + "?" + (params + "lang=$lang").joinToString("&") + fragment
}
