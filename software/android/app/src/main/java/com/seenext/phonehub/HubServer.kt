package com.seenext.phonehub

import android.content.res.AssetManager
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
    private var inferPool: ExecutorService? = null
    private var latest: ByteArray? = null
    private var latestAt = 0L
    private var frameVersion = 0L
    private var tofMm = 0
    private var tofAt = 0L
    private var pendingSpoken = ""
    private val sessionId = java.util.UUID.randomUUID().toString()
    private val webSessionId = java.util.UUID.randomUUID().toString()
    private var webTask = ""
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
        val inferExec = Executors.newFixedThreadPool(2)
        connPool = pool
        inferPool = inferExec
        thread(name = "phone-hub") {
            try {
                if (running.get()) onStatus("正在等画面。手机打开 ${PhoneAddress.glassesPage()} 说话和听。")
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
                if (running.get()) onStatus("接收中断：${error.message ?: error.javaClass.simpleName}")
            }
        }
    }

    fun stop() {
        running.set(false)
        connPool?.shutdownNow()
        connPool = null
        inferPool?.shutdownNow()
        inferPool = null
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
            val lowerHost = host.lowercase()
            val localHostIp = client.localAddress?.hostAddress
            val addr = client.inetAddress
            val localBrowser = (addr.isLoopbackAddress || addr.isSiteLocalAddress) && (
                lowerHost == "localhost:$PORT" ||
                    lowerHost == "127.0.0.1:$PORT" ||
                    lowerHost == "[::1]:$PORT" ||
                    (!localHostIp.isNullOrEmpty() && lowerHost == "${localHostIp.lowercase()}:$PORT")
                )
            val browserWrite = localBrowser && headers["x-seenext-web"] == "1"
            val lengthHeader = headers["content-length"]
            val parsedLength = if (lengthHeader == null) 0L else lengthHeader.toLongOrNull() ?: -1L
            val response = when {
                parsedLength < 0L -> text(400, "请求长度无效")
                parsedLength > MAX_BODY_BYTES -> text(413, "请求过大")
                (path == "/preview" || path == "/speech" || path == "/status") && !localBrowser -> text(404, "找不到")
                (path == "/precise" || path == "/transcribe" || path == "/live" || path == "/say") && !browserWrite -> text(404, "找不到")
                method == "GET" && path == "/preview" -> preview(headers["if-none-match"])
                method == "POST" && path == "/live" -> recognizeWeb("live", frameTag = headers["x-seenext-frame"])
                else -> {
                    val body = if (method == "POST" && parsedLength > 0L) {
                        readExact(input, parsedLength.toInt())
                    } else {
                        ByteArray(0)
                    }
                    if (body == null) {
                        text(400, "请求不完整")
                    } else {
                        when {
                            method == "POST" && path == "/precise" -> precise(body)
                            method == "POST" && path == "/transcribe" -> transcribe(body)
                            else -> route(method, path, body, headers["content-type"].orEmpty())
                        }
                    }
                }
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
            method == "POST" && path == "/say" -> say(body)
            method == "GET" && path == "/status" -> json(200, statusJson())
            method == "GET" && path == "/speech" -> json(200, speechJson())
            method == "GET" && path == "/" -> asset("speaker/index.html", "text/html; charset=utf-8")
            method == "GET" && path == "/speaker.js" -> asset("speaker/speaker.js", "text/javascript; charset=utf-8")
            method == "GET" && path == "/speaker.css" -> asset("speaker/speaker.css", "text/css; charset=utf-8")
            method == "GET" && path == "/voice-guide.js" -> asset("voice-guide.js", "text/javascript; charset=utf-8")
            else -> text(404, "找不到")
        }
    }

    private fun submitInfer(jpeg: ByteArray, spoken: String, useMode: String): Boolean {
        val pool = inferPool
        if (!running.get() || pool == null) return false
        return try {
            pool.execute { infer(jpeg, spoken, useMode) }
            true
        } catch (_: Exception) {
            false
        }
    }

    private fun frame(body: ByteArray, contentType: String): ByteArray {
        val jpeg = extractJpeg(body, contentType) ?: return text(400, "需要 JPEG")
        if (jpeg.size > MAX_JPEG_BYTES) return text(400, "图片太大")
        val action = synchronized(lock) {
            latest = jpeg
            latestAt = System.nanoTime()
            frameVersion++
            val spoken = pendingSpoken
            val decision = FrameRules.frameAction(inflight > 0, spoken.isNotEmpty(), cameraOn)
            if (decision == FrameRules.DROP) return@synchronized FrameRules.DROP
            if (decision == FrameRules.STORE) return@synchronized FrameRules.STORE
            if (inflight >= 2) return@synchronized FrameRules.DROP
            pendingSpoken = ""
            inflight += 1
            val useMode = if (spoken.isNotEmpty()) "precise" else "live"
            if (!submitInfer(jpeg, spoken, useMode)) {
                inflight = (inflight - 1).coerceAtLeast(0)
                return@synchronized FrameRules.DROP
            }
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
        return synchronized(lock) {
            val jpeg = freshFrame()
            if (jpeg == null) {
                pendingSpoken = spoken
                json(409, """{"error":"还没看到画面"}""")
            } else if (inflight >= 2) {
                pendingSpoken = spoken
                json(202, """{"status":"queued"}""")
            } else {
                inflight += 1
                if (!submitInfer(jpeg, spoken, "precise")) {
                    inflight = (inflight - 1).coerceAtLeast(0)
                    json(429, """{"error":"识别服务正忙"}""")
                } else {
                    json(202, """{"status":"forward"}""")
                }
            }
        }
    }

    // Call under lock so the frame, its timestamp and version always agree.
    private fun freshFrame(): ByteArray? =
        latest?.takeIf { frameIsFresh(latestAt) }

    private fun frameIsFresh(capturedAt: Long): Boolean =
        TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - capturedAt) <= FRAME_MAX_AGE_MS

    private fun noFreshFrame() = json(409, """{"error":"还没有新的眼镜画面，请检查连接。"}""")

    private fun preview(ifNoneMatch: String?): ByteArray = synchronized(lock) {
        val jpeg = freshFrame() ?: return@synchronized bytesResponse(
            204, "image/jpeg", ByteArray(0), mapOf("Cache-Control" to "no-store"),
        )
        val tag = frameTag()
        val headers = mapOf("Cache-Control" to "no-store", "ETag" to tag)
        if (ifNoneMatch == tag) bytesResponse(304, "image/jpeg", ByteArray(0), headers)
        else bytesResponse(200, "image/jpeg", jpeg, headers)
    }

    // Call under lock with the frame this tag identifies.
    private fun frameTag() = "\"$sessionId-$frameVersion\""

    private fun precise(body: ByteArray): ByteArray {
        val spoken = try {
            if (body.isEmpty()) "" else JSONObject(String(body, StandardCharsets.UTF_8)).optString("spoken_text").trim()
        } catch (_: Exception) {
            return json(400, """{"error":"没有收到有效的识别请求。"}""")
        }
        return recognizeWeb("precise", spoken)
    }

    private fun recognizeWeb(useMode: String, spoken: String = "", frameTag: String? = null): ByteArray {
        val (jpeg, tag, capturedAt) = synchronized(lock) {
            val fresh = freshFrame()
            val tag = frameTag()
            if (useMode == "live" && (fresh == null || tag == frameTag || inflight > 0)) return empty(204)
            val frame = fresh ?: return noFreshFrame()
            if (inflight > 0) return json(429, """{"error":"上一段还在识别，请稍后再试。"}""")
            inflight++
            Triple(frame, tag, latestAt)
        }
        val result = try {
            val payload = postInfer(jpeg, spoken, useMode, web = true)
            if (payload.isBlank()) return json(429, """{"error":"识别服务正忙，请稍后再试。"}""")
            JSONObject(payload)
        } catch (_: Exception) {
            return json(502, """{"error":"识别服务未连接，请再试一次。"}""")
        } finally {
            finishInference()
        }
        if (useMode == "live" && !frameIsFresh(capturedAt)) return empty(204)
        if (result.optString("status") == "error") return json(502, """{"error":"识别未成功，请再试一次。"}""")
        val visual = result.optJSONObject("result")
        val command = if (spoken.isEmpty()) "" else PhoneCommand.label(result)
        val response = JSONObject()
            .put("frame", tag)
            .put("speech", visual?.optString("speech").orEmpty().ifEmpty { visual?.optString("action").orEmpty() })
            .put("speak", result.optBoolean("speak", true))
            .put("risk_level", visual?.optString("risk_level").orEmpty())
            .put("direction", visual?.optString("direction").orEmpty())
            .put("command", command)
        return json(200, response.toString())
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
            tofAt = System.nanoTime()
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
        val now = System.nanoTime()
        val reading = synchronized(lock) {
            val ageMs = if (tofAt == 0L) Long.MAX_VALUE else TimeUnit.NANOSECONDS.toMillis(now - tofAt)
            tofMm to ageMs
        }
        return FrameRules.freshTofMm(reading.first, reading.second)
    }

    private fun infer(jpeg: ByteArray, spoken: String, useMode: String): String? {
        try {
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
            if (running.get()) {
                onStatus(if (nextError.isNotEmpty()) nextError else nextSpeech.ifEmpty { "这一帧没有要说的话" })
            }
            return snapshot
        } catch (error: Exception) {
            val message = error.message ?: "识别失败"
            val snapshot = synchronized(lock) {
                seq += 1
                mode = useMode
                speak = false
                this.error = message
                speech = ""
                resultJson(useMode, false, "", "", "", "", "", message)
            }
            if (running.get()) onStatus(message)
            return snapshot
        } finally {
            finishInference()
        }
    }

    private fun finishInference() {
        val follow = synchronized(lock) {
            inflight = (inflight - 1).coerceAtLeast(0)
            val frame = freshFrame()
            if (!running.get() || inflight >= 2 || frame == null || pendingSpoken.isEmpty()) return
            (frame to pendingSpoken).also {
                pendingSpoken = ""
                inflight += 1
            }
        }
        if (!submitInfer(follow.first, follow.second, "precise")) {
            synchronized(lock) { inflight = (inflight - 1).coerceAtLeast(0) }
        }
    }

    private fun postInfer(jpeg: ByteArray, spoken: String, useMode: String, web: Boolean = false): String {
        if (cloudBase.startsWith("http")) {
            return CloudGateway.post(
                cloudBase, appToken, jpeg, spoken, useMode, currentTofField(), if (web) webSessionId else sessionId,
            )
        }
        if (!web && spoken.isEmpty() && useMode != "precise") return ""
        val question = spoken.ifEmpty {
            synchronized(lock) { if (web) webTask else mainTask }.ifEmpty { "请描述眼前的物品。" }
        }
        val response = Xiaomi.look(apiKey, jpeg, question, currentTofField(), summarize = web && spoken.isNotEmpty())
        if (web && spoken.isNotEmpty()) {
            val task = JSONObject(response).optJSONObject("task")
            synchronized(lock) {
                webTask = if (task?.optString("command") == "停止寻找") "" else task?.optString("main_task").orEmpty()
            }
        }
        return response
    }

    private fun speechJson(): String {
        return synchronized(lock) { resultJson(mode, speak, speech, decision, mainTask, risk, direction, error) }
    }

    private fun resultJson(
        mode: String, speak: Boolean, speech: String, decision: String, mainTask: String,
        risk: String, direction: String, error: String,
    ): String = JSONObject()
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
            val age = if (tofAt == 0L) -1L else TimeUnit.NANOSECONDS.toMillis(System.nanoTime() - tofAt)
            val fresh = FrameRules.freshTofMm(tofMm, age)
            return JSONObject()
                .put("has_frame", latest != null)
                .put("frame_bytes", latest?.size ?: 0)
                .put("tof_mm", if (tofMm <= 0) JSONObject.NULL else tofMm)
                .put("tof_fresh", fresh.isNotEmpty())
                .put("tof_age_ms", age)
                .put("busy", inflight > 0)
                .put("camera_on", cameraOn)
                .put("speech", speech)
                .toString()
        }
    }

    private fun looksLikeJpeg(body: ByteArray): Boolean {
        if (body.size < 4 || body[0] != 0xFF.toByte() || body[1] != 0xD8.toByte()) return false
        var end = body.size
        while (end > 2 && body[end - 1] == 0.toByte()) end--
        return end >= 4 && body[end - 2] == 0xFF.toByte() && body[end - 1] == 0xD9.toByte()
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

    private fun readExact(input: BufferedInputStream, length: Int): ByteArray? {
        val out = ByteArray(length)
        var offset = 0
        while (offset < length) {
            val count = input.read(out, offset, length - offset)
            if (count < 0) break
            offset += count
        }
        return if (offset == length) out else null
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
        val extra = headers.entries.joinToString("") { "${it.key}: ${it.value}\r\n" }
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
