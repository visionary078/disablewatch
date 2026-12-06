package com.seenext.phonehub

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** 手机把画面和这句话交给云端 /infer。识别在云端调模型。 */
object CloudGateway {
    fun transcribe(base: String, token: String, wav: ByteArray): String {
        val boundary = "seenext-audio-${java.util.UUID.randomUUID()}"
        val conn = (URL(base.trimEnd('/') + "/asr").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            connectTimeout = 15000
            readTimeout = 45000
            setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
            if (token.isNotEmpty()) setRequestProperty("X-App-Token", token)
        }
        try {
            conn.outputStream.use { out ->
                out.write(
                    ("--$boundary\r\nContent-Disposition: form-data; name=\"audio\"; filename=\"speech.wav\"\r\n" +
                        "Content-Type: audio/wav\r\n\r\n").toByteArray(),
                )
                out.write(wav)
                out.write("\r\n--$boundary--\r\n".toByteArray())
            }
            val code = conn.responseCode
            if (code !in 200..299) {
                val detail = conn.errorStream?.bufferedReader()?.use { reader ->
                    runCatching { JSONObject(reader.readText()).optJSONObject("detail") }.getOrNull()
                }
                val message = when (detail?.optString("code")) {
                    "asr_timeout" -> "语音输入超时，已自动返回视觉识别。"
                    "asr_no_speech" -> "未听到语音输入，请重新说话。"
                    "asr_auth_failed" -> "语音识别服务鉴权失败，请检查云端配置。"
                    else -> when (code) {
                        401 -> "业务口令无效，请检查手机应用设置。"
                        501 -> "云端未配置语音识别，请检查手机应用连接的服务。"
                        429 -> "系统处理繁忙，请稍后再试。"
                        else -> "语音识别失败，请再说一次。"
                    }
                }
                throw IllegalStateException(message)
            }
            val body = conn.inputStream.bufferedReader().use { it.readText() }
            return JSONObject(body).optString("text").trim()
        } finally {
            conn.disconnect()
        }
    }

    fun post(
        base: String,
        token: String,
        jpeg: ByteArray,
        spoken: String,
        mode: String,
        tofMm: String,
        sessionId: String,
    ): String {
        val boundary = "----seenext-${java.util.UUID.randomUUID()}"
        val conn = (URL(base.trimEnd('/') + "/infer").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            connectTimeout = 15000
            readTimeout = 120000
            setRequestProperty("Content-Type", "multipart/form-data; boundary=$boundary")
            if (token.isNotEmpty()) setRequestProperty("X-App-Token", token)
        }
        try {
            conn.outputStream.use { out ->
                fun field(name: String, value: String) {
                    out.write(
                        "--$boundary\r\nContent-Disposition: form-data; name=\"$name\"\r\n\r\n$value\r\n"
                            .toByteArray(),
                    )
                }
                out.write(
                    "--$boundary\r\nContent-Disposition: form-data; name=\"image\"; filename=\"frame.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n"
                        .toByteArray(),
                )
                out.write(jpeg)
                out.write("\r\n".toByteArray())
                field("spoken_text", spoken)
                field("mode", mode)
                field("client", "phone")
                field("session_id", sessionId)
                if (tofMm.isNotEmpty()) field("tof_mm", tofMm)
                out.write("--$boundary--\r\n".toByteArray())
            }
            val code = conn.responseCode
            val text = (if (code in 200..299) conn.inputStream else conn.errorStream)
                ?.bufferedReader()
                ?.use { it.readText() }
                .orEmpty()
            if (code == 429) return ""
            if (code !in 200..299) {
                throw IllegalStateException(
                    text.lineSequence().firstOrNull().orEmpty().trim().take(80).ifEmpty { "云端 $code" },
                )
            }
            return text
        } finally {
            conn.disconnect()
        }
    }
}
