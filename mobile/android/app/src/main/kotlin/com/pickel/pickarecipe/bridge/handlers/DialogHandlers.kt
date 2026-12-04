package com.pickel.pickarecipe.bridge.handlers

import android.app.Dialog
import android.content.DialogInterface
import android.os.Handler
import android.os.Looper
import androidx.fragment.app.FragmentActivity
import com.google.android.material.color.MaterialColors
import com.google.android.material.dialog.MaterialAlertDialogBuilder
import com.pickel.pickarecipe.bridge.BridgeContext
import com.pickel.pickarecipe.bridge.BridgeHandler
import com.pickel.pickarecipe.bridge.BridgeReply
import com.pickel.pickarecipe.bridge.Envelope
import kotlinx.serialization.json.JsonObject

/**
 * `alert.confirm`, `menu.show` and `select.show`: the dialog shows at once over
 * the asking page, and the reply carries the user's choice when it closes,
 * dismissal included. The page waits [USER_CHOICE_TIMEOUT_MS]
 * (`USER_CHOICE_TIMEOUT_MS` in `chrome.ts`); a dialog still open by then
 * closes, since the page has stopped waiting.
 */
object DialogHandlers {
    const val USER_CHOICE_TIMEOUT_MS = 10 * 60 * 1000L

    val confirm = BridgeHandler { request, context, reply ->
        val spec = ConfirmSpec.parse(request.data) ?: return@BridgeHandler reply.error("invalid")
        present(context, reply, ConfirmSpec.reply(false)) { activity, done ->
            var confirmed = false
            MaterialAlertDialogBuilder(activity)
                .setTitle(spec.title)
                .apply { spec.message?.let { setMessage(it) } }
                .setPositiveButton(spec.confirmLabel) { _, _ -> confirmed = true }
                .setNegativeButton(spec.cancelLabel, null)
                .setOnDismissListener { done(ConfirmSpec.reply(confirmed)) }
                .show()
                .also { dialog ->
                    if (spec.destructive) {
                        val button = dialog.getButton(DialogInterface.BUTTON_POSITIVE)
                        button.setTextColor(MaterialColors.getColor(button, androidx.appcompat.R.attr.colorError))
                    }
                }
        }
    }

    val menu = choice(ChoiceSpec::menu)
    val select = choice(ChoiceSpec::select)

    private fun choice(parse: (JsonObject) -> ChoiceSpec?) = BridgeHandler { request: Envelope, context, reply ->
        val spec = parse(request.data) ?: return@BridgeHandler reply.error("invalid")
        present(context, reply, spec.reply(null)) { activity, done ->
            ChoiceSheet.show(activity, spec) { chosen -> done(spec.reply(chosen)) }
        }
    }

    /**
     * Shows [show]'s dialog over a page on screen. A page off screen, or an
     * activity that can't show a dialog now, gets [dismissed] at once. The
     * dialog closes with the asking document, and then nothing replies.
     */
    private fun present(
        context: BridgeContext,
        reply: BridgeReply,
        dismissed: JsonObject,
        show: (FragmentActivity, (JsonObject) -> Unit) -> Dialog,
    ) {
        val activity = context.activity
        if (!context.visible || activity.isFinishing || activity.isDestroyed || activity.supportFragmentManager.isStateSaved) {
            return reply.send(dismissed)
        }
        val main = Handler(Looper.getMainLooper())
        var dialog: Dialog? = null
        var gone = false
        val expire = Runnable { dialog?.dismiss() }
        // QA bug E: a renderer crash or a new document closes the dialog; its choice reaches no page.
        val forget = context.onDocumentGone {
            gone = true
            main.removeCallbacks(expire)
            dialog?.dismiss()
        }
        dialog = show(activity) { data ->
            main.removeCallbacks(expire)
            forget()
            if (!gone) reply.send(data)
        }
        main.postDelayed(expire, USER_CHOICE_TIMEOUT_MS)
    }
}
