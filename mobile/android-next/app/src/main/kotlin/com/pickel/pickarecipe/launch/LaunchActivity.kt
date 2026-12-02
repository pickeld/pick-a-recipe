package com.pickel.pickarecipe.launch

import android.annotation.SuppressLint
import android.content.Intent
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.core.splashscreen.SplashScreen.Companion.installSplashScreen
import com.pickel.pickarecipe.main.MainActivity

/** Owns startup. Later cards add server selection and sign-in before the handoff. */
@SuppressLint("CustomSplashScreen") // Installs the system splash; draws none of its own.
class LaunchActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        installSplashScreen()
        super.onCreate(savedInstanceState)
        startActivity(Intent(this, MainActivity::class.java))
        finish()
    }
}
