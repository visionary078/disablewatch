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
    val mode = TouchControlState()
    mode.accept("a", 1, "state", true, 0)
    check(mode.accept("a", 2, "precise_start", true, 0) == "precise_start")
    mode.setPrecise(true)
    val started = mode.epoch
    check(mode.preciseActive)
    check(mode.accept("a", 2, "precise_start", true, 0) == null)
    check(mode.accept("a", 3, "precise_cancel", true, 0) == "precise_cancel")
    mode.setPrecise(false)
    check(!mode.preciseActive && mode.epoch > started)
    check(mode.accept("a", 4, "precise_toggle", true, 0) == "precise_toggle")
    check(mode.accept("a", 4, "precise_toggle", true, 0) == null)
    check(mode.accept("a", 5, "precise_toggle", true, 2500) == null)
    println("PASS: hold start/stop, retry deduplication, standby/resume, stale events and restart safety")
}
