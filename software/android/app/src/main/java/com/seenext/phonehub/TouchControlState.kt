package com.seenext.phonehub

/** Explicit gestures from the dedicated touch C3; retries never reopen the mic. */
class TouchControlState {
    var enabled = true; private set
    var epoch = 0L; private set
    var bootId = ""; private set
    var seq = -1L; private set
    var action = ""; private set
    var preciseActive = false; private set
    fun setPrecise(value: Boolean) {
        if (preciseActive != value || !value) epoch++
        preciseActive = value
    }
    fun accept(boot: String, next: Long, kind: String, working: Boolean, age: Long): String? {
        require(boot.isNotBlank() && boot.length <= 64 && next >= 0 && age >= 0)
        require(kind in setOf("state", "power_on", "power_off", "voice_start", "voice_stop", "precise_start", "precise_cancel", "precise_toggle"))
        if (boot == bootId && next <= seq) return null
        val known = boot == bootId
        bootId = boot; seq = next; action = kind
        if (kind != "voice_stop" && kind != "precise_cancel" && age > 3000) return null
        if (enabled != working) { enabled = working; epoch++ }
        if (!working) { if (preciseActive) setPrecise(false); return "power_off" }
        if (kind == "precise_start") {
            if (!known || age > 1500) return null
            setPrecise(true)
            return kind
        }
        if (kind == "precise_cancel") {
            setPrecise(false)
            return kind
        }
        if (kind == "precise_toggle") {
            if (!known || age > 1500) return null
            val next = !preciseActive
            setPrecise(next)
            return if (next) "precise_start" else "precise_cancel"
        }
        if (kind == "voice_start") return if (known && age <= 1500) kind else null
        if (kind == "voice_stop") return kind
        return "power_on"
    }
}
