package com.pickel.pickarecipe.launch

/**
 * P2-12: offline edits a sign-out or server switch would discard. Startup asks
 * [unsent] before either; when edits are left, the user confirms first.
 */
interface SignOutGuard {
    /** Tries to send them, bounded in time; how many are still unsent. */
    suspend fun unsent(): Int

    /** The user signed out: the offline copy goes, unsent edits included. */
    suspend fun discard()

    object None : SignOutGuard {
        override suspend fun unsent() = 0

        override suspend fun discard() = Unit
    }
}
