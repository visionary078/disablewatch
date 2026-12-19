package com.seenext.phonehub

fun main() {
    val s = TouchControlState()
    check(s.accept("boot", 1, "state", true, 0) == "power_on")
    check(s.accept("boot", 2, "voice_start", true, 0) == "voice_start")
    check(s.accept("boot", 2, "voice_start", true, 0) == null)
    check(s.accept("boot", 3, "voice_stop", true, 0) == "voice_stop")
    check(s.accept("boot", 4, "power_off", false, 0) == "power_off" && !s.enabled)
    val epoch = s.epoch
    check(s.accept("boot", 5, "state", false, 0) == "power_off" && s.epoch == epoch)
    check(s.accept("boot", 6, "power_on", true, 0) == "power_on" && s.enabled && s.epoch > epoch)
    check(s.accept("boot", 5, "power_off", false, 0) == null && s.enabled)
    check(s.accept("boot", 7, "voice_start", true, 2500) == null)
    check(s.accept("restart", 1, "voice_start", true, 0) == null)
    check(s.accept("restart", 2, "state", false, 9000) == null && s.enabled)
    check(s.accept("restart", 3, "state", false, 0) == "power_off" && !s.enabled)

    // The touch C3 emits precise_toggle for a double click. The first accepted
    // toggle starts precise recognition and the next one cancels it.
    val precise = TouchControlState()
    check(precise.accept("precise-boot", 0, "state", true, 0) == "power_on")
    check(precise.accept("precise-boot", 1, "precise_toggle", true, 0) == "precise_start")
    check(precise.preciseActive)
    val preciseEpoch = precise.epoch
    check(precise.accept("precise-boot", 1, "precise_toggle", true, 0) == null)
    check(precise.preciseActive && precise.epoch == preciseEpoch)
    check(precise.accept("precise-boot", 2, "precise_toggle", true, 0) == "precise_cancel")
    check(!precise.preciseActive && precise.epoch > preciseEpoch)

    // A reboot baseline must be synchronized before a toggle can trigger work.
    val unsynced = TouchControlState()
    check(unsynced.accept("new-boot", 1, "precise_toggle", true, 0) == null)
    check(!unsynced.preciseActive)

    println("PASS: hold start/stop, retry deduplication, standby/resume, stale events, restart safety and precise double-toggle")
}
