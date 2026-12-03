package com.pickel.pickarecipe.auth

import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/** A JCE key in memory, standing in for AndroidKeyStore on the JVM. */
class MemoryKeySlot : KeySlot {
    var current: SecretKey? = null
    var deletes = 0

    /** One entry per coming [key] call: null hands out the key, an exception is thrown as a busy keystore would. */
    val script = ArrayDeque<Exception?>()

    override fun key(): SecretKey {
        script.removeFirstOrNull()?.let { throw it }
        return current ?: KeyGenerator.getInstance("AES").apply { init(256) }.generateKey().also { current = it }
    }

    override fun delete() {
        deletes++
        current = null
    }
}
