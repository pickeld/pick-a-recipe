package com.pickel.pickarecipe.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.text.input.InputTransformation
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.TextFieldState
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedSecureTextField
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.autofill.ContentType
import androidx.compose.ui.platform.LocalAutofillManager
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentType
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.dp
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.auth.messageRes
import com.pickel.pickarecipe.launch.LaunchState
import com.pickel.pickarecipe.launch.SignInProblem
import com.pickel.pickarecipe.server.isInsecureServerUrl
import kotlinx.coroutines.flow.Flow

private fun SignInProblem.message() = when (this) {
    SignInProblem.RestoreFailed -> R.string.auth_restore_failed
    SignInProblem.InvalidCredentials -> R.string.auth_invalid_credentials
    SignInProblem.SsoOnly -> R.string.auth_sso_only
    SignInProblem.SetupRequired -> R.string.auth_setup_required
    SignInProblem.SetupOpenFailed -> R.string.auth_setup_open_failed
    SignInProblem.RateLimited -> R.string.auth_rate_limited
    SignInProblem.Unavailable -> R.string.auth_unavailable_body
    SignInProblem.Failed -> R.string.auth_sign_in_failed
}

/**
 * The sign-in form. [autofill] commits (true) or cancels (false) the Autofill
 * context; the form stays up while a submit runs, so a commit lands before it
 * leaves. The password fields show when the server offers local sign-in;
 * [onSso] is the browser sign-in, shown when it offers OIDC.
 */
@Composable
fun SignInScreen(
    state: LaunchState.SignIn,
    autofill: Flow<Boolean>,
    onSubmit: (String, String) -> Unit,
    onRetry: () -> Unit,
    onOpenSetup: () -> Unit,
    onChangeServer: () -> Unit,
    onSso: (() -> Unit)?,
    onDismissNote: () -> Unit = {},
) {
    val autofillManager = LocalAutofillManager.current
    LaunchedEffect(autofill, autofillManager) {
        autofill.collect { commit -> if (commit) autofillManager?.commit() else autofillManager?.cancel() }
    }
    val username = rememberTextFieldState()
    // Not saveable: the password never reaches the saved instance state.
    val password = remember { TextFieldState() }
    val submit = { onSubmit(username.text.toString(), password.text.toString()) }
    val canSubmit = !state.busy && !state.locked
    // Edits are reverted rather than the fields disabled, so they stay in the Autofill context while a submit runs.
    val keepWhileBusy = if (state.busy) InputTransformation { revertAllChanges() } else null

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text(stringResource(R.string.auth_sign_in_title), style = MaterialTheme.typography.headlineSmall)
        // Addresses read left to right even when the layout is right to left.
        Text(state.baseUrl, style = MaterialTheme.typography.bodyMedium.copy(textDirection = TextDirection.Ltr))
        if (state.upgraded) {
            Text(stringResource(R.string.upgrade_sign_in_again), style = MaterialTheme.typography.bodyMedium)
            TextButton(onDismissNote) { Text(stringResource(R.string.toast_dismiss)) }
        }
        if (isInsecureServerUrl(state.baseUrl)) {
            Text(stringResource(R.string.server_http_warning), style = MaterialTheme.typography.bodyMedium)
        }
        if (state.options.localAuth) {
            OutlinedTextField(
                state = username,
                modifier = Modifier.fillMaxWidth().semantics { contentType = ContentType.Username },
                inputTransformation = keepWhileBusy,
                label = { Text(stringResource(R.string.auth_username)) },
                lineLimits = TextFieldLineLimits.SingleLine,
                keyboardOptions = KeyboardOptions(autoCorrectEnabled = false, imeAction = ImeAction.Next),
            )
            OutlinedSecureTextField(
                state = password,
                modifier = Modifier.fillMaxWidth().semantics { contentType = ContentType.Password },
                inputTransformation = keepWhileBusy,
                label = { Text(stringResource(R.string.auth_password)) },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, imeAction = ImeAction.Done),
                onKeyboardAction = { if (canSubmit) submit() },
            )
        }
        state.problem?.let { problem ->
            // A 429's own text is shown as the server sent it, untranslated.
            val text = state.serverText.takeIf { problem == SignInProblem.RateLimited } ?: stringResource(problem.message())
            Text(text, color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
        }
        state.ssoProblem?.let { problem ->
            Text(stringResource(problem.messageRes()), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
        }
        if (state.busy) {
            CircularProgressIndicator()
            Text(stringResource(R.string.auth_signing_in))
        }
        if (state.options.localAuth) {
            Button(submit, Modifier.fillMaxWidth(), enabled = canSubmit) { Text(stringResource(R.string.auth_sign_in)) }
        }
        if (state.options.oidc && onSso != null) {
            val label = state.ssoName?.let { stringResource(R.string.auth_sso_continue_named, it) } ?: stringResource(R.string.auth_sso_continue)
            if (state.options.localAuth) {
                OutlinedButton(onSso, Modifier.fillMaxWidth(), enabled = !state.busy) { Text(label) }
            } else {
                Button(onSso, Modifier.fillMaxWidth(), enabled = !state.busy) { Text(label) }
            }
        }
        if (state.problem == SignInProblem.SetupRequired || state.problem == SignInProblem.SetupOpenFailed) {
            OutlinedButton(onOpenSetup) { Text(stringResource(R.string.auth_open_setup)) }
        }
        if (state.canRetry) OutlinedButton(onRetry, enabled = !state.busy) { Text(stringResource(R.string.startup_retry)) }
        OutlinedButton(onChangeServer, enabled = !state.busy) { Text(stringResource(R.string.startup_change_server)) }
    }
}
