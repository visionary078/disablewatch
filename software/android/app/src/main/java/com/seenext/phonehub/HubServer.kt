package com.seenext.phonehub

import android.content.res.AssetManager
import android.os.SystemClock
import org.json.JSONObject
import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.ByteArrayOutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

class HubServer(
    private val assets: AssetManager,
    private val apiKey: String,
    private val onStatus: (String) -> Unit,
    private val cloudBase: String = "",
    private val appToken: String = "",
) {
    private val running = AtomicBoolean(false)
    private val lock = Any()
    private var server: ServerSocket? = null
    private var connPool: ExecutorService? = null
    private var latest: ByteArray? = null
    private val buttonState = ButtonState()
    private val touchControl = TouchControlState()
    private var latestAt = 0L
    private var frameVersion = 0L
    private var tofMm = 0
    private var tofAt = 0L
    private var pendingSpoken = ""
    private val sessionId = java.util.UUID.randomUUID().toString()
    private var inflight = 0
    private var speak = true
    private var cameraOn = false
    private var seq = 0
    private var speech = ""
    private var decision = ""
    private var mainTask = ""
    private var risk = ""
    private var direction = ""
    private var mode = ""
    private var error = ""

    fun start() {
        if (!running.compareAndSet(false, true)) return
        val socket = ServerSocket()
        try {
            socket.reuseAddress = true
            socket.bind(InetSocketAddress("0.0.0.0", PORT))
        } catch (error: Exception) {
            running.set(false)
            try {
                socket.close()
            } catch (_: Exception) {
            }
            throw error
        }
        server = socket
        val pool = Executors.newFixedThreadPool(16)
        connPool = pool
        thread(name = "phone-hub") {
            try {
                onStatus("正在等画面。手机打开 ${PhoneAddress.glassesPage()} 说话和听。")
                while (running.get()) {
                    val client = try {
                        socket.accept()
                    } catch (_: Exception) {
                        break
                    }
                    try {
                        pool.execute {
                            try {
                                handle(client)
                            } catch (_: Exception) {
                                try {
                                    client.close()
                                } catch (_: Exception) {
                                }
                            }
                        }
                    } catch (_: Exception) {
                        try {
                            client.close()
                        } catch (_: Exception) {
                        }
                    }
                }
            } catch (error: Exception) {
                onStatus("接收中断：${error.message ?: error.javaClass.simpleName}")
            }
        }
    }

    fun stop() {
        running.set(false)
        connPool?.shutdownNow()
        connPool = null
        try {
            server?.close()
        } catch (_: Exception) {
        }
    }

    private fun handle(socket: Socket) {
        socket.use { client ->
            client.soTimeout = 8000
            val input = BufferedInputStream(client.getInputStream())
            val headerBytes = readUntilHeaderEnd(input) ?: return
            val headerText = String(headerBytes, StandardCharsets.ISO_8859_1)
            val lines = headerText.split("\r\n")
            val request = lines.firstOrNull().orEmpty().split(" ")
            val method = request.getOrElse(0) { "" }
            val path = request.getOrElse(1) { "/" }.substringBefore("?")
            val headers = parseHeaders(lines.drop(1))
            val host = headers["host"].orEmpty()
            val addr = client.inetAddress
            val localBrowser = (addr.isLoopbackAddress || addr.isSiteLocalAddress) &&
                (host.endsWith(":$PORT") || host == "localhost:$PORT" || host == "127.0.0.1:$PORT" || host == "[::1]:$PORT")
            val browserWrite = localBrowser && headers["x-seenext-web"] == "1"
            val length = headers["content-length"]?.toIntOrNull() ?: if (method == "POST") -1 else 0
            val response = when {
                length < 0 || headers.containsKey("transfer-encoding") -> text(400, "需要 Content-Length")
                path == "/cancel-precise" && !browserWrite -> text(404, "找不到")
                method == "POST" && path == "/cancel-precise" -> cancelPrecise()
                path == "/preview" && !localBrowser -> text(404, "找不到")
                (path == "/precise" || path == "/transcribe") && !browserWrite -> text(404, "找不到")
                length > MAX_BODY_BYTES -> text(413, "请求过大")
                method == "GET" && path == "/preview" -> preview(headers["if-none-match"])
                method == "POST" && path == "/precise" -> precise(readExact(input, length.coerceAtLeast(0)))
                method == "POST" && path == "/transcribe" -> transcribe(readExact(input, length.coerceAtLeast(0)))
                else -> route(method, path, readExact(input, length.coerceAtLeast(0)), headers["content-type"].orEmpty())
            }
            BufferedOutputStream(client.getOutputStream()).use { out ->
                out.write(response)
                out.flush()
            }
        }
    }

    private fun route(method: String, path: String, body: ByteArray, contentType: String): ByteArray {
        return when {
            method == "POST" && path == "/frame" -> frame(body, contentType)
            method == "POST" && path == "/tof" -> tof(body)
            method == "POST" && path == "/button" -> button(body)
            method == "POST" && path == "/control" -> control(body)
            method == "GET" && path == "/frame.jpg" -> previewJpeg()
            method == "GET" && (path == "/debug" || path == "/debug/") -> asset("debug/index.html", "text/html; charset=utf-8")
            method == "GET" && path == "/debug/app.js" -> asset("debug/app.js", "text/javascript; charset=utf-8")
            method == "GET" && path == "/debug/style.css" -> asset("debug/style.css", "text/css; charset=utf-8")
            method == "POST" && path == "/say" -> say(body)
            method == "GET" && path == "/status" -> json(200, statusJson())
            method == "GET" && path == "/speech" -> json(200, speechJson())
            method == "GET" && path == "/" -> asset("speaker/index.html", "text/html; charset=utf-8")
            method == "GET" && path == "/speaker.js" -> asset("speaker/speaker.js", "text/javascript; charset=utf-8")
            method == "GET" && path == "/speaker.css" -> asset("speaker/speaker.css", "text/css; charset=utf-8")
            else -> text(404, "找不到")
        }
    }

    private fun frame(body: ByteArray, contentType: String): ByteArray {
        val jpeg = extractJpeg(body, contentType) ?: return text(400, "需要 JPEG")
        if (jpeg.size > MAX_JPEG_BYTES) return text(400, "图片太大")
        val action = synchronized(lock) {
            latest = jpeg
            latestAt = System.nanoTime()
            frameVersion++
            if (!touchControl.enabled) return@synchronized FrameRules.STORE
            val spoken = pendingSpoken
            val decision = FrameRules.frameAction(inflight > 0, spoken.isNotEmpty(), cameraOn || touchControl.preciseActive)
            if (decision == FrameRules.DROP) return@synchronized FrameRules.DROP
            if (decision == FrameRules.STORE) return@synchronized FrameRules.STORE
            pendingSpoken = ""
            inflight += 1
            val useMode = if (spoken.isNotEmpty() || touchControl.preciseActive) "precise" else "live"
            val requestEpoch = touchControl.epoch
            thread(name = "hub-infer") { infer(jpeg, spoken, useMode, requestEpoch) }
            FrameRules.FORWARD
        }
        return when (action) {
            FrameRules.DROP -> text(429, "上一帧还在识别")
            FrameRules.STORE -> empty(204)
            else -> json(202, """{"status":"forward"}""")
        }
    }

    private fun say(body: ByteArray): ByteArray {
        val spoken = try {
            JSONObject(String(body, StandardCharsets.UTF_8)).optString("spoken_text").trim()
        } catch (_: Exception) {
            ""
        }
        if (spoken.isEmpty()) return json(400, """{"error":"没听清"}""")
        return submitSpoken(spoken)
    }

    fun submitSpoken(spoken: String): ByteArray {
        if (spoken.isBlank()) return json(400, """{"error":"没听清"}""")
        return synchronized(lock) {
            if (!touchControl.enabled) return json(409, """{"error":"设备已待机，短按镜腿恢复"}""")
            val jpeg = latest
            if (jpeg == null) {
                pendingSpoken = spoken
                json(409, """{"error":"还没看到画面"}""")
            } else {
                inflight += 1
                val requestEpoch = touchControl.epoch
                thread(name = "hub-infer") { infer(jpeg, spoken, "precise", requestEpoch) }
                json(202, """{"status":"forward"}""")
            }
        }
    }

    // Call under lock so the frame, its timestamp and version always agree.
    private fun freshFrame(): ByteArray? =
        latest?.takeIf { TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - latestAt) <= FRAME_MAX_AGE_MS }

    private fun noFreshFrame() = json(409, """{"error":"还没有新的眼镜画面，请检查连接。"}""")

    private fun preview(ifNoneMatch: String?): ByteArray = synchronized(lock) {
        val jpeg = freshFrame() ?: return@synchronized bytesResponse(
            204, "image/jpeg", ByteArray(0), mapOf("Cache-Control" to "no-store"),
        )
        val tag = "\"$sessionId-$frameVersion\""
        val headers = mapOf("Cache-Control" to "no-store", "ETag" to tag)
        if (ifNoneMatch == tag) bytesResponse(304, "image/jpeg", ByteArray(0), headers)
        else bytesResponse(200, "image/jpeg", jpeg, headers)
    }

    private fun precise(body: ByteArray): ByteArray {
        val spoken = try {
            if (body.isEmpty()) "" else JSONObject(String(body, StandardCharsets.UTF_8)).optString("spoken_text").trim()
        } catch (_: Exception) {
            return json(400, """{"error":"没有收到有效的识别请求。"}""")
        }
        val request = synchronized(lock) {
            if (!touchControl.enabled) return json(409, """{"error":"设备已待机"}""")
            val frame = freshFrame() ?: return noFreshFrame()
            if (spoken.isEmpty() && inflight > 0) {
                return json(429, """{"error":"上一段还在识别，请稍后再试。"}""")
            }
            if (spoken.isEmpty()) touchControl.setPrecise(true)
            inflight++
            frame to touchControl.epoch
        }
        return json(200, infer(request.first, spoken, "precise", request.second) ?: """{"cancelled":true}""")
    }

    private fun transcribe(wav: ByteArray): ByteArray {
        if (wav.size <= 44 || wav.size > MAX_AUDIO_BYTES ||
            String(wav, 0, 4, StandardCharsets.US_ASCII) != "RIFF" ||
            String(wav, 8, 4, StandardCharsets.US_ASCII) != "WAVE"
        ) {
            return json(400, """{"error":"录音无效，请再说一次。"}""")
        }
        return try {
            val text = if (cloudBase.startsWith("http")) {
                CloudGateway.transcribe(cloudBase, appToken, wav)
            } else {
                Xiaomi.transcribe(apiKey, wav)
            }
            if (text.isBlank()) json(400, """{"error":"没听清，请再说一次。"}""")
            else json(200, JSONObject().put("text", text).toString())
        } catch (error: Exception) {
            val message = if (error is IllegalStateException) error.message else null
            json(502, JSONObject().put("error", message ?: "语音服务未连接，请再试一次。").toString())
        }
    }

    private fun tof(body: ByteArray): ByteArray {
        val mm = parseMm(body) ?: return json(400, """{"error":"需要 1 到 8000 的毫米数"}""")
        synchronized(lock) {
            tofMm = mm
            tofAt = System.currentTimeMillis()
        }
        return json(200, """{"status":"ok","mm":$mm}""")
    }

    private fun parseMm(body: ByteArray): Int? {
        val text = String(body, StandardCharsets.UTF_8).trim()
        if (text.isEmpty()) return null
        val raw = if (text.startsWith("{")) {
            try {
                JSONObject(text).opt("mm")?.toString() ?: return null
            } catch (_: Exception) {
                return null
            }
        } else {
            text
        }
        val value = raw.toIntOrNull() ?: raw.toDoubleOrNull()?.toInt() ?: return null
        if (value <= 0 || value > 8000) return null
        return value
    }

    private fun currentTofField(): String {
        val now = System.currentTimeMillis()
        val reading = synchronized(lock) { tofMm to (now - tofAt) }
        return FrameRules.freshTofMm(reading.first, reading.second)
    }

    private fun infer(jpeg: ByteArray, spoken: String, useMode: String, controlEpoch: Long = synchronized(lock) { touchControl.epoch }): String? {
        try {
            if (!synchronized(lock) { touchControl.enabled && touchControl.epoch == controlEpoch }) return null
            val payload = postInfer(jpeg, spoken, useMode)
            if (payload.isEmpty()) {
                if (useMode == "precise") throw IllegalStateException("识别服务正忙，请稍后再试。")
                return null
            }
            val root = JSONObject(payload)
            val result = root.optJSONObject("result")
            val task = root.optJSONObject("task")
            val sensors = root.optJSONObject("sensors")
            val nextSpeech = result?.optString("speech").orEmpty().ifEmpty { result?.optString("action").orEmpty() }
            val allow = if (root.has("speak")) root.optBoolean("speak") else true
            val nextDecision = task?.optString("decision").orEmpty()
            val nextTask = task?.optString("main_task").orEmpty()
            val nextRisk = result?.optString("risk_level").orEmpty()
            val nextDirection = result?.optString("direction").orEmpty()
            val nextError = if (root.optString("status") == "error") root.optString("error") else ""
            val snapshot = synchronized(lock) {
                if (!touchControl.enabled || touchControl.epoch != controlEpoch) return null
                speak = allow
                if (root.optBoolean("state_current", true)) {
                    decision = nextDecision
                    mainTask = nextTask
                    risk = nextRisk
                    direction = nextDirection
                    mode = useMode
                    error = nextError
                    if (sensors != null && sensors.has("camera")) cameraOn = sensors.optBoolean("camera")
                }
                seq += 1
                speech = if (allow) nextSpeech else ""
                resultJson(
                    useMode, allow, nextSpeech, nextDecision, nextTask, nextRisk, nextDirection, nextError,
                )
            }
            onStatus(if (nextError.isNotEmpty()) nextError else nextSpeech.ifEmpty { "这一帧没有要说的话" })
            return snapshot
        } catch (error: Exception) {
            val message = error.message ?: "识别失败"
            val snapshot = synchronized(lock) {
                if (!touchControl.enabled || touchControl.epoch != controlEpoch) return null
                seq += 1
                mode = useMode
                speak = false
                this.error = message
                speech = ""
                resultJson(useMode, false, "", "", "", "", "", message)
            }
            onStatus(message)
            return snapshot
        } finally {
            var follow: Triple<ByteArray, String, String>? = null
            var followEpoch = 0L
            synchronized(lock) {
                inflight = (inflight - 1).coerceAtLeast(0)
                val jpegNow = latest
                val spokenNow = pendingSpoken
                if (touchControl.enabled && inflight == 0 && jpegNow != null && spokenNow.isNotEmpty()) {
                    pendingSpoken = ""
                    inflight += 1
                    follow = Triple(jpegNow, spokenNow, "precise")
                    followEpoch = touchControl.epoch
                }
            }
            val next = follow
            if (next != null) {
                thread(name = "hub-infer-follow") { infer(next.first, next.second, next.third, followEpoch) }
            }
        }
    }

    private fun postInfer(jpeg: ByteArray, spoken: String, useMode: String): String {
        if (cloudBase.startsWith("http")) {
            return CloudGateway.post(cloudBase, appToken, jpeg, spoken, useMode, currentTofField(), sessionId)
        }
        if (spoken.isEmpty() && useMode != "precise") return ""
        val question = spoken.ifEmpty { synchronized(lock) { mainTask }.ifEmpty { "请描述眼前的物品。" } }
        return Xiaomi.look(apiKey, jpeg, question, currentTofField())
    }

    private fun speechJson(): String {
        return synchronized(lock) { resultJson(mode, speak, speech, decision, mainTask, risk, direction, error) }
    }

    private fun resultJson(
        mode: String, speak: Boolean, speech: String, decision: String, mainTask: String,
        risk: String, direction: String, error: String,
    ): String = JSONObject()
        .put("precise_active", touchControl.preciseActive)
        .put("device_enabled", touchControl.enabled)
        .put("seq", seq)
        .put("mode", mode)
        .put("speak", speak)
        .put("speech", speech)
        .put("decision", decision)
        .put("main_task", mainTask)
        .put("risk_level", risk)
        .put("direction", direction)
        .put("error", error)
        .toString()

    private fun asset(name: String, contentType: String): ByteArray {
        val bytes = assets.open(name).use { it.readBytes() }
        return bytesResponse(200, contentType, bytes)
    }

    private fun statusJson(): String {
        synchronized(lock) {
            val age = if (tofAt == 0L) -1L else System.currentTimeMillis() - tofAt
            val buttonAge = if (buttonState.seenAt < 0) -1L else SystemClock.elapsedRealtime() - buttonState.seenAt
            val fresh = FrameRules.freshTofMm(tofMm, age)
            return JSONObject()
                .put("has_frame", latest != null)
                .put("frame_bytes", latest?.size ?: 0)
                .put("frame_seq", frameVersion)
                .put("frame_age_ms", if (latestAt == 0L) -1L else TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - latestAt))
                .put("button_seq", buttonState.seq)
                .put("button_pressed", buttonState.pressed)
                .put("button_presses", buttonState.presses)
                .put("button_age_ms", buttonAge)
                .put("button_fresh", buttonAge in 0..3000)
                .put("voice_status", HubVoiceBridge.status)
                .put("device_enabled", touchControl.enabled)
                .put("precise_active", touchControl.preciseActive)
                .put("control_action", touchControl.action)
                .put("control_seq", touchControl.seq)
                .put("control_epoch", touchControl.epoch)
                .put("tof_mm", if (tofMm <= 0) JSONObject.NULL else tofMm)
                .put("tof_fresh", fresh.isNotEmpty())
                .put("tof_age_ms", age)
                .put("busy", inflight > 0)
                .put("camera_on", cameraOn)
                .put("speech", speech)
                .toString()
        }
    }

    private fun button(body: ByteArray): ByteArray {
        val trigger = try {
            val event = JSONObject(String(body, StandardCharsets.UTF_8))
            val down = event.get("pressed")
            require(down is Boolean)
            fun integer(name: String): Long = event.get(name).toString().toLong()
            synchronized(lock) {
                buttonState.accept(event.getString("boot_id"), integer("seq"), down,
                    integer("presses"), integer("event_age_ms"), SystemClock.elapsedRealtime())
            }
        } catch (_: Exception) {
            return json(400, """{"error":"需要 boot_id、seq、pressed、presses、event_age_ms"}""")
        }
        if (trigger) HubVoiceBridge.onPress?.invoke()
        return json(200, """{"status":"ok"}""")
    }

    private fun control(body: ByteArray): ByteArray = synchronized(lock) {
        val command = try {
            val event = JSONObject(String(body, StandardCharsets.UTF_8))
            val working = event.get("enabled")
            require(working is Boolean)
            synchronized(lock) {
                val action = touchControl.accept(event.getString("boot_id"), event.get("seq").toString().toLong(),
                    event.getString("action"), working, event.get("event_age_ms").toString().toLong())
                if (action == "power_off") {
                    pendingSpoken = ""; cameraOn = false; speech = ""; speak = false; seq++
                }
                action
            }
        } catch (_: Exception) {
            return json(400, """{"error":"无效触摸控制指令"}""")
        }
        if (command == "precise_toggle") return if (touchControl.preciseActive) cancelPrecise() else startHardwarePrecise()
        if (command == "precise_start") return startHardwarePrecise()
        if (command == "precise_cancel") return cancelPrecise()
        if (command != null) HubVoiceBridge.onControl?.invoke(command)
        return json(200, """{"status":"ok"}""")
    }

    private fun previewJpeg(): ByteArray {
        val image = synchronized(lock) { latest }
        return if (image == null) text(404, "还没收到画面") else bytesResponse(200, "image/jpeg", image)
    }

    private fun startHardwarePrecise(): ByteArray {
        val request = synchronized(lock) {
            if (!touchControl.enabled) return json(409, """{"error":"设备已待机"}""")
            val fresh = freshFrame() ?: return noFreshFrame()
            touchControl.setPrecise(true)
            if (inflight > 0) return json(202, """{"status":"precise-enabled"}""")
            inflight++
            fresh to touchControl.epoch
        }
        thread(name = "hardware-precise") { infer(request.first, "", "precise", request.second) }
        return json(202, """{"status":"precise-started"}""")
    }

    private fun cancelPrecise(): ByteArray {
        synchronized(lock) {
            touchControl.setPrecise(false)
            cameraOn = false; pendingSpoken = ""; speech = ""; speak = false; seq++
        }
        HubVoiceBridge.onControl?.invoke("precise_cancel")
        return json(200, """{"status":"cancelled"}""")
    }

    private fun looksLikeJpeg(body: ByteArray): Boolean {
        return body.size > 3 && body[0] == 0xFF.toByte() && body[1] == 0xD8.toByte()
    }

    private fun extractJpeg(body: ByteArray, contentType: String): ByteArray? {
        if (looksLikeJpeg(body)) return body
        if (!contentType.lowercase().contains("multipart")) return null
        var start = -1
        for (index in 0 until body.size - 1) {
            if (body[index] == 0xFF.toByte() && body[index + 1] == 0xD8.toByte()) {
                start = index
                break
            }
        }
        if (start < 0) return null
        var end = -1
        for (index in body.size - 2 downTo start) {
            if (body[index] == 0xFF.toByte() && body[index + 1] == 0xD9.toByte()) {
                end = index + 2
                break
            }
        }
        if (end <= start) return null
        return body.copyOfRange(start, end)
    }

    private fun parseHeaders(lines: List<String>): Map<String, String> {
        val headers = linkedMapOf<String, String>()
        for (line in lines) {
            val split = line.indexOf(':')
            if (split <= 0) continue
            headers[line.substring(0, split).trim().lowercase()] = line.substring(split + 1).trim()
        }
        return headers
    }

    private fun readUntilHeaderEnd(input: BufferedInputStream): ByteArray? {
        val out = ByteArrayOutputStream()
        var last = 0
        while (true) {
            val next = input.read()
            if (next < 0) return if (out.size() == 0) null else out.toByteArray()
            out.write(next)
            last = (last shl 8) or next
            if (last == 0x0d0a0d0a) return out.toByteArray()
            if (out.size() > 16384) return null
        }
    }

    private fun readExact(input: BufferedInputStream, length: Int): ByteArray {
        val out = ByteArray(length)
        var offset = 0
        while (offset < length) {
            val count = input.read(out, offset, length - offset)
            if (count < 0) break
            offset += count
        }
        return if (offset == length) out else out.copyOf(offset)
    }

    private fun text(code: Int, message: String) = bytesResponse(code, "text/plain; charset=utf-8", message.toByteArray())

    private fun json(code: Int, message: String) = bytesResponse(code, "application/json; charset=utf-8", message.toByteArray())

    private fun empty(code: Int) = bytesResponse(code, "text/plain", ByteArray(0))

    private fun bytesResponse(
        code: Int,
        contentType: String,
        body: ByteArray,
        headers: Map<String, String> = emptyMap(),
    ): ByteArray {
        val reason = when (code) {
            200 -> "OK"
            202 -> "Accepted"
            204 -> "No Content"
            304 -> "Not Modified"
            400 -> "Bad Request"
            404 -> "Not Found"
            409 -> "Conflict"
            413 -> "Content Too Large"
            429 -> "Too Many Requests"
            502 -> "Bad Gateway"
            else -> "OK"
        }
        val extra = (mapOf("Cache-Control" to "no-store") + headers).entries.joinToString("") { "${it.key}: ${it.value}\r\n" }
        val length = if (code == 204 || code == 304) "" else "Content-Length: ${body.size}\r\n"
        val head = "HTTP/1.1 $code $reason\r\nContent-Type: $contentType\r\n$length${extra}Connection: close\r\n\r\n"
        val headBytes = head.toByteArray(StandardCharsets.ISO_8859_1)
        return headBytes + body
    }

    companion object {
        const val PORT = 8788
        const val MAX_JPEG_BYTES = 2_000_000
        const val FRAME_MAX_AGE_MS = 8_000L
        const val MAX_AUDIO_BYTES = 1_100_000
        const val MAX_BODY_BYTES = MAX_JPEG_BYTES + 32_768
    }
}
