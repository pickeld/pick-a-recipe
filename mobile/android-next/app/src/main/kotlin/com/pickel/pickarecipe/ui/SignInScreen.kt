package com.pickel.pickarecipe.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.dp
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.launch.LaunchState
import com.pickel.pickarecipe.launch.SignInProblem
import com.pickel.pickarecipe.server.isInsecureServerUrl

private fun SignInProblem.message() = when (this) {
    SignInProblem.RestoreFailed -> R.string.auth_restore_failed
}

/** The sign-in screen. The password form arrives in the next change of this stack. */
@Composable
fun SignInScreen(state: LaunchState.SignIn, onRetry: () -> Unit, onChangeServer: () -> Unit) {
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text(stringResource(R.string.auth_sign_in_title), style = MaterialTheme.typography.headlineSmall)
        // Addresses read left to right even when the layout is right to left.
        Text(state.baseUrl, style = MaterialTheme.typography.bodyMedium.copy(textDirection = TextDirection.Ltr))
        if (isInsecureServerUrl(state.baseUrl)) {
            Text(stringResource(R.string.server_http_warning), style = MaterialTheme.typography.bodyMedium)
        }
        state.problem?.let { problem ->
            Text(stringResource(problem.message()), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium)
        }
        if (state.canRetry) OutlinedButton(onRetry) { Text(stringResource(R.string.startup_retry)) }
        OutlinedButton(onChangeServer) { Text(stringResource(R.string.startup_change_server)) }
    }
}
