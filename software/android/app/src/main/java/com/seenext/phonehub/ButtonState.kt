package com.seenext.phonehub

/** Called under HubServer's lock. Heartbeats and retries must not repeat voice actions. */
class ButtonState {
    var bootId = ""; private set
    var seq = -1L; private set
    var pressed = false; private set
    var presses = 0L; private set
    var seenAt = -1L; private set

    fun accept(boot: String, next: Long, down: Boolean, count: Long, eventAge: Long, now: Long): Boolean {
        require(boot.isNotBlank() && boot.length <= 64)
        require(next >= 0 && count >= 0 && count <= next && eventAge >= 0)
        if (boot == bootId && (next < seq || count < presses)) return false
        if (boot == bootId && next == seq && (down != pressed || count != presses)) return false
        val trigger = boot == bootId && count > presses && eventAge <= 1500
        bootId = boot
        seq = next
        pressed = down
        presses = count
        seenAt = now
        return trigger
    }
}
