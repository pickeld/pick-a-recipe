package com.pickel.pickarecipe.main

import android.content.Context
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import com.pickel.pickarecipe.R
import com.pickel.pickarecipe.launch.LaunchActivity
import com.pickel.pickarecipe.ui.theme.PickARecipeTheme

/** Placeholder until P1-3 hosts the web app at the server LaunchActivity checked. */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        if (intent.getStringExtra(EXTRA_BASE_URL) == null) {
            startActivity(Intent(this, LaunchActivity::class.java))
            finish()
            return
        }
        setContent {
            PickARecipeTheme {
                Surface(Modifier.fillMaxSize()) {
                    Box(
                        Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            stringResource(R.string.main_placeholder),
                            style = MaterialTheme.typography.bodyLarge,
                            textAlign = TextAlign.Center,
                        )
                    }
                }
            }
        }
    }

    companion object {
        private const val EXTRA_BASE_URL = "com.pickel.pickarecipe.extra.BASE_URL"

        fun intent(context: Context, baseUrl: String): Intent =
            Intent(context, MainActivity::class.java).putExtra(EXTRA_BASE_URL, baseUrl)
    }
}
