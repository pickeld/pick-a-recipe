package com.pickel.pickarecipe.ui

import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.dp
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.launch.BlockReason

/** Title and body for each blocking reason. */
fun BlockReason.messages(): Pair<Int, Int> = when (this) {
    BlockReason.StorageRead, BlockReason.StorageWrite -> R.string.startup_storage_title to R.string.startup_storage_body
    BlockReason.Unreachable -> R.string.startup_unreachable_title to R.string.startup_unreachable_body
    BlockReason.Tls -> R.string.startup_unreachable_title to R.string.startup_tls_body
    BlockReason.ServerTooOld -> R.string.startup_old_server_title to R.string.startup_old_server_body
    BlockReason.NotRecognized -> R.string.startup_not_recognized_title to R.string.startup_not_recognized_body
    BlockReason.UpdateApp -> R.string.startup_update_app_title to R.string.startup_update_app_body
    BlockReason.UpdateServer -> R.string.startup_update_server_title to R.string.startup_update_server_body
    BlockReason.WebView -> R.string.startup_webview_title to R.string.startup_webview_body
    BlockReason.MobileAuthUnavailable -> R.string.auth_unavailable_title to R.string.auth_unavailable_body
    BlockReason.NoAuthMethods -> R.string.auth_unavailable_title to R.string.auth_no_methods
    BlockReason.AuthStorage -> R.string.auth_storage_title to R.string.auth_storage_body
}

/** One screen for progress and for every startup gate: a message and its actions. */
@Composable
fun BlockingScreen(
    @StringRes title: Int?,
    @StringRes body: Int,
    progress: Boolean = false,
    address: String? = null,
    actions: @Composable ColumnScope.() -> Unit = {},
) {
    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        if (progress) CircularProgressIndicator()
        title?.let { Text(stringResource(it), style = MaterialTheme.typography.headlineSmall, textAlign = TextAlign.Center) }
        Text(stringResource(body), style = MaterialTheme.typography.bodyLarge, textAlign = TextAlign.Center)
        // Addresses read left to right even when the layout is right to left.
        address?.let {
            Text(
                it,
                style = MaterialTheme.typography.bodyMedium.copy(textDirection = TextDirection.Ltr),
                textAlign = TextAlign.Center,
            )
        }
        actions()
    }
}
