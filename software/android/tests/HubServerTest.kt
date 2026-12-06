package com.seenext.phonehub

import android.content.res.AssetManager
import org.json.JSONObject

fun main() {
    val hub = HubServer(AssetManager(), "", {}, cloudBase = "http://unused.invalid")
    val route = hub.javaClass.getDeclaredMethod("route", String::class.java, String::class.java, ByteArray::class.java, String::class.java).apply { isAccessible = true }
    fun request(method: String, path: String, body: ByteArray = byteArrayOf(), type: String = "application/json"): Pair<Int, ByteArray> {
        val raw = route.invoke(hub, method, path, body, type) as ByteArray
        val headEnd = raw.indices.first { it + 3 < raw.size && raw[it] == 13.toByte() && raw[it+1] == 10.toByte() && raw[it+2] == 13.toByte() && raw[it+3] == 10.toByte() }
        val head = String(raw, 0, headEnd)
        check(head.contains("Cache-Control: no-store"))
        return head.split(" ")[1].toInt() to raw.copyOfRange(headEnd + 4, raw.size)
    }
    fun status() = JSONObject(String(request("GET", "/status").second))
    fun button(boot: String, seq: Long, down: Boolean, presses: Long, age: Long = 0): Int = request("POST", "/button", """{"boot_id":"$boot","seq":$seq,"pressed":$down,"presses":$presses,"event_age_ms":$age}""".toByteArray()).first
    check(request("GET", "/frame.jpg").first == 404)
    check(!status().getBoolean("has_frame"))
    check(!status().getBoolean("button_fresh"))
    check(request("POST", "/frame", "bad".toByteArray()).first == 400)
    val jpeg = byteArrayOf(-1, -40, 1, 2, -1, -39)
    check(request("POST", "/frame", jpeg, "image/jpeg").first == 204)
    check(request("GET", "/frame.jpg").second.contentEquals(jpeg))
    check(status().getLong("frame_seq") == 1L)
    // Busy inference must not freeze the debugging preview.
    hub.javaClass.getDeclaredField("inflight").apply { isAccessible = true; setInt(hub, 1) }
    val second = byteArrayOf(-1, -40, 3, 4, -1, -39)
    check(request("POST", "/frame", second, "image/jpeg").first == 429)
    check(request("GET", "/frame.jpg").second.contentEquals(second))
    check(status().getLong("frame_seq") == 2L)
    check(request("POST", "/tof", "{\"mm\":842}".toByteArray()).first == 200)
    check(status().getInt("tof_mm") == 842 && status().getBoolean("tof_fresh"))
    hub.javaClass.getDeclaredField("tofAt").apply { isAccessible = true; setLong(hub, System.currentTimeMillis() - 4000) }
    check(!status().getBoolean("tof_fresh"))
    var voiceCalls = 0
    HubVoiceBridge.onPress = { voiceCalls++ }
    check(button("boot1", 0, false, 0) == 200)
    check(button("boot1", 1, true, 1) == 200 && voiceCalls == 1)
    repeat(3) { check(button("boot1", 1, true, 1) == 200) }
    check(voiceCalls == 1) // Retry and heartbeat deduplication.
    check(button("boot1", 2, false, 1) == 200 && voiceCalls == 1)
    check(button("boot1", 1, true, 1) == 200 && !status().getBoolean("button_pressed"))
    check(button("boot1", 3, true, 2, 5000) == 200 && voiceCalls == 1) // No delayed microphone activation.
    check(button("boot2", 1, true, 1) == 200 && voiceCalls == 1) // Reboot baseline.
    check(button("boot2", 2, false, 1) == 200)
    check(button("boot2", 3, true, 2) == 200 && voiceCalls == 2)
    check(button("boot2", 3, false, 2) == 200 && status().getBoolean("button_pressed"))
    check(button("boot2", -1, true, 2) == 400)
    check(request("POST", "/button", "{\"pressed\":\"true\"}".toByteArray()).first == 400)
    fun command(seq: Int, action: String, enabled: Boolean = true) = request("POST", "/control", """{"boot_id":"controls","seq":$seq,"action":"$action","enabled":$enabled,"event_age_ms":0}""".toByteArray()).first
    check(command(1, "state") == 200)
    check(command(2, "precise_start") == 202)
    check(status().getBoolean("precise_active"))
    val control = hub.javaClass.getDeclaredField("touchControl").apply { isAccessible = true }.get(hub) as TouchControlState
    val oldEpoch = control.epoch
    check(command(3, "precise_toggle") == 200)
    check(command(3, "precise_toggle") == 200) // A retried double tap must not re-enable.
    check(!status().getBoolean("precise_active") && control.epoch > oldEpoch)
    val beforeCancelledResult = JSONObject(String(request("GET", "/speech").second)).getInt("seq")
    val infer = hub.javaClass.getDeclaredMethod("infer", ByteArray::class.java, String::class.java, String::class.java, java.lang.Long.TYPE).apply { isAccessible = true }
    check(infer.invoke(hub, jpeg, "", "precise", oldEpoch) == null)
    check(JSONObject(String(request("GET", "/speech").second)).getInt("seq") == beforeCancelledResult)
    check(command(4, "precise_toggle") == 202)
    check(status().getBoolean("precise_active"))
    // Simulate a phone UI cancellation, then verify the next hardware double starts again.
    hub.javaClass.getDeclaredMethod("cancelPrecise").apply { isAccessible = true }.invoke(hub)
    check(!status().getBoolean("precise_active"))
    check(command(5, "precise_toggle") == 202 && status().getBoolean("precise_active"))
    check(command(6, "power_off", false) == 200)
    check(hub.submitSpoken("找门").toString(Charsets.UTF_8).contains("409"))
    println("PASS: preview during inference, ToF expiry, button retry/reorder/reboot/stale events, input validation")
}
