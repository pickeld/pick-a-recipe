package com.pickel.pickarecipe.locale

import android.content.Context
import android.content.res.Configuration
import android.os.LocaleList
import androidx.annotation.StringRes
import androidx.appcompat.app.AppCompatDelegate
import androidx.core.app.LocaleManagerCompat
import androidx.core.os.ConfigurationCompat
import androidx.core.os.LocaleListCompat
import com.pickel.pickarecipe.R

/** The web's languages: `lang` and `dir` of the bridge's `language` and `localeChanged` events. */
enum class AppLanguage(val code: String, val dir: String) {
    English("en", "ltr"),
    Hebrew("he", "rtl"),
    ;

    companion object {
        /** [code] as the web writes it, or null for anything else. */
        fun ofCode(code: String?): AppLanguage? = entries.firstOrNull { it.code == code }

        /** The language of one BCP 47 tag, or null when the app has no strings for it. Android may still write Hebrew as `iw`. */
        fun ofTag(tag: String): AppLanguage? = when (tag.trim().substringBefore('-').substringBefore('_').lowercase()) {
            "en" -> English
            "he", "iw" -> Hebrew
            else -> null
        }

        /**
         * The language the app's resources resolve to for [tags], a comma-separated preference list as
         * `LocaleListCompat.toLanguageTags()` writes it: the first one the app has strings for, else English,
         * the unqualified resources (`resources.properties`).
         */
        fun resolve(tags: String): AppLanguage = tags.split(',').firstNotNullOfOrNull(::ofTag) ?: English
    }
}

/** More > Language below API 33. */
enum class LanguageChoice(val tag: String, @param:StringRes val label: Int) {
    System("", R.string.more_language_system),
    English("en", R.string.language_english),
    Hebrew("he", R.string.language_hebrew),
    ;

    companion object {
        /** The choice the app's stored locales [tags] stand for: none, or one the app does not ship, is System. */
        fun of(tags: String): LanguageChoice = when (tags.split(',').firstOrNull()?.let(AppLanguage::ofTag)) {
            AppLanguage.English -> English
            AppLanguage.Hebrew -> Hebrew
            null -> System
        }
    }
}

/**
 * P1-9: the app's own language. The system owns it on API 33+ (`LocaleManager`, which AppCompat calls);
 * below that, AppCompat stores it (`autoStoreLocales`) and applies it to every AppCompat activity.
 * Either way a change recreates the activities, as the system does for any locale change.
 */
object AppLocales {
    fun choice(): LanguageChoice = LanguageChoice.of(AppCompatDelegate.getApplicationLocales().toLanguageTags())

    fun choose(choice: LanguageChoice) = AppCompatDelegate.setApplicationLocales(LocaleListCompat.forLanguageTags(choice.tag))

    /** The language [context]'s resources show, which is the one the web should show too. */
    fun current(context: Context): AppLanguage =
        AppLanguage.resolve(ConfigurationCompat.getLocales(context.resources.configuration).toLanguageTags())

    /**
     * The app's language without an activity, for the handoff's `?lang=` (P1-9): the app's own pick
     * (LocaleManager on 33+, AppCompat's store below), else the system's list.
     */
    fun forWeb(): AppLanguage = AppLanguage.resolve(
        AppCompatDelegate.getApplicationLocales().takeUnless { it.isEmpty }?.toLanguageTags()
            ?: LocaleListCompat.getAdjustedDefault().toLanguageTags(),
    )

    /**
     * [context] in the app's own language, for text built outside an activity (a service's
     * notification, a receiver's). Only an AppCompat activity is sure to get it: below API 33
     * AppCompat applies it to its activities alone, so a service's resources carry it only by
     * the side effect of one being alive. AppCompatDelegate's getter needs a live activity too;
     * LocaleManagerCompat reads the system's record (33+) or AppCompat's stored file. [context]
     * itself when the app follows the system or the record can't be read.
     */
    fun localized(context: Context): Context {
        val tags = try {
            LocaleManagerCompat.getApplicationLocales(context).takeUnless { it.isEmpty }?.toLanguageTags()
        } catch (e: RuntimeException) {
            null
        } ?: return context
        val config = Configuration(context.resources.configuration)
        if (ConfigurationCompat.getLocales(config).toLanguageTags() == tags) return context
        config.setLocales(LocaleList.forLanguageTags(tags))
        return context.createConfigurationContext(config)
    }
}
