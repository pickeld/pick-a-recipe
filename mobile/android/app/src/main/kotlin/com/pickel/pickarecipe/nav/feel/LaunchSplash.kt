package com.pickel.pickarecipe.nav.feel

import com.pickel.pickarecipe.launch.LaunchState

/** Startup states with nothing worth showing yet: the splash covers them, a stored session's check included. */
fun LaunchState.waitsBehindSplash(): Boolean = when (this) {
    LaunchState.Reading, is LaunchState.Checking, is LaunchState.Ready -> true
    is LaunchState.Working -> !signingOut
    is LaunchState.Picker, LaunchState.Saving, is LaunchState.Blocked,
    is LaunchState.ConfirmServerChange, is LaunchState.ConfirmSignOut, is LaunchState.SignIn, is LaunchState.Browser,
    -> false
}

/**
 * The system splash's keep-on-screen condition. Once startup shows its own
 * UI the launch budget ends, so MainActivity's cover starts a fresh one.
 */
fun keepSplash(state: LaunchState, hold: SplashHold, now: Long): Boolean {
    if (!state.waitsBehindSplash()) hold.release()
    return hold.holding(now)
}
