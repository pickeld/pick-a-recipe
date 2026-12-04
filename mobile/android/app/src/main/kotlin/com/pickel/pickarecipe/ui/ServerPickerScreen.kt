package com.pickel.pickarecipe.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.LocalTextStyle
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.error
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.style.TextDirection
import androidx.compose.ui.unit.dp
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.server.isInsecureServerUrl
import com.pickel.pickarecipe.server.normaliseServerUrl

/** [onCancel], when a saved server exists, goes back to it. */
@Composable
fun ServerPickerScreen(
    initial: String,
    invalid: Boolean,
    subPath: Boolean,
    onConnect: (String) -> Unit,
    onCancel: (() -> Unit)? = null,
) {
    var text by rememberSaveable(initial) { mutableStateOf(initial) }
    val insecure = normaliseServerUrl(text)?.let(::isInsecureServerUrl) == true
    // Addresses read left to right even when the layout is right to left.
    val ltr = LocalTextStyle.current.copy(textDirection = TextDirection.Ltr)
    val problem = when {
        invalid -> stringResource(R.string.server_address_invalid)
        subPath -> stringResource(R.string.server_address_sub_path)
        else -> null
    }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text(
            stringResource(R.string.server_picker_title),
            Modifier.semantics { heading() },
            style = MaterialTheme.typography.headlineSmall,
        )
        OutlinedTextField(
            value = text,
            onValueChange = { text = it },
            // PAR-042: the field's error is the real message, not Material's English "Invalid input". Its change on
            // submit is what TalkBack announces ("Error: …"), so the supporting text is not read a second time.
            modifier = Modifier.fillMaxWidth().then(if (problem != null) Modifier.semantics { error(problem) } else Modifier),
            textStyle = ltr,
            label = { Text(stringResource(R.string.server_address_label)) },
            placeholder = { Text(stringResource(R.string.server_address_example), style = ltr) },
            supportingText = problem?.let { { Text(it, Modifier.clearAndSetSemantics {}) } },
            isError = problem != null,
            singleLine = true,
            keyboardOptions = KeyboardOptions(
                autoCorrectEnabled = false,
                keyboardType = KeyboardType.Uri,
                imeAction = ImeAction.Go,
            ),
            keyboardActions = KeyboardActions(onGo = { onConnect(text) }),
        )
        if (insecure) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(painterResource(R.drawable.ic_lock_open), contentDescription = null)
                Text(stringResource(R.string.server_http_warning), style = MaterialTheme.typography.bodyMedium)
            }
        }
        Row(Modifier.align(Alignment.End), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            onCancel?.let { OutlinedButton(it) { Text(stringResource(R.string.auth_cancel)) } }
            Button(onClick = { onConnect(text) }) { Text(stringResource(R.string.server_connect)) }
        }
    }
}
