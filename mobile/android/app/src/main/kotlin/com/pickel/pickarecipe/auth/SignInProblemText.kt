package com.pickel.pickarecipe.auth

import androidx.annotation.StringRes
import com.pickel.pickarecipe.R

/** The localized copy for [this]; provider codes and descriptions are never interpolated. */
@StringRes
fun CallbackProblem.messageRes(): Int = when (this) {
    CallbackProblem.NotAuthorized -> R.string.auth_not_authorized
    CallbackProblem.Unavailable -> R.string.auth_unavailable_body
    CallbackProblem.ProviderUnreachable -> R.string.auth_provider_unreachable
    CallbackProblem.Incomplete -> R.string.auth_sign_in_incomplete
    CallbackProblem.Cancelled -> R.string.auth_browser_cancelled
    CallbackProblem.Failed -> R.string.auth_sign_in_failed
    CallbackProblem.BrowserUnavailable -> R.string.auth_browser_unavailable
}
